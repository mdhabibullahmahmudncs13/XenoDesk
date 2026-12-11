"use client";

import Link from "next/link";
import { useState } from "react";
import { Plus } from "lucide-react";
import { adminGet, adminPatch, adminPost } from "../../lib/admin/api";
import { formatDate, formatMinor } from "../../lib/admin/format";
import { useAdminQuery } from "../../lib/admin/hooks";
import { Permission } from "../../lib/admin/rbac";
import { useAdminSession } from "../../lib/admin/session";
import type {
  CouponOut,
  InvoiceOut,
  PaymentOut,
  PlanDetail,
  PlanOut,
  SubscriptionDetail,
  SubscriptionOut,
} from "../../lib/admin/types";
import { GuardedActionDialog } from "./GuardedAction";
import {
  AdminCard,
  AdminError,
  AdminSkeleton,
  AdminTable,
  NumberInput,
  Select,
  StatusBadge,
  Tag,
  TextInput,
} from "./Primitives";

// --------------------------------------------------------------------------
// Plans
// --------------------------------------------------------------------------

/**
 * The plans screen.
 *
 * **A plan's price is edited in minor units.** The field says so, because
 * 199000 reads like a mistake until you know it is 1,990.00 BDT.
 */
export function AdminPlans() {
  const { can } = useAdminSession();
  const [includeArchived, setIncludeArchived] = useState(false);
  const [editing, setEditing] = useState<PlanDetail | null>(null);
  const [creating, setCreating] = useState(false);

  const { data, error, loading, reload } = useAdminQuery<PlanOut[]>(
    `/billing/plans?include_archived=${includeArchived}`,
  );

  const plans = data ?? [];

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">BILLING</p>
          <h1>Plans</h1>
          <p className="muted">Prices are stored in minor units — poisha for BDT.</p>
        </div>
        <div className="admin-heading-actions">
          <label className="admin-checkbox">
            <input
              type="checkbox"
              checked={includeArchived}
              onChange={(event) => setIncludeArchived(event.target.checked)}
            />
            Include archived
          </label>
          {can(Permission.billingPlanManage) && (
            <button
              type="button"
              className="primary-action admin-button"
              onClick={() => setCreating(true)}
            >
              <Plus size={16} aria-hidden="true" />
              New plan
            </button>
          )}
        </div>
      </header>

      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={5} />
        </AdminCard>
      ) : (
        <AdminCard>
          <AdminTable
            caption="Plans"
            empty="No plans yet."
            columns={[
              { key: "name", label: "Plan" },
              { key: "price", label: "Price", width: "150px", align: "right" },
              { key: "interval", label: "Interval", width: "110px" },
              { key: "trial", label: "Trial days", width: "110px", align: "right" },
              { key: "status", label: "Status", width: "110px" },
            ]}
            rows={plans.map((plan) => ({
              name: (
                <>
                  <button
                    type="button"
                    className="admin-link-button"
                    onClick={() => void openPlan(plan.id, setEditing)}
                  >
                    {plan.name}
                  </button>
                  <br />
                  <small className="admin-subtext">
                    {plan.code}
                    {plan.description ? ` · ${plan.description}` : ""}
                  </small>
                </>
              ),
              price: formatMinor(plan.price_minor, plan.currency),
              interval: plan.interval,
              trial: plan.trial_days,
              status: <StatusBadge status={plan.status} />,
            }))}
            rowKey={(row, index) => plans[index]?.id ?? String(index)}
          />
        </AdminCard>
      )}

      {creating && (
        <PlanDialog
          onClose={() => setCreating(false)}
          onSaved={() => {
            setCreating(false);
            reload();
          }}
        />
      )}
      {editing && (
        <PlanDialog
          plan={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            reload();
          }}
        />
      )}
    </section>
  );
}

/** Fetch a plan's detail, which carries its limits. */
async function openPlan(planId: string, set: (plan: PlanDetail) => void): Promise<void> {
  const plan = await adminGet<PlanDetail>(`/billing/plans/${planId}`);
  set(plan);
}

