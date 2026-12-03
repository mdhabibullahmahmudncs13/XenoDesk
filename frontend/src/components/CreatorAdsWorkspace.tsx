"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { fetchApi } from "../lib/api";
import { formatDateTime } from "../lib/format";

type AdIntelItem = {
  id: string;
  advertiser_name: string | null;
  ad_url: string | null;
  creative: Record<string, unknown>;
  score: number | null;
  source_tier: string;
};

type AdConnection = {
  id: string;
  provider: string;
  external_account_id: string;
  account_name: string | null;
  scopes: string[];
};

type OwnAdItem = {
  id: string;
  ad_id: string | null;
  objective: string | null;
  metrics: Record<string, unknown>;
  synced_at: string;
  stale: boolean;
  eligible: boolean;
};

type CollabItem = {
  id: string;
  kind: string;
  name: string;
  platform: string | null;
  niche: string | null;
  location: string | null;
  contact_route: string | null;
  is_verified: boolean;
};

type View = "intelligence" | "own" | "collaborations" | "influencers";

function displayMetric(val: unknown): string {
  if (val === null || val === undefined) return "Unavailable";
  if (typeof val === "object" && "reason" in (val as Record<string, unknown>)) {
    return String((val as { reason?: string }).reason ?? "Unavailable");
  }
  return String(val);
}

