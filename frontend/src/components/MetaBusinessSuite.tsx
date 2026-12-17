"use client";

import Link from "next/link";
import { FormEvent, useEffect, useId, useState } from "react";
import { fetchApi } from "../lib/api";

type MetaIntegration = {
  business_id: string;
  connected: boolean;
  has_app_secret: boolean;
  has_verify_token: boolean;
  has_page_token: boolean;
  meta_business_id: string | null;
  meta_page_id: string | null;
  meta_page_name: string | null;
  meta_app_id: string | null;
  verify_token_hint: string | null;
  webhook_path: string;
  webhook_base_url?: string | null;
  oauth_ready?: boolean;
  oauth_redirect_uri?: string | null;
  pending_page_count?: number;
  supported_media: string[];
  updated_at: string | null;
  // `null` means the subscription was never attempted, which is different from a
  // failed one — a Page that was never subscribed receives no messages at all.
  page_subscribed?: boolean | null;
  page_subscribed_at?: string | null;
  page_subscribe_error?: string | null;
};

type MetaPageOption = {
  id: string;
  name: string;
};

type MetaTestResult = {
  ok: boolean;
  detail: string;
  page_id: string | null;
  page_name: string | null;
};

function generateVerifyToken(): string {
  const bytes = new Uint8Array(18);
  window.crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function MetaBusinessSuite({ showReviewLink = false }: { showReviewLink?: boolean }) {
  const formHeadingId = useId();
  const [meta, setMeta] = useState<MetaIntegration | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");

  const [businessId, setBusinessId] = useState("");
  const [pageId, setPageId] = useState("");
  const [pageName, setPageName] = useState("");
  const [appId, setAppId] = useState("");
  const [appSecret, setAppSecret] = useState("");
  const [verifyToken, setVerifyToken] = useState("");
  const [pageToken, setPageToken] = useState("");

  const [showSecret, setShowSecret] = useState(false);
  const [showPageToken, setShowPageToken] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [statusMessage, setStatusMessage] = useState("");
  const [formError, setFormError] = useState("");
  const [testResult, setTestResult] = useState<MetaTestResult | null>(null);
  const [copied, setCopied] = useState(false);
  const [copiedVerify, setCopiedVerify] = useState(false);
  const [publicBaseOverride, setPublicBaseOverride] = useState("");
  const [connectingOAuth, setConnectingOAuth] = useState(false);
  const [pendingPages, setPendingPages] = useState<MetaPageOption[]>([]);

  async function loadConfig() {
    setLoading(true);
    setLoadError("");
    try {
      const data = await fetchApi<MetaIntegration>("/api/v1/integrations/meta");
      setMeta(data);
      setBusinessId(data.meta_business_id ?? "");
      setPageId(data.meta_page_id ?? "");
      setPageName(data.meta_page_name ?? "");
      setAppId(data.meta_app_id ?? "");
      if (data.webhook_base_url) {
        setPublicBaseOverride((current) => current || data.webhook_base_url || "");
      }
      if ((data.pending_page_count ?? 0) > 0) {
        const pages = await fetchApi<MetaPageOption[]>("/api/v1/integrations/meta/oauth/pages");
        setPendingPages(pages);
      } else {
        setPendingPages([]);
      }
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : "Unable to load Meta settings.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadConfig();
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      const err = params.get("meta_error");
      if (err) setFormError(err);
      if (params.get("meta_connected") === "1") {
        setStatusMessage("Facebook Page connected and subscribed to Messenger.");
      }
      if (params.get("meta_select_page") === "1") {
        setStatusMessage("Select which Facebook Page to connect below.");
      }
    }
  }, []);

  async function handleOneClickConnect() {
    if (connectingOAuth) return;
    if (!meta?.oauth_ready) {
      setFormError(
        "One-click connect needs META_APP_ID and META_APP_SECRET in backend/.env (or saved in Manual / Advanced setup below).",
      );
      return;
    }
    setConnectingOAuth(true);
    setFormError("");
    setStatusMessage("");
    try {
      const res = await fetchApi<{ authorize_url: string }>("/api/v1/integrations/meta/oauth/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          return_origin: typeof window !== "undefined" ? window.location.origin : undefined,
        }),
      });
      window.location.href = res.authorize_url;
    } catch (reason) {
      setFormError(reason instanceof Error ? reason.message : "Could not start Meta OAuth.");
      setConnectingOAuth(false);
    }
  }

  async function handleSelectPendingPage(pageIdToConnect: string) {
    setSaving(true);
    setFormError("");
    setStatusMessage("");
    try {
      const updated = await fetchApi<MetaIntegration>("/api/v1/integrations/meta/oauth/select-page", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ page_id: pageIdToConnect }),
      });
      setMeta(updated);
      setPendingPages([]);
      setStatusMessage("Facebook Page connected and subscribed to Messenger.");
    } catch (reason) {
      setFormError(reason instanceof Error ? reason.message : "Could not connect selected Page.");
    } finally {
      setSaving(false);
    }
  }

  const origin = (
    process.env.NEXT_PUBLIC_API_BASE ||
    (typeof window !== "undefined" ? window.location.origin : "")
  ).replace(/\/$/, "");
  const effectiveOrigin = (publicBaseOverride.trim() || origin).replace(/\/$/, "");
  const webhookUrl = meta ? `${effectiveOrigin}${meta.webhook_path}` : "";

  async function copyWebhookUrl() {
    if (!webhookUrl || typeof navigator === "undefined" || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(webhookUrl);
      setCopied(true);
      setStatusMessage("Webhook callback URL copied to clipboard.");
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      setFormError("Unable to copy automatically. Select and copy the URL manually.");
    }
  }

  async function copyVerifyToken() {
    if (!verifyToken || typeof navigator === "undefined" || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(verifyToken);
      setCopiedVerify(true);
      setStatusMessage("Verify token copied to clipboard. Remember to click Save Meta settings before verifying in Meta.");
      window.setTimeout(() => setCopiedVerify(false), 2500);
    } catch {
      setFormError("Unable to copy automatically. Select and copy the verify token manually.");
    }
  }

  async function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    setSaving(true);
    setFormError("");
    setStatusMessage("");
    setTestResult(null);
    try {
      const payload: Record<string, string | null> = {
        meta_business_id: businessId.trim() || null,
        meta_page_id: pageId.trim() || null,
        meta_page_name: pageName.trim() || null,
        meta_app_id: appId.trim() || null,
      };
      if (appSecret.trim()) payload.meta_app_secret = appSecret.trim();
      if (verifyToken.trim()) payload.meta_verify_token = verifyToken.trim();
      if (pageToken.trim()) payload.meta_page_access_token = pageToken.trim();

      const updated = await fetchApi<MetaIntegration>("/api/v1/integrations/meta", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      setMeta(updated);
      setAppSecret("");
      setVerifyToken("");
      setPageToken("");
      setStatusMessage("Meta Business Suite settings saved.");
    } catch (reason) {
      setFormError(reason instanceof Error ? reason.message : "Could not save Meta settings.");
    } finally {
      setSaving(false);
    }
  }

  async function handleTest() {
    if (testing) return;
    setTesting(true);
    setFormError("");
    setStatusMessage("");
    try {
      const res = await fetchApi<MetaTestResult>("/api/v1/integrations/meta/test", {
        method: "POST",
      });
      setTestResult(res);
      if (res.ok) {
        if (res.page_id) setPageId((prev) => prev || res.page_id || "");
        if (res.page_name) setPageName((prev) => prev || res.page_name || "");
        setStatusMessage(res.detail);
      } else {
        setFormError(res.detail);
      }
    } catch (reason) {
      setFormError(reason instanceof Error ? reason.message : "Connection test failed.");
    } finally {
      setTesting(false);
    }
  }

  async function handleDisconnect() {
    if (saving) return;
    setSaving(true);
    setFormError("");
    setStatusMessage("");
    setTestResult(null);
    try {
      const cleared = await fetchApi<MetaIntegration>("/api/v1/integrations/meta", {
        method: "DELETE",
      });
      setMeta(cleared);
      setBusinessId("");
      setPageId("");
      setPageName("");
      setAppId("");
      setAppSecret("");
      setVerifyToken("");
      setPageToken("");
      setStatusMessage("Meta Business Suite disconnected.");
    } catch (reason) {
      setFormError(reason instanceof Error ? reason.message : "Could not disconnect Meta.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="screen" aria-labelledby="screen-title">
      <div className="screen-heading">
        <div>
          <p className="eyebrow">INTEGRATIONS</p>
          <h1 id="screen-title">Meta Business Suite</h1>
          <p className="muted">
            Connect your Facebook Page &amp; Messenger app to receive text, images, audio voice
            notes, and video clips directly into Customer Genome.
          </p>
        </div>
        {showReviewLink && (
          <Link className="secondary-action" href="/creator-commerce/reviews/settings">
            Review settings
          </Link>
        )}
      </div>

      {loading ? (
        <div className="state-card" role="status">
          Loading Meta integration settings…
        </div>
      ) : loadError ? (
        <div className="state-card error" role="alert">
          <strong>Unable to load settings</strong>
          <p>{loadError}</p>
        </div>
      ) : (
        meta && (
          <div className="meta-stack">
            <div className="data-card meta-status-card">
              <div className="panel-header-row">
                <div>
                  <h2>Connection status</h2>
                  <p className="muted">
                    {meta.meta_page_name
                      ? `Linked Page: ${meta.meta_page_name}${meta.meta_page_id ? ` (${meta.meta_page_id})` : ""}`
                      : "Save your Meta App Secret and Page Access Token to activate Messenger."}
                  </p>
                </div>
                <span className={meta.connected ? "chip meta-pill-ok" : "unavailable-chip"}>
                  {meta.connected ? "Connected" : "Setup needed"}
                </span>
              </div>
              <ul className="meta-checklist">
                <li>
                  <strong>App Secret:</strong> {meta.has_app_secret ? "Saved" : "Missing"}
                </li>
                <li>
                  <strong>Verify Token:</strong>{" "}
                  {meta.has_verify_token ? `Saved (${meta.verify_token_hint ?? "***"})` : "Missing"}
                </li>
                <li>
                  <strong>Page Access Token:</strong> {meta.has_page_token ? "Saved" : "Missing"}
                </li>
                <li>
                  <strong>Webhook Subscription:</strong>{" "}
                  {meta.page_subscribed === true ? (
                    "Subscribed"
                  ) : meta.page_subscribed === false ? (
                    <span className="error-text">
                      Failed — {meta.page_subscribe_error ?? "Meta refused the subscription"}
                    </span>
                  ) : (
                    "Not attempted yet"
                  )}
                </li>
                <li>
                  <strong>Media Ready:</strong> {meta.supported_media.join(", ")}
                </li>
              </ul>
            </div>

            <div className="data-card">
              <div className="meta-status-header">
                <div>
                  <h2>Quick Connect — Meta Business Suite</h2>
                  <p className="muted">
                    Log in with Facebook to automatically link your Page, save your Page Access
                    Token, and subscribe to Messenger events.
                  </p>
                </div>
                <button
                  className="primary-action"
                  type="button"
                  disabled={connectingOAuth}
                  onClick={() => void handleOneClickConnect()}
                >
                  {connectingOAuth
                    ? "Redirecting to Meta…"
                    : meta.connected
                      ? "Reconnect with Meta"
                      : "Connect with Meta Business Suite"}
                </button>
              </div>
              {!meta.oauth_ready && (
                <p className="muted" style={{ marginTop: "0.75rem" }}>
                  Ask your workspace administrator to set <code>META_APP_ID</code> and{" "}
                  <code>META_APP_SECRET</code> on the server to enable one-click connect.
                </p>
              )}
              {meta.oauth_redirect_uri && (
                <p className="muted" style={{ marginTop: "0.5rem", fontSize: "12px" }}>
                  OAuth Redirect URI (add once in Meta App → Facebook Login → Settings):{" "}
                  <code>{meta.oauth_redirect_uri}</code>
                </p>
              )}
              {pendingPages.length > 0 && (
                <div style={{ marginTop: "1rem" }}>
                  <strong>Choose a Facebook Page to connect:</strong>
                  <ul className="meta-checklist" style={{ marginTop: "0.5rem" }}>
                    {pendingPages.map((p) => (
                      <li key={p.id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "12px" }}>
                        <span>{p.name} ({p.id})</span>
                        <button
                          className="secondary-action"
                          type="button"
                          disabled={saving}
                          onClick={() => void handleSelectPendingPage(p.id)}
                        >
                          {saving ? "Connecting…" : "Connect Page"}
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            <div aria-live="polite" className="meta-feedback">
              {statusMessage && (
                <p className="cg-success" role="status">
                  {statusMessage}
                </p>
              )}
              {testResult?.ok && (
                <p className="cg-success" role="status">
                  {testResult.detail}
                </p>
              )}
              {formError && (
                <p className="state-card error" role="alert">
                  {formError}
                </p>
              )}
            </div>

            <details className="data-card">
              <summary style={{ cursor: "pointer", fontWeight: 700, fontSize: "16px" }}>
                Manual / Advanced setup (Webhook URL &amp; custom credentials)
              </summary>
              <div style={{ marginTop: "1.25rem", display: "grid", gap: "1.25rem" }}>
            <div className="data-card">
              <h2>Step 1 — Copy Webhook URL &amp; Verify Token into Meta for Developers</h2>
              <p className="muted">
                In Meta App Dashboard → Messenger → Webhooks, paste this HTTPS Callback URL and
                Verify Token, click <strong>Save Meta settings</strong> in Step 2 first, then
                verify and subscribe to <code>messages</code>.
              </p>
              <div className="meta-copy-row">
                <label className="visually-hidden" htmlFor="meta-public-base-url">
                  Public HTTPS base URL
                </label>
                <input
                  id="meta-public-base-url"
                  type="url"
                  value={publicBaseOverride}
                  onChange={(e) => setPublicBaseOverride(e.target.value)}
                  placeholder={`Public HTTPS base URL (e.g. https://your-tunnel.trycloudflare.com) — defaults to ${origin}`}
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                />
              </div>
              <div className="meta-copy-row" style={{ marginTop: "0.75rem" }}>
                <label className="visually-hidden" htmlFor="meta-webhook-url">
                  Webhook callback URL
                </label>
                <input
                  id="meta-webhook-url"
                  type="text"
                  readOnly
                  value={webhookUrl}
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                />
                <button
                  className="secondary-action"
                  type="button"
                  onClick={() => void copyWebhookUrl()}
                >
                  {copied ? "Copied" : "Copy URL"}
                </button>
              </div>
              <div className="meta-copy-row" style={{ marginTop: "0.75rem" }}>
                <label className="visually-hidden" htmlFor="meta-step1-verify-token">
                  Webhook verify token
                </label>
                <input
                  id="meta-step1-verify-token"
                  type="text"
                  value={verifyToken}
                  onChange={(e) => setVerifyToken(e.target.value)}
                  placeholder={
                    meta.has_verify_token
                      ? `Saved (${meta.verify_token_hint ?? "hidden"}) — enter or generate a new token to copy`
                      : "Click Generate token or enter a verify token"
                  }
                  autoCorrect="off"
                  autoCapitalize="none"
                  spellCheck={false}
                />
                <button
                  className="secondary-action"
                  type="button"
                  onClick={() => setVerifyToken(generateVerifyToken())}
                >
                  Generate token
                </button>
                <button
                  className="secondary-action"
                  type="button"
                  disabled={!verifyToken}
                  onClick={() => void copyVerifyToken()}
                >
                  {copiedVerify ? "Copied" : "Copy token"}
                </button>
              </div>
            </div>

            <div className="data-card">
              <h2 id={formHeadingId}>Step 2 — Meta Business Suite &amp; Page Credentials</h2>
              <p className="muted">
                Existing secret fields are kept if left blank. Open the guide under any field for
                step-by-step instructions.
              </p>

              <form
                className="meta-form"
                method="post"
                action="/api/v1/integrations/meta"
                aria-labelledby={formHeadingId}
                aria-busy={saving}
                onSubmit={(e) => void handleSave(e)}
              >
                <div className="meta-field">
                  <label htmlFor="meta-business-id">Meta Business Suite Portfolio ID</label>
                  <span id="meta-business-id-hint" className="hint">
                    Optional numeric ID for your Meta Business Suite account.
                  </span>
                  <input
                    id="meta-business-id"
                    name="meta_business_id"
                    type="text"
                    inputMode="numeric"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    aria-describedby="meta-business-id-hint"
                    value={businessId}
                    onChange={(e) => setBusinessId(e.target.value)}
                  />
                  <details className="meta-field-guide">
                    <summary>How to find Business Suite Portfolio ID</summary>
                    <ol className="meta-guide-steps">
                      <li>Open <code>business.facebook.com</code> and select your business.</li>
                      <li>Go to <strong>Settings → Business settings → Business info</strong>.</li>
                      <li>Copy your numeric <strong>Business portfolio ID</strong> (or copy the digits after <code>business_id=</code> in the page URL).</li>
                    </ol>
                  </details>
                </div>

                <div className="meta-field">
                  <label htmlFor="meta-page-id">Facebook Page ID</label>
                  <span id="meta-page-id-hint" className="hint">
                    Numeric ID of the Facebook Page receiving customer messages.
                  </span>
                  <input
                    id="meta-page-id"
                    name="meta_page_id"
                    type="text"
                    inputMode="numeric"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    aria-describedby="meta-page-id-hint"
                    value={pageId}
                    onChange={(e) => setPageId(e.target.value)}
                  />
                  <details className="meta-field-guide">
                    <summary>How to find Facebook Page ID</summary>
                    <ol className="meta-guide-steps">
                      <li>In Meta Business Suite, open <strong>Accounts → Pages</strong> and select your shop’s Page.</li>
                      <li>Copy the numeric <strong>Page ID</strong> shown under the Page title (or open your Page’s <strong>About → Page transparency</strong>).</li>
                    </ol>
                  </details>
                </div>

                <div className="meta-field">
                  <label htmlFor="meta-page-name">Facebook Page Name</label>
                  <span id="meta-page-name-hint" className="hint">
                    Display name shown in XenoDesk settings.
                  </span>
                  <input
                    id="meta-page-name"
                    name="meta_page_name"
                    type="text"
                    aria-describedby="meta-page-name-hint"
                    value={pageName}
                    onChange={(e) => setPageName(e.target.value)}
                  />
                  <details className="meta-field-guide">
                    <summary>How to check Facebook Page Name</summary>
                    <ol className="meta-guide-steps">
                      <li>Enter the exact public name of your Facebook Page, or leave blank and click <strong>Test Page connection</strong> after saving your token to auto-fill it.</li>
                    </ol>
                  </details>
                </div>

                <div className="meta-field">
                  <label htmlFor="meta-app-id">Meta App ID</label>
                  <span id="meta-app-id-hint" className="hint">
                    App ID from Meta for Developers → App Settings → Basic.
                  </span>
                  <input
                    id="meta-app-id"
                    name="meta_app_id"
                    type="text"
                    inputMode="numeric"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    aria-describedby="meta-app-id-hint"
                    value={appId}
                    onChange={(e) => setAppId(e.target.value)}
                  />
                  <details className="meta-field-guide">
                    <summary>How to get Meta App ID</summary>
                    <ol className="meta-guide-steps">
                      <li>Sign in to <code>developers.facebook.com</code> and open <strong>My Apps</strong>.</li>
                      <li>Open your app (or click <strong>Create App → Other → Business</strong> and add the <strong>Messenger</strong> product).</li>
                      <li>Go to <strong>App settings → Basic</strong> and copy <strong>App ID</strong>.</li>
                    </ol>
                  </details>
                </div>

                <div className="meta-field">
                  <label htmlFor="meta-app-secret">
                    Meta App Secret {meta.has_app_secret ? "(saved — leave blank to keep)" : "*"}
                  </label>
                  <span id="meta-app-secret-hint" className="hint">
                    Used to verify X-Hub-Signature-256 on every incoming Messenger webhook.
                  </span>
                  <div className="meta-secret-row">
                    <input
                      id="meta-app-secret"
                      name="meta_app_secret"
                      type={showSecret ? "text" : "password"}
                      required={!meta.has_app_secret}
                      autoComplete="off"
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      aria-describedby="meta-app-secret-hint"
                      value={appSecret}
                      onChange={(e) => setAppSecret(e.target.value)}
                    />
                    <button
                      className="secondary-action"
                      type="button"
                      aria-pressed={showSecret}
                      onClick={() => setShowSecret((prev) => !prev)}
                    >
                      {showSecret ? "Hide secret" : "Show secret"}
                    </button>
                  </div>
                  <details className="meta-field-guide">
                    <summary>How to get Meta App Secret</summary>
                    <ol className="meta-guide-steps">
                      <li>In <code>developers.facebook.com</code>, open your app and go to <strong>App settings → Basic</strong>.</li>
                      <li>Next to <strong>App Secret</strong>, click <strong>Show</strong> and enter your Facebook password if asked.</li>
                      <li>Copy the secret and paste it here (leave blank on future edits to keep the saved secret).</li>
                    </ol>
                  </details>
                </div>

                <div className="meta-field">
                  <label htmlFor="meta-verify-token">
                    Webhook Verify Token {meta.has_verify_token ? "(saved — leave blank to keep)" : ""}
                  </label>
                  <span id="meta-verify-token-hint" className="hint">
                    Shared string pasted in Meta Webhooks setup when verifying your Callback URL.
                  </span>
                  <div className="meta-secret-row">
                    <input
                      id="meta-verify-token"
                      name="meta_verify_token"
                      type="text"
                      autoComplete="off"
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      aria-describedby="meta-verify-token-hint"
                      value={verifyToken}
                      onChange={(e) => setVerifyToken(e.target.value)}
                    />
                    <button
                      className="secondary-action"
                      type="button"
                      onClick={() => setVerifyToken(generateVerifyToken())}
                    >
                      Generate token
                    </button>
                  </div>
                  <details className="meta-field-guide">
                    <summary>How to set Webhook Verify Token in Meta</summary>
                    <ol className="meta-guide-steps">
                      <li>You invent this token — click <strong>Generate token</strong> above and click <strong>Save Meta settings</strong> first.</li>
                      <li>In Meta for Developers, go to <strong>Messenger → Settings → Webhooks</strong> and click <strong>Add Callback URL</strong>.</li>
                      <li>Paste the <strong>Webhook Callback URL</strong> from Step 1 and this exact Verify Token, then save.</li>
                      <li>Click <strong>Add Subscriptions</strong> on your Page and enable <code>messages</code> (text, image, audio, video).</li>
                    </ol>
                  </details>
                </div>

                <div className="meta-field">
                  <label htmlFor="meta-page-token">
                    Page Access Token {meta.has_page_token ? "(saved — leave blank to keep)" : ""}
                  </label>
                  <span id="meta-page-token-hint" className="hint">
                    Requires <code>pages_messaging</code> permission so XenoDesk can fetch media &amp; send replies.
                  </span>
                  <div className="meta-secret-row">
                    <input
                      id="meta-page-token"
                      name="meta_page_access_token"
                      type={showPageToken ? "text" : "password"}
                      autoComplete="off"
                      autoCorrect="off"
                      autoCapitalize="none"
                      spellCheck={false}
                      aria-describedby="meta-page-token-hint"
                      value={pageToken}
                      onChange={(e) => setPageToken(e.target.value)}
                    />
                    <button
                      className="secondary-action"
                      type="button"
                      aria-pressed={showPageToken}
                      onClick={() => setShowPageToken((prev) => !prev)}
                    >
                      {showPageToken ? "Hide token" : "Show token"}
                    </button>
                  </div>
                  <details className="meta-field-guide">
                    <summary>How to get Page Access Token</summary>
                    <ol className="meta-guide-steps">
                      <li>In <code>developers.facebook.com</code>, open <strong>Messenger → API Setup (Access Tokens)</strong>.</li>
                      <li>Click <strong>Add or remove Pages</strong>, select your Page, and grant <code>pages_messaging</code>.</li>
                      <li>Click <strong>Generate token</strong> next to your Page, copy it immediately, paste it here, and save.</li>
                      <li>Click <strong>Test Page connection</strong> below to verify it works.</li>
                    </ol>
                  </details>
                </div>

                <div className="dashboard-actions">
                  <button className="primary-action" type="submit" disabled={saving}>
                    {saving ? "Saving…" : "Save Meta settings"}
                  </button>
                  <button
                    className="secondary-action"
                    type="button"
                    disabled={testing || saving}
                    onClick={() => void handleTest()}
                  >
                    {testing ? "Testing connection…" : "Test Page connection"}
                  </button>
                  {(meta.has_app_secret || meta.has_page_token || meta.has_verify_token) && (
                    <button
                      className="secondary-action"
                      type="button"
                      disabled={saving}
                      onClick={() => void handleDisconnect()}
                    >
                      Disconnect
                    </button>
                  )}
                </div>

              </form>
            </div>
              </div>
            </details>
          </div>
        )
      )}
    </section>
  );
}
