from uuid import uuid4

import dramatiq
import pytest

from polar.exceptions import ResourceUnavailable
from polar.models import Account, Organization, User
from polar.models.external_event import StripeEvent
from polar.models.payout import PayoutStatus
from polar.models.payout_attempt import PayoutAttemptStatus
from polar.payout.repository import PayoutRepository
from polar.postgres import AsyncSession
from polar.worker._runner import RetryAction, plan_retry, run_task
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_payout, create_payout_account


@pytest.mark.anyio
class TestLegacyPayoutMessages:
    @pytest.mark.parametrize(
        ("actor", "payload"),
        [
            ("payout.created", {"payout_id": uuid4()}),
            ("payout.transfer", {"payout_id": uuid4()}),
            ("payout.trigger_stripe_payouts", {}),
            (
                "payout.trigger_stripe_payout",
                {"payout_id": uuid4(), "account_amount": 500},
            ),
            ("payout.release_held_payouts", {"account_id": uuid4()}),
            ("payout.cancel_account_payouts", {"account_id": uuid4()}),
            (
                "payout.cancel_held_payouts",
                {"account_id": uuid4(), "payout_account_id": uuid4()},
            ),
        ],
    )
    async def test_dead_letters_without_retry(
        self, actor: str, payload: dict[str, object]
    ) -> None:
        assert "cron_trigger" not in dramatiq.get_broker().get_actor(actor).options
        with pytest.raises(ResourceUnavailable) as error:
            await run_task(actor, kwargs=payload)
        action, _ = plan_retry(actor, 1, error.value, scheduler_available=True)
        assert action == RetryAction.DEAD_LETTER

    async def test_repeated_provider_updates_reconcile_one_attempt(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        account: Account,
        user: User,
    ) -> None:
        destination = await create_payout_account(save_fixture, organization, user)
        payout = await create_payout(
            save_fixture,
            account=account,
            payout_account=destination,
            status=PayoutStatus.in_transit,
        )
        attempt = payout.attempts[0]
        for event_type in ("payout.updated", "payout.paid"):
            event = StripeEvent(
                external_id=f"evt_{uuid4()}",
                task_name=f"stripe.webhook.{event_type}",
                data={
                    "type": event_type,
                    "data": {
                        "object": {
                            "object": "payout",
                            "id": attempt.processor_id,
                            "status": "paid",
                            "arrival_date": 1700000000,
                        }
                    },
                },
            )
            await save_fixture(event)
            await run_task(event.task_name, kwargs={"event_id": event.id})
            assert event.is_handled

        updated = await PayoutRepository.from_session(session).get_by_id(payout.id)
        assert updated is not None
        assert updated.status == PayoutStatus.succeeded
        assert [item.id for item in updated.attempts] == [attempt.id]
        assert updated.attempts[0].status == PayoutAttemptStatus.succeeded
