/**
 * Display helpers for the admin portal.
 *
 * **Money is integer minor units.** BDT 199000 is 1,990.00 — the poisha is
 * the minor unit. The API stores and returns minor units, so every display
 * divides by 100 exactly once, at the boundary. No `toFixed` drift, because
 * there is no float to round until the formatting step.
 */

/** Format an amount in minor units as a currency string. */
export function formatMinor(
  minor: number | null | undefined,
  currency = "BDT",
  options: { compact?: boolean } = {},
): string {
  if (minor === null || minor === undefined) return "—";
  const value = minor / 100;
  if (options.compact && Math.abs(value) >= 1000) {
    return `${currency} ${compactNumber(value)}`;
  }
  return `${currency} ${value.toLocaleString("en-GB", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

/**
 * A short form for a large number: 1.2M, 340.0K.
 *
 * Used where the exact figure is on another screen — the dashboard's headline
 * revenue, a chart's axis label.
 */
export function compactNumber(value: number): string {
  const abs = Math.abs(value);
  if (abs >= 1_000_000_000) return `${(value / 1_000_000_000).toFixed(1)}B`;
  if (abs >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`;
  if (abs >= 1_000) return `${(value / 1_000).toFixed(1)}K`;
  return value.toLocaleString("en-GB", { maximumFractionDigits: 0 });
}

/** Format an amount in minor units compactly. */
export function formatMinorCompact(minor: number | null | undefined, currency = "BDT"): string {
  if (minor === null || minor === undefined) return "—";
  return `${currency} ${compactNumber(minor / 100)}`;
}

/** A date, in the operator's locale. */
export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric" });
}

/** A date and time, in the operator's locale. */
export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * A relative time, for "3 days ago" and "in 2 hours".
 *
 * The absolute time is what matters for an audit trail, so the caller shows
 * this with the absolute time beside it rather than instead of it.
 */
export function formatRelative(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  const deltaSeconds = (date.getTime() - Date.now()) / 1000;
  const absolute = Math.abs(deltaSeconds);
  const units: Array<[number, Intl.RelativeTimeFormatUnit]> = [
    [60, "second"],
    [3600, "minute"],
    [86400, "hour"],
    [604800, "day"],
    [2629800, "week"],
    [31557600, "month"],
    [Infinity, "year"],
  ];
  const divisors: Record<string, number> = {
    second: 1,
    minute: 60,
    hour: 3600,
    day: 86400,
    week: 604800,
    month: 2629800,
    year: 31557600,
  };
  const formatter = new Intl.RelativeTimeFormat("en-GB", { numeric: "auto" });
  for (const [limit, unit] of units) {
    if (absolute < limit) {
      return formatter.format(Math.round(deltaSeconds / divisors[unit]), unit);
    }
  }
  return "—";
}

/** A percentage, from a number that may be null. */
export function formatPercent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return "—";
  return `${value.toFixed(digits)}%`;
}

/** The label for a status, written the way an operator reads it. */
export function statusLabel(status: string | null | undefined): string {
  if (!status) return "—";
  return status
    .replace(/_/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

/**
 * The tone of a status, for colouring a badge.
 *
 * "good", "warn", "bad" and "neutral" map onto the CSS classes the admin
 * stylesheet defines.
 */
export function statusTone(status: string | null | undefined): "good" | "warn" | "bad" | "neutral" {
  switch ((status ?? "").toLowerCase()) {
    case "active":
    case "paid":
    case "succeeded":
    case "published":
    case "confirmed":
    case "delivered":
    case "ok":
      return "good";
    case "trial":
    case "trialing":
    case "pending":
    case "open":
    case "past_due":
    case "warning":
    case "partially_refunded":
      return "warn";
    case "suspended":
    case "canceled":
    case "cancelled":
    case "churned":
    case "failed":
    case "expired":
    case "void":
    case "exhausted":
    case "revoked":
      return "bad";
    default:
      return "neutral";
  }
}

/** The short name of a metric, for a column header. */
export function metricLabel(metric: string): string {
  return metric
    .replace(/_/g, " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}
