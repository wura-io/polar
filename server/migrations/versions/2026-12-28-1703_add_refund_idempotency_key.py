"""Store the caller's refund key separately from the provider refund ID."""

import sqlalchemy as sa
from alembic import op

revision = "a70489e1a3bc"
down_revision = "730893f942e0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("refunds", sa.Column("idempotency_key", sa.Uuid(), nullable=True))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column("refunds", "idempotency_key")
