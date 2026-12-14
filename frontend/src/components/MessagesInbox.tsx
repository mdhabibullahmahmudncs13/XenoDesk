"use client";

import { FormEvent, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Bot, MessageSquare, Search, Send, Sparkles } from "lucide-react";
import { fetchApi, subscribeToEvents } from "../lib/api";
import { contactOf, formatDate, formatDateTime, formatMoney } from "../lib/format";

type Attachment = {
  index?: number;
  type: string;
  mime_type: string | null;
  status?: string;
  extracted_text: string | null;
  media_url: string | null;
};

type ThreadMessage = {
  id: string;
  direction: "inbound" | "outbound";
  channel: string;
  content: string | null;
  received_at: string;
  attachments: Attachment[];
  status: string | null;
  provider_message_id: string | null;
  error_code: string | null;
};

type Draft = {
  id: string;
  conversation_id: string;
  channel: string;
  reply: string;
  status: string;
  grounded: boolean;
  outcome: string | null;
  used_facts: string[];
  model: string | null;
  created_at: string;
};

type Conversation = {
  id: string;
  customer: { id: string | null; name: string | null; initials: string | null };
  is_returning_customer: boolean;
  order_count: number;
  total_spend: string;
  currency: string;
  last_purchase_at: string | null;
  channels: string[];
  channel_user_ids: Record<string, string>;
  last_message_at: string;
  last_message_preview: string | null;
  state: string;
  link_customer_offered: boolean;
  unread_count: number;
};

