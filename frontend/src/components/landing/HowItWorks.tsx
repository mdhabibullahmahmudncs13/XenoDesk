import { siteCopy } from "./content";

export function HowItWorks() {
  const { howItWorks } = siteCopy;
  return (
    <section id="how-it-works" className="l-section l-section--muted" aria-labelledby="how-heading">
      <div className="l-container">
        <div className="l-section-head">
          <p className="l-eyebrow">{howItWorks.eyebrow}</p>
          <h2 id="how-heading" className="l-section-title">
            {howItWorks.title}
          </h2>
        </div>

        <ol className="l-steps-grid">
          {howItWorks.steps.map((step) => (
            <li key={step.number} className="l-step-card">
              <span className="l-step-num" aria-hidden="true">
                {step.number}
              </span>
              <h3>{step.title}</h3>
              <p>{step.description}</p>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}
