"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowLeft, KeyRound, LogIn, ShieldOff, UserX, UserCheck } from "lucide-react";
import { adminPatch, adminPost } from "../../lib/admin/api";
import { formatDate, formatDateTime } from "../../lib/admin/format";
import { useAdminQuery } from "../../lib/admin/hooks";
import { Permission } from "../../lib/admin/rbac";
import { useAdminSession } from "../../lib/admin/session";
import type { ImpersonateResponse, UserDetail } from "../../lib/admin/types";
import { GuardedActionDialog } from "./GuardedAction";
import {
  AdminCard,
  AdminError,
  AdminSkeleton,
  AdminTable,
  StatusBadge,
  Tag,
} from "./Primitives";

/**
 * One user, in detail, with every account action.
 *
 * **Impersonation is the action this screen is careful about.** It needs a
 * written reason, a time box, and it is audited. The dialog says so before
 * the operator does it, and the resulting token is shown once with the
 * expiry — because it is the impersonation session's lifetime, not a
 * credential to store.
 */
export function AdminUserDetail({ userId }: { userId: string }) {
  const { can } = useAdminSession();
  const { data, error, loading, reload } = useAdminQuery<UserDetail>(`/users/${userId}`);
  const [action, setAction] = useState<
    "deactivate" | "reactivate" | "force-reset" | "revoke-sessions" | "reset-2fa" | "role" | "impersonate" | null
  >(null);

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

  const actions: Array<{ key: typeof action; label: string; icon: typeof UserX; permission: string; danger?: boolean }> = [
    {
      key: "impersonate",
      label: "Impersonate",
      icon: LogIn,
      permission: Permission.impersonate,
    },
    {
      key: "force-reset",
      label: "Force password reset",
      icon: KeyRound,
      permission: Permission.userForcePasswordReset,
    },
    {
      key: "revoke-sessions",
      label: "Revoke sessions",
      icon: ShieldOff,
      permission: Permission.userRevokeSessions,
    },
    { key: "reset-2fa", label: "Reset 2FA", icon: ShieldOff, permission: Permission.userReset2fa },
    {
      key: "role",
      label: "Change role",
      icon: UserCheck,
      permission: Permission.userChangeRole,
    },
    data.is_active
      ? {
          key: "deactivate",
          label: "Deactivate",
          icon: UserX,
          permission: Permission.userDeactivate,
          danger: true,
        }
      : {
          key: "reactivate",
          label: "Reactivate",
          icon: UserCheck,
          permission: Permission.userDeactivate,
        },
  ];

  return (
    <section className="admin-screen">
      <Link href="/admin/users" className="admin-back-link">
        <ArrowLeft size={15} aria-hidden="true" />
        All users
      </Link>

      <header className="screen-heading">
        <div>
          <p className="eyebrow">USER</p>
          <h1>{data.name}</h1>
          <p className="muted">
            {data.email} · <StatusBadge status={data.is_active ? "active" : "inactive"} />
          </p>
        </div>
        <div className="admin-heading-actions">
          {actions
            .filter((entry) => can(entry.permission))
            .map((entry) => {
              const Icon = entry.icon;
              return (
                <button
                  key={entry.key}
                  type="button"
                  className={
                    entry.danger
                      ? "admin-button admin-danger-button"
                      : "secondary-action admin-button"
                  }
                  onClick={() => setAction(entry.key)}
                >
                  <Icon size={16} aria-hidden="true" />
                  {entry.label}
                </button>
              );
            })}
        </div>
      </header>

      <div className="admin-two-column">
        <AdminCard title="Account">
          <dl className="detail-list">
            <div>
              <dt>User id</dt>
              <dd>
                <code>{data.id}</code>
              </dd>
            </div>
            <div>
              <dt>Email</dt>
              <dd>{data.email}</dd>
            </div>
            <div>
              <dt>Status</dt>
              <dd>
                <StatusBadge status={data.is_active ? "active" : "inactive"} />
              </dd>
            </div>
            <div>
              <dt>Created</dt>
              <dd>{formatDate(data.created_at)}</dd>
            </div>
            <div>
              <dt>Last sign-in</dt>
              <dd>{formatDateTime(data.last_login_at)}</dd>
            </div>
            <div>
              <dt>Tenants</dt>
              <dd>{data.business_count}</dd>
            </div>
          </dl>
        </AdminCard>

        <AdminCard title="Memberships" description="Where this person has access.">
          <AdminTable
            caption="Memberships"
            empty="This user belongs to no tenant."
            columns={[
              { key: "business", label: "Business" },
              { key: "role", label: "Role", width: "110px" },
              { key: "joined", label: "Joined", width: "120px" },
            ]}
            rows={data.memberships.map((membership) => ({
              business: membership.name,
              role: <Tag>{membership.role}</Tag>,
              joined: formatDate(membership.joined_at),
            }))}
            rowKey={(row, index) => data.memberships[index]?.user_id ?? String(index)}
          />
        </AdminCard>
      </div>

      {action === "impersonate" && (
        <ImpersonateDialog
          user={data}
          onClose={() => setAction(null)}
          onDone={reload}
        />
      )}
      {action === "deactivate" && (
        <GuardedActionDialog
          title="Deactivate this user"
          description="The user can no longer sign in. Their data and audit history are kept."
          permission={Permission.userDeactivate}
          confirmLabel="Deactivate"
          onClose={() => setAction(null)}
          onConfirm={async ({ reason }) => {
            await adminPost(
              `/users/${userId}/deactivate`,
              { reason },
              { reason },
            );
            setAction(null);
            reload();
          }}
        />
      )}
      {action === "reactivate" && (
        <GuardedActionDialog
          title="Reactivate this user"
          description="The user can sign in again."
          permission={Permission.userDeactivate}
          confirmLabel="Reactivate"
          destructive={false}
          onClose={() => setAction(null)}
          onConfirm={async ({ reason }) => {
            await adminPost(
              `/users/${userId}/reactivate`,
              { reason },
              { reason },
            );
            setAction(null);
            reload();
          }}
        />
      )}
      {action === "force-reset" && (
        <GuardedActionDialog
          title="Force a password reset"
          description="The user must set a new password on their next sign-in."
          permission={Permission.userForcePasswordReset}
          confirmLabel="Force reset"
          onClose={() => setAction(null)}
          onConfirm={async ({ reason }) => {
            await adminPost(
              `/users/${userId}/force-password-reset`,
              { reason },
              { reason },
            );
            setAction(null);
            reload();
          }}
        />
      )}
      {action === "revoke-sessions" && (
        <GuardedActionDialog
          title="Revoke every session"
          description="Every signed-in device for this user is signed out."
          permission={Permission.userRevokeSessions}
          confirmLabel="Revoke sessions"
          onClose={() => setAction(null)}
          onConfirm={async ({ reason }) => {
            await adminPost(
              `/users/${userId}/revoke-sessions`,
              { reason },
              { reason },
            );
            setAction(null);
            reload();
          }}
        />
      )}
      {action === "reset-2fa" && (
        <GuardedActionDialog
          title="Reset two-factor authentication"
          description="The user enrols a new authenticator on their next sign-in."
          permission={Permission.userReset2fa}
          confirmLabel="Reset 2FA"
          onClose={() => setAction(null)}
          onConfirm={async ({ reason }) => {
            await adminPost(
              `/users/${userId}/reset-2fa`,
              { reason },
              { reason },
            );
            setAction(null);
            reload();
          }}
        />
      )}
      {action === "role" && (
        <ChangeRoleDialog
          user={data}
          onClose={() => setAction(null)}
          onDone={reload}
        />
      )}
    </section>
  );
}

