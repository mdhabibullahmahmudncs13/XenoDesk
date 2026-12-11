"""The platform audit trail.

Two properties matter, and both are inherited from the tenant audit log:

1. **Before/after are hashes, never payloads.** A log row must not become a
   place where customer PII accumulates.
2. **The write joins the caller's transaction.** An audit trail that records
   actions which did not happen is worse than no trail, so a rolled-back action
   leaves no row behind.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.core.security import hash_payload
from xenovarients.models.platform_admin import PlatformAuditLog


class PlatformAuditAction:
    """Stable action names. The log views group on these."""

    admin_login = "admin.login"
    admin_login_failed = "admin.login_failed"
    admin_logout = "admin.logout"
    admin_created = "admin.created"
    admin_updated = "admin.updated"
    admin_role_changed = "admin.role_changed"
    admin_deactivated = "admin.deactivated"
    admin_password_reset_forced = "admin.password_reset_forced"
    admin_sessions_revoked = "admin.sessions_revoked"
    admin_2fa_reset = "admin.2fa_reset"

    business_created = "business.created"
    business_updated = "business.updated"
    business_suspended = "business.suspended"
    business_reactivated = "business.reactivated"
    business_deleted = "business.deleted"
    business_restored = "business.restored"
    business_purged = "business.purged"
    business_note_added = "business.note_added"
    business_exported = "business.exported"

    user_invited = "user.invited"
    user_updated = "user.updated"
    user_deactivated = "user.deactivated"
    user_reactivated = "user.reactivated"
    user_role_changed = "user.role_changed"
    user_password_reset_forced = "user.password_reset_forced"
    user_sessions_revoked = "user.sessions_revoked"
    user_2fa_reset = "user.2fa_reset"
    user_exported = "user.exported"

    impersonation_started = "impersonation.started"
    impersonation_ended = "impersonation.ended"
    impersonation_action = "impersonation.action"

    plan_created = "plan.created"
    plan_updated = "plan.updated"
    plan_archived = "plan.archived"
    subscription_created = "subscription.created"
    subscription_upgraded = "subscription.upgraded"
    subscription_downgraded = "subscription.downgraded"
    subscription_paused = "subscription.paused"
    subscription_resumed = "subscription.resumed"
    subscription_canceled = "subscription.canceled"
    subscription_reactivated = "subscription.reactivated"
    subscription_trial_extended = "subscription.trial_extended"
    coupon_applied = "coupon.applied"
    coupon_removed = "coupon.removed"
    comp_granted = "comp.granted"
    comp_removed = "comp.removed"

    invoice_created = "invoice.created"
    invoice_marked_paid = "invoice.marked_paid"
    invoice_voided = "invoice.voided"
    payment_succeeded = "payment.succeeded"
    payment_failed = "payment.failed"
    payment_refunded = "payment.refunded"
    payment_retried = "payment.retried"

    limit_override_set = "limit.override_set"
    limit_override_removed = "limit.override_removed"
    ai_cost_cap_set = "limit.ai_cost_cap_set"

    flag_created = "flag.created"
    flag_updated = "flag.updated"
    flag_override_set = "flag.override_set"
    announcement_created = "announcement.created"
    announcement_published = "announcement.published"
    announcement_updated = "announcement.updated"
    content_updated = "content.updated"

    log_exported = "log.exported"
    log_unmasked = "log.unmasked"
    log_unmask_denied = "log.unmask_denied"
    message_retried = "log.message_retried"
    webhook_replayed = "log.webhook_replayed"
    job_requeued = "log.job_requeued"

    settings_updated = "platform.settings_updated"
    security_policy_updated = "platform.security_policy_updated"


async def record(
    session: AsyncSession,
    *,
    action: str,
    target_type: str,
    target_id: str | uuid.UUID,
    actor_admin_id: uuid.UUID | None = None,
    business_id: uuid.UUID | None = None,
    reason: str | None = None,
    before: dict[str, Any] | str | None = None,
    after: dict[str, Any] | str | None = None,
    metadata: dict[str, Any] | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> PlatformAuditLog:
    """Append one platform audit entry.

    The row is added to the caller's session and committed with it, so the
    audit entry and the action it describes share a transaction.
    """
    entry = PlatformAuditLog(
        actor_admin_id=actor_admin_id,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        business_id=business_id,
        reason=reason,
        before_hash=_hash(before),
        after_hash=_hash(after),
        metadata_json=metadata or {},
        ip_address=ip_address,
        user_agent=user_agent,
    )
    session.add(entry)
    return entry


def _hash(payload: dict[str, Any] | str | None) -> str | None:
    if payload is None:
        return None
    if isinstance(payload, str):
        return hash_payload(payload)
    import json

    return hash_payload(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str))
