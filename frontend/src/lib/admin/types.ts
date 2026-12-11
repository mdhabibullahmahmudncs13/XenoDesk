/**
 * The admin API's response shapes.
 *
 * These mirror `backend/xenovarients/api/admin/`. The API is the authority —
 * these types are for the compiler, not for validation. A field the API adds
 * later shows up as `undefined` at runtime rather than as a type error, which
 * is the right way round for a screen that reads a field opportunistically.
 */

export type AdminMe = {
  admin_id: string;
  email: string;
  name: string;
  role: string;
  permissions: string[];
  has_2fa: boolean;
};

export type LoginResponse = {
  access_token: string;
  token_type: string;
  expires_in: number;
  admin_id: string;
  role: string;
  requires_2fa_enrolment?: boolean;
};

export type EnrolmentResponse = {
  secret: string;
  provisioning_uri: string;
  expires_at: string;
};

export type ReauthResponse = {
  reauth_token: string;
  expires_at: string;
  action: string;
};

// --------------------------------------------------------------------------
// Businesses
// --------------------------------------------------------------------------

export type BusinessSummary = {
  id: string;
  name: string;
  country: string | null;
  timezone: string;
  currency: string;
  status: string;
  created_at: string;
  trial_ends_at: string | null;
  deleted_at: string | null;
  suspended_reason: string | null;
  owner_email: string | null;
  owner_name: string | null;
  user_count: number;
  module_count: number;
  plan_code: string | null;
  subscription_status: string | null;
  mrr_minor: number | null;
};

export type MemberSummary = {
  user_id: string;
  email: string;
  name: string;
  role: string;
  is_active: boolean;
  joined_at: string | null;
  last_login_at: string | null;
};

export type AdminNoteSummary = {
  id: string;
  business_id: string;
  body: string;
  author_email: string | null;
  created_at: string;
};

export type SubscriptionSummary = {
  id: string;
  plan_id: string;
  plan_code: string | null;
  plan_name: string | null;
  status: string;
  mrr_minor: number;
  currency: string;
  interval: string | null;
  period_start: string | null;
  period_end: string | null;
  trial_end: string | null;
  cancel_at_period_end: boolean;
  pending_plan_id: string | null;
  discount_percent: number;
  coupon_code: string | null;
  comp_amount_minor: number;
};

export type InvoiceSummary = {
  id: string;
  number: string | null;
  status: string;
  total_minor: number;
  currency: string;
  created_at: string;
  due_at: string | null;
  paid_at: string | null;
};

export type BusinessDetail = BusinessSummary & {
  webhook_secret_present: boolean;
  settings: Record<string, unknown>;
  modules: string[];
  members: MemberSummary[];
  subscription: SubscriptionSummary | null;
  latest_invoices: InvoiceSummary[];
  usage: Record<string, unknown>;
  notes: AdminNoteSummary[];
};

// --------------------------------------------------------------------------
// Users
// --------------------------------------------------------------------------

export type UserSummary = {
  id: string;
  email: string;
  name: string;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  business_count: number;
  roles: string[];
  business_names: string[];
};

export type UserDetail = UserSummary & {
  memberships: MemberSummary[];
};

export type UserListResponse = {
  items: UserSummary[];
  total: number;
  limit: number;
  offset: number;
};

export type ImpersonateResponse = {
  session_id: string;
  business_id: string;
  user_id: string;
  token: string;
  expires_at: string;
  reason: string;
};

// --------------------------------------------------------------------------
// Billing
// --------------------------------------------------------------------------

export type PlanLimitOut = {
  metric: string;
  limit_value: number;
  period: string;
};

export type PlanOut = {
  id: string;
  code: string;
  name: string;
  description: string | null;
  price_minor: number;
  currency: string;
  interval: string;
  trial_days: number;
  status: string;
  is_public: boolean;
  sort_order: number;
};

export type PlanDetail = PlanOut & { limits: PlanLimitOut[] };

export type SubscriptionOut = {
  id: string;
  business_id: string;
  plan_id: string;
  plan_code: string | null;
  plan_name: string | null;
  status: string;
  mrr_minor: number;
  currency: string;
  period_start: string | null;
  period_end: string | null;
  trial_end: string | null;
  cancel_at_period_end: boolean;
  pending_plan_id: string | null;
  pending_plan_code: string | null;
  discount_percent: number;
  coupon_code: string | null;
  comp_amount_minor: number;
  created_at: string;
};

export type SubscriptionEventOut = {
  id: string;
  event_type: string;
  from_status: string | null;
  to_status: string | null;
  reason: string | null;
  metadata_json: Record<string, unknown>;
  created_at: string;
};

export type InvoiceOut = {
  id: string;
  business_id: string;
  subscription_id: string | null;
  number: string;
  status: string;
  currency: string;
  subtotal_minor: number;
  discount_minor: number;
  total_minor: number;
  period_start: string | null;
  period_end: string | null;
  due_at: string | null;
  paid_at: string | null;
  created_at: string;
};

export type SubscriptionDetail = SubscriptionOut & {
  events: SubscriptionEventOut[];
  invoices: InvoiceOut[];
};

export type PaymentOut = {
  id: string;
  business_id: string;
  invoice_id: string | null;
  provider: string;
  provider_event_id: string;
  provider_payment_id: string | null;
  status: string;
  amount_minor: number;
  refunded_minor: number;
  currency: string;
  failure_code: string | null;
  failure_message: string | null;
  created_at: string;
};

