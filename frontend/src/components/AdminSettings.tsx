"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { fetchApi } from "../lib/api";

type MeResponse = {
  user_id: string;
  email: string;
  name: string;
  role: string;
  business: {
    id: string;
    name: string;
    timezone: string;
    currency: string;
  };
};

type MetaStatus = {
  configured: boolean;
  page_name?: string | null;
};

const ADMIN_SECTIONS = [
  {
    eyebrow: "INTEGRATIONS",
    title: "Meta Business Suite",
    description: "Connect your Facebook Page, Messenger webhook, and verify tokens.",
    href: "/settings/integrations",
    cta: "Open integrations",
  },
  {
    eyebrow: "SOURCING",
    title: "Sourcing profile",
    description: "Update your business type, target product idea, budget, and sales channels.",
    href: "/settings/profile",
    cta: "Edit profile",
  },
  {
    eyebrow: "CREATOR COMMERCE",
    title: "Review settings",
    description: "Configure customer review collection, approval, and export preferences.",
    href: "/creator-commerce/reviews/settings",
    cta: "Manage reviews",
  },
  {
    eyebrow: "AGENT WORKSPACE",
    title: "FAQ & tour management",
    description: "Maintain grounded support FAQs and onboarding product tour steps.",
    href: "/agent-workspace/faqs",
    cta: "Manage FAQs",
    secondaryHref: "/agent-workspace/tours",
    secondaryCta: "Tour steps",
  },
];

export function AdminSettings() {
  const [me, setMe] = useState<MeResponse | null>(null);
  const [meta, setMeta] = useState<MetaStatus | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      fetchApi<MeResponse>("/api/v1/auth/me"),
      fetchApi<MetaStatus>("/api/v1/integrations/meta").catch(() => null),
    ])
      .then(([meData, metaData]) => {
        if (cancelled) return;
        setMe(meData);
        setMeta(metaData);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Unable to load admin settings.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (loading) {
    return (
      <section className="screen" aria-live="polite">
        <div className="state-card">Loading admin settings…</div>
      </section>
    );
  }

  return (
    <section className="screen" aria-labelledby="admin-settings-title">
      <div className="section-head">
        <div>
          <p className="eyebrow">ADMINISTRATION</p>
          <h1 id="admin-settings-title">Admin settings</h1>
          <p className="muted">
            Workspace details, tenant configuration, and quick links to administrative tools.
          </p>
        </div>
      </div>

      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}

      {me && (
        <article className="mi-panel" aria-labelledby="admin-workspace-card">
          <div className="mi-panel-head">
            <div>
              <p className="eyebrow">WORKSPACE</p>
              <h2 id="admin-workspace-card">{me.business.name}</h2>
            </div>
            <span className={`mi-pill ${meta?.configured ? "low" : "unknown"}`}>
              {meta?.configured
                ? `Meta connected${meta.page_name ? ` · ${meta.page_name}` : ""}`
                : "Meta not connected"}
            </span>
          </div>
          <dl className="mi-facts">
            <div><dt>Account user</dt><dd>{me.name} ({me.email})</dd></div>
            <div><dt>Role</dt><dd>{me.role}</dd></div>
            <div><dt>Default currency</dt><dd>{me.business.currency}</dd></div>
            <div><dt>Timezone</dt><dd>{me.business.timezone}</dd></div>
          </dl>
        </article>
      )}

      <div className="mi-section">
        <h2>Configuration areas</h2>
        <div className="mi-segments">
          {ADMIN_SECTIONS.map((item) => (
            <article className="mi-segment-card" key={item.href}>
              <div className="mi-segment-head">
                <span className="eyebrow">{item.eyebrow}</span>
              </div>
              <strong>{item.title}</strong>
              <p className="muted">{item.description}</p>
              <div className="dashboard-actions">
                <Link className="secondary-action" href={item.href}>
                  {item.cta}
                </Link>
                {item.secondaryHref && item.secondaryCta && (
                  <Link className="secondary-action" href={item.secondaryHref}>
                    {item.secondaryCta}
                  </Link>
                )}
              </div>
            </article>
          ))}
        </div>
      </div>
    </section>
  );
}
