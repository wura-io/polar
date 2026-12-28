from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import RowMapping, Select, text
from sqlalchemy.ext.asyncio import AsyncMappingResult

from polar.authz.types import AccessibleOrganizationID
from polar.kit.repository import RepositoryBase, RepositoryIDMixin
from polar.kit.time_queries import TimeInterval
from polar.models import MetricDashboard
from polar.models.asaas_connection import AsaasEnvironment

from .schemas import NetSalesParams

# Aggregate one row per effective movement, never a refund x dispute join.
_PAYMENT_FACTS = """
WITH sales AS (
    SELECT p.id, p.organization_id, o.id AS order_id, s.started_at, o.subscription_id, p.currency, p.processor, coalesce(a.id, b.id, mp.id) AS connection_id,
           o.discount_amount AS discount,
           p.amount, p.confirmed_at,
           CASE WHEN p.processor_metadata->>'fee_amount' ~ '^[0-9]{1,18}$'
                 AND coalesce(p.processor_metadata->>'fee_currency', p.currency) = p.currency
                THEN (p.processor_metadata->>'fee_amount')::bigint END AS fee,
           o.id IS NULL OR o.status NOT IN ('paid', 'refunded', 'partially_refunded')
             OR o.currency <> p.currency OR o.net_amount <> p.amount
             OR p.confirmed_at IS NULL
             OR (p.processor = 'asaas' AND (a.id IS NULL OR p.currency <> 'brl'
             OR (p.processor_id LIKE 'asaas:%' AND split_part(p.processor_id, ':', 2) <> a.id::text)))
             OR (p.processor = 'abacatepay' AND (b.id IS NULL OR p.currency <> 'brl'
                 OR b.id IS DISTINCT FROM c.abacatepay_connection_id
                 OR p.processor_id NOT LIKE 'abacatepay:' || b.id::text || ':%'))
             OR (p.processor = 'mercadopago' AND (mp.id IS NULL OR p.currency <> 'brl'
                 OR mp.id IS DISTINCT FROM c.mercadopago_connection_id
                 OR p.processor_id NOT LIKE 'mercadopago:' || mp.id::text || ':%'))
             OR count(*) OVER (PARTITION BY p.order_id) <> 1 AS invalid
    FROM payments p
    LEFT JOIN orders o ON o.id = p.order_id AND o.organization_id = p.organization_id AND o.deleted_at IS NULL
    LEFT JOIN subscriptions s ON s.id = o.subscription_id AND s.organization_id = p.organization_id
    LEFT JOIN checkouts c ON c.id = coalesce(o.checkout_id, s.checkout_id)
        AND c.organization_id = p.organization_id
    LEFT JOIN asaas_connections a ON p.processor = 'asaas' AND a.id = c.asaas_connection_id
        AND a.organization_id = p.organization_id
    LEFT JOIN abacatepay_attempts attempt ON p.processor = 'abacatepay' AND attempt.id = p.id
    LEFT JOIN abacatepay_connections b ON b.id = attempt.connection_id AND b.organization_id = p.organization_id
    LEFT JOIN mercadopago_charges mc ON p.processor = 'mercadopago' AND mc.id = p.id
    LEFT JOIN mercadopago_connections mp ON mp.id = mc.connection_id AND mp.organization_id = p.organization_id
    WHERE p.organization_id = ANY(CAST(:orgs AS uuid[])) AND p.deleted_at IS NULL AND p.status = 'succeeded'
        AND (a.id IS NULL OR a.environment = :environment)
        AND (b.id IS NULL OR b.dev_mode = (:environment = 'sandbox'))
        AND (mp.id IS NULL OR mp.live_mode = (:environment = 'production'))
        AND (CAST(:products AS uuid[]) IS NULL OR o.product_id = ANY(CAST(:products AS uuid[])))
        AND (CAST(:customers AS uuid[]) IS NULL OR o.customer_id = ANY(CAST(:customers AS uuid[])))
        AND (CAST(:connection AS uuid) IS NULL OR coalesce(a.id, b.id, mp.id) = :connection)
), refunds_by_payment AS (
    SELECT p.id, CASE WHEN r.organization_id = p.organization_id THEN r.id END AS refund_id,
           r.amount, r.status, r.effective_at, r.reversed_at,
           r.dispute_id, r.processor_reason, r.gateway_fee_amount, r.gateway_fee_at,
           r.order_id IS DISTINCT FROM p.order_id OR r.organization_id IS DISTINCT FROM p.organization_id
             OR r.currency <> p.currency OR r.processor <> p.processor
             OR (r.status = 'succeeded' AND r.effective_at IS NULL)
             OR (r.effective_at IS NOT NULL AND r.status <> 'succeeded' AND r.reversed_at IS NULL)
             OR (r.reversed_at IS NOT NULL AND (r.effective_at IS NULL OR r.reversed_at < r.effective_at))
             OR (r.dispute_id IS NOT NULL AND NOT EXISTS (
                 SELECT 1 FROM disputes linked WHERE linked.id = r.dispute_id
                   AND linked.payment_id = p.id AND linked.amount = r.amount AND linked.deleted_at IS NULL
             )) AS invalid
    FROM sales p JOIN refunds r ON r.payment_id = p.id AND r.deleted_at IS NULL
), disputes_by_payment AS (
    SELECT p.id, CASE WHEN d.order_id = p.order_id THEN d.id END AS dispute_id,
           d.amount, d.status, d.lost_at, d.recovered_at, d.gateway_fee_at, d.gateway_fee_amount,
           d.order_id IS DISTINCT FROM p.order_id OR d.currency <> p.currency
             OR d.payment_processor <> p.processor
             OR (d.status = 'lost' AND d.lost_at IS NULL AND NOT covered)
             OR (d.lost_at IS NOT NULL AND d.status = 'won' AND d.recovered_at IS NULL)
             OR (d.recovered_at IS NOT NULL AND (d.lost_at IS NULL OR d.recovered_at < d.lost_at)) AS invalid,
           covered
    FROM sales p JOIN disputes d ON d.payment_id = p.id AND d.deleted_at IS NULL
    CROSS JOIN LATERAL (
        SELECT EXISTS (
            SELECT 1 FROM refunds_by_payment r WHERE r.id = p.id
              AND r.effective_at IS NOT NULL AND r.amount = d.amount
              AND (r.dispute_id = d.id OR (r.amount = p.amount AND r.dispute_id IS NULL
                   AND (p.processor = 'abacatepay' OR (p.processor = 'asaas' AND r.processor_reason = 'external'))))
        ) AS covered
    ) overlap_check
), movements AS (
    SELECT id, id AS operation_id, confirmed_at AS at, 'sale' AS kind, amount AS principal, fee, invalid FROM sales
    UNION ALL
    SELECT id, refund_id, effective_at, 'refund', -amount, 0, invalid FROM refunds_by_payment
    UNION ALL
    SELECT id, refund_id, reversed_at, 'reversal', amount, 0, false FROM refunds_by_payment WHERE reversed_at IS NOT NULL
    UNION ALL
    SELECT id, dispute_id, lost_at, 'chargeback', CASE WHEN covered THEN 0 ELSE -amount END, 0, invalid FROM disputes_by_payment
    UNION ALL
    SELECT id, dispute_id, recovered_at, 'reversal', amount, 0, false FROM disputes_by_payment WHERE NOT covered AND recovered_at IS NOT NULL
    UNION ALL
    SELECT id, refund_id, gateway_fee_at, 'fee_refund', 0, -gateway_fee_amount, false FROM refunds_by_payment
        WHERE gateway_fee_amount IS NOT NULL OR gateway_fee_at IS NOT NULL
    UNION ALL
    SELECT id, dispute_id, gateway_fee_at, 'dispute_fee', 0, gateway_fee_amount, false FROM disputes_by_payment
        WHERE gateway_fee_amount IS NOT NULL OR gateway_fee_at IS NOT NULL
), checked AS (
    SELECT m.*, p.currency, p.processor, p.connection_id, p.subscription_id, p.started_at,
           sum(m.principal) FILTER (WHERE m.at IS NOT NULL) OVER (PARTITION BY m.id ORDER BY m.at) AS running,
           p.amount AS paid, p.confirmed_at
    FROM movements m JOIN sales p USING (id)
), facts AS (
    SELECT *, bool_or(invalid OR running NOT BETWEEN 0 AND paid OR at < confirmed_at)
                OVER (PARTITION BY id) AS incomplete,
           bool_or(kind IN ('fee_refund', 'dispute_fee') AND (at IS NULL OR fee IS NULL))
                OVER (PARTITION BY id) AS unknown_adjustment
    FROM checked
)
"""

