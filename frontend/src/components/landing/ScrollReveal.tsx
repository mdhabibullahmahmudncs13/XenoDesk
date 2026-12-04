"use client";

import { useEffect } from "react";

const REVEAL_SELECTOR = [
  ".landing-root .l-section-head",
  ".landing-root .l-safety-intro",
  ".landing-root .l-trust-item",
  ".landing-root .l-feature-card",
  ".landing-root .l-step-card",
  ".landing-root .l-safety-card",
  ".landing-root .l-price-card",
  ".landing-root .l-faq-item",
  ".landing-root .l-final-band",
].join(", ");

/**
 * Fallback scroll-reveal observer for browsers without native CSS
 * `animation-timeline: view()` + `animation-range: entry` support.
 */
export function ScrollReveal() {
  useEffect(() => {
    const supportsNativeViewTimeline =
      typeof CSS !== "undefined" &&
      CSS.supports("(animation-timeline: view()) and (animation-range: entry)");
    const prefersMotion = window.matchMedia("(prefers-reduced-motion: no-preference)").matches;

    if (supportsNativeViewTimeline || !prefersMotion) {
      return;
    }

    const targets = Array.from(document.querySelectorAll<HTMLElement>(REVEAL_SELECTOR));
    if (targets.length === 0) return;

    const foldThreshold = window.innerHeight * 0.92;
    const pending: HTMLElement[] = [];

    for (const el of targets) {
      const siblingIndex = el.parentElement
        ? Array.from(el.parentElement.children).indexOf(el)
        : 0;
      el.style.setProperty("--l-reveal-delay", `${Math.min(siblingIndex, 4) * 60}ms`);

      if (el.getBoundingClientRect().top <= foldThreshold) {
        el.dataset.lReveal = "visible";
      } else {
        el.dataset.lReveal = "hidden";
        pending.push(el);
      }
    }

    if (pending.length === 0) return;

    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          const target = entry.target as HTMLElement;
          target.dataset.lReveal = "visible";
          observer.unobserve(target);
        }
      },
      { threshold: 0.12, rootMargin: "0px 0px -36px 0px" },
    );

    for (const el of pending) observer.observe(el);

    return () => observer.disconnect();
  }, []);

  return null;
}