type ChannelStatus = {
  channel: string;
  connected: boolean;
  label: string;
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

const CHANNEL_LABELS: Record<string, string> = {
  messenger: "Messenger",
  instagram: "Instagram",
  whatsapp: "WhatsApp",
};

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

  const [threads, setThreads] = useState<Conversation[]>([]);
  const [channels, setChannels] = useState<ChannelStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(threadParam);
  const [channelFilter, setChannelFilter] = useState<string>("all");
  const [showUnread, setShowUnread] = useState(false);
  const [showUnresolved, setShowUnresolved] = useState(false);
  const [query, setQuery] = useState("");

  const [timeline, setTimeline] = useState<ThreadMessage[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [mediaUrls, setMediaUrls] = useState<Record<string, string>>({});
  const [threadLoading, setThreadLoading] = useState(false);

  const [replyText, setReplyText] = useState("");
  const [replyBusy, setReplyBusy] = useState(false);
  const [replyError, setReplyError] = useState("");

  const [draftBusy, setDraftBusy] = useState(false);
  const [draftError, setDraftError] = useState("");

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

  const loadThreads = useCallback(async () => {
    try {
      const res = await fetchApi<{ items: Conversation[] }>("/api/v1/inbox/conversations?limit=100");
      setThreads(res.items);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to load conversations.");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadChannels = useCallback(async () => {
    try {
      const res = await fetchApi<ChannelStatus[]>("/api/v1/inbox/channels");
      setChannels(res);
    } catch {
      // The filter falls back to the channels present on the threads.
    }
  }, []);

  useEffect(() => {
    void loadThreads();
    void loadChannels();
    const unsubscribe = subscribeToEvents(
      (event) => {
        if (
          event.type.startsWith("conversation.") ||
          event.type.startsWith("bubble.") ||
          event.type.startsWith("ai_draft.")
        ) {
          void loadThreads();
        }
      },
      () => void loadThreads(),
    );
    const timer = window.setInterval(() => void loadThreads(), 30000);
    return () => {
      unsubscribe();
      window.clearInterval(timer);
    };
  }, [loadThreads]);

  useEffect(() => {
    if (threadParam) {
      setSelectedId(threadParam);
    } else if (!selectedId && threads.length > 0) {
      setSelectedId(threads[0].id);
    }
  }, [threadParam, threads, selectedId]);

  const selected = useMemo(
    () => threads.find((t) => t.id === selectedId) ?? null,
    [threads, selectedId],
  );

  const loadThread = useCallback(
    async (conversationId: string) => {
      setThreadLoading(true);
      try {
        const res = await fetchApi<{
          messages: ThreadMessage[];
          draft: Draft | null;
        }>(`/api/v1/inbox/conversations/${conversationId}`);
        setTimeline(res.messages ?? []);
        setDraft(res.draft ?? null);
        for (const msg of res.messages ?? []) {
          for (const att of msg.attachments ?? []) {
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

  const markSeen = useCallback(async (conversationId: string) => {
    try {
      await fetchApi(`/api/v1/inbox/conversations/${conversationId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ state: "read" }),
      });
      setThreads((prev) => prev.map((t) => (t.id === conversationId ? { ...t, unread_count: 0 } : t)));
    } catch {
      // Non-blocking
    }
  }, []);

  useEffect(() => {
    if (!selected) return;
    setReplyError("");
    setDraftError("");
    setLinkMatches([]);
    setLinkStatus("");
    void loadThread(selected.id);
    if (selected.unread_count > 0) void markSeen(selected.id);

    let active = true;
    setContextLoading(true);
    setHistory(null);
    setWaitingGroups([]);

    if (selected.is_returning_customer && selected.customer.id) {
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
  }, [selected, loadThread, markSeen]);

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

  const filteredThreads = useMemo(() => {
    const q = query.trim().toLowerCase();
    return threads.filter((t) => {
      if (channelFilter !== "all" && !t.channels.includes(channelFilter)) return false;
      if (showUnread && t.unread_count === 0) return false;
      if (showUnresolved && t.is_returning_customer) return false;
      if (!q) return true;
      const name = (t.customer.name ?? "").toLowerCase();
      const preview = (t.last_message_preview ?? "").toLowerCase();
      return name.includes(q) || preview.includes(q);
    });
  }, [threads, channelFilter, showUnread, showUnresolved, query]);

  const filterChannels = useMemo(() => {
    const known = new Set<string>();
    channels.forEach((c) => known.add(c.channel));
    threads.forEach((t) => t.channels.forEach((c) => known.add(c)));
    return [...known];
  }, [channels, threads]);

  const anyChannelConnected = channels.some((c) => c.connected);

  function selectThread(thread: Conversation) {
    setSelectedId(thread.id);
    router.replace(`/messages?thread=${encodeURIComponent(thread.id)}`, { scroll: false });
  }

  async function sendReply(event?: FormEvent) {
    event?.preventDefault();
    if (!selected) return;
    const trimmed = replyText.trim();
    if (!trimmed || replyBusy) return;
    setReplyBusy(true);
    setReplyError("");
    try {
      const res = await fetchApi<{ ok: boolean; error_code: string | null }>(
        `/api/v1/inbox/conversations/${selected.id}/reply`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ body: trimmed }),
        },
      );
      if (res.ok) {
        setReplyText("");
        await loadThread(selected.id);
        await loadThreads();
      } else {
        setReplyError(res.error_code ?? "Unable to send the reply.");
      }
    } catch (reason) {
      setReplyError(reason instanceof Error ? reason.message : "Failed to send reply.");
    } finally {
      setReplyBusy(false);
    }
  }

  async function sendDraft() {
    if (!selected || !draft || replyBusy) return;
    const trimmed = draft.reply.trim();
    if (!trimmed) return;
    setReplyBusy(true);
    setReplyError("");
    try {
      const res = await fetchApi<{ ok: boolean; error_code: string | null }>(
        `/api/v1/inbox/conversations/${selected.id}/reply`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ body: trimmed, draft_id: draft.id }),
        },
      );
      if (res.ok) {
        await loadThread(selected.id);
        await loadThreads();
      } else {
        setReplyError(res.error_code ?? "Unable to send the draft.");
      }
    } catch (reason) {
      setReplyError(reason instanceof Error ? reason.message : "Failed to send the draft.");
    } finally {
      setReplyBusy(false);
    }
  }

  async function dismissDraft() {
    if (!draft) return;
    try {
      await fetchApi(`/api/v1/inbox/drafts/${draft.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status: "dismissed" }),
      });
      setDraft(null);
    } catch (reason) {
      setDraftError(reason instanceof Error ? reason.message : "Unable to dismiss the draft.");
    }
  }

  async function requestDraft() {
    if (!selected || draftBusy) return;
    setDraftBusy(true);
    setDraftError("");
    try {
      const res = await fetchApi<Draft>(`/api/v1/inbox/conversations/${selected.id}/draft`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      setDraft(res);
      setReplyText(res.reply);
    } catch (reason) {
      setDraftError(reason instanceof Error ? reason.message : "AI drafting is unavailable.");
    } finally {
      setDraftBusy(false);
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
      // One identity link per channel the thread carries.
      for (const [channel, channelUserId] of Object.entries(selected.channel_user_ids)) {
        await fetchApi(`/api/v1/customers/${encodeURIComponent(customerId)}/link-identity`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ channel, channel_user_id: channelUserId }),
        });
      }
      setLinkStatus("Customer linked.");
      setLinkMatches([]);
      await loadThreads();
      await loadThread(selected.id);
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
            <span className="chip">{threads.length}</span>
          </div>
          <div className="msg-filters" role="group" aria-label="Filter conversations">
            <button
              type="button"
              className={
                channelFilter === "all" && !showUnread && !showUnresolved
                  ? "msg-filter-pill is-active"
                  : "msg-filter-pill"
              }
              aria-pressed={channelFilter === "all" && !showUnread && !showUnresolved}
              onClick={() => {
                setChannelFilter("all");
                setShowUnread(false);
                setShowUnresolved(false);
              }}
            >
              All
            </button>
            {filterChannels.map((channel) => (
              <button
                key={channel}
                type="button"
                className={channelFilter === channel ? "msg-filter-pill is-active" : "msg-filter-pill"}
                aria-pressed={channelFilter === channel}
                onClick={() => {
                  setChannelFilter(channel);
                  setShowUnread(false);
                  setShowUnresolved(false);
                }}
              >
                {CHANNEL_LABELS[channel] ?? channel}
              </button>
            ))}
            <button
              type="button"
              className={showUnread ? "msg-filter-pill is-active" : "msg-filter-pill"}
              aria-pressed={showUnread}
              onClick={() => {
                setShowUnread(!showUnread);
                setShowUnresolved(false);
                setChannelFilter("all");
              }}
            >
              Unread
            </button>
            <button
              type="button"
              className={showUnresolved ? "msg-filter-pill is-active" : "msg-filter-pill"}
              aria-pressed={showUnresolved}
              onClick={() => {
                setShowUnresolved(!showUnresolved);
                setShowUnread(false);
                setChannelFilter("all");
              }}
            >
              Unresolved
            </button>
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
          ) : filteredThreads.length === 0 ? (
            <div className="msg-empty-pane muted" role="status">
              {threads.length === 0 && !anyChannelConnected ? (
                <>
                  <p>No messaging channel is connected yet.</p>
                  <Link className="rp-btn-outline" href="/settings/integrations">
                    Connect Meta
                  </Link>
                </>
              ) : (
                "No matching conversations."
              )}
            </div>
          ) : (
            <ul className="msg-thread-list">
              {filteredThreads.map((thread) => {
                const isActive = thread.id === selected?.id;
                const displayName =
                  thread.customer.name ??
                  Object.values(thread.channel_user_ids)[0] ??
                  "Customer identity unresolved";
                return (
                  <li key={thread.id}>
                    <button
                      type="button"
                      className={isActive ? "msg-thread-item is-active" : "msg-thread-item"}
                      aria-current={isActive ? "true" : undefined}
                      onClick={() => selectThread(thread)}
                    >
                      <span className="msg-avatar" aria-hidden="true">
                        {thread.customer.initials ?? "?"}
                      </span>
                      <span className="msg-thread-meta">
                        <span className="msg-thread-top">
                          <strong className="msg-thread-name">{displayName}</strong>
                          <span className="msg-thread-time">{formatRelative(thread.last_message_at)}</span>
                        </span>
                        <span className="msg-thread-badges">
                          {thread.channels.map((channel) => (
                            <span key={channel} className="msg-channel-chip">
                              {CHANNEL_LABELS[channel] ?? channel}
                            </span>
                          ))}
                          {thread.is_returning_customer ? (
                            <span className="msg-mini-chip">Returning</span>
                          ) : (
                            <span className="msg-mini-chip is-muted">Unresolved</span>
                          )}
                          {thread.unread_count > 0 && (
                            <span className="msg-unread-dot" aria-label="Unread" />
                          )}
                        </span>
                        <span className="msg-thread-preview">
                          {thread.last_message_preview || "No preview"}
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
                  <h2>{selected.customer.name ?? "Customer identity unresolved"}</h2>
                  <p className="muted">
                    {selected.is_returning_customer
                      ? `${selected.order_count} orders · ${formatMoney(selected.total_spend, selected.currency)}`
                      : selected.channels.map((c) => CHANNEL_LABELS[c] ?? c).join(" · ")}
                  </p>
                </div>
              </div>
              <div className="msg-chat-actions">
                {selected.customer.id && (
                  <>
                    <Link
                      className="rp-btn-outline"
                      href={`/customer-genome/history?customer_id=${encodeURIComponent(selected.customer.id)}`}
                    >
                      View history
                    </Link>
                    <Link
                      className="rp-btn-outline"
                      href={`/customer-genome/product-interests?customer_id=${encodeURIComponent(selected.customer.id)}`}
                    >
                      Add to waiting list
                    </Link>
                  </>
                )}
              </div>
            </header>

            <div className="msg-feed" role="log" aria-label="Conversation messages">
              {threadLoading && timeline.length === 0 ? (
                <p className="muted">Loading messages…</p>
              ) : timeline.length === 0 ? (
                <p className="muted">No messages recorded for this thread yet.</p>
              ) : (
                timeline.map((item) =>
                  item.direction === "inbound" ? (
                    <div key={item.id} className="msg-row is-in">
                      <div className="msg-bubble-in">
                        {item.content && <p>{item.content}</p>}
                        {(item.attachments ?? []).map((att, index) => {
                          const blobUrl = att.media_url ? mediaUrls[att.media_url] : undefined;
                          return (
                            <div key={`${item.id}-${index}`} className="bubble-media">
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
                      <span className="msg-time">
                        {formatDateTime(item.received_at)} · {CHANNEL_LABELS[item.channel] ?? item.channel}
                      </span>
                    </div>
                  ) : (
                    <div key={item.id} className="msg-row is-out">
                      <div className={item.status === "failed" ? "msg-bubble-out is-failed" : "msg-bubble-out"}>
                        <p>{item.content}</p>
                      </div>
                      <span className="msg-time">
                        {formatDateTime(item.received_at)} ·{" "}
                        {item.status === "failed"
                          ? `Failed${item.error_code ? `: ${item.error_code}` : ""}`
                          : `Sent via ${CHANNEL_LABELS[item.channel] ?? item.channel}`}
                      </span>
                    </div>
                  ),
                )
              )}
              <div ref={feedEndRef} />
            </div>

            <footer className="msg-composer-wrap">
              {draft && (
                <div className="msg-draft">
                  <div className="msg-draft-head">
                    <span className="eyebrow">
                      <Bot size={13} aria-hidden="true" /> AI draft
                    </span>
                    {draft.grounded ? (
                      <span className="msg-mini-chip">Grounded</span>
                    ) : (
                      <span className="msg-mini-chip is-muted">Not grounded — review carefully</span>
                    )}
                    {draft.model && <span className="muted">{draft.model}</span>}
                  </div>
                  <textarea
                    className="msg-draft-body"
                    rows={3}
                    value={draft.reply}
                    onChange={(e) => setDraft({ ...draft, reply: e.target.value })}
                  />
                  <div className="msg-draft-actions">
                    <button
                      type="button"
                      className="rp-btn-outline"
                      onClick={() => void dismissDraft()}
                      disabled={replyBusy}
                    >
                      Dismiss
                    </button>
                    <button
                      type="button"
                      className="msg-send-btn"
                      onClick={() => void sendDraft()}
                      disabled={replyBusy || !draft.reply.trim()}
                    >
                      <Send size={14} aria-hidden="true" />
                      <span>{replyBusy ? "Sending…" : "Send draft"}</span>
                    </button>
                  </div>
                </div>
              )}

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
                <button
                  type="button"
                  className="msg-quick-chip"
                  onClick={() => void requestDraft()}
                  disabled={draftBusy}
                >
                  <Sparkles size={12} aria-hidden="true" /> {draftBusy ? "Drafting…" : "Draft with AI"}
                </button>
              </div>
              {draftError && (
                <p className="error-text msg-reply-error" role="alert">
                  {draftError}
                </p>
              )}
              {replyError && (
                <p className="error-text msg-reply-error" role="alert">
                  {replyError}
                </p>
              )}
              <form className="msg-composer" onSubmit={(e) => void sendReply(e)}>
                <label className="visually-hidden" htmlFor="inbox-reply">
                  Reply on this channel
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
                  placeholder="Reply…"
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
              <strong>Unresolved sender</strong>
              <p className="muted" style={{ fontSize: "13px" }}>
                {Object.entries(selected.channel_user_ids).map(([channel, id]) => (
                  <span key={channel} style={{ display: "block" }}>
                    {CHANNEL_LABELS[channel] ?? channel}: <code>{id}</code>
                  </span>
                ))}
              </p>
            </div>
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
          </div>
        ) : (
          <div className="msg-context-stack">
            <div className="msg-context-block">
              <p className="eyebrow">Customer Genome</p>
              <strong>{selected.customer.name ?? "Customer"}</strong>
              <dl className="msg-context-stats">
                <div>
                  <dt>Lifetime spend</dt>
                  <dd>{formatMoney(selected.total_spend, selected.currency)}</dd>
                </div>
                <div>
                  <dt>Qualifying orders</dt>
                  <dd>{selected.order_count}</dd>
                </div>
                <div>
                  <dt>Last purchase</dt>
                  <dd>{formatDate(selected.last_purchase_at)}</dd>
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
