"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { Download, Search, UserPlus } from "lucide-react";
import { adminDownload, adminPost } from "../../lib/admin/api";
import { formatDate } from "../../lib/admin/format";
import { useAdminQuery, useDebounced } from "../../lib/admin/hooks";
import { Permission } from "../../lib/admin/rbac";
import { useAdminSession } from "../../lib/admin/session";
import type { UserListResponse } from "../../lib/admin/types";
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
 * The global users list.
 *
 * **Every user in the platform, not one tenant's users.** That is the point
 * of the screen: a support agent answering "why can't this customer sign in"
 * needs to find the account by email, wherever it is.
 */
export function AdminUsers() {
  const { can } = useAdminSession();
  const [search, setSearch] = useState("");
  const [isActive, setIsActive] = useState("");
  const [offset, setOffset] = useState(0);
  const [inviting, setInviting] = useState(false);
  const debouncedSearch = useDebounced(search);
  const limit = 50;

  const query = useMemo(() => {
    const params = new URLSearchParams();
    if (debouncedSearch.trim()) params.set("q", debouncedSearch.trim());
    if (isActive) params.set("is_active", isActive);
    params.set("limit", String(limit));
    params.set("offset", String(offset));
    return params.toString();
  }, [debouncedSearch, isActive, offset]);

  const { data, error, loading, reload } = useAdminQuery<UserListResponse>(`/users?${query}`);

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.max(1, Math.ceil(total / limit));

  return (
    <section className="admin-screen">
      <header className="screen-heading">
        <div>
          <p className="eyebrow">PEOPLE</p>
          <h1>Users</h1>
          <p className="muted">
            {loading ? "Loading…" : `${total.toLocaleString("en-GB")} users across every tenant`}
          </p>
        </div>
        <div className="admin-heading-actions">
          {can(Permission.userExport) && (
            <button
              type="button"
              className="secondary-action admin-button"
              onClick={() =>
                void adminDownload("/users/export", "xenodesk-users.csv")
              }
            >
              <Download size={16} aria-hidden="true" />
              Export CSV
            </button>
          )}
          {can(Permission.userInvite) && (
            <button
              type="button"
              className="primary-action admin-button"
              onClick={() => setInviting(true)}
            >
              <UserPlus size={16} aria-hidden="true" />
              Invite user
            </button>
          )}
        </div>
      </header>

      <div className="admin-toolbar">
        <div className="admin-search">
          <Search size={16} aria-hidden="true" />
          <label htmlFor="user-search" className="sr-only">
            Search users
          </label>
          <TextInput
            id="user-search"
            value={search}
            onChange={(value) => {
              setSearch(value);
              setOffset(0);
            }}
            placeholder="Search by email, name or id"
          />
        </div>
        <div className="admin-filters">
          <label htmlFor="user-active" className="sr-only">
            Filter by status
          </label>
          <select
            id="user-active"
            value={isActive}
            onChange={(event) => {
              setIsActive(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">All users</option>
            <option value="true">Active</option>
            <option value="false">Inactive</option>
          </select>
        </div>
      </div>

      {error ? (
        <AdminError message={error} onRetry={reload} />
      ) : loading && !data ? (
        <AdminCard title="Loading">
          <AdminSkeleton rows={6} />
        </AdminCard>
      ) : (
        <>
          <AdminCard>
            <AdminTable
              caption="Users"
              empty="No users match this filter."
              columns={[
                { key: "name", label: "User" },
                { key: "status", label: "Status", width: "110px" },
                { key: "tenants", label: "Tenants", width: "90px", align: "right" },
                { key: "roles", label: "Roles" },
                { key: "last", label: "Last sign-in", width: "140px" },
              ]}
              rows={items.map((user) => ({
                name: (
                  <>
                    <Link href={`/admin/users/${user.id}`} className="admin-inline-link admin-strong-link">
                      {user.name}
                    </Link>
                    <br />
                    <small className="admin-subtext">{user.email}</small>
                  </>
                ),
                status: <StatusBadge status={user.is_active ? "active" : "inactive"} />,
                tenants: user.business_count,
                roles: (
                  <span className="admin-tag-row">
                    {user.roles.length === 0 ? (
                      "—"
                    ) : (
                      user.roles.map((role) => <Tag key={role}>{role}</Tag>)
                    )}
                  </span>
                ),
                last: formatDate(user.last_login_at),
              }))}
              rowKey={(row, index) => items[index]?.id ?? String(index)}
            />
          </AdminCard>

          {pages > 1 && (
            <nav className="admin-pagination" aria-label="User pages">
              <button
                type="button"
                className="secondary-action admin-button"
                onClick={() => setOffset(Math.max(0, offset - limit))}
                disabled={offset === 0}
              >
                Previous
              </button>
              <span>
                Page {page} of {pages}
              </span>
              <button
                type="button"
                className="secondary-action admin-button"
                onClick={() => setOffset(offset + limit)}
                disabled={page >= pages}
              >
                Next
              </button>
            </nav>
          )}
        </>
      )}

      {inviting && (
        <InviteUserDialog
          onClose={() => setInviting(false)}
          onInvited={() => {
            setInviting(false);
            reload();
          }}
        />
      )}
    </section>
  );
}

/** The invite dialog. */
function InviteUserDialog({
  onClose,
  onInvited,
}: {
  onClose: () => void;
  onInvited: () => void;
}) {
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState("staff");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!email.trim() || !name.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await adminPost(
        "/users",
        { email: email.trim(), name: name.trim(), role },
        { reason: "User invited from the admin portal." },
      );
      onInvited();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The invitation could not be sent.");
      setBusy(false);
    }
  }

  return (
    <GuardedActionDialog
      title="Invite a user"
      description="Sends an invitation email. The user sets their own password on first sign-in."
      permission={Permission.userInvite}
      confirmLabel="Send invitation"
      destructive={false}
      onClose={onClose}
      onConfirm={async () => {
        setBusy(true);
        setError(null);
        try {
          await adminPost(
            "/users",
            { email: email.trim(), name: name.trim(), role },
            { reason: "User invited from the admin portal." },
          );
          onInvited();
        } catch (reason) {
          setError(reason instanceof Error ? reason.message : "The invitation could not be sent.");
          setBusy(false);
        }
      }}
    >
      <div className="admin-field">
        <label htmlFor="invite-email">Email</label>
        <TextInput
          id="invite-email"
          value={email}
          onChange={setEmail}
          type="email"
          inputMode="email"
          required
        />
      </div>
      <div className="admin-field">
        <label htmlFor="invite-name">Name</label>
        <TextInput id="invite-name" value={name} onChange={setName} required />
      </div>
      <div className="admin-field">
        <label htmlFor="invite-role">Role</label>
        <select id="invite-role" value={role} onChange={(event) => setRole(event.target.value)}>
          <option value="owner">Owner</option>
          <option value="admin">Admin</option>
          <option value="staff">Staff</option>
        </select>
      </div>
      {error && (
        <p className="admin-inline-error" role="alert">
          {error}
        </p>
      )}
    </GuardedActionDialog>
  );
}