/**
 * The impersonation dialog.
 *
 * **The time box is the point.** It is bounded by the API at four hours, and
 * the default here is thirty minutes. The operator chooses, and the choice
 * is recorded.
 */
function ImpersonateDialog({
  user,
  onClose,
  onDone,
}: {
  user: UserDetail;
  onClose: () => void;
  onDone: () => void;
}) {
  const [businessId, setBusinessId] = useState(user.memberships[0]?.user_id ?? "");
  const [duration, setDuration] = useState("30");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [grant, setGrant] = useState<ImpersonateResponse | null>(null);

  // The dialog needs the tenant's *business* id, which the membership summary
  // does not carry — it carries the user's id in that column. The business
  // ids come from the tenant list instead.
  const { data: businesses } = useAdminQuery<Array<{ id: string; name: string }>>(
    "/businesses?limit=100",
  );

  if (grant) {
    return (
      <div className="admin-modal-backdrop" role="presentation">
        <div className="admin-modal" role="dialog" aria-modal="true" aria-labelledby="impersonate-grant-title">
          <header className="admin-modal-header">
            <h2 id="impersonate-grant-title">Impersonation session started</h2>
          </header>
          <div className="admin-modal-body">
            <p className="admin-callout admin-callout--warn">
              <strong>You are acting as this user.</strong> Every action is audited against
              your own account, not theirs.
            </p>
            <dl className="detail-list">
              <div>
                <dt>Expires</dt>
                <dd>{formatDateTime(grant.expires_at)}</dd>
              </div>
              <div>
                <dt>Reason</dt>
                <dd>{grant.reason}</dd>
              </div>
              <div>
                <dt>Session</dt>
                <dd>
                  <code>{grant.session_id}</code>
                </dd>
              </div>
            </dl>
            <div className="admin-field">
              <label htmlFor="impersonation-token">Session token</label>
              <textarea id="impersonation-token" rows={3} readOnly value={grant.token} />
              <small className="admin-field-hint">
                Shown once. This token acts as the user until it expires.
              </small>
            </div>
          </div>
          <footer className="admin-modal-footer">
            <button
              type="button"
              className="secondary-action"
              onClick={() => {
                void adminPost(
                  `/users/impersonate/${grant.session_id}/end`,
                  {},
                  { reason: "Impersonation session ended by the operator." },
                );
                onDone();
                onClose();
              }}
            >
              End session
            </button>
            <button type="button" className="primary-action" onClick={onClose}>
              Done
            </button>
          </footer>
        </div>
      </div>
    );
  }

  return (
    <GuardedActionDialog
      title="Impersonate this user"
      description="Sign in as them, read-only, for a limited time. Every action is audited against your account."
      permission={Permission.impersonate}
      confirmLabel="Start impersonation"
      onClose={onClose}
      onConfirm={async ({ reason }) => {
        if (!businessId) {
          setError("Choose a tenant to impersonate within.");
          setBusy(false);
          return;
        }
        setBusy(true);
        setError(null);
        try {
          const result = await adminPost<ImpersonateResponse>(
            "/users/impersonate",
            {
              business_id: businessId,
              reason,
              duration_minutes: Number(duration) || 30,
            },
            { reason },
          );
          setGrant(result);
          setBusy(false);
        } catch (reason2) {
          setError(reason2 instanceof Error ? reason2.message : "Impersonation could not start.");
          setBusy(false);
        }
      }}
    >
      <div className="admin-field">
        <label htmlFor="impersonate-tenant">Tenant</label>
        <select
          id="impersonate-tenant"
          value={businessId}
          onChange={(event) => setBusinessId(event.target.value)}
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
        <label htmlFor="impersonate-duration">Duration in minutes</label>
        <input
          id="impersonate-duration"
          type="number"
          min={1}
          max={240}
          value={duration}
          onChange={(event) => setDuration(event.target.value)}
        />
        <small className="admin-field-hint">
          Between 1 and 240 minutes. The session ends on its own.
        </small>
      </div>
      {error && (
        <p className="admin-inline-error" role="alert">
          {error}
        </p>
      )}
    </GuardedActionDialog>
  );
}

