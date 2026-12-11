# Platform Admin Portal — Entity Relationship Diagram

**Project:** XenoDesk Platform Admin Portal
**Scope:** the 27 tables the back-office portal adds on top of the tenant schema
**Target:** PostgreSQL 16 (see `TRD.md` §2)
**Migration:** `backend/alembic/versions/20261210_0900_platform_admin_portal.py`

This document covers only the portal's own tables. The tenant schema is in
[`ERD.md`](./ERD.md). Where a portal table references a tenant table
(`businesses`, `users`), the reference is shown as a dashed line, because the
portal reads across tenants where a tenant request cannot.

---

## 1. Conventions

| Convention | Rule |
|---|---|
| **PK** | Primary key — `id` (UUID). |
| **FK** | Foreign key. |
| **U** | Unique constraint. |
| **NN** | NOT NULL. |
| **Nullable** | `*` suffix in the field list. |
| **Timestamps** | `timestamptz`, stored UTC. |
| **Money** | Integer **minor units** (poisha) plus a `currency` column. Never a float. `1_990_00` BDT = 1,990.00 BDT. |
| **⟂** | Append-only — the database refuses UPDATE and DELETE. |
| **Cross-tenant FK** | Points at a tenant table from a portal table. Drawn dashed. |
| **Not tenant-scoped** | Portal tables carry `business_id` only as *a pointer to the tenant affected*, not as a row-level-security key. The portal's own session does not install the ORM tenant filter. |

---

## 2. Why the portal has its own tables

The tenant schema is protected by Row Level Security keyed on `app.business_id`.
A platform admin has to read *across* every tenant at once — the dashboard
counts all of them, the log views page through all of them. A tenant-scoped
session cannot do that by definition.

So the portal gets:

- **Its own tables** for everything it owns (admins, plans, subscriptions, the
  audit trail), which are not tenant-scoped at all.
- **Its own read connection** — a role with `BYPASSRLS` and `SELECT` only on
  the tenant tables — for the views that must span tenants.
- **Its own token audience** — `aud: "xenodesk-platform"` — so a tenant token
  can never open a portal endpoint, and a portal token can never open a tenant
  endpoint.

The three database roles this needs:

| Role | `BYPASSRLS` | Reads | Writes |
|---|---|---|---|
| `xenovarients_app` | No | own tenant only | own tenant only |
| `xenovarients_platform` | Yes | all tenants | nothing (SELECT only) |
| `xenovarients` (owner) | Yes | all | all — used by Alembic and by the seeder |

---

## 3. Entity index

