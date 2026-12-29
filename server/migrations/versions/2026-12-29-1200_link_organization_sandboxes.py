"""Link private sandbox organizations to their public principals."""

import sqlalchemy as sa
from alembic import op

revision = "ef28f84c1552"
down_revision = "a70489e1a3bc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("organizations", sa.Column("sandbox_of_id", sa.Uuid(), nullable=True))
    op.add_column(
        "organizations",
        sa.Column("default_payment_processor", sa.String(), nullable=True),
    )
    op.create_foreign_key(
        "organizations_sandbox_of_id_fkey",
        "organizations",
        "organizations",
        ["sandbox_of_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(
        op.f("organizations_sandbox_identity_check"),
        "organizations",
        "sandbox_of_id IS NULL OR (sandbox_of_id <> id AND slug IS NULL "
        "AND external_id IS NULL AND platform_id IS NULL)",
    )
    op.create_index(
        "ix_organizations_sandbox_of_id",
        "organizations",
        ["sandbox_of_id"],
        unique=True,
        postgresql_where=sa.text("sandbox_of_id IS NOT NULL"),
    )
    op.execute("""
        CREATE FUNCTION enforce_organization_sandbox_parent() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                IF NEW.sandbox_of_id IS DISTINCT FROM OLD.sandbox_of_id THEN
                    RAISE EXCEPTION 'Sandbox ownership is immutable' USING ERRCODE = '23514';
                END IF;
            ELSIF NEW.sandbox_of_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM organizations
                WHERE id = NEW.sandbox_of_id AND sandbox_of_id IS NULL
            ) THEN
                RAISE EXCEPTION 'A sandbox requires a principal' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER organization_sandbox_parent
        BEFORE INSERT OR UPDATE OF sandbox_of_id ON organizations
        FOR EACH ROW EXECUTE FUNCTION enforce_organization_sandbox_parent()
    """)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("LOCK TABLE organizations IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM organizations WHERE sandbox_of_id IS NOT NULL) THEN
                RAISE EXCEPTION 'Cannot remove sandbox isolation while pairs exist';
            END IF;
        END
        $$
    """)
    op.execute("DROP TRIGGER organization_sandbox_parent ON organizations")
    op.execute("DROP FUNCTION enforce_organization_sandbox_parent()")
    op.drop_column("organizations", "sandbox_of_id")
    op.drop_column("organizations", "default_payment_processor")
