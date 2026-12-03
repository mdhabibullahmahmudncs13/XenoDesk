import Link from "next/link";
import { Bot, CheckCircle2, Lock, Repeat, ShieldCheck } from "lucide-react";
import { siteCopy } from "./content";

export function Hero() {
  const { hero } = siteCopy;
  return (
    <section className="l-hero-section" aria-labelledby="landing-title">
      <div className="l-container l-hero-grid">
        <div className="l-hero-copy">
          <p className="l-eyebrow">{hero.eyebrow}</p>
          <h1 id="landing-title" className="l-hero-title">
            {hero.headline}
          </h1>
          <p className="l-hero-subhead">{hero.subhead}</p>
          <div className="l-hero-actions">
            <Link className="primary-action" href="/signup">
              {hero.primaryCta}
            </Link>
            <Link className="secondary-action" href="/login">
              {hero.secondaryCta}
            </Link>
          </div>
          <p className="l-reassurance">{hero.reassurance}</p>
        </div>

        <figure className="l-mockup" aria-label="XenoDesk workspace product preview">
          <div className="l-mockup-bar">
            <span className="l-mockup-dots" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            <span className="l-mockup-caption">Workspace · Customer Genome</span>
          </div>

          <div className="l-mockup-body">
            <div className="l-mock-card">
              <div className="l-mock-row">
                <div className="l-mock-avatar" aria-hidden="true">
                  NR
                </div>
                <div className="l-mock-id">
                  <strong>Nadia Rahman</strong>
                  <span>Messenger · +880 17•• ••••42</span>
                </div>
                <span className="l-mock-badge">
                  <Repeat size={13} aria-hidden="true" />
                  Returning buyer
                </span>
              </div>
              <div className="l-mock-stats">
                <div>
                  <span>Qualifying orders</span>
                  <strong>4 orders</strong>
                </div>
                <div>
                  <span>Net spend</span>
                  <strong>৳6,480</strong>
                </div>
                <div>
                  <span>Waitlist</span>
                  <strong>Kurta · Black M</strong>
                </div>
              </div>
            </div>

            <div className="l-mock-card">
              <div className="l-mock-row l-mock-row--between">
                <span className="l-mock-label">Captured review</span>
                <span className="l-mock-consent">
                  <CheckCircle2 size={13} aria-hidden="true" />
                  Approved for export
                </span>
              </div>
              <p className="l-mock-quote">
                “Fabric matched the sizing chart cleanly and arrived in two days.”
              </p>
            </div>

            <div className="l-mock-card l-mock-card--chat">
              <div className="l-mock-row l-mock-row--between">
                <span className="l-mock-label">
                  <Bot size={14} aria-hidden="true" />
                  Agent Workspace
                </span>
                <span className="l-mock-readonly">
                  <Lock size={12} aria-hidden="true" />
                  Read-only AI
                </span>
              </div>
              <p className="l-mock-answer">
                3 buyers are waiting on <strong>Black M</strong>. Ready to preview restock batch for
                owner approval.
              </p>
              <span className="l-mock-footnote">
                <ShieldCheck size={13} aria-hidden="true" />
                No outbound message sent without owner confirmation
              </span>
            </div>
          </div>
          <figcaption className="visually-hidden">
            Sample workspace showing returning buyer profile, approved review, and read-only AI
            assistant summary.
          </figcaption>
        </figure>
      </div>
    </section>
  );
}
