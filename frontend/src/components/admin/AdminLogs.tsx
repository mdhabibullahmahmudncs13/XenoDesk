"use client";

import { useMemo, useState } from "react";
import { Download, Eye, EyeOff } from "lucide-react";
import { adminDownload, adminPost } from "../../lib/admin/api";
import { formatDateTime, formatRelative } from "../../lib/admin/format";
import { useAdminQuery } from "../../lib/admin/hooks";
import { LOG_VIEW_NAMES, Permission } from "../../lib/admin/rbac";
import { useAdminSession } from "../../lib/admin/session";
import type { LogPage, UnmaskGrant, ViewDescriptor } from "../../lib/admin/types";
import { GuardedActionDialog } from "./GuardedAction";
import {
  AdminCard,
  AdminError,
  AdminSkeleton,
  AdminTable,
  StatusBadge,
} from "./Primitives";

/**
 * The log views screen.
 *
 * **Seven views, one table.** The views are different questions asked of
 * different tables, so the columns differ per view — but the paging, the
 * masking badge and the unmask flow are the same.
 *
 * **PII is masked by default and unmasking is a separate, reasoned, audited
 * act.** The unmask button asks for a reason and a fresh proof of identity,
 * gets a short-lived token, and spends it on the next read of that view. The
 * token is not stored — it is used once and forgotten.
 */
export function AdminLogs({ viewName }: { viewName?: string }) {
  const { can } = useAdminSession();
  const [selected, setSelected] = useState<string>(viewName ?? "audit");
  const [cursorStack, setCursorStack] = useState<string[]>([]);
  const [unmaskToken, setUnmaskToken] = useState<string | null>(null);
  const [unmasking, setUnmasking] = useState(false);
  const [exporting, setExporting] = useState(false);

  const { data: views, error: viewsError } = useAdminQuery<ViewDescriptor[]>("/logs/views");
  const descriptors = useMemo(() => views ?? [], [views]);

  const available = descriptors.filter((descriptor) => can(descriptor.permission));
  const activeDescriptor = descriptors.find((descriptor) => descriptor.name === selected);

  const path = useMemo(() => {
    const params = new URLSearchParams({ limit: "100" });
    const cursor = cursorStack[cursorStack.length - 1];
    if (cursor) params.set("cursor", cursor);
    if (unmaskToken) params.set("unmask_token", unmaskToken);
    return `/logs/${selected}?${params.toString()}`;
  }, [cursorStack, selected, unmaskToken]);

  const { data, error, loading, reload } = useAdminQuery<LogPage>(path);

  const items = data?.items ?? [];

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">OBSERVABILITY</p>
          <h1>Logs</h1>
          <p className="muted">
            {activeDescriptor?.description ?? "Seven read-only views over platform activity."}
          </p>
        </div>
        <div className="admin-heading-actions">
          {can(Permission.logsExport) && (
            <button
              type="button"
              className="secondary-action admin-button"
              onClick={() => setExporting(true)}
            >
              <Download size={16} aria-hidden="true" />
              Export
            </button>
          )}
          {can(Permission.logsUnmask) && (
            <button
              type="button"
              className="secondary-action admin-button"
              onClick={() => setUnmasking(true)}
            >
              {unmaskToken ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}
              {unmaskToken ? "Stop unmasking" : "Unmask this view"}
            </button>
          )}
        </div>
      </header>

      {viewsError && <AdminError message={viewsError} onRetry={reload} />}

      <div className="admin-log-views" role="tablist" aria-label="Log views">
        {LOG_VIEW_NAMES.map((name) => {
          const descriptor = descriptors.find((entry) => entry.name === name);
          const permitted = descriptor ? can(descriptor.permission) : false;
          return (
            <button
              key={name}
              type="button"
              role="tab"
              aria-selected={selected === name}
              disabled={!permitted}
              className={selected === name ? "is-active" : undefined}
              onClick={() => {
                setSelected(name);
                setCursorStack([]);
                setUnmaskToken(null);
              }}
            >
              {name}
              {!permitted && <span className="sr-only"> (not permitted)</span>}
            </button>
          );
        })}
      </div>

      {data && (
        <p className="admin-mask-state">
          {data.masked ? (
            <>
              <StatusBadge status="masked" /> Personal data is masked. Unmasking is recorded.
            </>
          ) : (
            <>
              <StatusBadge status="unmasked" /> Showing unmasked values.
            </>
          )}
        </p>
      )}

      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={8} />
        </AdminCard>
      ) : (
        <AdminCard>
          <LogTable view={selected} items={items} />
          <div className="admin-pagination">
            <button
              type="button"
              className="secondary-action admin-button"
              onClick={() => setCursorStack((stack) => stack.slice(0, -1))}
              disabled={cursorStack.length === 0}
            >
              Previous
            </button>
            <span>{data?.total !== null && data?.total !== undefined ? `${data.total} rows` : `${items.length} rows`}</span>
            <button
              type="button"
              className="secondary-action admin-button"
              onClick={() => {
                if (data?.next_cursor) setCursorStack((stack) => [...stack, data.next_cursor as string]);
              }}
              disabled={!data?.has_more}
            >
              Next
            </button>
          </div>
        </AdminCard>
      )}

      {unmasking && (
        <UnmaskDialog
          view={selected}
          onClose={() => setUnmasking(false)}
          onGranted={(grant) => {
            setUnmaskToken(grant.unmask_token);
            setUnmasking(false);
            setCursorStack([]);
            reload();
          }}
        />
      )}

      {exporting && (
        <ExportDialog
          view={selected}
          unmaskToken={unmaskToken}
          onClose={() => setExporting(false)}
        />
      )}
    </section>
  );
}

