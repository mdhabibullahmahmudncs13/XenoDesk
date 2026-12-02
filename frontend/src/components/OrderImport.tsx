"use client";

import { FormEvent, useState } from "react";
import { downloadApiFile, fetchApi } from "../lib/api";

type ImportReport = {
  rows: number;
  added: number;
  updated: number;
  unchanged: number;
  qualifying_orders: number;
  issues: { row: number; message: string }[];
};

type ImportPreview = ImportReport & { confirmation: string };

const BASE = "/api/v1/customer-genome/order-imports";

export function OrderImport({ currency, onImport }: { currency: string; onImport: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [result, setResult] = useState<ImportReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function downloadTemplate() {
    setError("");
    try {
      await downloadApiFile(BASE + "/template", "orders-template.csv");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to download the template.");
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || busy) return;
    const confirms = event.nativeEvent instanceof SubmitEvent
      && event.nativeEvent.submitter?.getAttribute("value") === "confirm";
    if (confirms && (!preview || preview.issues.length)) return;
    const body = new FormData();
    body.set("file", file);
    setBusy(true);
    setError("");
    setResult(null);
    try {
      if (confirms && preview) {
        body.set("confirmation", preview.confirmation);
        const report = await fetchApi<ImportReport>(BASE + "/confirm", { method: "POST", body });
        setResult(report);
        setPreview(null);
        if (!report.issues.length) onImport();
      } else {
        setPreview(await fetchApi<ImportPreview>(BASE + "/preview", { method: "POST", body }));
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to process this CSV.");
    } finally {
      setBusy(false);
    }
  }

  const report = result ?? preview;
  return (
    <section id="order-import" className="data-card cg-stack" aria-labelledby="order-import-title">
      <div className="card-header">
        <h2 id="order-import-title">Import order history</h2>
        <button className="secondary-action" type="button" onClick={() => void downloadTemplate()}>
          Download CSV template
        </button>
      </div>
      <p id="order-import-help" className="muted">
        Use a UTF-8 CSV with one row per order, stable order and customer IDs, timezone-aware
        timestamps, and amounts in {currency}. Up to 500 orders and 1 MiB per upload.
        Historical imports do not send review requests or customer messages.
      </p>
      <details>
        <summary>CSV column help</summary>
        <p className="muted">
          Leave optional columns blank when you have no value. Use an ISO timestamp such as
          <code> 2026-11-30T14:00:00+06:00</code>. Status values are pending, paid, completed,
          cancelled, returned, and refunded. Use a later <code>updated_at</code> to correct
          an existing order. The optional <code>items</code> column accepts a JSON array,
          for example <code>{'[{"product_id":"P-1","product_name":"Kurta","quantity":1,"line_total":"1200.00"}]'}</code>.
        </p>
      </details>
      <form className="cg-form-actions" method="post" action={BASE + "/preview"}
        aria-labelledby="order-import-title" aria-busy={busy} onSubmit={submit}>
        <label className="cg-field" htmlFor="orders-csv">
          Order history CSV
          <input id="orders-csv" name="file" type="file" accept=".csv,text/csv" required
            aria-describedby="order-import-help" disabled={busy}
            onChange={(event) => {
              setFile(event.target.files?.[0] ?? null);
              setPreview(null);
              setResult(null);
              setError("");
            }} />
        </label>
        <button className="secondary-action" type="submit" value="preview" disabled={busy}>
          {busy ? "Processing…" : "Preview CSV"}
        </button>
        {preview && !preview.issues.length && preview.added + preview.updated > 0 && (
          <button className="primary-action" type="submit" value="confirm" disabled={busy}>
            Confirm import
          </button>
        )}
      </form>
      <div role="status">
        {report && !report.issues.length && (
          <p>{result ? "Import complete." : "Preview ready."} {report.rows} rows · {report.added} new ·{" "}
            {report.updated} updated · {report.unchanged} unchanged · {report.qualifying_orders} qualifying</p>
        )}
      </div>
      {error && <p role="alert" className="cg-note">{error}</p>}
      {!!report?.issues.length && (
        <div role="alert" className="state-card error">
          <strong>Fix these CSV rows and preview the file again.</strong>
          <ul>
            {report.issues.map(({ row, message }, index) => (
              <li key={index}>Row {row}: {message}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
