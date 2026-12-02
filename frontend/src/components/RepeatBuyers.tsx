"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { downloadApiFile, fetchApi } from "../lib/api";
import { contactOf, formatDate, formatDateTime, formatMoney } from "../lib/format";
import { OrderImport } from "./OrderImport";

const BASE = "/api/v1/customer-genome";
const BUYERS = BASE + "/repeat-buyers";

type CustomerRow = {
  id: string;
  name: string | null;
  phone_e164: string | null;
  email_normalised: string | null;
  order_count: number;
  total_spend: string | null;
  currency: string;
  last_purchase_at: string | null;
  has_new_order: boolean;
  is_repeat_buyer?: boolean;
};

type BuyerSummary = {
  total: number;
  new_this_week: number;
  average_orders: number | null;
  average_spend: string | null;
  currency: string;
};

type BuyerPage = {
  items: CustomerRow[];
  next_cursor?: string | null;
  has_more?: boolean;
  summary?: BuyerSummary | null;
};

type DataStatus = {
  status: "import_required" | "ready" | "sync_pending" | "sync_failed";
  last_updated_at: string | null;
  currency: string;
  timezone: string;
  can_manage_orders: boolean;
};

const dataStatusLabels: Record<DataStatus["status"], string> = {
  import_required: "Order history has yet to be imported.",
  ready: "",
  sync_pending: "Order sync is queued or in progress.",
  sync_failed: "The last order sync failed.",
};

