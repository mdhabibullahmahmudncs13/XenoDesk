"use client";

import { FormEvent, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { MessageSquare, Search, Send } from "lucide-react";
import { fetchApi, subscribeToEvents } from "../lib/api";
import { contactOf, formatDate, formatDateTime, formatMoney } from "../lib/format";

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

type OutboundMessage = {
  id: string;
  channel: string;
  content: string;
  sent_at: string;
  ok: boolean;
  error_code: string | null;
};

type Bubble = {
  id: string;
  customer: { id: string; name: string | null; initials: string | null };
  is_returning_customer: boolean;
  conversation_id: string;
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

type HistoryEntry = {
  id: string;
  source_order_id: string;
  ordered_at: string;
  status: string;
  qualifying: boolean;
  total_amount: string;
  currency: string;
  items: { product_name: string; quantity: number }[];
};

type CustomerHistoryResponse = {
  customer_id: string;
  name: string | null;
  order_count: number;
  total_spend: string;
  currency: string;
  last_purchase_at: string | null;
  items: HistoryEntry[];
};

type WaitingGroup = {
  product_id: string;
  product_name: string;
  variant_id: string;
  variant_name: string;
  stock_on_hand: number;
  is_available: boolean;
  entries: {
    interest_id: string;
    customer_id: string;
    contact_channel: string;
    quantity: number | null;
  }[];
};

type CustomerMatch = {
  id: string;
  name: string | null;
  phone_e164: string | null;
  email_normalised: string | null;
  order_count: number;
};

type FilterTab = "all" | "messenger" | "unread" | "unresolved";

const QUICK_REPLIES = [
  "Back in stock!",
  "Added to waiting list",
  "Checking stock now",
] as const;

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8001";

function formatRelative(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const diffMin = Math.floor((Date.now() - date.getTime()) / 60000);
  if (diffMin < 1) return "Just now";
  if (diffMin < 60) return `${diffMin}m`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h`;
  return formatDate(iso);
}

function MessagesInboxView() {
  const router = useRouter();
  const params = useSearchParams();
  const threadParam = params.get("thread");

  const [bubbles, setBubbles] = useState<Bubble[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(threadParam);
  const [filter, setFilter] = useState<FilterTab>("all");
  const [query, setQuery] = useState("");

  const [messagesByBubble, setMessagesByBubble] = useState<Record<string, BubbleMessage[]>>({});
  const [sentByBubble, setSentByBubble] = useState<Record<string, OutboundMessage[]>>({});
  const [mediaUrls, setMediaUrls] = useState<Record<string, string>>({});
  const [threadLoading, setThreadLoading] = useState(false);

  const [replyText, setReplyText] = useState("");
  const [replyBusy, setReplyBusy] = useState(false);
  const [replyError, setReplyError] = useState("");

  const [history, setHistory] = useState<CustomerHistoryResponse | null>(null);
  const [waitingGroups, setWaitingGroups] = useState<WaitingGroup[]>([]);
  const [contextLoading, setContextLoading] = useState(false);

  const [linkQuery, setLinkQuery] = useState("");
  const [linkMatches, setLinkMatches] = useState<CustomerMatch[]>([]);
  const [linkBusy, setLinkBusy] = useState(false);
  const [linkStatus, setLinkStatus] = useState("");

  const mediaUrlsRef = useRef<Record<string, string>>({});
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const feedEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const urls = mediaUrlsRef.current;
    return () => {
      Object.values(urls).forEach((u) => URL.revokeObjectURL(u));
    };
  }, []);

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

  const loadBubbles = useCallback(async () => {
    try {
      const res = await fetchApi<{ items: Bubble[] }>("/api/v1/customer-genome/returning-bubbles?limit=100");
      setBubbles(res.items);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to load customer messages.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadBubbles();
    const unsubscribe = subscribeToEvents(
      (event) => {
        if (event.type.startsWith("bubble.")) void loadBubbles();
      },
      () => void loadBubbles(),
    );
    const timer = window.setInterval(() => void loadBubbles(), 30000);
    return () => {
      unsubscribe();
      window.clearInterval(timer);
    };
  }, [loadBubbles]);

  useEffect(() => {
    if (threadParam) {
      setSelectedId(threadParam);
    } else if (!selectedId && bubbles.length > 0) {
      setSelectedId(bubbles[0].id);
    }
  }, [threadParam, bubbles, selectedId]);

  const selected = useMemo(
    () => bubbles.find((b) => b.id === selectedId) ?? null,
    [bubbles, selectedId],
  );

  const loadMessages = useCallback(
    async (bubbleId: string) => {
      setThreadLoading(true);
      try {
        const list = await fetchApi<BubbleMessage[]>(
          `/api/v1/customer-genome/returning-bubbles/${bubbleId}/messages`,
        );
        setMessagesByBubble((prev) => ({ ...prev, [bubbleId]: list }));
        for (const msg of list) {
          for (const att of msg.attachments) {
            if (att.media_url && (att.type === "image" || att.type === "audio" || att.type === "video")) {
              void loadBlobUrl(att.media_url);
            }
          }
        }
      } catch {
        // Keep panel usable
      } finally {
        setThreadLoading(false);
      }
    },
    [loadBlobUrl],
  );

  const markSeen = useCallback(async (bubbleId: string) => {
    try {
      await fetchApi(`/api/v1/customer-genome/returning-bubbles/${bubbleId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ state: "seen" }),
      });
      setBubbles((prev) => prev.map((b) => (b.id === bubbleId ? { ...b, state: "seen" } : b)));
    } catch {
      // Non-blocking
    }
  }, []);

  useEffect(() => {
    if (!selected) return;
    setReplyError("");
    setLinkMatches([]);
    setLinkStatus("");
    void loadMessages(selected.id);
    if (selected.state === "new") void markSeen(selected.id);

    let active = true;
    setContextLoading(true);
    setHistory(null);
    setWaitingGroups([]);

    if (selected.is_returning_customer) {
      Promise.all([
        fetchApi<CustomerHistoryResponse>(
          `/api/v1/customers/${encodeURIComponent(selected.customer.id)}/history?limit=5`,
        ).catch(() => null),
        fetchApi<{ items: WaitingGroup[] }>(
          "/api/v1/customer-genome/product-interests?limit=50",
        ).catch(() => ({ items: [] })),
      ]).then(([hist, waiting]) => {
        if (!active) return;
        setHistory(hist);
        const matchingGroups = (waiting.items ?? []).filter((g) =>
          g.entries.some((e) => e.customer_id === selected.customer.id),
        );
        setWaitingGroups(matchingGroups);
        setContextLoading(false);
      });
    } else {
      setContextLoading(false);
    }

    return () => {
      active = false;
    };
  }, [selected, loadMessages, markSeen]);

  const timeline = useMemo(() => {
    if (!selected) return [];
    const inbound = (messagesByBubble[selected.id] ?? []).map((m) => ({
      kind: "in" as const,
      id: m.id,
      timestamp: m.received_at,
      msg: m,
    }));
    const outbound = (sentByBubble[selected.id] ?? []).map((m) => ({
      kind: "out" as const,
      id: m.id,
      timestamp: m.sent_at,
      msg: m,
    }));
    return [...inbound, ...outbound].sort((a, b) => a.timestamp.localeCompare(b.timestamp));
  }, [selected, messagesByBubble, sentByBubble]);

  useEffect(() => {
    if (timeline.length > 0) {
      feedEndRef.current?.scrollIntoView({ behavior: "auto", block: "end" });
    }
  }, [selected?.id, timeline.length]);

  useEffect(() => {
    const el = composerRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 120)}px`;
  }, [replyText]);

  const filteredBubbles = useMemo(() => {
    const q = query.trim().toLowerCase();
    return bubbles.filter((b) => {
      if (filter === "messenger" && b.channel !== "messenger") return false;
      if (filter === "unread" && b.state !== "new") return false;
      if (filter === "unresolved" && b.is_returning_customer) return false;
      if (!q) return true;
      const name = (b.customer.name ?? "").toLowerCase();
      const conv = b.conversation_id.toLowerCase();
      const preview = (b.last_message_preview ?? "").toLowerCase();
      return name.includes(q) || conv.includes(q) || preview.includes(q);
    });
  }, [bubbles, filter, query]);

  function selectThread(bubble: Bubble) {
    setSelectedId(bubble.id);
    router.replace(`/messages?thread=${encodeURIComponent(bubble.id)}`, { scroll: false });
  }

  async function sendReply(event?: FormEvent) {
    event?.preventDefault();
    if (!selected || selected.channel !== "messenger") return;
    const trimmed = replyText.trim();
    if (!trimmed || replyBusy) return;
    setReplyBusy(true);
    setReplyError("");
    try {
      const res = await fetchApi<{ ok: boolean; error_code: string | null }>(
        `/api/v1/customer-genome/returning-bubbles/${selected.id}/reply`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ body: trimmed }),
        },
      );
      if (res.ok) {
        setReplyText("");
        setSentByBubble((prev) => ({
          ...prev,
          [selected.id]: [
            ...(prev[selected.id] ?? []),
            {
              id: `out-${Date.now()}`,
              channel: selected.channel,
              content: trimmed,
              sent_at: new Date().toISOString(),
              ok: true,
              error_code: null,
            },
          ],
        }));
      } else {
        setReplyError(res.error_code ?? "Unable to send Messenger reply.");
      }
    } catch (reason) {
      setReplyError(reason instanceof Error ? reason.message : "Failed to send reply.");
    } finally {
      setReplyBusy(false);
    }
  }

  async function searchLinkCustomers(event: FormEvent) {
    event.preventDefault();
    const q = linkQuery.trim();
    if (!q) return;
    setLinkBusy(true);
    setLinkStatus("");
    try {
      const res = await fetchApi<{ items: CustomerMatch[] }>(
        `/api/v1/customer-genome/customers?limit=10&q=${encodeURIComponent(q)}`,
      );
      setLinkMatches(res.items);
      if (res.items.length === 0) setLinkStatus("No matching customer found.");
    } catch (err) {
      setLinkStatus(err instanceof Error ? err.message : "Search failed.");
    } finally {
      setLinkBusy(false);
    }
  }

  async function linkCustomerToThread(customerId: string) {
    if (!selected) return;
    setLinkBusy(true);
    setLinkStatus("");
    try {
      await fetchApi(`/api/v1/customers/${encodeURIComponent(customerId)}/link-identity`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          channel: selected.channel,
          channel_user_id: selected.conversation_id,
        }),
      });
      setLinkStatus("Customer linked.");
      setLinkMatches([]);
      await loadBubbles();
    } catch (err) {
      setLinkStatus(err instanceof Error ? err.message : "Unable to link customer.");
    } finally {
      setLinkBusy(false);
    }
  }

  return (
    <section className="msg-inbox" aria-label="Customer messages inbox">
      {/* Left Pane: Conversation List */}
      <aside className="msg-list-pane" aria-label="Conversations">
        <div className="msg-list-head">
          <div className="msg-list-title-row">
            <h1>Messages</h1>
            <span className="chip">{bubbles.length}</span>
          </div>
          <div className="msg-filters" role="group" aria-label="Filter conversations">
            {(
              [
                ["all", "All"],
                ["messenger", "Messenger"],
                ["unread", "Unread"],
                ["unresolved", "Unresolved"],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                className={filter === key ? "msg-filter-pill is-active" : "msg-filter-pill"}
                aria-pressed={filter === key}
                onClick={() => setFilter(key)}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="msg-search-wrap">
            <Search size={14} className="msg-search-icon" aria-hidden="true" />
            <label className="visually-hidden" htmlFor="msg-search">
              Search customers or messages
            </label>
            <input
              id="msg-search"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search customers or messages…"
            />
          </div>
        </div>

        <div className="msg-thread-scroll">
          {loading ? (
            <div className="msg-empty-pane" role="status">
              Loading conversations…
            </div>
          ) : error ? (
            <div className="msg-empty-pane error-text" role="alert">
              {error}
            </div>
          ) : filteredBubbles.length === 0 ? (
            <div className="msg-empty-pane muted" role="status">
              No matching conversations.
            </div>
          ) : (
            <ul className="msg-thread-list">
              {filteredBubbles.map((bubble) => {
                const isActive = bubble.id === selected?.id;
                const displayName = bubble.is_returning_customer
                  ? bubble.customer.name ?? "Customer"
                  : bubble.conversation_id || "Customer identity unresolved";
                return (
                  <li key={bubble.id}>
                    <button
                      type="button"
                      className={isActive ? "msg-thread-item is-active" : "msg-thread-item"}
                      aria-current={isActive ? "true" : undefined}
                      onClick={() => selectThread(bubble)}
                    >
                      <span className="msg-avatar" aria-hidden="true">
                        {bubble.customer.initials ?? "?"}
                      </span>
                      <span className="msg-thread-meta">
                        <span className="msg-thread-top">
                          <strong className="msg-thread-name">{displayName}</strong>
                          <span className="msg-thread-time">{formatRelative(bubble.last_message_at)}</span>
                        </span>
                        <span className="msg-thread-badges">
                          {bubble.is_returning_customer ? (
                            <span className="msg-mini-chip">Returning customer</span>
                          ) : (
                            <span className="msg-mini-chip is-muted">Unresolved</span>
                          )}
                          {bubble.state === "new" && <span className="msg-unread-dot" aria-label="Unread" />}
                        </span>
                        <span className="msg-thread-preview">
                          {bubble.last_message_preview || "No preview"}
                        </span>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </aside>

      {/* Center Pane: Active Chat Thread */}
      <div className="msg-thread-pane">
        {!selected ? (
          <div className="msg-placeholder" role="status">
            <MessageSquare size={28} aria-hidden="true" />
            <strong>Select a conversation</strong>
            <p className="muted">Choose a customer thread from the left to read messages and reply.</p>
          </div>
        ) : (
          <>
            <header className="msg-chat-header">
              <div className="msg-chat-id">
                <span className="msg-avatar" aria-hidden="true">
                  {selected.customer.initials ?? "?"}
                </span>
                <div>
                  <h2>
                    {selected.is_returning_customer
                      ? selected.customer.name ?? "Customer"
                      : "Customer identity unresolved"}
                  </h2>
                  <p className="muted">
                    {selected.is_returning_customer
                      ? `${selected.previous_order_count} orders · ${formatMoney(selected.total_purchase_amount, selected.currency)}`
                      : `${selected.channel} · ${selected.conversation_id}`}
                  </p>
                </div>
              </div>
              <div className="msg-chat-actions">
                {selected.history_url && (
                  <Link
                    className="rp-btn-outline"
                    href={`/customer-genome/history?customer_id=${encodeURIComponent(selected.customer.id)}`}
                  >
                    View history
                  </Link>
                )}
                <Link
                  className="rp-btn-outline"
                  href={`/customer-genome/product-interests?customer_id=${encodeURIComponent(selected.customer.id)}`}
                >
                  Add to waiting list
                </Link>
              </div>
            </header>

            <div className="msg-feed" role="log" aria-label="Conversation messages">
              {threadLoading && timeline.length === 0 ? (
                <p className="muted">Loading messages…</p>
              ) : timeline.length === 0 ? (
                <p className="muted">No messages recorded for this thread yet.</p>
              ) : (
                timeline.map((item) =>
                  item.kind === "in" ? (
                    <div key={item.id} className="msg-row is-in">
                      <div className="msg-bubble-in">
                        {item.msg.content && <p>{item.msg.content}</p>}
                        {item.msg.attachments.map((att) => {
                          const blobUrl = att.media_url ? mediaUrls[att.media_url] : undefined;
                          return (
                            <div key={`${item.id}-${att.index}`} className="bubble-media">
                              {att.type === "image" && blobUrl && (
                                <img src={blobUrl} alt={att.extracted_text || "Customer image"} />
                              )}
                              {att.type === "audio" && blobUrl && <audio controls src={blobUrl} />}
                              {att.type === "video" && blobUrl && <video controls src={blobUrl} />}
                              {att.extracted_text && (
                                <p className="muted">Transcript/OCR: {att.extracted_text}</p>
                              )}
                            </div>
                          );
                        })}
                      </div>
                      <span className="msg-time">{formatDateTime(item.timestamp)}</span>
                    </div>
                  ) : (
                    <div key={item.id} className="msg-row is-out">
                      <div className="msg-bubble-out">
                        <p>{item.msg.content}</p>
                      </div>
                      <span className="msg-time">
                        {formatDateTime(item.timestamp)} · Sent via Messenger
                      </span>
                    </div>
                  ),
                )
              )}
              <div ref={feedEndRef} />
            </div>

            <footer className="msg-composer-wrap">
              <div className="msg-quick-chips" role="group" aria-label="Quick replies">
                {QUICK_REPLIES.map((tpl) => (
                  <button
                    key={tpl}
                    type="button"
                    className="msg-quick-chip"
                    onClick={() => {
                      setReplyText((prev) => (prev ? `${prev} ${tpl}` : tpl));
                      composerRef.current?.focus();
                    }}
                  >
                    {tpl}
                  </button>
                ))}
              </div>
              {replyError && (
                <p className="error-text msg-reply-error" role="alert">
                  {replyError}
                </p>
              )}
              {selected.channel !== "messenger" ? (
                <p className="muted" style={{ fontSize: "13px", margin: 0 }}>
                  Direct reply is currently supported for Messenger conversations only.
                </p>
              ) : (
                <form className="msg-composer" onSubmit={(e) => void sendReply(e)}>
                  <label className="visually-hidden" htmlFor="inbox-reply">
                    Reply on Messenger
                  </label>
                  <textarea
                    id="inbox-reply"
                    ref={composerRef}
                    rows={1}
                    value={replyText}
                    onChange={(e) => setReplyText(e.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" && !event.shiftKey) {
                        event.preventDefault();
                        if (event.nativeEvent.isComposing || event.keyCode === 229) return;
                        void sendReply();
                      }
                    }}
                    placeholder="Reply on Messenger…"
                  />
                  <button
                    type="submit"
                    className="msg-send-btn"
                    disabled={replyBusy || !replyText.trim()}
                  >
                    <Send size={14} aria-hidden="true" />
                    <span>{replyBusy ? "Sending…" : "Send"}</span>
                  </button>
                </form>
              )}
            </footer>
          </>
        )}
      </div>

      {/* Right Pane: Customer Genome Context */}
      <aside className="msg-context-pane" aria-label="Customer Genome context">
        {!selected ? (
          <p className="muted">Customer details appear when a conversation is selected.</p>
        ) : !selected.is_returning_customer ? (
          <div className="msg-context-stack">
            <div className="msg-context-block">
              <p className="eyebrow">Identity status</p>
              <strong>Unresolved {selected.channel} sender</strong>
              <p className="muted" style={{ fontSize: "13px" }}>
                Sender ID: <code>{selected.conversation_id}</code>
              </p>
            </div>
            {selected.link_customer_offered && (
              <div className="msg-context-block">
                <strong>Link to a customer profile</strong>
                <form className="rp-inline" onSubmit={(e) => void searchLinkCustomers(e)}>
                  <label className="visually-hidden" htmlFor="link-search">
                    Search customer by name or phone
                  </label>
                  <input
                    id="link-search"
                    className="rp-input"
                    type="search"
                    value={linkQuery}
                    onChange={(e) => setLinkQuery(e.target.value)}
                    placeholder="Name or phone…"
                  />
                  <button className="rp-btn-outline" type="submit" disabled={linkBusy}>
                    Find
                  </button>
                </form>
                {linkMatches.length > 0 && (
                  <ul className="cg-matches">
                    {linkMatches.map((c) => (
                      <li key={c.id}>
                        <button
                          type="button"
                          disabled={linkBusy}
                          onClick={() => void linkCustomerToThread(c.id)}
                        >
                          <strong>{c.name ?? "Unnamed customer"}</strong>
                          <span className="muted">
                            {contactOf(c) ?? "No contact"} · {c.order_count} orders
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
                {linkStatus && (
                  <p className="muted" role="status" style={{ fontSize: "12px" }}>
                    {linkStatus}
                  </p>
                )}
              </div>
            )}
          </div>
        ) : (
          <div className="msg-context-stack">
            <div className="msg-context-block">
              <p className="eyebrow">Customer Genome</p>
              <strong>{selected.customer.name ?? "Customer"}</strong>
              <dl className="msg-context-stats">
                <div>
                  <dt>Lifetime spend</dt>
                  <dd>{formatMoney(selected.total_purchase_amount, selected.currency)}</dd>
                </div>
                <div>
                  <dt>Qualifying orders</dt>
                  <dd>{selected.previous_order_count}</dd>
                </div>
                <div>
                  <dt>Last purchase</dt>
                  <dd>{formatDate(selected.last_purchase_date)}</dd>
                </div>
              </dl>
            </div>

            <div className="msg-context-block">
              <strong>Recent orders</strong>
              {contextLoading ? (
                <p className="muted">Loading orders…</p>
              ) : !history || history.items.length === 0 ? (
                <p className="muted">No qualifying orders recorded.</p>
              ) : (
                <ul className="msg-context-list">
                  {history.items.slice(0, 4).map((ord) => (
                    <li key={ord.id}>
                      <div>
                        <strong>#{ord.source_order_id}</strong>
                        <span className="muted">{formatDate(ord.ordered_at)}</span>
                      </div>
                      <span>{formatMoney(ord.total_amount, ord.currency)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="msg-context-block">
              <strong>Restock waiting list</strong>
              {contextLoading ? (
                <p className="muted">Loading waiting lists…</p>
              ) : waitingGroups.length === 0 ? (
                <p className="muted">Not on any waiting lists.</p>
              ) : (
                <ul className="msg-context-list">
                  {waitingGroups.map((g) => (
                    <li key={`${g.product_id}-${g.variant_id}`}>
                      <div>
                        <strong>{g.product_name}</strong>
                        <span className="muted">{g.variant_name}</span>
                      </div>
                      <span className={g.is_available ? "chip" : "unavailable-chip"}>
                        {g.is_available ? `${g.stock_on_hand} in stock` : "Out"}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        )}
      </aside>
    </section>
  );
}

export function MessagesInbox() {
  return (
    <Suspense
      fallback={
        <div className="state-card shell-loading" role="status">
          Loading messages…
        </div>
      }
    >
      <MessagesInboxView />
    </Suspense>
  );
}
