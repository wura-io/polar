"""Allow new users without a financial verification status."""

from alembic import op

revision = "ae906982242d"
down_revision = "acb493d0ac5b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.alter_column("users", "identity_verification_status", nullable=True)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "UPDATE users SET identity_verification_status = 'unverified' "
        "WHERE identity_verification_status IS NULL"
    )
    op.alter_column("users", "identity_verification_status", nullable=False)