/** The create/edit plan dialog. */
function PlanDialog({
  plan,
  onClose,
  onSaved,
}: {
  plan?: PlanDetail;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(plan?.name ?? "");
  const [code, setCode] = useState(plan?.code ?? "");
  const [description, setDescription] = useState(plan?.description ?? "");
  const [priceMinor, setPriceMinor] = useState(String(plan?.price_minor ?? 0));
  const [trialDays, setTrialDays] = useState(String(plan?.trial_days ?? 0));
  const [isPublic, setIsPublic] = useState(plan?.is_public ?? true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    if (busy) return;
    setBusy(true);
    setError(null);
    const body = {
      name: name.trim(),
      description: description.trim() || null,
      price_minor: Number(priceMinor) || 0,
      trial_days: Number(trialDays) || 0,
      is_public: isPublic,
    };
    try {
      if (plan) {
        await adminPatch(
          `/billing/plans/${plan.id}`,
          body,
          { reason: "Plan edited from the admin portal." },
        );
      } else {
        await adminPost(
          "/billing/plans",
          { ...body, code: code.trim(), currency: "BDT", interval: "month" },
          { reason: "Plan created from the admin portal." },
        );
      }
      onSaved();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The plan could not be saved.");
      setBusy(false);
    }
  }

  return (
    <GuardedActionDialog
      title={plan ? `Edit ${plan.name}` : "New plan"}
      permission={Permission.billingPlanManage}
      confirmLabel={plan ? "Save plan" : "Create plan"}
      destructive={false}
      onClose={onClose}
      onConfirm={async () => {
        setBusy(true);
        setError(null);
        const body = {
          name: name.trim(),
          description: description.trim() || null,
          price_minor: Number(priceMinor) || 0,
          trial_days: Number(trialDays) || 0,
          is_public: isPublic,
        };
        try {
          if (plan) {
            await adminPatch(
              `/billing/plans/${plan.id}`,
              body,
              { reason: "Plan edited from the admin portal." },
            );
          } else {
            await adminPost(
              "/billing/plans",
              { ...body, code: code.trim(), currency: "BDT", interval: "month" },
              { reason: "Plan created from the admin portal." },
            );
          }
          onSaved();
        } catch (reason) {
          setError(reason instanceof Error ? reason.message : "The plan could not be saved.");
          setBusy(false);
        }
      }}
    >
      {!plan && (
        <div className="admin-field">
          <label htmlFor="plan-code">Code</label>
          <TextInput
            id="plan-code"
            value={code}
            onChange={setCode}
            placeholder="e.g. starter"
            required
          />
          <small className="admin-field-hint">Lowercase, unique. It appears on invoices.</small>
        </div>
      )}
      <div className="admin-field">
        <label htmlFor="plan-name">Name</label>
        <TextInput id="plan-name" value={name} onChange={setName} required />
      </div>
      <div className="admin-field">
        <label htmlFor="plan-description">Description</label>
        <TextInput id="plan-description" value={description} onChange={setDescription} />
      </div>
      <div className="admin-field">
        <label htmlFor="plan-price">Price in minor units</label>
        <NumberInput id="plan-price" value={priceMinor} onChange={setPriceMinor} min={0} />
        <small className="admin-field-hint">
          199000 means 1,990.00 BDT. There are 100 poisha in a taka.
        </small>
      </div>
      <div className="admin-field">
        <label htmlFor="plan-trial">Trial days</label>
        <NumberInput id="plan-trial" value={trialDays} onChange={setTrialDays} min={0} />
      </div>
      <label className="admin-checkbox">
        <input
          type="checkbox"
          checked={isPublic}
          onChange={(event) => setIsPublic(event.target.checked)}
        />
        Listed publicly
      </label>
      {error && (
        <p className="admin-inline-error" role="alert">
          {error}
        </p>
      )}
    </GuardedActionDialog>
  );
}

// --------------------------------------------------------------------------
// Subscriptions
// --------------------------------------------------------------------------

/** The subscriptions list. */
export function AdminSubscriptions() {
  const [status, setStatus] = useState("");
  const { data, error, loading, reload } = useAdminQuery<SubscriptionOut[]>(
    `/billing/subscriptions${status ? `?status=${status}` : ""}`,
  );
  const subscriptions = data ?? [];

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">BILLING</p>
          <h1>Subscriptions</h1>
          <p className="muted">{loading ? "Loading…" : `${subscriptions.length} shown`}</p>
        </div>
        <div className="admin-filters">
          <label htmlFor="subscription-status" className="sr-only">
            Filter by status
          </label>
          <select
            id="subscription-status"
            value={status}
            onChange={(event) => setStatus(event.target.value)}
          >
            <option value="">All statuses</option>
            <option value="active">Active</option>
            <option value="trialing">Trialing</option>
            <option value="past_due">Past due</option>
            <option value="paused">Paused</option>
            <option value="canceled">Canceled</option>
            <option value="expired">Expired</option>
          </select>
        </div>
      </header>

      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={6} />
        </AdminCard>
      ) : (
        <AdminCard>
          <AdminTable
            caption="Subscriptions"
            empty="No subscriptions match this filter."
            columns={[
              { key: "plan", label: "Plan" },
              { key: "status", label: "Status", width: "120px" },
              { key: "mrr", label: "MRR", width: "140px", align: "right" },
              { key: "period", label: "Period ends", width: "130px" },
              { key: "flags", label: "Notes" },
            ]}
            rows={subscriptions.map((subscription) => ({
              plan: (
                <>
                  <Link
                    href={`/admin/billing/subscriptions/${subscription.id}`}
                    className="admin-inline-link admin-strong-link"
                  >
                    {subscription.plan_name ?? subscription.plan_code ?? "—"}
                  </Link>
                  <br />
                  <small className="admin-subtext">{subscription.business_id}</small>
                </>
              ),
              status: <StatusBadge status={subscription.status} />,
              mrr: formatMinor(subscription.mrr_minor, subscription.currency),
              period: formatDate(subscription.period_end),
              flags: (
                <span className="admin-tag-row">
                  {subscription.cancel_at_period_end && <Tag>cancels at period end</Tag>}
                  {subscription.pending_plan_code && <Tag>→ {subscription.pending_plan_code}</Tag>}
                  {subscription.coupon_code && <Tag>{subscription.coupon_code}</Tag>}
                  {subscription.comp_amount_minor > 0 && <Tag>credited</Tag>}
                </span>
              ),
            }))}
            rowKey={(row, index) => subscriptions[index]?.id ?? String(index)}
          />
        </AdminCard>
      )}
    </section>
  );
}

