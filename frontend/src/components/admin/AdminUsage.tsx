"use client";

import { useMemo, useState } from "react";
import { AlertTriangle, Plus } from "lucide-react";
import { adminDelete, adminPost } from "../../lib/admin/api";
import { formatDate, formatMinor, metricLabel } from "../../lib/admin/format";
import { useAdminQuery } from "../../lib/admin/hooks";
import { Permission } from "../../lib/admin/rbac";
import { useAdminSession } from "../../lib/admin/session";
import type { AiCostCapOut, LimitOverrideOut, UsageRow } from "../../lib/admin/types";
import { GuardedActionDialog } from "./GuardedAction";
import {
  AdminCard,
  AdminError,
  AdminSkeleton,
  AdminTable,
  NumberInput,
  StatusBadge,
  Tag,
  TextInput,
} from "./Primitives";

/**
 * The usage and limits screen.
 *
 * **80% is a warning, 100% is a block.** The two are shown as different
 * things because they are different things: a tenant at 80% will hit the
 * ceiling before anyone notices, and one at 100% is already blocked.
 *
 * **An override beats the plan.** The overrides list is on the same screen,
 * because an operator asking "why is this tenant over its limit" needs to
 * see whether someone raised the limit or the tenant outgrew it.
 */
export function AdminUsage() {
  const { can } = useAdminSession();
  const [threshold, setThreshold] = useState("0");
  const [metric, setMetric] = useState("");
  const [tab, setTab] = useState<"usage" | "overrides" | "caps">("usage");
  const [creatingOverride, setCreatingOverride] = useState(false);
  const [creatingCap, setCreatingCap] = useState(false);

  const usageQuery = useMemo(() => {
    const params = new URLSearchParams();
    if (metric) params.set("metric", metric);
    if (Number(threshold) > 0) params.set("at_least_percent", threshold);
    params.set("limit", "200");
    return params.toString();
  }, [metric, threshold]);

  const { data, error, loading, reload } = useAdminQuery<UsageRow[]>(`/usage?${usageQuery}`);
  const { data: overrides } = useAdminQuery<LimitOverrideOut[]>("/usage/overrides");
  const { data: caps } = useAdminQuery<AiCostCapOut[]>("/usage/ai-caps");

  const rows = data ?? [];

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">USAGE</p>
          <h1>Usage & limits</h1>
          <p className="muted">
            A tenant past 80% of a limit will hit the ceiling before anyone notices.
          </p>
        </div>
        <div className="admin-heading-actions">
          {can(Permission.limitOverride) && (
            <>
              <button
                type="button"
                className="secondary-action admin-button"
                onClick={() => setCreatingCap(true)}
              >
                <Plus size={16} aria-hidden="true" />
                AI cost cap
              </button>
              <button
                type="button"
                className="primary-action admin-button"
                onClick={() => setCreatingOverride(true)}
              >
                <Plus size={16} aria-hidden="true" />
                Limit override
              </button>
            </>
          )}
        </div>
      </header>

      <div className="admin-tabs" role="tablist" aria-label="Usage sections">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "usage"}
          className={tab === "usage" ? "is-active" : undefined}
          onClick={() => setTab("usage")}
        >
          Usage
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "overrides"}
          className={tab === "overrides" ? "is-active" : undefined}
          onClick={() => setTab("overrides")}
        >
          Overrides ({(overrides ?? []).length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "caps"}
          className={tab === "caps" ? "is-active" : undefined}
          onClick={() => setTab("caps")}
        >
          AI cost caps ({(caps ?? []).length})
        </button>
      </div>

      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : tab === "usage" ? (
        <>
          <div className="admin-toolbar">
            <div className="admin-filters">
              <label htmlFor="usage-threshold" className="sr-only">
                Minimum percentage used
              </label>
              <select
                id="usage-threshold"
                value={threshold}
                onChange={(event) => setThreshold(event.target.value)}
              >
                <option value="0">All tenants</option>
                <option value="80">At least 80% — approaching</option>
                <option value="100">At least 100% — exhausted</option>
              </select>
              <label htmlFor="usage-metric" className="sr-only">
                Filter by metric
              </label>
              <select id="usage-metric" value={metric} onChange={(event) => setMetric(event.target.value)}>
                <option value="">All metrics</option>
                <option value="messages">Messages</option>
                <option value="ai_tokens">AI tokens</option>
                <option value="ai_cost">AI cost</option>
                <option value="customers">Customers</option>
                <option value="products">Products</option>
              </select>
            </div>
          </div>

          {loading && !data ? (
            <AdminCard title="Loading">
              <AdminSkeleton rows={6} />
            </AdminCard>
          ) : (
            <AdminCard>
              <AdminTable
                caption="Usage"
                empty="No usage matches this filter."
                columns={[
                  { key: "tenant", label: "Tenant" },
                  { key: "metric", label: "Metric", width: "140px" },
                  { key: "used", label: "Used", width: "110px", align: "right" },
                  { key: "limit", label: "Limit", width: "110px", align: "right" },
                  { key: "percent", label: "Percent", width: "110px", align: "right" },
                  { key: "state", label: "State", width: "120px" },
                ]}
                rows={rows.map((row) => ({
                  tenant: row.business_name ?? row.business_id,
                  metric: metricLabel(row.metric),
                  used: row.used.toLocaleString("en-GB"),
                  limit:
                    row.limit_value === null
                      ? "Unlimited"
                      : row.limit_value === -1
                        ? "Unlimited"
                        : row.limit_value.toLocaleString("en-GB"),
                  percent:
                    row.percent_used === null ? "—" : `${row.percent_used.toFixed(0)}%`,
                  state: <StatusBadge status={row.state} />,
                }))}
                rowKey={(row, index) => `${rows[index]?.business_id}-${rows[index]?.metric}-${index}`}
              />
            </AdminCard>
          )}
        </>
      ) : tab === "overrides" ? (
        <AdminCard title="Limit overrides" description="An override beats the plan.">
          <AdminTable
            caption="Limit overrides"
            empty="No overrides."
            columns={[
              { key: "tenant", label: "Tenant" },
              { key: "metric", label: "Metric", width: "140px" },
              { key: "limit", label: "Limit", width: "110px", align: "right" },
              { key: "reason", label: "Reason" },
              { key: "expires", label: "Expires", width: "120px" },
              { key: "actions", label: "", width: "90px" },
            ]}
            rows={(overrides ?? []).map((override) => ({
              tenant: override.business_name ?? override.business_id,
              metric: metricLabel(override.metric),
              limit:
                override.limit_value === -1
                  ? "Unlimited"
                  : override.limit_value.toLocaleString("en-GB"),
              reason: override.reason,
              expires: formatDate(override.expires_at),
              actions: can(Permission.limitOverride) ? (
                <button
                  type="button"
                  className="admin-link-button admin-link-button--danger"
                  onClick={() => void removeOverride(override, reload)}
                >
                  Remove
                </button>
              ) : null,
            }))}
            rowKey={(row, index) => overrides?.[index]?.id ?? String(index)}
          />
        </AdminCard>
      ) : (
        <AdminCard title="AI cost caps" description="A ceiling on what a tenant may spend on AI.">
          <AdminTable
            caption="AI cost caps"
            empty="No AI cost caps."
            columns={[
              { key: "tenant", label: "Tenant" },
              { key: "period", label: "Period", width: "120px" },
              { key: "cap", label: "Cap", width: "140px", align: "right" },
              { key: "spent", label: "Spent", width: "140px", align: "right" },
              { key: "reason", label: "Reason" },
            ]}
            rows={(caps ?? []).map((cap) => ({
              tenant: cap.business_name ?? cap.business_id,
              period: cap.period_key,
              cap: formatMinor(cap.cap_minor, "BDT"),
              spent: formatMinor(cap.spent_minor, "BDT"),
              reason: cap.reason ?? "—",
            }))}
            rowKey={(row, index) => caps?.[index]?.id ?? String(index)}
          />
        </AdminCard>
      )}

      {creatingOverride && (
        <OverrideDialog
          onClose={() => setCreatingOverride(false)}
          onCreated={() => {
            setCreatingOverride(false);
            reload();
          }}
        />
      )}
      {creatingCap && (
        <AiCapDialog
          onClose={() => setCreatingCap(false)}
          onCreated={() => {
            setCreatingCap(false);
            reload();
          }}
        />
      )}
    </section>
  );
}

