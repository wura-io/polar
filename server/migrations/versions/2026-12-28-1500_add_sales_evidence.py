"""Keep provider effective times separate from ingestion and settlement."""

import sqlalchemy as sa
from alembic import op

revision = "c287c6a9102b"
down_revision = "01acc9b84269"
branch_labels = None
depends_on = None

_columns = {
    "payments": ("confirmed_at",),
    "refunds": ("effective_at", "reversed_at"),
    "disputes": ("lost_at", "recovered_at"),
}


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table, names in _columns.items():
        for name in names:
            op.add_column(
                table, sa.Column(name, sa.TIMESTAMP(timezone=True), nullable=True)
            )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table, names in _columns.items():
        for name in names:
            op.drop_column(table, name)