/** One subscription, with its state history and every transition. */
export function AdminSubscriptionDetail({ subscriptionId }: { subscriptionId: string }) {
  const { can } = useAdminSession();
  const { data, error, loading, reload } = useAdminQuery<SubscriptionDetail>(
    `/billing/subscriptions/${subscriptionId}`,
  );
  const [action, setAction] = useState<
    "change-plan" | "cancel" | "pause" | "resume" | "reactivate" | "extend-trial" | "coupon" | "comp" | null
  >(null);
  const { data: plans } = useAdminQuery<PlanOut[]>("/billing/plans");

  if (error) {
    return (
      <section className="admin-screen">
        <AdminError message={error} onRetry={reload} />
      </section>
    );
  }
  if (loading && !data) {
    return (
      <section className="admin-screen">
        <AdminCard title="Loading">
          <AdminSkeleton rows={6} />
        </AdminCard>
      </section>
    );
  }
  if (!data) return null;

  const canManage = can(Permission.billingSubscriptionManage);

  return (
    <section className="admin-screen">
      <Link href="/admin/billing/subscriptions" className="admin-back-link">
        All subscriptions
      </Link>

      <header className="screen-heading">
        <div>
          <p className="eyebrow">SUBSCRIPTION</p>
          <h1>{data.plan_name ?? data.plan_code ?? "Subscription"}</h1>
          <p className="muted">
            <StatusBadge status={data.status} /> · {data.business_id}
          </p>
        </div>
        {canManage && (
          <div className="admin-heading-actions">
            <button
              type="button"
              className="secondary-action admin-button"
              onClick={() => setAction("change-plan")}
            >
              Change plan
            </button>
            {data.status === "paused" ? (
              <button
                type="button"
                className="secondary-action admin-button"
                onClick={() => setAction("resume")}
              >
                Resume
              </button>
            ) : (
              <button
                type="button"
                className="secondary-action admin-button"
                onClick={() => setAction("pause")}
              >
                Pause
              </button>
            )}
            {data.status === "canceled" ? (
              <button
                type="button"
                className="secondary-action admin-button"
                onClick={() => setAction("reactivate")}
              >
                Reactivate
              </button>
            ) : (
              <button
                type="button"
                className="admin-button admin-danger-button"
                onClick={() => setAction("cancel")}
              >
                Cancel
              </button>
            )}
          </div>
        )}
      </header>

      <div className="admin-two-column">
        <AdminCard title="Subscription">
          <dl className="detail-list">
            <div>
              <dt>Plan</dt>
              <dd>
                {data.plan_name ?? "—"} {data.plan_code && `(${data.plan_code})`}
              </dd>
            </div>
            <div>
              <dt>Status</dt>
              <dd>
                <StatusBadge status={data.status} />
              </dd>
            </div>
            <div>
              <dt>MRR</dt>
              <dd>{formatMinor(data.mrr_minor, data.currency)}</dd>
            </div>
            <div>
              <dt>Current period</dt>
              <dd>
                {formatDate(data.period_start)} – {formatDate(data.period_end)}
              </dd>
            </div>
            <div>
              <dt>Trial ends</dt>
              <dd>{formatDate(data.trial_end)}</dd>
            </div>
            <div>
              <dt>Cancels at period end</dt>
              <dd>{data.cancel_at_period_end ? "Yes" : "No"}</dd>
            </div>
            <div>
              <dt>Discount</dt>
              <dd>
                {data.discount_percent}%{data.coupon_code ? ` · ${data.coupon_code}` : ""}
              </dd>
            </div>
            <div>
              <dt>Credit</dt>
              <dd>{formatMinor(data.comp_amount_minor, data.currency)}</dd>
            </div>
          </dl>

          {canManage && (
            <div className="admin-heading-actions admin-button-row">
              <button
                type="button"
                className="secondary-action admin-button"
                onClick={() => setAction("extend-trial")}
              >
                Extend trial
              </button>
              <button
                type="button"
                className="secondary-action admin-button"
                onClick={() => setAction("coupon")}
              >
                Apply coupon
              </button>
              <button
                type="button"
                className="secondary-action admin-button"
                onClick={() => setAction("comp")}
              >
                Grant credit
              </button>
            </div>
          )}
        </AdminCard>

        <div className="admin-stack">
          <AdminCard title="Invoices">
            <AdminTable
              caption="Invoices"
              empty="No invoices."
              columns={[
                { key: "number", label: "Number" },
                { key: "status", label: "Status", width: "100px" },
                { key: "total", label: "Total", width: "130px", align: "right" },
              ]}
              rows={data.invoices.map((invoice) => ({
                number: invoice.number,
                status: <StatusBadge status={invoice.status} />,
                total: formatMinor(invoice.total_minor, invoice.currency),
              }))}
              rowKey={(row, index) => data.invoices[index]?.id ?? String(index)}
            />
          </AdminCard>

          <AdminCard title="State history" description="Append-only. Nothing here is edited.">
            {data.events.length === 0 ? (
              <p className="admin-empty">No events yet.</p>
            ) : (
              <ol className="admin-timeline">
                {data.events.map((event) => (
                  <li key={event.id}>
                    <div className="admin-timeline-head">
                      <strong>{event.event_type.replace(/_/g, " ")}</strong>
                      <small>{formatDate(event.created_at)}</small>
                    </div>
                    {event.from_status && event.to_status && (
                      <p className="admin-subtext">
                        {event.from_status} → {event.to_status}
                      </p>
                    )}
                    {event.reason && <p className="admin-subtext">{event.reason}</p>}
                  </li>
                ))}
              </ol>
            )}
          </AdminCard>
        </div>
      </div>

      {action === "change-plan" && (
        <ChangePlanDialog
          subscription={data}
          plans={plans ?? []}
          onClose={() => setAction(null)}
          onDone={reload}
        />
      )}
      {action === "cancel" && (
        <SimpleTransitionDialog
          title="Cancel this subscription"
          description="The tenant loses access at the end of the paid period."
          confirmLabel="Cancel subscription"
          path={`/billing/subscriptions/${data.id}/cancel`}
          onClose={() => setAction(null)}
          onDone={reload}
        />
      )}
      {action === "pause" && (
        <SimpleTransitionDialog
          title="Pause this subscription"
          description="Billing stops and the tenant loses access until it resumes."
          confirmLabel="Pause subscription"
          path={`/billing/subscriptions/${data.id}/pause`}
          onClose={() => setAction(null)}
          onDone={reload}
        />
      )}
      {action === "resume" && (
        <SimpleTransitionDialog
          title="Resume this subscription"
          description="Billing starts again and the tenant regains access."
          confirmLabel="Resume"
          path={`/billing/subscriptions/${data.id}/resume`}
          onClose={() => setAction(null)}
          onDone={reload}
        />
      )}
      {action === "reactivate" && (
        <SimpleTransitionDialog
          title="Reactivate this subscription"
          description="The tenant comes back on the same plan."
          confirmLabel="Reactivate"
          path={`/billing/subscriptions/${data.id}/reactivate`}
          onClose={() => setAction(null)}
          onDone={reload}
        />
      )}
      {action === "extend-trial" && (
        <ExtendTrialDialog subscription={data} onClose={() => setAction(null)} onDone={reload} />
      )}
      {action === "coupon" && (
        <CouponDialog subscription={data} onClose={() => setAction(null)} onDone={reload} />
      )}
      {action === "comp" && (
        <CompDialog subscription={data} onClose={() => setAction(null)} onDone={reload} />
      )}
    </section>
  );
}

