"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { fetchApi } from "../lib/api";
import { formatDateTime } from "../lib/format";

type ReviewItem = {
  review_request_id: string;
  reply_id: string;
  customer_id: string;
  order_id: string | null;
  content: string;
  channel: string;
  received_at: string;
  consent_state: string | null;
};

type CardPreview = {
  id: string;
  review_request_id: string;
  display_text: string;
  display_label: string;
  is_anonymous: boolean;
  template_version: string;
  state: string;
};

type ReviewSettings = {
  id: string;
  delay_days: number;
  send_window_start: string;
  send_window_end: string;
  reply_window_days: number;
  channel_order: string[];
};

type ReviewExport = {
  items: {
    review_request_id: string;
    reply_id: string;
    content: string;
    customer_id: string | null;
    customer_name: string | null;
    consent_state: string;
  }[];
  revoked_count: number;
};

type Tab = "library" | "cards" | "settings" | "export";

export function ReviewsWorkspace({ tab = "library" }: { tab?: Tab }) {
  const [items, setItems] = useState<ReviewItem[]>([]);
  const [consentFilter, setConsentFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [card, setCard] = useState<CardPreview | null>(null);

  const [exportData, setExportData] = useState<ReviewExport | null>(null);

  const [delayDays, setDelayDays] = useState("7");
  const [windowStart, setWindowStart] = useState("09:00");
  const [windowEnd, setWindowEnd] = useState("20:00");
  const [replyDays, setReplyDays] = useState("14");
  const [channelsText, setChannelsText] = useState("email, sms");
  const [savingSettings, setSavingSettings] = useState(false);

  const loadLibrary = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const qs = consentFilter ? `?consent_state=${encodeURIComponent(consentFilter)}` : "";
      const res = await fetchApi<{ items: ReviewItem[] }>(
        `/api/v1/creator-commerce/reviews/library${qs}`,
      );
      setItems(res.items);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to load review library.");
    } finally {
      setLoading(false);
    }
  }, [consentFilter]);

  const loadSettings = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await fetchApi<ReviewSettings>("/api/v1/creator-commerce/reviews/settings");
      setDelayDays(String(data.delay_days));
      setWindowStart(data.send_window_start);
      setWindowEnd(data.send_window_end);
      setReplyDays(String(data.reply_window_days));
      setChannelsText((data.channel_order ?? ["email", "sms"]).join(", "));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to load review settings.");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadExport = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await fetchApi<ReviewExport>("/api/v1/creator-commerce/reviews/export");
      setExportData(data);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to load review export.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (tab === "settings") {
      void loadSettings();
    } else if (tab === "export" || tab === "cards") {
      void loadLibrary();
      void loadExport();
    } else {
      void loadLibrary();
    }
  }, [tab, loadLibrary, loadSettings, loadExport]);

  async function setConsent(item: ReviewItem, nextState: "approved" | "anonymous" | "revoked") {
    setBusyId(item.review_request_id);
    setError("");
    setNotice("");
    try {
      await fetchApi(`/api/v1/creator-commerce/reviews/${item.review_request_id}/permission`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          state: nextState,
          consent_method: "manual",
          review_reply_id: item.reply_id,
        }),
      });
      setNotice(`Consent updated to ${nextState}.`);
      await loadLibrary();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to update consent.");
    } finally {
      setBusyId(null);
    }
  }

  async function generateCard(reviewRequestId: string) {
    setBusyId(reviewRequestId);
    setError("");
    setNotice("");
    try {
      const created = await fetchApi<CardPreview>(
        `/api/v1/creator-commerce/reviews/${reviewRequestId}/card`,
        { method: "POST" },
      );
      setCard(created);
      setNotice("Marketing card generated from consented review.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to generate marketing card.");
    } finally {
      setBusyId(null);
    }
  }

  async function saveSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (savingSettings) return;
    setSavingSettings(true);
    setError("");
    setNotice("");
    try {
      const channels = channelsText
        .split(",")
        .map((c) => c.trim().toLowerCase())
        .filter(Boolean);
      await fetchApi("/api/v1/creator-commerce/reviews/settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          delay_days: Number(delayDays),
          send_window_start: windowStart,
          send_window_end: windowEnd,
          reply_window_days: Number(replyDays),
          channel_order: channels,
        }),
      });
      setNotice("Review settings saved.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to save review settings.");
    } finally {
      setSavingSettings(false);
    }
  }

  function downloadExportJson() {
    if (!exportData) return;
    const blob = new Blob([JSON.stringify(exportData, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "consented-reviews.json";
    link.click();
    URL.revokeObjectURL(url);
  }

  return (
    <section className="screen" aria-labelledby="screen-title">
      <div className="screen-heading">
        <div>
          <p className="eyebrow">CREATOR COMMERCE</p>
          <h1 id="screen-title">Reviews &amp; Marketing Cards</h1>
          <p className="muted">
            Capture customer feedback, enforce publication consent, and generate shareable
            marketing cards.
          </p>
        </div>
        <nav className="cc-subnav" aria-label="Reviews sections">
          <Link
            className={tab === "library" ? "primary-action" : "secondary-action"}
            href="/creator-commerce/reviews"
          >
            Review library
          </Link>
          <Link
            className={tab === "cards" || tab === "export" ? "primary-action" : "secondary-action"}
            href="/creator-commerce/reviews/cards"
          >
            Cards &amp; export
          </Link>
          <Link
            className={tab === "settings" ? "primary-action" : "secondary-action"}
            href="/creator-commerce/reviews/settings"
          >
            Review settings
          </Link>
        </nav>
      </div>

      {notice && (
        <p className="cg-success" role="status">
          {notice}
        </p>
      )}
      {error && (
        <p className="state-card error" role="alert">
          {error}
        </p>
      )}

      {tab === "settings" ? (
        <div className="data-card">
          <h2>Review Request Schedule</h2>
          <form className="meta-form" onSubmit={(e) => void saveSettings(e)}>
            <div className="meta-field">
              <label htmlFor="rev-delay">Days after delivery to request review</label>
              <input
                id="rev-delay"
                type="number"
                min={0}
                max={365}
                value={delayDays}
                onChange={(e) => setDelayDays(e.target.value)}
              />
            </div>
            <div className="quote-field-grid">
              <div className="meta-field">
                <label htmlFor="rev-start">Send window start (HH:MM)</label>
                <input
                  id="rev-start"
                  type="text"
                  pattern="\d{2}:\d{2}"
                  value={windowStart}
                  onChange={(e) => setWindowStart(e.target.value)}
                />
              </div>
              <div className="meta-field">
                <label htmlFor="rev-end">Send window end (HH:MM)</label>
                <input
                  id="rev-end"
                  type="text"
                  pattern="\d{2}:\d{2}"
                  value={windowEnd}
                  onChange={(e) => setWindowEnd(e.target.value)}
                />
              </div>
            </div>
            <div className="meta-field">
              <label htmlFor="rev-window">Reply capture window (days)</label>
              <input
                id="rev-window"
                type="number"
                min={1}
                max={365}
                value={replyDays}
                onChange={(e) => setReplyDays(e.target.value)}
              />
            </div>
            <div className="meta-field">
              <label htmlFor="rev-channels">Channel fallback order (comma-separated)</label>
              <input
                id="rev-channels"
                type="text"
                value={channelsText}
                onChange={(e) => setChannelsText(e.target.value)}
              />
            </div>
            <div className="dashboard-actions">
              <button className="primary-action" type="submit" disabled={savingSettings}>
                {savingSettings ? "Saving…" : "Save settings"}
              </button>
            </div>
          </form>
        </div>
      ) : (
        <div className="meta-stack">
          {card && (
            <article className="data-card cc-card-preview" aria-label="Generated marketing card">
              <div className="panel-header-row">
                <div>
                  <span className="chip">{card.display_label}</span>
                  <h2>{card.is_anonymous ? "Anonymous buyer" : "Approved customer quote"}</h2>
                </div>
                <span className="muted">Template {card.template_version}</span>
              </div>
              <blockquote className="cc-blockquote">“{card.display_text}”</blockquote>
            </article>
          )}

          {(tab === "cards" || tab === "export") && exportData && (
            <div className="data-card">
              <div className="panel-header-row">
                <div>
                  <h2>Exportable Reviews</h2>
                  <p className="muted">
                    {exportData.items.length} approved/anonymous reviews · {exportData.revoked_count}{" "}
                    revoked skipped
                  </p>
                </div>
                <button
                  className="secondary-action"
                  type="button"
                  disabled={exportData.items.length === 0}
                  onClick={downloadExportJson}
                >
                  Download JSON
                </button>
              </div>
            </div>
          )}

          <div className="data-card">
            <div className="panel-header-row">
              <h2>Captured Customer Replies</h2>
              <div className="cg-field">
                <label htmlFor="consent-filter">Consent state</label>
                <select
                  id="consent-filter"
                  value={consentFilter}
                  onChange={(e) => setConsentFilter(e.target.value)}
                >
                  <option value="">All states</option>
                  <option value="pending">Pending</option>
                  <option value="approved">Approved</option>
                  <option value="anonymous">Anonymous</option>
                  <option value="revoked">Revoked</option>
                </select>
              </div>
            </div>

            {loading ? (
              <p className="muted">Loading reviews…</p>
            ) : items.length === 0 ? (
              <div className="state-card empty" role="status">
                <strong>No captured reviews yet</strong>
                <p>Replies matching sent review requests appear here automatically.</p>
              </div>
            ) : (
              <div className="table-scroll-region" role="region" aria-label="Review library" tabIndex={0}>
                <table className="data-table">
                  <caption>Customer review replies and consent actions</caption>
                  <thead>
                    <tr>
                      <th scope="col">Review</th>
                      <th scope="col">Channel</th>
                      <th scope="col">Received</th>
                      <th scope="col">Consent</th>
                      <th scope="col">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((item) => {
                      const state = item.consent_state ?? "pending";
                      const busy = busyId === item.review_request_id;
                      return (
                        <tr key={item.reply_id}>
                          <td>{item.content}</td>
                          <td>{item.channel}</td>
                          <td>{formatDateTime(item.received_at)}</td>
                          <td>
                            <span className="chip">{state}</span>
                          </td>
                          <td>
                            <div className="cc-row-buttons">
                              {state === "pending" && (
                                <>
                                  <button
                                    className="secondary-action"
                                    type="button"
                                    disabled={busy}
                                    onClick={() => void setConsent(item, "approved")}
                                  >
                                    Approve
                                  </button>
                                  <button
                                    className="secondary-action"
                                    type="button"
                                    disabled={busy}
                                    onClick={() => void setConsent(item, "anonymous")}
                                  >
                                    Anonymous
                                  </button>
                                </>
                              )}
                              {(state === "approved" || state === "anonymous") && (
                                <>
                                  <button
                                    className="primary-action"
                                    type="button"
                                    disabled={busy}
                                    onClick={() => void generateCard(item.review_request_id)}
                                  >
                                    Create card
                                  </button>
                                  <button
                                    className="secondary-action"
                                    type="button"
                                    disabled={busy}
                                    onClick={() => void setConsent(item, "revoked")}
                                  >
                                    Revoke
                                  </button>
                                </>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
