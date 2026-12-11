"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import { statusLabel, statusTone } from "../../lib/admin/format";

/**
 * The admin portal's shared primitives.
 *
 * These are the pieces every screen needs and none of them should have to
 * reinvent: a dialog that traps focus, a badge that colours itself from a
 * status, a table with a consistent empty state.
 */

// --------------------------------------------------------------------------
// Dialog
// --------------------------------------------------------------------------

/**
 * A modal dialog.
 *
 * **Focus moves into the dialog on open and returns to the trigger on
 * close.** A destructive action behind a dialog the keyboard cannot reach is
 * a destructive action nobody can cancel.
 */
export function AdminDialog({
  title,
  description,
  onClose,
  children,
  footer,
  wide = false,
}: {
  title: string;
  description?: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const opener = useRef<Element | null>(null);

  useEffect(() => {
    opener.current = document.activeElement;
    const first = panel.current?.querySelector<HTMLElement>(
      "input, textarea, select, button:not([data-dialog-close])",
    );
    (first ?? panel.current)?.focus();

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !panel.current) return;
      // Keep Tab inside the dialog: a focus trap, so the page behind it is
      // not reachable while a destructive confirmation is open.
      const focusable = Array.from(
        panel.current.querySelectorAll<HTMLElement>(
          "a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex='-1'])",
        ),
      ).filter((element) => element.offsetParent !== null);
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("keydown", onKeyDown, true);
      if (opener.current instanceof HTMLElement) opener.current.focus();
    };
  }, [onClose]);

  return (
    <div className="admin-modal-backdrop" role="presentation" onMouseDown={onClose}>
      <div
        className={wide ? "admin-modal admin-modal--wide" : "admin-modal"}
        role="dialog"
        aria-modal="true"
        aria-labelledby="admin-modal-title"
        ref={panel}
        tabIndex={-1}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="admin-modal-header">
          <h2 id="admin-modal-title">{title}</h2>
          <button
            type="button"
            className="admin-icon-button"
            onClick={onClose}
            aria-label="Close"
            data-dialog-close
          >
            <X size={18} aria-hidden="true" />
          </button>
        </header>
        {description && <p className="admin-modal-description muted">{description}</p>}
        <div className="admin-modal-body">{children}</div>
        {footer && <footer className="admin-modal-footer">{footer}</footer>}
      </div>
    </div>
  );
}

// --------------------------------------------------------------------------
// Badges and chips
// --------------------------------------------------------------------------

/** A status badge, coloured from the status itself. */
export function StatusBadge({ status }: { status: string | null | undefined }) {
  const tone = statusTone(status);
  return <span className={`admin-badge admin-badge--${tone}`}>{statusLabel(status)}</span>;
}

/** A small neutral tag, for a plan code or a metric name. */
export function Tag({ children }: { children: ReactNode }) {
  return <span className="admin-tag">{children}</span>;
}

/** A severity badge, for the dashboard's attention list. */
export function SeverityBadge({ severity }: { severity: string }) {
  const tone = severity === "critical" ? "bad" : severity === "warning" ? "warn" : "neutral";
  return <span className={`admin-badge admin-badge--${tone}`}>{statusLabel(severity)}</span>;
}

// --------------------------------------------------------------------------
// Table
// --------------------------------------------------------------------------

/**
 * A data table.
 *
 * The empty state is a sentence, not a blank area — "No tenants match this
 * filter" tells the operator whether the request failed or the answer was
 * zero.
 */
