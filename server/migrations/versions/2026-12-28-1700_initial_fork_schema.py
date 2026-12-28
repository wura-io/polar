"""initial fork schema

Revision ID: 0275e999e67b
Revises:
Create Date: 2026-12-28 15:04:11.688679

"""

import sqlalchemy as sa
from alembic import op
from alembic_utils.pg_extension import PGExtension
from alembic_utils.pg_function import PGFunction
from alembic_utils.pg_trigger import PGTrigger
from sqlalchemy.dialects import postgresql

revision = "0275e999e67b"
down_revision = None
branch_labels: tuple[str] | None = None
depends_on: tuple[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")

    public_citext = PGExtension(schema="public", signature="citext")
    op.create_entity(public_citext)

    public_pg_trgm = PGExtension(schema="public", signature="pg_trgm")
    op.create_entity(public_pg_trgm)

    op.execute("CREATE SEQUENCE customer_short_id_seq START 1")
    public_generate_customer_short_id = PGFunction(
        schema="public",
        signature="generate_customer_short_id(creation_timestamp TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp())",
        definition="RETURNS bigint AS $$\n    DECLARE\n        our_epoch bigint := 1672531200000; -- 2023-01-01 in milliseconds\n        seq_id bigint;\n        now_millis bigint;\n        result bigint;\n    BEGIN\n        -- Get sequence number modulo 1024 (10 bits)\n        SELECT nextval('customer_short_id_seq') % 1024 INTO seq_id;\n\n        -- Use provided timestamp (defaults to clock_timestamp())\n        SELECT FLOOR(EXTRACT(EPOCH FROM creation_timestamp) * 1000) INTO now_millis;\n\n        -- 42 bits timestamp (milliseconds) | 10 bits sequence = 52 bits total\n        -- Capacity\\: 1,024 IDs per millisecond (over 1 million per second)\n        -- Combine\\: (timestamp - epoch) << 10 | sequence\n        result := (now_millis - our_epoch) << 10;\n        result := result | seq_id;\n\n        RETURN result;\n    END;\n    $$ LANGUAGE plpgsql",
    )
    op.create_entity(public_generate_customer_short_id)

    op.create_table(
        "backoffice_users",
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("provider_id", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("backoffice_users_pkey")),
    )
    op.create_index(
        op.f("ix_backoffice_users_created_at"),
        "backoffice_users",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_users_deleted_at"),
        "backoffice_users",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_backoffice_users_normalized_email",
        "backoffice_users",
        [sa.literal_column("lower(btrim(email))")],
        unique=True,
    )
    op.create_index(
        op.f("ix_backoffice_users_provider_id"),
        "backoffice_users",
        ["provider_id"],
        unique=True,
    )
    op.create_table(
        "checkout_products",
        sa.Column("checkout_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("order", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("checkout_products_pkey")),
        sa.UniqueConstraint(
            "checkout_id", "order", name=op.f("checkout_products_checkout_id_order_key")
        ),
        sa.UniqueConstraint(
            "checkout_id",
            "product_id",
            name=op.f("checkout_products_checkout_id_product_id_key"),
        ),
    )
    op.create_index(
        op.f("ix_checkout_products_created_at"),
        "checkout_products",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_checkout_products_deleted_at"),
        "checkout_products",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "checkouts",
        sa.Column("payment_processor", sa.String(), nullable=False),
        sa.Column("asaas_connection_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("client_secret", sa.String(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column(
            "payment_processor_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("payment_method_type", sa.String(), nullable=True),
        sa.Column("return_url", sa.String(), nullable=True),
        sa.Column("success_url", sa.String(), nullable=True),
        sa.Column("embed_origin", sa.String(), nullable=True),
        sa.Column("locale", sa.String(), nullable=True),
        sa.Column(
            "analytics_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "customer_signals",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("allow_discount_codes", sa.Boolean(), nullable=False),
        sa.Column("require_billing_address", sa.Boolean(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("seats", sa.Integer(), nullable=True),
        sa.Column("min_seats", sa.Integer(), nullable=True),
        sa.Column("max_seats", sa.Integer(), nullable=True),
        sa.Column("units", sa.Integer(), nullable=True),
        sa.Column("min_units", sa.Integer(), nullable=True),
        sa.Column("max_units", sa.Integer(), nullable=True),
        sa.Column("net_amount", sa.BigInteger(), nullable=False),
        sa.Column("allow_trial", sa.Boolean(), nullable=False),
        sa.Column("trial_end", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("product_price_id", sa.Uuid(), nullable=True),
        sa.Column("discount_id", sa.Uuid(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("is_business_customer", sa.Boolean(), nullable=False),
        sa.Column("external_customer_id", sa.String(), nullable=True),
        sa.Column("customer_name", sa.String(), nullable=True),
        sa.Column("customer_email", sa.String(), nullable=True),
        sa.Column("customer_ip_address", sa.String(), nullable=True),
        sa.Column("customer_billing_name", sa.String(), nullable=True),
        sa.Column(
            "customer_billing_address",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "customer_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("anonymized_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column(
            "trial_interval",
            sa.String(),
            nullable=True,
        ),
        sa.Column("trial_interval_count", sa.Integer(), nullable=True),
        sa.Column("trial_payment_setup_required", sa.Boolean(), nullable=True),
        sa.Column(
            "custom_field_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("checkouts_pkey")),
        postgresql_with={
            "autovacuum_vacuum_threshold": 1000,
            "autovacuum_vacuum_scale_factor": 0.01,
            "autovacuum_vacuum_insert_threshold": 1000,
            "autovacuum_vacuum_insert_scale_factor": 0.01,
            "autovacuum_analyze_threshold": 1000,
            "autovacuum_analyze_scale_factor": 0.02,
        },
    )
    op.create_index(
        op.f("ix_checkouts_client_secret"), "checkouts", ["client_secret"], unique=True
    )
    op.create_index(
        op.f("ix_checkouts_created_at"), "checkouts", ["created_at"], unique=False
    )
    op.create_index(
        "ix_checkouts_created_at_pending_anonymization",
        "checkouts",
        ["created_at"],
        unique=False,
        postgresql_where="anonymized_at IS NULL AND status = 'expired'",
    )
    op.create_index(
        "ix_checkouts_customer_id",
        "checkouts",
        ["customer_id"],
        unique=False,
        postgresql_where="customer_id IS NOT NULL",
    )
    op.create_index(
        op.f("ix_checkouts_deleted_at"), "checkouts", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_checkouts_expires_at"), "checkouts", ["expires_at"], unique=False
    )
    op.create_index(
        op.f("ix_checkouts_organization_id"),
        "checkouts",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_checkouts_organization_id_created_at",
        "checkouts",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_checkouts_payment_processor"),
        "checkouts",
        ["payment_processor"],
        unique=False,
    )
    op.create_index(
        "ix_checkouts_product_id",
        "checkouts",
        ["product_id"],
        unique=False,
        postgresql_where="product_id IS NOT NULL",
    )
    op.create_index(op.f("ix_checkouts_status"), "checkouts", ["status"], unique=False)
    op.create_index(
        op.f("ix_checkouts_subscription_id"),
        "checkouts",
        ["subscription_id"],
        unique=False,
    )
    op.create_table(
        "customers",
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column(
            "short_id",
            sa.BigInteger(),
            server_default=sa.text("generate_customer_short_id()"),
            nullable=False,
        ),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("email_verified", sa.Boolean(), nullable=False),
        sa.Column("stripe_customer_id", sa.String(), nullable=True),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("locale", sa.String(), nullable=True),
        sa.Column("billing_name", sa.String(), nullable=True),
        sa.Column(
            "billing_address",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "oauth_accounts", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("first_user_event_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("meters_dirtied_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("meters_updated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("invoice_next_number", sa.Integer(), nullable=False),
        sa.Column(
            "receipt_next_number", sa.Integer(), server_default="1", nullable=False
        ),
        sa.Column("credit_note_next_number", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("default_payment_method_id", sa.Uuid(), nullable=True),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("customers_pkey")),
        sa.UniqueConstraint(
            "organization_id",
            "external_id",
            name=op.f("customers_organization_id_external_id_key"),
        ),
        sa.UniqueConstraint(
            "organization_id",
            "short_id",
            name=op.f("customers_organization_id_short_id_key"),
        ),
    )
    op.create_index(
        "ix_customers_billing_name_trgm",
        "customers",
        ["billing_name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"billing_name": "gin_trgm_ops"},
    )
    op.create_index(
        op.f("ix_customers_created_at"), "customers", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_customers_default_payment_method_id"),
        "customers",
        ["default_payment_method_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customers_deleted_at"), "customers", ["deleted_at"], unique=False
    )
    op.create_index(
        "ix_customers_deleted_at_id",
        "customers",
        ["deleted_at", "id"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NOT NULL"),
    )
    op.create_index(
        "ix_customers_email_not_null",
        "customers",
        [sa.literal_column("lower(email)"), "deleted_at"],
        unique=False,
        postgresql_where=sa.text("email IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_customers_email_trgm",
        "customers",
        ["email"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"email": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_customers_external_id_pattern",
        "customers",
        ["external_id"],
        unique=False,
        postgresql_ops={"external_id": "text_pattern_ops"},
    )
    op.create_index(
        "ix_customers_external_id_trgm",
        "customers",
        ["external_id"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"external_id": "gin_trgm_ops"},
    )
    op.create_index(
        op.f("ix_customers_meters_dirtied_at"),
        "customers",
        ["meters_dirtied_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customers_meters_updated_at"),
        "customers",
        ["meters_updated_at"],
        unique=False,
    )
    op.create_index(
        "ix_customers_name_trgm",
        "customers",
        ["name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"name": "gin_trgm_ops"},
    )
    op.create_index(
        op.f("ix_customers_organization_id"),
        "customers",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_customers_organization_id_email_not_null",
        "customers",
        ["organization_id", sa.literal_column("lower(email)"), "deleted_at"],
        unique=True,
        postgresql_where=sa.text("email IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_customers_search_vector",
        "customers",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        op.f("ix_customers_short_id"), "customers", ["short_id"], unique=False
    )
    op.create_table(
        "email_logs",
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("processor", sa.String(), nullable=False),
        sa.Column("processor_id", sa.String(), nullable=True),
        sa.Column("to_email_addr", sa.String(), nullable=False),
        sa.Column("from_email_addr", sa.String(), nullable=False),
        sa.Column("from_name", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("email_template", sa.String(), nullable=True),
        sa.Column(
            "email_props", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column("deduplication_key", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("email_logs_pkey")),
    )
    op.create_index(
        op.f("ix_email_logs_created_at"), "email_logs", ["created_at"], unique=False
    )
    op.create_index(
        "ix_email_logs_deduplication_key",
        "email_logs",
        ["deduplication_key"],
        unique=False,
        postgresql_where="deduplication_key IS NOT NULL",
    )
    op.create_index(
        op.f("ix_email_logs_deleted_at"), "email_logs", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_email_logs_email_template"),
        "email_logs",
        ["email_template"],
        unique=False,
    )
    op.create_index(
        op.f("ix_email_logs_organization_id"),
        "email_logs",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_email_logs_processor_id"), "email_logs", ["processor_id"], unique=False
    )
    op.create_index(
        op.f("ix_email_logs_status"), "email_logs", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_email_logs_to_email_addr"),
        "email_logs",
        ["to_email_addr"],
        unique=False,
    )
    op.create_index(
        "ix_email_logs_to_email_addr_trgm",
        "email_logs",
        ["to_email_addr"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"to_email_addr": "gin_trgm_ops"},
    )
    op.create_table(
        "external_events",
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("handled_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("task_name", sa.String(), nullable=False),
        sa.Column("external_id", sa.String(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("external_events_pkey")),
        sa.UniqueConstraint(
            "source", "external_id", name=op.f("external_events_source_external_id_key")
        ),
    )
    op.create_index(
        op.f("ix_external_events_created_at"),
        "external_events",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_external_events_deleted_at"),
        "external_events",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_external_events_external_id"),
        "external_events",
        ["external_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_external_events_handled_at"),
        "external_events",
        ["handled_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_external_events_source"), "external_events", ["source"], unique=False
    )
    op.create_index(
        op.f("ix_external_events_task_name"),
        "external_events",
        ["task_name"],
        unique=False,
    )
    op.create_table(
        "payment_methods",
        sa.Column(
            "processor",
            sa.String(),
            nullable=False,
        ),
        sa.Column("processor_id", sa.String(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column(
            "method_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("payment_methods_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("payment_methods_pkey")),
        sa.UniqueConstraint(
            "processor",
            "processor_id",
            "customer_id",
            name=op.f("payment_methods_processor_processor_id_customer_id_key"),
        ),
    )
    op.create_index(
        op.f("ix_payment_methods_created_at"),
        "payment_methods",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payment_methods_customer_id"),
        "payment_methods",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payment_methods_deleted_at"),
        "payment_methods",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payment_methods_processor"),
        "payment_methods",
        ["processor"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payment_methods_processor_id"),
        "payment_methods",
        ["processor_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payment_methods_type"), "payment_methods", ["type"], unique=False
    )
    op.create_table(
        "platforms",
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("platforms_pkey")),
    )
    op.create_index(
        op.f("ix_platforms_created_at"), "platforms", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_platforms_deleted_at"), "platforms", ["deleted_at"], unique=False
    )
    op.create_table(
        "product_prices",
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("amount_type", sa.String(), nullable=False),
        sa.Column("price_currency", sa.String(length=3), nullable=False),
        sa.Column("is_archived", sa.Boolean(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("checkout_product_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("price_amount", sa.BigInteger(), nullable=True),
        sa.Column("minimum_amount", sa.BigInteger(), nullable=True),
        sa.Column("maximum_amount", sa.BigInteger(), nullable=True),
        sa.Column("preset_amount", sa.BigInteger(), nullable=True),
        sa.Column("unit_amount", sa.Numeric(precision=17, scale=12), nullable=True),
        sa.Column("cap_amount", sa.BigInteger(), nullable=True),
        sa.Column("meter_id", sa.Uuid(), nullable=True),
        sa.Column(
            "tiers",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("minimum_units", sa.BigInteger(), nullable=True),
        sa.Column("maximum_units", sa.BigInteger(), nullable=True),
        sa.Column(
            "unit_label",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(
            ["checkout_product_id"],
            ["checkout_products.id"],
            name=op.f("product_prices_checkout_product_id_fkey"),
            ondelete="set null",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("product_prices_pkey")),
    )
    op.create_index(
        op.f("ix_product_prices_amount_type"),
        "product_prices",
        ["amount_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_prices_checkout_product_id"),
        "product_prices",
        ["checkout_product_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_prices_created_at"),
        "product_prices",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_prices_deleted_at"),
        "product_prices",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_prices_meter_id"), "product_prices", ["meter_id"], unique=False
    )
    op.create_index(
        op.f("ix_product_prices_product_id"),
        "product_prices",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_prices_source"), "product_prices", ["source"], unique=False
    )
    op.create_table(
        "scheduled_crons",
        sa.Column("job_name", sa.String(), nullable=False),
        sa.Column("trigger", sa.String(), nullable=False),
        sa.Column("next_run_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("job_name", name=op.f("scheduled_crons_pkey")),
    )
    op.create_table(
        "staged_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("ingested_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("timestamp", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("external_customer_id", sa.String(), nullable=True),
        sa.Column("member_id", sa.Uuid(), nullable=True),
        sa.Column("external_member_id", sa.String(), nullable=True),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("pending_parent_external_id", sa.String(), nullable=True),
        sa.Column("event_type_id", sa.Uuid(), nullable=True),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("staged_events_pkey")),
        postgresql_with={
            "autovacuum_vacuum_scale_factor": 0,
            "autovacuum_vacuum_threshold": 10000,
            "autovacuum_vacuum_cost_delay": 0,
        },
    )
    op.create_index(
        "ix_staged_events_organization_id_external_id",
        "staged_events",
        ["organization_id", "external_id"],
        unique=True,
        postgresql_where="external_id IS NOT NULL",
    )
    op.create_index(
        "ix_staged_events_organization_id_timestamp",
        "staged_events",
        ["organization_id", "timestamp"],
        unique=False,
    )
    op.create_table(
        "subscriptions",
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("net_amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "recurring_interval",
            sa.String(),
            nullable=False,
        ),
        sa.Column("recurring_interval_count", sa.Integer(), nullable=False),
        sa.Column(
            "meter_interval",
            sa.String(),
            nullable=True,
        ),
        sa.Column("meter_interval_count", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("anchor_day", sa.SmallInteger(), nullable=False),
        sa.Column("current_period_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("current_period_end", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column(
            "current_meter_period_start", sa.TIMESTAMP(timezone=True), nullable=True
        ),
        sa.Column(
            "current_meter_period_end", sa.TIMESTAMP(timezone=True), nullable=True
        ),
        sa.Column("trial_start", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("trial_end", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False),
        sa.Column("canceled_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("started_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("ends_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("ended_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("past_due_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("pause_at_period_end", sa.Boolean(), nullable=False),
        sa.Column("paused_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("resumes_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("scheduler_locked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("payment_method_id", sa.Uuid(), nullable=True),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("discount_id", sa.Uuid(), nullable=True),
        sa.Column("discount_applied_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("checkout_id", sa.Uuid(), nullable=True),
        sa.Column("customer_cancellation_reason", sa.String(), nullable=True),
        sa.Column("customer_cancellation_comment", sa.Text(), nullable=True),
        sa.Column("seats", sa.Integer(), nullable=True),
        sa.Column("units", sa.Integer(), nullable=True),
        sa.Column(
            "custom_field_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["checkout_id"],
            ["checkouts.id"],
            name=op.f("subscriptions_checkout_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("subscriptions_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["payment_method_id"],
            ["payment_methods.id"],
            name=op.f("subscriptions_payment_method_id_fkey"),
            ondelete="set null",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("subscriptions_pkey")),
    )
    op.create_index(
        op.f("ix_subscriptions_canceled_at"),
        "subscriptions",
        ["canceled_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscriptions_checkout_id"),
        "subscriptions",
        ["checkout_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscriptions_created_at"),
        "subscriptions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_subscriptions_customer_id_status",
        "subscriptions",
        ["customer_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_subscriptions_cycle_schedule",
        "subscriptions",
        [sa.literal_column("LEAST(current_period_end, current_meter_period_end)")],
        unique=False,
        postgresql_where=sa.text(
            "scheduler_locked_at IS NULL AND status IN ('active', 'past_due', 'trialing') AND current_period_end IS NOT NULL"
        ),
    )
    op.create_index(
        op.f("ix_subscriptions_deleted_at"),
        "subscriptions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscriptions_discount_id"),
        "subscriptions",
        ["discount_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscriptions_ended_at"), "subscriptions", ["ended_at"], unique=False
    )
    op.create_index(
        op.f("ix_subscriptions_ends_at"), "subscriptions", ["ends_at"], unique=False
    )
    op.create_index(
        op.f("ix_subscriptions_organization_id"),
        "subscriptions",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscriptions_paused_at"), "subscriptions", ["paused_at"], unique=False
    )
    op.create_index(
        op.f("ix_subscriptions_payment_method_id"),
        "subscriptions",
        ["payment_method_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscriptions_product_id"),
        "subscriptions",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscriptions_recurring_interval"),
        "subscriptions",
        ["recurring_interval"],
        unique=False,
    )
    op.create_index(
        "ix_subscriptions_resume_schedule",
        "subscriptions",
        ["resumes_at"],
        unique=False,
        postgresql_where="scheduler_locked_at IS NULL AND status = 'paused' AND resumes_at IS NOT NULL",
    )
    op.create_index(
        op.f("ix_subscriptions_resumes_at"),
        "subscriptions",
        ["resumes_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscriptions_scheduler_locked_at"),
        "subscriptions",
        ["scheduler_locked_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscriptions_started_at"),
        "subscriptions",
        ["started_at"],
        unique=False,
    )
    op.create_index(
        "ix_subscriptions_status_current_period_end",
        "subscriptions",
        ["status", "current_period_end"],
        unique=False,
    )
    op.create_index(
        "ix_subscriptions_trial_ended_schedule",
        "subscriptions",
        ["ends_at"],
        unique=False,
        postgresql_where="scheduler_locked_at IS NULL AND status = 'trial_ended' AND ends_at IS NOT NULL",
    )
    op.create_table(
        "tasks",
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("queue_name", sa.String(), nullable=False),
        sa.Column("eta", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("debounce_key", sa.String(), nullable=True),
        sa.Column("debounce_deadline", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("tasks_pkey")),
    )
    op.create_index(op.f("ix_tasks_created_at"), "tasks", ["created_at"], unique=False)
    op.create_index(
        "ix_tasks_debounce_key",
        "tasks",
        ["debounce_key"],
        unique=True,
        postgresql_where=sa.text("debounce_key IS NOT NULL"),
    )
    op.create_index(op.f("ix_tasks_eta"), "tasks", ["eta"], unique=False)
    op.create_table(
        "users",
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("email_verified", sa.Boolean(), nullable=False),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column(
            "accepted_terms_of_service_at", sa.TIMESTAMP(timezone=True), nullable=True
        ),
        sa.Column("accepted_terms_of_service_ip", sa.String(), nullable=True),
        sa.Column("stripe_customer_id", sa.String(), nullable=True),
        sa.Column("resend_id", sa.String(), nullable=True),
        sa.Column("blocked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("meta", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("first_name", sa.String(), nullable=True),
        sa.Column("last_name", sa.String(), nullable=True),
        sa.Column("country", sa.String(length=2), nullable=True),
        sa.Column("date_of_birth", sa.Date(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("users_pkey")),
        sa.UniqueConstraint("resend_id", name=op.f("users_resend_id_key")),
        sa.UniqueConstraint(
            "stripe_customer_id", name=op.f("users_stripe_customer_id_key")
        ),
    )
    op.create_index(op.f("ix_users_created_at"), "users", ["created_at"], unique=False)
    op.create_index(op.f("ix_users_deleted_at"), "users", ["deleted_at"], unique=False)
    op.create_index(
        "ix_users_email_case_insensitive",
        "users",
        [sa.literal_column("lower(email)")],
        unique=True,
    )
    op.create_table(
        "authentication_sessions",
        sa.Column("token_identifier", sa.Text(), nullable=False),
        sa.Column("token_verifier", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column(
            "verified_factors", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "pending_factors",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("context", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["users.id"],
            name=op.f("authentication_sessions_identity_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("authentication_sessions_pkey")),
    )
    op.create_index(
        op.f("ix_authentication_sessions_created_at"),
        "authentication_sessions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_authentication_sessions_deleted_at"),
        "authentication_sessions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_authentication_sessions_expires_at"),
        "authentication_sessions",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_authentication_sessions_identity_id"),
        "authentication_sessions",
        ["identity_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_authentication_sessions_token_identifier"),
        "authentication_sessions",
        ["token_identifier"],
        unique=True,
    )
    op.create_table(
        "backoffice_authentication_sessions",
        sa.Column("token_identifier", sa.Text(), nullable=False),
        sa.Column("token_verifier", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column(
            "verified_factors", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "pending_factors",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("context", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["backoffice_users.id"],
            name=op.f("backoffice_authentication_sessions_identity_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "id", name=op.f("backoffice_authentication_sessions_pkey")
        ),
    )
    op.create_index(
        op.f("ix_backoffice_authentication_sessions_created_at"),
        "backoffice_authentication_sessions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_authentication_sessions_deleted_at"),
        "backoffice_authentication_sessions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_authentication_sessions_expires_at"),
        "backoffice_authentication_sessions",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_authentication_sessions_identity_id"),
        "backoffice_authentication_sessions",
        ["identity_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_authentication_sessions_token_identifier"),
        "backoffice_authentication_sessions",
        ["token_identifier"],
        unique=True,
    )
    op.create_table(
        "backoffice_user_items",
        sa.Column("backoffice_user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.String(length=64),
            nullable=False,
        ),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column(
            "data",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["backoffice_user_id"],
            ["backoffice_users.id"],
            name=op.f("backoffice_user_items_backoffice_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("backoffice_user_items_pkey")),
        sa.UniqueConstraint(
            "backoffice_user_id",
            "kind",
            "key",
            name=op.f("backoffice_user_items_backoffice_user_id_kind_key_key"),
        ),
    )
    op.create_index(
        op.f("ix_backoffice_user_items_created_at"),
        "backoffice_user_items",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_user_items_deleted_at"),
        "backoffice_user_items",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "backoffice_user_sessions",
        sa.Column("token_hash", sa.String(length=80), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["backoffice_users.id"],
            name=op.f("backoffice_user_sessions_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("backoffice_user_sessions_pkey")),
        sa.UniqueConstraint(
            "token_hash", name=op.f("backoffice_user_sessions_token_hash_key")
        ),
    )
    op.create_index(
        op.f("ix_backoffice_user_sessions_created_at"),
        "backoffice_user_sessions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_user_sessions_deleted_at"),
        "backoffice_user_sessions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_user_sessions_expires_at"),
        "backoffice_user_sessions",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_user_sessions_user_id"),
        "backoffice_user_sessions",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "backup_codes_enrollments",
        sa.Column(
            "codes_hashes", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "used_codes_hashes", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("identity_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["users.id"],
            name=op.f("backup_codes_enrollments_identity_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("backup_codes_enrollments_pkey")),
        sa.UniqueConstraint(
            "identity_id", name=op.f("backup_codes_enrollments_identity_id_key")
        ),
    )
    op.create_index(
        op.f("ix_backup_codes_enrollments_created_at"),
        "backup_codes_enrollments",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backup_codes_enrollments_deleted_at"),
        "backup_codes_enrollments",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "customer_sessions",
        sa.Column("token", sa.String(length=80), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("return_url", sa.String(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("customer_sessions_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("customer_sessions_pkey")),
        sa.UniqueConstraint("token", name=op.f("customer_sessions_token_key")),
    )
    op.create_index(
        op.f("ix_customer_sessions_created_at"),
        "customer_sessions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_sessions_customer_id"),
        "customer_sessions",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_sessions_deleted_at"),
        "customer_sessions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_sessions_expires_at"),
        "customer_sessions",
        ["expires_at"],
        unique=False,
    )
    op.create_table(
        "email_verification",
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("email_verification_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("email_verification_pkey")),
    )
    op.create_index(
        op.f("ix_email_verification_created_at"),
        "email_verification",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_email_verification_deleted_at"),
        "email_verification",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_email_verification_expires_at"),
        "email_verification",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_email_verification_token_hash"),
        "email_verification",
        ["token_hash"],
        unique=False,
    )
    op.create_table(
        "notification_recipients",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("platform", sa.String(), nullable=False),
        sa.Column("expo_push_token", sa.String(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("notification_recipients_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("notification_recipients_pkey")),
    )
    op.create_index(
        op.f("ix_notification_recipients_created_at"),
        "notification_recipients",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notification_recipients_deleted_at"),
        "notification_recipients",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_notification_recipients_expo_push_token",
        "notification_recipients",
        ["user_id", "expo_push_token", "deleted_at"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_table(
        "notifications",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("notifications_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("notifications_pkey")),
    )
    op.create_index(
        op.f("ix_notifications_created_at"),
        "notifications",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_notifications_deleted_at"),
        "notifications",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_notifications_user_id_created_at",
        "notifications",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "oauth2_states",
        sa.Column("token_identifier", sa.Text(), nullable=False),
        sa.Column("token_verifier", sa.Text(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("code_verifier", sa.String(), nullable=True),
        sa.Column("nonce", sa.String(), nullable=True),
        sa.Column("redirect_uri", sa.String(), nullable=False),
        sa.Column("scope", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("context", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("identity_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["users.id"],
            name=op.f("oauth2_states_identity_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("oauth2_states_pkey")),
    )
    op.create_index(
        op.f("ix_oauth2_states_created_at"),
        "oauth2_states",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_states_deleted_at"),
        "oauth2_states",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_states_expires_at"),
        "oauth2_states",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_states_identity_id"),
        "oauth2_states",
        ["identity_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_states_token_identifier"),
        "oauth2_states",
        ["token_identifier"],
        unique=True,
    )
    op.create_table(
        "oauth_accounts",
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column(
            "access_token_encrypted",
            sa.Text(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.Integer(), nullable=True),
        sa.Column(
            "refresh_token_encrypted",
            sa.Text(),
            nullable=True,
        ),
        sa.Column("refresh_token_expires_at", sa.Integer(), nullable=True),
        sa.Column("account_id", sa.String(length=320), nullable=False),
        sa.Column("account_email", sa.String(length=320), nullable=False),
        sa.Column("account_username", sa.String(length=320), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("oauth_accounts_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("oauth_accounts_pkey")),
        sa.UniqueConstraint(
            "platform",
            "account_id",
            name=op.f("oauth_accounts_platform_account_id_key"),
        ),
    )
    op.create_index(
        "idx_user_id_platform", "oauth_accounts", ["user_id", "platform"], unique=False
    )
    op.create_index(
        op.f("ix_oauth_accounts_created_at"),
        "oauth_accounts",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth_accounts_deleted_at"),
        "oauth_accounts",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "organizations",
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("slug", postgresql.CITEXT(), nullable=True),
        sa.Column(
            "slug_history",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("platform_id", sa.Uuid(), nullable=True),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("avatar_url", sa.String(), nullable=True),
        sa.Column("email", sa.String(), nullable=True),
        sa.Column("website", sa.String(), nullable=True),
        sa.Column("socials", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("details_submitted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("customer_invoice_prefix", sa.String(), nullable=False),
        sa.Column("customer_invoice_next_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("status_updated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("support_tier", sa.Integer(), nullable=True),
        sa.Column("internal_notes", sa.Text(), nullable=True),
        sa.Column("onboarded_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "capabilities", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("country", sa.String(length=2), nullable=True),
        sa.Column(
            "profile_settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "subscription_settings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "order_settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "customer_email_settings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "customer_portal_settings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "checkout_settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "dispute_settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "embed_hosts", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "legal_entity", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "feature_settings", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("products_limit", sa.Integer(), nullable=False),
        sa.Column("benefits_limit", sa.Integer(), nullable=False),
        sa.Column("sso_enforced", sa.Boolean(), nullable=False),
        sa.Column("default_presentment_currency", sa.String(length=3), nullable=False),
        sa.Column("bio", sa.String(), nullable=True),
        sa.Column("company", sa.String(), nullable=True),
        sa.Column("blog", sa.String(), nullable=True),
        sa.Column("location", sa.String(), nullable=True),
        sa.Column("twitter_username", sa.String(), nullable=True),
        sa.Column(
            "rate_limit_group",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["platform_id"],
            ["platforms.id"],
            name=op.f("organizations_platform_id_fkey"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("organizations_pkey")),
    )
    op.create_index(
        op.f("ix_organizations_created_at"),
        "organizations",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organizations_deleted_at"),
        "organizations",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_organizations_email_trgm",
        "organizations",
        ["email"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"email": "gin_trgm_ops"},
    )
    op.create_index(
        op.f("ix_organizations_name"), "organizations", ["name"], unique=False
    )
    op.create_index(
        "ix_organizations_name_trgm",
        "organizations",
        ["name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"name": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_organizations_platform_id_external_id",
        "organizations",
        ["platform_id", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_organizations_platform_id_slug",
        "organizations",
        ["platform_id", "slug"],
        unique=True,
        postgresql_where=sa.text("slug IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_organizations_slug_history",
        "organizations",
        ["slug_history"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"slug_history": "jsonb_path_ops"},
    )
    op.create_index(
        "ix_organizations_slug_trgm",
        "organizations",
        [sa.literal_column("(slug::text) gin_trgm_ops")],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_organizations_status_priority",
        "organizations",
        [
            sa.literal_column("status DESC"),
            sa.literal_column("status_updated_at ASC NULLS FIRST"),
        ],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "payment_recovery_sessions",
        sa.Column("token", sa.String(length=80), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("proof_nonce", sa.String(), nullable=False),
        sa.Column("proof_expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("payment_method_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["payment_method_id"],
            ["payment_methods.id"],
            name=op.f("payment_recovery_sessions_payment_method_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("payment_recovery_sessions_pkey")),
        sa.UniqueConstraint(
            "proof_nonce", name=op.f("payment_recovery_sessions_proof_nonce_key")
        ),
        sa.UniqueConstraint("token", name=op.f("payment_recovery_sessions_token_key")),
    )
    op.create_index(
        op.f("ix_payment_recovery_sessions_expires_at"),
        "payment_recovery_sessions",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payment_recovery_sessions_payment_method_id"),
        "payment_recovery_sessions",
        ["payment_method_id"],
        unique=False,
    )
    op.create_table(
        "personal_access_tokens",
        sa.Column("token", sa.String(length=80), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("comment", sa.String(), nullable=False),
        sa.Column("last_used_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("personal_access_tokens_user_id_fkey")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("personal_access_tokens_pkey")),
        sa.UniqueConstraint("token", name=op.f("personal_access_tokens_token_key")),
    )
    op.create_index(
        op.f("ix_personal_access_tokens_created_at"),
        "personal_access_tokens",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_personal_access_tokens_deleted_at"),
        "personal_access_tokens",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_personal_access_tokens_expires_at"),
        "personal_access_tokens",
        ["expires_at"],
        unique=False,
    )
    op.create_table(
        "subscription_product_prices",
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("product_price_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["product_price_id"],
            ["product_prices.id"],
            name=op.f("subscription_product_prices_product_price_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("subscription_product_prices_subscription_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "subscription_id",
            "product_price_id",
            "id",
            name=op.f("subscription_product_prices_pkey"),
        ),
    )
    op.create_index(
        op.f("ix_subscription_product_prices_created_at"),
        "subscription_product_prices",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscription_product_prices_deleted_at"),
        "subscription_product_prices",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "totp_enrollments",
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column(
            "secret_encrypted",
            sa.Text(),
            nullable=False,
        ),
        sa.Column("algorithm", sa.String(), nullable=False),
        sa.Column("code_length", sa.SmallInteger(), nullable=False),
        sa.Column("time_step", sa.Integer(), nullable=False),
        sa.Column("last_verified_time_step", sa.Integer(), nullable=True),
        sa.Column("identity_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["users.id"],
            name=op.f("totp_enrollments_identity_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("totp_enrollments_pkey")),
        sa.UniqueConstraint(
            "identity_id", name=op.f("totp_enrollments_identity_id_key")
        ),
    )
    op.create_index(
        op.f("ix_totp_enrollments_created_at"),
        "totp_enrollments",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_totp_enrollments_deleted_at"),
        "totp_enrollments",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "user_notifications",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("last_read_notification_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("user_notifications_user_id_fkey")
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("user_notifications_pkey")),
    )
    op.create_table(
        "user_sessions",
        sa.Column("token", sa.String(length=80), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("user_agent", sa.Text(), nullable=False),
        sa.Column(
            "scopes",
            postgresql.ARRAY(sa.String()),
            nullable=False,
        ),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("user_sessions_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("user_sessions_pkey")),
        sa.UniqueConstraint("token", name=op.f("user_sessions_token_key")),
    )
    op.create_index(
        op.f("ix_user_sessions_created_at"),
        "user_sessions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_user_sessions_deleted_at"),
        "user_sessions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_user_sessions_expires_at"),
        "user_sessions",
        ["expires_at"],
        unique=False,
    )
    op.create_table(
        "agents",
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("claim_email", sa.String(length=320), nullable=True),
        sa.Column("claim_token_hash", sa.String(length=80), nullable=True),
        sa.Column("claim_token_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("claim_link_token_hash", sa.String(length=80), nullable=True),
        sa.Column("claim_code_hash", sa.String(length=80), nullable=True),
        sa.Column("claim_expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("claim_polled_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("claimed_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("claimed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["claimed_by_user_id"],
            ["users.id"],
            name=op.f("agents_claimed_by_user_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("agents_organization_id_fkey"),
            ondelete="set null",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("agents_pkey")),
        sa.UniqueConstraint(
            "claim_link_token_hash", name=op.f("agents_claim_link_token_hash_key")
        ),
        sa.UniqueConstraint(
            "claim_token_hash", name=op.f("agents_claim_token_hash_key")
        ),
        sa.UniqueConstraint("organization_id", name=op.f("agents_organization_id_key")),
    )
    op.create_index(
        op.f("ix_agents_claimed_by_user_id"),
        "agents",
        ["claimed_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_agents_created_at"), "agents", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_agents_deleted_at"), "agents", ["deleted_at"], unique=False
    )
    op.create_table(
        "asaas_connections",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "environment",
            sa.String(),
            nullable=False,
        ),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column(
            "api_key_encrypted",
            sa.Text(),
            nullable=False,
        ),
        sa.Column(
            "webhook_secret_encrypted",
            sa.Text(),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("asaas_connections_organization_id_fkey"),
            ondelete="restrict",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("asaas_connections_pkey")),
        sa.UniqueConstraint(
            "environment",
            "account_id",
            name=op.f("asaas_connections_environment_account_id_key"),
        ),
    )
    op.create_index(
        "ix_asaas_connections_active",
        "asaas_connections",
        ["organization_id", "environment"],
        unique=True,
        postgresql_where=sa.text("enabled AND deleted_at IS NULL"),
    )
    op.create_index(
        op.f("ix_asaas_connections_created_at"),
        "asaas_connections",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_asaas_connections_deleted_at"),
        "asaas_connections",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "catalogs",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("version_hash", sa.String(length=64), nullable=True),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("published_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("settings", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("catalogs_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["catalogs.id"],
            name=op.f("catalogs_parent_id_fkey"),
            ondelete="set null",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("catalogs_pkey")),
        sa.UniqueConstraint(
            "organization_id",
            "version_hash",
            name=op.f("catalogs_organization_id_version_hash_key"),
        ),
    )
    op.create_index(
        op.f("ix_catalogs_created_at"), "catalogs", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_catalogs_deleted_at"), "catalogs", ["deleted_at"], unique=False
    )
    op.create_index(
        "ix_catalogs_organization_id_live",
        "catalogs",
        ["organization_id"],
        unique=True,
        postgresql_where=sa.text("status = 'live' AND deleted_at IS NULL"),
    )
    op.create_index(
        op.f("ix_catalogs_parent_id"), "catalogs", ["parent_id"], unique=False
    )
    op.create_table(
        "customer_email_verifications",
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("customer_email_verifications_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("customer_email_verifications_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("customer_email_verifications_pkey")),
    )
    op.create_index(
        op.f("ix_customer_email_verifications_created_at"),
        "customer_email_verifications",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_email_verifications_customer_id"),
        "customer_email_verifications",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_email_verifications_deleted_at"),
        "customer_email_verifications",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_email_verifications_expires_at"),
        "customer_email_verifications",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_email_verifications_token_hash"),
        "customer_email_verifications",
        ["token_hash"],
        unique=True,
    )
    op.create_table(
        "discord_guild_connections",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("guild_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("discord_guild_connections_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("discord_guild_connections_user_id_fkey"),
            ondelete="set null",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("discord_guild_connections_pkey")),
    )
    op.create_index(
        op.f("ix_discord_guild_connections_created_at"),
        "discord_guild_connections",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_discord_guild_connections_deleted_at"),
        "discord_guild_connections",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_discord_guild_connections_guild_id"),
        "discord_guild_connections",
        ["guild_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_discord_guild_connections_organization_id"),
        "discord_guild_connections",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_discord_guild_connections_organization_id_guild_id",
        "discord_guild_connections",
        ["organization_id", "guild_id"],
        unique=True,
        postgresql_where="deleted_at IS NULL",
    )
    op.create_index(
        op.f("ix_discord_guild_connections_user_id"),
        "discord_guild_connections",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "discounts",
        sa.Column("name", postgresql.CITEXT(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("code", sa.String(), nullable=True),
        sa.Column("starts_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("ends_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("max_redemptions", sa.Integer(), nullable=True),
        sa.Column("max_redemptions_per_customer", sa.Integer(), nullable=True),
        sa.Column("duration", sa.String(), nullable=False),
        sa.Column("duration_in_months", sa.Integer(), nullable=True),
        sa.Column("redemptions_count", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("amounts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("basis_points", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("discounts_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("discounts_pkey")),
    )
    op.create_index(op.f("ix_discounts_code"), "discounts", ["code"], unique=False)
    op.create_index(
        "ix_discounts_code_uniqueness",
        "discounts",
        ["organization_id", sa.literal_column("lower(code)")],
        unique=True,
        postgresql_where="deleted_at IS NULL",
    )
    op.create_index(
        op.f("ix_discounts_created_at"), "discounts", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_discounts_deleted_at"), "discounts", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_discounts_organization_id"),
        "discounts",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "email_otps",
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=True),
        sa.Column("authentication_session_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["authentication_session_id"],
            ["authentication_sessions.id"],
            name=op.f("email_otps_authentication_session_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["users.id"],
            name=op.f("email_otps_identity_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("email_otps_pkey")),
    )
    op.create_index(
        op.f("ix_email_otps_authentication_session_id"),
        "email_otps",
        ["authentication_session_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_email_otps_created_at"), "email_otps", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_email_otps_deleted_at"), "email_otps", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_email_otps_expires_at"), "email_otps", ["expires_at"], unique=False
    )
    op.create_index(
        op.f("ix_email_otps_identity_id"), "email_otps", ["identity_id"], unique=False
    )
    op.create_table(
        "event_sequences",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("last_sequence", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("event_sequences_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("organization_id", name=op.f("event_sequences_pkey")),
    )
    op.create_table(
        "event_types",
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("label_property_selector", sa.String(length=256), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("event_types_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("event_types_pkey")),
        sa.UniqueConstraint(
            "name", "organization_id", name="event_types_name_organization_id_key"
        ),
    )
    op.create_index(
        op.f("ix_event_types_created_at"), "event_types", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_event_types_deleted_at"), "event_types", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_event_types_organization_id"),
        "event_types",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "feedbacks",
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "client_context", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("internal_note", sa.Text(), nullable=True),
        sa.Column("support_thread_url", sa.String(length=2048), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("feedbacks_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("feedbacks_user_id_fkey"),
            ondelete="restrict",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("feedbacks_pkey")),
    )
    op.create_index(
        op.f("ix_feedbacks_created_at"), "feedbacks", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_feedbacks_deleted_at"), "feedbacks", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_feedbacks_organization_id"),
        "feedbacks",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_feedbacks_status_created_at",
        "feedbacks",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_feedbacks_user_id_created_at",
        "feedbacks",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "files",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("version", sa.String(), nullable=True),
        sa.Column("path", sa.String(), nullable=False),
        sa.Column("mime_type", sa.String(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("service", sa.String(), nullable=False),
        sa.Column("last_modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("storage_version", sa.String(), nullable=True),
        sa.Column("checksum_etag", sa.String(), nullable=True),
        sa.Column("checksum_sha256_base64", sa.String(), nullable=True),
        sa.Column("checksum_sha256_hex", sa.String(), nullable=True),
        sa.Column("is_uploaded", sa.Boolean(), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("flagged_malicious_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "flagged_malicious_details",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("files_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("files_pkey")),
    )
    op.create_index(op.f("ix_files_created_at"), "files", ["created_at"], unique=False)
    op.create_index(op.f("ix_files_deleted_at"), "files", ["deleted_at"], unique=False)
    op.create_index(
        op.f("ix_files_organization_id"), "files", ["organization_id"], unique=False
    )
    op.create_index(op.f("ix_files_path"), "files", ["path"], unique=False)
    op.create_table(
        "members",
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column(
            "oauth_accounts", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("members_customer_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("members_organization_id_fkey"),
            ondelete="restrict",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("members_pkey")),
    )
    op.create_index(
        op.f("ix_members_created_at"), "members", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_members_customer_id"), "members", ["customer_id"], unique=False
    )
    op.create_index(
        op.f("ix_members_deleted_at"), "members", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_members_organization_id"), "members", ["organization_id"], unique=False
    )
    op.create_index(
        "ix_members_organization_id_lower_email_active",
        "members",
        ["organization_id", sa.literal_column("lower(email)")],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "members_customer_id_email_case_insensitive_active_key",
        "members",
        ["customer_id", sa.literal_column("lower(email)")],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "members_customer_id_external_id_active_key",
        "members",
        ["customer_id", "external_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND external_id IS NOT NULL"),
    )
    op.create_index(
        "members_customer_id_owner_active_key",
        "members",
        ["customer_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND role = 'owner'"),
    )
    op.create_table(
        "metric_dashboards",
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("metric_dashboards_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("metric_dashboards_pkey")),
    )
    op.create_index(
        op.f("ix_metric_dashboards_created_at"),
        "metric_dashboards",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_metric_dashboards_deleted_at"),
        "metric_dashboards",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_metric_dashboards_organization_id"),
        "metric_dashboards",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "oauth2_grants",
        sa.Column("client_id", sa.String(length=52), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("oauth2_grants_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("oauth2_grants_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("oauth2_grants_pkey")),
        sa.UniqueConstraint(
            "client_id",
            "organization_id",
            name=op.f("oauth2_grants_client_id_organization_id_key"),
        ),
        sa.UniqueConstraint(
            "client_id", "user_id", name=op.f("oauth2_grants_client_id_user_id_key")
        ),
    )
    op.create_index(
        op.f("ix_oauth2_grants_client_id"), "oauth2_grants", ["client_id"], unique=False
    )
    op.create_index(
        op.f("ix_oauth2_grants_created_at"),
        "oauth2_grants",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_grants_deleted_at"),
        "oauth2_grants",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_grants_organization_id"),
        "oauth2_grants",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_grants_user_id"), "oauth2_grants", ["user_id"], unique=False
    )
    op.create_table(
        "organization_access_tokens",
        sa.Column("token", sa.String(length=80), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("comment", sa.String(), nullable=False),
        sa.Column("last_used_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("organization_access_tokens_organization_id_fkey"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("organization_access_tokens_pkey")),
        sa.UniqueConstraint("token", name=op.f("organization_access_tokens_token_key")),
    )
    op.create_index(
        op.f("ix_organization_access_tokens_created_at"),
        "organization_access_tokens",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_access_tokens_deleted_at"),
        "organization_access_tokens",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_access_tokens_expires_at"),
        "organization_access_tokens",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_access_tokens_organization_id"),
        "organization_access_tokens",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "organization_domains",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("domain", postgresql.CITEXT(), nullable=False),
        sa.Column("verified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("verification_record_value", sa.String(), nullable=True),
        sa.Column("verification_lost_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("organization_domains_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("organization_domains_pkey")),
    )
    op.create_index(
        op.f("ix_organization_domains_created_at"),
        "organization_domains",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_domains_deleted_at"),
        "organization_domains",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_organization_domains_domain_verified",
        "organization_domains",
        ["domain"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND verified_at IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_organization_domains_organization_id"),
        "organization_domains",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_organization_domains_organization_id_domain",
        "organization_domains",
        ["organization_id", "domain"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "organization_emails",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("code_hash", sa.String(), nullable=True),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("verified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("organization_emails_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("organization_emails_pkey")),
    )
    op.create_index(
        op.f("ix_organization_emails_created_at"),
        "organization_emails",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_emails_deleted_at"),
        "organization_emails",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_organization_emails_email_lower",
        "organization_emails",
        [sa.literal_column("lower(email)")],
        unique=False,
    )
    op.create_index(
        "ix_organization_emails_organization_id_created_at",
        "organization_emails",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "organization_invitations",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("inviter_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["inviter_id"],
            ["users.id"],
            name=op.f("organization_invitations_inviter_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("organization_invitations_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("organization_invitations_pkey")),
        sa.UniqueConstraint(
            "token_hash", name=op.f("organization_invitations_token_hash_key")
        ),
    )
    op.create_index(
        op.f("ix_organization_invitations_created_at"),
        "organization_invitations",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_invitations_deleted_at"),
        "organization_invitations",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_invitations_organization_id"),
        "organization_invitations",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_organization_invitations_pending_email",
        "organization_invitations",
        ["organization_id", "email"],
        unique=True,
        postgresql_where="accepted_at IS NULL AND deleted_at IS NULL",
    )
    op.create_table(
        "organization_sso_connections",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column(
            "configuration", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "client_secret_encrypted",
            sa.Text(),
            nullable=True,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("organization_sso_connections_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("organization_sso_connections_pkey")),
    )
    op.create_index(
        op.f("ix_organization_sso_connections_created_at"),
        "organization_sso_connections",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_sso_connections_deleted_at"),
        "organization_sso_connections",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_sso_connections_organization_id"),
        "organization_sso_connections",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "reducers",
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("filter", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "aggregation",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("reducers_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("reducers_pkey")),
    )
    op.create_index(
        op.f("ix_reducers_deleted_at"), "reducers", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_reducers_organization_id"),
        "reducers",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "slack_apps",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=35), nullable=False),
        sa.Column("slack_app_id", sa.String(length=32), nullable=True),
        sa.Column("client_id", sa.String(length=255), nullable=True),
        sa.Column(
            "client_secret_encrypted",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "signing_secret_encrypted",
            sa.Text(),
            nullable=True,
        ),
        sa.Column("team_id", sa.String(length=32), nullable=True),
        sa.Column("team_name", sa.String(length=255), nullable=True),
        sa.Column("bot_user_id", sa.String(length=32), nullable=True),
        sa.Column(
            "bot_token_encrypted",
            sa.Text(),
            nullable=True,
        ),
        sa.Column("authed_user_id", sa.String(length=32), nullable=True),
        sa.Column("scopes", postgresql.ARRAY(sa.String()), nullable=True),
        sa.Column("installed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("slack_apps_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("slack_apps_pkey")),
        sa.UniqueConstraint("slack_app_id", name=op.f("slack_apps_slack_app_id_key")),
    )
    op.create_index(
        op.f("ix_slack_apps_created_at"), "slack_apps", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_slack_apps_deleted_at"), "slack_apps", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_slack_apps_organization_id"),
        "slack_apps",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_slack_apps_team_id"), "slack_apps", ["team_id"], unique=False
    )
    op.create_table(
        "user_organizations",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column(
            "notification_settings",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("user_organizations_organization_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("user_organizations_user_id_fkey")
        ),
        sa.PrimaryKeyConstraint(
            "user_id", "organization_id", name=op.f("user_organizations_pkey")
        ),
    )
    op.create_index(
        op.f("ix_user_organizations_created_at"),
        "user_organizations",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_user_organizations_deleted_at"),
        "user_organizations",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_user_organizations_owner_per_org",
        "user_organizations",
        ["organization_id"],
        unique=True,
        postgresql_where="role = 'owner' AND deleted_at IS NULL",
    )
    op.create_table(
        "user_session_organizations",
        sa.Column("user_session_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("user_session_organizations_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["user_session_id"],
            ["user_sessions.id"],
            name=op.f("user_session_organizations_user_session_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "user_session_id",
            "organization_id",
            name=op.f("user_session_organizations_pkey"),
        ),
    )
    op.create_table(
        "webhook_endpoints",
        sa.Column("url", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("format", sa.String(), nullable=False),
        sa.Column(
            "secret_encrypted",
            sa.Text(),
            nullable=False,
        ),
        sa.Column("secret_generated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("events", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("api_version", sa.CHAR(length=7), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("platform_id", sa.Uuid(), nullable=True),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(organization_id IS NULL) <> (platform_id IS NULL)",
            name=op.f("webhook_endpoints_single_owner_check"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("webhook_endpoints_organization_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["platform_id"],
            ["platforms.id"],
            name=op.f("webhook_endpoints_platform_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("webhook_endpoints_pkey")),
    )
    op.create_index(
        op.f("ix_webhook_endpoints_created_at"),
        "webhook_endpoints",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_webhook_endpoints_deleted_at"),
        "webhook_endpoints",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_endpoints_mcp_subscription",
        "webhook_endpoints",
        ["organization_id", "url", "events"],
        unique=True,
        postgresql_where=sa.text("format = 'mcp' AND deleted_at IS NULL"),
    )
    op.create_index(
        op.f("ix_webhook_endpoints_organization_id"),
        "webhook_endpoints",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_endpoints_organization_id_external_id",
        "webhook_endpoints",
        ["organization_id", "external_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND external_id IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_webhook_endpoints_platform_id"),
        "webhook_endpoints",
        ["platform_id"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_endpoints_platform_id_external_id",
        "webhook_endpoints",
        ["platform_id", "external_id"],
        unique=True,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND external_id IS NOT NULL AND platform_id IS NOT NULL"
        ),
    )
    op.create_table(
        "asaas_card_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("asaas_customer_id", sa.String(), nullable=False),
        sa.Column(
            "token_encrypted",
            sa.Text(),
            nullable=False,
        ),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["connection_id"],
            ["asaas_connections.id"],
            name=op.f("asaas_card_tokens_connection_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["id"],
            ["payment_methods.id"],
            name=op.f("asaas_card_tokens_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("asaas_card_tokens_pkey")),
    )
    op.create_index(
        op.f("ix_asaas_card_tokens_created_at"),
        "asaas_card_tokens",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_asaas_card_tokens_deleted_at"),
        "asaas_card_tokens",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "backoffice_notes",
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("feedback_id", sa.Uuid(), nullable=True),
        sa.Column("author_id", sa.Uuid(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "num_nonnulls(organization_id, feedback_id) = 1",
            name=op.f("backoffice_notes_single_subject_check"),
        ),
        sa.ForeignKeyConstraint(
            ["author_id"],
            ["backoffice_users.id"],
            name=op.f("backoffice_notes_author_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["feedback_id"],
            ["feedbacks.id"],
            name=op.f("backoffice_notes_feedback_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("backoffice_notes_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("backoffice_notes_pkey")),
    )
    op.create_index(
        op.f("ix_backoffice_notes_created_at"),
        "backoffice_notes",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_notes_deleted_at"),
        "backoffice_notes",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_notes_feedback_id"),
        "backoffice_notes",
        ["feedback_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_backoffice_notes_organization_id"),
        "backoffice_notes",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "benefits",
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("selectable", sa.Boolean(), nullable=False),
        sa.Column("deletable", sa.Boolean(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("catalog_id", sa.Uuid(), nullable=True),
        sa.Column(
            "is_current", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "properties", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "visibility",
            sa.String(),
            nullable=False,
        ),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["catalog_id"],
            ["catalogs.id"],
            name=op.f("benefits_catalog_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("benefits_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("benefits_pkey")),
    )
    op.create_index(
        op.f("ix_benefits_created_at"), "benefits", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_benefits_deleted_at"), "benefits", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_benefits_organization_id"),
        "benefits",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_benefits_organization_id_external_id",
        "benefits",
        ["organization_id", "external_id"],
        unique=True,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND external_id IS NOT NULL AND is_current"
        ),
    )
    op.create_index(
        "ix_benefits_search_vector",
        "benefits",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(op.f("ix_benefits_type"), "benefits", ["type"], unique=False)
    op.create_table(
        "catalog_migrations",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("catalog_id", sa.Uuid(), nullable=False),
        sa.Column("customer_ids", postgresql.ARRAY(sa.Uuid()), nullable=True),
        sa.Column("subscriptions_count", sa.Integer(), nullable=False),
        sa.Column("customers_count", sa.Integer(), nullable=False),
        sa.Column("last_subscription_id", sa.Uuid(), nullable=True),
        sa.Column(
            "subscriptions_completed_at", sa.TIMESTAMP(timezone=True), nullable=True
        ),
        sa.Column("last_customer_id", sa.Uuid(), nullable=True),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["catalog_id"],
            ["catalogs.id"],
            name=op.f("catalog_migrations_catalog_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("catalog_migrations_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("catalog_migrations_pkey")),
    )
    op.create_index(
        op.f("ix_catalog_migrations_catalog_id"),
        "catalog_migrations",
        ["catalog_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_migrations_created_at"),
        "catalog_migrations",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_migrations_deleted_at"),
        "catalog_migrations",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_migrations_organization_id"),
        "catalog_migrations",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_catalog_migrations_organization_id_running",
        "catalog_migrations",
        ["organization_id"],
        unique=True,
        postgresql_where=sa.text("completed_at IS NULL AND deleted_at IS NULL"),
    )
    op.create_table(
        "checkout_links",
        sa.Column("payment_processor", sa.String(), nullable=False),
        sa.Column("client_secret", sa.String(), nullable=False),
        sa.Column("success_url", sa.String(), nullable=True),
        sa.Column("return_url", sa.String(), nullable=True),
        sa.Column("label", sa.String(), nullable=True),
        sa.Column("allow_discount_codes", sa.Boolean(), nullable=False),
        sa.Column("require_billing_address", sa.Boolean(), nullable=False),
        sa.Column("seats", sa.Integer(), nullable=True),
        sa.Column("units", sa.Integer(), nullable=True),
        sa.Column("discount_id", sa.Uuid(), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "trial_interval",
            sa.String(),
            nullable=True,
        ),
        sa.Column("trial_interval_count", sa.Integer(), nullable=True),
        sa.Column("trial_payment_setup_required", sa.Boolean(), nullable=True),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["discount_id"],
            ["discounts.id"],
            name=op.f("checkout_links_discount_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("checkout_links_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("checkout_links_pkey")),
    )
    op.create_index(
        op.f("ix_checkout_links_client_secret"),
        "checkout_links",
        ["client_secret"],
        unique=True,
    )
    op.create_index(
        op.f("ix_checkout_links_created_at"),
        "checkout_links",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_checkout_links_deleted_at"),
        "checkout_links",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_checkout_links_organization_id"),
        "checkout_links",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_checkout_links_organization_id_external_id",
        "checkout_links",
        ["organization_id", "external_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND external_id IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_checkout_links_payment_processor"),
        "checkout_links",
        ["payment_processor"],
        unique=False,
    )
    op.create_table(
        "custom_fields",
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("slug", postgresql.CITEXT(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column(
            "properties", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("catalog_id", sa.Uuid(), nullable=True),
        sa.Column(
            "is_current", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["catalog_id"],
            ["catalogs.id"],
            name=op.f("custom_fields_catalog_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("custom_fields_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("custom_fields_pkey")),
    )
    op.create_index(
        "custom_fields_slug_organization_id_active_key",
        "custom_fields",
        ["slug", "organization_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND is_current"),
    )
    op.create_index(
        op.f("ix_custom_fields_created_at"),
        "custom_fields",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_custom_fields_deleted_at"),
        "custom_fields",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_custom_fields_organization_id"),
        "custom_fields",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_custom_fields_type"), "custom_fields", ["type"], unique=False
    )
    op.create_table(
        "customer_session_authentication_sessions",
        sa.Column("token_identifier", sa.Text(), nullable=False),
        sa.Column("token_verifier", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column(
            "verified_factors", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "pending_factors",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("context", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["members.id"],
            name=op.f("customer_session_authentication_sessions_identity_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "id", name=op.f("customer_session_authentication_sessions_pkey")
        ),
    )
    op.create_index(
        op.f("ix_customer_session_authentication_sessions_created_at"),
        "customer_session_authentication_sessions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_session_authentication_sessions_deleted_at"),
        "customer_session_authentication_sessions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_session_authentication_sessions_expires_at"),
        "customer_session_authentication_sessions",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_session_authentication_sessions_identity_id"),
        "customer_session_authentication_sessions",
        ["identity_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_session_authentication_sessions_token_identifier"),
        "customer_session_authentication_sessions",
        ["token_identifier"],
        unique=True,
    )
    op.create_table(
        "events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("ingested_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("timestamp", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("external_customer_id", sa.String(), nullable=True),
        sa.Column("member_id", sa.Uuid(), nullable=True),
        sa.Column("external_member_id", sa.String(), nullable=True),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("root_id", sa.Uuid(), nullable=True),
        sa.Column("pending_parent_external_id", sa.String(), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("event_type_id", sa.Uuid(), nullable=True),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f("events_customer_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["event_type_id"],
            ["event_types.id"],
            name=op.f("events_event_type_id_fkey"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("events_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["events.id"], name=op.f("events_parent_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["root_id"], ["events.id"], name=op.f("events_root_id_fkey")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("events_pkey")),
        postgresql_with={
            "autovacuum_vacuum_threshold": 1000,
            "autovacuum_vacuum_scale_factor": 0.001,
            "autovacuum_vacuum_insert_threshold": 1000,
            "autovacuum_vacuum_insert_scale_factor": 0.001,
            "autovacuum_analyze_threshold": 1000,
            "autovacuum_analyze_scale_factor": 0.005,
        },
    )
    op.create_index(
        op.f("ix_events_event_type_id"), "events", ["event_type_id"], unique=False
    )
    op.create_index(
        op.f("ix_events_ingested_at"), "events", ["ingested_at"], unique=False
    )
    op.create_index(op.f("ix_events_name"), "events", ["name"], unique=False)
    op.create_index(
        "ix_events_org_pending_parent",
        "events",
        ["organization_id", "pending_parent_external_id"],
        unique=False,
        postgresql_where="pending_parent_external_id IS NOT NULL",
    )
    op.create_index(
        "ix_events_org_source_name_customer_id_ingested_at",
        "events",
        [
            "organization_id",
            "source",
            "name",
            "customer_id",
            sa.literal_column("ingested_at DESC"),
        ],
        unique=False,
        postgresql_where="customer_id IS NOT NULL",
    )
    op.create_index(
        "ix_events_org_source_name_external_customer_id_ingested_at",
        "events",
        [
            "organization_id",
            "source",
            "name",
            "external_customer_id",
            sa.literal_column("ingested_at DESC"),
        ],
        unique=False,
        postgresql_where="external_customer_id IS NOT NULL",
    )
    op.create_index(
        "ix_events_org_timestamp_id",
        "events",
        ["organization_id", sa.literal_column("timestamp DESC"), "id"],
        unique=False,
    )
    op.create_index(
        "ix_events_organization_customer_id_ingested_at_desc",
        "events",
        ["organization_id", "customer_id", sa.literal_column("ingested_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_events_organization_external_id_ingested_at_desc",
        "events",
        [
            "organization_id",
            "external_customer_id",
            sa.literal_column("ingested_at DESC"),
        ],
        unique=False,
    )
    op.create_index(
        "ix_events_organization_id_external_id",
        "events",
        ["organization_id", "external_id"],
        unique=True,
    )
    op.create_index(op.f("ix_events_parent_id"), "events", ["parent_id"], unique=False)
    op.create_table(
        "member_sessions",
        sa.Column("token", sa.String(length=80), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("return_url", sa.String(), nullable=True),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name=op.f("member_sessions_member_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("member_sessions_pkey")),
        sa.UniqueConstraint("token", name=op.f("member_sessions_token_key")),
    )
    op.create_index(
        op.f("ix_member_sessions_created_at"),
        "member_sessions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_member_sessions_deleted_at"),
        "member_sessions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_member_sessions_expires_at"),
        "member_sessions",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_member_sessions_member_id"),
        "member_sessions",
        ["member_id"],
        unique=False,
    )
    op.create_table(
        "oauth2_authorization_codes",
        sa.Column("client_id", sa.String(length=52), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("sub_type", sa.String(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("code", sa.String(length=120), nullable=False),
        sa.Column("redirect_uri", sa.Text(), nullable=True),
        sa.Column("response_type", sa.Text(), nullable=True),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("nonce", sa.Text(), nullable=True),
        sa.Column("auth_time", sa.Integer(), nullable=False),
        sa.Column("acr", sa.Text(), nullable=True),
        sa.Column("amr", sa.Text(), nullable=True),
        sa.Column("code_challenge", sa.Text(), nullable=True),
        sa.Column("code_challenge_method", sa.String(length=48), nullable=True),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("oauth2_authorization_codes_agent_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("oauth2_authorization_codes_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("oauth2_authorization_codes_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("oauth2_authorization_codes_pkey")),
        sa.UniqueConstraint("code", name=op.f("oauth2_authorization_codes_code_key")),
    )
    op.create_index(
        op.f("ix_oauth2_authorization_codes_agent_id"),
        "oauth2_authorization_codes",
        ["agent_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_authorization_codes_created_at"),
        "oauth2_authorization_codes",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_authorization_codes_deleted_at"),
        "oauth2_authorization_codes",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "oauth2_clients",
        sa.Column("client_id", sa.String(length=52), nullable=False),
        sa.Column("client_secret_hash", sa.String(length=80), nullable=True),
        sa.Column(
            "client_secret_encrypted",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "registration_access_token_hash", sa.String(length=80), nullable=True
        ),
        sa.Column(
            "registration_access_token_encrypted",
            sa.Text(),
            nullable=True,
        ),
        sa.Column("first_party", sa.Boolean(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "rate_limit_group",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("client_id_issued_at", sa.Integer(), nullable=False),
        sa.Column("client_secret_expires_at", sa.Integer(), nullable=False),
        sa.Column("client_metadata", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("oauth2_clients_agent_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("oauth2_clients_user_id_fkey")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("oauth2_clients_pkey")),
        sa.UniqueConstraint("client_id", name=op.f("oauth2_clients_client_id_key")),
    )
    op.create_index(
        op.f("ix_oauth2_clients_agent_id"), "oauth2_clients", ["agent_id"], unique=True
    )
    op.create_index(
        op.f("ix_oauth2_clients_client_secret_hash"),
        "oauth2_clients",
        ["client_secret_hash"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_clients_created_at"),
        "oauth2_clients",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_clients_deleted_at"),
        "oauth2_clients",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_clients_registration_access_token_hash"),
        "oauth2_clients",
        ["registration_access_token_hash"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_clients_user_id"), "oauth2_clients", ["user_id"], unique=False
    )
    op.create_table(
        "oauth2_grant_organizations",
        sa.Column("oauth2_grant_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["oauth2_grant_id"],
            ["oauth2_grants.id"],
            name=op.f("oauth2_grant_organizations_oauth2_grant_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("oauth2_grant_organizations_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "oauth2_grant_id",
            "organization_id",
            name=op.f("oauth2_grant_organizations_pkey"),
        ),
    )
    op.create_table(
        "oauth2_tokens",
        sa.Column("client_id", sa.String(length=52), nullable=False),
        sa.Column("refresh_token_family_id", sa.Uuid(), nullable=True),
        sa.Column("nonce", sa.String(), nullable=True),
        sa.Column("subject_token_expires_at", sa.BigInteger(), nullable=True),
        sa.Column("platform_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("token_type", sa.String(length=40), nullable=True),
        sa.Column("access_token", sa.String(length=255), nullable=False),
        sa.Column("refresh_token", sa.String(length=255), nullable=True),
        sa.Column("scope", sa.Text(), nullable=True),
        sa.Column("issued_at", sa.Integer(), nullable=False),
        sa.Column("access_token_revoked_at", sa.Integer(), nullable=False),
        sa.Column("refresh_token_revoked_at", sa.Integer(), nullable=False),
        sa.Column("expires_in", sa.Integer(), nullable=False),
        sa.Column("sub_type", sa.String(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("agent_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name=op.f("oauth2_tokens_agent_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("oauth2_tokens_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["platform_id"],
            ["platforms.id"],
            name=op.f("oauth2_tokens_platform_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("oauth2_tokens_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("oauth2_tokens_pkey")),
        sa.UniqueConstraint(
            "access_token", name=op.f("oauth2_tokens_access_token_key")
        ),
    )
    op.create_index(
        op.f("ix_oauth2_tokens_agent_id"), "oauth2_tokens", ["agent_id"], unique=False
    )
    op.create_index(
        op.f("ix_oauth2_tokens_created_at"),
        "oauth2_tokens",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_tokens_deleted_at"),
        "oauth2_tokens",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_oauth2_tokens_expires_at",
        "oauth2_tokens",
        [sa.literal_column("(issued_at + expires_in)")],
        unique=False,
        postgresql_where=sa.text(
            "refresh_token IS NULL OR refresh_token_revoked_at != 0"
        ),
    )
    op.create_index(
        op.f("ix_oauth2_tokens_nonce"), "oauth2_tokens", ["nonce"], unique=False
    )
    op.create_index(
        op.f("ix_oauth2_tokens_refresh_token"),
        "oauth2_tokens",
        ["refresh_token"],
        unique=False,
    )
    op.create_index(
        op.f("ix_oauth2_tokens_refresh_token_family_id"),
        "oauth2_tokens",
        ["refresh_token_family_id"],
        unique=False,
    )
    op.create_table(
        "products",
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True),
        sa.Column("name", postgresql.CITEXT(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_archived", sa.Boolean(), nullable=False),
        sa.Column("catalog_id", sa.Uuid(), nullable=True),
        sa.Column(
            "is_current", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "recurring_interval",
            sa.String(),
            nullable=True,
        ),
        sa.Column("recurring_interval_count", sa.Integer(), nullable=True),
        sa.Column(
            "meter_interval",
            sa.String(),
            nullable=True,
        ),
        sa.Column("meter_interval_count", sa.Integer(), nullable=True),
        sa.Column("trial_payment_setup_required", sa.Boolean(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column(
            "visibility",
            sa.String(),
            nullable=False,
        ),
        sa.Column(
            "trial_interval",
            sa.String(),
            nullable=True,
        ),
        sa.Column("trial_interval_count", sa.Integer(), nullable=True),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["catalog_id"],
            ["catalogs.id"],
            name=op.f("products_catalog_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("products_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("products_pkey")),
    )
    op.create_index(
        op.f("ix_products_created_at"), "products", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_products_deleted_at"), "products", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_products_organization_id"),
        "products",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        "ix_products_organization_id_external_id",
        "products",
        ["organization_id", "external_id"],
        unique=True,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND external_id IS NOT NULL AND is_current"
        ),
    )
    op.create_index(
        op.f("ix_products_recurring_interval"),
        "products",
        ["recurring_interval"],
        unique=False,
    )
    op.create_index(
        "ix_products_search_vector",
        "products",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_table(
        "webhook_events",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("webhook_endpoint_id", sa.Uuid(), nullable=False),
        sa.Column("last_http_code", sa.Integer(), nullable=True),
        sa.Column("succeeded", sa.Boolean(), nullable=True),
        sa.Column("skipped", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("payload", sa.String(), nullable=True),
        sa.Column("api_version", sa.CHAR(length=7), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("webhook_events_organization_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["webhook_endpoint_id"],
            ["webhook_endpoints.id"],
            name=op.f("webhook_events_webhook_endpoint_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("webhook_events_pkey")),
        postgresql_with={
            "autovacuum_vacuum_threshold": 100000,
            "autovacuum_vacuum_scale_factor": 0,
            "autovacuum_vacuum_insert_threshold": 200000,
            "autovacuum_vacuum_insert_scale_factor": 0,
            "autovacuum_analyze_threshold": 250000,
            "autovacuum_analyze_scale_factor": 0,
        },
    )
    op.create_index(
        op.f("ix_webhook_events_created_at"),
        "webhook_events",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_events_created_at_non_archived",
        "webhook_events",
        ["created_at"],
        unique=False,
        postgresql_where="payload IS NOT NULL",
    )
    op.create_index(
        "ix_webhook_events_created_at_pending",
        "webhook_events",
        ["created_at"],
        unique=False,
        postgresql_include=["id"],
        postgresql_where="succeeded IS NULL AND deleted_at IS NULL AND payload IS NOT NULL AND NOT skipped",
    )
    op.create_index(
        op.f("ix_webhook_events_deleted_at"),
        "webhook_events",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_events_endpoint_completed",
        "webhook_events",
        ["webhook_endpoint_id", sa.literal_column("created_at DESC")],
        unique=False,
        postgresql_include=["succeeded"],
        postgresql_where="succeeded IS NOT NULL AND deleted_at IS NULL",
    )
    op.create_index(
        op.f("ix_webhook_events_organization_id"),
        "webhook_events",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_webhook_events_type"), "webhook_events", ["type"], unique=False
    )
    op.create_index(
        op.f("ix_webhook_events_webhook_endpoint_id"),
        "webhook_events",
        ["webhook_endpoint_id"],
        unique=False,
    )
    op.create_table(
        "catalog_benefits",
        sa.Column("catalog_id", sa.Uuid(), nullable=False),
        sa.Column("benefit_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["benefit_id"],
            ["benefits.id"],
            name=op.f("catalog_benefits_benefit_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["catalog_id"],
            ["catalogs.id"],
            name=op.f("catalog_benefits_catalog_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("catalog_benefits_pkey")),
        sa.UniqueConstraint(
            "catalog_id",
            "benefit_id",
            name=op.f("catalog_benefits_catalog_id_benefit_id_key"),
        ),
        sa.UniqueConstraint(
            "catalog_id",
            "external_id",
            name=op.f("catalog_benefits_catalog_id_external_id_key"),
        ),
    )
    op.create_index(
        op.f("ix_catalog_benefits_benefit_id"),
        "catalog_benefits",
        ["benefit_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_benefits_created_at"),
        "catalog_benefits",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_benefits_deleted_at"),
        "catalog_benefits",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "catalog_custom_fields",
        sa.Column("catalog_id", sa.Uuid(), nullable=False),
        sa.Column("custom_field_id", sa.Uuid(), nullable=False),
        sa.Column("slug", postgresql.CITEXT(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["catalog_id"],
            ["catalogs.id"],
            name=op.f("catalog_custom_fields_catalog_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["custom_field_id"],
            ["custom_fields.id"],
            name=op.f("catalog_custom_fields_custom_field_id_fkey"),
            ondelete="restrict",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("catalog_custom_fields_pkey")),
        sa.UniqueConstraint(
            "catalog_id",
            "custom_field_id",
            name=op.f("catalog_custom_fields_catalog_id_custom_field_id_key"),
        ),
        sa.UniqueConstraint(
            "catalog_id", "slug", name=op.f("catalog_custom_fields_catalog_id_slug_key")
        ),
    )
    op.create_index(
        op.f("ix_catalog_custom_fields_created_at"),
        "catalog_custom_fields",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_custom_fields_custom_field_id"),
        "catalog_custom_fields",
        ["custom_field_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_custom_fields_deleted_at"),
        "catalog_custom_fields",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "catalog_products",
        sa.Column("catalog_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["catalog_id"],
            ["catalogs.id"],
            name=op.f("catalog_products_catalog_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("catalog_products_product_id_fkey"),
            ondelete="restrict",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("catalog_products_pkey")),
        sa.UniqueConstraint(
            "catalog_id",
            "external_id",
            name=op.f("catalog_products_catalog_id_external_id_key"),
        ),
        sa.UniqueConstraint(
            "catalog_id",
            "product_id",
            name=op.f("catalog_products_catalog_id_product_id_key"),
        ),
    )
    op.create_index(
        op.f("ix_catalog_products_created_at"),
        "catalog_products",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_products_deleted_at"),
        "catalog_products",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_products_product_id"),
        "catalog_products",
        ["product_id"],
        unique=False,
    )
    op.create_table(
        "checkout_link_products",
        sa.Column("checkout_link_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("order", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["checkout_link_id"],
            ["checkout_links.id"],
            name=op.f("checkout_link_products_checkout_link_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("checkout_link_products_product_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("checkout_link_products_pkey")),
        sa.UniqueConstraint(
            "checkout_link_id",
            "order",
            name=op.f("checkout_link_products_checkout_link_id_order_key"),
        ),
        sa.UniqueConstraint(
            "checkout_link_id",
            "product_id",
            name=op.f("checkout_link_products_checkout_link_id_product_id_key"),
        ),
    )
    op.create_index(
        op.f("ix_checkout_link_products_created_at"),
        "checkout_link_products",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_checkout_link_products_deleted_at"),
        "checkout_link_products",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_checkout_link_products_product_id"),
        "checkout_link_products",
        ["product_id"],
        unique=False,
    )
    op.create_table(
        "customer_session_email_otps",
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("identity_id", sa.Uuid(), nullable=False),
        sa.Column("authentication_session_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["authentication_session_id"],
            ["customer_session_authentication_sessions.id"],
            name=op.f("customer_session_email_otps_authentication_session_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["members.id"],
            name=op.f("customer_session_email_otps_identity_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("customer_session_email_otps_pkey")),
    )
    op.create_index(
        op.f("ix_customer_session_email_otps_authentication_session_id"),
        "customer_session_email_otps",
        ["authentication_session_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_customer_session_email_otps_created_at"),
        "customer_session_email_otps",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_session_email_otps_deleted_at"),
        "customer_session_email_otps",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_session_email_otps_expires_at"),
        "customer_session_email_otps",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_session_email_otps_identity_id"),
        "customer_session_email_otps",
        ["identity_id"],
        unique=False,
    )
    op.create_table(
        "discount_products",
        sa.Column("discount_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["discount_id"],
            ["discounts.id"],
            name=op.f("discount_products_discount_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("discount_products_product_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "discount_id", "product_id", "id", name=op.f("discount_products_pkey")
        ),
    )
    op.create_index(
        op.f("ix_discount_products_created_at"),
        "discount_products",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_discount_products_deleted_at"),
        "discount_products",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_discount_products_product_id"),
        "discount_products",
        ["product_id"],
        unique=False,
    )
    op.create_table(
        "downloadables",
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=True),
        sa.Column("benefit_id", sa.Uuid(), nullable=False),
        sa.Column("downloaded", sa.Integer(), nullable=False),
        sa.Column("last_downloaded_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["benefit_id"],
            ["benefits.id"],
            name=op.f("downloadables_benefit_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("downloadables_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["files.id"], name=op.f("downloadables_file_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name=op.f("downloadables_member_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("downloadables_pkey")),
    )
    op.create_index(
        op.f("ix_downloadables_benefit_id"),
        "downloadables",
        ["benefit_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_downloadables_created_at"),
        "downloadables",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_downloadables_customer_id"),
        "downloadables",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_downloadables_deleted_at"),
        "downloadables",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_downloadables_file_id"), "downloadables", ["file_id"], unique=False
    )
    op.create_index(
        op.f("ix_downloadables_member_id"), "downloadables", ["member_id"], unique=False
    )
    op.create_index(
        "ix_downloadables_scope_unique",
        "downloadables",
        ["customer_id", "member_id", "file_id", "benefit_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "federation_policies",
        sa.Column("issuer", sa.String(), nullable=False),
        sa.Column("audience", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("platform_id", sa.Uuid(), nullable=True),
        sa.Column("oauth2_client_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(organization_id IS NULL) <> (platform_id IS NULL)",
            name=op.f("federation_policies_single_owner_check"),
        ),
        sa.ForeignKeyConstraint(
            ["oauth2_client_id"],
            ["oauth2_clients.id"],
            name=op.f("federation_policies_oauth2_client_id_fkey"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("federation_policies_organization_id_fkey"),
        ),
        sa.ForeignKeyConstraint(
            ["platform_id"],
            ["platforms.id"],
            name=op.f("federation_policies_platform_id_fkey"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("federation_policies_pkey")),
        sa.UniqueConstraint(
            "oauth2_client_id", name=op.f("federation_policies_oauth2_client_id_key")
        ),
    )
    op.create_index(
        op.f("ix_federation_policies_created_at"),
        "federation_policies",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_federation_policies_deleted_at"),
        "federation_policies",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_federation_policies_organization_id_issuer_audience_subject",
        "federation_policies",
        ["organization_id", "issuer", "audience", "subject"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_federation_policies_platform_id_issuer_audience_subject",
        "federation_policies",
        ["platform_id", "issuer", "audience", "subject"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_table(
        "license_keys",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=True),
        sa.Column("benefit_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("limit_activations", sa.Integer(), nullable=True),
        sa.Column("usage", sa.Integer(), nullable=False),
        sa.Column("limit_usage", sa.Integer(), nullable=True),
        sa.Column("validations", sa.Integer(), nullable=False),
        sa.Column("last_validated_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["benefit_id"],
            ["benefits.id"],
            name=op.f("license_keys_benefit_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("license_keys_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name=op.f("license_keys_member_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("license_keys_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("license_keys_pkey")),
        sa.UniqueConstraint(
            "organization_id", "key", name=op.f("license_keys_organization_id_key_key")
        ),
    )
    op.create_index(
        op.f("ix_license_keys_benefit_id"), "license_keys", ["benefit_id"], unique=False
    )
    op.create_index(
        op.f("ix_license_keys_created_at"), "license_keys", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_license_keys_customer_id"),
        "license_keys",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_license_keys_deleted_at"), "license_keys", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_license_keys_member_id"), "license_keys", ["member_id"], unique=False
    )
    op.create_index(
        op.f("ix_license_keys_organization_id"),
        "license_keys",
        ["organization_id"],
        unique=False,
    )
    op.create_table(
        "meters",
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("unit", sa.String(), nullable=False),
        sa.Column("custom_label", sa.String(), nullable=True),
        sa.Column("custom_multiplier", sa.BigInteger(), nullable=True),
        sa.Column("filter", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "aggregation",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("last_billed_event_id", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("catalog_id", sa.Uuid(), nullable=True),
        sa.Column(
            "is_current", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(
            ["catalog_id"],
            ["catalogs.id"],
            name=op.f("meters_catalog_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["last_billed_event_id"],
            ["events.id"],
            name=op.f("meters_last_billed_event_id_fkey"),
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("meters_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("meters_pkey")),
    )
    op.create_index(
        op.f("ix_meters_created_at"), "meters", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_meters_deleted_at"), "meters", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_meters_last_billed_event_id"),
        "meters",
        ["last_billed_event_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_meters_organization_id"), "meters", ["organization_id"], unique=False
    )
    op.create_index(
        "ix_meters_organization_id_external_id",
        "meters",
        ["organization_id", "external_id"],
        unique=True,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND external_id IS NOT NULL AND is_current"
        ),
    )
    op.create_table(
        "oauth2_authorization_code_organizations",
        sa.Column("oauth2_authorization_code_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["oauth2_authorization_code_id"],
            ["oauth2_authorization_codes.id"],
            name=op.f(
                "oauth2_authorization_code_organizations_oauth2_authorization_code_id_fkey"
            ),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("oauth2_authorization_code_organizations_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "oauth2_authorization_code_id",
            "organization_id",
            name=op.f("oauth2_authorization_code_organizations_pkey"),
        ),
    )
    op.create_table(
        "oauth2_token_organizations",
        sa.Column("oauth2_token_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["oauth2_token_id"],
            ["oauth2_tokens.id"],
            name=op.f("oauth2_token_organizations_oauth2_token_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("oauth2_token_organizations_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "oauth2_token_id",
            "organization_id",
            name=op.f("oauth2_token_organizations_pkey"),
        ),
    )
    op.create_table(
        "orders",
        sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("subtotal_amount", sa.BigInteger(), nullable=False),
        sa.Column("discount_amount", sa.BigInteger(), nullable=False),
        sa.Column("net_amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("billing_reason", sa.String(), nullable=False),
        sa.Column("refunded_amount", sa.BigInteger(), nullable=False),
        sa.Column("billing_name", sa.String(), nullable=True),
        sa.Column(
            "billing_address",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("stripe_invoice_id", sa.String(), nullable=True),
        sa.Column("invoice_number", sa.String(), nullable=True),
        sa.Column("invoice_path", sa.String(), nullable=True),
        sa.Column("invoice_checksum", sa.String(), nullable=True),
        sa.Column("receipt_number", sa.String(), nullable=True),
        sa.Column("receipt_path", sa.String(), nullable=True),
        sa.Column(
            "next_payment_attempt_at", sa.TIMESTAMP(timezone=True), nullable=True
        ),
        sa.Column(
            "payment_processor_metadata",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "payment_lock_acquired_at", sa.TIMESTAMP(timezone=True), nullable=True
        ),
        sa.Column("refunds_blocked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("discount_id", sa.Uuid(), nullable=True),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("checkout_id", sa.Uuid(), nullable=True),
        sa.Column("seats", sa.Integer(), nullable=True),
        sa.Column("units", sa.Integer(), nullable=True),
        sa.Column(
            "custom_field_data", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["checkout_id"],
            ["checkouts.id"],
            name=op.f("orders_checkout_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f("orders_customer_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["discount_id"],
            ["discounts.id"],
            name=op.f("orders_discount_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("orders_organization_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"], ["products.id"], name=op.f("orders_product_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("orders_subscription_id_fkey"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("orders_pkey")),
        sa.UniqueConstraint("invoice_number", name=op.f("orders_invoice_number_key")),
        sa.UniqueConstraint(
            "stripe_invoice_id", name=op.f("orders_stripe_invoice_id_key")
        ),
    )
    op.create_index(
        op.f("ix_orders_billing_reason"), "orders", ["billing_reason"], unique=False
    )
    op.create_index(
        op.f("ix_orders_checkout_id"), "orders", ["checkout_id"], unique=False
    )
    op.create_index(
        op.f("ix_orders_created_at"), "orders", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_orders_customer_id"), "orders", ["customer_id"], unique=False
    )
    op.create_index(
        "ix_orders_customer_id_receipt_number",
        "orders",
        ["customer_id", "receipt_number"],
        unique=True,
        postgresql_where=sa.text("receipt_number IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_orders_deleted_at"), "orders", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_orders_discount_id"), "orders", ["discount_id"], unique=False
    )
    op.create_index(
        op.f("ix_orders_next_payment_attempt_at"),
        "orders",
        ["next_payment_attempt_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_orders_organization_id"), "orders", ["organization_id"], unique=False
    )
    op.create_index(
        "ix_orders_organization_id_created_at",
        "orders",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_orders_payment_lock_acquired_at",
        "orders",
        ["payment_lock_acquired_at"],
        unique=False,
        postgresql_where=sa.text("payment_lock_acquired_at IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_orders_product_id"), "orders", ["product_id"], unique=False
    )
    op.create_index(
        "ix_orders_search_vector",
        "orders",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(op.f("ix_orders_status"), "orders", ["status"], unique=False)
    op.create_index(
        op.f("ix_orders_subscription_id"), "orders", ["subscription_id"], unique=False
    )
    op.create_table(
        "product_benefits",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("benefit_id", sa.Uuid(), nullable=False),
        sa.Column("order", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["benefit_id"],
            ["benefits.id"],
            name=op.f("product_benefits_benefit_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("product_benefits_product_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "product_id", "benefit_id", "id", name=op.f("product_benefits_pkey")
        ),
        sa.UniqueConstraint(
            "product_id", "order", name=op.f("product_benefits_product_id_order_key")
        ),
    )
    op.create_index(
        op.f("ix_product_benefits_created_at"),
        "product_benefits",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_benefits_deleted_at"),
        "product_benefits",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_benefits_order"), "product_benefits", ["order"], unique=False
    )
    op.create_table(
        "product_custom_fields",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("custom_field_id", sa.Uuid(), nullable=False),
        sa.Column("order", sa.Integer(), nullable=False),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["custom_field_id"],
            ["custom_fields.id"],
            name=op.f("product_custom_fields_custom_field_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("product_custom_fields_product_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "product_id",
            "custom_field_id",
            "id",
            name=op.f("product_custom_fields_pkey"),
        ),
        sa.UniqueConstraint(
            "product_id",
            "order",
            name=op.f("product_custom_fields_product_id_order_key"),
        ),
    )
    op.create_index(
        op.f("ix_product_custom_fields_created_at"),
        "product_custom_fields",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_custom_fields_deleted_at"),
        "product_custom_fields",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_custom_fields_order"),
        "product_custom_fields",
        ["order"],
        unique=False,
    )
    op.create_table(
        "product_medias",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("order", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["files.id"],
            name=op.f("product_medias_file_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("product_medias_product_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "product_id", "file_id", "id", name=op.f("product_medias_pkey")
        ),
        sa.UniqueConstraint(
            "product_id", "order", name=op.f("product_medias_product_id_order_key")
        ),
    )
    op.create_index(
        op.f("ix_product_medias_created_at"),
        "product_medias",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_medias_deleted_at"),
        "product_medias",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_product_medias_order"), "product_medias", ["order"], unique=False
    )
    op.create_table(
        "subscription_updates",
        sa.Column(
            "proration_behavior",
            sa.String(),
            nullable=False,
        ),
        sa.Column("applies_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("applied_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("new_cycle_start", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("new_cycle_end", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("seats", sa.Integer(), nullable=True),
        sa.Column("units", sa.Integer(), nullable=True),
        sa.Column("discount_unset", sa.Boolean(), nullable=False),
        sa.Column("discount_id", sa.Uuid(), nullable=True),
        sa.Column("catalog_migration_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["catalog_migration_id"],
            ["catalog_migrations.id"],
            name=op.f("subscription_updates_catalog_migration_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["discount_id"],
            ["discounts.id"],
            name=op.f("subscription_updates_discount_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("subscription_updates_product_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("subscription_updates_subscription_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("subscription_updates_pkey")),
    )
    op.create_index(
        op.f("ix_subscription_updates_catalog_migration_id"),
        "subscription_updates",
        ["catalog_migration_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscription_updates_created_at"),
        "subscription_updates",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscription_updates_deleted_at"),
        "subscription_updates",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscription_updates_product_id"),
        "subscription_updates",
        ["product_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscription_updates_subscription_id"),
        "subscription_updates",
        ["subscription_id"],
        unique=False,
    )
    op.create_index(
        "ix_subscription_updates_subscription_id_pending",
        "subscription_updates",
        ["subscription_id"],
        unique=True,
        postgresql_where="applied_at IS NULL AND deleted_at IS NULL",
    )
    op.create_table(
        "trial_redemptions",
        sa.Column("customer_email", sa.String(), nullable=False),
        sa.Column("payment_method_fingerprint", sa.String(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("trial_redemptions_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("trial_redemptions_product_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("trial_redemptions_pkey")),
    )
    op.create_index(
        op.f("ix_trial_redemptions_created_at"),
        "trial_redemptions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_trial_redemptions_customer_email_lower",
        "trial_redemptions",
        [sa.literal_column("lower(customer_email)")],
        unique=False,
    )
    op.create_index(
        op.f("ix_trial_redemptions_customer_id"),
        "trial_redemptions",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_trial_redemptions_deleted_at"),
        "trial_redemptions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_trial_redemptions_payment_method_fingerprint"),
        "trial_redemptions",
        ["payment_method_fingerprint"],
        unique=False,
    )
    op.create_index(
        op.f("ix_trial_redemptions_product_id"),
        "trial_redemptions",
        ["product_id"],
        unique=False,
    )
    op.create_table(
        "webhook_deliveries",
        sa.Column("platform_id", sa.Uuid(), nullable=True),
        sa.Column("webhook_endpoint_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("webhook_event_id", sa.Uuid(), nullable=False),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column("http_code", sa.Integer(), nullable=True),
        sa.Column("response", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("webhook_deliveries_organization_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["platform_id"],
            ["platforms.id"],
            name=op.f("webhook_deliveries_platform_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["webhook_endpoint_id"],
            ["webhook_endpoints.id"],
            name=op.f("webhook_deliveries_webhook_endpoint_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["webhook_event_id"],
            ["webhook_events.id"],
            name=op.f("webhook_deliveries_webhook_event_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("webhook_deliveries_pkey")),
        postgresql_with={
            "autovacuum_vacuum_threshold": 100000,
            "autovacuum_vacuum_scale_factor": 0,
            "autovacuum_vacuum_insert_threshold": 200000,
            "autovacuum_vacuum_insert_scale_factor": 0,
            "autovacuum_analyze_threshold": 250000,
            "autovacuum_analyze_scale_factor": 0,
        },
    )
    op.create_index(
        op.f("ix_webhook_deliveries_created_at"),
        "webhook_deliveries",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_webhook_deliveries_deleted_at"),
        "webhook_deliveries",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_deliveries_organization_id_created_at",
        "webhook_deliveries",
        ["organization_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_webhook_deliveries_platform_id_created_at",
        "webhook_deliveries",
        ["platform_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("platform_id IS NOT NULL"),
    )
    op.create_index(
        "ix_webhook_deliveries_webhook_endpoint_id_created_at",
        "webhook_deliveries",
        ["webhook_endpoint_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_webhook_deliveries_webhook_event_id"),
        "webhook_deliveries",
        ["webhook_event_id"],
        unique=False,
    )
    op.create_table(
        "benefit_grants",
        sa.Column("granted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("manually_granted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("manually_revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=True),
        sa.Column("benefit_id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column(
            "properties", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "error",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "manually_granted_at IS NULL OR (order_id IS NULL AND subscription_id IS NULL)",
            name=op.f("benefit_grants_manual_scope_check"),
        ),
        sa.ForeignKeyConstraint(
            ["benefit_id"],
            ["benefits.id"],
            name=op.f("benefit_grants_benefit_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("benefit_grants_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name=op.f("benefit_grants_member_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("benefit_grants_order_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("benefit_grants_subscription_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("benefit_grants_pkey")),
        sa.UniqueConstraint(
            "subscription_id", "member_id", "benefit_id", name="benefit_grants_smb_key"
        ),
    )
    op.create_index(
        "ix_benefit_grants_active_manual_unique",
        "benefit_grants",
        ["customer_id", "member_id", "benefit_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND manually_granted_at IS NOT NULL AND manually_revoked_at IS NULL"
        ),
    )
    op.create_index(
        op.f("ix_benefit_grants_benefit_id"),
        "benefit_grants",
        ["benefit_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_benefit_grants_created_at"),
        "benefit_grants",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_benefit_grants_customer_id"),
        "benefit_grants",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_benefit_grants_deleted_at"),
        "benefit_grants",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_benefit_grants_member_id"),
        "benefit_grants",
        ["member_id"],
        unique=False,
    )
    op.create_index(
        "ix_benefit_grants_non_manual_scope_unique",
        "benefit_grants",
        ["customer_id", "benefit_id", "member_id", "subscription_id", "order_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("deleted_at IS NULL AND manually_granted_at IS NULL"),
    )
    op.create_index(
        op.f("ix_benefit_grants_order_id"), "benefit_grants", ["order_id"], unique=False
    )
    op.create_table(
        "billing_intervals",
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("meter_id", sa.Uuid(), nullable=False),
        sa.Column("product_price_id", sa.Uuid(), nullable=False),
        sa.Column("period_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("period_end", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "usage_policy",
            sa.String(),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("billing_intervals_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["meter_id"], ["meters.id"], name=op.f("billing_intervals_meter_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("billing_intervals_organization_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["product_price_id"],
            ["product_prices.id"],
            name=op.f("billing_intervals_product_price_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("billing_intervals_subscription_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("billing_intervals_pkey")),
        sa.UniqueConstraint(
            "subscription_id",
            "meter_id",
            "period_start",
            name=op.f("billing_intervals_subscription_id_meter_id_period_start_key"),
        ),
    )
    op.create_index(
        "ix_billing_intervals_open_stream",
        "billing_intervals",
        ["subscription_id", "meter_id"],
        unique=True,
        postgresql_where=sa.text("period_end IS NULL"),
    )
    op.create_table(
        "catalog_meters",
        sa.Column("catalog_id", sa.Uuid(), nullable=False),
        sa.Column("meter_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["catalog_id"],
            ["catalogs.id"],
            name=op.f("catalog_meters_catalog_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["meter_id"],
            ["meters.id"],
            name=op.f("catalog_meters_meter_id_fkey"),
            ondelete="restrict",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("catalog_meters_pkey")),
        sa.UniqueConstraint(
            "catalog_id",
            "external_id",
            name=op.f("catalog_meters_catalog_id_external_id_key"),
        ),
        sa.UniqueConstraint(
            "catalog_id",
            "meter_id",
            name=op.f("catalog_meters_catalog_id_meter_id_key"),
        ),
    )
    op.create_index(
        op.f("ix_catalog_meters_created_at"),
        "catalog_meters",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_meters_deleted_at"),
        "catalog_meters",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_catalog_meters_meter_id"), "catalog_meters", ["meter_id"], unique=False
    )
    op.create_table(
        "credit_notes",
        sa.Column("number", sa.String(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("billing_name", sa.String(), nullable=True),
        sa.Column(
            "billing_address",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("path", sa.String(), nullable=True),
        sa.Column("checksum", sa.String(), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name=op.f("credit_notes_order_id_fkey")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("credit_notes_pkey")),
        sa.UniqueConstraint("number", name=op.f("credit_notes_number_key")),
    )
    op.create_index(
        op.f("ix_credit_notes_created_at"), "credit_notes", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_credit_notes_deleted_at"), "credit_notes", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_credit_notes_order_id"), "credit_notes", ["order_id"], unique=False
    )
    op.create_table(
        "customer_meters",
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("meter_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("customer_meters_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["meter_id"],
            ["meters.id"],
            name=op.f("customer_meters_meter_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("customer_meters_pkey")),
        sa.UniqueConstraint(
            "customer_id",
            "meter_id",
            name=op.f("customer_meters_customer_id_meter_id_key"),
        ),
    )
    op.create_index(
        op.f("ix_customer_meters_created_at"),
        "customer_meters",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_meters_deleted_at"),
        "customer_meters",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_meters_meter_id"),
        "customer_meters",
        ["meter_id"],
        unique=False,
    )
    op.create_table(
        "customer_seats",
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("member_id", sa.Uuid(), nullable=True),
        sa.Column("email", sa.String(length=320), nullable=True),
        sa.Column("invitation_token_hash", sa.String(), nullable=True),
        sa.Column(
            "invitation_token_expires_at", sa.TIMESTAMP(timezone=True), nullable=True
        ),
        sa.Column("claimed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(subscription_id IS NOT NULL AND order_id IS NULL) OR (subscription_id IS NULL AND order_id IS NOT NULL)",
            name=op.f("customer_seats_seat_source_check_check"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("customer_seats_customer_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name=op.f("customer_seats_member_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("customer_seats_order_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("customer_seats_subscription_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("customer_seats_pkey")),
    )
    op.create_index(
        "customer_seats_order_id_lower_email_active_key",
        "customer_seats",
        ["order_id", sa.literal_column("lower(email)")],
        unique=True,
        postgresql_where=sa.text("status != 'revoked'"),
    )
    op.create_index(
        "customer_seats_subscription_id_lower_email_active_key",
        "customer_seats",
        ["subscription_id", sa.literal_column("lower(email)")],
        unique=True,
        postgresql_where=sa.text("status != 'revoked'"),
    )
    op.create_index(
        op.f("ix_customer_seats_created_at"),
        "customer_seats",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_seats_customer_id"),
        "customer_seats",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_seats_deleted_at"),
        "customer_seats",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_seats_invitation_token_hash"),
        "customer_seats",
        ["invitation_token_hash"],
        unique=True,
    )
    op.create_index(
        op.f("ix_customer_seats_member_id"),
        "customer_seats",
        ["member_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_customer_seats_order_id"), "customer_seats", ["order_id"], unique=False
    )
    op.create_index(
        op.f("ix_customer_seats_subscription_id"),
        "customer_seats",
        ["subscription_id"],
        unique=False,
    )
    op.create_table(
        "discount_redemptions",
        sa.Column("discount_id", sa.Uuid(), nullable=False),
        sa.Column("checkout_id", sa.Uuid(), nullable=True),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["checkout_id"],
            ["checkouts.id"],
            name=op.f("discount_redemptions_checkout_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["discount_id"],
            ["discounts.id"],
            name=op.f("discount_redemptions_discount_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("discount_redemptions_order_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("discount_redemptions_subscription_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("discount_redemptions_pkey")),
    )
    op.create_index(
        op.f("ix_discount_redemptions_checkout_id"),
        "discount_redemptions",
        ["checkout_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_discount_redemptions_created_at"),
        "discount_redemptions",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_discount_redemptions_deleted_at"),
        "discount_redemptions",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_discount_redemptions_discount_id"),
        "discount_redemptions",
        ["discount_id"],
        unique=False,
    )
    op.create_index(
        "ix_discount_redemptions_order_id",
        "discount_redemptions",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("order_id IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_discount_redemptions_subscription_id"),
        "discount_redemptions",
        ["subscription_id"],
        unique=False,
    )
    op.create_table(
        "license_key_activations",
        sa.Column("license_key_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(), nullable=False),
        sa.Column(
            "conditions", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("meta", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["license_key_id"],
            ["license_keys.id"],
            name=op.f("license_key_activations_license_key_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("license_key_activations_pkey")),
    )
    op.create_index(
        op.f("ix_license_key_activations_created_at"),
        "license_key_activations",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_license_key_activations_deleted_at"),
        "license_key_activations",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_license_key_activations_license_key_id"),
        "license_key_activations",
        ["license_key_id"],
        unique=False,
    )
    op.create_table(
        "meter_reducers",
        sa.Column("meter_id", sa.Uuid(), nullable=False),
        sa.Column("reducer_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["meter_id"],
            ["meters.id"],
            name=op.f("meter_reducers_meter_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["reducer_id"],
            ["reducers.id"],
            name=op.f("meter_reducers_reducer_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint(
            "meter_id", "reducer_id", name=op.f("meter_reducers_pkey")
        ),
    )
    op.create_index(
        op.f("ix_meter_reducers_reducer_id"),
        "meter_reducers",
        ["reducer_id"],
        unique=False,
    )
    op.create_table(
        "order_items",
        sa.Column("label", sa.String(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("net_amount", sa.BigInteger(), nullable=False),
        sa.Column("proration", sa.Boolean(), nullable=False),
        sa.Column("start_timestamp", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("end_timestamp", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("product_price_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("order_items_order_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["product_price_id"],
            ["product_prices.id"],
            name=op.f("order_items_product_price_id_fkey"),
            ondelete="restrict",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("order_items_pkey")),
    )
    op.create_index(
        op.f("ix_order_items_created_at"), "order_items", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_order_items_deleted_at"), "order_items", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_order_items_order_id"), "order_items", ["order_id"], unique=False
    )
    op.create_table(
        "payments",
        sa.Column("confirmed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "processor",
            sa.String(),
            nullable=False,
        ),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column(
            "method_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column(
            "processor_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("customer_email", sa.String(), nullable=True),
        sa.Column("processor_id", sa.String(), nullable=False),
        sa.Column("decline_reason", sa.String(), nullable=True),
        sa.Column("decline_message", sa.String(), nullable=True),
        sa.Column("trigger", sa.String(), nullable=True),
        sa.Column("risk_level", sa.String(), nullable=True),
        sa.Column("risk_score", sa.SmallInteger(), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("checkout_id", sa.Uuid(), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["checkout_id"],
            ["checkouts.id"],
            name=op.f("payments_checkout_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            name=op.f("payments_order_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("payments_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("payments_pkey")),
    )
    op.create_index(
        op.f("ix_payments_checkout_id"), "payments", ["checkout_id"], unique=False
    )
    op.create_index(
        op.f("ix_payments_created_at"), "payments", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_payments_customer_email"), "payments", ["customer_email"], unique=False
    )
    op.create_index(
        op.f("ix_payments_deleted_at"), "payments", ["deleted_at"], unique=False
    )
    op.create_index(op.f("ix_payments_method"), "payments", ["method"], unique=False)
    op.create_index(
        op.f("ix_payments_order_id"), "payments", ["order_id"], unique=False
    )
    op.create_index(
        op.f("ix_payments_organization_id"),
        "payments",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payments_processor"), "payments", ["processor"], unique=False
    )
    op.create_index(
        op.f("ix_payments_processor_id"), "payments", ["processor_id"], unique=True
    )
    op.create_index(op.f("ix_payments_status"), "payments", ["status"], unique=False)
    op.create_table(
        "reducer_buckets",
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("reducer_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("external_customer_id", sa.String(), nullable=True),
        sa.Column("bucket_start", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("bucket_end", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("count", sa.BigInteger(), nullable=False),
        sa.Column("sum", sa.Numeric(), nullable=False),
        sa.Column("min", sa.Numeric(), nullable=True),
        sa.Column("max", sa.Numeric(), nullable=True),
        sa.Column("hashes", postgresql.ARRAY(sa.Uuid()), nullable=True),
        sa.Column(
            "last",
            postgresql.JSONB(none_as_null=True, astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("last_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("sealed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("synced_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("billed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "bucket_end > bucket_start",
            name=op.f("reducer_buckets_bucket_end_after_start_check"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("reducer_buckets_customer_id_fkey"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name=op.f("reducer_buckets_order_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("reducer_buckets_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["reducer_id"],
            ["reducers.id"],
            name=op.f("reducer_buckets_reducer_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("reducer_buckets_pkey")),
        sa.UniqueConstraint(
            "organization_id",
            "reducer_id",
            "customer_id",
            "external_customer_id",
            "bucket_start",
            "generation",
            name="reducer_buckets_identity_generation_key",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        op.f("ix_reducer_buckets_deleted_at"),
        "reducer_buckets",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_reducer_buckets_identity_bucket_start_totals",
        "reducer_buckets",
        [
            "organization_id",
            "reducer_id",
            "customer_id",
            "external_customer_id",
            "bucket_start",
        ],
        unique=False,
        postgresql_include=["count", "sum", "min", "max"],
    )
    op.create_index(
        "ix_reducer_buckets_organization_reducer_bucket_start",
        "reducer_buckets",
        ["organization_id", "reducer_id", "bucket_start"],
        unique=False,
    )
    op.create_index(
        "ix_reducer_buckets_unsealed_identity",
        "reducer_buckets",
        [
            "organization_id",
            "reducer_id",
            "customer_id",
            "external_customer_id",
            "bucket_end",
        ],
        unique=False,
        postgresql_where=sa.text("sealed_at IS NULL"),
    )
    op.create_table(
        "subscription_meters",
        sa.Column("consumed_units", sa.Numeric(), nullable=False),
        sa.Column("credited_units", sa.Numeric(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=False),
        sa.Column("meter_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["meter_id"],
            ["meters.id"],
            name=op.f("subscription_meters_meter_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("subscription_meters_subscription_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("subscription_meters_pkey")),
        sa.UniqueConstraint(
            "subscription_id",
            "meter_id",
            name=op.f("subscription_meters_subscription_id_meter_id_key"),
        ),
    )
    op.create_index(
        op.f("ix_subscription_meters_created_at"),
        "subscription_meters",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_subscription_meters_deleted_at"),
        "subscription_meters",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "billing_entry",
        sa.Column("start_timestamp", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("end_timestamp", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "direction",
            sa.String(),
            nullable=False,
        ),
        sa.Column("amount", sa.BigInteger(), nullable=True),
        sa.Column("discount_amount", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("product_price_id", sa.Uuid(), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("discount_id", sa.Uuid(), nullable=True),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("order_item_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("billing_entry_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["discount_id"],
            ["discounts.id"],
            name=op.f("billing_entry_discount_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["events.id"],
            name=op.f("billing_entry_event_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["order_item_id"],
            ["order_items.id"],
            name=op.f("billing_entry_order_item_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["product_price_id"],
            ["product_prices.id"],
            name=op.f("billing_entry_product_price_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("billing_entry_subscription_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("billing_entry_pkey")),
    )
    op.create_index(
        "ix_billing_entries_s_d_oi_pp",
        "billing_entry",
        ["subscription_id", "deleted_at", "order_item_id", "product_price_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_billing_entry_created_at"),
        "billing_entry",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_billing_entry_customer_id"),
        "billing_entry",
        ["customer_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_billing_entry_event_id"), "billing_entry", ["event_id"], unique=False
    )
    op.create_index(
        op.f("ix_billing_entry_order_item_id"),
        "billing_entry",
        ["order_item_id"],
        unique=False,
    )
    op.create_index(
        "ix_billing_entry_pending_link",
        "billing_entry",
        ["subscription_id", "product_price_id", "id"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL AND order_item_id IS NULL"),
    )
    op.create_index(
        "ix_billing_entry_pending_static",
        "billing_entry",
        ["subscription_id"],
        unique=False,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND order_item_id IS NULL AND type != 'metered'"
        ),
    )
    op.create_index(
        op.f("ix_billing_entry_product_price_id"),
        "billing_entry",
        ["product_price_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_billing_entry_start_timestamp"),
        "billing_entry",
        ["start_timestamp"],
        unique=False,
    )
    op.create_table(
        "credit_note_items",
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("credit_note_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["credit_note_id"],
            ["credit_notes.id"],
            name=op.f("credit_note_items_credit_note_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("credit_note_items_pkey")),
    )
    op.create_index(
        op.f("ix_credit_note_items_created_at"),
        "credit_note_items",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_credit_note_items_credit_note_id"),
        "credit_note_items",
        ["credit_note_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_credit_note_items_deleted_at"),
        "credit_note_items",
        ["deleted_at"],
        unique=False,
    )
    op.create_table(
        "disputes",
        sa.Column("lost_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("recovered_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("gateway_fee_amount", sa.BigInteger(), nullable=True),
        sa.Column("gateway_fee_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "payment_processor",
            sa.String(),
            nullable=True,
        ),
        sa.Column("payment_processor_id", sa.String(), nullable=True),
        sa.Column(
            "dispute_alert_processor",
            sa.String(),
            nullable=True,
        ),
        sa.Column("dispute_alert_processor_id", sa.String(), nullable=True),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("network_reason_code", sa.String(), nullable=True),
        sa.Column("evidence_due_by", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("has_evidence", sa.Boolean(), nullable=False),
        sa.Column("past_due", sa.Boolean(), nullable=False),
        sa.Column("submission_count", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name=op.f("disputes_order_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"], ["payments.id"], name=op.f("disputes_payment_id_fkey")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("disputes_pkey")),
        sa.UniqueConstraint(
            "dispute_alert_processor",
            "dispute_alert_processor_id",
            name=op.f(
                "disputes_dispute_alert_processor_dispute_alert_processor_id_key"
            ),
        ),
        sa.UniqueConstraint(
            "payment_processor",
            "payment_processor_id",
            name=op.f("disputes_payment_processor_payment_processor_id_key"),
        ),
    )
    op.create_index(
        op.f("ix_disputes_created_at"), "disputes", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_disputes_deleted_at"), "disputes", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_disputes_order_id"), "disputes", ["order_id"], unique=False
    )
    op.create_index(
        op.f("ix_disputes_payment_id"), "disputes", ["payment_id"], unique=False
    )
    op.create_table(
        "refunds",
        sa.Column("effective_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("reversed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("gateway_fee_amount", sa.BigInteger(), nullable=True),
        sa.Column("gateway_fee_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("comment", sa.String(), nullable=True),
        sa.Column("failure_reason", sa.String(), nullable=True),
        sa.Column(
            "destination_details",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("credit_note_id", sa.Uuid(), nullable=True),
        sa.Column("subscription_id", sa.Uuid(), nullable=True),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("dispute_id", sa.Uuid(), nullable=True),
        sa.Column("revoke_benefits", sa.Boolean(), nullable=False),
        sa.Column("processor", sa.String(), nullable=False),
        sa.Column("processor_id", sa.String(), nullable=False),
        sa.Column("processor_reason", sa.String(), nullable=False),
        sa.Column("processor_receipt_number", sa.String(), nullable=True),
        sa.Column(
            "user_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["credit_note_id"],
            ["credit_notes.id"],
            name=op.f("refunds_credit_note_id_fkey"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f("refunds_customer_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["dispute_id"], ["disputes.id"], name=op.f("refunds_dispute_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name=op.f("refunds_order_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("refunds_organization_id_fkey"),
        ),
        sa.ForeignKeyConstraint(
            ["payment_id"], ["payments.id"], name=op.f("refunds_payment_id_fkey")
        ),
        sa.ForeignKeyConstraint(
            ["subscription_id"],
            ["subscriptions.id"],
            name=op.f("refunds_subscription_id_fkey"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("refunds_pkey")),
    )
    op.create_index(
        op.f("ix_refunds_created_at"), "refunds", ["created_at"], unique=False
    )
    op.create_index(
        op.f("ix_refunds_credit_note_id"), "refunds", ["credit_note_id"], unique=False
    )
    op.create_index(
        op.f("ix_refunds_customer_id"), "refunds", ["customer_id"], unique=False
    )
    op.create_index(
        op.f("ix_refunds_deleted_at"), "refunds", ["deleted_at"], unique=False
    )
    op.create_index(
        op.f("ix_refunds_dispute_id"), "refunds", ["dispute_id"], unique=False
    )
    op.create_index(op.f("ix_refunds_order_id"), "refunds", ["order_id"], unique=False)
    op.create_index(
        op.f("ix_refunds_organization_id"), "refunds", ["organization_id"], unique=False
    )
    op.create_index(
        op.f("ix_refunds_payment_id"), "refunds", ["payment_id"], unique=False
    )
    op.create_index(
        op.f("ix_refunds_processor_id"), "refunds", ["processor_id"], unique=True
    )
    op.create_index(
        op.f("ix_refunds_subscription_id"), "refunds", ["subscription_id"], unique=False
    )
    op.create_table(
        "support_cases",
        sa.Column(
            "type",
            sa.String(length=32),
            nullable=False,
        ),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("backoffice_assigned_user_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("dispute_id", sa.Uuid(), nullable=True),
        sa.Column(
            "win_reason",
            sa.String(),
            nullable=True,
        ),
        sa.Column("win_reason_other", sa.Text(), nullable=True),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "(type = 'dispute') = (dispute_id IS NOT NULL)",
            name=op.f("support_cases_dispute_matches_type_check"),
        ),
        sa.ForeignKeyConstraint(
            ["backoffice_assigned_user_id"],
            ["backoffice_users.id"],
            name=op.f("support_cases_backoffice_assigned_user_id_fkey"),
            ondelete="set null",
        ),
        sa.ForeignKeyConstraint(
            ["dispute_id"],
            ["disputes.id"],
            name=op.f("support_cases_dispute_id_fkey"),
            ondelete="restrict",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("support_cases_organization_id_fkey"),
            ondelete="restrict",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("support_cases_pkey")),
    )
    op.create_index(
        op.f("ix_support_cases_created_at"),
        "support_cases",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_cases_deleted_at"),
        "support_cases",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_support_cases_dispute_dispute_id",
        "support_cases",
        ["dispute_id"],
        unique=True,
        postgresql_where=sa.text("dispute_id IS NOT NULL AND deleted_at IS NULL"),
    )
    op.create_index(
        op.f("ix_support_cases_organization_id"),
        "support_cases",
        ["organization_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_cases_type"), "support_cases", ["type"], unique=False
    )
    op.create_table(
        "support_case_messages",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column(
            "author_kind",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("author_user_id", sa.Uuid(), nullable=True),
        sa.Column("backoffice_author_user_id", sa.Uuid(), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column(
            "audience",
            postgresql.ARRAY(sa.String(length=16)),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["author_user_id"],
            ["users.id"],
            name=op.f("support_case_messages_author_user_id_fkey"),
        ),
        sa.ForeignKeyConstraint(
            ["backoffice_author_user_id"],
            ["backoffice_users.id"],
            name=op.f("support_case_messages_backoffice_author_user_id_fkey"),
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["support_cases.id"],
            name=op.f("support_case_messages_case_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("support_case_messages_pkey")),
        sa.UniqueConstraint(
            "case_id", "id", name="support_case_messages_case_id_id_key"
        ),
    )
    op.create_index(
        op.f("ix_support_case_messages_case_id"),
        "support_case_messages",
        ["case_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_case_messages_created_at"),
        "support_case_messages",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_case_messages_deleted_at"),
        "support_case_messages",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_case_messages_type"),
        "support_case_messages",
        ["type"],
        unique=False,
    )
    op.create_table(
        "support_case_participants",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.String(length=16),
            nullable=False,
        ),
        sa.Column("organization_id", sa.Uuid(), nullable=True),
        sa.Column("backoffice_platform_user_id", sa.Uuid(), nullable=True),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("last_read_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(kind = 'platform' AND backoffice_platform_user_id IS NOT NULL AND organization_id IS NULL AND customer_id IS NULL) OR (kind = 'merchant' AND organization_id IS NOT NULL AND backoffice_platform_user_id IS NULL AND customer_id IS NULL) OR (kind = 'customer' AND customer_id IS NOT NULL AND backoffice_platform_user_id IS NULL AND organization_id IS NULL)",
            name=op.f("support_case_participants_subject_matches_kind_check"),
        ),
        sa.ForeignKeyConstraint(
            ["backoffice_platform_user_id"],
            ["backoffice_users.id"],
            name=op.f("support_case_participants_backoffice_platform_user_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["support_cases.id"],
            name=op.f("support_case_participants_case_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("support_case_participants_customer_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name=op.f("support_case_participants_organization_id_fkey"),
            ondelete="cascade",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("support_case_participants_pkey")),
    )
    op.create_index(
        op.f("ix_support_case_participants_case_id"),
        "support_case_participants",
        ["case_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_case_participants_created_at"),
        "support_case_participants",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_case_participants_deleted_at"),
        "support_case_participants",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        "ix_support_case_participants_unique_backoffice_user",
        "support_case_participants",
        ["case_id", "backoffice_platform_user_id"],
        unique=True,
        postgresql_where=sa.text(
            "backoffice_platform_user_id IS NOT NULL AND deleted_at IS NULL"
        ),
    )
    op.create_index(
        "ix_support_case_participants_unique_customer",
        "support_case_participants",
        ["case_id", "customer_id"],
        unique=True,
        postgresql_where=sa.text("customer_id IS NOT NULL AND deleted_at IS NULL"),
    )
    op.create_index(
        "ix_support_case_participants_unique_organization",
        "support_case_participants",
        ["case_id", "organization_id"],
        unique=True,
        postgresql_where=sa.text("organization_id IS NOT NULL AND deleted_at IS NULL"),
    )
    op.create_table(
        "support_case_attachments",
        sa.Column("case_id", sa.Uuid(), nullable=False),
        sa.Column("message_id", sa.Uuid(), nullable=True),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column(
            "audience",
            postgresql.ARRAY(sa.String(length=16)),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("modified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["case_id", "message_id"],
            ["support_case_messages.case_id", "support_case_messages.id"],
            name="support_case_attachments_message_fkey",
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["case_id"],
            ["support_cases.id"],
            name=op.f("support_case_attachments_case_id_fkey"),
            ondelete="cascade",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["files.id"],
            name=op.f("support_case_attachments_file_id_fkey"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("support_case_attachments_pkey")),
    )
    op.create_index(
        op.f("ix_support_case_attachments_case_id"),
        "support_case_attachments",
        ["case_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_case_attachments_created_at"),
        "support_case_attachments",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_case_attachments_deleted_at"),
        "support_case_attachments",
        ["deleted_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_support_case_attachments_message_id"),
        "support_case_attachments",
        ["message_id"],
        unique=False,
    )
    op.create_foreign_key(
        op.f("checkout_products_checkout_id_fkey"),
        "checkout_products",
        "checkouts",
        ["checkout_id"],
        ["id"],
        ondelete="cascade",
    )
    op.create_foreign_key(
        op.f("checkout_products_product_id_fkey"),
        "checkout_products",
        "products",
        ["product_id"],
        ["id"],
        ondelete="cascade",
    )
    op.create_foreign_key(
        op.f("checkouts_subscription_id_fkey"),
        "checkouts",
        "subscriptions",
        ["subscription_id"],
        ["id"],
        ondelete="set null",
    )
    op.create_foreign_key(
        op.f("checkouts_discount_id_fkey"),
        "checkouts",
        "discounts",
        ["discount_id"],
        ["id"],
        ondelete="set null",
    )
    op.create_foreign_key(
        op.f("checkouts_product_id_fkey"),
        "checkouts",
        "products",
        ["product_id"],
        ["id"],
        ondelete="cascade",
    )
    op.create_foreign_key(
        op.f("checkouts_asaas_connection_id_fkey"),
        "checkouts",
        "asaas_connections",
        ["asaas_connection_id"],
        ["id"],
        ondelete="restrict",
    )
    op.create_foreign_key(
        op.f("checkouts_customer_id_fkey"),
        "checkouts",
        "customers",
        ["customer_id"],
        ["id"],
        ondelete="set null",
    )
    op.create_foreign_key(
        op.f("checkouts_product_price_id_fkey"),
        "checkouts",
        "product_prices",
        ["product_price_id"],
        ["id"],
        ondelete="cascade",
    )
    op.create_foreign_key(
        op.f("checkouts_organization_id_fkey"),
        "checkouts",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="cascade",
    )
    op.create_foreign_key(
        op.f("customers_default_payment_method_id_fkey"),
        "customers",
        "payment_methods",
        ["default_payment_method_id"],
        ["id"],
        ondelete="set null",
    )
    op.create_foreign_key(
        op.f("customers_organization_id_fkey"),
        "customers",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="cascade",
    )
    op.create_foreign_key(
        op.f("product_prices_meter_id_fkey"),
        "product_prices",
        "meters",
        ["meter_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("product_prices_product_id_fkey"),
        "product_prices",
        "products",
        ["product_id"],
        ["id"],
        ondelete="cascade",
    )
    op.create_foreign_key(
        op.f("subscriptions_product_id_fkey"),
        "subscriptions",
        "products",
        ["product_id"],
        ["id"],
        ondelete="cascade",
    )
    op.create_foreign_key(
        op.f("subscriptions_organization_id_fkey"),
        "subscriptions",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="restrict",
    )
    op.create_foreign_key(
        op.f("subscriptions_discount_id_fkey"),
        "subscriptions",
        "discounts",
        ["discount_id"],
        ["id"],
        ondelete="set null",
    )
    public_benefits_search_vector_update = PGFunction(
        schema="public",
        signature="benefits_search_vector_update()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        NEW.search_vector := to_tsvector('english', coalesce(NEW.type, '') || ' ' || coalesce(NEW.description, ''));\n        RETURN NEW;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.create_entity(public_benefits_search_vector_update)

    public_discount_redemptions_count_increment = PGFunction(
        schema="public",
        signature="discount_redemptions_count_increment()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        UPDATE discounts\n        SET redemptions_count = redemptions_count + 1\n        WHERE id = NEW.discount_id;\n        RETURN NEW;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.create_entity(public_discount_redemptions_count_increment)

    public_discount_redemptions_count_decrement = PGFunction(
        schema="public",
        signature="discount_redemptions_count_decrement()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        UPDATE discounts\n        SET redemptions_count = redemptions_count - 1\n        WHERE id = OLD.discount_id;\n        RETURN OLD;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.create_entity(public_discount_redemptions_count_decrement)

    public_products_search_vector_update = PGFunction(
        schema="public",
        signature="products_search_vector_update()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        NEW.search_vector := to_tsvector('english', coalesce(NEW.name, '') || ' ' || coalesce(NEW.description, ''));\n        RETURN NEW;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.create_entity(public_products_search_vector_update)

    public_customers_search_vector_update = PGFunction(
        schema="public",
        signature="customers_search_vector_update()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        NEW.search_vector :=\n            setweight(to_tsvector('simple', coalesce(NEW.name, '')), 'A') ||\n            setweight(to_tsvector('simple', coalesce(NEW.email, '')), 'A') ||\n            setweight(to_tsvector('simple', coalesce(\n                regexp_replace(NEW.email, '[@._-]', ' ', 'g'), ''\n            )), 'B');\n        RETURN NEW;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.create_entity(public_customers_search_vector_update)

    public_orders_search_vector_update = PGFunction(
        schema="public",
        signature="orders_search_vector_update()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        NEW.search_vector := to_tsvector('simple', coalesce(NEW.invoice_number, '') || ' ' || coalesce(NEW.stripe_invoice_id, ''));\n        RETURN NEW;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.create_entity(public_orders_search_vector_update)

    public_benefits_benefits_search_vector_trigger = PGTrigger(
        schema="public",
        signature="benefits_search_vector_trigger",
        on_entity="public.benefits",
        is_constraint=False,
        definition="BEFORE INSERT OR UPDATE ON benefits\n    FOR EACH ROW EXECUTE FUNCTION benefits_search_vector_update()",
    )
    op.create_entity(public_benefits_benefits_search_vector_trigger)

    public_discount_redemptions_discount_redemptions_count_increment_trigger = PGTrigger(
        schema="public",
        signature="discount_redemptions_count_increment_trigger",
        on_entity="public.discount_redemptions",
        is_constraint=False,
        definition="AFTER INSERT ON discount_redemptions\n    FOR EACH ROW EXECUTE FUNCTION discount_redemptions_count_increment()",
    )
    op.create_entity(
        public_discount_redemptions_discount_redemptions_count_increment_trigger
    )

    public_discount_redemptions_discount_redemptions_count_decrement_trigger = PGTrigger(
        schema="public",
        signature="discount_redemptions_count_decrement_trigger",
        on_entity="public.discount_redemptions",
        is_constraint=False,
        definition="AFTER DELETE ON discount_redemptions\n    FOR EACH ROW EXECUTE FUNCTION discount_redemptions_count_decrement()",
    )
    op.create_entity(
        public_discount_redemptions_discount_redemptions_count_decrement_trigger
    )

    public_products_products_search_vector_trigger = PGTrigger(
        schema="public",
        signature="products_search_vector_trigger",
        on_entity="public.products",
        is_constraint=False,
        definition="BEFORE INSERT OR UPDATE ON products\n    FOR EACH ROW EXECUTE FUNCTION products_search_vector_update()",
    )
    op.create_entity(public_products_products_search_vector_trigger)

    public_customers_customers_search_vector_trigger = PGTrigger(
        schema="public",
        signature="customers_search_vector_trigger",
        on_entity="public.customers",
        is_constraint=False,
        definition="BEFORE INSERT OR UPDATE ON customers\n    FOR EACH ROW EXECUTE FUNCTION customers_search_vector_update()",
    )
    op.create_entity(public_customers_customers_search_vector_trigger)

    public_orders_orders_search_vector_trigger = PGTrigger(
        schema="public",
        signature="orders_search_vector_trigger",
        on_entity="public.orders",
        is_constraint=False,
        definition="BEFORE INSERT OR UPDATE ON orders\n    FOR EACH ROW EXECUTE FUNCTION orders_search_vector_update()",
    )
    op.create_entity(public_orders_orders_search_vector_trigger)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")

    public_orders_orders_search_vector_trigger = PGTrigger(
        schema="public",
        signature="orders_search_vector_trigger",
        on_entity="public.orders",
        is_constraint=False,
        definition="BEFORE INSERT OR UPDATE ON orders\n    FOR EACH ROW EXECUTE FUNCTION orders_search_vector_update()",
    )
    op.drop_entity(public_orders_orders_search_vector_trigger)

    public_customers_customers_search_vector_trigger = PGTrigger(
        schema="public",
        signature="customers_search_vector_trigger",
        on_entity="public.customers",
        is_constraint=False,
        definition="BEFORE INSERT OR UPDATE ON customers\n    FOR EACH ROW EXECUTE FUNCTION customers_search_vector_update()",
    )
    op.drop_entity(public_customers_customers_search_vector_trigger)

    public_products_products_search_vector_trigger = PGTrigger(
        schema="public",
        signature="products_search_vector_trigger",
        on_entity="public.products",
        is_constraint=False,
        definition="BEFORE INSERT OR UPDATE ON products\n    FOR EACH ROW EXECUTE FUNCTION products_search_vector_update()",
    )
    op.drop_entity(public_products_products_search_vector_trigger)

    public_discount_redemptions_discount_redemptions_count_decrement_trigger = PGTrigger(
        schema="public",
        signature="discount_redemptions_count_decrement_trigger",
        on_entity="public.discount_redemptions",
        is_constraint=False,
        definition="AFTER DELETE ON discount_redemptions\n    FOR EACH ROW EXECUTE FUNCTION discount_redemptions_count_decrement()",
    )
    op.drop_entity(
        public_discount_redemptions_discount_redemptions_count_decrement_trigger
    )

    public_discount_redemptions_discount_redemptions_count_increment_trigger = PGTrigger(
        schema="public",
        signature="discount_redemptions_count_increment_trigger",
        on_entity="public.discount_redemptions",
        is_constraint=False,
        definition="AFTER INSERT ON discount_redemptions\n    FOR EACH ROW EXECUTE FUNCTION discount_redemptions_count_increment()",
    )
    op.drop_entity(
        public_discount_redemptions_discount_redemptions_count_increment_trigger
    )

    public_benefits_benefits_search_vector_trigger = PGTrigger(
        schema="public",
        signature="benefits_search_vector_trigger",
        on_entity="public.benefits",
        is_constraint=False,
        definition="BEFORE INSERT OR UPDATE ON benefits\n    FOR EACH ROW EXECUTE FUNCTION benefits_search_vector_update()",
    )
    op.drop_entity(public_benefits_benefits_search_vector_trigger)

    public_orders_search_vector_update = PGFunction(
        schema="public",
        signature="orders_search_vector_update()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        NEW.search_vector := to_tsvector('simple', coalesce(NEW.invoice_number, '') || ' ' || coalesce(NEW.stripe_invoice_id, ''));\n        RETURN NEW;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.drop_entity(public_orders_search_vector_update)

    public_customers_search_vector_update = PGFunction(
        schema="public",
        signature="customers_search_vector_update()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        NEW.search_vector :=\n            setweight(to_tsvector('simple', coalesce(NEW.name, '')), 'A') ||\n            setweight(to_tsvector('simple', coalesce(NEW.email, '')), 'A') ||\n            setweight(to_tsvector('simple', coalesce(\n                regexp_replace(NEW.email, '[@._-]', ' ', 'g'), ''\n            )), 'B');\n        RETURN NEW;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.drop_entity(public_customers_search_vector_update)

    public_products_search_vector_update = PGFunction(
        schema="public",
        signature="products_search_vector_update()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        NEW.search_vector := to_tsvector('english', coalesce(NEW.name, '') || ' ' || coalesce(NEW.description, ''));\n        RETURN NEW;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.drop_entity(public_products_search_vector_update)

    public_discount_redemptions_count_decrement = PGFunction(
        schema="public",
        signature="discount_redemptions_count_decrement()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        UPDATE discounts\n        SET redemptions_count = redemptions_count - 1\n        WHERE id = OLD.discount_id;\n        RETURN OLD;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.drop_entity(public_discount_redemptions_count_decrement)

    public_discount_redemptions_count_increment = PGFunction(
        schema="public",
        signature="discount_redemptions_count_increment()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        UPDATE discounts\n        SET redemptions_count = redemptions_count + 1\n        WHERE id = NEW.discount_id;\n        RETURN NEW;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.drop_entity(public_discount_redemptions_count_increment)

    public_benefits_search_vector_update = PGFunction(
        schema="public",
        signature="benefits_search_vector_update()",
        definition="RETURNS trigger AS $$\n    BEGIN\n        NEW.search_vector := to_tsvector('english', coalesce(NEW.type, '') || ' ' || coalesce(NEW.description, ''));\n        RETURN NEW;\n    END\n    $$ LANGUAGE plpgsql",
    )
    op.drop_entity(public_benefits_search_vector_update)

    op.drop_constraint(
        op.f("subscriptions_discount_id_fkey"), "subscriptions", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("subscriptions_organization_id_fkey"), "subscriptions", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("subscriptions_product_id_fkey"), "subscriptions", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("product_prices_product_id_fkey"), "product_prices", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("product_prices_meter_id_fkey"), "product_prices", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("customers_organization_id_fkey"), "customers", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("customers_default_payment_method_id_fkey"),
        "customers",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("checkouts_organization_id_fkey"), "checkouts", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("checkouts_product_price_id_fkey"), "checkouts", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("checkouts_customer_id_fkey"), "checkouts", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("checkouts_asaas_connection_id_fkey"), "checkouts", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("checkouts_product_id_fkey"), "checkouts", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("checkouts_discount_id_fkey"), "checkouts", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("checkouts_subscription_id_fkey"), "checkouts", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("checkout_products_product_id_fkey"),
        "checkout_products",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("checkout_products_checkout_id_fkey"),
        "checkout_products",
        type_="foreignkey",
    )
    op.drop_index(
        op.f("ix_support_case_attachments_message_id"),
        table_name="support_case_attachments",
    )
    op.drop_index(
        op.f("ix_support_case_attachments_deleted_at"),
        table_name="support_case_attachments",
    )
    op.drop_index(
        op.f("ix_support_case_attachments_created_at"),
        table_name="support_case_attachments",
    )
    op.drop_index(
        op.f("ix_support_case_attachments_case_id"),
        table_name="support_case_attachments",
    )
    op.drop_table("support_case_attachments")
    op.drop_index(
        "ix_support_case_participants_unique_organization",
        table_name="support_case_participants",
        postgresql_where=sa.text("organization_id IS NOT NULL AND deleted_at IS NULL"),
    )
    op.drop_index(
        "ix_support_case_participants_unique_customer",
        table_name="support_case_participants",
        postgresql_where=sa.text("customer_id IS NOT NULL AND deleted_at IS NULL"),
    )
    op.drop_index(
        "ix_support_case_participants_unique_backoffice_user",
        table_name="support_case_participants",
        postgresql_where=sa.text(
            "backoffice_platform_user_id IS NOT NULL AND deleted_at IS NULL"
        ),
    )
    op.drop_index(
        op.f("ix_support_case_participants_deleted_at"),
        table_name="support_case_participants",
    )
    op.drop_index(
        op.f("ix_support_case_participants_created_at"),
        table_name="support_case_participants",
    )
    op.drop_index(
        op.f("ix_support_case_participants_case_id"),
        table_name="support_case_participants",
    )
    op.drop_table("support_case_participants")
    op.drop_index(
        op.f("ix_support_case_messages_type"), table_name="support_case_messages"
    )
    op.drop_index(
        op.f("ix_support_case_messages_deleted_at"), table_name="support_case_messages"
    )
    op.drop_index(
        op.f("ix_support_case_messages_created_at"), table_name="support_case_messages"
    )
    op.drop_index(
        op.f("ix_support_case_messages_case_id"), table_name="support_case_messages"
    )
    op.drop_table("support_case_messages")
    op.drop_index(op.f("ix_support_cases_type"), table_name="support_cases")
    op.drop_index(op.f("ix_support_cases_organization_id"), table_name="support_cases")
    op.drop_index(
        "ix_support_cases_dispute_dispute_id",
        table_name="support_cases",
        postgresql_where=sa.text("dispute_id IS NOT NULL AND deleted_at IS NULL"),
    )
    op.drop_index(op.f("ix_support_cases_deleted_at"), table_name="support_cases")
    op.drop_index(op.f("ix_support_cases_created_at"), table_name="support_cases")
    op.drop_table("support_cases")
    op.drop_index(op.f("ix_refunds_subscription_id"), table_name="refunds")
    op.drop_index(op.f("ix_refunds_processor_id"), table_name="refunds")
    op.drop_index(op.f("ix_refunds_payment_id"), table_name="refunds")
    op.drop_index(op.f("ix_refunds_organization_id"), table_name="refunds")
    op.drop_index(op.f("ix_refunds_order_id"), table_name="refunds")
    op.drop_index(op.f("ix_refunds_dispute_id"), table_name="refunds")
    op.drop_index(op.f("ix_refunds_deleted_at"), table_name="refunds")
    op.drop_index(op.f("ix_refunds_customer_id"), table_name="refunds")
    op.drop_index(op.f("ix_refunds_credit_note_id"), table_name="refunds")
    op.drop_index(op.f("ix_refunds_created_at"), table_name="refunds")
    op.drop_table("refunds")
    op.drop_index(op.f("ix_disputes_payment_id"), table_name="disputes")
    op.drop_index(op.f("ix_disputes_order_id"), table_name="disputes")
    op.drop_index(op.f("ix_disputes_deleted_at"), table_name="disputes")
    op.drop_index(op.f("ix_disputes_created_at"), table_name="disputes")
    op.drop_table("disputes")
    op.drop_index(
        op.f("ix_credit_note_items_deleted_at"), table_name="credit_note_items"
    )
    op.drop_index(
        op.f("ix_credit_note_items_credit_note_id"), table_name="credit_note_items"
    )
    op.drop_index(
        op.f("ix_credit_note_items_created_at"), table_name="credit_note_items"
    )
    op.drop_table("credit_note_items")
    op.drop_index(op.f("ix_billing_entry_start_timestamp"), table_name="billing_entry")
    op.drop_index(op.f("ix_billing_entry_product_price_id"), table_name="billing_entry")
    op.drop_index(
        "ix_billing_entry_pending_static",
        table_name="billing_entry",
        postgresql_where=sa.text(
            "deleted_at IS NULL AND order_item_id IS NULL AND type != 'metered'"
        ),
    )
    op.drop_index(
        "ix_billing_entry_pending_link",
        table_name="billing_entry",
        postgresql_where=sa.text("deleted_at IS NULL AND order_item_id IS NULL"),
    )
    op.drop_index(op.f("ix_billing_entry_order_item_id"), table_name="billing_entry")
    op.drop_index(op.f("ix_billing_entry_event_id"), table_name="billing_entry")
    op.drop_index(op.f("ix_billing_entry_customer_id"), table_name="billing_entry")
    op.drop_index(op.f("ix_billing_entry_created_at"), table_name="billing_entry")
    op.drop_index("ix_billing_entries_s_d_oi_pp", table_name="billing_entry")
    op.drop_table("billing_entry")
    op.drop_index(
        op.f("ix_subscription_meters_deleted_at"), table_name="subscription_meters"
    )
    op.drop_index(
        op.f("ix_subscription_meters_created_at"), table_name="subscription_meters"
    )
    op.drop_table("subscription_meters")
    op.drop_index(
        "ix_reducer_buckets_unsealed_identity",
        table_name="reducer_buckets",
        postgresql_where=sa.text("sealed_at IS NULL"),
    )
    op.drop_index(
        "ix_reducer_buckets_organization_reducer_bucket_start",
        table_name="reducer_buckets",
    )
    op.drop_index(
        "ix_reducer_buckets_identity_bucket_start_totals",
        table_name="reducer_buckets",
        postgresql_include=["count", "sum", "min", "max"],
    )
    op.drop_index(op.f("ix_reducer_buckets_deleted_at"), table_name="reducer_buckets")
    op.drop_table("reducer_buckets")
    op.drop_index(op.f("ix_payments_status"), table_name="payments")
    op.drop_index(op.f("ix_payments_processor_id"), table_name="payments")
    op.drop_index(op.f("ix_payments_processor"), table_name="payments")
    op.drop_index(op.f("ix_payments_organization_id"), table_name="payments")
    op.drop_index(op.f("ix_payments_order_id"), table_name="payments")
    op.drop_index(op.f("ix_payments_method"), table_name="payments")
    op.drop_index(op.f("ix_payments_deleted_at"), table_name="payments")
    op.drop_index(op.f("ix_payments_customer_email"), table_name="payments")
    op.drop_index(op.f("ix_payments_created_at"), table_name="payments")
    op.drop_index(op.f("ix_payments_checkout_id"), table_name="payments")
    op.drop_table("payments")
    op.drop_index(op.f("ix_order_items_order_id"), table_name="order_items")
    op.drop_index(op.f("ix_order_items_deleted_at"), table_name="order_items")
    op.drop_index(op.f("ix_order_items_created_at"), table_name="order_items")
    op.drop_table("order_items")
    op.drop_index(op.f("ix_meter_reducers_reducer_id"), table_name="meter_reducers")
    op.drop_table("meter_reducers")
    op.drop_index(
        op.f("ix_license_key_activations_license_key_id"),
        table_name="license_key_activations",
    )
    op.drop_index(
        op.f("ix_license_key_activations_deleted_at"),
        table_name="license_key_activations",
    )
    op.drop_index(
        op.f("ix_license_key_activations_created_at"),
        table_name="license_key_activations",
    )
    op.drop_table("license_key_activations")
    op.drop_index(
        op.f("ix_discount_redemptions_subscription_id"),
        table_name="discount_redemptions",
    )
    op.drop_index(
        "ix_discount_redemptions_order_id",
        table_name="discount_redemptions",
        postgresql_where=sa.text("order_id IS NOT NULL"),
    )
    op.drop_index(
        op.f("ix_discount_redemptions_discount_id"), table_name="discount_redemptions"
    )
    op.drop_index(
        op.f("ix_discount_redemptions_deleted_at"), table_name="discount_redemptions"
    )
    op.drop_index(
        op.f("ix_discount_redemptions_created_at"), table_name="discount_redemptions"
    )
    op.drop_index(
        op.f("ix_discount_redemptions_checkout_id"), table_name="discount_redemptions"
    )
    op.drop_table("discount_redemptions")
    op.drop_index(
        op.f("ix_customer_seats_subscription_id"), table_name="customer_seats"
    )
    op.drop_index(op.f("ix_customer_seats_order_id"), table_name="customer_seats")
    op.drop_index(op.f("ix_customer_seats_member_id"), table_name="customer_seats")
    op.drop_index(
        op.f("ix_customer_seats_invitation_token_hash"), table_name="customer_seats"
    )
    op.drop_index(op.f("ix_customer_seats_deleted_at"), table_name="customer_seats")
    op.drop_index(op.f("ix_customer_seats_customer_id"), table_name="customer_seats")
    op.drop_index(op.f("ix_customer_seats_created_at"), table_name="customer_seats")
    op.drop_index(
        "customer_seats_subscription_id_lower_email_active_key",
        table_name="customer_seats",
        postgresql_where=sa.text("status != 'revoked'"),
    )
    op.drop_index(
        "customer_seats_order_id_lower_email_active_key",
        table_name="customer_seats",
        postgresql_where=sa.text("status != 'revoked'"),
    )
    op.drop_table("customer_seats")
    op.drop_index(op.f("ix_customer_meters_meter_id"), table_name="customer_meters")
    op.drop_index(op.f("ix_customer_meters_deleted_at"), table_name="customer_meters")
    op.drop_index(op.f("ix_customer_meters_created_at"), table_name="customer_meters")
    op.drop_table("customer_meters")
    op.drop_index(op.f("ix_credit_notes_order_id"), table_name="credit_notes")
    op.drop_index(op.f("ix_credit_notes_deleted_at"), table_name="credit_notes")
    op.drop_index(op.f("ix_credit_notes_created_at"), table_name="credit_notes")
    op.drop_table("credit_notes")
    op.drop_index(op.f("ix_catalog_meters_meter_id"), table_name="catalog_meters")
    op.drop_index(op.f("ix_catalog_meters_deleted_at"), table_name="catalog_meters")
    op.drop_index(op.f("ix_catalog_meters_created_at"), table_name="catalog_meters")
    op.drop_table("catalog_meters")
    op.drop_index(
        "ix_billing_intervals_open_stream",
        table_name="billing_intervals",
        postgresql_where=sa.text("period_end IS NULL"),
    )
    op.drop_table("billing_intervals")
    op.drop_index(op.f("ix_benefit_grants_order_id"), table_name="benefit_grants")
    op.drop_index(
        "ix_benefit_grants_non_manual_scope_unique",
        table_name="benefit_grants",
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("deleted_at IS NULL AND manually_granted_at IS NULL"),
    )
    op.drop_index(op.f("ix_benefit_grants_member_id"), table_name="benefit_grants")
    op.drop_index(op.f("ix_benefit_grants_deleted_at"), table_name="benefit_grants")
    op.drop_index(op.f("ix_benefit_grants_customer_id"), table_name="benefit_grants")
    op.drop_index(op.f("ix_benefit_grants_created_at"), table_name="benefit_grants")
    op.drop_index(op.f("ix_benefit_grants_benefit_id"), table_name="benefit_grants")
    op.drop_index(
        "ix_benefit_grants_active_manual_unique",
        table_name="benefit_grants",
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text(
            "deleted_at IS NULL AND manually_granted_at IS NOT NULL AND manually_revoked_at IS NULL"
        ),
    )
    op.drop_table("benefit_grants")
    op.drop_index(
        op.f("ix_webhook_deliveries_webhook_event_id"), table_name="webhook_deliveries"
    )
    op.drop_index(
        "ix_webhook_deliveries_webhook_endpoint_id_created_at",
        table_name="webhook_deliveries",
    )
    op.drop_index(
        "ix_webhook_deliveries_platform_id_created_at",
        table_name="webhook_deliveries",
        postgresql_where=sa.text("platform_id IS NOT NULL"),
    )
    op.drop_index(
        "ix_webhook_deliveries_organization_id_created_at",
        table_name="webhook_deliveries",
    )
    op.drop_index(
        op.f("ix_webhook_deliveries_deleted_at"), table_name="webhook_deliveries"
    )
    op.drop_index(
        op.f("ix_webhook_deliveries_created_at"), table_name="webhook_deliveries"
    )
    op.drop_table("webhook_deliveries")
    op.drop_index(
        op.f("ix_trial_redemptions_product_id"), table_name="trial_redemptions"
    )
    op.drop_index(
        op.f("ix_trial_redemptions_payment_method_fingerprint"),
        table_name="trial_redemptions",
    )
    op.drop_index(
        op.f("ix_trial_redemptions_deleted_at"), table_name="trial_redemptions"
    )
    op.drop_index(
        op.f("ix_trial_redemptions_customer_id"), table_name="trial_redemptions"
    )
    op.drop_index(
        "ix_trial_redemptions_customer_email_lower", table_name="trial_redemptions"
    )
    op.drop_index(
        op.f("ix_trial_redemptions_created_at"), table_name="trial_redemptions"
    )
    op.drop_table("trial_redemptions")
    op.drop_index(
        "ix_subscription_updates_subscription_id_pending",
        table_name="subscription_updates",
        postgresql_where="applied_at IS NULL AND deleted_at IS NULL",
    )
    op.drop_index(
        op.f("ix_subscription_updates_subscription_id"),
        table_name="subscription_updates",
    )
    op.drop_index(
        op.f("ix_subscription_updates_product_id"), table_name="subscription_updates"
    )
    op.drop_index(
        op.f("ix_subscription_updates_deleted_at"), table_name="subscription_updates"
    )
    op.drop_index(
        op.f("ix_subscription_updates_created_at"), table_name="subscription_updates"
    )
    op.drop_index(
        op.f("ix_subscription_updates_catalog_migration_id"),
        table_name="subscription_updates",
    )
    op.drop_table("subscription_updates")
    op.drop_index(op.f("ix_product_medias_order"), table_name="product_medias")
    op.drop_index(op.f("ix_product_medias_deleted_at"), table_name="product_medias")
    op.drop_index(op.f("ix_product_medias_created_at"), table_name="product_medias")
    op.drop_table("product_medias")
    op.drop_index(
        op.f("ix_product_custom_fields_order"), table_name="product_custom_fields"
    )
    op.drop_index(
        op.f("ix_product_custom_fields_deleted_at"), table_name="product_custom_fields"
    )
    op.drop_index(
        op.f("ix_product_custom_fields_created_at"), table_name="product_custom_fields"
    )
    op.drop_table("product_custom_fields")
    op.drop_index(op.f("ix_product_benefits_order"), table_name="product_benefits")
    op.drop_index(op.f("ix_product_benefits_deleted_at"), table_name="product_benefits")
    op.drop_index(op.f("ix_product_benefits_created_at"), table_name="product_benefits")
    op.drop_table("product_benefits")
    op.drop_index(op.f("ix_orders_subscription_id"), table_name="orders")
    op.drop_index(op.f("ix_orders_status"), table_name="orders")
    op.drop_index(
        "ix_orders_search_vector", table_name="orders", postgresql_using="gin"
    )
    op.drop_index(op.f("ix_orders_product_id"), table_name="orders")
    op.drop_index(
        "ix_orders_payment_lock_acquired_at",
        table_name="orders",
        postgresql_where=sa.text("payment_lock_acquired_at IS NOT NULL"),
    )
    op.drop_index("ix_orders_organization_id_created_at", table_name="orders")
    op.drop_index(op.f("ix_orders_organization_id"), table_name="orders")
    op.drop_index(op.f("ix_orders_next_payment_attempt_at"), table_name="orders")
    op.drop_index(op.f("ix_orders_discount_id"), table_name="orders")
    op.drop_index(op.f("ix_orders_deleted_at"), table_name="orders")
    op.drop_index(
        "ix_orders_customer_id_receipt_number",
        table_name="orders",
        postgresql_where=sa.text("receipt_number IS NOT NULL"),
    )
    op.drop_index(op.f("ix_orders_customer_id"), table_name="orders")
    op.drop_index(op.f("ix_orders_created_at"), table_name="orders")
    op.drop_index(op.f("ix_orders_checkout_id"), table_name="orders")
    op.drop_index(op.f("ix_orders_billing_reason"), table_name="orders")
    op.drop_table("orders")
    op.drop_table("oauth2_token_organizations")
    op.drop_table("oauth2_authorization_code_organizations")
    op.drop_index(
        "ix_meters_organization_id_external_id",
        table_name="meters",
        postgresql_where=sa.text(
            "deleted_at IS NULL AND external_id IS NOT NULL AND is_current"
        ),
    )
    op.drop_index(op.f("ix_meters_organization_id"), table_name="meters")
    op.drop_index(op.f("ix_meters_last_billed_event_id"), table_name="meters")
    op.drop_index(op.f("ix_meters_deleted_at"), table_name="meters")
    op.drop_index(op.f("ix_meters_created_at"), table_name="meters")
    op.drop_table("meters")
    op.drop_index(op.f("ix_license_keys_organization_id"), table_name="license_keys")
    op.drop_index(op.f("ix_license_keys_member_id"), table_name="license_keys")
    op.drop_index(op.f("ix_license_keys_deleted_at"), table_name="license_keys")
    op.drop_index(op.f("ix_license_keys_customer_id"), table_name="license_keys")
    op.drop_index(op.f("ix_license_keys_created_at"), table_name="license_keys")
    op.drop_index(op.f("ix_license_keys_benefit_id"), table_name="license_keys")
    op.drop_table("license_keys")
    op.drop_index(
        "ix_federation_policies_platform_id_issuer_audience_subject",
        table_name="federation_policies",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index(
        "ix_federation_policies_organization_id_issuer_audience_subject",
        table_name="federation_policies",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index(
        op.f("ix_federation_policies_deleted_at"), table_name="federation_policies"
    )
    op.drop_index(
        op.f("ix_federation_policies_created_at"), table_name="federation_policies"
    )
    op.drop_table("federation_policies")
    op.drop_index(
        "ix_downloadables_scope_unique",
        table_name="downloadables",
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index(op.f("ix_downloadables_member_id"), table_name="downloadables")
    op.drop_index(op.f("ix_downloadables_file_id"), table_name="downloadables")
    op.drop_index(op.f("ix_downloadables_deleted_at"), table_name="downloadables")
    op.drop_index(op.f("ix_downloadables_customer_id"), table_name="downloadables")
    op.drop_index(op.f("ix_downloadables_created_at"), table_name="downloadables")
    op.drop_index(op.f("ix_downloadables_benefit_id"), table_name="downloadables")
    op.drop_table("downloadables")
    op.drop_index(
        op.f("ix_discount_products_product_id"), table_name="discount_products"
    )
    op.drop_index(
        op.f("ix_discount_products_deleted_at"), table_name="discount_products"
    )
    op.drop_index(
        op.f("ix_discount_products_created_at"), table_name="discount_products"
    )
    op.drop_table("discount_products")
    op.drop_index(
        op.f("ix_customer_session_email_otps_identity_id"),
        table_name="customer_session_email_otps",
    )
    op.drop_index(
        op.f("ix_customer_session_email_otps_expires_at"),
        table_name="customer_session_email_otps",
    )
    op.drop_index(
        op.f("ix_customer_session_email_otps_deleted_at"),
        table_name="customer_session_email_otps",
    )
    op.drop_index(
        op.f("ix_customer_session_email_otps_created_at"),
        table_name="customer_session_email_otps",
    )
    op.drop_index(
        op.f("ix_customer_session_email_otps_authentication_session_id"),
        table_name="customer_session_email_otps",
    )
    op.drop_table("customer_session_email_otps")
    op.drop_index(
        op.f("ix_checkout_link_products_product_id"),
        table_name="checkout_link_products",
    )
    op.drop_index(
        op.f("ix_checkout_link_products_deleted_at"),
        table_name="checkout_link_products",
    )
    op.drop_index(
        op.f("ix_checkout_link_products_created_at"),
        table_name="checkout_link_products",
    )
    op.drop_table("checkout_link_products")
    op.drop_index(op.f("ix_catalog_products_product_id"), table_name="catalog_products")
    op.drop_index(op.f("ix_catalog_products_deleted_at"), table_name="catalog_products")
    op.drop_index(op.f("ix_catalog_products_created_at"), table_name="catalog_products")
    op.drop_table("catalog_products")
    op.drop_index(
        op.f("ix_catalog_custom_fields_deleted_at"), table_name="catalog_custom_fields"
    )
    op.drop_index(
        op.f("ix_catalog_custom_fields_custom_field_id"),
        table_name="catalog_custom_fields",
    )
    op.drop_index(
        op.f("ix_catalog_custom_fields_created_at"), table_name="catalog_custom_fields"
    )
    op.drop_table("catalog_custom_fields")
    op.drop_index(op.f("ix_catalog_benefits_deleted_at"), table_name="catalog_benefits")
    op.drop_index(op.f("ix_catalog_benefits_created_at"), table_name="catalog_benefits")
    op.drop_index(op.f("ix_catalog_benefits_benefit_id"), table_name="catalog_benefits")
    op.drop_table("catalog_benefits")
    op.drop_index(
        op.f("ix_webhook_events_webhook_endpoint_id"), table_name="webhook_events"
    )
    op.drop_index(op.f("ix_webhook_events_type"), table_name="webhook_events")
    op.drop_index(
        op.f("ix_webhook_events_organization_id"), table_name="webhook_events"
    )
    op.drop_index(
        "ix_webhook_events_endpoint_completed",
        table_name="webhook_events",
        postgresql_include=["succeeded"],
        postgresql_where="succeeded IS NOT NULL AND deleted_at IS NULL",
    )
    op.drop_index(op.f("ix_webhook_events_deleted_at"), table_name="webhook_events")
    op.drop_index(
        "ix_webhook_events_created_at_pending",
        table_name="webhook_events",
        postgresql_include=["id"],
        postgresql_where="succeeded IS NULL AND deleted_at IS NULL AND payload IS NOT NULL AND NOT skipped",
    )
    op.drop_index(
        "ix_webhook_events_created_at_non_archived",
        table_name="webhook_events",
        postgresql_where="payload IS NOT NULL",
    )
    op.drop_index(op.f("ix_webhook_events_created_at"), table_name="webhook_events")
    op.drop_table("webhook_events")
    op.drop_index(
        "ix_products_search_vector", table_name="products", postgresql_using="gin"
    )
    op.drop_index(op.f("ix_products_recurring_interval"), table_name="products")
    op.drop_index(
        "ix_products_organization_id_external_id",
        table_name="products",
        postgresql_where=sa.text(
            "deleted_at IS NULL AND external_id IS NOT NULL AND is_current"
        ),
    )
    op.drop_index(op.f("ix_products_organization_id"), table_name="products")
    op.drop_index(op.f("ix_products_deleted_at"), table_name="products")
    op.drop_index(op.f("ix_products_created_at"), table_name="products")
    op.drop_table("products")
    op.drop_index(
        op.f("ix_oauth2_tokens_refresh_token_family_id"), table_name="oauth2_tokens"
    )
    op.drop_index(op.f("ix_oauth2_tokens_refresh_token"), table_name="oauth2_tokens")
    op.drop_index(op.f("ix_oauth2_tokens_nonce"), table_name="oauth2_tokens")
    op.drop_index(
        "ix_oauth2_tokens_expires_at",
        table_name="oauth2_tokens",
        postgresql_where=sa.text(
            "refresh_token IS NULL OR refresh_token_revoked_at != 0"
        ),
    )
    op.drop_index(op.f("ix_oauth2_tokens_deleted_at"), table_name="oauth2_tokens")
    op.drop_index(op.f("ix_oauth2_tokens_created_at"), table_name="oauth2_tokens")
    op.drop_index(op.f("ix_oauth2_tokens_agent_id"), table_name="oauth2_tokens")
    op.drop_table("oauth2_tokens")
    op.drop_table("oauth2_grant_organizations")
    op.drop_index(op.f("ix_oauth2_clients_user_id"), table_name="oauth2_clients")
    op.drop_index(
        op.f("ix_oauth2_clients_registration_access_token_hash"),
        table_name="oauth2_clients",
    )
    op.drop_index(op.f("ix_oauth2_clients_deleted_at"), table_name="oauth2_clients")
    op.drop_index(op.f("ix_oauth2_clients_created_at"), table_name="oauth2_clients")
    op.drop_index(
        op.f("ix_oauth2_clients_client_secret_hash"), table_name="oauth2_clients"
    )
    op.drop_index(op.f("ix_oauth2_clients_agent_id"), table_name="oauth2_clients")
    op.drop_table("oauth2_clients")
    op.drop_index(
        op.f("ix_oauth2_authorization_codes_deleted_at"),
        table_name="oauth2_authorization_codes",
    )
    op.drop_index(
        op.f("ix_oauth2_authorization_codes_created_at"),
        table_name="oauth2_authorization_codes",
    )
    op.drop_index(
        op.f("ix_oauth2_authorization_codes_agent_id"),
        table_name="oauth2_authorization_codes",
    )
    op.drop_table("oauth2_authorization_codes")
    op.drop_index(op.f("ix_member_sessions_member_id"), table_name="member_sessions")
    op.drop_index(op.f("ix_member_sessions_expires_at"), table_name="member_sessions")
    op.drop_index(op.f("ix_member_sessions_deleted_at"), table_name="member_sessions")
    op.drop_index(op.f("ix_member_sessions_created_at"), table_name="member_sessions")
    op.drop_table("member_sessions")
    op.drop_index(op.f("ix_events_parent_id"), table_name="events")
    op.drop_index("ix_events_organization_id_external_id", table_name="events")
    op.drop_index(
        "ix_events_organization_external_id_ingested_at_desc", table_name="events"
    )
    op.drop_index(
        "ix_events_organization_customer_id_ingested_at_desc", table_name="events"
    )
    op.drop_index("ix_events_org_timestamp_id", table_name="events")
    op.drop_index(
        "ix_events_org_source_name_external_customer_id_ingested_at",
        table_name="events",
        postgresql_where="external_customer_id IS NOT NULL",
    )
    op.drop_index(
        "ix_events_org_source_name_customer_id_ingested_at",
        table_name="events",
        postgresql_where="customer_id IS NOT NULL",
    )
    op.drop_index(
        "ix_events_org_pending_parent",
        table_name="events",
        postgresql_where="pending_parent_external_id IS NOT NULL",
    )
    op.drop_index(op.f("ix_events_name"), table_name="events")
    op.drop_index(op.f("ix_events_ingested_at"), table_name="events")
    op.drop_index(op.f("ix_events_event_type_id"), table_name="events")
    op.drop_table("events")
    op.drop_index(
        op.f("ix_customer_session_authentication_sessions_token_identifier"),
        table_name="customer_session_authentication_sessions",
    )
    op.drop_index(
        op.f("ix_customer_session_authentication_sessions_identity_id"),
        table_name="customer_session_authentication_sessions",
    )
    op.drop_index(
        op.f("ix_customer_session_authentication_sessions_expires_at"),
        table_name="customer_session_authentication_sessions",
    )
    op.drop_index(
        op.f("ix_customer_session_authentication_sessions_deleted_at"),
        table_name="customer_session_authentication_sessions",
    )
    op.drop_index(
        op.f("ix_customer_session_authentication_sessions_created_at"),
        table_name="customer_session_authentication_sessions",
    )
    op.drop_table("customer_session_authentication_sessions")
    op.drop_index(op.f("ix_custom_fields_type"), table_name="custom_fields")
    op.drop_index(op.f("ix_custom_fields_organization_id"), table_name="custom_fields")
    op.drop_index(op.f("ix_custom_fields_deleted_at"), table_name="custom_fields")
    op.drop_index(op.f("ix_custom_fields_created_at"), table_name="custom_fields")
    op.drop_index(
        "custom_fields_slug_organization_id_active_key",
        table_name="custom_fields",
        postgresql_where=sa.text("deleted_at IS NULL AND is_current"),
    )
    op.drop_table("custom_fields")
    op.drop_index(
        op.f("ix_checkout_links_payment_processor"), table_name="checkout_links"
    )
    op.drop_index(
        "ix_checkout_links_organization_id_external_id",
        table_name="checkout_links",
        postgresql_where=sa.text("deleted_at IS NULL AND external_id IS NOT NULL"),
    )
    op.drop_index(
        op.f("ix_checkout_links_organization_id"), table_name="checkout_links"
    )
    op.drop_index(op.f("ix_checkout_links_deleted_at"), table_name="checkout_links")
    op.drop_index(op.f("ix_checkout_links_created_at"), table_name="checkout_links")
    op.drop_index(op.f("ix_checkout_links_client_secret"), table_name="checkout_links")
    op.drop_table("checkout_links")
    op.drop_index(
        "ix_catalog_migrations_organization_id_running",
        table_name="catalog_migrations",
        postgresql_where=sa.text("completed_at IS NULL AND deleted_at IS NULL"),
    )
    op.drop_index(
        op.f("ix_catalog_migrations_organization_id"), table_name="catalog_migrations"
    )
    op.drop_index(
        op.f("ix_catalog_migrations_deleted_at"), table_name="catalog_migrations"
    )
    op.drop_index(
        op.f("ix_catalog_migrations_created_at"), table_name="catalog_migrations"
    )
    op.drop_index(
        op.f("ix_catalog_migrations_catalog_id"), table_name="catalog_migrations"
    )
    op.drop_table("catalog_migrations")
    op.drop_index(op.f("ix_benefits_type"), table_name="benefits")
    op.drop_index(
        "ix_benefits_search_vector", table_name="benefits", postgresql_using="gin"
    )
    op.drop_index(
        "ix_benefits_organization_id_external_id",
        table_name="benefits",
        postgresql_where=sa.text(
            "deleted_at IS NULL AND external_id IS NOT NULL AND is_current"
        ),
    )
    op.drop_index(op.f("ix_benefits_organization_id"), table_name="benefits")
    op.drop_index(op.f("ix_benefits_deleted_at"), table_name="benefits")
    op.drop_index(op.f("ix_benefits_created_at"), table_name="benefits")
    op.drop_table("benefits")
    op.drop_index(
        op.f("ix_backoffice_notes_organization_id"), table_name="backoffice_notes"
    )
    op.drop_index(
        op.f("ix_backoffice_notes_feedback_id"), table_name="backoffice_notes"
    )
    op.drop_index(op.f("ix_backoffice_notes_deleted_at"), table_name="backoffice_notes")
    op.drop_index(op.f("ix_backoffice_notes_created_at"), table_name="backoffice_notes")
    op.drop_table("backoffice_notes")
    op.drop_index(
        op.f("ix_asaas_card_tokens_deleted_at"), table_name="asaas_card_tokens"
    )
    op.drop_index(
        op.f("ix_asaas_card_tokens_created_at"), table_name="asaas_card_tokens"
    )
    op.drop_table("asaas_card_tokens")
    op.drop_index(
        "ix_webhook_endpoints_platform_id_external_id",
        table_name="webhook_endpoints",
        postgresql_where=sa.text(
            "deleted_at IS NULL AND external_id IS NOT NULL AND platform_id IS NOT NULL"
        ),
    )
    op.drop_index(
        op.f("ix_webhook_endpoints_platform_id"), table_name="webhook_endpoints"
    )
    op.drop_index(
        "ix_webhook_endpoints_organization_id_external_id",
        table_name="webhook_endpoints",
        postgresql_where=sa.text("deleted_at IS NULL AND external_id IS NOT NULL"),
    )
    op.drop_index(
        op.f("ix_webhook_endpoints_organization_id"), table_name="webhook_endpoints"
    )
    op.drop_index(
        "ix_webhook_endpoints_mcp_subscription",
        table_name="webhook_endpoints",
        postgresql_where=sa.text("format = 'mcp' AND deleted_at IS NULL"),
    )
    op.drop_index(
        op.f("ix_webhook_endpoints_deleted_at"), table_name="webhook_endpoints"
    )
    op.drop_index(
        op.f("ix_webhook_endpoints_created_at"), table_name="webhook_endpoints"
    )
    op.drop_table("webhook_endpoints")
    op.drop_table("user_session_organizations")
    op.drop_index(
        "ix_user_organizations_owner_per_org",
        table_name="user_organizations",
        postgresql_where="role = 'owner' AND deleted_at IS NULL",
    )
    op.drop_index(
        op.f("ix_user_organizations_deleted_at"), table_name="user_organizations"
    )
    op.drop_index(
        op.f("ix_user_organizations_created_at"), table_name="user_organizations"
    )
    op.drop_table("user_organizations")
    op.drop_index(op.f("ix_slack_apps_team_id"), table_name="slack_apps")
    op.drop_index(op.f("ix_slack_apps_organization_id"), table_name="slack_apps")
    op.drop_index(op.f("ix_slack_apps_deleted_at"), table_name="slack_apps")
    op.drop_index(op.f("ix_slack_apps_created_at"), table_name="slack_apps")
    op.drop_table("slack_apps")
    op.drop_index(op.f("ix_reducers_organization_id"), table_name="reducers")
    op.drop_index(op.f("ix_reducers_deleted_at"), table_name="reducers")
    op.drop_table("reducers")
    op.drop_index(
        op.f("ix_organization_sso_connections_organization_id"),
        table_name="organization_sso_connections",
    )
    op.drop_index(
        op.f("ix_organization_sso_connections_deleted_at"),
        table_name="organization_sso_connections",
    )
    op.drop_index(
        op.f("ix_organization_sso_connections_created_at"),
        table_name="organization_sso_connections",
    )
    op.drop_table("organization_sso_connections")
    op.drop_index(
        "ix_organization_invitations_pending_email",
        table_name="organization_invitations",
        postgresql_where="accepted_at IS NULL AND deleted_at IS NULL",
    )
    op.drop_index(
        op.f("ix_organization_invitations_organization_id"),
        table_name="organization_invitations",
    )
    op.drop_index(
        op.f("ix_organization_invitations_deleted_at"),
        table_name="organization_invitations",
    )
    op.drop_index(
        op.f("ix_organization_invitations_created_at"),
        table_name="organization_invitations",
    )
    op.drop_table("organization_invitations")
    op.drop_index(
        "ix_organization_emails_organization_id_created_at",
        table_name="organization_emails",
    )
    op.drop_index(
        "ix_organization_emails_email_lower", table_name="organization_emails"
    )
    op.drop_index(
        op.f("ix_organization_emails_deleted_at"), table_name="organization_emails"
    )
    op.drop_index(
        op.f("ix_organization_emails_created_at"), table_name="organization_emails"
    )
    op.drop_table("organization_emails")
    op.drop_index(
        "ix_organization_domains_organization_id_domain",
        table_name="organization_domains",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index(
        op.f("ix_organization_domains_organization_id"),
        table_name="organization_domains",
    )
    op.drop_index(
        "ix_organization_domains_domain_verified",
        table_name="organization_domains",
        postgresql_where=sa.text("deleted_at IS NULL AND verified_at IS NOT NULL"),
    )
    op.drop_index(
        op.f("ix_organization_domains_deleted_at"), table_name="organization_domains"
    )
    op.drop_index(
        op.f("ix_organization_domains_created_at"), table_name="organization_domains"
    )
    op.drop_table("organization_domains")
    op.drop_index(
        op.f("ix_organization_access_tokens_organization_id"),
        table_name="organization_access_tokens",
    )
    op.drop_index(
        op.f("ix_organization_access_tokens_expires_at"),
        table_name="organization_access_tokens",
    )
    op.drop_index(
        op.f("ix_organization_access_tokens_deleted_at"),
        table_name="organization_access_tokens",
    )
    op.drop_index(
        op.f("ix_organization_access_tokens_created_at"),
        table_name="organization_access_tokens",
    )
    op.drop_table("organization_access_tokens")
    op.drop_index(op.f("ix_oauth2_grants_user_id"), table_name="oauth2_grants")
    op.drop_index(op.f("ix_oauth2_grants_organization_id"), table_name="oauth2_grants")
    op.drop_index(op.f("ix_oauth2_grants_deleted_at"), table_name="oauth2_grants")
    op.drop_index(op.f("ix_oauth2_grants_created_at"), table_name="oauth2_grants")
    op.drop_index(op.f("ix_oauth2_grants_client_id"), table_name="oauth2_grants")
    op.drop_table("oauth2_grants")
    op.drop_index(
        op.f("ix_metric_dashboards_organization_id"), table_name="metric_dashboards"
    )
    op.drop_index(
        op.f("ix_metric_dashboards_deleted_at"), table_name="metric_dashboards"
    )
    op.drop_index(
        op.f("ix_metric_dashboards_created_at"), table_name="metric_dashboards"
    )
    op.drop_table("metric_dashboards")
    op.drop_index(
        "members_customer_id_owner_active_key",
        table_name="members",
        postgresql_where=sa.text("deleted_at IS NULL AND role = 'owner'"),
    )
    op.drop_index(
        "members_customer_id_external_id_active_key",
        table_name="members",
        postgresql_where=sa.text("deleted_at IS NULL AND external_id IS NOT NULL"),
    )
    op.drop_index(
        "members_customer_id_email_case_insensitive_active_key",
        table_name="members",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index(
        "ix_members_organization_id_lower_email_active",
        table_name="members",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index(op.f("ix_members_organization_id"), table_name="members")
    op.drop_index(op.f("ix_members_deleted_at"), table_name="members")
    op.drop_index(op.f("ix_members_customer_id"), table_name="members")
    op.drop_index(op.f("ix_members_created_at"), table_name="members")
    op.drop_table("members")
    op.drop_index(op.f("ix_files_path"), table_name="files")
    op.drop_index(op.f("ix_files_organization_id"), table_name="files")
    op.drop_index(op.f("ix_files_deleted_at"), table_name="files")
    op.drop_index(op.f("ix_files_created_at"), table_name="files")
    op.drop_table("files")
    op.drop_index("ix_feedbacks_user_id_created_at", table_name="feedbacks")
    op.drop_index("ix_feedbacks_status_created_at", table_name="feedbacks")
    op.drop_index(op.f("ix_feedbacks_organization_id"), table_name="feedbacks")
    op.drop_index(op.f("ix_feedbacks_deleted_at"), table_name="feedbacks")
    op.drop_index(op.f("ix_feedbacks_created_at"), table_name="feedbacks")
    op.drop_table("feedbacks")
    op.drop_index(op.f("ix_event_types_organization_id"), table_name="event_types")
    op.drop_index(op.f("ix_event_types_deleted_at"), table_name="event_types")
    op.drop_index(op.f("ix_event_types_created_at"), table_name="event_types")
    op.drop_table("event_types")
    op.drop_table("event_sequences")
    op.drop_index(op.f("ix_email_otps_identity_id"), table_name="email_otps")
    op.drop_index(op.f("ix_email_otps_expires_at"), table_name="email_otps")
    op.drop_index(op.f("ix_email_otps_deleted_at"), table_name="email_otps")
    op.drop_index(op.f("ix_email_otps_created_at"), table_name="email_otps")
    op.drop_index(
        op.f("ix_email_otps_authentication_session_id"), table_name="email_otps"
    )
    op.drop_table("email_otps")
    op.drop_index(op.f("ix_discounts_organization_id"), table_name="discounts")
    op.drop_index(op.f("ix_discounts_deleted_at"), table_name="discounts")
    op.drop_index(op.f("ix_discounts_created_at"), table_name="discounts")
    op.drop_index(
        "ix_discounts_code_uniqueness",
        table_name="discounts",
        postgresql_where="deleted_at IS NULL",
    )
    op.drop_index(op.f("ix_discounts_code"), table_name="discounts")
    op.drop_table("discounts")
    op.drop_index(
        op.f("ix_discord_guild_connections_user_id"),
        table_name="discord_guild_connections",
    )
    op.drop_index(
        "ix_discord_guild_connections_organization_id_guild_id",
        table_name="discord_guild_connections",
        postgresql_where="deleted_at IS NULL",
    )
    op.drop_index(
        op.f("ix_discord_guild_connections_organization_id"),
        table_name="discord_guild_connections",
    )
    op.drop_index(
        op.f("ix_discord_guild_connections_guild_id"),
        table_name="discord_guild_connections",
    )
    op.drop_index(
        op.f("ix_discord_guild_connections_deleted_at"),
        table_name="discord_guild_connections",
    )
    op.drop_index(
        op.f("ix_discord_guild_connections_created_at"),
        table_name="discord_guild_connections",
    )
    op.drop_table("discord_guild_connections")
    op.drop_index(
        op.f("ix_customer_email_verifications_token_hash"),
        table_name="customer_email_verifications",
    )
    op.drop_index(
        op.f("ix_customer_email_verifications_expires_at"),
        table_name="customer_email_verifications",
    )
    op.drop_index(
        op.f("ix_customer_email_verifications_deleted_at"),
        table_name="customer_email_verifications",
    )
    op.drop_index(
        op.f("ix_customer_email_verifications_customer_id"),
        table_name="customer_email_verifications",
    )
    op.drop_index(
        op.f("ix_customer_email_verifications_created_at"),
        table_name="customer_email_verifications",
    )
    op.drop_table("customer_email_verifications")
    op.drop_index(op.f("ix_catalogs_parent_id"), table_name="catalogs")
    op.drop_index(
        "ix_catalogs_organization_id_live",
        table_name="catalogs",
        postgresql_where=sa.text("status = 'live' AND deleted_at IS NULL"),
    )
    op.drop_index(op.f("ix_catalogs_deleted_at"), table_name="catalogs")
    op.drop_index(op.f("ix_catalogs_created_at"), table_name="catalogs")
    op.drop_table("catalogs")
    op.drop_index(
        op.f("ix_asaas_connections_deleted_at"), table_name="asaas_connections"
    )
    op.drop_index(
        op.f("ix_asaas_connections_created_at"), table_name="asaas_connections"
    )
    op.drop_index(
        "ix_asaas_connections_active",
        table_name="asaas_connections",
        postgresql_where=sa.text("enabled AND deleted_at IS NULL"),
    )
    op.drop_table("asaas_connections")
    op.drop_index(op.f("ix_agents_deleted_at"), table_name="agents")
    op.drop_index(op.f("ix_agents_created_at"), table_name="agents")
    op.drop_index(op.f("ix_agents_claimed_by_user_id"), table_name="agents")
    op.drop_table("agents")
    op.drop_index(op.f("ix_user_sessions_expires_at"), table_name="user_sessions")
    op.drop_index(op.f("ix_user_sessions_deleted_at"), table_name="user_sessions")
    op.drop_index(op.f("ix_user_sessions_created_at"), table_name="user_sessions")
    op.drop_table("user_sessions")
    op.drop_table("user_notifications")
    op.drop_index(op.f("ix_totp_enrollments_deleted_at"), table_name="totp_enrollments")
    op.drop_index(op.f("ix_totp_enrollments_created_at"), table_name="totp_enrollments")
    op.drop_table("totp_enrollments")
    op.drop_index(
        op.f("ix_subscription_product_prices_deleted_at"),
        table_name="subscription_product_prices",
    )
    op.drop_index(
        op.f("ix_subscription_product_prices_created_at"),
        table_name="subscription_product_prices",
    )
    op.drop_table("subscription_product_prices")
    op.drop_index(
        op.f("ix_personal_access_tokens_expires_at"),
        table_name="personal_access_tokens",
    )
    op.drop_index(
        op.f("ix_personal_access_tokens_deleted_at"),
        table_name="personal_access_tokens",
    )
    op.drop_index(
        op.f("ix_personal_access_tokens_created_at"),
        table_name="personal_access_tokens",
    )
    op.drop_table("personal_access_tokens")
    op.drop_index(
        op.f("ix_payment_recovery_sessions_payment_method_id"),
        table_name="payment_recovery_sessions",
    )
    op.drop_index(
        op.f("ix_payment_recovery_sessions_expires_at"),
        table_name="payment_recovery_sessions",
    )
    op.drop_table("payment_recovery_sessions")
    op.drop_index(
        "ix_organizations_status_priority",
        table_name="organizations",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index(
        "ix_organizations_slug_trgm", table_name="organizations", postgresql_using="gin"
    )
    op.drop_index(
        "ix_organizations_slug_history",
        table_name="organizations",
        postgresql_using="gin",
        postgresql_ops={"slug_history": "jsonb_path_ops"},
    )
    op.drop_index(
        "ix_organizations_platform_id_slug",
        table_name="organizations",
        postgresql_where=sa.text("slug IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "ix_organizations_platform_id_external_id",
        table_name="organizations",
        postgresql_where=sa.text("external_id IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "ix_organizations_name_trgm",
        table_name="organizations",
        postgresql_using="gin",
        postgresql_ops={"name": "gin_trgm_ops"},
    )
    op.drop_index(op.f("ix_organizations_name"), table_name="organizations")
    op.drop_index(
        "ix_organizations_email_trgm",
        table_name="organizations",
        postgresql_using="gin",
        postgresql_ops={"email": "gin_trgm_ops"},
    )
    op.drop_index(op.f("ix_organizations_deleted_at"), table_name="organizations")
    op.drop_index(op.f("ix_organizations_created_at"), table_name="organizations")
    op.drop_table("organizations")
    op.drop_index(op.f("ix_oauth_accounts_deleted_at"), table_name="oauth_accounts")
    op.drop_index(op.f("ix_oauth_accounts_created_at"), table_name="oauth_accounts")
    op.drop_index("idx_user_id_platform", table_name="oauth_accounts")
    op.drop_table("oauth_accounts")
    op.drop_index(op.f("ix_oauth2_states_token_identifier"), table_name="oauth2_states")
    op.drop_index(op.f("ix_oauth2_states_identity_id"), table_name="oauth2_states")
    op.drop_index(op.f("ix_oauth2_states_expires_at"), table_name="oauth2_states")
    op.drop_index(op.f("ix_oauth2_states_deleted_at"), table_name="oauth2_states")
    op.drop_index(op.f("ix_oauth2_states_created_at"), table_name="oauth2_states")
    op.drop_table("oauth2_states")
    op.drop_index("ix_notifications_user_id_created_at", table_name="notifications")
    op.drop_index(op.f("ix_notifications_deleted_at"), table_name="notifications")
    op.drop_index(op.f("ix_notifications_created_at"), table_name="notifications")
    op.drop_table("notifications")
    op.drop_index(
        "ix_notification_recipients_expo_push_token",
        table_name="notification_recipients",
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        op.f("ix_notification_recipients_deleted_at"),
        table_name="notification_recipients",
    )
    op.drop_index(
        op.f("ix_notification_recipients_created_at"),
        table_name="notification_recipients",
    )
    op.drop_table("notification_recipients")
    op.drop_index(
        op.f("ix_email_verification_token_hash"), table_name="email_verification"
    )
    op.drop_index(
        op.f("ix_email_verification_expires_at"), table_name="email_verification"
    )
    op.drop_index(
        op.f("ix_email_verification_deleted_at"), table_name="email_verification"
    )
    op.drop_index(
        op.f("ix_email_verification_created_at"), table_name="email_verification"
    )
    op.drop_table("email_verification")
    op.drop_index(
        op.f("ix_customer_sessions_expires_at"), table_name="customer_sessions"
    )
    op.drop_index(
        op.f("ix_customer_sessions_deleted_at"), table_name="customer_sessions"
    )
    op.drop_index(
        op.f("ix_customer_sessions_customer_id"), table_name="customer_sessions"
    )
    op.drop_index(
        op.f("ix_customer_sessions_created_at"), table_name="customer_sessions"
    )
    op.drop_table("customer_sessions")
    op.drop_index(
        op.f("ix_backup_codes_enrollments_deleted_at"),
        table_name="backup_codes_enrollments",
    )
    op.drop_index(
        op.f("ix_backup_codes_enrollments_created_at"),
        table_name="backup_codes_enrollments",
    )
    op.drop_table("backup_codes_enrollments")
    op.drop_index(
        op.f("ix_backoffice_user_sessions_user_id"),
        table_name="backoffice_user_sessions",
    )
    op.drop_index(
        op.f("ix_backoffice_user_sessions_expires_at"),
        table_name="backoffice_user_sessions",
    )
    op.drop_index(
        op.f("ix_backoffice_user_sessions_deleted_at"),
        table_name="backoffice_user_sessions",
    )
    op.drop_index(
        op.f("ix_backoffice_user_sessions_created_at"),
        table_name="backoffice_user_sessions",
    )
    op.drop_table("backoffice_user_sessions")
    op.drop_index(
        op.f("ix_backoffice_user_items_deleted_at"), table_name="backoffice_user_items"
    )
    op.drop_index(
        op.f("ix_backoffice_user_items_created_at"), table_name="backoffice_user_items"
    )
    op.drop_table("backoffice_user_items")
    op.drop_index(
        op.f("ix_backoffice_authentication_sessions_token_identifier"),
        table_name="backoffice_authentication_sessions",
    )
    op.drop_index(
        op.f("ix_backoffice_authentication_sessions_identity_id"),
        table_name="backoffice_authentication_sessions",
    )
    op.drop_index(
        op.f("ix_backoffice_authentication_sessions_expires_at"),
        table_name="backoffice_authentication_sessions",
    )
    op.drop_index(
        op.f("ix_backoffice_authentication_sessions_deleted_at"),
        table_name="backoffice_authentication_sessions",
    )
    op.drop_index(
        op.f("ix_backoffice_authentication_sessions_created_at"),
        table_name="backoffice_authentication_sessions",
    )
    op.drop_table("backoffice_authentication_sessions")
    op.drop_index(
        op.f("ix_authentication_sessions_token_identifier"),
        table_name="authentication_sessions",
    )
    op.drop_index(
        op.f("ix_authentication_sessions_identity_id"),
        table_name="authentication_sessions",
    )
    op.drop_index(
        op.f("ix_authentication_sessions_expires_at"),
        table_name="authentication_sessions",
    )
    op.drop_index(
        op.f("ix_authentication_sessions_deleted_at"),
        table_name="authentication_sessions",
    )
    op.drop_index(
        op.f("ix_authentication_sessions_created_at"),
        table_name="authentication_sessions",
    )
    op.drop_table("authentication_sessions")
    op.drop_index("ix_users_email_case_insensitive", table_name="users")
    op.drop_index(op.f("ix_users_deleted_at"), table_name="users")
    op.drop_index(op.f("ix_users_created_at"), table_name="users")
    op.drop_table("users")
    op.drop_index(op.f("ix_tasks_eta"), table_name="tasks")
    op.drop_index(
        "ix_tasks_debounce_key",
        table_name="tasks",
        postgresql_where=sa.text("debounce_key IS NOT NULL"),
    )
    op.drop_index(op.f("ix_tasks_created_at"), table_name="tasks")
    op.drop_table("tasks")
    op.drop_index(
        "ix_subscriptions_trial_ended_schedule",
        table_name="subscriptions",
        postgresql_where="scheduler_locked_at IS NULL AND status = 'trial_ended' AND ends_at IS NOT NULL",
    )
    op.drop_index(
        "ix_subscriptions_status_current_period_end", table_name="subscriptions"
    )
    op.drop_index(op.f("ix_subscriptions_started_at"), table_name="subscriptions")
    op.drop_index(
        op.f("ix_subscriptions_scheduler_locked_at"), table_name="subscriptions"
    )
    op.drop_index(op.f("ix_subscriptions_resumes_at"), table_name="subscriptions")
    op.drop_index(
        "ix_subscriptions_resume_schedule",
        table_name="subscriptions",
        postgresql_where="scheduler_locked_at IS NULL AND status = 'paused' AND resumes_at IS NOT NULL",
    )
    op.drop_index(
        op.f("ix_subscriptions_recurring_interval"), table_name="subscriptions"
    )
    op.drop_index(op.f("ix_subscriptions_product_id"), table_name="subscriptions")
    op.drop_index(
        op.f("ix_subscriptions_payment_method_id"), table_name="subscriptions"
    )
    op.drop_index(op.f("ix_subscriptions_paused_at"), table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_organization_id"), table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_ends_at"), table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_ended_at"), table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_discount_id"), table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_deleted_at"), table_name="subscriptions")
    op.drop_index(
        "ix_subscriptions_cycle_schedule",
        table_name="subscriptions",
        postgresql_where=sa.text(
            "scheduler_locked_at IS NULL AND status IN ('active', 'past_due', 'trialing') AND current_period_end IS NOT NULL"
        ),
    )
    op.drop_index("ix_subscriptions_customer_id_status", table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_created_at"), table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_checkout_id"), table_name="subscriptions")
    op.drop_index(op.f("ix_subscriptions_canceled_at"), table_name="subscriptions")
    op.drop_table("subscriptions")
    op.drop_index(
        "ix_staged_events_organization_id_timestamp", table_name="staged_events"
    )
    op.drop_index(
        "ix_staged_events_organization_id_external_id",
        table_name="staged_events",
        postgresql_where="external_id IS NOT NULL",
    )
    op.drop_table("staged_events")
    op.drop_table("scheduled_crons")
    op.drop_index(op.f("ix_product_prices_source"), table_name="product_prices")
    op.drop_index(op.f("ix_product_prices_product_id"), table_name="product_prices")
    op.drop_index(op.f("ix_product_prices_meter_id"), table_name="product_prices")
    op.drop_index(op.f("ix_product_prices_deleted_at"), table_name="product_prices")
    op.drop_index(op.f("ix_product_prices_created_at"), table_name="product_prices")
    op.drop_index(
        op.f("ix_product_prices_checkout_product_id"), table_name="product_prices"
    )
    op.drop_index(op.f("ix_product_prices_amount_type"), table_name="product_prices")
    op.drop_table("product_prices")
    op.drop_index(op.f("ix_platforms_deleted_at"), table_name="platforms")
    op.drop_index(op.f("ix_platforms_created_at"), table_name="platforms")
    op.drop_table("platforms")
    op.drop_index(op.f("ix_payment_methods_type"), table_name="payment_methods")
    op.drop_index(op.f("ix_payment_methods_processor_id"), table_name="payment_methods")
    op.drop_index(op.f("ix_payment_methods_processor"), table_name="payment_methods")
    op.drop_index(op.f("ix_payment_methods_deleted_at"), table_name="payment_methods")
    op.drop_index(op.f("ix_payment_methods_customer_id"), table_name="payment_methods")
    op.drop_index(op.f("ix_payment_methods_created_at"), table_name="payment_methods")
    op.drop_table("payment_methods")
    op.drop_index(op.f("ix_external_events_task_name"), table_name="external_events")
    op.drop_index(op.f("ix_external_events_source"), table_name="external_events")
    op.drop_index(op.f("ix_external_events_handled_at"), table_name="external_events")
    op.drop_index(op.f("ix_external_events_external_id"), table_name="external_events")
    op.drop_index(op.f("ix_external_events_deleted_at"), table_name="external_events")
    op.drop_index(op.f("ix_external_events_created_at"), table_name="external_events")
    op.drop_table("external_events")
    op.drop_index(
        "ix_email_logs_to_email_addr_trgm",
        table_name="email_logs",
        postgresql_using="gin",
        postgresql_ops={"to_email_addr": "gin_trgm_ops"},
    )
    op.drop_index(op.f("ix_email_logs_to_email_addr"), table_name="email_logs")
    op.drop_index(op.f("ix_email_logs_status"), table_name="email_logs")
    op.drop_index(op.f("ix_email_logs_processor_id"), table_name="email_logs")
    op.drop_index(op.f("ix_email_logs_organization_id"), table_name="email_logs")
    op.drop_index(op.f("ix_email_logs_email_template"), table_name="email_logs")
    op.drop_index(op.f("ix_email_logs_deleted_at"), table_name="email_logs")
    op.drop_index(
        "ix_email_logs_deduplication_key",
        table_name="email_logs",
        postgresql_where="deduplication_key IS NOT NULL",
    )
    op.drop_index(op.f("ix_email_logs_created_at"), table_name="email_logs")
    op.drop_table("email_logs")
    op.drop_index(op.f("ix_customers_short_id"), table_name="customers")
    op.drop_index(
        "ix_customers_search_vector", table_name="customers", postgresql_using="gin"
    )
    op.drop_index(
        "ix_customers_organization_id_email_not_null",
        table_name="customers",
        postgresql_where=sa.text("email IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(op.f("ix_customers_organization_id"), table_name="customers")
    op.drop_index(
        "ix_customers_name_trgm",
        table_name="customers",
        postgresql_using="gin",
        postgresql_ops={"name": "gin_trgm_ops"},
    )
    op.drop_index(op.f("ix_customers_meters_updated_at"), table_name="customers")
    op.drop_index(op.f("ix_customers_meters_dirtied_at"), table_name="customers")
    op.drop_index(
        "ix_customers_external_id_trgm",
        table_name="customers",
        postgresql_using="gin",
        postgresql_ops={"external_id": "gin_trgm_ops"},
    )
    op.drop_index(
        "ix_customers_external_id_pattern",
        table_name="customers",
        postgresql_ops={"external_id": "text_pattern_ops"},
    )
    op.drop_index(
        "ix_customers_email_trgm",
        table_name="customers",
        postgresql_using="gin",
        postgresql_ops={"email": "gin_trgm_ops"},
    )
    op.drop_index(
        "ix_customers_email_not_null",
        table_name="customers",
        postgresql_where=sa.text("email IS NOT NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "ix_customers_deleted_at_id",
        table_name="customers",
        postgresql_where=sa.text("deleted_at IS NOT NULL"),
    )
    op.drop_index(op.f("ix_customers_deleted_at"), table_name="customers")
    op.drop_index(
        op.f("ix_customers_default_payment_method_id"), table_name="customers"
    )
    op.drop_index(op.f("ix_customers_created_at"), table_name="customers")
    op.drop_index(
        "ix_customers_billing_name_trgm",
        table_name="customers",
        postgresql_using="gin",
        postgresql_ops={"billing_name": "gin_trgm_ops"},
    )
    op.drop_table("customers")
    op.drop_index(op.f("ix_checkouts_subscription_id"), table_name="checkouts")
    op.drop_index(op.f("ix_checkouts_status"), table_name="checkouts")
    op.drop_index(
        "ix_checkouts_product_id",
        table_name="checkouts",
        postgresql_where="product_id IS NOT NULL",
    )
    op.drop_index(op.f("ix_checkouts_payment_processor"), table_name="checkouts")
    op.drop_index("ix_checkouts_organization_id_created_at", table_name="checkouts")
    op.drop_index(op.f("ix_checkouts_organization_id"), table_name="checkouts")
    op.drop_index(op.f("ix_checkouts_expires_at"), table_name="checkouts")
    op.drop_index(op.f("ix_checkouts_deleted_at"), table_name="checkouts")
    op.drop_index(
        "ix_checkouts_customer_id",
        table_name="checkouts",
        postgresql_where="customer_id IS NOT NULL",
    )
    op.drop_index(
        "ix_checkouts_created_at_pending_anonymization",
        table_name="checkouts",
        postgresql_where="anonymized_at IS NULL AND status = 'expired'",
    )
    op.drop_index(op.f("ix_checkouts_created_at"), table_name="checkouts")
    op.drop_index(op.f("ix_checkouts_client_secret"), table_name="checkouts")
    op.drop_table("checkouts")
    op.drop_index(
        op.f("ix_checkout_products_deleted_at"), table_name="checkout_products"
    )
    op.drop_index(
        op.f("ix_checkout_products_created_at"), table_name="checkout_products"
    )
    op.drop_table("checkout_products")
    op.drop_index(
        op.f("ix_backoffice_users_provider_id"), table_name="backoffice_users"
    )
    op.drop_index("ix_backoffice_users_normalized_email", table_name="backoffice_users")
    op.drop_index(op.f("ix_backoffice_users_deleted_at"), table_name="backoffice_users")
    op.drop_index(op.f("ix_backoffice_users_created_at"), table_name="backoffice_users")
    op.drop_table("backoffice_users")
    public_generate_customer_short_id = PGFunction(
        schema="public",
        signature="generate_customer_short_id(creation_timestamp TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp())",
        definition="RETURNS bigint AS $$\n    DECLARE\n        our_epoch bigint := 1672531200000; -- 2023-01-01 in milliseconds\n        seq_id bigint;\n        now_millis bigint;\n        result bigint;\n    BEGIN\n        -- Get sequence number modulo 1024 (10 bits)\n        SELECT nextval('customer_short_id_seq') % 1024 INTO seq_id;\n\n        -- Use provided timestamp (defaults to clock_timestamp())\n        SELECT FLOOR(EXTRACT(EPOCH FROM creation_timestamp) * 1000) INTO now_millis;\n\n        -- 42 bits timestamp (milliseconds) | 10 bits sequence = 52 bits total\n        -- Capacity\\: 1,024 IDs per millisecond (over 1 million per second)\n        -- Combine\\: (timestamp - epoch) << 10 | sequence\n        result := (now_millis - our_epoch) << 10;\n        result := result | seq_id;\n\n        RETURN result;\n    END;\n    $$ LANGUAGE plpgsql",
    )
    op.drop_entity(public_generate_customer_short_id)

    op.execute("DROP SEQUENCE customer_short_id_seq")
    public_pg_trgm = PGExtension(schema="public", signature="pg_trgm")
    op.drop_entity(public_pg_trgm)

    public_citext = PGExtension(schema="public", signature="citext")
    op.drop_entity(public_citext)
