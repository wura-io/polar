"""Record independently dated gateway adjustments in the operation currency."""

import sqlalchemy as sa
from alembic import op

revision = "acb493d0ac5b"
down_revision = "d62d123d8ff3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in ("refunds", "disputes"):
        op.add_column(table, sa.Column("gateway_fee_amount", sa.BigInteger()))
        op.add_column(table, sa.Column("gateway_fee_at", sa.TIMESTAMP(timezone=True)))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in ("refunds", "disputes"):
        op.drop_column(table, "gateway_fee_at")
        op.drop_column(table, "gateway_fee_amount")
