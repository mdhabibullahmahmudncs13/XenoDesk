"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowLeft, Ban, RotateCcw, Trash2, Undo2 } from "lucide-react";
import { adminDelete, adminPatch, adminPost } from "../../lib/admin/api";
import { formatDate, formatDateTime, formatMinor, statusLabel } from "../../lib/admin/format";
import { useAdminQuery } from "../../lib/admin/hooks";
import { Permission } from "../../lib/admin/rbac";
import { useAdminSession } from "../../lib/admin/session";
import type { BusinessDetail } from "../../lib/admin/types";
import { GuardedActionDialog } from "./GuardedAction";
import {
  AdminCard,
  AdminError,
  AdminSkeleton,
  AdminTable,
  StatusBadge,
  Tag,
  TextInput,
} from "./Primitives";

/**
 * One business, in detail.
 *
 * **The tabs are the brief's tabs**: overview, members, subscription,
 * invoices, usage, notes. Each tab is a section on one page rather than a
 * separate route, because an operator comparing a subscription to its
 * invoices wants both in view.
 */
export function AdminBusinessDetail({ businessId }: { businessId: string }) {
  const { can } = useAdminSession();
  const { data, error, loading, reload } = useAdminQuery<BusinessDetail>(
    `/businesses/${businessId}`,
  );
  const [tab, setTab] = useState<"overview" | "members" | "subscription" | "invoices" | "usage" | "notes">(
    "overview",
  );
  const [action, setAction] = useState<"suspend" | "reactivate" | "delete" | "restore" | null>(null);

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
          <AdminSkeleton rows={8} />
        </AdminCard>
      </section>
    );
  }

  if (!data) return null;

  const deleted = Boolean(data.deleted_at);

  const tabs: Array<{ key: typeof tab; label: string; show: boolean }> = [
    { key: "overview", label: "Overview", show: true },
    { key: "members", label: `Members (${data.members.length})`, show: true },
    { key: "subscription", label: "Subscription", show: true },
    { key: "invoices", label: `Invoices (${data.latest_invoices.length})`, show: true },
    { key: "usage", label: "Usage", show: true },
    { key: "notes", label: `Notes (${data.notes.length})`, show: true },
  ];

  return (
    <section className="admin-screen">
      <Link href="/admin/businesses" className="admin-back-link">
        <ArrowLeft size={15} aria-hidden="true" />
        All businesses
      </Link>

      <header className="screen-heading">
        <div>
          <p className="eyebrow">BUSINESS</p>
          <h1>{data.name}</h1>
          <p className="muted">
            <StatusBadge status={data.status} />{" "}
            {data.owner_email ? `· ${data.owner_email}` : "· No owner recorded"}
            {data.country ? ` · ${data.country}` : ""}
          </p>
        </div>
        <div className="admin-heading-actions">
          {data.status === "suspended" && can(Permission.businessSuspend) && (
            <button
              type="button"
              className="secondary-action admin-button"
              onClick={() => setAction("reactivate")}
            >
              <RotateCcw size={16} aria-hidden="true" />
              Reactivate
            </button>
          )}
          {deleted && can(Permission.businessDelete) && (
            <button
              type="button"
              className="secondary-action admin-button"
              onClick={() => setAction("restore")}
            >
              <Undo2 size={16} aria-hidden="true" />
              Restore
            </button>
          )}
          {!deleted && data.status !== "suspended" && can(Permission.businessSuspend) && (
            <button
              type="button"
              className="secondary-action admin-button admin-button-danger"
              onClick={() => setAction("suspend")}
            >
              <Ban size={16} aria-hidden="true" />
              Suspend
            </button>
          )}
          {!deleted && can(Permission.businessDelete) && (
            <button
              type="button"
              className="admin-button admin-danger-button"
              onClick={() => setAction("delete")}
            >
              <Trash2 size={16} aria-hidden="true" />
              Delete
            </button>
          )}
        </div>
      </header>

      {data.suspended_reason && (
        <p className="admin-callout admin-callout--warn">
          <strong>Suspended.</strong> {data.suspended_reason}
        </p>
      )}
      {deleted && (
        <p className="admin-callout admin-callout--warn">
          <strong>Deleted.</strong> The tenant was soft-deleted on {formatDate(data.deleted_at)}.
        </p>
      )}

      <div className="admin-tabs" role="tablist" aria-label="Business sections">
        {tabs
          .filter((entry) => entry.show)
          .map((entry) => (
            <button
              key={entry.key}
              type="button"
              role="tab"
              id={`admin-tab-${entry.key}`}
              aria-selected={tab === entry.key}
              aria-controls={`admin-panel-${entry.key}`}
              className={tab === entry.key ? "is-active" : undefined}
              onClick={() => setTab(entry.key)}
            >
              {entry.label}
            </button>
          ))}
      </div>

      <div
        role="tabpanel"
        id={`admin-panel-${tab}`}
        aria-labelledby={`admin-tab-${tab}`}
        className="admin-tabpanel"
      >
        {tab === "overview" && <OverviewTab business={data} />}
        {tab === "members" && <MembersTab business={data} />}
        {tab === "subscription" && <SubscriptionTab business={data} />}
        {tab === "invoices" && <InvoicesTab business={data} />}
        {tab === "usage" && <UsageTab business={data} />}
        {tab === "notes" && <NotesTab business={data} onAdded={reload} />}
      </div>

      {action === "suspend" && (
        <SuspendDialog business={data} onClose={() => setAction(null)} onDone={reload} />
      )}
      {action === "reactivate" && (
        <GuardedActionDialog
          title="Reactivate this business"
          description="The tenant regains access to its workspace."
          permission={Permission.businessSuspend}
          confirmLabel="Reactivate"
          destructive={false}
          onClose={() => setAction(null)}
          onConfirm={async () => {
            await adminPost(
              `/businesses/${businessId}/reactivate`,
              { reason: "Business reactivated from the admin portal." },
              { reason: "Business reactivated from the admin portal." },
            );
            setAction(null);
            reload();
          }}
        />
      )}
      {action === "delete" && (
        <GuardedActionDialog
          title="Delete this business"
          description="The tenant is soft-deleted and scheduled for purge. The audit trail is kept."
          permission={Permission.businessDelete}
          confirmLabel="Delete business"
          onClose={() => setAction(null)}
          onConfirm={async () => {
            await adminDelete(`/businesses/${businessId}`, {
              reason: "Business deleted from the admin portal.",
            });
            setAction(null);
            reload();
          }}
        />
      )}
      {action === "restore" && (
        <GuardedActionDialog
          title="Restore this business"
          description="The tenant is brought back before the purge runs."
          permission={Permission.businessDelete}
          confirmLabel="Restore"
          destructive={false}
          onClose={() => setAction(null)}
          onConfirm={async () => {
            await adminPost(
              `/businesses/${businessId}/restore`,
              { reason: "Business restored from the admin portal." },
              { reason: "Business restored from the admin portal." },
            );
            setAction(null);
            reload();
          }}
        />
      )}
    </section>
  );
}