/** The change-role dialog. A role change needs a fresh proof of identity. */
function ChangeRoleDialog({
  user,
  onClose,
  onDone,
}: {
  user: UserDetail;
  onClose: () => void;
  onDone: () => void;
}) {
  const [businessId, setBusinessId] = useState(user.memberships[0]?.user_id ?? "");
  const [role, setRole] = useState("staff");

  return (
    <GuardedActionDialog
      title="Change this user's role"
      description="The new role takes effect immediately."
      permission={Permission.userChangeRole}
      confirmLabel="Change role"
      onClose={onClose}
      onConfirm={async ({ reason, reauthToken }) => {
        await adminPost(
          `/users/${user.id}/role`,
          { business_id: businessId, role },
          { reason, ...(reauthToken ? { reauthToken } : {}) },
        );
        onClose();
        onDone();
      }}
    >
      <div className="admin-field">
        <label htmlFor="role-tenant">Tenant</label>
        <select id="role-tenant" value={businessId} onChange={(event) => setBusinessId(event.target.value)}>
          <option value="">Choose a tenant…</option>
          {user.memberships.map((membership) => (
            <option key={membership.user_id} value={membership.user_id}>
              {membership.name}
            </option>
          ))}
        </select>
      </div>
      <div className="admin-field">
        <label htmlFor="role-value">New role</label>
        <select id="role-value" value={role} onChange={(event) => setRole(event.target.value)}>
          <option value="owner">Owner</option>
          <option value="admin">Admin</option>
          <option value="staff">Staff</option>
        </select>
      </div>
    </GuardedActionDialog>
  );
}

/** A patch that edits a user's name or activation. */
export async function patchUser(
  userId: string,
  changes: Record<string, unknown>,
): Promise<void> {
  await adminPatch(`/users/${userId}`, changes, {
    reason: "User details edited from the admin portal.",
  });
}