/** Remove an override. The reason travels with the request. */
async function removeOverride(override: LimitOverrideOut, reload: () => void): Promise<void> {
  await adminDelete(`/usage/overrides/${override.id}`, {
    reason: "Limit override removed from the admin portal.",
  });
  reload();
}

/** The override dialog. A limit override always carries a reason. */
function OverrideDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: () => void;
}) {
  const [businessId, setBusinessId] = useState("");
  const [metric, setMetric] = useState("messages");
  const [limitValue, setLimitValue] = useState("1000");
  const { data: businesses } = useAdminQuery<Array<{ id: string; name: string }>>(
    "/businesses?limit=100",
  );

  return (
    <GuardedActionDialog
      title="Set a limit override"
      description="An override replaces the plan's limit for one tenant. -1 means unlimited."
      permission={Permission.limitOverride}
      confirmLabel="Set override"
      onClose={onClose}
      onConfirm={async ({ reason, reauthToken }) => {
        await adminPost(
          "/usage/overrides",
          {
            business_id: businessId,
            metric,
            limit_value: Number(limitValue),
            reason,
          },
          { reason, ...(reauthToken ? { reauthToken } : {}) },
        );
        onCreated();
      }}
    >
      <div className="admin-field">
        <label htmlFor="override-tenant">Tenant</label>
        <select
          id="override-tenant"
          value={businessId}
          onChange={(event) => setBusinessId(event.target.value)}
          required
        >
          <option value="">Choose a tenant…</option>
          {(businesses ?? []).map((business) => (
            <option key={business.id} value={business.id}>
              {business.name}
            </option>
          ))}
        </select>
      </div>
      <div className="admin-field">
        <label htmlFor="override-metric">Metric</label>
        <select id="override-metric" value={metric} onChange={(event) => setMetric(event.target.value)}>
          <option value="messages">Messages</option>
          <option value="ai_tokens">AI tokens</option>
          <option value="ai_cost">AI cost</option>
          <option value="customers">Customers</option>
          <option value="products">Products</option>
        </select>
      </div>
      <div className="admin-field">
        <label htmlFor="override-limit">Limit</label>
        <NumberInput id="override-limit" value={limitValue} onChange={setLimitValue} min={-1} />
        <small className="admin-field-hint">-1 means unlimited.</small>
      </div>
    </GuardedActionDialog>
  );
}