function OverviewTab({ business }: { business: BusinessDetail }) {
  const modules = business.modules ?? [];
  return (
    <div className="admin-two-column">
      <AdminCard title="Details">
        <dl className="detail-list">
          <div>
            <dt>Business id</dt>
            <dd>
              <code>{business.id}</code>
            </dd>
          </div>
          <div>
            <dt>Status</dt>
            <dd>
              <StatusBadge status={business.status} />
            </dd>
          </div>
          <div>
            <dt>Owner</dt>
            <dd>{business.owner_name ?? "—"}</dd>
          </div>
          <div>
            <dt>Owner email</dt>
            <dd>{business.owner_email ?? "—"}</dd>
          </div>
          <div>
            <dt>Timezone</dt>
            <dd>{business.timezone}</dd>
          </div>
          <div>
            <dt>Currency</dt>
            <dd>{business.currency}</dd>
          </div>
          <div>
            <dt>Trial ends</dt>
            <dd>{formatDate(business.trial_ends_at)}</dd>
          </div>
          <div>
            <dt>Created</dt>
            <dd>{formatDate(business.created_at)}</dd>
          </div>
          <div>
            <dt>Webhook secret</dt>
            <dd>{business.webhook_secret_present ? "Configured" : "Not set"}</dd>
          </div>
        </dl>
      </AdminCard>

      <div className="admin-stack">
        <AdminCard title="Modules">
          {modules.length === 0 ? (
            <p className="admin-empty">No modules enabled.</p>
          ) : (
            <div className="admin-tag-row">
              {modules.map((module) => (
                <Tag key={module}>{module}</Tag>
              ))}
            </div>
          )}
        </AdminCard>
        <AdminCard title="Revenue">
          <dl className="detail-list">
            <div>
              <dt>Plan</dt>
              <dd>{business.plan_code ?? "—"}</dd>
            </div>
            <div>
              <dt>Subscription</dt>
              <dd>
                {business.subscription_status ? (
                  <StatusBadge status={business.subscription_status} />
                ) : (
                  "—"
                )}
              </dd>
            </div>
            <div>
              <dt>MRR</dt>
              <dd>
                {business.mrr_minor === null
                  ? "—"
                  : formatMinor(business.mrr_minor, business.currency)}
              </dd>
            </div>
            <div>
              <dt>Members</dt>
              <dd>{business.user_count}</dd>
            </div>
          </dl>
        </AdminCard>
      </div>
    </div>
  );
}

