"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { ShieldCheck } from "lucide-react";
import { AdminApiError, adminPost } from "../../lib/admin/api";
import { useAdminSession } from "../../lib/admin/session";
import type { EnrolmentResponse } from "../../lib/admin/types";
import { TextInput } from "./Primitives";

/**
 * The admin sign-in screen.
 *
 * **Two-factor enrolment is part of signing in, not a separate product.** An
 * account without an enrolled secret cannot be used at all, so the login form
 * opens the enrolment flow when the API says enrolment is required. The
 * secret is shown once, here, and never again — which is why the screen says
 * so plainly.
 */
export function AdminLogin() {
  const { signIn } = useAdminSession();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [enrolment, setEnrolment] = useState<EnrolmentResponse | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await signIn(email.trim().toLowerCase(), password, totpCode.trim() || undefined);
      router.replace("/admin");
    } catch (reason) {
      setError(
        reason instanceof AdminApiError
          ? reason.message
          : reason instanceof Error
            ? reason.message
            : "Unable to sign in.",
      );
      setBusy(false);
    }
  }

  /** Start two-factor enrolment. This is a button, not a form submit. */
  async function startEnrolment() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await adminPost<EnrolmentResponse>("/auth/enrol/start", {
        email: email.trim().toLowerCase(),
        password,
      });
      setEnrolment(result);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Enrolment could not be started.");
    } finally {
      setBusy(false);
    }
  }

  async function confirmEnrolment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await adminPost("/auth/enrol/confirm", {
        email: email.trim().toLowerCase(),
        password,
        totp_code: totpCode.trim(),
      });
      await signIn(email.trim().toLowerCase(), password, totpCode.trim());
      router.replace("/admin");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Enrolment could not be confirmed.");
      setBusy(false);
    }
  }

  if (enrolment) {
    return (
      <main className="admin-auth-page">
        <section className="admin-auth-card" aria-labelledby="enrol-title">
          <p className="eyebrow">TWO-FACTOR ENROLMENT</p>
          <h1 id="enrol-title">Set up your authenticator</h1>
          <p className="muted">
            Add this secret to your authenticator app, then enter the six-digit code it
            shows. The secret is shown once and never again.
          </p>

          <div className="admin-secret">
            <code>{enrolment.secret}</code>
            <p className="admin-field-hint">
              Or scan it from your authenticator app:
            </p>
            <p className="admin-secret-uri">{enrolment.provisioning_uri}</p>
          </div>

          <form onSubmit={confirmEnrolment} className="admin-form">
            <div className="admin-field">
              <label htmlFor="enrol-code">Authenticator code</label>
              <TextInput
                id="enrol-code"
                value={totpCode}
                onChange={setTotpCode}
                inputMode="numeric"
                placeholder="123456"
                required
              />
            </div>
            {error && (
              <p className="admin-inline-error" role="alert">
                {error}
              </p>
            )}
            <button className="primary-action" type="submit" disabled={busy}>
              {busy ? "Checking…" : "Confirm enrolment"}
            </button>
          </form>
        </section>
      </main>
    );
  }

  return (
    <main className="admin-auth-page">
      <section className="admin-auth-card" aria-labelledby="admin-login-title">
        <p className="eyebrow">XENODESK PLATFORM</p>
        <h1 id="admin-login-title">Admin sign in</h1>
        <p className="muted">
          <ShieldCheck size={15} aria-hidden="true" /> Two-factor authentication is
          mandatory for every platform account.
        </p>

        <form onSubmit={submit} className="admin-form">
          <div className="admin-field">
            <label htmlFor="admin-email">Email</label>
            <TextInput
              id="admin-email"
              value={email}
              onChange={setEmail}
              type="email"
              inputMode="email"
              autoComplete="username"
              required
            />
          </div>
          <div className="admin-field">
            <label htmlFor="admin-password">Password</label>
            <input
              id="admin-password"
              type="password"
              autoComplete="current-password"
              minLength={8}
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
          </div>
          <div className="admin-field">
            <label htmlFor="admin-totp">Two-factor code</label>
            <TextInput
              id="admin-totp"
              value={totpCode}
              onChange={setTotpCode}
              inputMode="numeric"
              placeholder="123456"
              autoComplete="one-time-code"
            />
            <small className="admin-field-hint">
              Leave blank if this is your first sign-in — you will be asked to enrol.
            </small>
          </div>

          {error && (
            <p className="admin-inline-error" role="alert">
              {error}
            </p>
          )}

          <button className="primary-action" type="submit" disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
          <button
            className="secondary-action admin-auth-secondary"
            type="button"
            onClick={startEnrolment}
            disabled={busy || !email || !password}
          >
            Set up two-factor
          </button>
        </form>
      </section>
    </main>
  );
}