/**
 * The export dialog.
 *
 * **The export carries the same reason the API asks for, and the same
 * masking state the screen is in.** A file that is masked on screen but
 * clear in the downloads folder would be a way around AD-T08, so the
 * unmask token travels with the download when there is one.
 */
function ExportDialog({
  view,
  unmaskToken,
  onClose,
}: {
  view: string;
  unmaskToken: string | null;
  onClose: () => void;
}) {
  return (
    <GuardedActionDialog
      title={`Export the ${view} view`}
      description={
        unmaskToken
          ? "The file will contain unmasked values, because this view is currently unmasked."
          : "The file will contain masked values, because this view is currently masked."
      }
      permission={Permission.logsExport}
      confirmLabel="Export"
      destructive={false}
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        // The error is not caught here: the dialog shows it, and keeps the
        // reason the operator typed so they can correct it and try again.
        await adminDownload(
          `/logs/${view}/export`,
          `xenodesk-${view}-logs.csv`,
          {
            reason,
            ...(unmaskToken ? { unmaskToken } : {}),
          },
        );
        onClose();
      }}
    />
  );
}

/**
 * The log table.
 *
 * **The columns come from the first row**, because the views are seven
 * different tables and a fixed column set would show empty columns for most
 * of them. The keys are sorted so the columns do not jump between pages.
 */
function LogTable({
  view,
  items,
}: {
  view: string;
  items: Array<Record<string, unknown>>;
}) {
  const columns = useMemo(() => {
    if (items.length === 0) return [];
    const keys = new Set<string>();
    for (const item of items.slice(0, 5)) {
      for (const key of Object.keys(item)) keys.add(key);
    }
    return Array.from(keys).sort((a, b) => {
      const rank = (key: string) => {
        if (key === "created_at" || key === "occurred_at") return 0;
        if (key === "id" || key === "event_id") return 1;
        return 2;
      };
      return rank(a) - rank(b) || a.localeCompare(b);
    });
  }, [items]);

  if (items.length === 0) {
    return <p className="admin-empty">This view has no rows yet.</p>;
  }

  return (
    <AdminTable
      caption={`${view} log view`}
      empty="This view has no rows yet."
      columns={columns.map((key) => ({
        key,
        label: key.replace(/_/g, " "),
      }))}
      rows={items.map((item) => {
        const row: Record<string, React.ReactNode> = {};
        for (const key of columns) {
          row[key] = renderCell(key, item[key]);
        }
        return row;
      })}
      rowKey={(row, index) => String(items[index]?.id ?? index)}
    />
  );
}

/** One cell's value, formatted by what the column holds. */
function renderCell(key: string, value: unknown): React.ReactNode {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString("en-GB");
  if (typeof value === "object") return JSON.stringify(value);
  const text = String(value);
  if (key === "created_at" || key === "occurred_at" || key === "created" || key === "received_at") {
    return (
      <>
        {formatDateTime(text)}
        <br />
        <small className="admin-subtext">{formatRelative(text)}</small>
      </>
    );
  }
  if (key === "status" || key === "severity" || key === "outcome" || key === "event_type") {
    return <StatusBadge status={text} />;
  }
  if (key === "reason" || key === "detail" || key === "body" || key === "content") {
    return <span className="admin-cell-long">{text}</span>;
  }
  return text;
}

/** The unmask dialog. */
function UnmaskDialog({
  view,
  onClose,
  onGranted,
}: {
  view: string;
  onClose: () => void;
  onGranted: (grant: UnmaskGrant) => void;
}) {
  const [recordCount, setRecordCount] = useState("50");

  return (
    <GuardedActionDialog
      title={`Unmask the ${view} view`}
      description="Personal data is shown in the clear for a short time. The request, the reason and your name are recorded."
      permission={Permission.logsUnmask}
      confirmLabel="Unmask"
      onClose={onClose}
      onConfirm={async ({ reason, reauthToken }) => {
        const grant = await adminPost<UnmaskGrant>(
          "/logs/unmask",
          { view, reason, record_count: Number(recordCount) || 0 },
          { reason, ...(reauthToken ? { reauthToken } : {}) },
        );
        onGranted(grant);
      }}
    >
      <div className="admin-field">
        <label htmlFor="unmask-count">How many rows do you expect to look at?</label>
        <input
          id="unmask-count"
          type="number"
          min={0}
          value={recordCount}
          onChange={(event) => setRecordCount(event.target.value)}
        />
        <small className="admin-field-hint">
          Recorded with the request, so the audit trail says how far the operator went.
        </small>
      </div>
    </GuardedActionDialog>
  );
}
