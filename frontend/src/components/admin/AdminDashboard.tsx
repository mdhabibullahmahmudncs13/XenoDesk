"use client";

import Link from "next/link";
import { useCallback, useMemo, useState } from "react";
import { adminGet } from "../../lib/admin/api";
import { compactNumber, formatMinor, formatMinorCompact, formatRelative } from "../../lib/admin/format";
import { useAdminQuery } from "../../lib/admin/hooks";
import { useAdminSession } from "../../lib/admin/session";
import type { DashboardSummary, MrrReport } from "../../lib/admin/types";
import { AdminCard, AdminError, AdminSkeleton, SeverityBadge, StatusBadge } from "./Primitives";

/**
 * The platform dashboard.
 *
 * **One question: what needs attention?** Not what is impressive — what is
 * broken, what is about to break, and what is waiting for a decision. Every
 * item on this screen is actionable, so the attention list is the screen and
 * the numbers are the context around it.
 *
 * **The charts are drawn as inline SVG** rather than with Chart.js. A sparkline
 * over twelve monthly points does not need a charting library's weight, and
 * the portal should not pull the customer app's bundle in to render a line.
 */
export function AdminDashboard() {
  const { can } = useAdminSession();
  const { data, error, loading, reload } = useAdminQuery<DashboardSummary>("/dashboard");
  const { data: mrr } = useAdminQuery<MrrReport>(
    can("reports.view") ? "/dashboard/reports/mrr" : null,
  );

  const [severityFilter, setSeverityFilter] = useState<"all" | "critical" | "warning">("all");

  const attention = useMemo(() => {
    const items = data?.attention ?? [];
    if (severityFilter === "all") return items;
    return items.filter((item) => item.severity === severityFilter);
  }, [data, severityFilter]);

  const criticalCount = (data?.attention ?? []).filter((i) => i.severity === "critical").length;
  const warningCount = (data?.attention ?? []).filter((i) => i.severity === "warning").length;

  if (error) return <AdminError message={error} onRetry={reload} />;

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">PLATFORM OVERVIEW</p>
          <h1>Dashboard</h1>
          <p className="muted">
            {data ? `Generated ${formatRelative(data.generated_at)}` : "Loading platform state…"}
          </p>
        </div>
        {data && !data.cross_tenant_reads_available && (
          <span className="admin-badge admin-badge--warn" role="status">
            Cross-tenant reads unavailable
          </span>
        )}
      </header>

      {loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={6} />
        </AdminCard>
      ) : data ? (
        <>
          <div className="admin-kpi-grid">
            <Kpi
              label="MRR"
              value={formatMinorCompact(data.revenue.mrr_minor, data.currency)}
              sub={`${data.revenue.paying_subscriptions} paying subscriptions`}
              href="/admin/reports"
            />
            <Kpi
              label="ARR"
              value={formatMinorCompact(data.revenue.arr_minor, data.currency)}
              sub="MRR × 12"
              href="/admin/reports"
            />
            <Kpi
              label="ARPU"
              value={formatMinor(data.revenue.arpu_minor, data.currency)}
              sub="per paying subscription"
            />
            <Kpi
              label="Tenants"
              value={compactNumber(data.tenants.total)}
              sub={`${data.tenants.created_this_month} added this month`}
              href="/admin/businesses"
            />
          </div>

          {mrr && <MrrSparkline series={mrr.series} />}

          <div className="admin-dashboard-columns">
            <AdminCard
              title="Needs attention"
              description="Sorted by severity, then by how long ago it happened."
              actions={
                <div className="admin-segmented" role="group" aria-label="Filter by severity">
                  {(
                    [
                      ["all", `All ${data.attention.length}`],
                      ["critical", `Critical ${criticalCount}`],
                      ["warning", `Warning ${warningCount}`],
                    ] as const
                  ).map(([value, label]) => (
                    <button
                      key={value}
                      type="button"
                      className={severityFilter === value ? "is-active" : undefined}
                      aria-pressed={severityFilter === value}
                      onClick={() => setSeverityFilter(value)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              }
            >
              {attention.length === 0 ? (
                <p className="admin-empty">
                  Nothing needs attention. Every tenant is inside its limits and every
                  invoice is on time.
                </p>
              ) : (
                <ul className="admin-attention-list">
                  {attention.map((item, index) => (
                    <li key={`${item.kind}-${index}`}>
                      <SeverityBadge severity={item.severity} />
                      <div className="admin-attention-body">
                        <p>{item.detail}</p>
                        <span className="admin-attention-meta">
                          {item.kind.replace(/_/g, " ")} · {formatRelative(item.occurred_at)}
                          {item.business_id && (
                            <>
                              {" · "}
                              <Link
                                href={`/admin/businesses/${item.business_id}`}
                                className="admin-inline-link"
                              >
                                Open tenant
                              </Link>
                            </>
                          )}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </AdminCard>

            <div className="admin-stack">
              <AdminCard title="Tenants by status">
                <ul className="admin-count-list">
                  <CountRow
                    label="Active"
                    value={data.tenants.active}
                    href="/admin/businesses?status=active"
                  />
                  <CountRow label="Trial" value={data.tenants.trial} href="/admin/businesses?status=trial" />
                  <CountRow
                    label="Suspended"
                    value={data.tenants.suspended}
                    href="/admin/businesses?status=suspended"
                  />
                  <CountRow
                    label="Churned"
                    value={data.tenants.churned}
                    href="/admin/businesses?status=churned"
                  />
                </ul>
              </AdminCard>

              <AdminCard title="Subscriptions by status">
                <ul className="admin-count-list">
                  <CountRow label="Active" value={data.subscriptions.active} />
                  <CountRow label="Trialing" value={data.subscriptions.trialing} />
                  <CountRow label="Past due" value={data.subscriptions.past_due} />
                  <CountRow label="Paused" value={data.subscriptions.paused} />
                  <CountRow label="Canceled" value={data.subscriptions.canceled} />
                </ul>
              </AdminCard>
            </div>
          </div>
        </>
      ) : null}
    </section>
  );
}

function Kpi({
  label,
  value,
  sub,
  href,
}: {
  label: string;
  value: string;
  sub?: string;
  href?: string;
}) {
  const body = (
    <>
      <span className="stat-label">{label}</span>
      <span className="stat-value admin-kpi-value">{value}</span>
      {sub && <small className="stat-reason">{sub}</small>}
    </>
  );
  return href ? (
    <Link className="admin-kpi" href={href}>
      {body}
    </Link>
  ) : (
    <div className="admin-kpi">{body}</div>
  );
}

function CountRow({ label, value, href }: { label: string; value: number; href?: string }) {
  const content = (
    <>
      <span>{label}</span>
      <strong>{value}</strong>
    </>
  );
  return (
    <li>
      {href ? (
        <Link href={href} className="admin-count-row">
          {content}
        </Link>
      ) : (
        <span className="admin-count-row">{content}</span>
      )}
    </li>
  );
}

/**
 * The twelve-month MRR sparkline.
 *
 * **The area is drawn from the same numbers as the chart**, and the last
 * point is labelled with the current figure, because the line's job is to
 * show the direction and the label's job is to give the number.
 */
function MrrSparkline({ series }: { series: MrrReport["series"] }) {
  const { linePath, areaPath, points } = useMemo(() => {
    const values = series.map((point) => point.mrr_minor);
    const max = Math.max(...values, 1);
    const min = Math.min(...values, 0);
    const span = max - min || 1;
    const width = 600;
    const height = 140;
    const step = series.length > 1 ? width / (series.length - 1) : width;

    const coords = values.map((value, index) => ({
      x: index * step,
      y: height - ((value - min) / span) * (height - 20) - 10,
    }));

    const line = coords.map((c, index) => `${index === 0 ? "M" : "L"}${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
    const area = `${line} L${width},${height} L0,${height} Z`;
    return { linePath: line, areaPath: area, points: coords };
  }, [series]);

  if (series.length === 0) return null;
  const last = series[series.length - 1];

  return (
    <AdminCard
      title="Recurring revenue"
      description="Monthly, normalised so an annual plan contributes a twelfth."
      actions={
        <span className="admin-chart-value">{formatMinorCompact(last.mrr_minor)}</span>
      }
    >
      <svg
        className="admin-sparkline"
        viewBox="0 0 600 140"
        preserveAspectRatio="none"
        role="img"
        aria-label={`Recurring revenue over ${series.length} months, ending at ${formatMinor(last.mrr_minor)}.`}
      >
        <defs>
          <linearGradient id="admin-mrr-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--brand)" stopOpacity="0.32" />
            <stop offset="100%" stopColor="var(--brand)" stopOpacity="0" />
          </linearGradient>
        </defs>
        <path d={areaPath} fill="url(#admin-mrr-fill)" />
        <path d={linePath} fill="none" stroke="var(--brand)" strokeWidth="2.5" vectorEffect="non-scaling-stroke" />
        {points.map((point, index) => (
          <circle
            key={index}
            cx={point.x}
            cy={point.y}
            r={index === points.length - 1 ? 4 : 2}
            fill="var(--brand)"
          />
        ))}
      </svg>
      <div className="admin-sparkline-axis">
        <span>{series[0].month}</span>
        <span>{last.month}</span>
      </div>
    </AdminCard>
  );
}

/** A status pill used in the subscription column of a list. */
export { StatusBadge };