/** A transition that needs no extra fields. */
function SimpleTransitionDialog({
  title,
  description,
  confirmLabel,
  path,
  onClose,
  onDone,
}: {
  title: string;
  description: string;
  confirmLabel: string;
  path: string;
  onClose: () => void;
  onDone: () => void;
}) {
  return (
    <GuardedActionDialog
      title={title}
      description={description}
      permission={Permission.billingSubscriptionManage}
      confirmLabel={confirmLabel}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        await adminPost(path, { reason }, { reason });
        onClose();
        onDone();
      }}
    />
  );
}

/** The change-plan dialog, with the proration the API returns. */
function ChangePlanDialog({
  subscription,
  plans,
  onClose,
  onDone,
}: {
  subscription: SubscriptionDetail;
  plans: PlanOut[];
  onClose: () => void;
  onDone: () => void;
}) {
  const [planId, setPlanId] = useState("");
  const [atPeriodEnd, setAtPeriodEnd] = useState(false);
  const [proration, setProration] = useState<Record<string, number> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function preview() {
    if (!planId) return;
    setBusy(true);
    setError(null);
    try {
      const result = await adminGet<Record<string, number>>(
        `/billing/subscriptions/${subscription.id}/change-plan?plan_id=${planId}&at_period_end=${atPeriodEnd}&preview=true`,
      );
      setProration(result);
    } catch {
      // The preview is optional; the real call returns the proration anyway.
      setProration(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <GuardedActionDialog
      title="Change plan"
      description="An immediate change credits the unused part of the old plan and charges the remainder of the new one."
      permission={Permission.billingSubscriptionManage}
      confirmLabel="Change plan"
      destructive={false}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        if (!planId) {
          setError("Choose a plan.");
          setBusy(false);
          return;
        }
        setBusy(true);
        setError(null);
        try {
          await adminPost(
            `/billing/subscriptions/${subscription.id}/change-plan`,
            { plan_id: planId, at_period_end: atPeriodEnd },
            { reason },
          );
          onClose();
          onDone();
        } catch (reason2) {
          setError(reason2 instanceof Error ? reason2.message : "The plan could not be changed.");
          setBusy(false);
        }
      }}
    >
      <div className="admin-field">
        <label htmlFor="change-plan">New plan</label>
        <select id="change-plan" value={planId} onChange={(event) => setPlanId(event.target.value)}>
          <option value="">Choose a plan…</option>
          {plans
            .filter((plan) => plan.id !== subscription.plan_id)
            .map((plan) => (
              <option key={plan.id} value={plan.id}>
                {plan.name} — {formatMinor(plan.price_minor, plan.currency)} / {plan.interval}
              </option>
            ))}
        </select>
      </div>
      <label className="admin-checkbox">
        <input
          type="checkbox"
          checked={atPeriodEnd}
          onChange={(event) => setAtPeriodEnd(event.target.checked)}
        />
        Apply at the end of the current period
      </label>
      {!atPeriodEnd && (
        <button
          type="button"
          className="secondary-action admin-button"
          onClick={preview}
          disabled={!planId || busy}
        >
          {busy ? "Calculating…" : "Preview proration"}
        </button>
      )}
      {proration && (
        <dl className="detail-list">
          <div>
            <dt>Charge</dt>
            <dd>{formatMinor(proration.charge_minor, subscription.currency)}</dd>
          </div>
          <div>
            <dt>Credit</dt>
            <dd>{formatMinor(proration.credit_minor, subscription.currency)}</dd>
          </div>
          <div>
            <dt>Net due now</dt>
            <dd>{formatMinor(proration.net_minor, subscription.currency)}</dd>
          </div>
        </dl>
      )}
      {error && (
        <p className="admin-inline-error" role="alert">
          {error}
        </p>
      )}
    </GuardedActionDialog>
  );
}

