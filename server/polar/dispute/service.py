import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Literal, assert_never

import stripe as stripe_lib
from sqlalchemy.orm import joinedload

from polar.auth.models import AuthSubject, Organization, User
from polar.auth.permission import OrganizationPermission
from polar.authz.service import get_accessible_org_ids
from polar.benefit.grant.service import benefit_grant as benefit_grant_service
from polar.customer.repository import CustomerRepository
from polar.customer_seat.service import seat_service as customer_seat_service
from polar.dispute.dispute_case import dispute_case as dispute_case_service
from polar.enums import PaymentProcessor
from polar.exceptions import PolarError
from polar.fiscal.billing import review_order
from polar.integrations.stripe.utils import get_expandable_id
from polar.kit.pagination import PaginationParams
from polar.kit.sorting import Sorting
from polar.models import Dispute, Order, Payment, Platform
from polar.models.dispute import DisputeStatus
from polar.models.webhook_endpoint import WebhookEventType
from polar.payment.repository import PaymentRepository
from polar.postgres import AsyncReadSession, AsyncSession
from polar.product.repository import ProductRepository
from polar.refund.service import refund as refund_service
from polar.subscription.repository import SubscriptionRepository
from polar.subscription.service import SubscriptionUpdateContext
from polar.subscription.service import subscription as subscription_service
from polar.webhook.service import webhook as webhook_service
from polar.worker import enqueue_job

from .repository import DisputeRepository
from .sorting import DisputeSortProperty
from .stripe import is_rapid_resolution_dispute

# Long enough for an RDR resolution or the
# merchant's own reply to take the dispute out of scope.
DISPUTE_AUTO_ACCEPT_DELAY = timedelta(hours=24)


class DisputeResponseReminder(StrEnum):
    week_after_opening = "week_after_opening"
    before_deadline = "before_deadline"


DISPUTE_RESPONSE_REMINDER_LEAD = timedelta(days=3)
DISPUTE_RESPONSE_REMINDER_MIN_GAP = timedelta(days=1)


class DisputeError(PolarError):
    pass


class DisputePaymentNotFoundError(DisputeError):
    def __init__(self, processor: PaymentProcessor, processor_id: str) -> None:
        self.processor = processor
        self.processor_id = processor_id
        message = (
            f"Dispute payment not found for processor {processor} "
            f"and processor_id {processor_id}."
        )
        super().__init__(message)


