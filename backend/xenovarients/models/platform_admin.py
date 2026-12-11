"""Platform admin models: staff, billing, usage, logs and operations.

**These tables are platform-scoped, not tenant-scoped.** They carry no
``business_id`` and are not Row-Level Security protected, because the platform
portal is by definition cross-tenant. The one exception is
``platform_audit_log``, which records *which tenant* an action touched so a
tenant-scoped view of the audit trail is possible later.

Design notes:

1. **Money is integer minor units.** ``199000`` poisha is BDT 1,990.00. A float
   would drift, and the reports sum these across thousands of rows.
2. **Audit is append-only.** ``platform_audit_log`` gets the same UPDATE/DELETE
   trigger treatment as the tenant ``audit_log`` (AD-T07).
3. **Enums are stored as strings.** The database never sees a Python enum type,
   so adding a state is a code change, not a migration.
"""

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from xenovarients.db.base import Base, TimestampMixin


class PlatformRole(str, enum.Enum):
    """Platform staff roles. Distinct from the tenant ``Role`` enum."""

    super_admin = "super_admin"
    billing_admin = "billing_admin"
    support = "support"
    analyst = "analyst"


class BusinessStatus(str, enum.Enum):
    """Lifecycle of a tenant, as seen by the platform."""

    active = "active"
    trial = "trial"
    suspended = "suspended"
    churned = "churned"


class SubscriptionStatus(str, enum.Enum):
    trialing = "trialing"
    active = "active"
    past_due = "past_due"
    paused = "paused"
    canceled = "canceled"
    expired = "expired"


class InvoiceStatus(str, enum.Enum):
    draft = "draft"
    open = "open"
    paid = "paid"
    void = "void"
    uncollectible = "uncollectible"


class PaymentStatus(str, enum.Enum):
    pending = "pending"
    succeeded = "succeeded"
    failed = "failed"
    refunded = "refunded"


class PlanInterval(str, enum.Enum):
    month = "month"
    year = "year"


class Metric(str, enum.Enum):
    """Counters that plans limit and usage reports on."""

    messages = "messages"
    restock_batches = "restock_batches"
    review_requests = "review_requests"
    ai_chat_requests = "ai_chat_requests"
    ad_connections = "ad_connections"
    staff_seats = "staff_seats"
    storage_bytes = "storage_bytes"


class LimitPeriod(str, enum.Enum):
    month = "month"
    year = "year"
    total = "total"


class Feature(str, enum.Enum):
    """Module and capability access, granted by a plan."""

    module_m1_genome = "module.m1_genome"
    module_m2_creator = "module.m2_creator"
    module_m3_workspace = "module.m3_workspace"
    influencer_suggestions = "influencer_suggestions"
    meta_ad_data_tier = "meta_ad_data_tier"
    unmask_pii = "unmask_pii"


class PlatformAdmin(Base, TimestampMixin):
    """A staff member of the platform portal.

    Separate from ``users``: a platform admin is not a tenant user and has no
    membership in any business. The two tables never reference each other, so a
    tenant token can never be mistaken for a platform one.
    """

    __tablename__ = "platform_admins"
    __table_args__ = (
        UniqueConstraint("email", name="uq_platform_admins_email"),
        Index("ix_platform_admins_role_is_active", "role", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # TOTP secret, encrypted at rest with the same Fernet scheme the integrations
    # use. Nullable only so the first-login enrolment flow can set it.
    totp_secret: Mapped[str | None] = mapped_column(String(255))
    totp_enrolled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Sessions. ``session_revoked_at`` invalidates every token issued before it.
    session_revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL")
    )


class PlatformRoleGrant(Base, TimestampMixin):
    """Extra permissions granted to a specific admin, beyond their role.

    Used for narrow grants (one person may unmask; may not refund) without
    inventing a new role. ``permission`` is a dotted verb like
    ``billing.refund`` or ``logs.unmask``.
    """

    __tablename__ = "platform_role_grants"
    __table_args__ = (
        UniqueConstraint(
            "admin_id", "permission", name="uq_platform_role_grants_admin_id_permission"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    admin_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="CASCADE"), nullable=False, index=True
    )
    permission: Mapped[str] = mapped_column(String(64), nullable=False)
    granted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL")
    )
    reason: Mapped[str | None] = mapped_column(Text)


