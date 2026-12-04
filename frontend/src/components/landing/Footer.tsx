import Link from "next/link";
import { siteCopy } from "./content";

export function Footer() {
  const year = new Date().getFullYear();
  return (
    <footer className="l-footer">
      <div className="l-container">
        <div className="l-footer-top">
          <div className="l-footer-brand">
            <Link className="lnav-brand" href="/" aria-label="XenoDesk home">
              <img
                className="lnav-logo"
                src="/brand/xenodesk-logo.png"
                alt="XenoDesk"
                width={142}
                height={36}
                loading="lazy"
                decoding="async"
              />
            </Link>
            <p className="l-footer-tagline">{siteCopy.footer.tagline}</p>
            <span className="l-roadmap-pill">{siteCopy.footer.roadmapBadge}</span>
          </div>

          <div className="l-footer-cols">
            {siteCopy.footer.columns.map((col) => (
              <div key={col.heading} className="l-footer-col">
                <h3>{col.heading}</h3>
                <ul>
                  {col.links.map((link) => (
                    <li key={link.label}>
                      {link.href.startsWith("/") ? (
                        <Link href={link.href}>{link.label}</Link>
                      ) : (
                        <a href={link.href}>{link.label}</a>
                      )}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </div>

        <div className="l-footer-bottom">
          <p>© {year} XenoDesk. All rights reserved.</p>
          <div className="l-footer-legal">
            <span id="privacy-note">Privacy: Tenant-isolated by PostgreSQL RLS.</span>
            <span id="terms-note">Terms: Human-approved outreach only.</span>
          </div>
        </div>
      </div>
    </footer>
  );
}
