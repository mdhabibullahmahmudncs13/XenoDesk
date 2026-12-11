"use client";

import { useMemo, useState } from "react";
import { useAdminQuery } from "../../lib/admin/hooks";
import { formatDate, formatMinor, formatPercent } from "../../lib/admin/format";
import type { ChurnReport, MrrReport, RevenueReport, TenantReportRow } from "../../lib/admin/types";
import {
  AdminCard,
  AdminError,
  AdminSkeleton,
  AdminTable,
  StatusBadge,
} from "./Primitives";

/**
 * The reports screen.
 *
 * **Four reports, four different questions.** Recurring revenue is what
 * *should* be collected each month; collected revenue is what actually moved.
 * They are kept apart because a company with a healthy MRR and a broken
 * collection rate is a very different problem from a shrinking one.
 *
 * **Rates come with their counts.** A churn rate of 40% over five customers
 * and over five thousand are not the same number, so the count is always
 * shown next to the rate it came from.
 */
export function AdminReports() {
  const [months, setMonths] = useState("12");

  const window = useMemo(() => {
    const params = new URLSearchParams({ months });
    return params.toString();
  }, [months]);

  const mrr = useAdminQuery<MrrReport>(`/dashboard/reports/mrr?${window}`);
  const churn = useAdminQuery<ChurnReport>(`/dashboard/reports/churn?${window}`);
  const revenue = useAdminQuery<RevenueReport>(`/dashboard/reports/revenue?${window}`);
  const tenants = useAdminQuery<{ items: TenantReportRow[] }>("/dashboard/reports/tenants?limit=200");

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">REPORTS</p>
          <h1>Reports</h1>
          <p className="muted">
            Recurring revenue, churn, collected revenue and who is paying what.
          </p>
        </div>
        <div className="admin-heading-actions">
          <label htmlFor="report-window" className="sr-only">
            Reporting window in months
          </label>
          <select
            id="report-window"
            value={months}
            onChange={(event) => setMonths(event.target.value)}
          >
            <option value="3">Last 3 months</option>
            <option value="6">Last 6 months</option>
            <option value="12">Last 12 months</option>
            <option value="24">Last 24 months</option>
            <option value="36">Last 36 months</option>
          </select>
        </div>
      </header>

      <div className="admin-two-column">
        <MrrCard report={mrr.data} error={mrr.error} loading={mrr.loading} onRetry={mrr.reload} />
        <ChurnCard report={churn.data} error={churn.error} loading={churn.loading} onRetry={churn.reload} />
      </div>

      <RevenueCard
        report={revenue.data}
        error={revenue.error}
        loading={revenue.loading}
        onRetry={revenue.reload}
      />

      <AdminCard title="Tenants by revenue" description="Who is paying what.">
        {tenants.error ? (
          <AdminError message={tenants.error} onRetry={tenants.reload} />
        ) : tenants.loading && !tenants.data ? (
          <AdminSkeleton rows={8} />
        ) : (
          <AdminTable
            caption="Tenants by revenue"
            empty="No tenants yet."
            columns={[
              { key: "tenant", label: "Tenant" },
              { key: "status", label: "Status", width: "120px" },
              { key: "plan", label: "Plan", width: "160px" },
              { key: "subscription", label: "Subscription", width: "130px" },
              { key: "country", label: "Country", width: "110px" },
              { key: "mrr", label: "MRR", width: "130px", align: "right" },
            ]}
            rows={(tenants.data?.items ?? []).map((row) => ({
              tenant: row.name,
              status: <StatusBadge status={row.status} />,
              plan: row.plan_name ?? row.plan_code ?? "—",
              subscription: row.subscription_status ? (
                <StatusBadge status={row.subscription_status} />
              ) : (
                "—"
              ),
              country: row.country ?? "—",
              mrr: formatMinor(row.mrr_minor, "BDT"),
            }))}
            rowKey={(row, index) => tenants.data?.items[index]?.business_id ?? String(index)}
          />
        )}
      </AdminCard>
    </section>
  );
}