/** The AI cost cap dialog. */
function AiCapDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: () => void;
}) {
  const [businessId, setBusinessId] = useState("");
  const [capMinor, setCapMinor] = useState("100000");
  const { data: businesses } = useAdminQuery<Array<{ id: string; name: string }>>(
    "/businesses?limit=100",
  );

  return (
    <GuardedActionDialog
      title="Set an AI cost cap"
      description="The ceiling on what this tenant may spend on AI in a period."
      permission={Permission.limitOverride}
      confirmLabel="Set cap"
      onClose={onClose}
      onConfirm={async ({ reason, reauthToken }) => {
        await adminPost(
          "/usage/ai-caps",
          { business_id: businessId, cap_minor: Number(capMinor) || 0, reason },
          { reason, ...(reauthToken ? { reauthToken } : {}) },
        );
        onCreated();
      }}
    >
      <div className="admin-field">
        <label htmlFor="cap-tenant">Tenant</label>
        <select
          id="cap-tenant"
          value={businessId}
          onChange={(event) => setBusinessId(event.target.value)}
          required
        >
          <option value="">Choose a tenant…</option>
          {(businesses ?? []).map((business) => (
            <option key={business.id} value={business.id}>
              {business.name}
            </option>
          ))}
        </select>
      </div>
      <div className="admin-field">
        <label htmlFor="cap-amount">Cap in minor units</label>
        <NumberInput id="cap-amount" value={capMinor} onChange={setCapMinor} min={0} />
        <small className="admin-field-hint">100000 is 1,000.00 BDT.</small>
      </div>
    </GuardedActionDialog>
  );
}

/** A warning banner for a tenant with no room left. */
export function UsageWarning({ children }: { children: React.ReactNode }) {
  return (
    <p className="admin-callout admin-callout--warn">
      <AlertTriangle size={16} aria-hidden="true" />
      {children}
    </p>
  );
}

/** A tag for the source of a limit. */
export function LimitSourceTag({ source }: { source: string }) {
  return <Tag>{source}</Tag>;
}
