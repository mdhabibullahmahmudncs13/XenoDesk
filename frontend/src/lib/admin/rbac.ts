/**
 * The platform permission matrix, mirrored from the API.
 *
 * **The API is the authority.** `backend/xenovarients/api/admin/rbac.py` holds
 * the real matrix, and every request is checked there. This file exists so
 * the UI can *hide* what an operator cannot do, rather than showing a button
 * that fails with a 403.
 *
 * The names here are the same strings the API uses, so a permission cannot
 * drift between the two: the API names the missing permission in its error
 * message, and this file compares against the same constant.
 */

export const Permission = {
  dashboardView: "dashboard.view",
  reportsView: "reports.view",

  businessView: "business.view",
  businessCreate: "business.create",
  businessEdit: "business.edit",
  businessSuspend: "business.suspend",
  businessDelete: "business.delete",
  businessExport: "business.export",
  businessNote: "business.note",

  userView: "user.view",
  userInvite: "user.invite",
  userEdit: "user.edit",
  userDeactivate: "user.deactivate",
  userForcePasswordReset: "user.force_password_reset",
  userRevokeSessions: "user.revoke_sessions",
  userReset2fa: "user.reset_2fa",
  userChangeRole: "user.change_role",
  userExport: "user.export",

  impersonate: "impersonate",

  billingView: "billing.view",
  billingPlanManage: "billing.plan_manage",
  billingSubscriptionManage: "billing.subscription_manage",
  billingInvoiceManage: "billing.invoice_manage",
  billingRefund: "billing.refund",
  billingCouponManage: "billing.coupon_manage",

  usageView: "usage.view",
  limitOverride: "limit.override",

  logsAuditView: "logs.audit_view",
  logsMessagingView: "logs.messaging_view",
  logsInboundView: "logs.inbound_view",
  logsAiView: "logs.ai_view",
  logsAuthView: "logs.auth_view",
  logsJobsView: "logs.jobs_view",
  logsSystemView: "logs.system_view",
  logsExport: "logs.export",
  logsUnmask: "logs.unmask",
  logsRetryMessage: "logs.retry_message",
  logsReplayWebhook: "logs.replay_webhook",
  logsRequeueJob: "logs.requeue_job",

  flagsManage: "flags.manage",
  announcementsManage: "announcements.manage",
  contentManage: "content.manage",
  platformSettingsManage: "platform.settings_manage",
  platformAdminManage: "platform.admin_manage",
  securityPolicyManage: "platform.security_policy_manage",
} as const;

export type PermissionName = (typeof Permission)[keyof typeof Permission];

/** The four platform roles, in the order the brief lists them. */
export const ROLES = ["super_admin", "billing_admin", "support", "analyst"] as const;
export type Role = (typeof ROLES)[number];

/** How each role is written in the UI. */
export const ROLE_LABELS: Record<Role, string> = {
  super_admin: "Super Admin",
  billing_admin: "Billing Admin",
  support: "Support",
  analyst: "Analyst",
};

/**
 * The permissions that need a fresh proof of identity.
 *
 * Mirrors `REAUTH_PERMISSIONS`. The UI asks for the password or the TOTP
 * code before sending the request, so the operator is not handed a 401 they
 * could not have predicted.
 */
export const REAUTH_PERMISSIONS: ReadonlySet<string> = new Set([
  Permission.billingRefund,
  Permission.businessDelete,
  Permission.userChangeRole,
  Permission.logsUnmask,
  Permission.platformAdminManage,
  Permission.platformSettingsManage,
  Permission.securityPolicyManage,
  Permission.limitOverride,
]);

/**
 * The permissions that need a written reason.
 *
 * Mirrors `REASON_REQUIRED_PERMISSIONS`.
 */
export const REASON_REQUIRED_PERMISSIONS: ReadonlySet<string> = new Set([
  Permission.businessSuspend,
  Permission.businessDelete,
  Permission.businessEdit,
  Permission.userDeactivate,
  Permission.userChangeRole,
  Permission.userForcePasswordReset,
  Permission.userReset2fa,
  Permission.billingRefund,
  Permission.billingPlanManage,
  Permission.billingSubscriptionManage,
  Permission.limitOverride,
  Permission.impersonate,
  Permission.logsUnmask,
  Permission.logsExport,
  Permission.logsRetryMessage,
  Permission.logsReplayWebhook,
  Permission.logsRequeueJob,
  Permission.platformAdminManage,
  Permission.securityPolicyManage,
  Permission.flagsManage,
  Permission.announcementsManage,
  Permission.contentManage,
  Permission.platformSettingsManage,
]);

/** The permissions a Super Admin holds alone. */
export const SUPER_ADMIN_ONLY: ReadonlySet<string> = new Set([
  Permission.businessDelete,
  Permission.platformAdminManage,
  Permission.platformSettingsManage,
  Permission.securityPolicyManage,
]);

/** Whether a destructive action needs the operator to type a reason first. */
export function needsReason(permission: string): boolean {
  return REASON_REQUIRED_PERMISSIONS.has(permission);
}

/** Whether a destructive action needs the operator to prove who they are first. */
export function needsReauth(permission: string): boolean {
  return REAUTH_PERMISSIONS.has(permission);
}

/**
 * The permission each log view needs.
 *
 * Mirrors the `LOG_VIEWS` registry. The API sends the same mapping in
 * `GET /admin/api/v1/logs/views`, so the view picker can be built from the
 * server rather than from this list — but the list is here so the picker can
 * render before the request comes back.
 */
export const LOG_VIEW_PERMISSIONS: Record<string, string> = {
  audit: Permission.logsAuditView,
  messaging: Permission.logsMessagingView,
  inbound: Permission.logsInboundView,
  ai: Permission.logsAiView,
  auth: Permission.logsAuthView,
  jobs: Permission.logsJobsView,
  system: Permission.logsSystemView,
};

/** The names of the seven views, in the order the brief lists them. */
export const LOG_VIEW_NAMES = [
  "audit",
  "messaging",
  "inbound",
  "ai",
  "auth",
  "jobs",
  "system",
] as const;
