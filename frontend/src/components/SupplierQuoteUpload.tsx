"use client";

import { FormEvent, useEffect, useId, useState } from "react";
import { fetchApi } from "../lib/api";

type OcrLine = {
  line_no: number;
  text: string;
};

type QuoteTier = {
  min_qty: number;
  unit_price: string;
  currency: string;
};

type DraftItem = {
  product: string;
  unit_price: string | null;
  currency: string | null;
  min_order_qty: number | null;
  lead_time: string | null;
  price_tiers: QuoteTier[];
  ocr_line_refs: number[];
};

type QuotePreview = {
  draft_id: string;
  expires_at: string;
  ocr_status: string;
  extraction_status: string;
  supplier_name: string | null;
  ocr_lines: OcrLine[];
  items: DraftItem[];
};

type SavedQuote = {
  id: string;
  keyword: string | null;
  supplier_name: string | null;
  source_reference: string | null;
  items: DraftItem[];
  confirmed_at: string;
};

export function SupplierQuoteUpload({ defaultKeyword }: { defaultKeyword?: string }) {
  const [file, setFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [keyword, setKeyword] = useState(defaultKeyword ?? "");
  const [preview, setPreview] = useState<QuotePreview | null>(null);
  const [supplierName, setSupplierName] = useState("");
  const [sourceRef, setSourceRef] = useState("");
  const [items, setItems] = useState<DraftItem[]>([]);
  const [savedQuotes, setSavedQuotes] = useState<SavedQuote[]>([]);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const fileInputId = useId();
  const keywordInputId = useId();
  const supplierInputId = useId();
  const sourceRefInputId = useId();

  useEffect(() => {
    void loadQuotes();
  }, []);

  useEffect(() => {
    return () => {
      if (previewUrl) URL.revokeObjectURL(previewUrl);
    };
  }, [previewUrl]);

  async function loadQuotes() {
    try {
      const list = await fetchApi<SavedQuote[]>("/api/v1/sourcing/quotes");
      setSavedQuotes(list);
    } catch {
      // Non-blocking when initial load fails.
    }
  }

  async function handlePreview(e: FormEvent) {
    e.preventDefault();
    if (!file) {
      setErrorMessage("Select a PNG or JPEG supplier quote screenshot first.");
      return;
    }
    setBusy(true);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const form = new FormData();
      form.append("file", file);
      if (keyword.trim()) form.append("keyword", keyword.trim());
      const res = await fetchApi<QuotePreview>("/api/v1/sourcing/quotes/preview", {
        method: "POST",
        body: form,
      });
      setPreview(res);
      setSupplierName(res.supplier_name ?? "");
      setItems(
        res.items.length > 0
          ? res.items
          : [
              {
                product: keyword.trim() || "",
                unit_price: null,
                currency: "BDT",
                min_order_qty: null,
                lead_time: null,
                price_tiers: [],
                ocr_line_refs: [],
              },
            ],
      );
      if (res.ocr_status !== "ok") {
        setStatusMessage(
          `OCR status: ${res.ocr_status}. You can enter or correct the quote fields manually below.`,
        );
      } else {
        setStatusMessage("Draft extracted. Review every field against the screenshot before confirming.");
      }
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Unable to preview supplier quote.");
    } finally {
      setBusy(false);
    }
  }

  async function handleConfirm(e: FormEvent) {
    e.preventDefault();
    if (!preview) return;
    setConfirming(true);
    setErrorMessage(null);
    setStatusMessage(null);
    try {
      const cleanedItems = items
        .filter((it) => it.product.trim().length > 0)
        .map((it) => ({
          ...it,
          product: it.product.trim(),
          unit_price: it.unit_price && it.unit_price.trim() ? it.unit_price.trim() : null,
          currency: it.currency && it.currency.trim() ? it.currency.trim().toUpperCase() : null,
          lead_time: it.lead_time && it.lead_time.trim() ? it.lead_time.trim() : null,
        }));
      await fetchApi<SavedQuote>(`/api/v1/sourcing/quotes/${preview.draft_id}/confirm`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          supplier_name: supplierName.trim() || null,
          keyword: keyword.trim() || null,
          source_reference: sourceRef.trim() || null,
          items: cleanedItems,
        }),
      });
      setPreview(null);
      setStatusMessage("Supplier quote saved as verified sourcing evidence.");
      await loadQuotes();
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Unable to confirm supplier quote.");
    } finally {
      setConfirming(false);
    }
  }

  function updateItem(index: number, patch: Partial<DraftItem>) {
    setItems((prev) => prev.map((row, idx) => (idx === index ? { ...row, ...patch } : row)));
  }

  function addManualRow() {
    setItems((prev) => [
      ...prev,
      {
        product: "",
        unit_price: null,
        currency: "BDT",
        min_order_qty: null,
        lead_time: null,
        price_tiers: [],
        ocr_line_refs: [],
      },
    ]);
  }

  return (
    <section className="data-card quote-section" aria-labelledby="quote-upload-title">
      <div className="card-header">
        <div>
          <h2 id="quote-upload-title">Upload Supplier Quote</h2>
          <p className="muted">
            Upload a Bangla or English supplier screenshot (PNG/JPEG), inspect OCR lines, and
            confirm verified quote evidence separately from Daraz/Trends snapshots.
          </p>
        </div>
      </div>

      <form className="quote-upload-form" onSubmit={(e) => void handlePreview(e)}>
        <div className="importer-grid">
          <div className="importer-field">
            <label htmlFor={fileInputId}>Quote screenshot (PNG or JPEG)</label>
            <input
              id={fileInputId}
              name="quote_image"
              type="file"
              accept="image/png,image/jpeg"
              required
              onChange={(e) => {
                const chosen = e.target.files?.[0] ?? null;
                setFile(chosen);
                if (previewUrl) URL.revokeObjectURL(previewUrl);
                setPreviewUrl(chosen ? URL.createObjectURL(chosen) : null);
              }}
            />
          </div>
          <div className="importer-field">
            <label htmlFor={keywordInputId}>Product keyword (optional)</label>
            <input
              id={keywordInputId}
              name="keyword"
              type="text"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
            />
          </div>
        </div>
        <div className="dashboard-actions">
          <button className="primary-action" type="submit" disabled={busy}>
            {busy ? "Running OCR & Extraction…" : "Preview quote"}
          </button>
        </div>
      </form>

      {errorMessage && (
        <div role="alert" className="state-card error">
          {errorMessage}
        </div>
      )}
      {statusMessage && (
        <div role="status" aria-live="polite" className="price-est-hint">
          {statusMessage}
        </div>
      )}

      {preview && (
        <form className="quote-review" onSubmit={(e) => void handleConfirm(e)}>
          <div className="quote-review-grid">
            {previewUrl && (
              <figure className="quote-image-box">
                <img src={previewUrl} alt="Uploaded supplier quote screenshot for review" />
                <figcaption className="muted">Uploaded screenshot</figcaption>
              </figure>
            )}
            <div className="quote-ocr-box">
              <h3>OCR text lines</h3>
              {preview.ocr_lines.length === 0 ? (
                <p className="muted">No readable OCR lines detected. Enter items manually below.</p>
              ) : (
                <ol className="quote-ocr-lines">
                  {preview.ocr_lines.map((line) => (
                    <li key={line.line_no}>
                      <code>[{line.line_no}]</code> {line.text}
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </div>

          <div className="importer-grid">
            <div className="importer-field">
              <label htmlFor={supplierInputId}>Supplier name</label>
              <input
                id={supplierInputId}
                type="text"
                value={supplierName}
                onChange={(e) => setSupplierName(e.target.value)}
              />
            </div>
            <div className="importer-field">
              <label htmlFor={sourceRefInputId}>Source reference (optional)</label>
              <input
                id={sourceRefInputId}
                type="text"
                value={sourceRef}
                onChange={(e) => setSourceRef(e.target.value)}
              />
            </div>
          </div>

          <div className="quote-items-editor">
            {items.map((item, idx) => (
              <fieldset className="cg-fieldset" key={idx}>
                <legend>Line item {idx + 1}</legend>
                <div className="importer-grid">
                  <div className="importer-field">
                    <label htmlFor={`quote-prod-${idx}`}>Product</label>
                    <input
                      id={`quote-prod-${idx}`}
                      type="text"
                      required
                      value={item.product}
                      onChange={(e) => updateItem(idx, { product: e.target.value })}
                    />
                  </div>
                  <div className="importer-field">
                    <label htmlFor={`quote-price-${idx}`}>Unit price</label>
                    <input
                      id={`quote-price-${idx}`}
                      type="text"
                      inputMode="decimal"
                      value={item.unit_price ?? ""}
                      onChange={(e) => updateItem(idx, { unit_price: e.target.value || null })}
                    />
                  </div>
                  <div className="importer-field">
                    <label htmlFor={`quote-curr-${idx}`}>Currency (3-letter)</label>
                    <input
                      id={`quote-curr-${idx}`}
                      type="text"
                      maxLength={3}
                      value={item.currency ?? ""}
                      onChange={(e) => updateItem(idx, { currency: e.target.value || null })}
                    />
                  </div>
                  <div className="importer-field">
                    <label htmlFor={`quote-moq-${idx}`}>Minimum order qty</label>
                    <input
                      id={`quote-moq-${idx}`}
                      type="number"
                      min={1}
                      value={item.min_order_qty ?? ""}
                      onChange={(e) =>
                        updateItem(idx, {
                          min_order_qty: e.target.value ? Number(e.target.value) : null,
                        })
                      }
                    />
                  </div>
                  <div className="importer-field importer-full">
                    <label htmlFor={`quote-lead-${idx}`}>Lead time</label>
                    <input
                      id={`quote-lead-${idx}`}
                      type="text"
                      value={item.lead_time ?? ""}
                      onChange={(e) => updateItem(idx, { lead_time: e.target.value || null })}
                    />
                  </div>
                </div>
              </fieldset>
            ))}
          </div>

          <div className="dashboard-actions">
            <button className="secondary-action" type="button" onClick={addManualRow}>
              Add line item
            </button>
            <button className="primary-action" type="submit" disabled={confirming}>
              {confirming ? "Saving quote…" : "Confirm & save quote"}
            </button>
          </div>
        </form>
      )}

      {savedQuotes.length > 0 && (
        <div
          className="table-wrap quote-saved-table"
          tabIndex={0}
          role="region"
          aria-label="Confirmed supplier quotes"
        >
          <table>
            <caption>Confirmed supplier quotes</caption>
            <thead>
              <tr>
                <th scope="col">Supplier</th>
                <th scope="col">Keyword</th>
                <th scope="col">Items</th>
                <th scope="col">Confirmed</th>
              </tr>
            </thead>
            <tbody>
              {savedQuotes.map((q) => (
                <tr key={q.id}>
                  <th scope="row">{q.supplier_name || "Unnamed supplier"}</th>
                  <td>{q.keyword || "—"}</td>
                  <td>
                    {q.items
                      .map(
                        (it) =>
                          `${it.product}${it.unit_price ? ` (${it.unit_price} ${it.currency ?? ""})` : ""}`,
                      )
                      .join(", ")}
                  </td>
                  <td>{new Date(q.confirmed_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