function MembersTab({ business }: { business: BusinessDetail }) {
  return (
    <AdminCard title="Members" description="Everyone with access to this tenant.">
      <AdminTable
        caption="Members"
        empty="No members."
        columns={[
          { key: "name", label: "Name" },
          { key: "email", label: "Email" },
          { key: "role", label: "Role", width: "120px" },
          { key: "status", label: "Status", width: "110px" },
          { key: "last", label: "Last sign-in", width: "150px" },
        ]}
        rows={business.members.map((member) => ({
          name: (
            <Link href={`/admin/users/${member.user_id}`} className="admin-inline-link">
              {member.name}
            </Link>
          ),
          email: member.email,
          role: <Tag>{member.role}</Tag>,
          status: <StatusBadge status={member.is_active ? "active" : "inactive"} />,
          last: formatDate(member.last_login_at),
        }))}
        rowKey={(row, index) => business.members[index]?.user_id ?? String(index)}
      />
    </AdminCard>
  );
}

function SubscriptionTab({ business }: { business: BusinessDetail }) {
  const subscription = business.subscription;
  if (!subscription) {
    return (
      <AdminCard title="Subscription">
        <p className="admin-empty">This tenant has no subscription.</p>
      </AdminCard>
    );
  }
  return (
    <AdminCard
      title="Subscription"
      actions={
        <Link
          href={`/admin/billing/subscriptions/${subscription.id}`}
          className="secondary-action admin-button"
        >
          Manage
        </Link>
      }
    >
      <dl className="detail-list">
        <div>
          <dt>Plan</dt>
          <dd>
            {subscription.plan_name ?? "—"} {subscription.plan_code && `(${subscription.plan_code})`}
          </dd>
        </div>
        <div>
          <dt>Status</dt>
          <dd>
            <StatusBadge status={subscription.status} />
          </dd>
        </div>
        <div>
          <dt>MRR</dt>
          <dd>{formatMinor(subscription.mrr_minor, subscription.currency)}</dd>
        </div>
        <div>
          <dt>Interval</dt>
          <dd>{subscription.interval ?? "—"}</dd>
        </div>
        <div>
          <dt>Current period</dt>
          <dd>
            {formatDate(subscription.period_start)} – {formatDate(subscription.period_end)}
          </dd>
        </div>
        <div>
          <dt>Trial ends</dt>
          <dd>{formatDate(subscription.trial_end)}</dd>
        </div>
        <div>
          <dt>Discount</dt>
          <dd>
            {subscription.discount_percent}%
            {subscription.coupon_code ? ` · ${subscription.coupon_code}` : ""}
          </dd>
        </div>
        <div>
          <dt>Credit</dt>
          <dd>{formatMinor(subscription.comp_amount_minor, subscription.currency)}</dd>
        </div>
        <div>
          <dt>Cancels at period end</dt>
          <dd>{subscription.cancel_at_period_end ? "Yes" : "No"}</dd>
        </div>
      </dl>
    </AdminCard>
  );
}

function InvoicesTab({ business }: { business: BusinessDetail }) {
  return (
    <AdminCard title="Recent invoices">
      <AdminTable
        caption="Recent invoices"
        empty="No invoices yet."
        columns={[
          { key: "number", label: "Number" },
          { key: "status", label: "Status", width: "110px" },
          { key: "total", label: "Total", width: "140px", align: "right" },
          { key: "due", label: "Due", width: "120px" },
          { key: "paid", label: "Paid", width: "120px" },
        ]}
        rows={business.latest_invoices.map((invoice) => ({
          number: invoice.number ?? "—",
          status: <StatusBadge status={invoice.status} />,
          total: formatMinor(invoice.total_minor, invoice.currency),
          due: formatDate(invoice.due_at),
          paid: formatDate(invoice.paid_at),
        }))}
        rowKey={(row, index) => business.latest_invoices[index]?.id ?? String(index)}
      />
    </AdminCard>
  );
}

