from .base import Invariant, InvariantError
from .checkouts_stuck_after_payment import CheckoutsStuckAfterPaymentInvariant
from .expired_records_not_deleted import ExpiredRecordsNotDeletedInvariant
from .external_events_unhandled import ExternalEventsUnhandledInvariant
from .no_recent_orders import NoRecentOrdersInvariant
from .no_recent_subscriptions import NoRecentSubscriptionsInvariant
from .orders_stuck_after_payment import OrdersStuckAfterPaymentInvariant
from .subscriptions_canceled_deleted_customer import (
    SubscriptionsCanceledDeletedCustomerInvariant,
)
from .subscriptions_current_period_end import SubscriptionsCurrentPeriodEndInvariant
from .subscriptions_future_period_start import SubscriptionsFuturePeriodStartInvariant
from .subscriptions_locked_invariant import SubscriptionsLockedInvariant

INVARIANTS: set[type[Invariant]] = {
    CheckoutsStuckAfterPaymentInvariant,
    ExpiredRecordsNotDeletedInvariant,
    ExternalEventsUnhandledInvariant,
    NoRecentOrdersInvariant,
    NoRecentSubscriptionsInvariant,
    OrdersStuckAfterPaymentInvariant,
    SubscriptionsCanceledDeletedCustomerInvariant,
    SubscriptionsCurrentPeriodEndInvariant,
    SubscriptionsFuturePeriodStartInvariant,
    SubscriptionsLockedInvariant,
}

__all__ = ["INVARIANTS", "Invariant", "InvariantError"]
