"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Menu, X } from "lucide-react";
import { ThemeToggle } from "../ThemeToggle";
import { siteCopy } from "./content";

const SECTION_IDS = ["features", "how-it-works", "pricing", "faq"] as const;

export function Navbar() {
  const [stuck, setStuck] = useState(false);
  const [activeId, setActiveId] = useState<string>("");
  const [authenticated, setAuthenticated] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const dialogRef = useRef<HTMLDialogElement | null>(null);

  useEffect(() => {
    setAuthenticated(Boolean(window.localStorage.getItem("xenovarients_access_token")));
  }, []);

  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!sentinel) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        setStuck(!entry.isIntersecting);
      },
      { threshold: [0, 1] },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const sections = SECTION_IDS.map((id) => document.getElementById(id)).filter(
      (el): el is HTMLElement => el !== null,
    );
    if (sections.length === 0) return;

    const observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort((a, b) => b.intersectionRatio - a.intersectionRatio);
        if (visible[0]?.target.id) {
          setActiveId(visible[0].target.id);
        }
      },
      { rootMargin: "-25% 0px -55% 0px", threshold: [0.1, 0.4, 0.7] },
    );
    for (const section of sections) observer.observe(section);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const onClose = () => {
      dialog.returnValue = "";
      setDrawerOpen(false);
    };
    dialog.addEventListener("close", onClose);
    return () => dialog.removeEventListener("close", onClose);
  }, []);

  function openMenu() {
    const dialog = dialogRef.current;
    if (!dialog || dialog.open) return;
    dialog.showModal();
    setDrawerOpen(true);
  }

  function closeMenu() {
    const dialog = dialogRef.current;
    if (!dialog || !dialog.open) return;
    dialog.close();
  }

  function handleBackdropClick(event: React.MouseEvent<HTMLDialogElement>) {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const rect = dialog.getBoundingClientRect();
    const outside =
      event.clientX < rect.left ||
      event.clientX > rect.right ||
      event.clientY < rect.top ||
      event.clientY > rect.bottom;
    if (outside) closeMenu();
  }

  return (
    <>
      <div ref={sentinelRef} className="lnav-sentinel" aria-hidden="true" />
      <header className={stuck ? "lnav-header is-stuck" : "lnav-header"}>
        <div className="lnav-inner">
          <Link className="lnav-brand" href="/" aria-label="XenoDesk home">
            <img
              className="lnav-logo"
              src="/brand/xenodesk-logo.png"
              alt="XenoDesk"
              width={142}
              height={36}
              decoding="async"
            />
          </Link>

          <nav className="lnav-links" aria-label="Primary navigation">
            <ul>
              {siteCopy.navLinks.map((item) => {
                const isActive = activeId === item.id;
                return (
                  <li key={item.id}>
                    <a
                      href={item.href}
                      className={isActive ? "lnav-link is-active" : "lnav-link"}
                      aria-current={isActive ? "location" : undefined}
                    >
                      {item.label}
                    </a>
                  </li>
                );
              })}
            </ul>
          </nav>

          <div className="lnav-actions">
            <ThemeToggle className="lnav-theme-btn theme-toggle-btn" />
            {authenticated ? (
              <Link className="primary-action lnav-cta" href="/dashboard">
                Go to dashboard
              </Link>
            ) : (
              <>
                <Link className="secondary-action lnav-btn" href="/login">
                  Sign in
                </Link>
                <Link className="primary-action lnav-btn" href="/signup">
                  Create your workspace
                </Link>
              </>
            )}
          </div>

          <button
            className="lnav-hamburger"
            type="button"
            aria-label="Open navigation menu"
            aria-expanded={drawerOpen}
            aria-controls="mobile-nav-dialog"
            onClick={openMenu}
          >
            <Menu size={22} aria-hidden="true" />
          </button>
        </div>
      </header>

      <dialog
        ref={dialogRef}
        id="mobile-nav-dialog"
        className="lnav-drawer"
        aria-labelledby="mobile-nav-title"
        onClick={handleBackdropClick}
      >
        <div className="lnav-drawer-head">
          <Link className="lnav-brand" href="/" onClick={closeMenu}>
            <img
              className="lnav-drawer-logo"
              src="/brand/xenodesk-logo.png"
              alt="XenoDesk"
              width={126}
              height={32}
              loading="lazy"
              fetchPriority="low"
              decoding="async"
            />
            <span id="mobile-nav-title" className="sr-only">
              {siteCopy.brand}
            </span>
          </Link>
          <div className="lnav-drawer-head-actions">
            <ThemeToggle className="lnav-drawer-close theme-toggle-btn" />
            <button
              className="lnav-drawer-close"
              type="button"
              aria-label="Close navigation menu"
              onClick={closeMenu}
            >
              <X size={20} aria-hidden="true" />
            </button>
          </div>
        </div>

        <nav aria-label="Mobile navigation">
          <ul className="lnav-drawer-list">
            {siteCopy.navLinks.map((item) => (
              <li key={item.id}>
                <a
                  href={item.href}
                  className={activeId === item.id ? "lnav-drawer-link is-active" : "lnav-drawer-link"}
                  aria-current={activeId === item.id ? "location" : undefined}
                  onClick={closeMenu}
                >
                  {item.label}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <div className="lnav-drawer-actions">
          {authenticated ? (
            <Link className="primary-action" href="/dashboard" onClick={closeMenu}>
              Go to dashboard
            </Link>
          ) : (
            <>
              <Link className="secondary-action" href="/login" onClick={closeMenu}>
                Sign in
              </Link>
              <Link className="primary-action" href="/signup" onClick={closeMenu}>
                Create your workspace
              </Link>
            </>
          )}
        </div>
      </dialog>
    </>
  );
}
