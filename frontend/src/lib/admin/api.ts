/**
 * The admin portal's API client.
 *
 * **This is deliberately separate from the tenant client in `../api.ts`.** The
 * two authenticate with different tokens, live in different localStorage keys,
 * and talk to different surfaces. Sharing one client would make it possible
 * for a tenant token to reach a platform endpoint by accident, which is the
 * exact boundary AD-T09 exists to hold.
 *
 * **Two headers carry the guards.** `X-Admin-Reason` carries the written
 * justification for a destructive action, and `X-Reauth-Token` carries the
 * fresh proof of identity. Both are applied per-request rather than stored,
 * because a re-authentication token is bound to one action and consumed on
 * use — holding one around would invite a second, unrelated call to spend it.
 */

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8001";

/** Where the admin's platform token lives. Distinct from the tenant token. */
const TOKEN_KEY = "xenovarients_admin_access_token";

export function getAdminToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setAdminToken(token: string): void {
  window.localStorage.setItem(TOKEN_KEY, token);
}

export function clearAdminToken(): void {
  try {
    window.localStorage.removeItem(TOKEN_KEY);
  } catch {
    // A browser with storage blocked is a browser we cannot sign in anyway.
  }
}

export type AdminRequestOptions = {
  /** The written justification. Sent as `X-Admin-Reason`. */
  reason?: string;
  /** A single-use, action-bound token. Sent as `X-Reauth-Token`. */
  reauthToken?: string;
  /** An idempotency key, for the mutating endpoints that accept one. */
  idempotencyKey?: string;
  signal?: AbortSignal;
};

/**
 * A problem+json error, with the API's own wording preserved.
 *
 * The API writes `detail` for a human, so it is shown rather than replaced
 * with a status code. `extra` carries the structured context the guards add
 * — the missing permission, the action a re-auth token was issued for.
 */
export class AdminApiError extends Error {
  readonly status: number;
  readonly code: string | null;
  readonly extra: Record<string, unknown>;

  constructor(
    message: string,
    status: number,
    code: string | null = null,
    extra: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "AdminApiError";
    this.status = status;
    this.code = code;
    this.extra = extra;
  }

  /** True when the session is gone and the operator has to sign in again. */
  get isUnauthenticated(): boolean {
    return this.status === 401;
  }

  /** True when the operator's role does not hold the permission. */
  get isForbidden(): boolean {
    return this.status === 403;
  }

  /**
   * True when the request was refused for want of a reason or a re-auth.
   *
   * The two are told apart by the wording, because the API names what it
   * wanted: a reason comes back as 400 ("requires a written reason"), a
   * missing proof of identity as 401 ("requires re-authentication").
   */
  get needsReason(): boolean {
    return this.status === 400 && /reason/i.test(this.message);
  }

  get needsReauth(): boolean {
    return this.status === 401 && /re-authentication|reauth/i.test(this.message);
  }
}

async function readProblem(response: Response): Promise<AdminApiError> {
  let detail = `Request failed (${response.status})`;
  let code: string | null = null;
  let extra: Record<string, unknown> = {};

  try {
    const problem = (await response.json()) as {
      detail?: unknown;
      title?: unknown;
      code?: unknown;
      extra?: unknown;
      errors?: Array<{ loc?: unknown[]; msg?: unknown }>;
    };
    if (typeof problem.detail === "string" && problem.detail) detail = problem.detail;
    else if (typeof problem.title === "string" && problem.title) detail = problem.title;
    if (typeof problem.code === "string") code = problem.code;
    if (problem.extra && typeof problem.extra === "object") {
      extra = problem.extra as Record<string, unknown>;
    }
    if (Array.isArray(problem.errors) && problem.errors.length > 0) {
      const first = problem.errors[0];
      const field = Array.isArray(first.loc)
        ? first.loc.filter((part) => part !== "body").join(".")
        : "";
      const msg = typeof first.msg === "string" ? first.msg : "";
      if (field && msg) detail = `${detail} (${field}: ${msg})`;
      else if (msg) detail = `${detail} (${msg})`;
    }
  } catch {
    // A body that is not JSON leaves the status message in place.
  }

  return new AdminApiError(detail, response.status, code, extra);
}

async function adminRequest<T>(
  path: string,
  init: RequestInit,
  options: AdminRequestOptions = {},
): Promise<T> {
  const token = getAdminToken();
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (options.reason) headers["X-Admin-Reason"] = options.reason;
  if (options.reauthToken) headers["X-Reauth-Token"] = options.reauthToken;
  if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;

  let response: Response;
  try {
    response = await fetch(`${API_BASE}/admin/api/v1${path}`, {
      ...init,
      headers,
      credentials: "omit",
      ...(options.signal ? { signal: options.signal } : {}),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new AdminApiError("Can't reach the admin API. Check the connection.", 0);
  }

  if (!response.ok) throw await readProblem(response);
  if (response.status === 204) return undefined as T;

  const text = await response.text();
  if (!text) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new AdminApiError("The admin API returned a response we could not read.", response.status);
  }
}

/** A GET on the admin API. */
export function adminGet<T>(path: string, options?: AdminRequestOptions): Promise<T> {
  return adminRequest<T>(path, { method: "GET" }, options);
}

/** A POST on the admin API. */
export function adminPost<T>(
  path: string,
  body?: unknown,
  options?: AdminRequestOptions,
): Promise<T> {
  return adminRequest<T>(
    path,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    },
    options,
  );
}

/** A PATCH on the admin API. */
export function adminPatch<T>(
  path: string,
  body: unknown,
  options?: AdminRequestOptions,
): Promise<T> {
  return adminRequest<T>(
    path,
    { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
    options,
  );
}

/** A PUT on the admin API. */
export function adminPut<T>(
  path: string,
  body: unknown,
  options?: AdminRequestOptions,
): Promise<T> {
  return adminRequest<T>(
    path,
    { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
    options,
  );
}

/** A DELETE on the admin API. */
export function adminDelete<T>(path: string, options?: AdminRequestOptions): Promise<T> {
  return adminRequest<T>(path, { method: "DELETE" }, options);
}

/**
 * Download a file from the admin API — the CSV exports.
 *
 * The download goes through the same token as everything else, so it cannot
 * be fetched by a browser that has no admin session.
 *
 * **The reason travels with the request.** The log export is a
 * reason-required permission on the server side, so a download without one
 * is refused with a 400 — the same as every other guarded action.
 */
export async function adminDownload(
  path: string,
  filename: string,
  options?: { reason?: string; unmaskToken?: string },
): Promise<void> {
  const token = getAdminToken();
  const headers: Record<string, string> = {
    Accept: "text/csv",
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
  if (options?.reason) headers["X-Admin-Reason"] = options.reason;
  if (options?.unmaskToken) headers["X-Unmask-Token"] = options.unmaskToken;

  const response = await fetch(`${API_BASE}/admin/api/v1${path}`, {
    headers,
    credentials: "omit",
  });
  if (!response.ok) throw await readProblem(response);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
