"use client";

import { FormEvent, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { fetchApi } from "../lib/api";
import { formatDate, formatDateTime, formatMoney } from "../lib/format";

type HistoryItem = {
  product_id: string;
  variant_id: string | null;
  product_name: string;
  quantity: number;
  line_total: string;
};

type HistoryEntry = {
  id: string;
  source_order_id: string;
  ordered_at: string;
  status: string;
  qualifying: boolean;
  total_amount: string;
  refund_amount: string;
  currency: string;
  items: HistoryItem[];
};

type CustomerHistoryResponse = {
  customer_id: string;
  name: string | null;
  order_count: number;
  total_spend: string;
  currency: string;
  last_purchase_at: string | null;
  data_as_of: string;
  timezone: string;
  items: HistoryEntry[];
  next_cursor: string | null;
  has_more: boolean;
};

function IdentityLinkForm({ endpoint }: { endpoint: string }) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    setBusy(true);
    setMessage("");
    setError("");
    try {
      await fetchApi(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          channel: fields.get("channel"),
          channel_user_id: String(fields.get("channel_user_id") ?? "").trim(),
        }),
      });
      form.reset();
      setMessage("Customer identity linked.");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to link this identity.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section id="link-identity" className="data-card cg-stack" aria-labelledby="link-identity-title">
      <h2 id="link-identity-title">Link customer identity</h2>
      <p className="muted">Use a channel identifier you have confirmed belongs to this customer.</p>
      <form className="cg-form-actions" method="post" action={endpoint} onSubmit={submit}
        aria-labelledby="link-identity-title" aria-busy={busy}>
        <div className="cg-field">
          <label htmlFor="identity-channel">Channel</label>
          <select id="identity-channel" name="channel">
            <option value="messenger">Messenger</option><option value="whatsapp">WhatsApp</option>
            <option value="sms">SMS</option><option value="email">Email</option>
          </select>
        </div>
        <label className="cg-field" htmlFor="identity-id">Channel user ID
          <input id="identity-id" name="channel_user_id" required maxLength={255} spellCheck={false} />
        </label>
        <button type="submit" className="primary-action" disabled={busy}>
          {busy ? "Linking…" : "Confirm identity link"}
        </button>
      </form>
      <p role="status">{message}</p>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

