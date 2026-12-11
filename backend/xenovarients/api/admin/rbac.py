"""The platform permission matrix.

One table maps a role to the permissions it holds. The same table drives the
API guards and the UI, so a permission cannot exist in one and not the other.

Permissions are dotted verbs. The first segment names the area, the second the
action, so a new area can be added without touching existing permission names.
"""

from xenovarients.models.platform_admin import PlatformRole


class Permission:
    """Stable permission names. The frontend switches on these."""

    # Dashboard & reporting
    dashboard_view = "dashboard.view"
    reports_view = "reports.view"

    # Businesses
    business_view = "business.view"
    business_create = "business.create"
    business_edit = "business.edit"
    business_suspend = "business.suspend"
    business_delete = "business.delete"
    business_export = "business.export"
    business_note = "business.note"

    # Users
    user_view = "user.view"
    user_invite = "user.invite"
    user_edit = "user.edit"
    user_deactivate = "user.deactivate"
    user_force_password_reset = "user.force_password_reset"
    user_revoke_sessions = "user.revoke_sessions"
    user_reset_2fa = "user.reset_2fa"
    user_change_role = "user.change_role"
    user_export = "user.export"

    # Impersonation
    impersonate = "impersonate"

    # Billing
    billing_view = "billing.view"
    billing_plan_manage = "billing.plan_manage"
    billing_subscription_manage = "billing.subscription_manage"
    billing_invoice_manage = "billing.invoice_manage"
    billing_refund = "billing.refund"
    billing_coupon_manage = "billing.coupon_manage"

    # Usage & limits
    usage_view = "usage.view"
    limit_override = "limit.override"

    # Logs
    logs_audit_view = "logs.audit_view"
    logs_messaging_view = "logs.messaging_view"
    logs_inbound_view = "logs.inbound_view"
    logs_ai_view = "logs.ai_view"
    logs_auth_view = "logs.auth_view"
    logs_jobs_view = "logs.jobs_view"
    logs_system_view = "logs.system_view"
    logs_export = "logs.export"
    logs_unmask = "logs.unmask"
    logs_retry_message = "logs.retry_message"
    logs_replay_webhook = "logs.replay_webhook"
    logs_requeue_job = "logs.requeue_job"

    # Operations
    flags_manage = "flags.manage"
    announcements_manage = "announcements.manage"
    content_manage = "content.manage"
    platform_settings_manage = "platform.settings_manage"
    platform_admin_manage = "platform.admin_manage"
    security_policy_manage = "platform.security_policy_manage"


_READONLY: tuple[str, ...] = (
    Permission.dashboard_view,
    Permission.reports_view,
    Permission.business_view,
    Permission.user_view,
    Permission.billing_view,
    Permission.usage_view,
    Permission.logs_audit_view,
    Permission.logs_messaging_view,
    Permission.logs_inbound_view,
    Permission.logs_ai_view,
    Permission.logs_auth_view,
    Permission.logs_jobs_view,
    Permission.logs_system_view,
)

_SUPPORT: tuple[str, ...] = _READONLY + (
    Permission.business_edit,
    Permission.business_suspend,
    Permission.business_note,
    Permission.user_edit,
    Permission.user_deactivate,
    Permission.user_force_password_reset,
    Permission.user_revoke_sessions,
    Permission.user_reset_2fa,
    Permission.user_change_role,
    Permission.user_export,
    Permission.impersonate,
    Permission.logs_export,
    Permission.logs_unmask,
    Permission.logs_retry_message,
    Permission.logs_replay_webhook,
    Permission.logs_requeue_job,
    Permission.content_manage,
    Permission.flags_manage,
    Permission.announcements_manage,
)

_BILLING: tuple[str, ...] = (
    Permission.dashboard_view,
    Permission.reports_view,
    Permission.business_view,
    Permission.user_view,
    Permission.billing_view,
    Permission.billing_plan_manage,
    Permission.billing_subscription_manage,
    Permission.billing_invoice_manage,
    Permission.billing_refund,
    Permission.billing_coupon_manage,
    Permission.usage_view,
    Permission.logs_audit_view,
)

#: Every permission name, derived from the class so a new one is picked up
#: automatically rather than needing a second edit here.
_ALL: tuple[str, ...] = tuple(
    value for name, value in vars(Permission).items() if not name.startswith("_")
)


#: role -> permissions. This is the single source of truth for the matrix.
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    PlatformRole.super_admin.value: frozenset(_ALL),
    PlatformRole.billing_admin.value: frozenset(_BILLING),
    PlatformRole.support.value: frozenset(_SUPPORT),
    PlatformRole.analyst.value: frozenset(_READONLY),
}


def permissions_for_role(role: str) -> frozenset[str]:
    """The permissions a role holds. Unknown roles hold nothing."""
    return ROLE_PERMISSIONS.get(role, frozenset())


def role_has(role: str, permission: str) -> bool:
    """Whether a role holds a permission."""
    return permission in permissions_for_role(role)


#: Permissions that require a fresh proof of identity (password or 2FA).
REAUTH_PERMISSIONS: frozenset[str] = frozenset(
    {
        Permission.billing_refund,
        Permission.business_delete,
        Permission.user_change_role,
        Permission.logs_unmask,
        Permission.platform_admin_manage,
        Permission.platform_settings_manage,
        Permission.security_policy_manage,
        Permission.limit_override,
    }
)

#: Permissions that require a written reason.
REASON_REQUIRED_PERMISSIONS: frozenset[str] = frozenset(
    {
        Permission.business_suspend,
        Permission.business_delete,
        Permission.business_edit,
        Permission.user_deactivate,
        Permission.user_change_role,
        Permission.user_force_password_reset,
        Permission.user_reset_2fa,
        Permission.billing_refund,
        Permission.billing_plan_manage,
        Permission.billing_subscription_manage,
        Permission.limit_override,
        Permission.impersonate,
        Permission.logs_unmask,
        Permission.logs_export,
        Permission.logs_retry_message,
        Permission.logs_replay_webhook,
        Permission.logs_requeue_job,
        Permission.platform_admin_manage,
        Permission.security_policy_manage,
        # Platform operations change what every tenant sees, so they are
        # reason-required like any other departure from the status quo.
        Permission.flags_manage,
        Permission.announcements_manage,
        Permission.content_manage,
        Permission.platform_settings_manage,
    }
)

#: Permissions a Super Admin holds alone.
SUPER_ADMIN_ONLY: frozenset[str] = frozenset(
    {
        Permission.business_delete,
        Permission.platform_admin_manage,
        Permission.platform_settings_manage,
        Permission.security_policy_manage,
    }
)