/** The recurring-revenue card. */
function MrrCard({
  report,
  error,
  loading,
  onRetry,
}: {
  report: MrrReport | null;
  error: string | null;
  loading: boolean;
  onRetry: () => void;
}) {
  return (
    <AdminCard title="Recurring revenue" description="What should be collected each month.">
      {error ? (
        <AdminError message={error} onRetry={onRetry} />
      ) : loading && !report ? (
        <AdminSkeleton rows={5} />
      ) : !report ? (
        <p className="admin-empty">No recurring revenue data yet.</p>
      ) : (
        <>
          <div className="admin-report-headline">
            <div>
              <p className="stat-label">Current MRR</p>
              <p className="stat-value">{formatMinor(report.current_mrr_minor, report.currency)}</p>
            </div>
            <div>
              <p className="stat-label">Current ARR</p>
              <p className="stat-value">
                {formatMinor(report.current_arr_minor, report.currency)}
              </p>
            </div>
          </div>
          <AdminTable
            caption="MRR by month"
            empty="No months in this window."
            columns={[
              { key: "month", label: "Month", width: "110px" },
              { key: "mrr", label: "MRR", align: "right" },
              { key: "count", label: "Subscriptions", width: "130px", align: "right" },
            ]}
            rows={report.series.map((point) => ({
              month: point.month,
              mrr: formatMinor(point.mrr_minor, report.currency),
              count: point.subscription_count.toLocaleString("en-GB"),
            }))}
            rowKey={(row, index) => report.series[index]?.month ?? String(index)}
          />
        </>
      )}
    </AdminCard>
  );
}

/** The churn and conversion card. */
function ChurnCard({
  report,
  error,
  loading,
  onRetry,
}: {
  report: ChurnReport | null;
  error: string | null;
  loading: boolean;
  onRetry: () => void;
}) {
  return (
    <AdminCard title="Churn & conversion" description="Rates, with the counts they came from.">
      {error ? (
        <AdminError message={error} onRetry={onRetry} />
      ) : loading && !report ? (
        <AdminSkeleton rows={5} />
      ) : !report ? (
        <p className="admin-empty">No churn data yet.</p>
      ) : (
        <>
          <div className="admin-report-headline">
            <div>
              <p className="stat-label">Churn rate</p>
              <p className="stat-value">{formatPercent(report.churn.churn_rate_percent)}</p>
              <p className="stat-reason">
                {report.churn.churned_count} of {report.churn.total_subscriptions} subscriptions
              </p>
            </div>
            <div>
              <p className="stat-label">Conversion rate</p>
              <p className="stat-value">
                {formatPercent(report.conversion.conversion_rate_percent)}
              </p>
              <p className="stat-reason">
                {report.conversion.converted_count} converted of{" "}
                {report.conversion.converted_count + report.conversion.trialing_count} trials
              </p>
            </div>
          </div>
          <dl className="detail-list">
            <div>
              <dt>Churned in window</dt>
              <dd>{report.churn.churned_in_window}</dd>
            </div>
            <div>
              <dt>Live subscriptions</dt>
              <dd>{report.churn.live_count}</dd>
            </div>
            <div>
              <dt>Window churn rate</dt>
              <dd>{formatPercent(report.churn.window_churn_rate_percent)}</dd>
            </div>
            <div>
              <dt>Trialing now</dt>
              <dd>{report.conversion.trialing_count}</dd>
            </div>
            <div>
              <dt>Window starts</dt>
              <dd>{formatDate(report.window_start)}</dd>
            </div>
          </dl>
        </>
      )}
    </AdminCard>
  );
}

/** The collected-revenue card. */
function RevenueCard({
  report,
  error,
  loading,
  onRetry,
}: {
  report: RevenueReport | null;
  error: string | null;
  loading: boolean;
  onRetry: () => void;
}) {
  return (
    <AdminCard
      title="Collected revenue"
      description="Money that actually moved — not recurring revenue, which is a projection."
    >
      {error ? (
        <AdminError message={error} onRetry={onRetry} />
      ) : loading && !report ? (
        <AdminSkeleton rows={6} />
      ) : !report ? (
        <p className="admin-empty">No revenue data yet.</p>
      ) : (
        <>
          <div className="admin-report-headline">
            <div>
              <p className="stat-label">Collected</p>
              <p className="stat-value">
                {formatMinor(report.totals.collected_minor, report.currency)}
              </p>
            </div>
            <div>
              <p className="stat-label">Refunded</p>
              <p className="stat-value">
                {formatMinor(report.totals.refunded_minor, report.currency)}
              </p>
            </div>
            <div>
              <p className="stat-label">Net</p>
              <p className="stat-value">{formatMinor(report.totals.net_minor, report.currency)}</p>
            </div>
          </div>
          <AdminTable
            caption="Revenue by month"
            empty="No months in this window."
            columns={[
              { key: "month", label: "Month", width: "110px" },
              { key: "collected", label: "Collected", align: "right" },
              { key: "refunded", label: "Refunded", align: "right" },
              { key: "net", label: "Net", align: "right" },
            ]}
            rows={report.series.map((point) => ({
              month: point.month,
              collected: formatMinor(point.collected_minor, report.currency),
              refunded: formatMinor(point.refunded_minor, report.currency),
              net: formatMinor(point.net_minor, report.currency),
            }))}
            rowKey={(row, index) => report.series[index]?.month ?? String(index)}
          />
        </>
      )}
    </AdminCard>
  );
}