function HistoryView() {
  const params = useSearchParams();
  const customerId = params.get("customer_id");
  const endpoint = customerId ? "/api/v1/customers/" + encodeURIComponent(customerId) : "";
  const [history, setHistory] = useState<CustomerHistoryResponse | null>(null);
  const [products, setProducts] = useState<{ id: string; name: string }[]>([]);
  const [productError, setProductError] = useState(false);
  const [filters, setFilters] = useState("");
  const [loading, setLoading] = useState(Boolean(customerId));
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);

  const load = useCallback(
    async (filterQuery: string, cursor?: string) => {
      if (!endpoint) return;
      request.current?.abort();
      const controller = new AbortController();
      request.current = controller;
      setLoading(true);
      setError("");
      const query = new URLSearchParams(filterQuery);
      query.set("limit", "50");
      if (cursor) query.set("cursor", cursor);
      try {
        const data = await fetchApi<CustomerHistoryResponse>(
          endpoint + "/history?" + query, { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        setHistory((current) => cursor && current
          ? { ...data, items: [...current.items, ...data.items] }
          : data);
      } catch (err) {
        if (!controller.signal.aborted) {
          setError(err instanceof Error ? err.message : "Unable to load this history.");
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    },
    [endpoint],
  );

  useEffect(() => {
    setHistory(null);
    setFilters("");
    void load("");
    return () => request.current?.abort();
  }, [load]);

  useEffect(() => {
    if (!endpoint) return;
    const controller = new AbortController();
    setProducts([]);
    setProductError(false);
    void fetchApi<typeof products>(endpoint + "/history/products", { signal: controller.signal })
      .then((items) => { if (!controller.signal.aborted) setProducts(items); })
      .catch(() => { if (!controller.signal.aborted) setProductError(true); });
    return () => controller.abort();
  }, [endpoint]);

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const query = new URLSearchParams();
    for (const [key, value] of new FormData(event.currentTarget)) {
      if (typeof value === "string" && value) query.set(key, value);
    }
    setFilters(query.toString());
    void load(query.toString());
  }

  if (!customerId) {
    return (
      <section className="screen" aria-labelledby="screen-title">
        <div className="screen-heading">
          <div>
            <p className="eyebrow">CUSTOMER GENOME</p>
            <h1 id="screen-title">Customer history</h1>
            <p className="muted">Select a customer to view their authoritative order history.</p>
          </div>
        </div>
        <div className="state-card empty" role="status">
          <strong>No customer selected</strong>
          <p>Pick a customer from the repeat buyers list or search for them.</p>
          <div className="dashboard-actions">
            <Link className="primary-action" href="/customer-genome/repeat-buyers">
              Find a customer
            </Link>
          </div>
        </div>
      </section>
    );
  }

  return (
    <section className="screen" aria-labelledby="screen-title">
      <div className="screen-heading">
        <div>
          <p className="eyebrow">CUSTOMER GENOME</p>
          <h1 id="screen-title">{history?.name ?? "Customer history"}</h1>
          <p className="muted">The timeline shows every order. Totals count qualifying orders only.</p>
        </div>
        <div className="dashboard-heading-actions">
          <Link
            className="secondary-action"
            href={`/customer-genome/product-interests?customer_id=${encodeURIComponent(customerId)}`}
          >
            Add to waiting list
          </Link>
          <Link className="secondary-action" href="/customer-genome/repeat-buyers">
            Back to repeat buyers
          </Link>
        </div>
      </div>

      {error && (
        <div className="state-card error" role="alert">
          <strong>Unable to load this history</strong>
          <p>{error}</p>
        </div>
      )}

      {loading && !history ? (
        <div className="state-card skeleton" aria-label="Loading">
          <div />
          <div />
          <div />
        </div>
      ) : history ? (
        <>
          {params.get("link_identity") === "1" && history.customer_id === customerId && (
            <IdentityLinkForm key={customerId} endpoint={endpoint + "/link-identity"} />
          )}
          <div className="cg-figures">
            <div className="cg-figure">
              <span className="muted">Qualifying orders</span>
              <strong>{history.order_count}</strong>
            </div>
            <div className="cg-figure">
              <span className="muted">Total spend</span>
              <strong>{formatMoney(history.total_spend, history.currency)}</strong>
            </div>
            <div className="cg-figure">
              <span className="muted">Last purchase</span>
              <strong>{formatDate(history.last_purchase_at, history.timezone)}</strong>
            </div>
            <div className="cg-figure">
              <span className="muted">Data as of</span>
              <strong>{formatDateTime(history.data_as_of, history.timezone)}</strong>
            </div>
          </div>

          <form key={`history-filters-${customerId}`} className="cg-toolbar" method="get" action="/customer-genome/history"
            aria-label="Filter order history" onSubmit={applyFilters}>
            <label className="cg-field">
              <span>From</span>
              <input type="date" name="from_date" />
            </label>
            <label className="cg-field">
              <span>To</span>
              <input type="date" name="to_date" />
            </label>
            <div className="cg-field">
              <label htmlFor="history-product">Product</label>
              <select id="history-product" name="product_id" disabled={productError}>
                <option value="">All products</option>
                {products.map((product) => <option key={product.id} value={product.id}>{product.name}</option>)}
              </select>
            </div>
            <button className="secondary-action" type="submit">
              Apply
            </button>
          </form>
          {productError && <p role="status" className="cg-note">Product filters are unavailable.</p>}

          {history.items.length === 0 ? (
            <div className="state-card empty" role="status">
              <strong>No orders in this range</strong>
              <p>This customer has no orders matching the filters.</p>
            </div>
          ) : (
            <ol className="cg-timeline">
              {history.items.map((entry) => (
                <li key={entry.id} className="cg-order">
                  <div className="cg-order-head">
                    <div>
                      <strong>{formatDate(entry.ordered_at, history.timezone)}</strong>
                      <span className="muted">
                        {" "}
                        · order {entry.source_order_id}
                      </span>
                    </div>
                    <div className="cg-order-badges">
                      <span className={entry.qualifying ? "chip" : "unavailable-chip"}>
                        {entry.qualifying ? "Qualifying" : "Not counted"}
                      </span>
                      <span className="cg-status">{entry.status}</span>
                    </div>
                  </div>
                  {entry.items.length ? <table className="cg-items">
                    <thead>
                      <tr>
                        <th scope="col">Product</th>
                        <th scope="col">Qty</th>
                        <th scope="col">Line total</th>
                      </tr>
                    </thead>
                    <tbody>
                      {entry.items.map((item, index) => (
                        <tr key={`${entry.id}-${item.product_id}-${index}`}>
                          <td>{item.product_name}</td>
                          <td>{item.quantity}</td>
                          <td>{formatMoney(item.line_total, entry.currency)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table> : <p className="muted">Line items unavailable for this order.</p>}
                  <p className="cg-order-total">
                    Total {formatMoney(entry.total_amount, entry.currency)}
                    {Number(entry.refund_amount) > 0 &&
                      ` · refunded ${formatMoney(entry.refund_amount, entry.currency)}`}
                  </p>
                </li>
              ))}
            </ol>
          )}
          {history.has_more && history.next_cursor && (
            <div className="cg-more">
              <button type="button" className="secondary-action" disabled={loading}
                onClick={() => void load(filters, history.next_cursor ?? undefined)}>
                {loading ? "Loading…" : "Load more orders"}
              </button>
            </div>
          )}
        </>
      ) : null}
    </section>
  );
}

export function CustomerHistory() {
  return (
    <Suspense
      fallback={
        <div className="state-card shell-loading" role="status">
          Loading history…
        </div>
      }
    >
      <HistoryView />
    </Suspense>
  );
}
