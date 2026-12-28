"""Allow writes without financial review, tax and ledger fields."""

from alembic import op

revision = "f13a9df3bc64"
down_revision = "ae906982242d"
branch_labels = None
depends_on = None

_columns = (
    ("organizations", "next_review_threshold"),
    ("organizations", "default_tax_behavior"),
    ("products", "is_tax_applicable"),
    ("products", "tax_code"),
    ("benefits", "is_tax_applicable"),
    ("subscriptions", "tax_exempted"),
    ("orders", "tax_amount_v2"),
    ("orders", "refunded_tax_amount_v2"),
    ("orders", "applied_balance_amount_v2"),
    ("orders", "platform_fee_amount_v2"),
    ("order_items", "tax_amount_v2"),
    ("disputes", "tax_amount"),
    ("refunds", "tax_amount"),
    ("credit_notes", "tax_amount"),
    ("credit_note_items", "tax_amount"),
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table, column in _columns:
        op.alter_column(table, column, nullable=True)


def downgrade() -> None:
    # Refuse a rollback after new writes rather than invent historical amounts.
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table, column in reversed(_columns):
        op.alter_column(table, column, nullable=False)