export type CouponOut = {
  id: string;
  code: string;
  description: string | null;
  percent: number;
  amount_minor: number;
  max_redemptions: number | null;
  redemption_count: number;
  expires_at: string | null;
  status: string;
};

// --------------------------------------------------------------------------
// Usage & limits
// --------------------------------------------------------------------------

export type UsageRow = {
  business_id: string;
  business_name: string | null;
  metric: string;
  period_key: string;
  used: number;
  cost_minor: number;
  limit_value: number | null;
  source: string;
  remaining: number | null;
  percent_used: number | null;
  state: "ok" | "warning" | "exhausted" | string;
};

export type EntitlementOut = {
  key: string;
  allowed: boolean;
  limit: number | null;
  used: number;
  remaining: number | null;
  percent_used: number | null;
  source: string;
  state: string;
};

export type TenantUsageSummary = {
  business_id: string;
  business_name: string | null;
  period_key: string;
  entitlements: EntitlementOut[];
};

export type LimitOverrideOut = {
  id: string;
  business_id: string;
  business_name: string | null;
  metric: string;
  limit_value: number;
  period: string;
  reason: string;
  granted_by: string | null;
  expires_at: string | null;
  created_at: string;
};

export type AiCostCapOut = {
  id: string;
  business_id: string;
  business_name: string | null;
  period_key: string;
  cap_minor: number;
  spent_minor: number;
  reason: string | null;
  granted_by: string | null;
  created_at: string;
};

export type UsageAlerts = {
  warnings: UsageRow[];
  exhausted: UsageRow[];
  total: number;
};

// --------------------------------------------------------------------------
// Logs
// --------------------------------------------------------------------------

export type LogPage = {
  view: string;
  items: Record<string, unknown>[];
  next_cursor: string | null;
  has_more: boolean;
  masked: boolean;
  total: number | null;
};

export type ViewDescriptor = {
  name: string;
  description: string;
  permission: string;
  masked_fields: string[];
  business_filter: string | null;
};

export type UnmaskGrant = {
  view: string;
  unmask_token: string;
  expires_at: string;
  reason: string;
  record_count: number;
};

export type UnmaskRequestRecord = {
  id: string;
  view: string;
  reason: string;
  record_count: number;
  granted: boolean;
  created_at: string;
  admin_id: string | null;
  admin_email: string | null;
};

// --------------------------------------------------------------------------
// Platform operations
// --------------------------------------------------------------------------

export type FlagOut = {
  id: string;
  key: string;
  description: string | null;
  enabled: boolean;
  rollout_percent: number;
  created_at: string;
  updated_at: string;
};

export type FlagOverrideOut = {
  id: string;
  business_id: string;
  key: string;
  enabled: boolean;
  reason: string | null;
  granted_by: string | null;
  created_at: string;
};

export type AnnouncementOut = {
  id: string;
  title: string;
  body: string;
  severity: string;
  status: string;
  target_business_ids: string[];
  publish_at: string | null;
  expires_at: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
};

export type ContentOut = {
  id: string;
  kind: string;
  content_key: string;
  title: string;
  body: Record<string, unknown>;
  status: string;
  published_to: string[];
  created_by: string | null;
  created_at: string;
  updated_at: string;
};

export type SettingOut = {
  key: string;
  value: string;
  description: string | null;
  updated_at: string;
};

// --------------------------------------------------------------------------
// Dashboard & reports
// --------------------------------------------------------------------------

export type AttentionItem = {
  kind: string;
  severity: "critical" | "warning" | "info" | string;
  business_id?: string;
  metric?: string;
  invoice_id?: string;
  payment_id?: string;
  subscription_id?: string;
  email_attempted?: string | null;
  detail: string;
  occurred_at: string;
};

export type DashboardSummary = {
  generated_at: string;
  currency: string;
  tenants: {
    total: number;
    by_status: Record<string, number>;
    active: number;
    trial: number;
    suspended: number;
    churned: number;
    created_this_month: number;
    created_last_month: number;
  };
  subscriptions: {
    total: number;
    by_status: Record<string, number>;
    active: number;
    trialing: number;
    past_due: number;
    paused: number;
    canceled: number;
  };
  revenue: {
    mrr_minor: number;
    arr_minor: number;
    paying_subscriptions: number;
    arpu_minor: number;
  };
  attention: AttentionItem[];
  cross_tenant_reads_available: boolean;
};

export type MrrReport = {
  currency: string;
  current_mrr_minor: number;
  current_arr_minor: number;
  months: number;
  window_start: string;
  series: Array<{ month: string; mrr_minor: number; subscription_count: number }>;
};

export type ChurnReport = {
  window_start: string;
  months: number;
  churn: {
    churned_count: number;
    churned_in_window: number;
    live_count: number;
    total_subscriptions: number;
    churn_rate_percent: number;
    window_churn_rate_percent: number;
  };
  conversion: {
    converted_count: number;
    trialing_count: number;
    conversion_rate_percent: number;
  };
};

export type RevenueReport = {
  currency: string;
  months: number;
  series: Array<{
    month: string;
    collected_minor: number;
    refunded_minor: number;
    net_minor: number;
  }>;
  totals: { collected_minor: number; refunded_minor: number; net_minor: number };
};

export type TenantReportRow = {
  business_id: string;
  name: string;
  status: string;
  country: string | null;
  trial_ends_at: string | null;
  subscription_status: string | null;
  mrr_minor: number;
  plan_code: string | null;
  plan_name: string | null;
  plan_interval: string | null;
};
