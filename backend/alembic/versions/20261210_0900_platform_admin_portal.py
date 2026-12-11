"""Platform admin portal tables.

Revision ID: 20261210_platform_admin_portal
Revises: 20261202_inbound_attachments

Creates the platform-side schema: staff accounts, billing, usage, logs and
operations. These tables are **platform-scoped, not tenant-scoped** — the admin
portal is cross-tenant by definition, so they carry no ``business_id`` and are
not Row-Level Security protected. The one exception is ``platform_audit_log``,
which records which tenant an action touched.

``platform_audit_log`` gets the same append-only trigger as the tenant
``audit_log``: UPDATE and DELETE are refused at the database level, so there
is no path to rewrite history even by mistake (AD-T07).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "20261210_platform_admin_portal"
down_revision: str | None = "20261202_inbound_attachments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- Staff -----------------------------------------------------------
    op.create_table(
        "platform_admins",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("totp_secret", sa.String(255)),
        sa.Column("totp_enrolled_at", sa.DateTime(timezone=True)),
        sa.Column("session_revoked_at", sa.DateTime(timezone=True)),
        sa.Column("last_login_at", sa.DateTime(timezone=True)),
        sa.Column("password_changed_at", sa.DateTime(timezone=True)),
        sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("email", name="uq_platform_admins_email"),
    )
    op.create_index(
        "ix_platform_admins_role_is_active", "platform_admins", ["role", "is_active"]
    )

    op.create_table(
        "platform_role_grants",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("admin_id", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="CASCADE"), nullable=False),
        sa.Column("permission", sa.String(64), nullable=False),
        sa.Column("granted_by", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="SET NULL")),
        sa.Column("reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("admin_id", "permission", name="uq_platform_role_grants_admin_id_permission"),
    )
    op.create_index("ix_platform_role_grants_admin_id", "platform_role_grants", ["admin_id"])

    # --- Audit -----------------------------------------------------------
    op.create_table(
        "platform_audit_log",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("actor_admin_id", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="SET NULL")),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target_type", sa.String(64), nullable=False),
        sa.Column("target_id", sa.String(255), nullable=False),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="SET NULL")),
        sa.Column("reason", sa.Text()),
        sa.Column("before_hash", sa.String(64)),
        sa.Column("after_hash", sa.String(64)),
        sa.Column(
            "metadata_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("ip_address", sa.String(45)),
        sa.Column("user_agent", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_platform_audit_log_created_at", "platform_audit_log", ["created_at"])
    op.create_index(
        "ix_platform_audit_log_business_id_created_at",
        "platform_audit_log",
        ["business_id", "created_at"],
    )
    op.create_index(
        "ix_platform_audit_log_action_created_at", "platform_audit_log", ["action", "created_at"]
    )
    op.create_index("ix_platform_audit_log_actor_admin_id", "platform_audit_log", ["actor_admin_id"])
    op.create_index("ix_platform_audit_log_business_id", "platform_audit_log", ["business_id"])

    # --- Billing ---------------------------------------------------------
    op.create_table(
        "plans",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("price_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="BDT"),
        sa.Column("interval", sa.String(16), nullable=False, server_default="month"),
        sa.Column("trial_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("code", name="uq_plans_code"),
    )
    op.create_index("ix_plans_status", "plans", ["status"])

    op.create_table(
        "plan_limits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("metric", sa.String(32), nullable=False),
        sa.Column("limit_value", sa.Integer(), nullable=False),
        sa.Column("period", sa.String(16), nullable=False, server_default="month"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("plan_id", "metric", name="uq_plan_limits_plan_id_metric"),
    )
    op.create_index("ix_plan_limits_plan_id", "plan_limits", ["plan_id"])

    op.create_table(
        "plan_features",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("feature", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("plan_id", "feature", name="uq_plan_features_plan_id_feature"),
    )
    op.create_index("ix_plan_features_plan_id", "plan_features", ["plan_id"])

    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("plans.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("pending_plan_id", sa.Uuid(), sa.ForeignKey("plans.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(24), nullable=False, server_default="trialing"),
        sa.Column("period_start", sa.DateTime(timezone=True)),
        sa.Column("period_end", sa.DateTime(timezone=True)),
        sa.Column("trial_end", sa.DateTime(timezone=True)),
        sa.Column("cancel_at_period_end", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("canceled_at", sa.DateTime(timezone=True)),
        sa.Column("discount_percent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("coupon_code", sa.String(64)),
        sa.Column("comp_amount_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("mrr_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("suspended_reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("business_id", name="uq_subscriptions_business_id"),
    )
    op.create_index("ix_subscriptions_business_id", "subscriptions", ["business_id"])
    op.create_index("ix_subscriptions_status", "subscriptions", ["status"])
    op.create_index(
        "ix_subscriptions_status_period_end", "subscriptions", ["status", "period_end"]
    )

    op.create_table(
        "subscription_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("subscription_id", sa.Uuid(), sa.ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("from_status", sa.String(24)),
        sa.Column("to_status", sa.String(24)),
        sa.Column("reason", sa.Text()),
        sa.Column(
            "metadata_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_subscription_events_subscription_id_created_at",
        "subscription_events",
        ["subscription_id", "created_at"],
    )
    op.create_index(
        "ix_subscription_events_business_id", "subscription_events", ["business_id"]
    )
    op.create_index(
        "ix_subscription_events_subscription_id", "subscription_events", ["subscription_id"]
    )

    op.create_table(
        "invoices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subscription_id", sa.Uuid(), sa.ForeignKey("subscriptions.id", ondelete="SET NULL")),
        sa.Column("number", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="open"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="BDT"),
        sa.Column("subtotal_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("discount_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("period_start", sa.DateTime(timezone=True)),
        sa.Column("period_end", sa.DateTime(timezone=True)),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("pdf_path", sa.String(255)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("number", name="uq_invoices_number"),
    )
    op.create_index("ix_invoices_business_id_created_at", "invoices", ["business_id", "created_at"])
    op.create_index("ix_invoices_business_id", "invoices", ["business_id"])
    op.create_index("ix_invoices_status_due_at", "invoices", ["status", "due_at"])
    op.create_index("ix_invoices_subscription_id", "invoices", ["subscription_id"])

    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), sa.ForeignKey("invoices.id", ondelete="SET NULL")),
        sa.Column("subscription_id", sa.Uuid(), sa.ForeignKey("subscriptions.id", ondelete="SET NULL")),
        sa.Column("provider", sa.String(32), nullable=False, server_default="mock"),
        sa.Column("provider_event_id", sa.String(255), nullable=False),
        sa.Column("provider_payment_id", sa.String(255)),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("amount_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(3), nullable=False, server_default="BDT"),
        sa.Column("failure_code", sa.String(64)),
        sa.Column("failure_message", sa.Text()),
        sa.Column("refunded_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "metadata_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        # The webhook idempotency key: the same provider event delivered twice
        # must not create a second payment (AD-T04).
        sa.UniqueConstraint("provider", "provider_event_id", name="uq_payments_provider_provider_event_id"),
    )
    op.create_index("ix_payments_business_id_created_at", "payments", ["business_id", "created_at"])
    op.create_index("ix_payments_business_id", "payments", ["business_id"])
    op.create_index("ix_payments_invoice_id", "payments", ["invoice_id"])
    op.create_index("ix_payments_subscription_id", "payments", ["subscription_id"])
    op.create_index("ix_payments_status_created_at", "payments", ["status", "created_at"])

    op.create_table(
        "coupons",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("percent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("amount_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_redemptions", sa.Integer()),
        sa.Column("redemption_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("code", name="uq_coupons_code"),
    )

    # --- Usage & limits ---------------------------------------------------
    op.create_table(
        "usage_counters",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("metric", sa.String(32), nullable=False),
        sa.Column("period_key", sa.String(16), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_minor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "business_id", "metric", "period_key", name="uq_usage_counters_business_id_metric_period_key"
        ),
    )
    op.create_index("ix_usage_counters_business_id", "usage_counters", ["business_id"])
    op.create_index("ix_usage_counters_metric_period_key", "usage_counters", ["metric", "period_key"])

    op.create_table(
        "limit_overrides",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("metric", sa.String(32), nullable=False),
        sa.Column("limit_value", sa.Integer(), nullable=False),
        sa.Column("period", sa.String(16), nullable=False, server_default="month"),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("granted_by", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="SET NULL")),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("business_id", "metric", name="uq_limit_overrides_business_id_metric"),
    )
    op.create_index("ix_limit_overrides_business_id", "limit_overrides", ["business_id"])

    op.create_table(
        "ai_cost_caps",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period_key", sa.String(16), nullable=False),
        sa.Column("cap_minor", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("granted_by", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("business_id", "period_key", name="uq_ai_cost_caps_business_id_period_key"),
    )
    op.create_index("ix_ai_cost_caps_business_id", "ai_cost_caps", ["business_id"])

    # --- Operations -------------------------------------------------------
    op.create_table(
        "feature_flags",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("rollout_percent", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("key", name="uq_feature_flags_key"),
    )

    op.create_table(
        "feature_flag_overrides",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("granted_by", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="SET NULL")),
        sa.Column("reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("business_id", "key", name="uq_feature_flag_overrides_business_id_key"),
    )
    op.create_index("ix_feature_flag_overrides_business_id", "feature_flag_overrides", ["business_id"])

    op.create_table(
        "announcements",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False, server_default="info"),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column(
            "target_business_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("publish_at", sa.DateTime(timezone=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_announcements_status_publish_at", "announcements", ["status", "publish_at"])

    op.create_table(
        "admin_notes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("author_admin_id", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="SET NULL")),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("ticket_ref", sa.String(64)),
        sa.Column("is_pinned", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_admin_notes_business_id_created_at", "admin_notes", ["business_id", "created_at"])
    op.create_index("ix_admin_notes_business_id", "admin_notes", ["business_id"])
    op.create_index("ix_admin_notes_author_admin_id", "admin_notes", ["author_admin_id"])

    # --- Impersonation ----------------------------------------------------
    op.create_table(
        "impersonation_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("admin_id", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="CASCADE"), nullable=False),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.Column("is_read_only", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("ip_address", sa.String(45)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "ix_impersonation_sessions_admin_id_started_at",
        "impersonation_sessions",
        ["admin_id", "started_at"],
    )
    op.create_index("ix_impersonation_sessions_business_id", "impersonation_sessions", ["business_id"])
    op.create_index("ix_impersonation_sessions_admin_id", "impersonation_sessions", ["admin_id"])

    # --- Logs -------------------------------------------------------------
    op.create_table(
        "system_error_groups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("error_type", sa.String(255), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "affected_business_ids", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("sample_request_id", sa.String(64)),
        sa.Column("sample_traceback", sa.Text()),
        sa.Column("is_resolved", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("fingerprint", name="uq_system_error_groups_fingerprint"),
    )
    op.create_index(
        "ix_system_error_groups_last_seen_at", "system_error_groups", ["last_seen_at"]
    )

    op.create_table(
        "auth_security_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("admin_id", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="SET NULL")),
        sa.Column("email_attempted", sa.String(320)),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("ip_address", sa.String(45)),
        sa.Column("user_agent", sa.String(255)),
        sa.Column("detail", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_auth_security_events_created_at", "auth_security_events", ["created_at"])
    op.create_index(
        "ix_auth_security_events_admin_id_created_at",
        "auth_security_events",
        ["admin_id", "created_at"],
    )
    op.create_index("ix_auth_security_events_event_type", "auth_security_events", ["event_type"])
    op.create_index("ix_auth_security_events_admin_id", "auth_security_events", ["admin_id"])

    op.create_table(
        "platform_settings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column(
            "updated_by",
            sa.Uuid(),
            sa.ForeignKey("platform_admins.id", ondelete="SET NULL"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("key", name="uq_platform_settings_key"),
    )
    op.create_index("ix_platform_settings_updated_by", "platform_settings", ["updated_by"])

    op.create_table(
        "webhook_receipts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE")),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("event_id", sa.String(255)),
        sa.Column("event_type", sa.String(64)),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("signature_valid", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error_message", sa.Text()),
        sa.Column("payload_hash", sa.String(64)),
        sa.Column("ip_address", sa.String(45)),
        sa.Column("replayed_at", sa.DateTime(timezone=True)),
        sa.Column("replay_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_webhook_receipts_created_at", "webhook_receipts", ["created_at"])
    op.create_index(
        "ix_webhook_receipts_business_id_created_at",
        "webhook_receipts",
        ["business_id", "created_at"],
    )
    op.create_index("ix_webhook_receipts_outcome", "webhook_receipts", ["outcome"])
    op.create_index("ix_webhook_receipts_business_id", "webhook_receipts", ["business_id"])
    # Partial index over the receipts that failed signature verification — the
    # ones an operator actually needs to look at.
    op.create_index(
        "ix_webhook_receipts_pending",
        "webhook_receipts",
        ["outcome", "created_at"],
        postgresql_where=sa.text("outcome = 'signature_failed'"),
    )

    op.create_table(
        "job_failures",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="SET NULL")),
        sa.Column("job_id", sa.Uuid(), sa.ForeignKey("scheduled_jobs.id", ondelete="SET NULL")),
        sa.Column("job_type", sa.String(32), nullable=False),
        sa.Column("error_type", sa.String(255), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_requeued", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("requeued_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_job_failures_job_type_failed_at", "job_failures", ["job_type", "failed_at"])
    op.create_index("ix_job_failures_business_id", "job_failures", ["business_id"])
    op.create_index("ix_job_failures_job_id", "job_failures", ["job_id"])

    # --- Tenant platform state -------------------------------------------
    op.create_table(
        "tenant_status",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("business_id", sa.Uuid(), sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="trial"),
        sa.Column("country", sa.String(2)),
        sa.Column("phone", sa.String(20)),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("purge_after", sa.DateTime(timezone=True)),
        sa.Column("suspended_reason", sa.Text()),
        sa.Column("trial_ends_at", sa.DateTime(timezone=True)),
        sa.Column(
            "modules", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("business_id", name="uq_tenant_status_business_id"),
    )
    op.create_index("ix_tenant_status_business_id", "tenant_status", ["business_id"])
    op.create_index("ix_tenant_status_status", "tenant_status", ["status"])
    op.create_index("ix_tenant_status_purge_after", "tenant_status", ["purge_after"])

    # --- Re-auth ----------------------------------------------------------
    op.create_table(
        "reauth_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("token", sa.String(128), nullable=False),
        sa.Column("admin_id", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target_id", sa.String(255)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("token", name="uq_reauth_tokens_token"),
    )
    op.create_index(
        "ix_reauth_tokens_admin_id_expires_at", "reauth_tokens", ["admin_id", "expires_at"]
    )
    op.create_index("ix_reauth_tokens_admin_id", "reauth_tokens", ["admin_id"])

    op.create_table(
        "masked_unmask_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("admin_id", sa.Uuid(), sa.ForeignKey("platform_admins.id", ondelete="SET NULL")),
        sa.Column("view", sa.String(48), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("granted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("record_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("ip_address", sa.String(45)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_masked_unmask_requests_created_at", "masked_unmask_requests", ["created_at"])
    op.create_index("ix_masked_unmask_requests_admin_id", "masked_unmask_requests", ["admin_id"])

    # --- Tenant user phone ------------------------------------------------
    # Platform user management needs a phone to search on, and the tenant
    # `users` table has no phone column.
    op.execute(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS phone_e164 VARCHAR(20)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_users_phone_e164 ON users (phone_e164)")
    # Revoking a user's sessions signs them out everywhere at once. A token
    # issued before this timestamp is rejected on every request.
    op.execute(
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS sessions_revoked_at "
        "TIMESTAMP WITH TIME ZONE"
    )
    op.execute(
        "ALTER TABLE businesses ADD COLUMN IF NOT EXISTS country VARCHAR(2)"
    )
    op.execute(
        "ALTER TABLE businesses ADD COLUMN IF NOT EXISTS platform_status VARCHAR(24)"
    )

    # --- Append-only trigger on the platform audit log ---------------------
    op.execute(
        """
        CREATE OR REPLACE FUNCTION xenovarients_forbid_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'table % is append-only', TG_TABLE_NAME;
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute("DROP TRIGGER IF EXISTS trg_platform_audit_log_no_update ON platform_audit_log")
    op.execute(
        """
        CREATE TRIGGER trg_platform_audit_log_no_update
        BEFORE UPDATE OR DELETE ON platform_audit_log
        FOR EACH ROW EXECUTE FUNCTION xenovarients_forbid_mutation()
        """
    )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_subscription_events_no_update ON subscription_events"
    )
    op.execute(
        """
        CREATE TRIGGER trg_subscription_events_no_update
        BEFORE UPDATE OR DELETE ON subscription_events
        FOR EACH ROW EXECUTE FUNCTION xenovarients_forbid_mutation()
        """
    )

    # The app role needs DML on the new tables. It is not the owner and does
    # not have BYPASSRLS, but these tables are not RLS-protected, so the grant
    # alone is enough.
    op.execute("GRANT USAGE ON SCHEMA public TO xenovarients_app")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO xenovarients_app"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_subscription_events_no_update ON subscription_events")
    op.execute("DROP TRIGGER IF EXISTS trg_platform_audit_log_no_update ON platform_audit_log")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS phone_e164")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS sessions_revoked_at")
    op.execute("ALTER TABLE businesses DROP COLUMN IF EXISTS country")
    op.execute("ALTER TABLE businesses DROP COLUMN IF EXISTS platform_status")

    # platform_settings references platform_admins, so it has to go first.
    op.execute("DROP TABLE IF EXISTS platform_settings")

    for table in (
        "masked_unmask_requests",
        "reauth_tokens",
        "tenant_status",
        "job_failures",
        "webhook_receipts",
        "auth_security_events",
        "system_error_groups",
        "impersonation_sessions",
        "admin_notes",
        "announcements",
        "feature_flag_overrides",
        "feature_flags",
        "ai_cost_caps",
        "limit_overrides",
        "usage_counters",
        "coupons",
        "payments",
        "invoices",
        "subscription_events",
        "subscriptions",
        "plan_features",
        "plan_limits",
        "plans",
        "platform_audit_log",
        "platform_role_grants",
        "platform_admins",
    ):
        op.drop_table(table)