export function RepeatBuyers() {
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [filters, setFilters] = useState("");
  const [reload, setReload] = useState(0);
  const [rows, setRows] = useState<CustomerRow[]>([]);
  const [summary, setSummary] = useState<BuyerSummary | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [searchHasMore, setSearchHasMore] = useState(false);
  const [dataStatus, setDataStatus] = useState<DataStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [showImport, setShowImport] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [exportError, setExportError] = useState("");
  const request = useRef<AbortController | null>(null);

  const load = useCallback(async (search: string, appliedFilters: string, cursor?: string) => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(!cursor);
    setLoadingMore(Boolean(cursor));
    setError("");

    const params = new URLSearchParams(appliedFilters);
    params.set("limit", "25");
    if (cursor) params.set("cursor", cursor);
    else params.set("include_summary", "true");
    const path = search
      ? BASE + "/customers?" + new URLSearchParams({ limit: "50", q: search })
      : BUYERS + "?" + params;
    try {
      const page = await fetchApi<BuyerPage>(path, { signal: controller.signal });
      if (controller.signal.aborted) return;
      setRows((current) => cursor ? [...current, ...page.items] : page.items);
      setNextCursor(page.next_cursor ?? null);
      setSearchHasMore(Boolean(search && page.has_more));
      if (!cursor) setSummary(page.summary ?? null);
    } catch (reason) {
      if (controller.signal.aborted) return;
      setError(reason instanceof Error ? reason.message : "Unable to load customers.");
      if (!cursor) {
        setRows([]);
        setSummary(null);
        setNextCursor(null);
      }
    } finally {
      if (!controller.signal.aborted) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  }, []);

  useEffect(() => {
    void load(appliedQuery, filters);
    return () => request.current?.abort();
  }, [load, appliedQuery, filters, reload]);

  useEffect(() => {
    const controller = new AbortController();
    const refresh = () => fetchApi<DataStatus>(BASE + "/data-status", { signal: controller.signal })
      .then((status) => { if (!controller.signal.aborted) setDataStatus(status); })
      .catch(() => { if (!controller.signal.aborted) setDataStatus(null); });
    void refresh();
    const timer = dataStatus?.status === "sync_pending" ? window.setInterval(() => void refresh(), 5000) : null;
    return () => {
      controller.abort();
      if (timer !== null) window.clearInterval(timer);
    };
  }, [reload, dataStatus?.status]);

  const previousStatus = useRef<DataStatus["status"] | undefined>(undefined);
  useEffect(() => {
    if (previousStatus.current === "sync_pending" && dataStatus?.status === "ready") {
      setReload((value) => value + 1);
    }
    previousStatus.current = dataStatus?.status;
  }, [dataStatus?.status]);

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = query.trim();
    if (next === appliedQuery) setReload((value) => value + 1);
    else setAppliedQuery(next);
  }

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const params = new URLSearchParams();
    for (const [name, value] of new FormData(event.currentTarget)) {
      if (typeof value === "string" && value && !(name === "sort" && value === "recent")) {
        params.set(name, value);
      }
    }
    const next = params.toString();
    setAppliedQuery("");
    if (next === filters && !appliedQuery) setReload((value) => value + 1);
    else setFilters(next);
  }

  async function exportBuyers() {
    setExportError("");
    setExporting(true);
    try {
      await downloadApiFile(BUYERS + "/export?" + filters, "repeat-buyers.csv");
    } catch (reason) {
      setExportError(reason instanceof Error ? reason.message : "Unable to export repeat buyers.");
    } finally {
      setExporting(false);
    }
  }

  const emptyTitle = appliedQuery ? "No matching customers"
    : dataStatus?.status === "import_required" && !filters ? "Import order history"
    : dataStatus?.status === "sync_pending" && !filters ? "Waiting for order sync"
    : dataStatus?.status === "sync_failed" && !filters ? "Order history unavailable"
    : filters ? "No repeat buyers match these filters" : "No repeat buyers yet";
  const formFilters = new URLSearchParams(filters);

  return (
    <section className="screen" aria-labelledby="screen-title">
      <div className="screen-heading">
        <div>
          <p className="eyebrow">Customer Genome</p>
          <h1 id="screen-title">Repeat buyers</h1>
          <p className="muted">Customers with two or more qualifying orders. Find any customer to open their history.</p>
        </div>
        <div className="cg-form-actions cg-buyer-actions">
          <Link className="secondary-action" href="/customer-genome/product-interests">Restore product</Link>
          {dataStatus?.can_manage_orders && (
            <button type="button" className="primary-action" aria-expanded={showImport}
              aria-controls="order-import" onClick={() => setShowImport(!showImport)}>
              {showImport ? "Close import" : "Import orders"}
            </button>
          )}
        </div>
      </div>

      {showImport && dataStatus?.can_manage_orders && (
        <OrderImport currency={dataStatus.currency} onImport={() => setReload((value) => value + 1)} />
      )}

      <div role="status" className="cg-note">
        {dataStatus && dataStatusLabels[dataStatus.status]}
        {dataStatus?.last_updated_at && (
          <> Last updated <time dateTime={dataStatus.last_updated_at}>
            {formatDateTime(dataStatus.last_updated_at, dataStatus.timezone)}
          </time>.</>
        )}
      </div>

      <search>
        <form method="get" action="/customer-genome/repeat-buyers" className="cg-toolbar"
          aria-label="Find any customer" onSubmit={search}>
          <label className="cg-field cg-buyer-search" htmlFor="buyer-search">
            Find any customer
            <input id="buyer-search" name="q" type="search" maxLength={120} value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Name, phone or email" />
          </label>
          <button className="primary-action" type="submit">Search</button>
          {appliedQuery && (
            <button className="secondary-action" type="button" onClick={() => {
              setQuery("");
              setAppliedQuery("");
            }}>Back to repeat buyers</button>
          )}
        </form>
      </search>

      {!appliedQuery && (
        <form key={filters} method="get" action="/customer-genome/repeat-buyers"
          className="cg-toolbar cg-buyer-filters" aria-label="Filter repeat buyers"
          onSubmit={applyFilters}>
          <label className="cg-field" htmlFor="buyers-from">From<input id="buyers-from" name="from_date"
            type="date" defaultValue={formFilters.get("from_date") ?? ""} /></label>
          <label className="cg-field" htmlFor="buyers-to">To<input id="buyers-to" name="to_date"
            type="date" defaultValue={formFilters.get("to_date") ?? ""} /></label>
          <label className="cg-field" htmlFor="buyers-min">Min. orders<input id="buyers-min"
            name="min_orders" type="number" min="2" max="2147483647"
            defaultValue={formFilters.get("min_orders") ?? ""} /></label>
          <label className="cg-field" htmlFor="buyers-max">Max. orders<input id="buyers-max"
            name="max_orders" type="number" min="2" max="2147483647"
            defaultValue={formFilters.get("max_orders") ?? ""} /></label>
          <div className="cg-field">
            <label htmlFor="buyers-sort">Sort by</label>
            <select id="buyers-sort" name="sort" defaultValue={formFilters.get("sort") ?? "recent"}>
              <option value="recent">Latest purchase</option>
              <option value="orders">Most orders</option>
            </select>
          </div>
          <button className="secondary-action" type="submit">Apply filters</button>
          {filters && <button className="secondary-action" type="button"
            onClick={() => setFilters("")}>Clear filters</button>}
        </form>
      )}

      {!appliedQuery && summary && !loading && (
        <div className="cg-figures cg-buyer-stats" aria-label="Repeat buyer statistics">
          <div className="data-card"><small>{filters ? "Matching repeat buyers" : "Total repeat buyers"}</small><strong>{summary.total}</strong></div>
          <div className="data-card"><small>New this week</small><strong>{summary.new_this_week}</strong></div>
          <div className="data-card"><small>Average orders</small><strong>{summary.average_orders?.toFixed(1) ?? "—"}</strong></div>
          <div className="data-card"><small>Average net spend</small><strong>{formatMoney(summary.average_spend, summary.currency)}</strong></div>
        </div>
      )}

      {error && (
        <div className="state-card error" role="alert">
          <strong>Unable to load customers</strong>
          <p>{error}</p>
          <button type="button" className="secondary-action" onClick={() => setReload((value) => value + 1)}>Retry</button>
        </div>
      )}
      {exportError && <p role="alert">{exportError}</p>}

      {loading ? (
        <div className="state-card skeleton" role="status" aria-label="Loading customers"><div /><div /><div /></div>
      ) : rows.length === 0 ? (!error && (
        <div className="state-card empty" role="status">
          <strong>{emptyTitle}</strong>
          {emptyTitle === "Import order history" && <p>
            {dataStatus?.can_manage_orders ? "Upload a CSV to populate Customer Genome."
              : "Ask a workspace owner or admin to import the order history."}
          </p>}
        </div>
      )) : (
        <div className="data-card">
          <div className="card-header">
            <strong id="buyer-table-title">{appliedQuery ? "Customer search results" : "Repeat buyers"}</strong>
            <div className="cg-form-actions">
              <span className="chip" role="status">
                {rows.length}{summary ? " of " + summary.total : ""} shown
              </span>
              {!appliedQuery && dataStatus?.can_manage_orders && (
                <button className="secondary-action" type="button" disabled={exporting}
                  onClick={() => void exportBuyers()}>{exporting ? "Exporting…" : "Export CSV"}</button>
              )}
            </div>
          </div>
          {searchHasMore && <p className="cg-note">Refine your search to see more specific matches.</p>}
          <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="buyer-table-title">
            <table>
              <thead>
                <tr>
                  <th scope="col">Customer</th><th scope="col">Contact</th><th scope="col">Orders</th>
                  <th scope="col">Net spend</th><th scope="col">Last purchase</th><th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const customer = encodeURIComponent(row.id);
                  const history = "/customer-genome/history?customer_id=" + customer;
                  return (
                    <tr key={row.id}>
                      <th scope="row">
                        <span className="cg-name">
                          {row.name ?? "Unnamed customer"}
                          {row.is_repeat_buyer && <span className="chip">Repeat buyer</span>}
                          {row.has_new_order && <span className="chip" title="Qualifying order in the last 7 days">New order</span>}
                        </span>
                      </th>
                      <td>{contactOf(row) ?? "Unavailable"}</td>
                      <td>{row.order_count}</td>
                      <td>{formatMoney(row.total_spend, row.currency)}</td>
                      <td>{formatDate(row.last_purchase_at, dataStatus?.timezone)}</td>
                      <td>
                        <Link className="cg-link" href={history}>View history</Link>
                        <details className="cg-row-actions">
                          <summary>More actions<span className="visually-hidden"> for {row.name ?? "this customer"}</span></summary>
                          <Link className="cg-link" href={"/customer-genome/product-interests?customer_id=" + customer}>Add to waiting list</Link>
                          <Link className="cg-link" href={history + "&link_identity=1#link-identity"}>Link identity</Link>
                        </details>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {!appliedQuery && nextCursor && (
            <div className="cg-more">
              <button className="secondary-action" type="button" disabled={loadingMore}
                onClick={() => void load("", filters, nextCursor)}>
                {loadingMore ? "Loading…" : "Load more"}
              </button>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
