"""Allow organizations without a custody account. Existing accounts stay linked."""

import sqlalchemy as sa
from alembic import op

revision = "d62d123d8ff3"
down_revision = "c287c6a9102b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.alter_column(
        "organizations", "account_id", existing_type=sa.Uuid(), nullable=True
    )


def downgrade() -> None:
    # Fails closed once organizations without custody accounts exist.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.alter_column(
        "organizations", "account_id", existing_type=sa.Uuid(), nullable=False
    )