export function AdminTable({
  columns,
  rows,
  rowKey,
  empty = "Nothing to show.",
  caption,
}: {
  columns: Array<{ key: string; label: string; width?: string; align?: "left" | "right" }>;
  rows: Array<Record<string, ReactNode>>;
  rowKey: (row: Record<string, ReactNode>, index: number) => string;
  empty?: string;
  caption?: string;
}) {
  if (rows.length === 0) {
    return <p className="admin-empty">{empty}</p>;
  }
  return (
    <div className="table-wrap admin-table-wrap">
      <table className="admin-table">
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                style={column.width ? { width: column.width } : undefined}
                className={column.align === "right" ? "admin-align-right" : undefined}
              >
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={rowKey(row, index)}>
              {columns.map((column) => (
                <td
                  key={column.key}
                  className={column.align === "right" ? "admin-align-right" : undefined}
                >
                  {row[column.key] ?? "—"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// --------------------------------------------------------------------------
// Form fields
// --------------------------------------------------------------------------

/** A labelled field. The label is always present; the placeholder never is. */
export function Field({
  label,
  hint,
  htmlFor,
  children,
}: {
  label: string;
  hint?: string;
  htmlFor: string;
  children: ReactNode;
}) {
  const hintId = hint ? `${htmlFor}-hint` : undefined;
  return (
    <div className="admin-field">
      <label htmlFor={htmlFor}>{label}</label>
      {children}
      {hint && (
        <small className="admin-field-hint" id={hintId}>
          {hint}
        </small>
      )}
    </div>
  );
}

/**
 * The reason field.
 *
 * **Ten characters is the minimum the API enforces**, and the counter shows
 * it, so an operator is not told "too short" only after they press the
 * button.
 */
export function ReasonField({
  id,
  value,
  onChange,
  label = "Reason",
  hint = "Recorded in the audit trail with your name. At least 10 characters.",
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  label?: string;
  hint?: string;
}) {
  const tooShort = value.trim().length > 0 && value.trim().length < 10;
  return (
    <Field label={label} hint={hint} htmlFor={id}>
      <textarea
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        rows={3}
        aria-describedby={`${id}-hint`}
        aria-invalid={tooShort || undefined}
        placeholder="Why is this action being taken?"
      />
      <span className="admin-field-counter" data-short={tooShort || undefined}>
        {value.trim().length} characters
      </span>
    </Field>
  );
}

/** A labelled select. */
export function Select({
  id,
  value,
  onChange,
  options,
  label,
  hint,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  options: Array<{ value: string; label: string }>;
  label: string;
  hint?: string;
}) {
  return (
    <Field label={label} hint={hint} htmlFor={id}>
      <select id={id} value={value} onChange={(event) => onChange(event.target.value)}>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </Field>
  );
}

/** A labelled text input. */
export function TextInput({
  id,
  value,
  onChange,
  type = "text",
  placeholder,
  autoComplete,
  inputMode,
  required,
  minLength,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  type?: string;
  placeholder?: string;
  autoComplete?: string;
  inputMode?: "text" | "email" | "numeric" | "tel";
  required?: boolean;
  minLength?: number;
}) {
  return (
    <input
      id={id}
      type={type}
      value={value}
      onChange={(event) => onChange(event.target.value)}
      placeholder={placeholder}
      autoComplete={autoComplete}
      inputMode={inputMode}
      required={required}
      minLength={minLength}
    />
  );
}

/** A labelled number input. */
export function NumberInput({
  id,
  value,
  onChange,
  min,
  step,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  min?: number;
  step?: number;
}) {
  return (
    <input
      id={id}
      type="number"
      value={value}
      onChange={(event) => onChange(event.target.value)}
      min={min}
      step={step}
      inputMode="numeric"
    />
  );
}

// --------------------------------------------------------------------------
// States
// --------------------------------------------------------------------------

/** The skeleton shown while a screen loads. */
export function AdminSkeleton({ rows = 5 }: { rows?: number }) {
  return (
    <div className="admin-skeleton" aria-hidden="true">
      {Array.from({ length: rows }, (_, index) => (
        <span key={index} className="skeleton-line" />
      ))}
    </div>
  );
}

/** The error card, with a retry. */
export function AdminError({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="state-card error admin-error-card" role="alert">
      <div>
        <strong>Something went wrong</strong>
        <p>{message}</p>
      </div>
      {onRetry && (
        <button type="button" className="retry-button" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}

/**
 * A card with a heading and an action area.
 *
 * The heading is optional — a card holding a single table does not need a
 * title above it, and the screen's own heading already says what it is.
 */
export function AdminCard({
  title,
  description,
  actions,
  children,
}: {
  title?: string;
  description?: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="admin-card">
      {(title || description || actions) && (
        <header className="admin-card-header">
          <div>
            {title && <h2>{title}</h2>}
            {description && <p className="muted">{description}</p>}
          </div>
          {actions && <div className="admin-card-actions">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}