class PlatformAuditLog(Base, TimestampMixin):
    """Append-only record of every platform-side action.

    Separate from the tenant ``audit_log`` because that table's
    ``business_id`` is NOT NULL with a RESTRICT foreign key: platform actions
    are not scoped to one tenant. ``business_id`` here is nullable and set only
    when the action touched a specific tenant.
    """

    __tablename__ = "platform_audit_log"
    __table_args__ = (
        Index("ix_platform_audit_log_created_at", "created_at"),
        Index("ix_platform_audit_log_business_id_created_at", "business_id", "created_at"),
        Index("ix_platform_audit_log_action_created_at", "action", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    actor_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL"), index=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(255), nullable=False)
    business_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("businesses.id", ondelete="SET NULL"), index=True
    )
    reason: Mapped[str | None] = mapped_column(Text)
    before_hash: Mapped[str | None] = mapped_column(String(64))
    after_hash: Mapped[str | None] = mapped_column(String(64))
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON(), default=dict, server_default="{}")
    ip_address: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(255))


class Plan(Base, TimestampMixin):
    """A subscription plan. Price is integer minor units (poisha for BDT)."""

    __tablename__ = "plans"
    __table_args__ = (
        UniqueConstraint("code", name="uq_plans_code"),
        Index("ix_plans_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    price_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="BDT")
    interval: Mapped[str] = mapped_column(
        String(16), nullable=False, default=PlanInterval.month.value
    )
    trial_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class PlanLimit(Base, TimestampMixin):
    """One limit on a plan. ``limit_value`` of -1 means unlimited."""

    __tablename__ = "plan_limits"
    __table_args__ = (
        UniqueConstraint("plan_id", "metric", name="uq_plan_limits_plan_id_metric"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    limit_value: Mapped[int] = mapped_column(Integer, nullable=False)
    period: Mapped[str] = mapped_column(String(16), nullable=False, default=LimitPeriod.month.value)


class PlanFeature(Base, TimestampMixin):
    """One feature entitlement on a plan."""

    __tablename__ = "plan_features"
    __table_args__ = (
        UniqueConstraint("plan_id", "feature", name="uq_plan_features_plan_id_feature"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    feature: Mapped[str] = mapped_column(String(64), nullable=False)


class Subscription(Base, TimestampMixin):
    """A tenant's subscription to a plan.

    ``pending_plan_id`` carries a scheduled downgrade: the plan change takes
    effect at ``period_end`` and the current plan stays active until then
    (AD-T03).
    """

    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("business_id", name="uq_subscriptions_business_id"),
        Index("ix_subscriptions_status", "status"),
        Index("ix_subscriptions_status_period_end", "status", "period_end"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("plans.id", ondelete="RESTRICT"), nullable=False
    )
    pending_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("plans.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=SubscriptionStatus.trialing.value
    )
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trial_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discount_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    coupon_code: Mapped[str | None] = mapped_column(String(64))
    comp_amount_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mrr_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    suspended_reason: Mapped[str | None] = mapped_column(Text)


class SubscriptionEvent(Base, TimestampMixin):
    """Immutable state history for a subscription (AD-T05 dunning timeline)."""

    __tablename__ = "subscription_events"
    __table_args__ = (
        Index("ix_subscription_events_subscription_id_created_at", "subscription_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    subscription_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str | None] = mapped_column(String(24))
    reason: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON(), default=dict, server_default="{}")


class Invoice(Base, TimestampMixin):
    """A bill for a subscription period."""

    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("number", name="uq_invoices_number"),
        Index("ix_invoices_business_id_created_at", "business_id", "created_at"),
        Index("ix_invoices_status_due_at", "status", "due_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="SET NULL"), index=True
    )
    number: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=InvoiceStatus.open.value
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="BDT")
    subtotal_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    discount_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pdf_path: Mapped[str | None] = mapped_column(String(255))


class Payment(Base, TimestampMixin):
    """A payment attempt against an invoice.

    ``provider_event_id`` is the webhook idempotency key: the same provider
    event delivered twice must not create two payments (AD-T04).
    """

    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint(
            "provider", "provider_event_id", name="uq_payments_provider_provider_event_id"
        ),
        Index("ix_payments_business_id_created_at", "business_id", "created_at"),
        Index("ix_payments_status_created_at", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("invoices.id", ondelete="SET NULL"), index=True
    )
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="SET NULL"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="mock")
    provider_event_id: Mapped[str] = mapped_column(String(255), nullable=False)
    provider_payment_id: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=PaymentStatus.pending.value
    )
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="BDT")
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_message: Mapped[str | None] = mapped_column(Text)
    refunded_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON(), default=dict, server_default="{}")


class Coupon(Base, TimestampMixin):
    """A discount code applied to a subscription."""

    __tablename__ = "coupons"
    __table_args__ = (
        UniqueConstraint("code", name="uq_coupons_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    amount_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_redemptions: Mapped[int | None] = mapped_column(Integer)
    redemption_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")


class UsageCounter(Base, TimestampMixin):
    """Rolled-up usage per business, metric and period.

    The period key is ``YYYY-MM`` for monthly metrics. Writing a counter is an
    upsert on ``(business_id, metric, period_key)``.
    """

    __tablename__ = "usage_counters"
    __table_args__ = (
        UniqueConstraint(
            "business_id",
            "metric",
            "period_key",
            name="uq_usage_counters_business_id_metric_period_key",
        ),
        Index("ix_usage_counters_metric_period_key", "metric", "period_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    period_key: Mapped[str] = mapped_column(String(16), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class LimitOverride(Base, TimestampMixin):
    """A per-tenant override of a plan limit or an AI cost cap.

    Overrides take precedence over the plan, which is what makes AD-T10's
    "a limit override lifts it" work.
    """

    __tablename__ = "limit_overrides"
    __table_args__ = (
        UniqueConstraint(
            "business_id", "metric", name="uq_limit_overrides_business_id_metric"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    metric: Mapped[str] = mapped_column(String(32), nullable=False)
    limit_value: Mapped[int] = mapped_column(Integer, nullable=False)
    period: Mapped[str] = mapped_column(String(16), nullable=False, default=LimitPeriod.month.value)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    granted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AiCostCap(Base, TimestampMixin):
    """Monthly AI spend cap for a tenant. Distinct from a plan limit."""

    __tablename__ = "ai_cost_caps"
    __table_args__ = (
        UniqueConstraint(
            "business_id", "period_key", name="uq_ai_cost_caps_business_id_period_key"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    period_key: Mapped[str] = mapped_column(String(16), nullable=False)
    cap_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    granted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL")
    )


class FeatureFlag(Base, TimestampMixin):
    """A global feature toggle."""

    __tablename__ = "feature_flags"
    __table_args__ = (
        UniqueConstraint("key", name="uq_feature_flags_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rollout_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=100)


class FeatureFlagOverride(Base, TimestampMixin):
    """A per-tenant override of a feature flag."""

    __tablename__ = "feature_flag_overrides"
    __table_args__ = (
        UniqueConstraint("business_id", "key", name="uq_feature_flag_overrides_business_id_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    granted_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL")
    )
    reason: Mapped[str | None] = mapped_column(Text)


class Announcement(Base, TimestampMixin):
    """A banner notice for all tenants or a selected subset."""

    __tablename__ = "announcements"
    __table_args__ = (
        Index("ix_announcements_status_publish_at", "status", "publish_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="info")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    # Null means "every tenant". Otherwise a list of business ids.
    target_business_ids: Mapped[list[str]] = mapped_column(
        JSON(), nullable=False, default=list, server_default="[]"
    )
    publish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL")
    )


class AdminNote(Base, TimestampMixin):
    """An internal note on a business. Never visible to tenant users."""

    __tablename__ = "admin_notes"
    __table_args__ = (
        Index("ix_admin_notes_business_id_created_at", "business_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    author_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL"), index=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    ticket_ref: Mapped[str | None] = mapped_column(String(64))
    is_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ImpersonationSession(Base, TimestampMixin):
    """A time-boxed, read-only "view as" session.

    The impersonated business is bound to the session; the read-only flag is
    enforced by the dependency, not by the UI (AD-T06).
    """

    __tablename__ = "impersonation_sessions"
    __table_args__ = (
        Index("ix_impersonation_sessions_admin_id_started_at", "admin_id", "started_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    admin_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="CASCADE"), nullable=False, index=True
    )
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_read_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    ip_address: Mapped[str | None] = mapped_column(String(45))


class SystemErrorGroup(Base, TimestampMixin):
    """Errors grouped by fingerprint, so a stack of the same bug is one row."""

    __tablename__ = "system_error_groups"
    __table_args__ = (
        UniqueConstraint("fingerprint", name="uq_system_error_groups_fingerprint"),
        Index("ix_system_error_groups_last_seen_at", "last_seen_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    error_type: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    affected_business_ids: Mapped[list[str]] = mapped_column(
        JSON(), nullable=False, default=list, server_default="[]"
    )
    sample_request_id: Mapped[str | None] = mapped_column(String(64))
    sample_traceback: Mapped[str | None] = mapped_column(Text)
    is_resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class AuthSecurityEvent(Base, TimestampMixin):
    """Auth and security events: logins, lockouts, resets, session revocations.

    Kept out of ``platform_audit_log`` because it is high volume and its rows
    are written by the auth path rather than by an admin action.
    """

    __tablename__ = "auth_security_events"
    __table_args__ = (
        Index("ix_auth_security_events_created_at", "created_at"),
        Index("ix_auth_security_events_admin_id_created_at", "admin_id", "created_at"),
        Index("ix_auth_security_events_event_type", "event_type"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    admin_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL"), index=True
    )
    email_attempted: Mapped[str | None] = mapped_column(String(320))
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    detail: Mapped[str | None] = mapped_column(Text)


class PlatformSetting(Base, TimestampMixin):
    """A platform-wide setting: security policy, retention windows, provider status."""

    __tablename__ = "platform_settings"
    __table_args__ = (
        UniqueConstraint("key", name="uq_platform_settings_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[dict[str, Any]] = mapped_column(JSON(), nullable=False, default=dict)
    description: Mapped[str | None] = mapped_column(Text)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL")
    )


class PlatformContent(Base, TimestampMixin):
    """A canonical FAQ answer or tour step, published to many tenants.

    **This is a template, not tenant content.** The product's FAQ answers and
    tour steps are tenant-scoped tables (``faq_entries``, ``tour_steps``) so a
    tenant can edit its own copy. The platform keeps a canonical version here
    and pushes it down, which is how a change to the onboarding tour reaches
    every customer without anyone editing 30 tenants by hand.

    ``body`` holds the content for the kind:

    - ``faq``: ``{"faq_key": ..., "answer": ..., "locale": ...}``
    - ``tour``: ``{"step_order": ..., "target_id": ..., "message": ..., ...}``

    A push copies the body into the tenant's own table. The tenant's copy then
    behaves like any other tenant content — editable, and unaffected by later
    edits to this template.
    """

    __tablename__ = "platform_content"
    __table_args__ = (
        UniqueConstraint("kind", "content_key", name="uq_platform_content_kind_content_key"),
        Index("ix_platform_content_kind_status", "kind", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    #: ``faq`` or ``tour``.
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    #: The key the content is addressed by, unique within its kind.
    content_key: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[dict[str, Any]] = mapped_column(JSON(), nullable=False, default=dict)
    #: ``draft`` or ``published``.
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    #: The tenants this content has been pushed to, as business id strings.
    published_to: Mapped[list[str]] = mapped_column(
        JSON(), nullable=False, default=list, server_default="[]"
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL")
    )


class WebhookReceipt(Base, TimestampMixin):
    """Every inbound provider webhook, with its signature verdict.

    Kept so a failed signature can be diagnosed after the fact — the provider
    will not tell us what we rejected.
    """

    __tablename__ = "webhook_receipts"
    __table_args__ = (
        Index("ix_webhook_receipts_created_at", "created_at"),
        Index("ix_webhook_receipts_business_id_created_at", "business_id", "created_at"),
        Index("ix_webhook_receipts_outcome", "outcome"),
        Index(
            "ix_webhook_receipts_pending",
            "outcome",
            "created_at",
            postgresql_where=text("outcome = 'signature_failed'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    event_id: Mapped[str | None] = mapped_column(String(255))
    event_type: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    signature_valid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    payload_hash: Mapped[str | None] = mapped_column(String(64))
    ip_address: Mapped[str | None] = mapped_column(String(45))
    replayed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replay_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class JobFailure(Base, TimestampMixin):
    """A failed background job, for the dead-letter view.

    ``scheduled_jobs`` holds live jobs; this holds the ones that exhausted
    their retries.
    """

    __tablename__ = "job_failures"
    __table_args__ = (
        Index("ix_job_failures_job_type_failed_at", "job_type", "failed_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("businesses.id", ondelete="SET NULL"), index=True
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("scheduled_jobs.id", ondelete="SET NULL"), index=True
    )
    job_type: Mapped[str] = mapped_column(String(32), nullable=False)
    error_type: Mapped[str] = mapped_column(String(255), nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_requeued: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    requeued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TenantStatus(Base, TimestampMixin):
    """Platform-side lifecycle state for a tenant.

    Kept off ``businesses`` so tenant queries never change shape, and so the
    soft-delete columns live beside the rest of the platform state.
    """

    __tablename__ = "tenant_status"
    __table_args__ = (
        UniqueConstraint("business_id", name="uq_tenant_status_business_id"),
        Index("ix_tenant_status_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    business_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default=BusinessStatus.trial.value
    )
    country: Mapped[str | None] = mapped_column(String(2))
    phone: Mapped[str | None] = mapped_column(String(20))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    purge_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    suspended_reason: Mapped[str | None] = mapped_column(Text)
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    modules: Mapped[list[str]] = mapped_column(
        JSON(), nullable=False, default=list, server_default="[]"
    )


class ReauthToken(Base, TimestampMixin):
    """A short-lived proof of re-authentication for a sensitive action.

    Issued after a password or TOTP check, and consumed by the action it was
    requested for. Binding it to the action prevents one re-auth from
    authorising several different destructive operations.
    """

    __tablename__ = "reauth_tokens"
    __table_args__ = (
        UniqueConstraint("token", name="uq_reauth_tokens_token"),
        Index("ix_reauth_tokens_admin_id_expires_at", "admin_id", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    token: Mapped[str] = mapped_column(String(128), nullable=False)
    admin_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(255))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MaskedUnmaskRequest(Base, TimestampMixin):
    """A request to unmask PII in a log view.

    Recorded whether it was approved or denied — a denied attempt is exactly
    the kind of thing an auditor wants to see (AD-T08).
    """

    __tablename__ = "masked_unmask_requests"
    __table_args__ = (
        Index("ix_masked_unmask_requests_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    admin_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("platform_admins.id", ondelete="SET NULL"), index=True
    )
    view: Mapped[str] = mapped_column(String(48), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    record_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ip_address: Mapped[str | None] = mapped_column(String(45))


__all__ = [
    "AdminNote",
    "AiCostCap",
    "Announcement",
    "AuthSecurityEvent",
    "BusinessStatus",
    "Coupon",
    "Feature",
    "FeatureFlag",
    "FeatureFlagOverride",
    "ImpersonationSession",
    "Invoice",
    "InvoiceStatus",
    "JobFailure",
    "LimitOverride",
    "LimitPeriod",
    "MaskedUnmaskRequest",
    "Metric",
    "Payment",
    "PaymentStatus",
    "Plan",
    "PlanFeature",
    "PlanInterval",
    "PlanLimit",
    "PlatformAdmin",
    "PlatformAuditLog",
    "PlatformRole",
    "PlatformRoleGrant",
    "PlatformSetting",
    "ReauthToken",
    "Subscription",
    "SubscriptionEvent",
    "SubscriptionStatus",
    "SystemErrorGroup",
    "TenantStatus",
    "UsageCounter",
    "WebhookReceipt",
]
