"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { adminGet, adminPost, clearAdminToken, getAdminToken, setAdminToken } from "./api";
import type { AdminMe, LoginResponse, ReauthResponse } from "./types";

/**
 * The admin session.
 *
 * **One session per browser tab tree, in its own localStorage key.** The
 * tenant app stores its token under `xenovarients_access_token`; this one
 * stores under `xenovarients_admin_access_token`. Keeping them apart is what
 * makes "a tenant token can never reach the portal" true in the browser as
 * well as on the server — there is no code path that reads one and sends it
 * to the other's endpoints.
 */

type SessionState = "loading" | "signed-out" | "signed-in";

type AdminSessionValue = {
  state: SessionState;
  admin: AdminMe | null;
  /** Whether the signed-in admin holds a permission. */
  can: (permission: string) => boolean;
  /** Whether the signed-in admin is a Super Admin. */
  isSuperAdmin: boolean;
  signIn: (email: string, password: string, totpCode?: string) => Promise<void>;
  signOut: () => Promise<void>;
  /**
   * Obtain a re-authentication token for one action.
   *
   * The token is bound to the action and consumed on use, so it is fetched
   * immediately before the request it authorises — never held in state
   * across a render.
   */
  reauth: (action: string, proof: { password?: string; totpCode?: string }) => Promise<string>;
};

const AdminSessionContext = createContext<AdminSessionValue | null>(null);

export function AdminSessionProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<SessionState>("loading");
  const [admin, setAdmin] = useState<AdminMe | null>(null);

  const loadMe = useCallback(async () => {
    if (!getAdminToken()) {
      setAdmin(null);
      setState("signed-out");
      return;
    }
    try {
      const me = await adminGet<AdminMe>("/auth/me");
      setAdmin(me);
      setState("signed-in");
    } catch {
      // The token is missing, expired or revoked. Either way the session is
      // over, and the token is not worth keeping.
      clearAdminToken();
      setAdmin(null);
      setState("signed-out");
    }
  }, []);

  useEffect(() => {
    void loadMe();
  }, [loadMe]);

  const signIn = useCallback(async (email: string, password: string, totpCode?: string) => {
    const result = await adminPost<LoginResponse>("/auth/login", {
      email,
      password,
      ...(totpCode ? { totp_code: totpCode } : {}),
    });
    setAdminToken(result.access_token);
    const me = await adminGet<AdminMe>("/auth/me");
    setAdmin(me);
    setState("signed-in");
  }, []);

  const signOut = useCallback(async () => {
    try {
      await adminPost<void>("/auth/logout");
    } catch {
      // A failed logout must still clear the client, or the operator stays
      // "signed in" to a session the server has already revoked.
    }
    clearAdminToken();
    setAdmin(null);
    setState("signed-out");
  }, []);

  const reauth = useCallback(
    async (action: string, proof: { password?: string; totpCode?: string }) => {
      const result = await adminPost<ReauthResponse>("/auth/reauth", {
        action,
        ...(proof.password ? { password: proof.password } : {}),
        ...(proof.totpCode ? { totp_code: proof.totpCode } : {}),
      });
      return result.reauth_token;
    },
    [],
  );

  const value = useMemo<AdminSessionValue>(() => {
    const permissions = new Set(admin?.permissions ?? []);
    return {
      state,
      admin,
      can: (permission: string) => permissions.has(permission),
      isSuperAdmin: admin?.role === "super_admin",
      signIn,
      signOut,
      reauth,
    };
  }, [admin, reauth, signIn, signOut, state]);

  return <AdminSessionContext.Provider value={value}>{children}</AdminSessionContext.Provider>;
}

export function useAdminSession(): AdminSessionValue {
  const value = useContext(AdminSessionContext);
  if (!value) {
    throw new Error("useAdminSession must be used inside an AdminSessionProvider.");
  }
  return value;
}