export function CreatorAdsWorkspace({ view }: { view: View }) {
  const [competitors, setCompetitors] = useState<AdIntelItem[]>([]);
  const [connections, setConnections] = useState<AdConnection[]>([]);
  const [ownAds, setOwnAds] = useState<OwnAdItem[]>([]);
  const [collabs, setCollabs] = useState<CollabItem[]>([]);

  const [objective, setObjective] = useState("sales");
  const [accountId, setAccountId] = useState("");
  const [accountName, setAccountName] = useState("");
  const [accessToken, setAccessToken] = useState("");
  const [showToken, setShowToken] = useState(false);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      if (view === "intelligence") {
        setCompetitors(await fetchApi<AdIntelItem[]>("/api/v1/creator-commerce/ads/intelligence"));
      } else if (view === "own") {
        const [conns, perf] = await Promise.all([
          fetchApi<AdConnection[]>("/api/v1/creator-commerce/ads/own/connections"),
          fetchApi<OwnAdItem[]>(
            `/api/v1/creator-commerce/ads/own/performance?objective=${encodeURIComponent(objective)}`,
          ),
        ]);
        setConnections(conns);
        setOwnAds(perf);
      } else if (view === "collaborations") {
        setCollabs(await fetchApi<CollabItem[]>("/api/v1/creator-commerce/collaborations"));
      } else {
        setCollabs(await fetchApi<CollabItem[]>("/api/v1/creator-commerce/influencers"));
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to load Creator Commerce view.");
    } finally {
      setLoading(false);
    }
  }, [view, objective]);

  useEffect(() => {
    void load();
  }, [load]);

  async function connectAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!accountId.trim() || !accessToken.trim() || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await fetchApi("/api/v1/creator-commerce/ads/own/connections", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          external_account_id: accountId.trim(),
          account_name: accountName.trim() || null,
          access_token: accessToken.trim(),
        }),
      });
      setAccountId("");
      setAccountName("");
      setAccessToken("");
      setNotice("Meta ad account connected cleanly (read-only scope).");
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to connect ad account.");
    } finally {
      setBusy(false);
    }
  }

  async function removeConnection(id: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await fetchApi(`/api/v1/creator-commerce/ads/own/connections/${id}`, { method: "DELETE" });
      setNotice("Ad account disconnected.");
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to remove connection.");
    } finally {
      setBusy(false);
    }
  }

  async function syncNow() {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const res = await fetchApi<{ synced: number; accounts_checked: number; errors: string[] }>(
        "/api/v1/creator-commerce/ads/own/sync",
        { method: "POST" },
      );
      if (res.errors.length > 0 && res.synced === 0) {
        setError(res.errors.join(" "));
      } else {
        setNotice(`Synced ${res.synced} ad snapshot(s) across ${res.accounts_checked} account(s).`);
      }
      await load();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Meta ad sync failed.");
    } finally {
      setBusy(false);
    }
  }

  const title =
    view === "intelligence"
      ? "Ads Intelligence"
      : view === "own"
        ? "My Meta Ads Performance"
        : view === "collaborations"
          ? "Collaboration Finder"
          : "Influencer Suggestions";

  return (
    <section className="screen" aria-labelledby="screen-title">
      <div className="screen-heading">
        <div>
          <p className="eyebrow">CREATOR COMMERCE</p>
          <h1 id="screen-title">{title}</h1>
          <p className="muted">
            Read-only campaign signals and verified collaboration records — missing provider metrics
            stay explicit.
          </p>
        </div>
        <nav className="cc-subnav" aria-label="Ads and creator sections">
          <Link
            className={view === "intelligence" ? "primary-action" : "secondary-action"}
            href="/creator-commerce/ads"
          >
            Ads intelligence
          </Link>
          <Link
            className={view === "own" ? "primary-action" : "secondary-action"}
            href="/creator-commerce/ads/own"
          >
            My ads
          </Link>
          <Link
            className={view === "collaborations" ? "primary-action" : "secondary-action"}
            href="/creator-commerce/collaborations"
          >
            Collaborations
          </Link>
        </nav>
      </div>

      {notice && (
        <p className="cg-success" role="status">
          {notice}
        </p>
      )}
      {error && (
        <p className="state-card error" role="alert">
          {error}
        </p>
      )}

      {view === "own" && (
        <div className="meta-stack">
          <div className="data-card">
            <div className="panel-header-row">
              <div>
                <h2>Connect Meta Ad Account (Read-Only)</h2>
                <p className="muted">
                  Stored encrypted at rest using `ads_read` scope only — no ad edits or publishing.
                </p>
              </div>
              <button
                className="primary-action"
                type="button"
                disabled={busy || connections.length === 0}
                onClick={() => void syncNow()}
              >
                {busy ? "Syncing…" : "Sync Meta insights"}
              </button>
            </div>

            {connections.length > 0 && (
              <ul className="meta-checklist">
                {connections.map((c) => (
                  <li key={c.id}>
                    <strong>{c.account_name ?? `Account ${c.external_account_id}`}</strong> (
                    {c.external_account_id}){" "}
                    <button
                      className="cg-link"
                      type="button"
                      disabled={busy}
                      onClick={() => void removeConnection(c.id)}
                    >
                      Disconnect
                    </button>
                  </li>
                ))}
              </ul>
            )}

            <form className="meta-form" onSubmit={(e) => void connectAccount(e)}>
              <div className="quote-field-grid">
                <div className="meta-field">
                  <label htmlFor="ad-account-id">Meta Ad Account ID *</label>
                  <input
                    id="ad-account-id"
                    type="text"
                    required
                    value={accountId}
                    onChange={(e) => setAccountId(e.target.value)}
                  />
                </div>
                <div className="meta-field">
                  <label htmlFor="ad-account-name">Account Label (optional)</label>
                  <input
                    id="ad-account-name"
                    type="text"
                    value={accountName}
                    onChange={(e) => setAccountName(e.target.value)}
                  />
                </div>
              </div>
              <div className="meta-field">
                <label htmlFor="ad-access-token">Meta Marketing Token (`ads_read`) *</label>
                <div className="meta-secret-row">
                  <input
                    id="ad-access-token"
                    type={showToken ? "text" : "password"}
                    required
                    value={accessToken}
                    onChange={(e) => setAccessToken(e.target.value)}
                  />
                  <button
                    className="secondary-action"
                    type="button"
                    aria-pressed={showToken}
                    onClick={() => setShowToken((p) => !p)}
                  >
                    {showToken ? "Hide" : "Show"}
                  </button>
                </div>
              </div>
              <div className="dashboard-actions">
                <button className="secondary-action" type="submit" disabled={busy}>
                  Connect Ad Account
                </button>
              </div>
            </form>
          </div>

          <div className="data-card">
            <div className="panel-header-row">
              <h2>Ad Performance Snapshots</h2>
              <div className="cg-field">
                <label htmlFor="ad-objective">Objective</label>
                <select
                  id="ad-objective"
                  value={objective}
                  onChange={(e) => setObjective(e.target.value)}
                >
                  <option value="sales">Sales</option>
                  <option value="traffic">Traffic</option>
                  <option value="leads">Leads</option>
                </select>
              </div>
            </div>

            {loading ? (
              <p className="muted">Loading snapshots…</p>
            ) : ownAds.length === 0 ? (
              <div className="state-card empty" role="status">
                <strong>No ad insights synced yet</strong>
                <p>Connect an ad account above and click Sync Meta insights.</p>
              </div>
            ) : (
              <div className="table-scroll-region" role="region" aria-label="Own ad performance" tabIndex={0}>
                <table className="data-table">
                  <caption>Ranked ad insights for {objective}</caption>
                  <thead>
                    <tr>
                      <th scope="col">Ad ID</th>
                      <th scope="col">Impressions</th>
                      <th scope="col">Spend</th>
                      <th scope="col">ROAS / CPA</th>
                      <th scope="col">Status</th>
                      <th scope="col">Synced</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ownAds.map((row) => (
                      <tr key={row.id}>
                        <td>{String(row.metrics.ad_name ?? row.ad_id ?? "—")}</td>
                        <td>{displayMetric(row.metrics.impressions)}</td>
                        <td>{displayMetric(row.metrics.spend)}</td>
                        <td>
                          ROAS: {displayMetric(row.metrics.roas)} · CPA:{" "}
                          {displayMetric(row.metrics.cpa)}
                        </td>
                        <td>
                          <span className="chip">{row.stale ? "Stale" : row.eligible ? "Eligible" : "Low signal"}</span>
                        </td>
                        <td>{formatDateTime(row.synced_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {view === "intelligence" && (
        <div className="data-card">
          <h2>Competitor Ad Snapshots</h2>
          {loading ? (
            <p className="muted">Loading competitor ads…</p>
          ) : competitors.length === 0 ? (
            <div className="state-card empty" role="status">
              <strong>No competitor ad snapshots stored</strong>
              <p>Snapshots synced from Meta Ad Library or licensed sources will appear here.</p>
            </div>
          ) : (
            <div className="table-scroll-region" role="region" aria-label="Competitor ads" tabIndex={0}>
              <table className="data-table">
                <caption>Stored competitor ad snapshots</caption>
                <thead>
                  <tr>
                    <th scope="col">Advertiser</th>
                    <th scope="col">Copy</th>
                    <th scope="col">Price / Offer</th>
                    <th scope="col">Score</th>
                    <th scope="col">Tier</th>
                  </tr>
                </thead>
                <tbody>
                  {competitors.map((item) => (
                    <tr key={item.id}>
                      <td>{item.advertiser_name ?? "Unknown"}</td>
                      <td>{String(item.creative.copy ?? "Not available")}</td>
                      <td>{String(item.creative.visible_price ?? "Not visible")}</td>
                      <td>{item.score ?? "—"}</td>
                      <td>{item.source_tier}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {(view === "collaborations" || view === "influencers") && !error && (
        <div className="data-card">
          <h2>{title}</h2>
          {loading ? (
            <p className="muted">Loading candidates…</p>
          ) : collabs.length === 0 ? (
            <div className="state-card empty" role="status">
              <strong>No collaboration records yet</strong>
              <p>Verified creator and partner records appear here (display-only; no auto outreach).</p>
            </div>
          ) : (
            <div className="table-scroll-region" role="region" aria-label="Collaborations" tabIndex={0}>
              <table className="data-table">
                <caption>{title}</caption>
                <thead>
                  <tr>
                    <th scope="col">Name</th>
                    <th scope="col">Platform</th>
                    <th scope="col">Niche</th>
                    <th scope="col">Location</th>
                    <th scope="col">Verified</th>
                  </tr>
                </thead>
                <tbody>
                  {collabs.map((c) => (
                    <tr key={c.id}>
                      <td>{c.name}</td>
                      <td>{c.platform ?? "—"}</td>
                      <td>{c.niche ?? "—"}</td>
                      <td>{c.location ?? "—"}</td>
                      <td>{c.is_verified ? "Yes" : "No"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
