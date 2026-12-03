"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Bell, PanelRightClose, PanelRightOpen } from "lucide-react";
import { fetchApi, subscribeToEvents } from "../lib/api";
import { formatDate, formatDateTime, formatMoney } from "../lib/format";

type BubbleAttachment = {
  index: number;
  type: string;
  mime_type: string | null;
  status: string;
  extracted_text: string | null;
  media_url: string | null;
};

type BubbleMessage = {
  id: string;
  channel: string;
  content: string | null;
  received_at: string;
  attachments: BubbleAttachment[];
};

type Bubble = {
  id: string;
  customer: { id: string; name: string | null; initials: string | null };
  is_returning_customer: boolean;
  channel: string;
  state: string;
  previous_order_count: number;
  total_purchase_amount: string;
  currency: string;
  last_purchase_date: string | null;
  last_message_at: string;
  last_message_preview: string | null;
  data_as_of: string;
  link_customer_offered: boolean;
  history_url: string | null;
};

type BubbleResponse = { items: Bubble[] };

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8001";

export function BubbleOverlay({
  minimized,
  onToggleMinimize,
  onExpand,
  onCountChange,
}: {
  minimized: boolean;
  onToggleMinimize: () => void;
  onExpand: () => void;
  onCountChange?: (count: number) => void;
}) {
  const [bubbles, setBubbles] = useState<Bubble[]>([]);
  const [openId, setOpenId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Record<string, BubbleMessage[]>>({});
  const [mediaUrls, setMediaUrls] = useState<Record<string, string>>({});
  const [replyText, setReplyText] = useState("");
  const [replyBusy, setReplyBusy] = useState(false);
  const [replyStatus, setReplyStatus] = useState("");
  const mediaUrlsRef = useRef<Record<string, string>>({});

  useEffect(() => {
    const urls = mediaUrlsRef.current;
    return () => {
      Object.values(urls).forEach((u) => URL.revokeObjectURL(u));
    };
  }, []);

  useEffect(() => {
    onCountChange?.(bubbles.length);
  }, [bubbles.length, onCountChange]);

  const loadBlobUrl = useCallback(async (apiPath: string) => {
    if (mediaUrlsRef.current[apiPath]) return;
    const token =
      typeof window !== "undefined" ? window.localStorage.getItem("xenovarients_access_token") : null;
    try {
      const resp = await fetch(`${API_BASE}${apiPath}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        credentials: "include",
      });
      if (!resp.ok) return;
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      mediaUrlsRef.current[apiPath] = url;
      setMediaUrls((prev) => ({ ...prev, [apiPath]: url }));
    } catch {
      // Non-blocking preview fetch
    }
  }, []);

  const loadBubbleMessages = useCallback(
    async (bubbleId: string) => {
      try {
        const list = await fetchApi<BubbleMessage[]>(
          `/api/v1/customer-genome/returning-bubbles/${bubbleId}/messages`,
        );
        setMessages((prev) => ({ ...prev, [bubbleId]: list }));
        for (const msg of list) {
          for (const att of msg.attachments) {
            if (att.media_url && (att.type === "image" || att.type === "audio" || att.type === "video")) {
              void loadBlobUrl(att.media_url);
            }
          }
        }
      } catch {
        // Non-blocking
      }
    },
    [loadBlobUrl],
  );

  const refresh = useCallback(async () => {
    try {
      const response = await fetchApi<BubbleResponse>("/api/v1/customer-genome/returning-bubbles");
      setBubbles(response.items);
    } catch {
      // The workspace stays usable when the optional panel data is unavailable.
    }
  }, []);

  useEffect(() => {
    void refresh();
    const unsubscribe = subscribeToEvents(
      (event) => {
        if (event.type.startsWith("bubble.")) void refresh();
      },
      () => void refresh(),
    );
    const timer = window.setInterval(() => void refresh(), 30000);
    return () => {
      unsubscribe();
      window.clearInterval(timer);
    };
  }, [refresh]);

  async function setState(id: string, state: "seen" | "dismissed") {
    try {
      await fetchApi(`/api/v1/customer-genome/returning-bubbles/${id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ state }),
      });
    } catch {
      // A failed state change leaves the bubble as it was on the next refresh.
    }
    if (state === "dismissed") {
      setBubbles((current) => current.filter((bubble) => bubble.id !== id));
      if (openId === id) setOpenId(null);
    } else {
      await refresh();
    }
  }

  function toggle(bubble: Bubble) {
    if (openId === bubble.id) {
      setOpenId(null);
      return;
    }
    setOpenId(bubble.id);
    setReplyStatus("");
    void loadBubbleMessages(bubble.id);
    if (bubble.state === "new") void setState(bubble.id, "seen");
  }

  function expandToBubble(bubble: Bubble) {
    onExpand();
    setOpenId(bubble.id);
    setReplyStatus("");
    void loadBubbleMessages(bubble.id);
    if (bubble.state === "new") void setState(bubble.id, "seen");
  }

  async function sendReply(event: FormEvent<HTMLFormElement>, bubbleId: string) {
    event.preventDefault();
    const trimmed = replyText.trim();
    if (!trimmed || replyBusy) return;
    setReplyBusy(true);
    setReplyStatus("");
    try {
      const res = await fetchApi<{ ok: boolean; error_code: string | null }>(
        `/api/v1/customer-genome/returning-bubbles/${bubbleId}/reply`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ body: trimmed }),
        },
      );
      if (res.ok) {
        setReplyText("");
        setReplyStatus("Reply sent to Messenger.");
      } else {
        setReplyStatus(res.error_code ?? "Unable to send Messenger reply.");
      }
    } catch (reason) {
      setReplyStatus(reason instanceof Error ? reason.message : "Failed to send reply.");
    } finally {
      setReplyBusy(false);
    }
  }

  return (
    <aside
      className={minimized ? "bubble-dock is-minimized" : "bubble-dock"}
      aria-label="Customer messages"
    >
      {minimized ? (
        <div className="bubble-dock-rail">
          <button
            type="button"
            className="bubble-dock-icon-btn"
            onClick={onToggleMinimize}
            title="Expand customer messages"
            aria-label="Expand customer messages"
            aria-expanded={false}
          >
            <PanelRightOpen size={18} aria-hidden="true" />
          </button>

          <button
            type="button"
            className="bubble-dock-bell-btn"
            onClick={onExpand}
            title={`${bubbles.length} active returning-customer alerts`}
            aria-label={`Open customer messages (${bubbles.length} active)`}
          >
            <Bell size={18} aria-hidden="true" />
            {bubbles.length > 0 && <span className="bubble-dock-badge">{bubbles.length}</span>}
          </button>

          <div className="bubble-dock-avatars" aria-label="Incoming customer alerts">
            {bubbles.slice(0, 6).map((bubble) => (
              <button
                key={bubble.id}
                type="button"
                className="bubble-dock-avatar-btn"
                title={bubble.customer.name ?? "Customer identity unresolved"}
                aria-label={`Open message from ${bubble.customer.name ?? "unresolved customer"}`}
                onClick={() => expandToBubble(bubble)}
              >
                <span>{bubble.customer.initials ?? "?"}</span>
                {bubble.state === "new" && <i className="bubble-dock-dot" aria-hidden="true" />}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <>
          <div className="bubble-dock-head">
            <div>
              <h2>Customer messages</h2>
              <p className="muted">
                {bubbles.length} active returning-customer {bubbles.length === 1 ? "alert" : "alerts"}
              </p>
            </div>
            <button
              type="button"
              className="bubble-dock-icon-btn"
              onClick={onToggleMinimize}
              title="Minimize customer messages"
              aria-label="Minimize customer messages"
              aria-expanded={true}
            >
              <PanelRightClose size={18} aria-hidden="true" />
            </button>
          </div>

          <div className="bubble-dock-links">
            <Link className="cg-link" href="/notifications">
              View all notifications
            </Link>
          </div>

          <div className="bubble-dock-list">
            {bubbles.length === 0 ? (
              <div className="state-card empty" role="status">
                <strong>No active customer alerts</strong>
                <p>Returning buyer messages appear here when customers reach out.</p>
              </div>
            ) : (
              bubbles.map((bubble) => {
                const expanded = openId === bubble.id;
                return (
                  <article className="bubble-card" key={bubble.id}>
                    <div className="bubble-head-row">
                      <Link
                        href={`/messages?thread=${encodeURIComponent(bubble.id)}`}
                        className="bubble-head-link"
                        onClick={() => {
                          if (bubble.state === "new") void setState(bubble.id, "seen");
                        }}
                      >
                        <span className="bubble-avatar" aria-hidden="true">
                          {bubble.customer.initials ?? "?"}
                        </span>
                        <span className="bubble-title">
                          {bubble.is_returning_customer ? (
                            <>
                              <span className="chip">Returning customer</span>
                              <strong>{bubble.customer.name ?? "Customer"}</strong>
                              <span className="muted">
                                {bubble.previous_order_count} orders ·{" "}
                                {formatMoney(bubble.total_purchase_amount, bubble.currency)}
                              </span>
                            </>
                          ) : (
                            <strong>Customer identity unresolved</strong>
                          )}
                        </span>
                      </Link>
                      <button
                        className="bubble-expand-btn"
                        type="button"
                        aria-expanded={expanded}
                        aria-label={expanded ? "Collapse quick reply" : "Expand quick reply"}
                        onClick={() => toggle(bubble)}
                      >
                        {bubble.state === "new" && <span className="bubble-dot" aria-label="New message" />}
                        <span>{expanded ? "Hide" : "Quick reply"}</span>
                      </button>
                    </div>

                    {bubble.last_message_preview && (
                      <Link
                        href={`/messages?thread=${encodeURIComponent(bubble.id)}`}
                        className="bubble-preview-link"
                        onClick={() => {
                          if (bubble.state === "new") void setState(bubble.id, "seen");
                        }}
                      >
                        {bubble.last_message_preview}
                      </Link>
                    )}

                    {expanded && (
                      <>
                        <dl className="bubble-detail">
                          <div>
                            <dt>Last purchase</dt>
                            <dd>{formatDate(bubble.last_purchase_date)}</dd>
                          </div>
                          <div>
                            <dt>Message</dt>
                            <dd>{formatDateTime(bubble.last_message_at)}</dd>
                          </div>
                          <div>
                            <dt>Figures as of</dt>
                            <dd>{formatDateTime(bubble.data_as_of)}</dd>
                          </div>
                        </dl>

                        {(messages[bubble.id]?.length ?? 0) > 0 && (
                          <div className="bubble-thread">
                            {messages[bubble.id].slice(-3).map((msg) => (
                              <div key={msg.id} className="bubble-msg">
                                {msg.content && <p>{msg.content}</p>}
                                {msg.attachments.map((att) => {
                                  const blobUrl = att.media_url ? mediaUrls[att.media_url] : undefined;
                                  return (
                                    <div key={`${msg.id}-${att.index}`} className="bubble-media">
                                      {att.type === "image" && blobUrl && (
                                        <img src={blobUrl} alt={att.extracted_text || "Customer image"} />
                                      )}
                                      {att.type === "audio" && blobUrl && (
                                        <audio controls src={blobUrl} />
                                      )}
                                      {att.type === "video" && blobUrl && (
                                        <video controls src={blobUrl} />
                                      )}
                                      {att.extracted_text && (
                                        <p className="muted">Transcript/OCR: {att.extracted_text}</p>
                                      )}
                                    </div>
                                  );
                                })}
                              </div>
                            ))}
                          </div>
                        )}

                        {bubble.channel === "messenger" && (
                          <form className="bubble-reply-form" onSubmit={(e) => void sendReply(e, bubble.id)}>
                            <label className="visually-hidden" htmlFor={`reply-${bubble.id}`}>
                              Reply on Messenger
                            </label>
                            <input
                              id={`reply-${bubble.id}`}
                              type="text"
                              placeholder="Reply on Messenger…"
                              value={replyText}
                              onChange={(e) => setReplyText(e.target.value)}
                            />
                            <button className="bubble-reply-send" type="submit" disabled={replyBusy}>
                              {replyBusy ? "Sending…" : "Send"}
                            </button>
                          </form>
                        )}
                        {replyStatus && (
                          <p className="muted" role="status">
                            {replyStatus}
                          </p>
                        )}
                      </>
                    )}

                    <div className="bubble-actions">
                      {bubble.history_url && (
                        <Link
                          className="bubble-action"
                          href={`/customer-genome/history?customer_id=${encodeURIComponent(bubble.customer.id)}`}
                        >
                          View history
                        </Link>
                      )}
                      <Link
                        className="bubble-action"
                        href={`/customer-genome/product-interests?customer_id=${encodeURIComponent(
                          bubble.customer.id,
                        )}`}
                      >
                        Add to waiting list
                      </Link>
                      <button type="button" onClick={() => void setState(bubble.id, "dismissed")}>
                        Dismiss
                      </button>
                    </div>
                  </article>
                );
              })
            )}
          </div>
        </>
      )}
    </aside>
  );
}