_NET_SALES_ACTIVITY = (
    _PAYMENT_FACTS
    + """
, activity AS (
    SELECT id, operation_id, at, kind, principal, fee, incomplete, unknown_adjustment,
           at >= :start AND at < :end AS in_period
    FROM facts
    UNION ALL
    SELECT id, refund_id, NULL, 'pending', amount, 0, false, false, false
    FROM refunds_by_payment WHERE status = 'pending' AND NOT invalid
    UNION ALL
    SELECT id, dispute_id, NULL, 'contested', amount, 0, false, false, false
    FROM disputes_by_payment WHERE status IN ('needs_response', 'under_review') AND NOT invalid
), report AS (
    SELECT p.currency, p.processor, p.connection_id, p.order_id, m.*,
           CASE WHEN kind = 'sale' THEN p.discount ELSE 0 END AS discount
    FROM activity m JOIN sales p USING (id)
    WHERE in_period OR kind IN ('pending', 'contested')
       OR (at IS NULL AND (incomplete OR unknown_adjustment))
       OR (kind = 'sale' AND (incomplete OR unknown_adjustment))
)
"""
)


class MetricDashboardRepository(
    RepositoryBase[MetricDashboard], RepositoryIDMixin[MetricDashboard, UUID]
):
    model = MetricDashboard

    async def activity(
        self,
        organizations: Sequence[UUID],
        products: Sequence[UUID] | None,
        customers: Sequence[UUID] | None,
        environment: AsaasEnvironment,
        interval: TimeInterval,
        start: datetime,
        end: datetime,
        *,
        sales: bool,
        subscriptions: bool,
        costs: bool,
        cancellations: bool,
    ) -> Sequence[RowMapping]:
        params = {
            "orgs": list(organizations),
            "products": list(products) if products is not None else None,
            "customers": list(customers) if customers is not None else None,
            "connection": None,
            "environment": environment.value,
            "start": start,
            "end": end,
            "interval": interval.value,
        }
        # A NULL bucket holds the opening value for cumulative metrics only.
        rows: list[RowMapping] = []
        if sales:
            result = await self.session.execute(
                text(
                    _PAYMENT_FACTS
                    + """
                SELECT CASE WHEN at >= :start THEN date_trunc(:interval, at) END AS bucket,
                       CASE WHEN subscription_id IS NULL THEN 'one_time_products'
                            WHEN started_at >= :start AND date_trunc(:interval, started_at) = date_trunc(:interval, at)
                            THEN 'new_subscriptions' ELSE 'renewed_subscriptions' END AS category,
                       count(*) FILTER (WHERE kind='sale') AS orders,
                       count(DISTINCT subscription_id) FILTER (WHERE kind='sale') AS subscriptions,
                       sum(principal) AS revenue, sum(principal - fee) AS net_revenue,
                       bool_or(incomplete OR currency <> 'usd') AS unpriced,
                       bool_or(unknown_adjustment OR fee IS NULL) AS unknown_fee
                FROM facts WHERE at <= :end OR (at IS NULL AND (incomplete OR unknown_adjustment))
                GROUP BY 1, 2
                """
                ),
                params,
            )
            rows.extend(result.mappings())
        if subscriptions:
            result = await self.session.execute(
                text("""
                SELECT date_trunc(:interval, started_at) AS bucket, count(*) AS new_subscriptions
                FROM subscriptions WHERE organization_id = ANY(CAST(:orgs AS uuid[]))
                  AND started_at BETWEEN :start AND :end AND deleted_at IS NULL
                  AND (coalesce(ended_at, ends_at) IS NULL OR
                       date_trunc(:interval, coalesce(ended_at, ends_at)) > date_trunc(:interval, started_at))
                  AND (CAST(:products AS uuid[]) IS NULL OR product_id = ANY(CAST(:products AS uuid[])))
                  AND (CAST(:customers AS uuid[]) IS NULL OR customer_id = ANY(CAST(:customers AS uuid[])))
                GROUP BY 1
                """),
                params,
            )
            rows.extend(result.mappings())
        if costs:
            result = await self.session.execute(
                text("""
                SELECT CASE WHEN e.timestamp >= :start THEN date_trunc(:interval, e.timestamp) END AS bucket,
                       grouping(CASE WHEN e.timestamp >= :start THEN date_trunc(:interval, e.timestamp) END) AS is_total,
                       count(DISTINCT (e.organization_id, coalesce(c.id, e.customer_id),
                            CASE WHEN c.id IS NULL AND e.customer_id IS NULL THEN e.external_customer_id END))
                           FILTER (WHERE e.timestamp >= :start AND
                             (e.customer_id IS NOT NULL OR e.external_customer_id IS NOT NULL)) AS active_user_by_event,
                       coalesce(sum(CASE WHEN jsonb_typeof(e.user_metadata #> '{_cost,amount}') = 'number'
                           THEN (e.user_metadata #>> '{_cost,amount}')::numeric END), 0) AS costs
                FROM events e
                LEFT JOIN customers c ON c.organization_id = e.organization_id
                    AND c.external_id = e.external_customer_id AND e.customer_id IS NULL AND c.deleted_at IS NULL
                WHERE e.organization_id = ANY(CAST(:orgs AS uuid[])) AND e.source = 'user'
                  AND e.root_id IS NOT NULL AND e.timestamp <= :end
                  AND (CAST(:customers AS uuid[]) IS NULL OR coalesce(e.customer_id, c.id) = ANY(CAST(:customers AS uuid[])))
                GROUP BY GROUPING SETS ((1), ())
                """),
                params,
            )
            rows.extend(result.mappings())
        if cancellations:
            result = await self.session.execute(
                text("""
                SELECT date_trunc(:interval, canceled_at) AS bucket, customer_cancellation_reason AS reason,
                       count(*) AS canceled_subscriptions
                FROM subscriptions WHERE organization_id = ANY(CAST(:orgs AS uuid[]))
                  AND canceled_at BETWEEN :start AND :end AND deleted_at IS NULL
                  AND (CAST(:products AS uuid[]) IS NULL OR product_id = ANY(CAST(:products AS uuid[])))
                  AND (CAST(:customers AS uuid[]) IS NULL OR customer_id = ANY(CAST(:customers AS uuid[])))
                GROUP BY 1, 2
                """),
                params,
            )
            rows.extend(result.mappings())
        return rows

    def _net_sales_params(
        self, filters: NetSalesParams, environment: AsaasEnvironment
    ) -> dict[str, object]:
        return {
            "orgs": [filters.organization_id],
            "start": filters.start,
            "end": filters.end,
            "products": [filters.product_id] if filters.product_id else None,
            "customers": None,
            "connection": filters.connection_id,
            "environment": environment.value,
        }

    async def stream_net_sales_activity(
        self, filters: NetSalesParams, environment: AsaasEnvironment
    ) -> AsyncMappingResult:
        result = await self.session.stream(
            text(
                _NET_SALES_ACTIVITY
                + """
                SELECT currency, processor, connection_id, order_id, id AS payment_id,
                       operation_id, at AS effective_at, kind, principal, discount, fee,
                       in_period, incomplete, unknown_adjustment
                FROM report
                ORDER BY currency, processor, connection_id, at, id, operation_id, kind
                """
            ),
            self._net_sales_params(filters, environment),
        )
        return result.mappings()

    async def net_sales(
        self, filters: NetSalesParams, environment: AsaasEnvironment
    ) -> Sequence[RowMapping]:
        result = await self.session.execute(
            text(
                _NET_SALES_ACTIVITY
                + """
            , totals AS (
                SELECT currency, processor, connection_id,
                       coalesce(sum(principal) FILTER (WHERE in_period AND kind='sale' AND NOT incomplete), 0) AS confirmed_sales,
                       coalesce(sum(discount) FILTER (WHERE in_period AND NOT incomplete), 0) AS discounts,
                       count(*) FILTER (WHERE in_period AND kind='sale') AS sales_count,
                       count(*) FILTER (WHERE in_period AND kind='sale' AND NOT incomplete AND fee IS NOT NULL) AS sales_with_fee,
                       coalesce(sum(fee) FILTER (WHERE in_period AND kind='sale' AND NOT incomplete), 0) AS known_gateway_fees,
                       coalesce(-sum(principal) FILTER (WHERE in_period AND kind='refund' AND NOT incomplete), 0) AS refunds,
                       coalesce(-sum(principal) FILTER (WHERE in_period AND kind='chargeback' AND NOT incomplete), 0) AS chargeback_losses,
                       coalesce(sum(principal) FILTER (WHERE in_period AND kind='reversal' AND NOT incomplete), 0) AS reversals,
                       coalesce(sum(principal) FILTER (WHERE kind='contested'), 0) AS open_disputes,
                       coalesce(sum(principal) FILTER (WHERE kind='pending'), 0) AS pending_refunds,
                       count(DISTINCT id) FILTER (WHERE incomplete) AS incomplete_payments,
                       CASE WHEN NOT bool_or(incomplete OR unknown_adjustment OR fee IS NULL)
                            THEN coalesce(sum(fee) FILTER (WHERE in_period AND kind='sale'), 0) END AS gateway_fees,
                       CASE WHEN NOT bool_or(unknown_adjustment)
                            THEN coalesce(-sum(fee) FILTER (WHERE in_period AND kind='fee_refund'), 0) END AS fee_refunds,
                       CASE WHEN NOT bool_or(unknown_adjustment)
                            THEN coalesce(sum(fee) FILTER (WHERE in_period AND kind='dispute_fee'), 0) END AS dispute_fees
                FROM report
                GROUP BY currency, processor, connection_id
            ), results AS (
                SELECT totals.*, CASE WHEN incomplete_payments = 0
                       THEN confirmed_sales - refunds - chargeback_losses + reversals END AS net_sales,
                       gateway_fees + dispute_fees - fee_refunds AS net_gateway_fees
                FROM totals
            )
            SELECT results.*, net_sales - net_gateway_fees AS after_fees
            FROM results ORDER BY currency, processor, connection_id
            """
            ),
            self._net_sales_params(filters, environment),
        )
        return result.mappings().all()

    def get_statement_by_org_ids(
        self, org_ids: set[AccessibleOrganizationID]
    ) -> Select[MetricDashboard]:
        statement = self.get_base_statement()
        statement = statement.where(MetricDashboard.organization_id.in_(org_ids))
        return statement