/** The extend-trial dialog. */
function ExtendTrialDialog({
  subscription,
  onClose,
  onDone,
}: {
  subscription: SubscriptionDetail;
  onClose: () => void;
  onDone: () => void;
}) {
  const [days, setDays] = useState("14");
  return (
    <GuardedActionDialog
      title="Extend the trial"
      description="The trial end date moves further out."
      permission={Permission.billingSubscriptionManage}
      confirmLabel="Extend trial"
      destructive={false}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        await adminPost(
          `/billing/subscriptions/${subscription.id}/extend-trial`,
          { days: Number(days) || 14 },
          { reason },
        );
        onClose();
        onDone();
      }}
    >
      <div className="admin-field">
        <label htmlFor="extend-trial-days">Extra days</label>
        <NumberInput id="extend-trial-days" value={days} onChange={setDays} min={1} />
      </div>
    </GuardedActionDialog>
  );
}

/** The apply-coupon dialog. */
function CouponDialog({
  subscription,
  onClose,
  onDone,
}: {
  subscription: SubscriptionDetail;
  onClose: () => void;
  onDone: () => void;
}) {
  const [code, setCode] = useState("");
  return (
    <GuardedActionDialog
      title="Apply a coupon"
      permission={Permission.billingCouponManage}
      confirmLabel="Apply coupon"
      destructive={false}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        await adminPost(
          `/billing/subscriptions/${subscription.id}/coupon`,
          { coupon_code: code.trim() },
          { reason },
        );
        onClose();
        onDone();
      }}
    >
      <div className="admin-field">
        <label htmlFor="coupon-code">Coupon code</label>
        <TextInput id="coupon-code" value={code} onChange={setCode} required />
      </div>
    </GuardedActionDialog>
  );
}