function UsageTab({ business }: { business: BusinessDetail }) {
  const usage = business.usage ?? {};
  const entries = Object.entries(usage).filter(([, value]) => value !== null && value !== undefined);
  return (
    <AdminCard title="Usage this period">
      {entries.length === 0 ? (
        <p className="admin-empty">No usage recorded for this tenant.</p>
      ) : (
        <AdminTable
          caption="Usage"
          empty="No usage recorded."
          columns={[
            { key: "metric", label: "Metric" },
            { key: "value", label: "Value", align: "right" },
          ]}
          rows={entries.map(([key, value]) => ({
            metric: key.replace(/_/g, " "),
            value: typeof value === "number" ? value.toLocaleString("en-GB") : String(value),
          }))}
          rowKey={(row, index) => entries[index]?.[0] ?? String(index)}
        />
      )}
    </AdminCard>
  );
}

function NotesTab({ business, onAdded }: { business: BusinessDetail; onAdded: () => void }) {
  const { can } = useAdminSession();
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function addNote() {
    if (!body.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await adminPost(
        `/businesses/${business.id}/notes`,
        { body: body.trim() },
        { reason: "Administrative note added." },
      );
      setBody("");
      onAdded();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The note could not be saved.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <AdminCard title="Notes" description="Operational notes about this tenant.">
      {can(Permission.businessNote) && (
        <div className="admin-form admin-form--inline">
          <div className="admin-field">
            <label htmlFor="business-note">Add a note</label>
            <textarea
              id="business-note"
              rows={3}
              value={body}
              onChange={(event) => setBody(event.target.value)}
              placeholder="What did you do, and why?"
            />
          </div>
          {error && (
            <p className="admin-inline-error" role="alert">
              {error}
            </p>
          )}
          <button
            type="button"
            className="primary-action admin-button"
            onClick={addNote}
            disabled={busy || body.trim().length === 0}
          >
            {busy ? "Saving…" : "Add note"}
          </button>
        </div>
      )}

      {business.notes.length === 0 ? (
        <p className="admin-empty">No notes yet.</p>
      ) : (
        <ul className="admin-note-list">
          {business.notes.map((note) => (
            <li key={note.id}>
              <p>{note.body}</p>
              <small className="admin-subtext">
                {note.author_email ?? "Unknown author"} · {formatDateTime(note.created_at)}
              </small>
            </li>
          ))}
        </ul>
      )}
    </AdminCard>
  );
}

/** The suspend dialog. The reason goes in both the header and the body. */
function SuspendDialog({
  business,
  onClose,
  onDone,
}: {
  business: BusinessDetail;
  onClose: () => void;
  onDone: () => void;
}) {
  const [reason, setReason] = useState("");

  return (
    <GuardedActionDialog
      title="Suspend this business"
      description="The tenant loses access to its workspace until it is reactivated."
      permission={Permission.businessSuspend}
      confirmLabel="Suspend business"
      onClose={onClose}
      onConfirm={async ({ reason: headerReason }) => {
        await adminPost(
          `/businesses/${business.id}/suspend`,
          { reason: headerReason },
          { reason: headerReason },
        );
        onClose();
        onDone();
      }}
    >
      <div className="admin-field">
        <label htmlFor="suspend-reason">Reason shown to the operator</label>
        <textarea
          id="suspend-reason"
          rows={3}
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          placeholder="Why is this tenant being suspended?"
        />
        <small className="admin-field-hint">
          The written reason in the dialog is what the audit trail records.
        </small>
      </div>
    </GuardedActionDialog>
  );
}

/** A patch that edits a business's editable fields. */
export async function patchBusiness(
  businessId: string,
  changes: Record<string, unknown>,
): Promise<void> {
  await adminPatch(`/businesses/${businessId}`, changes, {
    reason: "Business details edited from the admin portal.",
  });
}

/** The status of a subscription, for a badge. */
export function subscriptionStatusLabel(status: string): string {
  return statusLabel(status);
}
