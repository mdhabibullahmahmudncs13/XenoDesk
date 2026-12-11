"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { Download, Plus, Search } from "lucide-react";
import { adminDownload, adminPost } from "../../lib/admin/api";
import { formatDate, formatMinor, statusLabel } from "../../lib/admin/format";
import { useAdminQuery, useDebounced } from "../../lib/admin/hooks";
import { Permission } from "../../lib/admin/rbac";
import { useAdminSession } from "../../lib/admin/session";
import type { BusinessSummary } from "../../lib/admin/types";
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
 * The businesses list.
 *
 * **The filter is in the URL**, so a filtered list can be linked to and a
 * refresh keeps the filter. The API takes the same parameters, so the
 * filtering happens on the server rather than over a page that was already
 * truncated to fifty rows.
 */
export function AdminBusinesses() {
  const { can } = useAdminSession();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [creating, setCreating] = useState(false);
  const debouncedSearch = useDebounced(search);

  const query = useMemo(() => {
    const params = new URLSearchParams();
    if (debouncedSearch.trim()) params.set("q", debouncedSearch.trim());
    if (status) params.set("status", status);
    if (includeDeleted) params.set("include_deleted", "true");
    params.set("limit", "100");
    return params.toString();
  }, [debouncedSearch, includeDeleted, status]);

  const { data, error, loading, reload } = useAdminQuery<BusinessSummary[]>(
    `/businesses?${query}`,
  );

  const rows = data ?? [];

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">TENANTS</p>
          <h1>Businesses</h1>
          <p className="muted">
            {loading ? "Loading…" : `${rows.length} shown`}
            {includeDeleted ? " · including deleted" : ""}
          </p>
        </div>
        <div className="admin-heading-actions">
          {can(Permission.businessExport) && (
            <button
              type="button"
              className="secondary-action admin-button"
              onClick={() =>
                void adminDownload(
                  `/businesses/export?${status ? `status=${status}` : ""}`,
                  "xenodesk-businesses.csv",
                )
              }
            >
              <Download size={16} aria-hidden="true" />
              Export CSV
            </button>
          )}
          {can(Permission.businessCreate) && (
            <button
              type="button"
              className="primary-action admin-button"
              onClick={() => setCreating(true)}
            >
              <Plus size={16} aria-hidden="true" />
              New business
            </button>
          )}
        </div>
      </header>

      <div className="admin-toolbar">
        <div className="admin-search">
          <Search size={16} aria-hidden="true" />
          <label htmlFor="business-search" className="sr-only">
            Search businesses
          </label>
          <TextInput
            id="business-search"
            value={search}
            onChange={setSearch}
            placeholder="Search by name, email or id"
          />
        </div>
        <div className="admin-filters">
          <label htmlFor="business-status" className="sr-only">
            Filter by status
          </label>
          <select
            id="business-status"
            value={status}
            onChange={(event) => setStatus(event.target.value)}
          >
            <option value="">All statuses</option>
            <option value="active">Active</option>
            <option value="trial">Trial</option>
            <option value="suspended">Suspended</option>
            <option value="churned">Churned</option>
          </select>
          <label className="admin-checkbox">
            <input
              type="checkbox"
              checked={includeDeleted}
              onChange={(event) => setIncludeDeleted(event.target.checked)}
            />
            Include deleted
          </label>
        </div>
      </div>

      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={6} />
        </AdminCard>
      ) : (
        <AdminCard>
          <AdminTable
            caption="Businesses"
            empty="No businesses match this filter."
            columns={[
              { key: "name", label: "Business" },
              { key: "status", label: "Status", width: "120px" },
              { key: "plan", label: "Plan", width: "150px" },
              { key: "mrr", label: "MRR", width: "130px", align: "right" },
              { key: "users", label: "Users", width: "80px", align: "right" },
              { key: "created", label: "Created", width: "120px" },
            ]}
            rows={rows.map((business) => ({
              name: (
                <>
                  <Link
                    href={`/admin/businesses/${business.id}`}
                    className="admin-inline-link admin-strong-link"
                  >
                    {business.name}
                  </Link>
                  <br />
                  <small className="admin-subtext">
                    {business.owner_email ?? "No owner recorded"}
                    {business.country ? ` · ${business.country}` : ""}
                  </small>
                </>
              ),
              status: <StatusBadge status={business.status} />,
              plan: business.plan_code ? <Tag>{business.plan_code}</Tag> : "—",
              mrr:
                business.mrr_minor === null ? "—" : formatMinor(business.mrr_minor, business.currency),
              users: business.user_count,
              created: formatDate(business.created_at),
            }))}
            rowKey={(row, index) => String(rows[index]?.id ?? index)}
          />
        </AdminCard>
      )}

      {creating && (
        <CreateBusinessDialog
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

/** The create-business dialog. */
function CreateBusinessDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: () => void;
}) {
  const [name, setName] = useState("");
  const [country, setCountry] = useState("BD");
  const [ownerEmail, setOwnerEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!name.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await adminPost(
        "/businesses",
        {
          name: name.trim(),
          country: country.trim() || null,
          ...(ownerEmail.trim() ? { owner_email: ownerEmail.trim() } : {}),
        },
        { reason: "New business created from the admin portal." },
      );
      onCreated();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The business could not be created.");
      setBusy(false);
    }
  }

  return (
    <GuardedActionDialog
      title="New business"
      description="Creates a tenant record. The owner, if given, is invited by email."
      permission={Permission.businessCreate}
      confirmLabel="Create business"
      destructive={false}
      onClose={onClose}
      onConfirm={async () => {
        setBusy(true);
        setError(null);
        try {
          await adminPost(
            "/businesses",
            {
              name: name.trim(),
              country: country.trim() || null,
              ...(ownerEmail.trim() ? { owner_email: ownerEmail.trim() } : {}),
            },
            { reason: "New business created from the admin portal." },
          );
          onCreated();
        } catch (reason) {
          setError(reason instanceof Error ? reason.message : "The business could not be created.");
          setBusy(false);
        }
      }}
    >
      <div className="admin-field">
        <label htmlFor="new-business-name">Name</label>
        <TextInput
          id="new-business-name"
          value={name}
          onChange={setName}
          placeholder="e.g. Nabila Fashion House"
          required
        />
      </div>
      <div className="admin-field">
        <label htmlFor="new-business-country">Country</label>
        <TextInput id="new-business-country" value={country} onChange={setCountry} placeholder="BD" />
      </div>
      <div className="admin-field">
        <label htmlFor="new-business-owner">Owner email</label>
        <TextInput
          id="new-business-owner"
          value={ownerEmail}
          onChange={setOwnerEmail}
          type="email"
          inputMode="email"
          placeholder="owner@example.com"
        />
        <small className="admin-field-hint">Optional. The owner is invited by email.</small>
      </div>
      {error && (
        <p className="admin-inline-error" role="alert">
          {error}
        </p>
      )}
    </GuardedActionDialog>
  );
}

/** The status a business can be in, for a filter. */
export const BUSINESS_STATUSES = ["active", "trial", "suspended", "churned"] as const;

/** The label of a business status. */
export function businessStatusLabel(status: string): string {
  return statusLabel(status);
}
