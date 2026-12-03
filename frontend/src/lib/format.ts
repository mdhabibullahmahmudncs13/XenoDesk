/** Display helpers shared by the Customer Genome screens. */

export function formatDate(value: string | null | undefined, timeZone?: string): string {
  if (!value) return "Unavailable";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Unavailable";
  return date.toLocaleDateString("en-GB", {
    day: "2-digit", month: "short", year: "numeric", timeZone,
  });
}

export function formatDateTime(value: string | null | undefined, timeZone?: string): string {
  if (!value) return "Unavailable";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Unavailable";
  return date.toLocaleString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone,
  });
}

export function formatMoney(amount: string | number | null | undefined, currency: string): string {
  if (amount === null || amount === undefined || amount === "") return "Unavailable";
  const value = typeof amount === "number" ? amount : Number(amount);
  if (Number.isNaN(value)) return "Unavailable";
  return `${currency} ${value.toLocaleString("en-GB", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

export function contactOf(customer: {
  phone_e164?: string | null;
  email_normalised?: string | null;
}): string | null {
  return customer.phone_e164 ?? customer.email_normalised ?? null;
}

const CUSTOMER_MESSAGE_KINDS = new Set([
  "bubble",
  "customer_message",
  "inbound_message",
  "messenger_message",
]);

/** True when a notification represents a customer chat message rather than a system/management alert. */
export function isCustomerMessageNotification(notification: { kind?: string | null }): boolean {
  return CUSTOMER_MESSAGE_KINDS.has((notification.kind ?? "").toLowerCase());
}

/** Shared helper for fetching unread system/management notifications, excluding customer chats. */
export function filterManagementNotifications<T extends { kind?: string | null }>(items: T[]): T[] {
  return items.filter((item) => !isCustomerMessageNotification(item));
}
