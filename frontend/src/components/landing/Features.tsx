import { BotMessageSquare, Check, ShieldCheck, Users } from "lucide-react";
import { siteCopy } from "./content";

const featureIcons = {
  genome: Users,
  reviews: ShieldCheck,
  workspace: BotMessageSquare,
} as const;

export function Features() {
  return (
    <section id="features" className="l-section" aria-labelledby="features-heading">
      <div className="l-container">
        <div className="l-section-head">
          <p className="l-eyebrow">PRODUCT CAPABILITIES</p>
          <h2 id="features-heading" className="l-section-title">
            Everything needed to turn orders into repeat buyers
          </h2>
          <p className="l-section-lede">
            Built around clear seller workflows instead of cluttered dashboards.
          </p>
        </div>

        <div className="l-features-grid">
          {siteCopy.features.map((feature) => {
            const Icon = featureIcons[feature.id as keyof typeof featureIcons] ?? Users;
            return (
              <article key={feature.id} className="l-feature-card">
                <div className="l-feature-top">
                  <span className="l-icon-badge" aria-hidden="true">
                    <Icon size={20} />
                  </span>
                  <span className="chip">{feature.badge}</span>
                </div>
                <h3>{feature.title}</h3>
                <p className="l-feature-desc">{feature.description}</p>
                <ul className="l-bullet-list">
                  {feature.bullets.map((bullet) => (
                    <li key={bullet}>
                      <Check size={16} aria-hidden="true" />
                      <span>{bullet}</span>
                    </li>
                  ))}
                </ul>
              </article>
            );
          })}
        </div>
      </div>
    </section>
  );
}