/** The grant-credit dialog. */
function CompDialog({
  subscription,
  onClose,
  onDone,
}: {
  subscription: SubscriptionDetail;
  onClose: () => void;
  onDone: () => void;
}) {
  const [amountMinor, setAmountMinor] = useState("0");
  return (
    <GuardedActionDialog
      title="Grant account credit"
      description="The credit reduces the next invoice."
      permission={Permission.billingSubscriptionManage}
      confirmLabel="Grant credit"
      destructive={false}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        await adminPost(
          `/billing/subscriptions/${subscription.id}/comp`,
          { amount_minor: Number(amountMinor) || 0 },
          { reason },
        );
        onClose();
        onDone();
      }}
    >
      <div className="admin-field">
        <label htmlFor="comp-amount">Amount in minor units</label>
        <NumberInput id="comp-amount" value={amountMinor} onChange={setAmountMinor} min={0} />
        <small className="admin-field-hint">
          100000 is 1,000.00 BDT.
        </small>
      </div>
    </GuardedActionDialog>
  );
}

// --------------------------------------------------------------------------
// Invoices and payments
// --------------------------------------------------------------------------

/** The invoices and payments screen. */
export function AdminInvoices() {
  const { can } = useAdminSession();
  const [tab, setTab] = useState<"invoices" | "payments">("invoices");
  const { data: invoices, error, loading, reload } = useAdminQuery<InvoiceOut[]>(
    "/billing/invoices",
  );
  const { data: payments } = useAdminQuery<PaymentOut[]>("/billing/payments");
  const [marking, setMarking] = useState<InvoiceOut | null>(null);
  const [refunding, setRefunding] = useState<PaymentOut | null>(null);

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">BILLING</p>
          <h1>Invoices & payments</h1>
          <p className="muted">Amounts are in minor units.</p>
        </div>
      </header>

      <div className="admin-tabs" role="tablist" aria-label="Invoices and payments">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "invoices"}
          className={tab === "invoices" ? "is-active" : undefined}
          onClick={() => setTab("invoices")}
        >
          Invoices
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "payments"}
          className={tab === "payments" ? "is-active" : undefined}
          onClick={() => setTab("payments")}
        >
          Payments
        </button>
      </div>

      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !invoices ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={6} />
        </AdminCard>
      ) : tab === "invoices" ? (
        <AdminCard>
          <AdminTable
            caption="Invoices"
            empty="No invoices."
            columns={[
              { key: "number", label: "Number" },
              { key: "tenant", label: "Tenant" },
              { key: "status", label: "Status", width: "110px" },
              { key: "total", label: "Total", width: "140px", align: "right" },
              { key: "due", label: "Due", width: "120px" },
              { key: "actions", label: "", width: "130px" },
            ]}
            rows={(invoices ?? []).map((invoice) => ({
              number: invoice.number,
              tenant: (
                <Link
                  href={`/admin/businesses/${invoice.business_id}`}
                  className="admin-inline-link"
                >
                  {invoice.business_id}
                </Link>
              ),
              status: <StatusBadge status={invoice.status} />,
              total: formatMinor(invoice.total_minor, invoice.currency),
              due: formatDate(invoice.due_at),
              actions: can(Permission.billingInvoiceManage) &&
                invoice.status === "open" ? (
                <button
                  type="button"
                  className="admin-link-button"
                  onClick={() => setMarking(invoice)}
                >
                  Mark paid
                </button>
              ) : null,
            }))}
            rowKey={(row, index) => invoices?.[index]?.id ?? String(index)}
          />
        </AdminCard>
      ) : (
        <AdminCard>
          <AdminTable
            caption="Payments"
            empty="No payments."
            columns={[
              { key: "provider", label: "Provider", width: "120px" },
              { key: "event", label: "Event id" },
              { key: "status", label: "Status", width: "120px" },
              { key: "amount", label: "Amount", width: "140px", align: "right" },
              { key: "refunded", label: "Refunded", width: "130px", align: "right" },
              { key: "actions", label: "", width: "110px" },
            ]}
            rows={(payments ?? []).map((payment) => ({
              provider: payment.provider,
              event: <code>{payment.provider_event_id}</code>,
              status: <StatusBadge status={payment.status} />,
              amount: formatMinor(payment.amount_minor, payment.currency),
              refunded: formatMinor(payment.refunded_minor, payment.currency),
              actions:
                can(Permission.billingRefund) &&
                payment.status === "succeeded" &&
                payment.refunded_minor < payment.amount_minor ? (
                  <button
                    type="button"
                    className="admin-link-button"
                    onClick={() => setRefunding(payment)}
                  >
                    Refund
                  </button>
                ) : null,
            }))}
            rowKey={(row, index) => payments?.[index]?.id ?? String(index)}
          />
        </AdminCard>
      )}

      {marking && (
        <MarkPaidDialog invoice={marking} onClose={() => setMarking(null)} onDone={reload} />
      )}
      {refunding && (
        <RefundDialog payment={refunding} onClose={() => setRefunding(null)} onDone={reload} />
      )}
    </section>
  );
}

