import { siteCopy } from "./content";

export function Faq() {
  return (
    <section id="faq" className="l-section" aria-labelledby="faq-heading">
      <div className="l-container l-faq-container">
        <div className="l-section-head">
          <p className="l-eyebrow">FAQ</p>
          <h2 id="faq-heading" className="l-section-title">
            Questions sellers ask first
          </h2>
        </div>

        <div className="l-faq-list">
          {siteCopy.faqs.map((item) => (
            <details key={item.question} className="l-faq-item">
              <summary>{item.question}</summary>
              <div className="l-faq-answer">
                <p>{item.answer}</p>
              </div>
            </details>
          ))}
        </div>
      </div>
    </section>
  );
}