| # | Table | Purpose | Section |
|---|---|---|---|
| 3.1 | `platform_admins` | Portal staff accounts | [4](#4-identity-and-authorisation) |
| 3.2 | `platform_role_grants` | Narrow per-admin permission grants | [4](#4-identity-and-authorisation) |
| 3.3 | `reauth_tokens` | Single-use re-authentication proofs | [4](#4-identity-and-authorisation) |
| 3.4 | `auth_security_events` | Login, lockout and re-auth events | [4](#4-identity-and-authorisation) |
| 3.5 | `impersonation_sessions` | "View as" sessions | [4](#4-identity-and-authorisation) |
| 3.6 | `platform_audit_log` ⟂ | The audit trail | [4](#4-identity-and-authorisation) |
| 3.7 | `plans` | Subscription plans | [5](#5-billing) |
| 3.8 | `plan_features` | Module entitlements per plan | [5](#5-billing) |
| 3.9 | `plan_limits` | Metered limits per plan | [5](#5-billing) |
| 3.10 | `subscriptions` | A tenant's subscription | [5](#5-billing) |
| 3.11 | `subscription_events` ⟂ | Subscription state history | [5](#5-billing) |
| 3.12 | `invoices` | Issued invoices | [5](#5-billing) |
| 3.13 | `payments` | Payments and refunds | [5](#5-billing) |
| 3.14 | `coupons` | Discount codes | [5](#5-billing) |
| 3.15 | `webhook_receipts` | Every inbound provider webhook | [5](#5-billing) |
| 3.16 | `usage_counters` | Metered consumption per period | [6](#6-usage-and-limits) |
| 3.17 | `limit_overrides` | Per-tenant limit overrides | [6](#6-usage-and-limits) |
| 3.18 | `ai_cost_caps` | Per-tenant AI spend caps | [6](#6-usage-and-limits) |
| 3.19 | `feature_flags` | Global feature flags | [7](#7-platform-operations) |
| 3.20 | `feature_flag_overrides` | Per-tenant flag overrides | [7](#7-platform-operations) |
| 3.21 | `announcements` | In-app announcements | [7](#7-platform-operations) |
| 3.22 | `platform_content` | Cross-tenant FAQ and tour content | [7](#7-platform-operations) |
| 3.23 | `platform_settings` | Platform-wide settings | [7](#7-platform-operations) |
| 3.24 | `tenant_status` | Suspended / soft-deleted state | [7](#7-platform-operations) |
| 3.25 | `admin_notes` | Notes a support admin leaves on a tenant | [7](#7-platform-operations) |
| 3.26 | `masked_unmask_requests` | Unmask requests, granted and denied | [7](#7-platform-operations) |
| 3.27 | `system_error_groups` | System errors grouped by fingerprint | [7](#7-platform-operations) |
| 3.28 | `job_failures` | Background jobs that exhausted their retries | [7](#7-platform-operations) |

---

## 4. Identity and authorisation

```mermaid
erDiagram
    platform_admins ||--o{ platform_role_grants : "granted to"
    platform_admins ||--o{ platform_audit_log : "acted"
    platform_admins ||--o{ reauth_tokens : "holds"
    platform_admins ||--o{ auth_security_events : "produces"
    platform_admins ||--o{ impersonation_sessions : "starts"
    platform_admins ||--o{ masked_unmask_requests : "requests"
    platform_admins ||--o{ limit_overrides : "grants"
    platform_admins ||--o{ ai_cost_caps : "grants"

    platform_admins {
        uuid id PK
        string email U
        string name
        string password_hash
        string role "super_admin|billing_admin|support|analyst"
        bool is_active
        string totp_secret "encrypted, nullable before enrolment"
        timestamptz totp_enrolled_at
        timestamptz session_revoked_at
        timestamptz last_login_at
        int failed_login_count
        timestamptz locked_until
        uuid created_by FK
    }

    platform_role_grants {
        uuid id PK
        uuid admin_id FK
        string permission "dotted verb"
        uuid granted_by FK
        string reason
    }

    reauth_tokens {
        uuid id PK
        string token U
        uuid admin_id FK
        string action "the one action it authorises"
        string target_id
        timestamptz expires_at
        timestamptz consumed_at
    }

    auth_security_events {
        uuid id PK
        uuid admin_id FK
        string email_attempted
        string event_type "login|reauth|logout|password_change"
        string outcome "success|failure"
        string ip_address
        string user_agent
        timestamptz created_at
    }

    impersonation_sessions {
        uuid id PK
        uuid admin_id FK
        uuid business_id "cross-tenant FK"
        string reason
        bool is_read_only
        timestamptz started_at
        timestamptz expires_at
        timestamptz ended_at
        string ip_address
    }

    platform_audit_log {
        uuid id PK
        uuid actor_admin_id FK
        string action
        string target_type
        string target_id
        uuid business_id "cross-tenant FK, nullable"
        string reason
        string before_hash "sha256"
        string after_hash "sha256"
        json metadata_json
        string ip_address
        string user_agent
        timestamptz created_at
    }

    masked_unmask_requests {
        uuid id PK
        uuid admin_id FK
        string view
        string reason
        bool granted
        int record_count
        string ip_address
        timestamptz created_at
    }
```

### Notes on the shape

- **`platform_admins` is not `users`.** There is no foreign key between them
  and no membership in any business. A platform admin is platform staff; a
  tenant user is a customer. Keeping the tables unrelated is what makes "a
  tenant token cannot open a portal endpoint" a structural property rather
  than a check somebody can forget.
- **`totp_secret` is encrypted at rest** with a Fernet key derived from
  `JWT_SECRET`, on the same scheme the integrations use. It is nullable only
  so the first-login enrolment flow can populate it.
- **`reauth_tokens` is bound to one action and one use.** The `action` column
  names the permission it authorises; `consumed_at` makes it single-use;
  `expires_at` bounds it to five minutes.
- **`platform_audit_log` is append-only at the database level.** A Postgres
  trigger (`trg_platform_audit_log_no_update`) raises on UPDATE and DELETE.
  No application code can talk its way past it.

---

## 5. Billing

```mermaid
erDiagram
    plans ||--o{ plan_features : "grants"
    plans ||--o{ plan_limits : "caps"
    plans ||--o{ subscriptions : "sold as"
    plans ||--o{ subscriptions : "pending"
    subscriptions ||--o{ subscription_events : "history"
    subscriptions ||--o{ invoices : "billed by"
    subscriptions ||--o{ payments : "paid by"
    invoices ||--o{ payments : "settled by"
    subscriptions }o--o| coupons : "discounted by"

    plans {
        uuid id PK
        string code U
        string name
        int price_minor
        string currency
        string interval "month|year"
        int trial_days
        string status "active|archived"
        bool is_public
        int sort_order
    }

    plan_features {
        uuid id PK
        uuid plan_id FK
        string feature "module_m1_genome|module_m2_creator|module_m3_workspace"
    }

    plan_limits {
        uuid id PK
        uuid plan_id FK
        string metric
        int limit_value "-1 means unlimited"
        string period
    }

    subscriptions {
        uuid id PK
        uuid business_id "cross-tenant FK"
        uuid plan_id FK
        uuid pending_plan_id FK "set for a scheduled downgrade"
        string status "trialing|active|past_due|paused|cancelled"
        timestamptz period_start
        timestamptz period_end
        timestamptz trial_end
        bool cancel_at_period_end
        timestamptz canceled_at
        int discount_percent
        string coupon_code
        int comp_amount_minor "free credit applied"
        int mrr_minor "monthly equivalent of the plan price"
        string suspended_reason
    }

    subscription_events {
        uuid id PK
        uuid subscription_id FK
        uuid business_id "cross-tenant FK"
        string event_type
        string from_status
        string to_status
        string reason
        json metadata_json
        timestamptz created_at
    }

    invoices {
        uuid id PK
        uuid business_id "cross-tenant FK"
        uuid subscription_id FK
        string number U
        string status "open|paid|void|uncollectible"
        string currency
        int subtotal_minor
        int discount_minor
        int total_minor
        timestamptz period_start
        timestamptz period_end
        timestamptz due_at
        timestamptz paid_at
        string pdf_path
    }

    payments {
        uuid id PK
        uuid business_id "cross-tenant FK"
        uuid invoice_id FK
        uuid subscription_id FK
        string provider
        string provider_event_id U "the idempotency key"
        string provider_payment_id
        string status "pending|succeeded|failed|refunded"
        int amount_minor
        int refunded_minor
        string currency
        string failure_code
        string failure_message
        timestamptz paid_at
    }

    coupons {
        uuid id PK
        string code U
        string description
        int percent
        int amount_minor
        int max_redemptions
        int redemption_count
        timestamptz expires_at
        string status "active|expired|disabled"
    }

    webhook_receipts {
        uuid id PK
        uuid business_id "cross-tenant FK, nullable"
        string provider
        string event_id
        string event_type
        string outcome "processed|duplicate|signature_failed|rejected"
        bool signature_valid
        string error_message
        string payload_hash
        string ip_address
        timestamptz replayed_at
        int replay_count
    }
```

### Notes on the shape

- **`provider_event_id` is unique.** That uniqueness *is* the idempotency
  guarantee (AD-T04): a provider that retries a delivery cannot create a
  second payment, because the second insert violates the constraint and the
  handler treats it as a duplicate.
- **`subscription_events` is append-only**, by the same trigger mechanism as
  the audit log. The state timeline is a fact about what happened, not a
  mutable field.
- **`pending_plan_id`** holds the scheduled downgrade. The current
  `plan_id` stays live until the period ends, so a tenant never loses what
  they paid for mid-period.
- **`mrr_minor` is the monthly equivalent**, so an annual plan contributes
  `price_minor / 12` to MRR and `price_minor` to ARR. Storing the monthly
  figure keeps the MRR report a plain sum.
- **`webhook_receipts` records every delivery**, including rejected ones. A
  provider that starts sending bad signatures is a thing an operator needs
  to see, and a receipt that only recorded successes would hide it.

---

## 6. Usage and limits

```mermaid
erDiagram
    usage_counters }o--|| businesses : "measured for"
    limit_overrides }o--|| businesses : "overrides for"
    ai_cost_caps }o--|| businesses : "caps for"

    usage_counters {
        uuid id PK
        uuid business_id "cross-tenant FK"
        string metric
        string period_key "e.g. 2026-12"
        int quantity
        int cost_minor
        timestamptz created_at
    }

    limit_overrides {
        uuid id PK
        uuid business_id "cross-tenant FK"
        string metric
        int limit_value
        string period
        string reason
        uuid granted_by FK
        timestamptz expires_at
        timestamptz created_at
    }

    ai_cost_caps {
        uuid id PK
        uuid business_id "cross-tenant FK"
        string period_key
        int cap_minor
        string reason
        uuid granted_by FK
        timestamptz created_at
    }
```

**How a limit is resolved.** The entitlements service asks, in order:

1. Is there an active `limit_overrides` row for this tenant and metric? If so,
   that value wins, and the entitlement's `source` is `override`.
2. Otherwise, is there a `plan_limits` row for the tenant's current plan? If
   so, that value applies, and `source` is `plan`.
3. Otherwise the metric is unmetered, and `source` is `none`.

The order matters: an override is a deliberate departure from what the
customer paid for, so it has to win. One override per tenant per metric —
a second one replaces the first, because two would have no defined winner.

---

## 7. Platform operations

```mermaid
erDiagram
    feature_flags ||--o{ feature_flag_overrides : "overridden by"
    feature_flags }o--o{ businesses : "applies to"
    tenant_status }o--|| businesses : "describes"

    feature_flags {
        uuid id PK
        string key U
        string description
        bool enabled
        int rollout_percent
    }

    feature_flag_overrides {
        uuid id PK
        uuid flag_id FK
        uuid business_id "cross-tenant FK"
        bool enabled
        string reason
        uuid granted_by FK
        timestamptz expires_at
    }

    announcements {
        uuid id PK
        string title
        string body
        string severity "info|warning|critical"
        string status "draft|published|archived"
        json target_business_ids "empty means every tenant"
        timestamptz publish_at
        timestamptz expires_at
        uuid created_by FK
    }

    platform_content {
        uuid id PK
        string kind "faq|tour"
        string content_key
        string title
        json body
        string status "draft|published|archived"
        json target_business_ids "empty means every tenant"
        uuid created_by FK
    }

    platform_settings {
        uuid id PK
        string key U
        json value
        string description
        uuid updated_by FK
    }

    tenant_status {
        uuid id PK
        uuid business_id U "cross-tenant FK"
        string status "trial|active|suspended|deleted"
        string country
        string phone
        timestamptz deleted_at "the soft delete"
        timestamptz purge_after "when the row may finally be removed"
        string suspended_reason
        timestamptz trial_ends_at
        json modules
    }

    admin_notes {
        uuid id PK
        uuid business_id "cross-tenant FK"
        uuid author_admin_id FK
        string body
        string ticket_ref
        bool is_pinned
        timestamptz created_at
    }

    job_failures {
        uuid id PK
        string job_type
        string job_id
        string error_type
        string error_message
        json payload_json
        int attempts
        timestamptz failed_at
    }

    system_error_groups {
        uuid id PK
        string fingerprint U
        string error_type
        string message
        int occurrence_count
        timestamptz first_seen_at
        timestamptz last_seen_at
        bool is_resolved
    }
```

**`tenant_status` is a soft delete.** A business that has audit history
cannot be hard-deleted — the tenant `audit_log` foreign key is `RESTRICT`
*and* its trigger forbids `DELETE` — so the portal suspends and soft-deletes
instead, and the row stays in `businesses` with `tenant_status.status =
'deleted'`.

---

## 8. Cross-tenant references

Six portal tables hold a `business_id` that points at a tenant:

| Table | Why |
|---|---|
| `subscriptions` | A tenant's subscription |
| `subscription_events` | The tenant a state change belongs to |
| `invoices`, `payments` | The tenant being billed |
| `usage_counters`, `limit_overrides`, `ai_cost_caps` | The tenant being measured |
| `impersonation_sessions`, `platform_audit_log`, `admin_notes`, `tenant_status` | The tenant an admin acted on |
| `webhook_receipts` | The tenant a payment webhook was attributed to |

These are **pointers, not scoping keys**. The portal's own session does not
install the ORM tenant filter and does not set `app.business_id`, so these
columns are read and written without a tenant bound. A tenant session, by
contrast, cannot reach these tables at all — the portal's routers reject a
tenant token at the first dependency, before any query runs.

---

## 9. Indexes and constraints

Every lookup the portal performs is covered by an index:

| Table | Index | Serves |
|---|---|---|
| `platform_admins` | `uq_platform_admins_email` | Login by email |
| `platform_admins` | `ix_platform_admins_role_is_active` | The admin roster, filtered by role |
| `platform_role_grants` | `uq_platform_role_grants_admin_id_permission` | Grant lookup, and no duplicate grants |
| `platform_audit_log` | `ix_platform_audit_log_created_at` | The audit view, newest first |
| `platform_audit_log` | `ix_platform_audit_log_business_id_created_at` | One tenant's audit trail |
| `platform_audit_log` | `ix_platform_audit_log_action_created_at` | The audit view, filtered by action |
| `plans` | `uq_plans_code`, `ix_plans_status` | Plan lookup and the public plan list |
| `plan_limits` | `uq_plan_limits_plan_id_metric` | One limit per metric per plan |
| `plan_features` | `uq_plan_features_plan_id_feature` | One feature grant per plan |
| `subscriptions` | `uq_subscriptions_business_id`, `ix_subscriptions_status`, `ix_subscriptions_status_period_end` | A tenant's subscription; the status lists; the end-of-period sweep |
| `subscription_events` | `ix_subscription_events_subscription_id_created_at` | One subscription's timeline |
| `invoices` | `uq_invoices_number`, `ix_invoices_business_id_created_at`, `ix_invoices_status_due_at` | Invoice lookup, the billing list, and the dunning sweep |
| `payments` | `uq_payments_provider_provider_event_id` | **The idempotency guarantee** |
| `payments` | `ix_payments_business_id_created_at`, `ix_payments_status_created_at` | The payment list, filtered by tenant or status |
| `coupons` | `uq_coupons_code` | Coupon lookup |
| `usage_counters` | `uq_usage_counters_business_id_metric_period_key` | One counter per metric per period |
| `limit_overrides` | `uq_limit_overrides_business_id_metric` | One override per tenant per metric — a second replaces the first |
| `ai_cost_caps` | `uq_ai_cost_caps_business_id_period_key` | One cap per tenant per period |
| `feature_flags` | `uq_feature_flags_key` | Flag lookup by key |
| `feature_flag_overrides` | `uq_feature_flag_overrides_business_id_key` | One override per tenant per flag |
| `announcements` | `ix_announcements_status_publish_at` | The published-announcement list |
| `platform_content` | `uq_platform_content_kind_content_key`, `ix_platform_content_kind_status` | Content lookup and the publish list |
| `platform_settings` | `uq_platform_settings_key` | Setting lookup |
| `tenant_status` | `uq_tenant_status_business_id` | One status row per tenant |
| `admin_notes` | `ix_admin_notes_business_id_created_at` | One tenant's notes, newest first |
| `impersonation_sessions` | `ix_impersonation_sessions_admin_id_started_at` | An admin's active sessions |
| `auth_security_events` | `ix_auth_security_events_created_at`, `ix_auth_security_events_admin_id_created_at`, `ix_auth_security_events_event_type` | The auth log view |
| `webhook_receipts` | `ix_webhook_receipts_created_at`, `ix_webhook_receipts_business_id_created_at`, `ix_webhook_receipts_outcome` | The inbound-webhook log view |
| `reauth_tokens` | `uq_reauth_tokens_token`, `ix_reauth_tokens_admin_id_expires_at` | Token lookup and the expiry sweep |
| `masked_unmask_requests` | `ix_masked_unmask_requests_created_at` | The unmask-request log |
| `system_error_groups` | `uq_system_error_groups_fingerprint`, `ix_system_error_groups_last_seen_at` | Error grouping and the system-error view |

The log views use **keyset pagination** on `(created_at, id)` rather than
`OFFSET`, so a page deep into a million-row audit trail costs the same as the
first page.

---

## 10. Database-level guarantees

These are enforced by Postgres, not by application code:

| Guarantee | Mechanism |
|---|---|
| `platform_audit_log` cannot be updated or deleted | `trg_platform_audit_log_no_update` + `xenovarients_forbid_mutation()` |
| `subscription_events` cannot be updated or deleted | `trg_subscription_events_no_update` + the same function |
| The tenant `audit_log` cannot be updated or deleted | `trg_audit_log_no_update` + the same function |
| A tenant request cannot read another tenant's rows | `FORCE ROW LEVEL SECURITY` on every tenant table, keyed on `app.business_id` |
| The application role cannot bypass RLS | `xenovarients_app` is `NOSUPERUSER NOBYPASSRLS` |
| The portal's cross-tenant session cannot write to a tenant table | `xenovarients_platform` holds `SELECT` only |
| A webhook delivered twice creates one payment | `uq_payments_provider_provider_event_id` |

The test suite installs all of these itself (`backend/tests/rls.py`), so the
acceptance tests exercise the same guarantees the production database has —
rather than passing against a schema that lacks them.