/** The mark-as-paid dialog. A manual payment is a book-keeping entry. */
function MarkPaidDialog({
  invoice,
  onClose,
  onDone,
}: {
  invoice: InvoiceOut;
  onClose: () => void;
  onDone: () => void;
}) {
  const [reference, setReference] = useState("");
  return (
    <GuardedActionDialog
      title="Mark this invoice as paid"
      description="Records a payment received out of band — a bank transfer or a cash payment."
      permission={Permission.billingInvoiceManage}
      confirmLabel="Mark as paid"
      destructive={false}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        await adminPost(
          `/billing/invoices/${invoice.id}/mark-paid`,
          { provider: "manual", reference: reference.trim() || null },
          { reason },
        );
        onClose();
        onDone();
      }}
    >
      <div className="admin-field">
        <label htmlFor="mark-paid-reference">Reference</label>
        <TextInput
          id="mark-paid-reference"
          value={reference}
          onChange={setReference}
          placeholder="e.g. bank transfer TRX-4821"
        />
      </div>
    </GuardedActionDialog>
  );
}

/** The refund dialog. A refund needs a fresh proof of identity. */
function RefundDialog({
  payment,
  onClose,
  onDone,
}: {
  payment: PaymentOut;
  onClose: () => void;
  onDone: () => void;
}) {
  const [amountMinor, setAmountMinor] = useState(String(payment.amount_minor - payment.refunded_minor));
  return (
    <GuardedActionDialog
      title="Refund this payment"
      description="The refund is recorded against the payment and shows in the revenue report."
      permission={Permission.billingRefund}
      confirmLabel="Refund"
      onClose={onClose}
      onConfirm={async ({ reason, reauthToken }) => {
        await adminPost(
          `/billing/payments/${payment.id}/refund`,
          { amount_minor: Number(amountMinor) || undefined, reason },
          { reason, ...(reauthToken ? { reauthToken } : {}) },
        );
        onClose();
        onDone();
      }}
    >
      <div className="admin-field">
        <label htmlFor="refund-amount">Amount in minor units</label>
        <NumberInput
          id="refund-amount"
          value={amountMinor}
          onChange={setAmountMinor}
          min={1}
        />
        <small className="admin-field-hint">
          {formatMinor(payment.amount_minor - payment.refunded_minor, payment.currency)} is
          refundable. {formatMinor(payment.refunded_minor, payment.currency)} has already been
          refunded.
        </small>
      </div>
    </GuardedActionDialog>
  );
}

// --------------------------------------------------------------------------
// Coupons
// --------------------------------------------------------------------------

