import Link from "next/link";
import { Check } from "lucide-react";
import { siteCopy } from "./content";

export function Pricing() {
  const { pricing } = siteCopy;
  return (
    <section id="pricing" className="l-section l-section--muted" aria-labelledby="pricing-heading">
      <div className="l-container">
        <div className="l-section-head">
          <p className="l-eyebrow">{pricing.eyebrow}</p>
          <h2 id="pricing-heading" className="l-section-title">
            {pricing.title}
          </h2>
          <p className="l-section-lede">{pricing.subtitle}</p>
        </div>

        <div className="l-pricing-grid">
          {pricing.plans.map((plan) => (
            <article
              key={plan.id}
              className={plan.highlighted ? "l-price-card l-price-card--featured" : "l-price-card"}
            >
              <div className="l-feature-top">
                <h3>{plan.name}</h3>
                <span className="chip">{plan.badge}</span>
              </div>
              <p className="l-price-value">{plan.priceLabel}</p>
              <p className="l-feature-desc">{plan.description}</p>
              <ul className="l-bullet-list">
                {plan.features.map((feat) => (
                  <li key={feat}>
                    <Check size={16} aria-hidden="true" />
                    <span>{feat}</span>
                  </li>
                ))}
              </ul>
              <div className="l-price-cta">
                {plan.ctaHref.startsWith("mailto:") ? (
                  <a className="secondary-action" href={plan.ctaHref}>
                    {plan.ctaLabel}
                  </a>
                ) : (
                  <Link className="primary-action" href={plan.ctaHref}>
                    {plan.ctaLabel}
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
