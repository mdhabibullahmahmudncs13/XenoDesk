import Link from "next/link";
import { siteCopy } from "./content";

export function FinalCta() {
  const { finalCta } = siteCopy;
  return (
    <section className="l-section l-final-wrap" aria-labelledby="final-cta-heading">
      <div className="l-container">
        <div className="l-final-band">
          <div>
            <p className="l-eyebrow l-eyebrow--light">{finalCta.eyebrow}</p>
            <h2 id="final-cta-heading" className="l-final-title">
              {finalCta.title}
            </h2>
            <p className="l-final-desc">{finalCta.description}</p>
          </div>
          <Link className="primary-action l-final-btn" href={finalCta.buttonHref}>
            {finalCta.buttonLabel}
          </Link>
        </div>
      </div>
    </section>
  );
}