/** The coupons screen. */
export function AdminCoupons() {
  const { can } = useAdminSession();
  const { data, error, loading, reload } = useAdminQuery<CouponOut[]>("/billing/coupons");
  const [creating, setCreating] = useState(false);
  const coupons = data ?? [];

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">BILLING</p>
          <h1>Coupons</h1>
          <p className="muted">
            {loading ? "Loading…" : `${coupons.length} coupons`}
          </p>
        </div>
        {can(Permission.billingCouponManage) && (
          <button
            type="button"
            className="primary-action admin-button"
            onClick={() => setCreating(true)}
          >
            <Plus size={16} aria-hidden="true" />
            New coupon
          </button>
        )}
      </header>

      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={5} />
        </AdminCard>
      ) : (
        <AdminCard>
          <AdminTable
            caption="Coupons"
            empty="No coupons."
            columns={[
              { key: "code", label: "Code" },
              { key: "value", label: "Value" },
              { key: "redemptions", label: "Redemptions", width: "140px", align: "right" },
              { key: "expires", label: "Expires", width: "130px" },
              { key: "status", label: "Status", width: "110px" },
            ]}
            rows={coupons.map((coupon) => ({
              code: (
                <>
                  <strong>{coupon.code}</strong>
                  {coupon.description && (
                    <>
                      <br />
                      <small className="admin-subtext">{coupon.description}</small>
                    </>
                  )}
                </>
              ),
              value:
                coupon.percent > 0
                  ? `${coupon.percent}%`
                  : formatMinor(coupon.amount_minor, "BDT"),
              redemptions: coupon.max_redemptions
                ? `${coupon.redemption_count} / ${coupon.max_redemptions}`
                : coupon.redemption_count,
              expires: formatDate(coupon.expires_at),
              status: <StatusBadge status={coupon.status} />,
            }))}
            rowKey={(row, index) => coupons[index]?.id ?? String(index)}
          />
        </AdminCard>
      )}

      {creating && (
        <CouponCreateDialog
          onClose={() => setCreating(false)}
          onCreated={() => {
            setCreating(false);
            reload();
          }}
        />
      )}
    </section>
  );
}

/** The new-coupon dialog. */
function CouponCreateDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: () => void;
}) {
  const [code, setCode] = useState("");
  const [description, setDescription] = useState("");
  const [percent, setPercent] = useState("0");
  const [amountMinor, setAmountMinor] = useState("0");
  const [maxRedemptions, setMaxRedemptions] = useState("");

  return (
    <GuardedActionDialog
      title="New coupon"
      permission={Permission.billingCouponManage}
      confirmLabel="Create coupon"
      destructive={false}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        await adminPost(
          "/billing/coupons",
          {
            code: code.trim(),
            description: description.trim() || null,
            percent: Number(percent) || 0,
            amount_minor: Number(amountMinor) || 0,
            max_redemptions: maxRedemptions ? Number(maxRedemptions) : null,
          },
          { reason },
        );
        onCreated();
      }}
    >
      <div className="admin-field">
        <label htmlFor="new-coupon-code">Code</label>
        <TextInput id="new-coupon-code" value={code} onChange={setCode} required />
      </div>
      <div className="admin-field">
        <label htmlFor="new-coupon-description">Description</label>
        <TextInput id="new-coupon-description" value={description} onChange={setDescription} />
      </div>
      <div className="admin-field-row">
        <div className="admin-field">
          <label htmlFor="new-coupon-percent">Percent off</label>
          <NumberInput id="new-coupon-percent" value={percent} onChange={setPercent} min={0} />
        </div>
        <div className="admin-field">
          <label htmlFor="new-coupon-amount">Amount off (minor units)</label>
          <NumberInput id="new-coupon-amount" value={amountMinor} onChange={setAmountMinor} min={0} />
        </div>
      </div>
      <div className="admin-field">
        <label htmlFor="new-coupon-max">Maximum redemptions</label>
        <NumberInput
          id="new-coupon-max"
          value={maxRedemptions}
          onChange={setMaxRedemptions}
          min={1}
        />
        <small className="admin-field-hint">Leave blank for no limit.</small>
      </div>
    </GuardedActionDialog>
  );
}

/** A select for the subscription status, reused by the reports screen. */
export function StatusSelect({
  id,
  value,
  onChange,
  options,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  options: Array<{ value: string; label: string }>;
}) {
  return (
    <Select id={id} value={value} onChange={onChange} options={options} label="Status" />
  );
}