class DisputeService:
    async def list(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        organization_id: Sequence[uuid.UUID] | None = None,
        order_id: Sequence[uuid.UUID] | None = None,
        status: Sequence[DisputeStatus] | None = None,
        pagination: PaginationParams,
        sorting: Sequence[Sorting[DisputeSortProperty]] = (
            (DisputeSortProperty.created_at, True),
        ),
    ) -> tuple[Sequence[Dispute], int]:
        repository = DisputeRepository.from_session(session)
        org_ids = await get_accessible_org_ids(
            session, auth_subject, permission=OrganizationPermission.sales_read
        )
        statement = repository.get_statement_by_org_ids(org_ids).options(
            *repository.get_eager_options()
        )

        if organization_id is not None:
            statement = statement.where(
                Payment.organization_id.in_(
                    auth_subject.operational_ids(organization_id)
                )
            )

        if order_id is not None:
            statement = statement.where(Dispute.order_id.in_(order_id))

        if status is not None:
            statement = statement.where(Dispute.status.in_(status))

        statement = repository.apply_sorting(statement, sorting)

        return await repository.paginate(
            statement, limit=pagination.limit, page=pagination.page
        )

    async def get(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        id: uuid.UUID,
    ) -> Dispute | None:
        repository = DisputeRepository.from_session(session)
        org_ids = await get_accessible_org_ids(
            session, auth_subject, permission=OrganizationPermission.sales_read
        )
        statement = (
            repository.get_statement_by_org_ids(org_ids)
            .options(*repository.get_eager_options())
            .where(Dispute.id == id)
        )
        return await repository.get_one_or_none(statement)

    async def reconcile_external(
        self,
        session: AsyncSession,
        order: Order,
        payment: Payment,
        *,
        processor_id: str,
        status: DisputeStatus,
        total: int,
        reason: str | None,
        effective_at: datetime | None = None,
        evidence_due_by: datetime | None = None,
    ) -> None:
        repository = DisputeRepository.from_session(session)
        scoped_id = f"{payment.id}:{processor_id}"
        dispute = await repository.get_external_dispute(
            payment, scoped_id, processor_id
        )
        event: Literal[
            WebhookEventType.dispute_created, WebhookEventType.dispute_updated
        ]
        if dispute is None:
            dispute = await repository.create(
                Dispute(
                    payment_processor=payment.processor,
                    payment_processor_id=scoped_id,
                    status=status,
                    amount=total,
                    currency=payment.currency,
                    reason=reason,
                    evidence_due_by=evidence_due_by,
                    payment=payment,
                    order=order,
                )
            )
            event = WebhookEventType.dispute_created
        else:
            if dispute.payment_id != payment.id or dispute.amount != total:
                raise DisputeError("Inconsistent external chargeback")
            recovered = (
                dispute.status == DisputeStatus.lost and status == DisputeStatus.won
            )
            if (
                recovered
                and dispute.lost_at is not None
                and effective_at is not None
                and effective_at < dispute.lost_at
            ):
                return
            if dispute.status == status == DisputeStatus.lost and not dispute.lost_at:
                dispute.lost_at = effective_at
            if (
                dispute.status == status == DisputeStatus.won
                and dispute.lost_at is not None
                and dispute.recovered_at is None
                and effective_at is not None
                and effective_at >= dispute.lost_at
            ):
                dispute.recovered_at = effective_at
            if dispute.closed and not recovered:
                return
            if (
                dispute.status == DisputeStatus.under_review
                and status == DisputeStatus.needs_response
            ):
                return
            if dispute.status == status and dispute.evidence_due_by == evidence_due_by:
                return
            dispute.evidence_due_by = evidence_due_by
            dispute.status = status
            if (
                recovered
                and dispute.lost_at is not None
                and effective_at is not None
                and effective_at >= dispute.lost_at
            ):
                dispute.recovered_at = effective_at
            event = WebhookEventType.dispute_updated
        if status == DisputeStatus.lost:
            dispute.lost_at = effective_at
        # Asaas can report a completed refund alongside the loss. Refunding an
        # order does not stop its subscription from renewing.
        if (
            (
                status == DisputeStatus.won
                and payment.processor == PaymentProcessor.mercadopago
                and order.subscription_id is not None
            )
            or status == DisputeStatus.lost
            and (order.subscription_id is not None or not order.refunded)
        ):
            await self._revoke(session, dispute)
        await self._send_webhook(session, dispute, event)

    async def upsert_from_stripe(
        self, session: AsyncSession, stripe_dispute: stripe_lib.Dispute
    ) -> Dispute:
        repository = DisputeRepository.from_session(session)
        charge_id = get_expandable_id(stripe_dispute.charge)
        new_status = DisputeStatus.from_stripe(stripe_dispute.status)

        # First try to find by Stripe Dispute ID
        dispute = await repository.get_by_payment_processor_dispute_id(
            PaymentProcessor.stripe,
            stripe_dispute.id,
            options=repository.get_eager_options(),
        )
        created = False
        if dispute is None:
            payment, order = await self._get_payment_and_order_from_processor_id(
                session, PaymentProcessor.stripe, charge_id
            )
            dispute, created = await repository.get_or_create_from_stripe(
                stripe_dispute_id=stripe_dispute.id,
                status=new_status,
                amount=stripe_dispute.amount,
                currency=stripe_dispute.currency,
                order=order,
                payment=payment,
            )

        if created:
            was_closed, previous_status = False, None
        else:
            was_closed, previous_status = dispute.closed, dispute.status
        dispute.payment_processor = PaymentProcessor.stripe
        dispute.payment_processor_id = stripe_dispute.id

        # Capture what Stripe expects in response, and the submission state it
        # reports back (kept current by every `charge.dispute.updated` event).
        # Stripe omits null optional fields from the payload, and the SDK raises
        # AttributeError on a missing key — so read those via `getattr()`.
        evidence_details = stripe_dispute.evidence_details
        due_by = getattr(evidence_details, "due_by", None)
        dispute.reason = stripe_dispute.reason
        dispute.network_reason_code = getattr(
            stripe_dispute, "network_reason_code", None
        )
        dispute.evidence_due_by = (
            datetime.fromtimestamp(due_by, tz=UTC) if due_by else None
        )
        dispute.has_evidence = evidence_details.has_evidence
        dispute.past_due = evidence_details.past_due
        dispute.submission_count = evidence_details.submission_count

        # Dispute that we tried to prevent but too late: we need to reopen it
        # The associated refund will be marked as failed through refund.failed
        if (
            dispute.status == DisputeStatus.prevented
            and new_status not in DisputeStatus.closed_statuses()
        ):
            dispute.status = new_status
        # ⚠️ If the dispute is handled via Verifi RDR network, Stripe will see
        # it as a "lost" dispute.
        # Detect this case, keep the dispute as "prevented", and create a refund.
        elif new_status in {DisputeStatus.lost, DisputeStatus.prevented} and (
            dispute.status == DisputeStatus.prevented
            or is_rapid_resolution_dispute(stripe_dispute)
        ):
            dispute.status = DisputeStatus.prevented
            if not was_closed:
                await session.flush()
                await refund_service.create_from_dispute(session, dispute)
                await self._revoke(session, dispute)
        elif not was_closed:
            dispute.status = new_status
            if dispute.status in {DisputeStatus.lost, DisputeStatus.won}:
                await self._revoke(session, dispute)

        dispute = await repository.update(dispute)
        await self._sync_support_case(session, dispute, previous_status=previous_status)
        if dispute.status != previous_status:
            if dispute.status == DisputeStatus.needs_response:
                enqueue_job("dispute.notify_opened", dispute.id)
            elif dispute.status in {
                DisputeStatus.under_review,
                DisputeStatus.won,
                DisputeStatus.lost,
            }:
                enqueue_job("dispute.notify_status_changed", dispute.id, dispute.status)
        if created:
            await self._send_webhook(session, dispute, WebhookEventType.dispute_created)
        elif dispute.status != previous_status:
            await self._send_webhook(session, dispute, WebhookEventType.dispute_updated)
        return dispute

    async def _send_webhook(
        self,
        session: AsyncSession,
        dispute: Dispute,
        event: Literal[
            WebhookEventType.dispute_created, WebhookEventType.dispute_updated
        ],
    ) -> None:
        await session.flush()
        await session.refresh(dispute, {"case_id"})
        if event == WebhookEventType.dispute_created:
            review_order(dispute.order, "chargeback")
        await webhook_service.send(session, dispute.order.organization, event, dispute)

    async def _sync_support_case(
        self,
        session: AsyncSession,
        dispute: Dispute,
        *,
        previous_status: DisputeStatus | None,
    ) -> None:
        """Reconcile the merchant support case with the dispute's status.

        Opens the case the first time the dispute needs a response, posts the
        milestone for each terminal status (under review, won, lost, prevented)
        and closes it on resolution. Idempotent: opening is guarded by the
        existing case, the terminal milestones by the case being open, and the
        (non-closing) under-review milestone by an actual status change — so
        retried webhooks are no-ops.
        """
        case = await dispute_case_service.get_case(session, dispute)

        # Open (or reopen) the case the first time the dispute needs a response.
        if dispute.status == DisputeStatus.needs_response:
            if case is None:
                case = await dispute_case_service.open_case(
                    session, dispute, organization=dispute.order.organization
                )
            elif not await dispute_case_service.is_open(session, case):
                # Dispute reopened after we'd closed the case (e.g. a prevented
                # dispute that Stripe escalated back to needs_response).
                await dispute_case_service.reopen(session, case)
            return

        # Every other transition only acts on an already-open case.
        if case is None or not await dispute_case_service.is_open(session, case):
            return

        match dispute.status:
            case DisputeStatus.under_review:
                # Skip the no-op repost when a retried webhook doesn't change it.
                if dispute.status != previous_status:
                    await dispute_case_service.mark_under_review(session, case)
            case DisputeStatus.won | DisputeStatus.lost:
                await dispute_case_service.resolve(
                    session, case, won=dispute.status == DisputeStatus.won
                )
            case DisputeStatus.prevented:
                await dispute_case_service.prevent(session, case)
            case DisputeStatus.needs_response | DisputeStatus.early_warning:
                pass
            case _:
                assert_never(dispute.status)

    async def _get_payment_and_order_from_processor_id(
        self, session: AsyncSession, processor: PaymentProcessor, processor_id: str
    ) -> tuple[Payment, Order]:
        payment_repository = PaymentRepository.from_session(session)
        payment = await payment_repository.get_by_processor_id(
            PaymentProcessor.stripe,
            processor_id,
            options=(
                joinedload(Payment.order).joinedload(Order.organization),
                joinedload(Payment.order).joinedload(Order.customer),
                joinedload(Payment.organization),
            ),
        )
        if payment is None or payment.order is None:
            raise DisputePaymentNotFoundError(processor, processor_id)
        return payment, payment.order

    async def _revoke(self, session: AsyncSession, dispute: Dispute) -> None:
        if dispute.order.subscription_id is not None:
            subscription_repository = SubscriptionRepository.from_session(session)
            subscription = await subscription_repository.get_by_id(
                dispute.order.subscription_id,
                options=subscription_repository.get_eager_options(),
            )
            assert subscription is not None
            # The merchant keeps the funds of a won dispute: let the customer
            # use the period they paid for, but don't renew.
            immediately = dispute.status != DisputeStatus.won
            if subscription.can_cancel(immediately=immediately):
                async with SubscriptionUpdateContext(
                    session, subscription, subscription_service
                ) as ctx:
                    if immediately:
                        await subscription_service.revoke(session, ctx, subscription)
                    else:
                        await subscription_service.cancel(session, ctx, subscription)
        # The merchant keeps the funds of a won dispute: one-time access stays.
        elif dispute.status == DisputeStatus.won:
            return
        elif dispute.order.seats is not None:
            await customer_seat_service.revoke_all_seats_for_order(
                session, dispute.order
            )
        # Revoke the order benefits
        elif dispute.order.product_id is not None:
            product_repository = ProductRepository.from_session(session)
            product = await product_repository.get_by_id(
                dispute.order.product_id,
                options=product_repository.get_eager_options(),
            )
            assert product is not None
            customer_repository = CustomerRepository.from_session(session)
            # The customer may have been deleted since the purchase,
            # but we still need to revoke their benefits.
            customer = await customer_repository.get_by_id(
                dispute.order.customer_id, include_deleted=True
            )
            assert customer is not None
            await benefit_grant_service.enqueue_benefits_grants(
                session,
                task="revoke",
                customer=customer,
                product=product,
                order=dispute.order,
            )


dispute = DisputeService()
