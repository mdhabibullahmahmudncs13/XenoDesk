import { FileCheck2, Lock, UserCheck } from "lucide-react";
import { siteCopy } from "./content";

const pillarIcons = [Lock, UserCheck, FileCheck2];

export function SafetySection() {
  const { safety } = siteCopy;
  return (
    <section id="safety" className="l-section" aria-labelledby="safety-heading">
      <div className="l-container l-safety-wrap">
        <div className="l-safety-intro">
          <p className="l-eyebrow">{safety.eyebrow}</p>
          <h2 id="safety-heading" className="l-section-title">
            {safety.title}
          </h2>
          <p className="l-section-lede">{safety.description}</p>
        </div>

        <div className="l-safety-grid">
          {safety.pillars.map((pillar, idx) => {
            const Icon = pillarIcons[idx] ?? Lock;
            return (
              <article key={pillar.title} className="l-safety-card">
                <span className="l-icon-badge" aria-hidden="true">
                  <Icon size={20} />
                </span>
                <h3>{pillar.title}</h3>
                <p>{pillar.description}</p>
              </article>
            );
          })}
        </div>
      </div>
    </section>
  );
}
