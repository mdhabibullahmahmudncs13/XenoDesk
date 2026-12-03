"use client";

import { FormEvent, Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { fetchApi } from "../lib/api";
import { contactOf, formatDate } from "../lib/format";

type WaitingEntry = {
  interest_id: string;
  customer_id: string;
  customer_name: string | null;
  contact_channel: string;
  contact_value: string;
  requested_at: string;
  quantity: number | null;
};

type WaitingGroup = {
  product_id: string;
  product_name: string;
  variant_id: string;
  variant_name: string;
  stock_on_hand: number;
  is_available: boolean;
  waiting_count: number;
  entries: WaitingEntry[];
};

type WaitingListResponse = { items: WaitingGroup[]; has_more: boolean };

type Customer = {
  id: string;
  name: string | null;
  phone_e164: string | null;
  email_normalised: string | null;
  order_count: number;
};

type Variant = { id: string; name: string; is_available: boolean; stock_on_hand: number };
type Product = { id: string; name: string; category: string | null; variants: Variant[] };

const CHANNELS = ["email", "sms", "messenger", "whatsapp"] as const;
const WAITING_PAGE_SIZE = 25;

function RestoreProductView() {
  const params = useSearchParams();
  const preselectedId = params.get("customer_id");

  const [groups, setGroups] = useState<WaitingGroup[]>([]);
  const [waitingOffset, setWaitingOffset] = useState(0);
  const [hasMoreWaiting, setHasMoreWaiting] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [customerQuery, setCustomerQuery] = useState("");
  const [matches, setMatches] = useState<Customer[]>([]);
  const [selected, setSelected] = useState<Customer | null>(null);
  const [searching, setSearching] = useState(false);

  const [products, setProducts] = useState<Product[]>([]);
  const [catalogueError, setCatalogueError] = useState("");
  const [catalogueLoading, setCatalogueLoading] = useState(true);
  const [catalogueQuery, setCatalogueQuery] = useState("");
  const [appliedCatalogueQuery, setAppliedCatalogueQuery] = useState("");
  const [canManageStock, setCanManageStock] = useState(false);
  const [stockOpen, setStockOpen] = useState(params.get("manage_stock") === "1");
  const [stockProductId, setStockProductId] = useState("");
  const [stockVariantId, setStockVariantId] = useState("");
  const [stockSaving, setStockSaving] = useState(false);
  const [stockNotice, setStockNotice] = useState("");
  const [stockError, setStockError] = useState("");
  const [stockEventId, setStockEventId] = useState<string | null>(null);
  const [consent, setConsent] = useState(false);
  const [productId, setProductId] = useState("");
  const [variantId, setVariantId] = useState("");
  const [channel, setChannel] = useState<string>("email");
  const [contactValue, setContactValue] = useState("");
  const [quantity, setQuantity] = useState("");

  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState("");
  const [formError, setFormError] = useState("");

  const loadWaiting = useCallback(async (offset = 0) => {
    setLoading(true);
    setError("");
    try {
      const data = await fetchApi<WaitingListResponse>(
        "/api/v1/customer-genome/product-interests?" +
          new URLSearchParams({ limit: String(WAITING_PAGE_SIZE), offset: String(offset) }),
      );
      setGroups(data.items);
      setWaitingOffset(offset);
      setHasMoreWaiting(data.has_more);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to load waiting lists.");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadCatalogue = useCallback(async (query = "") => {
    setCatalogueLoading(true);
    setCatalogueError("");
    try {
      const data = await fetchApi<{ items: Product[] }>(
        "/api/v1/customer-genome/products?" +
          new URLSearchParams({ limit: "200", q: query }),
      );
      setProducts(data.items);
      setAppliedCatalogueQuery(query);
    } catch (err) {
      setCatalogueError(err instanceof Error ? err.message : "Catalogue unavailable.");
    } finally {
      setCatalogueLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadWaiting();
    void loadCatalogue();
    void fetchApi<{ role: string }>("/api/v1/auth/me")
      .then(({ role }) => setCanManageStock(role === "owner" || role === "admin"))
      .catch(() => setCanManageStock(false));
  }, [loadWaiting, loadCatalogue]);

  useEffect(() => {
    if (!preselectedId) return;
    fetchApi<{ customer_id: string; name: string | null; order_count: number }>(
      `/api/v1/customers/${encodeURIComponent(preselectedId)}/history?limit=1`,
    )
      .then((data) =>
        setSelected({
          id: data.customer_id,
          name: data.name,
          phone_e164: null,
          email_normalised: null,
          order_count: data.order_count,
        }),
      )
      .catch(() => undefined);
  }, [preselectedId]);

  async function searchCustomers() {
    if (!customerQuery.trim()) return;
    setSearching(true);
    setFormError("");
    try {
      const data = await fetchApi<{ items: Customer[] }>(
        `/api/v1/customer-genome/customers?limit=25&q=${encodeURIComponent(customerQuery.trim())}`,
      );
      setMatches(data.items);
      if (data.items.length === 0) setFormError("No customer matches that search.");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Unable to search customers.");
    } finally {
      setSearching(false);
    }
  }

  function pickCustomer(customer: Customer) {
    setSelected(customer);
    setMatches([]);
    setCustomerQuery("");
    setContactValue("");
    setConsent(false);
  }

  const product = products.find((item) => item.id === productId) ?? null;
  const variants = product?.variants ?? [];

  function chooseProduct(next: string) {
    setProductId(next);
    setVariantId("");
  }

  async function addInterest(event: FormEvent) {
    event.preventDefault();
    setFormError("");
    setNotice("");
    if (!selected || !productId || !variantId) {
      setFormError("Choose a customer and a product variant first.");
      return;
    }
    setSaving(true);
    try {
      await fetchApi("/api/v1/customer-genome/product-interests", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          customer_id: selected.id,
          product_id: productId,
          variant_id: variantId,
          contact_channel: channel,
          contact_value: contactValue.trim() || null,
          quantity: quantity ? Number(quantity) : null,
          consent_confirmed: consent,
        }),
      });
      setNotice(`${selected.name ?? "The customer"} was added to the waiting list.`);
      setQuantity("");
      setConsent(false);
      await loadWaiting();
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Unable to add the customer.");
    } finally {
      setSaving(false);
    }
  }

  async function saveStock(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (stockSaving) return;
    const fields = new FormData(event.currentTarget);
    setStockSaving(true);
    setStockNotice("");
    setStockError("");
    setStockEventId(null);
    try {
      const result = await fetchApi<{
        product_id: string;
        variant_id: string;
        restock_event_id: string | null;
      }>("/api/v1/customer-genome/inventory/stock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          product_id: stockProductId || null,
          product_name: fields.get("product_name"),
          variant_id: stockVariantId || null,
          variant_name: fields.get("variant_name"),
          stock_on_hand: Number(fields.get("stock_on_hand")),
        }),
      });
      setStockProductId(result.product_id);
      setStockVariantId(result.variant_id);
      setStockEventId(result.restock_event_id);
      setStockNotice(result.restock_event_id ? "Stock saved. A restock event was created." : "Stock saved.");
      const lookup = String(fields.get("product_name") ?? appliedCatalogueQuery).trim();
      setCatalogueQuery(lookup);
      await Promise.all([loadCatalogue(lookup), loadWaiting()]);
    } catch (err) {
      setStockError(err instanceof Error ? err.message : "Unable to save stock.");
    } finally {
      setStockSaving(false);
    }
  }

  async function withdrawConsent(interestId: string) {
    setNotice("");
    setFormError("");
    try {
      await fetchApi(
        "/api/v1/customer-genome/product-interests/" + interestId + "/withdraw-consent",
        { method: "POST" },
      );
      setNotice("Restock permission withdrawn for this customer and channel.");
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "Unable to withdraw permission.");
    }
  }

  const totalWaiting = groups.reduce((sum, group) => sum + group.waiting_count, 0);
  const stockVariants = products.find((item) => item.id === stockProductId)?.variants ?? [];

  return (
    <section className="screen rp-screen" aria-labelledby="screen-title">
      <header className="data-card rp-header-bar">
        <div className="rp-header-copy">
          <p className="eyebrow">Customer genome</p>
          <h1 id="screen-title">Restore product</h1>
          <p className="muted">
            Waiting lists by product and variant. A restock never sends anything by itself.
          </p>
        </div>

        <div className="rp-header-controls">
          <search>
            <form
              className="rp-search-form"
              method="get"
              action="/customer-genome/product-interests"
              aria-label="Filter product catalogue"
              onSubmit={(event) => {
                event.preventDefault();
                setProductId("");
                setVariantId("");
                setStockProductId("");
                setStockVariantId("");
                void loadCatalogue(catalogueQuery.trim());
              }}
            >
              <label className="visually-hidden" htmlFor="catalogue-query">
                Find by product name
              </label>
              <input
                id="catalogue-query"
                className="rp-input"
                name="q"
                type="search"
                maxLength={120}
                placeholder="Find by product name"
                value={catalogueQuery}
                onChange={(event) => setCatalogueQuery(event.target.value)}
              />
              <button type="submit" className="rp-btn-outline" disabled={catalogueLoading}>
                {catalogueLoading ? "Searching…" : "Find products"}
              </button>
            </form>
          </search>

          {canManageStock && (
            <button
              type="button"
              className={stockOpen ? "rp-btn-outline is-active" : "rp-btn-outline"}
              aria-expanded={stockOpen}
              aria-controls="manage-variant-stock"
              onClick={() => setStockOpen((open) => !open)}
            >
              Manage variant stock
            </button>
          )}
        </div>
      </header>

      {canManageStock && stockOpen && (
        <section
          className="data-card rp-stock-panel"
          id="manage-variant-stock"
          aria-labelledby="manage-stock-title"
        >
          <div className="rp-panel-head">
            <div>
              <strong id="manage-stock-title">Manage variant stock</strong>
              <p className="rp-note">
                Save an out-of-stock variant at zero. Updating that same variant to a positive
                quantity creates a restock event.
              </p>
            </div>
          </div>
          <form
            className="rp-stock-form"
            method="post"
            action="/api/v1/customer-genome/inventory/stock"
            onSubmit={saveStock}
            aria-label="Manage variant stock"
            aria-busy={stockSaving}
          >
            <div className="rp-field">
              <label htmlFor="stock-product">Product</label>
              <select
                id="stock-product"
                className="rp-input"
                name="product_id"
                value={stockProductId}
                onChange={(event) => {
                  setStockProductId(event.target.value);
                  setStockVariantId("");
                }}
              >
                <option value="">New product</option>
                {products.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </div>
            {!stockProductId && (
              <label className="rp-field">
                <span>Product name</span>
                <input className="rp-input" name="product_name" maxLength={255} required />
              </label>
            )}
            {!!stockProductId && (
              <div className="rp-field">
                <label htmlFor="stock-variant">Variant</label>
                <select
                  id="stock-variant"
                  className="rp-input"
                  name="variant_id"
                  value={stockVariantId}
                  onChange={(event) => setStockVariantId(event.target.value)}
                >
                  <option value="">New variant</option>
                  {stockVariants.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </div>
            )}
            {!stockVariantId && (
              <label className="rp-field">
                <span>Variant name</span>
                <input
                  className="rp-input"
                  name="variant_name"
                  maxLength={255}
                  required
                  placeholder="e.g. Red / M"
                />
              </label>
            )}
            <label className="rp-field">
              <span>Available units</span>
              <input
                key={stockVariantId}
                className="rp-input"
                name="stock_on_hand"
                type="number"
                min="0"
                max="2147483647"
                required
                defaultValue={stockVariants.find((item) => item.id === stockVariantId)?.stock_on_hand}
              />
            </label>
            <button type="submit" className="rp-btn-primary" disabled={stockSaving}>
              {stockSaving ? "Saving…" : "Save stock"}
            </button>
          </form>
          {stockNotice && <p className="cg-success" role="status">{stockNotice}</p>}
          {stockError && <p className="error-text" role="alert">{stockError}</p>}
          {stockEventId && (
            <Link
              className="cg-link"
              href={"/customer-genome/restock-events/" + stockEventId + "/preview"}
            >
              Open restock event
            </Link>
          )}
        </section>
      )}

      {catalogueError && (
        <div role="alert" className="state-card error">
          <p>Unable to load the product catalogue. {catalogueError}</p>
          <button
            className="secondary-action"
            type="button"
            onClick={() => void loadCatalogue(catalogueQuery.trim())}
          >
            Retry catalogue
          </button>
        </div>
      )}

      {!catalogueLoading && !catalogueError && products.length === 0 && (
        <p className="muted" role="status">
          {appliedCatalogueQuery ? (
            "No products match this search."
          ) : (
            <>
              No catalogue products yet.{" "}
              {canManageStock
                ? "Use Manage variant stock to add the first variant."
                : "Ask an owner or admin to add a product variant."}
            </>
          )}
        </p>
      )}

      <div className="rp-split">
        <form className="data-card rp-form" onSubmit={addInterest}>
          <div className="rp-panel-head">
            <strong>Add to waiting list</strong>
            <span className="chip">Staff action</span>
          </div>

          <div className="rp-form-stack">
            <div className="rp-field">
              <label htmlFor="waiting-customer">Customer</label>
              {selected ? (
                <div className="cg-selected">
                  <div>
                    <strong>{selected.name ?? "Unnamed customer"}</strong>
                    <span className="muted">
                      {" "}
                      · {selected.order_count} qualifying order
                      {selected.order_count === 1 ? "" : "s"}
                    </span>
                  </div>
                  <button className="cg-link" type="button" onClick={() => setSelected(null)}>
                    Change
                  </button>
                </div>
              ) : (
                <>
                  <div className="rp-inline">
                    <input
                      id="waiting-customer"
                      className="rp-input"
                      type="search"
                      value={customerQuery}
                      onChange={(event) => setCustomerQuery(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key !== "Enter") return;
                        // Enter searches instead of submitting the Add to waiting list form.
                        event.preventDefault();
                        void searchCustomers();
                      }}
                      placeholder="Name, phone or email"
                    />
                    <button
                      className="rp-btn-outline"
                      type="button"
                      onClick={() => void searchCustomers()}
                      disabled={searching}
                    >
                      {searching ? "Finding…" : "Find"}
                    </button>
                  </div>
                  {matches.length > 0 && (
                    <ul className="cg-matches">
                      {matches.map((customer) => (
                        <li key={customer.id}>
                          <button type="button" onClick={() => pickCustomer(customer)}>
                            <strong>{customer.name ?? "Unnamed customer"}</strong>
                            <span className="muted">
                              {contactOf(customer) ?? "No contact"} · {customer.order_count} orders
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              )}
            </div>

            <label className="rp-field">
              <span>Product</span>
              <select
                className="rp-input"
                value={productId}
                onChange={(event) => chooseProduct(event.target.value)}
              >
                <option value="">Select a product</option>
                {products.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>

            <label className="rp-field">
              <span>Variant</span>
              <select
                className="rp-input"
                value={variantId}
                onChange={(event) => setVariantId(event.target.value)}
                disabled={variants.length === 0}
              >
                <option value="">Select a variant</option>
                {variants.map((variant) => (
                  <option key={variant.id} value={variant.id}>
                    {variant.name}
                    {variant.is_available
                      ? ` — ${variant.stock_on_hand} in stock`
                      : " — out of stock"}
                  </option>
                ))}
              </select>
            </label>

            {product && variants.length === 0 && (
              <p className="rp-note">This product has no variants yet, so no interest can be recorded.</p>
            )}

            <div className="rp-row-2">
              <label className="rp-field">
                <span>Channel</span>
                <select
                  className="rp-input"
                  value={channel}
                  onChange={(event) => {
                    setChannel(event.target.value);
                    setContactValue("");
                    setConsent(false);
                  }}
                >
                  {CHANNELS.map((option) => (
                    <option key={option} value={option}>
                      {option}
                    </option>
                  ))}
                </select>
              </label>

              <label className="rp-field">
                <span>Address (optional)</span>
                <input
                  className="rp-input"
                  type="text"
                  value={contactValue}
                  onChange={(event) => setContactValue(event.target.value)}
                  placeholder="Email or phone"
                />
              </label>
            </div>

            <label className="rp-field">
              <span>Quantity (optional)</span>
              <input
                className="rp-input"
                type="number"
                min="1"
                value={quantity}
                onChange={(event) => setQuantity(event.target.value)}
                placeholder="1"
              />
            </label>

            {(channel === "email" || channel === "sms") && (
              <label className="rp-checkbox">
                <input
                  name="consent_confirmed"
                  type="checkbox"
                  checked={consent}
                  onChange={(event) => setConsent(event.target.checked)}
                />
                <span>The customer agreed to receive restock notifications on this channel.</span>
              </label>
            )}

            {formError && (
              <p className="error-text" role="alert">
                {formError}
              </p>
            )}
            {notice && (
              <p className="cg-success" role="status">
                {notice}
              </p>
            )}

            <button className="rp-btn-primary rp-submit" type="submit" disabled={saving}>
              {saving ? "Adding…" : "Add to waiting list"}
            </button>
          </div>
        </form>

        <section className="data-card rp-waiting-panel" aria-labelledby="waiting-lists-title">
          <div className="rp-panel-head">
            <strong id="waiting-lists-title">Waiting lists</strong>
            <span className="chip">
              {totalWaiting} waiting{waitingOffset || hasMoreWaiting ? " on this page" : ""}
            </span>
          </div>

          {error && (
            <div className="state-card error" role="alert">
              <strong>Unable to load waiting lists</strong>
              <p>{error}</p>
            </div>
          )}

          {loading ? (
            <div className="state-card skeleton" aria-label="Loading">
              <div />
              <div />
              <div />
            </div>
          ) : groups.length === 0 ? (
            <div className="state-card empty" role="status">
              <strong>No waiting lists</strong>
              <p>Add a customer to a variant and the list appears here.</p>
            </div>
          ) : (
            <div className="rp-groups-list">
              {groups.map((group) => (
                <article
                  className="rp-group-card"
                  key={`${group.product_id}-${group.variant_id}`}
                >
                  <div className="cg-group-head">
                    <div>
                      <strong>{group.product_name}</strong>
                      <p className="muted">{group.variant_name}</p>
                    </div>
                    <div className="cg-order-badges">
                      <span className={group.is_available ? "chip" : "unavailable-chip"}>
                        {group.is_available ? `${group.stock_on_hand} in stock` : "Out of stock"}
                      </span>
                      <span className="cg-status">{group.waiting_count} waiting</span>
                    </div>
                  </div>
                  <ul className="rp-waiters">
                    {group.entries.map((entry) => (
                      <li key={entry.interest_id}>
                        <div className="rp-waiter-customer">
                          <strong>{entry.customer_name ?? "Unnamed customer"}</strong>
                          <span className="muted">
                            {" "}
                            · {entry.contact_channel}: {entry.contact_value}
                          </span>
                        </div>
                        <span className="muted rp-waiter-meta">
                          {formatDate(entry.requested_at)}
                          {entry.quantity ? ` · ${entry.quantity} pcs` : ""}
                        </span>
                        <button
                          className="rp-withdraw-btn"
                          type="button"
                          onClick={() => void withdrawConsent(entry.interest_id)}
                        >
                          Withdraw restock consent
                        </button>
                      </li>
                    ))}
                  </ul>
                </article>
              ))}
            </div>
          )}

          {!loading && (waitingOffset > 0 || hasMoreWaiting) && (
            <div className="cg-form-actions" aria-label="Waiting list pages">
              {waitingOffset > 0 && (
                <button
                  className="rp-btn-outline"
                  type="button"
                  onClick={() => void loadWaiting(waitingOffset - WAITING_PAGE_SIZE)}
                >
                  Previous groups
                </button>
              )}
              {hasMoreWaiting && (
                <button
                  className="rp-btn-outline"
                  type="button"
                  onClick={() => void loadWaiting(waitingOffset + WAITING_PAGE_SIZE)}
                >
                  Next groups
                </button>
              )}
            </div>
          )}
        </section>
      </div>
    </section>
  );
}

export function RestoreProduct() {
  return (
    <Suspense
      fallback={
        <div className="state-card shell-loading" role="status">
          Loading waiting lists…
        </div>
      }
    >
      <RestoreProductView />
    </Suspense>
  );
}
