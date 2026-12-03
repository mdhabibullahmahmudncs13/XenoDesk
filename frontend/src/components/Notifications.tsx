"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { type ApiState, fetchApi } from "../lib/api";
import { formatDateTime } from "../lib/format";

import { filterManagementNotifications } from "../lib/format";

type Notification = {
  id: string;
  kind: string;
  title: string;
  body: string | null;
  payload: { restock_event_id?: string };
  is_read: boolean;
  created_at: string;
};

export function Notifications() {
  const [state, setState] = useState<ApiState<Notification[]>>({ status: "loading" });
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const data = await fetchApi<{ items: Notification[] }>("/api/v1/notifications?limit=200");
      setState({ status: "ready", data: filterManagementNotifications(data.items) });
    } catch (err) {
      setState({ status: "error", message: err instanceof Error ? err.message : "Unable to load notifications." });
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  async function markRead(id: string) {
    setError("");
    try {
      await fetchApi(`/api/v1/notifications/${encodeURIComponent(id)}/read`, { method: "POST" });
      setState((current) => current.status === "ready" ? {
        status: "ready", data: current.data.map((item) => item.id === id ? { ...item, is_read: true } : item),
      } : current);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to mark this notification as read.");
    }
  }

  return (
    <section className="screen" aria-labelledby="screen-title">
      <div className="screen-heading"><h1 id="screen-title">Notifications</h1></div>
      {error && <p className="state-card error" role="alert">{error}</p>}
      {state.status === "loading" && <p role="status">Loading notifications…</p>}
      {state.status === "error" && <div className="state-card error" role="alert">
        <p>{state.message}</p>
        <button className="secondary-action" type="button" onClick={() => void load()}>Try again</button>
      </div>}
      {state.status === "ready" && (state.data.length === 0 ? (
        <p className="state-card empty">No notifications yet.</p>
      ) : (
        <div className="cg-stack">
          {state.data.map((item) => {
            const eventId = item.kind === "restock" ? item.payload.restock_event_id : undefined;
            return (
              <article className="data-card cg-stack" key={item.id}>
                <div className="card-header">
                  <h2>{item.title}</h2>
                  {!item.is_read && <span className="chip">Unread</span>}
                </div>
                {item.body && <p>{item.body}</p>}
                <time dateTime={item.created_at} className="muted">{formatDateTime(item.created_at)}</time>
                <div className="cg-form-actions">
                  {eventId && <Link className="secondary-action"
                    href={`/customer-genome/restock-events/${encodeURIComponent(eventId)}/preview`}
                    aria-label={`Open restock event for ${item.title}`}>Open restock event</Link>}
                  {!item.is_read && <button className="secondary-action" type="button"
                    aria-label={`Mark as read: ${item.title}`} onClick={() => void markRead(item.id)}>Mark as read</button>}
                </div>
              </article>
            );
          })}
        </div>
      ))}
    </section>
  );
}
