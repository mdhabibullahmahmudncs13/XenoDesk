"use client";

import { useState, type ReactNode } from "react";
import { AdminApiError } from "../../lib/admin/api";
import { needsReason, needsReauth } from "../../lib/admin/rbac";
import { useAdminSession } from "../../lib/admin/session";
import { AdminDialog, ReasonField, TextInput } from "./Primitives";

/**
 * The guarded-action dialog.
 *
 * **This is where the two guards become a conversation rather than a 401.**
 * The API requires a written reason in `X-Admin-Reason` and, for the
 * sensitive permissions, a single-use token in `X-Reauth-Token`. An operator
 * who discovers that from an error message has already been told "no"; this
 * dialog asks for the two things up front and then sends the request once.
 *
 * **The re-auth token is fetched immediately before the request and never
 * held.** It is bound to one action and consumed on use, so a token kept in
 * state could be spent by the wrong click.
 */
export function GuardedActionDialog({
  title,
  description,
  permission,
  confirmLabel,
  destructive = true,
  children,
  onConfirm,
  onClose,
}: {
  title: string;
  description?: string;
  /** The permission the action requires. It decides which guards apply. */
  permission: string;
  confirmLabel: string;
  destructive?: boolean;
  /** Extra fields the action needs, rendered above the guards. */
  children?: ReactNode;
  /**
   * The action itself. It receives the reason and the re-auth token, and
   * sends them as the two headers.
   */
  onConfirm: (proof: { reason: string; reauthToken?: string }) => Promise<void>;
  onClose: () => void;
}) {
  const { reauth } = useAdminSession();
  const [reason, setReason] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const wantsReason = needsReason(permission);
  const wantsReauth = needsReauth(permission);
  const reasonReady = !wantsReason || reason.trim().length >= 10;
  const proofReady = !wantsReauth || password.length > 0 || totpCode.length >= 6;
  const ready = reasonReady && proofReady && !busy;

  async function confirm() {
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      let reauthToken: string | undefined;
      if (wantsReauth) {
        reauthToken = await reauth(permission, {
          ...(password ? { password } : {}),
          ...(totpCode ? { totpCode } : {}),
        });
      }
      await onConfirm({ reason: reason.trim(), ...(reauthToken ? { reauthToken } : {}) });
    } catch (reason2) {
      setError(
        reason2 instanceof AdminApiError || reason2 instanceof Error
          ? reason2.message
          : "The action failed.",
      );
      setBusy(false);
    }
  }

  return (
    <AdminDialog
      title={title}
      {...(description ? { description } : {})}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="secondary-action" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            type="button"
            className={destructive ? "admin-danger-button" : "primary-action"}
            onClick={confirm}
            disabled={!ready}
          >
            {busy ? "Working…" : confirmLabel}
          </button>
        </>
      }
    >
      <div className="admin-form">
        {children}

        {wantsReason && (
          <ReasonField id="admin-action-reason" value={reason} onChange={setReason} />
        )}

        {wantsReauth && (
          <>
            <p className="admin-guard-note">
              This action needs a fresh proof of identity. Enter your password or a
              two-factor code.
            </p>
            <div className="admin-field">
              <label htmlFor="admin-action-password">Password</label>
              <input
                id="admin-action-password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </div>
            <div className="admin-field">
              <label htmlFor="admin-action-totp">Two-factor code</label>
              <TextInput
                id="admin-action-totp"
                value={totpCode}
                onChange={setTotpCode}
                inputMode="numeric"
                placeholder="123456"
              />
              <small className="admin-field-hint">
                Either the password or the code is enough.
              </small>
            </div>
          </>
        )}

        {error && (
          <p className="admin-inline-error" role="alert">
            {error}
          </p>
        )}
      </div>
    </AdminDialog>
  );
}
