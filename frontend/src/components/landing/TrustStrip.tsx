import { Bot, Layers, ShieldCheck, Store } from "lucide-react";
import { siteCopy } from "./content";

const icons = [ShieldCheck, Bot, Layers, Store];

export function TrustStrip() {
  return (
    <section className="l-trust-strip" aria-label="Core workspace guarantees">
      <div className="l-container">
        <ul className="l-trust-grid">
          {siteCopy.trustStrip.map((item, idx) => {
            const Icon = icons[idx] ?? ShieldCheck;
            return (
              <li key={item.label} className="l-trust-item">
                <span className="l-trust-icon" aria-hidden="true">
                  <Icon size={18} />
                </span>
                <div>
                  <strong>{item.label}</strong>
                  <p>{item.detail}</p>
                </div>
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}
