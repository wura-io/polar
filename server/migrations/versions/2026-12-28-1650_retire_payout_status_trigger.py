"""Retire the automatic propagation of payout attempts to payouts."""

from alembic import op

revision = "a6f8523e295d"
down_revision = "f13a9df3bc64"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TRIGGER payout_status_update_trigger ON public.payout_attempts")
    op.execute("DROP FUNCTION public.payout_status_update()")


def downgrade() -> None:
    raise NotImplementedError(
        "Restore a pre-cutover backup to resume payout processing."
    )
