"use client";

import { useEffect } from "react";
import { Moon, Sun } from "lucide-react";

const STORAGE_KEY = "color-scheme";
type ExplicitScheme = "light" | "dark";

function readStoredScheme(): ExplicitScheme | null {
  try {
    const value = window.localStorage.getItem(STORAGE_KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch {
    return null;
  }
}

function getSystemScheme(): ExplicitScheme {
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function applyMetaScheme(scheme: ExplicitScheme | null) {
  const meta = document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]');
  if (meta) {
    meta.content = scheme ?? "light dark";
  }
  window.dispatchEvent(new CustomEvent("color-scheme-change"));
}

/**
 * Two-state theme toggle following the system color scheme by default:
 * - Stores an explicit `"light"` or `"dark"` override only when diverging from system.
 * - Removes the stored override when toggling back to match the current system scheme.
 * - Renders both icons and lets CSS hide the inactive state to avoid hydration mismatch.
 */
export function ThemeToggle({ className = "theme-toggle-btn" }: { className?: string }) {
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key !== STORAGE_KEY && event.key !== null) return;
      applyMetaScheme(readStoredScheme());
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  function handleToggle() {
    const system = getSystemScheme();
    const currentRendered = readStoredScheme() ?? system;
    const target: ExplicitScheme = currentRendered === "dark" ? "light" : "dark";

    if (target === system) {
      try {
        window.localStorage.removeItem(STORAGE_KEY);
      } catch {
        // Still apply for this session even if storage is blocked
      }
      applyMetaScheme(null);
    } else {
      try {
        window.localStorage.setItem(STORAGE_KEY, target);
      } catch {
        // Still apply for this session even if storage is blocked
      }
      applyMetaScheme(target);
    }
  }

  return (
    <button
      type="button"
      className={className}
      onClick={handleToggle}
      title="Toggle color theme"
    >
      <span className="theme-opt-dark">
        <Moon size={16} aria-hidden="true" />
        <span className="sr-only">Switch to dark theme</span>
      </span>
      <span className="theme-opt-light">
        <Sun size={16} aria-hidden="true" />
        <span className="sr-only">Switch to light theme</span>
      </span>
    </button>
  );
}
