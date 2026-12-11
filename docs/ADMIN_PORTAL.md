# XenoDesk Platform Admin Portal

An internal back-office for running the XenoDesk platform: managing
businesses, users, subscriptions, billing, usage and logs across every tenant
at once.

**This is not the customer dashboard.** The customer dashboard is the Next.js
app in `frontend/`, and it speaks to the tenant API (`/api/v1/...`). The portal
is a separate surface, mounted at `/admin/api/v1/...`, with its own
authentication, its own roles, and its own database tables. A tenant token
cannot open a portal endpoint, and a portal token cannot open a tenant
endpoint.

---

## Table of contents

- [What it does](#what-it-does)
- [Architecture](#architecture)
- [Quickstart](#quickstart)
- [Roles and permissions](#roles-and-permissions)
- [The three guards](#the-three-guards)
- [API surface](#api-surface)
- [The portal frontend](#the-portal-frontend)
- [The demo data](#the-demo-data)
- [Tests](#tests)
- [Configuration](#configuration)
- [Design decisions](#design-decisions)
- [Assumptions and open questions](#assumptions-and-open-questions)

---

## What it does

| Area | What the portal gives an operator |
|---|---|
| **Dashboard** | MRR, ARR, churn, conversion and ARPU; revenue and subscription trends; a "needs attention" list of over-limit tenants, overdue invoices and failed payments |
| **Businesses** | The full tenant roster with filters, a detail view with tabs, suspend/reactivate, soft delete, restore, notes, and CSV export |
| **Users** | Every user across every tenant; invite, deactivate, force password reset, revoke sessions, reset 2FA, change role; CSV export |
| **Impersonation** | A time-boxed, read-only "view as" session, with a written reason, a visible banner and a full audit trail |
| **Billing** | Plan CRUD; subscriptions with six states and a state history; upgrade, downgrade, pause, resume, cancel, reactivate, trial extension, coupons and comps; invoices, payments, PDF, manual mark-as-paid, refunds, dunning |
| **Payments** | A provider-agnostic payment interface, a mock provider, and signature-verified, idempotent webhooks |
| **Entitlements** | One service answering `can(business_id, feature)` and `remaining(business_id, limit)` for every module |
| **Usage & limits** | Per-tenant consumption with 80% and 100% warnings, per-tenant limit overrides, and AI cost caps |
| **Logs** | Seven read-only views: audit, messaging delivery, inbound webhooks, AI usage, auth & security, background jobs, system errors grouped by fingerprint — with PII masked by default and reason-gated unmasking, and a masked-by-default CSV export |
| **Platform operations** | Feature flags and per-tenant overrides, announcements, cross-tenant FAQ and tour content, platform settings |
| **The UI** | A separate Next.js app at `/admin`, with its own session, its own API client and its own stylesheet. The guards are a conversation, not an error message: the dialog asks for the reason and the proof before the request goes out |

---

## Architecture

```mermaid
flowchart TB
    subgraph browser
        portal["Admin Portal UI<br/>(Next.js, /admin)"]
    end

    subgraph api["FastAPI :8001"]
        tenantapi["Tenant API<br/>/api/v1/..."]
        adminapi["Portal API<br/>/admin/api/v1/..."]
    end

    subgraph db["PostgreSQL"]
        app[(("xenovarients_app<br/>NOSUPERUSER NOBYPASSRLS"))]
        plat[(("xenovarients_platform<br/>BYPASSRLS, SELECT only"))]
        own[(("xenovarients<br/>owner / Alembic"))]
    end

    portal -->|platform token<br/>aud=xenodesk-platform| adminapi
    portal -.->|tenant token| tenantapi

    tenantapi -->|tenant-scoped session| app
    adminapi -->|writes| app
    adminapi -->|cross-tenant reads| plat
    own --> app
    own --> plat
```

### The separation, and why it is structural

The tenant schema is protected by PostgreSQL Row Level Security. Every
tenant table carries `FORCE ROW LEVEL SECURITY` and a policy keyed on
`current_setting('app.business_id', true)`. The application role is
`NOSUPERUSER NOBYPASSRLS`, so a bug in the tenant session cannot leak one
tenant's rows to another.

The portal has to read *across* every tenant — the dashboard counts all of
them, the log views page through all of them. So it gets its own role,
`xenovarients_platform`, with `BYPASSRLS` and `SELECT` only. That role can
read everything and write nothing.

Three things keep the two surfaces apart, and none of them is a check somebody
can forget:

1. **Separate tables.** `platform_admins` has no foreign key to `users`, and
   no platform admin has a membership in any business. There is no row that
   could be both.
2. **A separate token audience.** Portal tokens carry `aud: "xenodesk-platform"`
   and `typ: "platform_access"`. A tenant token has neither, so it fails at
   the first dependency with a 401 and never reaches a query.
3. **A separate session.** The portal's cross-tenant reads use an engine that
   does not install the ORM tenant filter and does not bind a tenant, so a
   query there cannot accidentally become tenant-scoped.

### The dependency chain

Every portal endpoint runs the same four-step chain, and each step is a
separate FastAPI dependency so its header parameters are resolved first:

```
get_admin          →  decode the platform token, resolve the admin
require_permission →  does this role (plus grants) hold the permission?
require_reason     →  does the X-Admin-Reason header carry ten characters?
require_reauth     →  is there a valid, unconsumed X-Reauth-Token for this action?
```

The guards compose through `require_all(...)`, which builds a signature with
one `Depends` per guard. Composing them by hand — passing one factory's
output into another's argument — silently disables the inner guard, because
the outer factory reads a permission *name* and would be handed a callable
instead. That failure is invisible in the source, so `require_all` makes it
impossible.

---

## Quickstart

### 1. Apply the migration

```bash
cd backend
alembic upgrade head
```

The portal's tables are created by
`alembic/versions/20261210_0900_platform_admin_portal.py`, which also installs
the append-only triggers on `platform_audit_log` and `subscription_events`.

### 2. Create the first admin

A platform admin cannot be created through the API — the API is for admins who
are already signed in, and the first one has to come from somewhere. The
command line is that somewhere, and it is deliberately the only way in.

```bash
python -m xenovarients.platform.admin.cli create-admin \
    --email root@xenodesk.com \
    --name "Md Habibullah" \
    --role super_admin \
    --password 'SuperXeno!2026'
```

Other subcommands:

| Command | What it does |
|---|---|
| `create-admin` | Create an admin, or reset the password of an existing one |
| `reset-password` | Reset a password |
| `set-role` | Change an admin's role |
| `list-admins` | List every platform admin |
| `deactivate` / `activate` | Deactivate or reactivate an admin |
| `enroll-2fa` | Generate a fresh TOTP secret — for an admin who lost their authenticator |

Two-factor enrolment is deliberately **not** done by `create-admin`. An
operator who can read the secret off the command line can also confirm it, and
that defeats the point. Enrolment happens in the login flow instead.

### 3. Sign in

```bash
curl -X POST http://localhost:8001/admin/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"root@xenodesk.com","password":"SuperXeno!2026","totp_code":"123456"}'
```

The response carries an `access_token` and, on a first login,
`requires_2fa_enrolment: true` — the account must enrol before it can be
used.

```bash
curl http://localhost:8001/admin/api/v1/dashboard \
  -H "Authorization: Bearer $TOKEN"
```

### 4. Seed the demo data (optional)

```bash
python -m xenovarients.platform.admin.seed --tenants 30
```

See [The demo data](#the-demo-data) below.

### 5. Open the portal

```bash
cd frontend
npm run dev
```

Then open `http://localhost:3000/admin` and sign in with the admin you
created. The portal talks to `NEXT_PUBLIC_API_BASE` (default
`http://localhost:8001`), so the API has to be running too.

---

## Roles and permissions

Four roles. The matrix is one table — `ROLE_PERMISSIONS` in
`xenovarients/api/admin/rbac.py` — and it drives both the API guards and the
UI, so a permission cannot exist in one and not the other.

| Role | Holds | Count |
|---|---|---|
| **Super Admin** | Everything | 45 |
| **Support** | Everything read-only, plus business edit/suspend/note, user edit/deactivate/force-reset/revoke/reset-2FA/role/export, impersonation, log export and unmask, log retry/replay/requeue, content, flags, announcements | 32 |
| **Analyst** | Everything read-only, nothing else | 13 |
| **Billing Admin** | Dashboard, reports, business and user *views*, all billing, usage view, audit log view | 12 |

Permissions are dotted verbs — `business.suspend`, `billing.refund`,
`logs.unmask` — so a new area can be added without renaming existing ones.

### Narrow grants

A role grant widens one person's permissions without inventing a new role:

```sql
INSERT INTO platform_role_grants (admin_id, permission, granted_by, reason)
VALUES ('<admin>', 'logs.unmask', '<granter>', 'Approved for the Q4 audit.');
```

A grant adds exactly the permission it names and nothing else. The
acceptance tests assert this (AD-T02): a Support admin with `logs.unmask`
still cannot delete a business.

---

## The three guards

### Written reasons

Twenty-three permissions require a written reason, sent in the
`X-Admin-Reason` header:

```
X-Admin-Reason: Customer negotiated a higher allowance.
```

The reason is at least ten characters. It goes in a header rather than the
body so it applies to every mutating call without every request schema having
to carry the field.

`require_reason` checks the *permission* as well as the reason. Every caller
names the permission it means to require, so checking it there means a route
cannot leave a mutating action unguarded by listing only the reason.

### Re-authentication

Eight permissions require a fresh proof of identity: `billing.refund`,
`business.delete`, `user.change_role`, `logs.unmask`, `limit.override`,
`platform.admin_manage`, `platform.settings_manage` and
`platform.security_policy_manage`.

```bash
TOKEN=$(curl -X POST http://localhost:8001/admin/api/v1/auth/reauth \
  -H "Authorization: Bearer $ACCESS" -H 'Content-Type: application/json' \
  -d '{"action":"billing.refund","password":"SuperXeno!2026"}' | jq -r .reauth_token)

curl -X POST http://localhost:8001/admin/api/v1/billing/payments/$PAYMENT/refund \
  -H "Authorization: Bearer $ACCESS" \
  -H "X-Admin-Reason: Goodwill refund for the delayed delivery." \
  -H "X-Reauth-Token: $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"amount_minor":199000,"reason":"Goodwill refund for the delayed delivery."}'
```

The token is **bound to one action**, **single-use**, and expires in five
minutes. One password entry cannot authorise a series of refunds, and a token
issued for a refund cannot be used to unmask a log view.

### The audit trail

`platform_audit_log` records every platform-side action: who, what, which
tenant, why, and the before/after hashes. It is **append-only at the database
level** — a Postgres trigger raises on `UPDATE` and `DELETE`, so no amount of
application code can edit history.

The audit row is written in the **same transaction** as the action it
describes. If the action commits, the audit row commits; if the action rolls
back, so does the audit row. There is no window where an action happened but
was not recorded.

---

## API surface

All portal routes are under `/admin/api/v1`. They are physically separate
from the tenant API, which is under `/api/v1`.

| Router | Base path | Endpoints |
|---|---|---|
| Auth | `/admin/api/v1/auth` | `login`, `logout`, `me`, `reauth`, `enrol/start`, `enrol/confirm`, `password/change` |
| Dashboard | `/admin/api/v1/dashboard` | summary (counts, trends, ARPU, attention list), `reports/mrr`, `reports/churn` (churn and conversion), `reports/revenue`, `reports/tenants` |
| Businesses | `/admin/api/v1/businesses` | list, get, create, update, `suspend`, `reactivate`, delete, `restore`, `notes`, `export` |
| Users | `/admin/api/v1/users` | list, get, invite, update, `deactivate`, `reactivate`, `force-password-reset`, `revoke-sessions`, `reset-2fa`, `role`, `export`, `impersonate`, `impersonate/{id}/end` |
| Billing | `/admin/api/v1/billing` | `plans`, `subscriptions` (+ change-plan, pause, resume, cancel, reactivate, extend-trial, coupon, comp), `invoices` (+ mark-paid, void), `payments` (+ refund), `coupons`, `webhooks/{provider}` |
| Usage | `/admin/api/v1/usage` | list, `tenants/{id}`, `alerts`, `metrics`, `overrides`, `ai-caps` |
| Logs | `/admin/api/v1/logs` | `views`, `/{view_name}`, `/{view_name}/export`, `unmask`, `unmask/denied`, `unmask/requests` |
| Operations | `/admin/api/v1/operations` | `flags`, `flags/{id}/overrides`, `flags/{id}/resolve/{business_id}`, `announcements`, `content`, `content/{id}/push`, `settings` |

### Conventions

- **Errors** are RFC 7807 `application/problem+json`, with a stable `code`,
  a `request_id`, and a `detail` written for a human.
- **Pagination** on list endpoints is keyset-based on `(created_at, id)` for
  the log views, offset-based elsewhere.
- **Idempotency**: mutating endpoints accept an `Idempotency-Key` header.
- **Money** is integer minor units plus a currency. `199000` BDT = 1,990.00
  BDT. Never a float.

### The seven log views

| View | Permission | Shows | Masked fields |
|---|---|---|---|
| `audit` | `logs.audit_view` | The platform audit trail | `reason` |
| `messaging` | `logs.messaging_view` | Outbound delivery attempts and their outcomes | `to_address`, `body` |
| `inbound` | `logs.inbound_view` | Inbound provider webhooks, with their signature verdict | `channel_user_id`, `content` |
| `ai` | `logs.ai_view` | Per-request AI usage and cost | — |
| `auth` | `logs.auth_view` | Logins, lockouts, re-authentications, session revocations | `email_attempted`, `ip_address`, `user_agent` |
| `jobs` | `logs.jobs_view` | Background jobs, with the failures grouped | — |
| `system` | `logs.system_view` | System errors, grouped by fingerprint | `sample_traceback` |

**PII is masked by default.** A phone number comes back as `+8801****5678`,
not as the digits. Each view declares which of its fields are sensitive, so
masking is per-view rather than global — the `ai` and `jobs` views carry no
masked fields, because they hold none. Unmasking needs the `logs.unmask`
permission, a written reason, and a re-authentication; the grant is
short-lived and bound to one view and one admin. Both granted and denied
requests are recorded — a denied attempt is exactly what an auditor wants to
see.

**The FAQ zero-token anomaly.** A FAQ-routed request costs nothing: the answer
is looked up, not generated. A FAQ request that consumed tokens means the
router sent a retrieval to the model when it should not have — a silent cost
leak that looks like normal traffic in every other column. Such rows are
flagged `faq_zero_token_anomaly` as they happen, not in a nightly job.

### Exporting a log view

`GET /admin/api/v1/logs/{view_name}/export` returns the view as CSV.

**It is masked, like the view it comes from.** A CSV file leaves the browser
and lands in a downloads folder, outside the screen that shows the masked
badge — so without the masking rule the export would be a way around AD-T08.
A file is only clear when the request carries a valid unmask grant.

**It needs `logs.export` *and* the view's own permission.** The export
permission is not a side door into a view the admin cannot read.

**It needs a written reason**, because `logs.export` is a reason-required
permission. A bulk read of operational history is exactly the kind of action
that has to be attributable to a person and a stated purpose.

**The row cap is stated, not silent.** Past 1,000 rows the file ends with a
line saying it was truncated. A short file that does not admit it is worse
than one that does.

**The columns are declared, not inferred.** Each view declares the columns
its export has, so the file has the same shape every time — including when
it matches nothing and contains only the header row. A file whose columns
come from the rows it happens to hold would have a different shape each
week, which makes it useless to a spreadsheet, a pivot table, or a script. A
column a particular row does not carry is written as an empty cell, and a
row carrying something the view does not declare still has it, appended.

---

## The portal frontend

The portal UI is the Next.js app in `frontend/`, mounted at `/admin`. It is a
separate surface from the customer dashboard: a separate layout, a separate
session, a separate API client, and a separate stylesheet.

### Where the files are

| Path | What it holds |
|---|---|
| `frontend/src/lib/admin/api.ts` | The admin HTTP client. Every path is relative to `${API_BASE}/admin/api/v1`. |
| `frontend/src/lib/admin/session.tsx` | The session provider: sign in, sign out, `can(permission)`, and `reauth()`. |
| `frontend/src/lib/admin/rbac.ts` | The permission matrix, mirrored from `backend/xenovarients/api/admin/rbac.py`. |
| `frontend/src/lib/admin/hooks.ts` | `useAdminQuery`, `useAdminAction`, `useDebounced`. |
| `frontend/src/lib/admin/format.ts` | Money, dates, statuses and metrics, formatted for display. |
| `frontend/src/lib/admin/types.ts` | The shape of every admin response. |
| `frontend/src/components/admin/` | The screens and the shared primitives. |
| `frontend/src/app/admin/` | The routes. |
| `frontend/src/styles/admin.css` | The portal's stylesheet. |

### The separation, in the browser

**The admin token lives under its own key.** The customer app stores its
tenant token under one key; the portal stores its platform token under
`xenovarients_admin_access_token`. The admin API client reads only that key,
and the tenant client reads only its own. There is no code path that reads
the tenant token and sends it to a platform endpoint — which is what makes
AD-T09 true in the browser, not only on the server.

**The routes**

| Route | Screen |
|---|---|
| `/admin` | The dashboard: KPIs, an MRR sparkline, and "needs attention". |
| `/admin/reports` | MRR, churn and conversion, collected revenue, tenants by revenue. |
| `/admin/businesses` | The tenant roster, with filters and CSV export. |
| `/admin/businesses/{id}` | One tenant: overview, members, subscription, invoices, usage, notes. |
| `/admin/users` | Every user, with filters and CSV export. |
| `/admin/users/{id}` | One user, and every account action. |
| `/admin/usage` | Usage, limit overrides and AI cost caps. |
| `/admin/billing/plans` | Plan CRUD. |
| `/admin/billing/subscriptions` | The subscription list. |
| `/admin/billing/subscriptions/{id}` | One subscription, with its state history. |
| `/admin/billing/invoices` | Invoices and payments, with mark-as-paid and refunds. |
| `/admin/billing/coupons` | Coupon CRUD. |
| `/admin/logs` | The seven log views. |
| `/admin/logs/{view}` | One log view. |
| `/admin/operations` | Feature flags, announcements and cross-tenant content. |
| `/admin/settings` | Platform settings. |

### The guards are a conversation

**A naive client makes the operator discover the guards as errors.** The API
wants a written reason in `X-Admin-Reason` and, for the sensitive
permissions, a single-use token in `X-Reauth-Token`. An operator who meets
those as a 400 has already been told "no".

`GuardedActionDialog` reads the mirrored permission sets and asks for
whatever the action needs *before* the request goes out: the reason, and the
password or 2FA code. The re-auth token is fetched immediately before the
request and passed straight to it — it is never stored in state, because it
is bound to one action and consumed on use.

**The navigation is the permission matrix, made visible.** A link the
signed-in admin's role cannot use is not rendered, rather than rendered and
refused. The API refuses it either way; this only saves the operator a
pointless 403.

### Two things worth knowing about the log table

**The columns come from the first row.** The seven views are seven different
tables, so a fixed column set would show empty columns for most of them. The
keys are ranked so `created_at` and `id` lead, which keeps the columns from
jumping between pages.

**The dashboard sparkline is inline SVG, not a charting library.** Twelve
monthly points do not need one, and the portal should not pull the customer
app's bundle in to render a line.

---

## The demo data

```bash
python -m xenovarients.platform.admin.seed --tenants 30
```

Thirty realistic Bangladeshi businesses — Dhaka, Chattogram, Sylhet and
Kushtia names, BDT pricing, `Asia/Dhaka` — with subscriptions, plans,
invoices, payments, usage counters and a twelve-month history, so the reports
have something to say:

- MRR grows from about 6.1M to 54.0M minor units across twelve months, with
  the subscription count rising from 2 to 28 alongside it.
- Revenue is spread across the months with a growth trend, not bunched into
  the current one.
- The tenants are spread across the subscription states — 15 active, 7
  trialing, 5 suspended, 3 churned — so the reports have a realistic mix
  rather than thirty identical rows.
- Dozens of tenants sit at or over their usage limits, so the alerts list and
  the dashboard's "needs attention" are populated with real cases.

Invoices are anchored **backwards from the current period**, so the newest
invoice falls inside the current billing cycle rather than all of them
landing on today.

### Resetting

```bash
python -m xenovarients.platform.admin.seed --reset          # remove the demo data
python -m xenovarients.platform.admin.seed --reset --purge  # remove *everything*
```

`--reset` removes only what the seeder put in: businesses whose
`webhook_secret` starts with `seed-`, tenants on a demo plan, and the demo
plans themselves. `--purge` removes every business and plan, and is named that
way so the consequence is obvious before you run it.

The seeder lifts the append-only triggers to delete audit rows and puts them
back afterwards — on a **fresh connection**, so a failed delete cannot leave
the triggers missing.

---

## Tests

```bash
cd backend
./.venv/bin/python -m pytest tests/admin/ -q      # the acceptance tests
./.venv/bin/python -m pytest -q                   # the whole suite
```

### The acceptance tests

`tests/admin/test_acceptance.py` covers the twelve numbered behaviours from
the brief, AD-T01 to AD-T12:

| Test | What it asserts |
|---|---|
| AD-T01 | An admin signs in with a password and a 2FA code. The password alone is refused; a wrong code is refused; a wrong password and an unknown account give the same message. |
| AD-T02 | Role permissions are enforced by the API, not the UI. An Analyst may read but not suspend; a Billing Admin may not manage users; a Super Admin-only action is refused; a narrow grant widens exactly one permission. |
| AD-T03 | A downgrade is scheduled (`pending_plan_id` set, current plan still live) and an upgrade prorates the remaining days. |
| AD-T04 | The same provider webhook delivered twice creates one payment. |
| AD-T05 | A failed payment moves the subscription to `past_due` and writes a `SubscriptionEvent`. |
| AD-T06 | Impersonation needs a written reason, is audited, is refused to an Analyst, is time-boxed, and can be ended early — ending it twice is a conflict. |
| AD-T07 | `platform_audit_log` cannot be UPDATEd or DELETEd (the database refuses), and a destructive action is audited. |
| AD-T08 | PII is masked by default; unmasking needs the permission and a reason; denied requests are recorded; grants are audited. |
| AD-T09 | A tenant token gets a 401 on every portal router, and a portal token is refused by the tenant API. |
| AD-T10 | A limit override lifts the limit for one tenant only, and needs a reason and a re-authentication. |
| AD-T11 | A FAQ AI-usage row with tokens is flagged `faq_zero_token_anomaly`; one without tokens is not. |
| AD-T12 | A refund without re-auth is refused; a re-auth token is bound to one action and is consumed on use; the re-auth itself checks the password. |

The tests drive the app through an ASGI transport, the same way a browser
would, because the requirements are about what the API *does* — a 403 here, a
400 there — and calling the service functions directly would skip the
dependency chain, the header handling, the error shape and the audit write.

`tests/admin/test_logs_export.py` covers the log export specifically: that it
is masked without a grant, that it needs a written reason, that it needs both
the export permission and the view's own permission, that it is audited, and
that it is filtered by tenant.

### Two sessions, two roles

Most portal endpoints either read across tenants or write to a platform
table, and those are different database roles:

| Session | Role | Used for |
|---|---|---|
| `platform_session` | `xenovarients_platform` — `BYPASSRLS`, `SELECT` only | Reading tenant tables across every tenant |
| `admin_session` | `xenovarients_app` — the application role | Writing platform tables: the audit trail, the unmask request log |

**An endpoint that does both needs both.** The log export is the one that
does: it reads the rows through the platform session and writes its audit
record through the admin session. Writing through the platform session fails
with *permission denied for table platform_audit_log* — that role has `SELECT`
and nothing else, which is exactly the point of it.

### What the test schema installs

The test suite creates its schema from `Base.metadata` rather than running
migrations, so it installs the database-level guarantees itself
(`tests/rls.py`): the RLS policies, the append-only triggers on
`audit_log`, `platform_audit_log` and `subscription_events`, and the grants
for all three database roles. Without that, AD-T07 would pass against a
database that does not have the guarantee the production database has.

---

## Configuration

| Variable | Default | What it does |
|---|---|---|
| `PLATFORM_DATABASE_URL` | unset | The portal's cross-tenant read connection. **Required in production.** |
| `MIGRATION_DATABASE_URL` | — | The owner role Alembic uses for DDL. |
| `JWT_SECRET` | — | Signs both token audiences and derives the Fernet key for the TOTP secret. |
| `PAYMENT_WEBHOOK_SECRET` | — | The HMAC secret the payment provider signs with. |
| `WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS` | — | How far a webhook's timestamp may drift before it is rejected. |

### `PLATFORM_DATABASE_URL` matters

Without it the portal falls back to the application URL, and in production
that means the portal runs on the RLS-restricted role and the cross-tenant
views come back **empty** — silently, with no error. The portal reports
`platform_reads_available` so a misconfigured deployment is visible rather
than looking like a quiet day.

The role it points at needs `BYPASSRLS` and `SELECT` only:

```sql
CREATE ROLE xenovarients_platform LOGIN PASSWORD '…';
GRANT BYPASSRLS ON SCHEMA public TO xenovarients_platform;
GRANT USAGE ON SCHEMA public TO xenovarients_platform;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO xenovarients_platform;
```

---

## Design decisions

The full record is in [`decisions-admin/`](./decisions-admin/) (and
[`decisions/`](./decisions/) for the platform-wide ones). The ones that shape
the portal most:

| Decision | What it settled |
|---|---|
| [OD-14](./decisions-admin/OD-14.md) | The portal is a separate API surface with a separate token audience, not a set of super-user endpoints on the tenant API |
| [OD-15](./decisions-admin/OD-15.md) | Three database roles, so cross-tenant reads are possible without weakening the tenant guarantee |
| [OD-16](./decisions-admin/OD-16.md) | Money is integer minor units, never a float |
| [OD-17](./decisions-admin/OD-17.md) | The audit trail is append-only in the database, not by convention |
| [OD-18](./decisions-admin/OD-18.md) | Reasons travel in a header; re-authentication tokens are bound to one action |

---

## Assumptions and open questions

These are the decisions this implementation made that a product owner might
want to change. Each one is a deliberate choice, not an oversight.

### Billing

1. **Proration is a fraction of the period, not a per-day rate.** Both the
   credit and the charge are scaled by `remaining / total`. An upgrade
   ten days into a thirty-day month charges two thirds of the new price and
   credits two thirds of the old. The alternative — a per-day rate with a
   monthly anchor — produces different numbers at month boundaries. *Open: is
   a per-day rate expected?*

2. **An annual plan contributes `price_minor / 12` to MRR and `price_minor`
   to ARR.** `Subscription.mrr_minor` stores the monthly equivalent, so MRR
   is a plain sum. *Open: should MRR recognise a cash-collected basis for
   annual prepay?*

3. **A downgrade is deferred to the period end; an upgrade is immediate.**
   `at_period_end` on the change-plan request chooses between them. The
   brief describes a downgrade as scheduled, so that is the default
   behaviour when the request does not say.

4. **A plan change does not move the period dates.** The tenant pays the
   prorated difference and the period continues on its original schedule.
   *Open: should a mid-period upgrade reset the period to a full month from
   the change?*

5. **The mock provider is the only registered provider.** The
   `PaymentProvider` interface is provider-agnostic and a real adapter is a
   new class plus a `register_provider` call. *Open: which provider first —
   bKash, Nagad, Stripe, or SSLCommerz?*

6. **Refunds are recorded against the original payment and update its
   status.** A full refund also voids the invoice, because a voided invoice
   is no longer collectable. There is no separate refunds table.
   *Open: are partial refunds expected to produce credit notes?*

7. **One subscription per business** (`uq_subscriptions_business_id`). A
   business with one active plan cannot hold a second. *Open: is a
   multi-subscription model (add-ons) needed?*

8. **No tax is modelled.** `invoices` has no tax column; the brief did not
   specify one, and Bangladeshi VAT treatment for SaaS is a product
   decision. *Open: is VAT required at invoice time?*

### Usage and limits

9. **A limit override replaces any existing override for the same tenant and
   metric**, rather than stacking. Two overrides for one metric would have no
   defined winner. *Open: should overrides be additive?*

10. **The 80% warning threshold is fixed**, not configurable per plan.
    *Open: should the threshold live in `plan_limits`?*

11. **AI cost caps are separate from plan limits** — one caps spend in
    money, the other caps a metered count. A plan can have both.

### Roles and access

12. **Narrow grants can only add permissions, never remove them.** There is
    no way to grant "everything except X"; a role would have to be invented
    for that. *Open: is a deny-list needed?*

13. **Re-authentication accepts a password *or* a TOTP code**, not both.
    *Open: should a 2FA-enrolled admin be required to present the TOTP
    code, even for a re-auth?*

14. **Impersonation sessions are read-only by construction.** The token the
    portal issues is checked against the impersonation table on every
    mutating tenant request. *Open: should a Support admin ever be able to
    act as a tenant?*

15. **Impersonation sessions last up to 240 minutes**, defaulting to 30.
    The impersonation token expires on its own.

### Data and operations

16. **A business with audit history cannot be hard-deleted.** The tenant
    `audit_log` foreign key is `RESTRICT` *and* its trigger forbids
    `DELETE`. The portal therefore soft-deletes: the row stays in
    `businesses`, `tenant_status.status` becomes `deleted`, and
    `tenant_status.purge_after` records when the row may finally be
    removed. *Open: should a scheduled purge job be implemented?*

17. **The seeder's `--reset` is scoped to demo data.** Removing *everything*
    needs `--purge`, and the flag is named to make that obvious.

18. **PII masking is applied per view, by field list.** Each view declares
    which fields are sensitive. *Open: should masking be driven by a data
    dictionary instead?*

19. **The portal ships without a UI in this change.** The API, the data
    model, the seed and the tests are complete; the Next.js portal is
    separate work. *See the frontend task.*

20. **Log retention is not enforced in the portal.** The log views read the
    tenant tables directly, so a retention window would need a job. *Open:
    what retention window, per view?*

---

## See also

- [`ADMIN_PORTAL_ERD.md`](./ADMIN_PORTAL_ERD.md) — the 27 tables, their keys, indexes and constraints
- [`ERD.md`](./ERD.md) — the tenant schema
- [`decisions/`](./decisions/) — the decision record
- [`OPERATIONS_RUNBOOK.md`](./OPERATIONS_RUNBOOK.md) — running the platform
