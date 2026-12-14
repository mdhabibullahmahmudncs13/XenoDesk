"use client";

import { type FocusEvent, type MouseEvent, useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  BadgePercent,
  Bell,
  BellRing,
  Bot,
  Compass,
  Handshake,
  LayoutDashboard,
  LayoutGrid,
  LineChart,
  Megaphone,
  MessageSquare,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  Pin,
  PinOff,
  Rocket,
  RotateCcw,
  Search,
  Share2,
  ShieldCheck,
  ShoppingBag,
  Sparkles,
  Star,
  UserCog,
  Users,
  type LucideIcon,
} from "lucide-react";
import { clearAccessToken, fetchApi, subscribeToEvents } from "../lib/api";
import { filterManagementNotifications } from "../lib/format";
import { ThemeToggle } from "./ThemeToggle";

type UserMe = {
  role: string;
  name?: string;
  email?: string;
};

type NavItem = {
  label: string;
  href: string;
  icon: LucideIcon;
  adminOnly?: boolean;
};

type NavGroup = {
  label: string;
  links: NavItem[];
};

const SIDEBAR_MODE_KEY = "xenodesk_sidebar_mode";
type SidebarMode = "expanded" | "shrunk";

const groups: NavGroup[] = [
  {
    label: "Overview",
    links: [{ label: "Dashboard", href: "/dashboard", icon: LayoutDashboard }],
  },
  {
    label: "Sourcing Workspace",
    links: [
      { label: "Onboarding", href: "/onboarding", icon: Rocket },
      { label: "Market intelligence", href: "/research", icon: LineChart },
      { label: "Product search", href: "/research/products", icon: Search },
      { label: "Cart", href: "/cart", icon: ShoppingBag },
    ],
  },
  {
    label: "Customer Genome",
    links: [
      { label: "Overview & graph", href: "/customer-genome", icon: Network },
      { label: "Repeat buyers", href: "/customer-genome/repeat-buyers", icon: Users },
      { label: "Restore product", href: "/customer-genome/product-interests", icon: RotateCcw },
      { label: "Restock events", href: "/customer-genome/restock-events", icon: BellRing },
    ],
  },
  {
    label: "Creator Commerce",
    links: [
      { label: "Reviews", href: "/creator-commerce/reviews", icon: Star, adminOnly: true },
      { label: "Marketing cards", href: "/creator-commerce/reviews/cards", icon: LayoutGrid, adminOnly: true },
      { label: "Ads intelligence", href: "/creator-commerce/ads", icon: Megaphone },
      { label: "My ads", href: "/creator-commerce/ads/own", icon: BadgePercent },
      { label: "Collaborations", href: "/creator-commerce/collaborations", icon: Handshake },
      { label: "Influencers", href: "/creator-commerce/influencers", icon: Sparkles },
    ],
  },
  {
    label: "Agent Workspace",
    links: [
      { label: "Chat", href: "/chat", icon: Bot },
      { label: "Tour", href: "/tour", icon: Compass },
    ],
  },
];

function userInitial(user: UserMe | null): string {
  const source = (user?.name || user?.email || "U").trim();
  return source.charAt(0).toUpperCase();
}

export function AppShell({ children }: Readonly<{ children: React.ReactNode }>) {
  const pathname = usePathname();
  const router = useRouter();
  const sidebarRef = useRef<HTMLElement | null>(null);
  const [user, setUser] = useState<UserMe | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [sidebarMode, setSidebarMode] = useState<SidebarMode>("expanded");
  const [tempExpanded, setTempExpanded] = useState(false);
  const [tooltip, setTooltip] = useState<{ label: string; top: number; left: number } | null>(null);
  const [bubbleCount, setBubbleCount] = useState(0);
  const [unreadNotifications, setUnreadNotifications] = useState(0);

  const isExpanded = sidebarMode === "expanded" || tempExpanded || menuOpen;
  const isShrunk = !isExpanded;

  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(SIDEBAR_MODE_KEY);
      if (saved === "shrunk" || saved === "expanded") {
        setSidebarMode(saved);
      }
    } catch {
      // Ignore storage read errors
    }
  }, []);

  const persistSidebarMode = useCallback((next: SidebarMode) => {
    setSidebarMode(next);
    setTempExpanded(false);
    setTooltip(null);
    try {
      window.localStorage.setItem(SIDEBAR_MODE_KEY, next);
    } catch {
      // Ignore storage write errors
    }
  }, []);

  const isPublic =
    pathname === "/" ||
    pathname === "/login" ||
    pathname === "/signup" ||
    pathname === "/auth/login" ||
    pathname === "/auth/signup";

  useEffect(() => {
    if (isPublic) return;
    fetchApi<UserMe>("/api/v1/auth/me")
      .then((me) => setUser(me))
      .catch(() => {
        clearAccessToken();
        router.replace("/login");
      });

    const refreshCounts = () => {
      fetchApi<{ items: Array<{ unread_count: number }> }>("/api/v1/inbox/conversations?limit=100")
        .then((res) =>
          setBubbleCount(res.items.filter((item) => item.unread_count > 0).length),
        )
        .catch(() => undefined);
      fetchApi<{ items: Array<{ kind: string }> }>("/api/v1/notifications?limit=200&unread_only=true")
        .then((res) => setUnreadNotifications(filterManagementNotifications(res.items).length))
        .catch(() => undefined);
    };

    refreshCounts();
    const unsubscribe = subscribeToEvents(
      (event) => {
        if (
          event.type.startsWith("conversation.") ||
          event.type.startsWith("bubble.") ||
          event.type.startsWith("notification.")
        ) {
          refreshCounts();
        }
      },
      refreshCounts,
    );
    const timer = window.setInterval(refreshCounts, 30000);
    return () => {
      unsubscribe();
      window.clearInterval(timer);
    };
  }, [isPublic, pathname, router]);

  useEffect(() => {
    setMenuOpen(false);
    setTempExpanded(false);
    setTooltip(null);
  }, [pathname]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (menuOpen) setMenuOpen(false);
      if (tooltip) setTooltip(null);
      if (tempExpanded) setTempExpanded(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [menuOpen, tooltip, tempExpanded]);

  useEffect(() => {
    if (!tempExpanded) return;
    const onPointerDown = (event: PointerEvent) => {
      if (sidebarRef.current && !sidebarRef.current.contains(event.target as Node)) {
        setTempExpanded(false);
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, [tempExpanded]);

  const showRailTooltip = useCallback(
    (label: string, target: HTMLElement) => {
      if (!isShrunk) return;
      const rect = target.getBoundingClientRect();
      setTooltip({
        label,
        top: rect.top + rect.height / 2,
        left: rect.right + 10,
      });
    },
    [isShrunk],
  );

  const hideRailTooltip = useCallback(() => {
    setTooltip(null);
  }, []);

  const handleSidebarBackgroundClick = useCallback(
    (event: MouseEvent<HTMLElement>) => {
      if (!isShrunk) return;
      const target = event.target as HTMLElement;
      if (target.closest("a, button")) return;
      setTooltip(null);
      setTempExpanded(true);
    },
    [isShrunk],
  );

  const handleSidebarBlur = useCallback(
    (event: FocusEvent<HTMLElement>) => {
      if (!tempExpanded) return;
      if (event.relatedTarget && sidebarRef.current?.contains(event.relatedTarget as Node)) return;
      setTempExpanded(false);
    },
    [tempExpanded],
  );

  if (isPublic) return <>{children}</>;
  if (user === null) return <div className="state-card shell-loading" role="status">Loading workspace…</div>;

  const canManage = user.role === "owner" || user.role === "admin";
  const utilityLinks: NavItem[] = [
    { label: "Profile settings", href: "/settings/profile", icon: UserCog },
    { label: "Meta Business Suite", href: "/settings/integrations", icon: Share2, adminOnly: true },
    { label: "Admin settings", href: "/settings", icon: ShieldCheck, adminOnly: true },
  ];

  const sidebarClasses = [
    "sidebar",
    menuOpen ? "open" : "",
    isShrunk ? "is-shrunk" : "is-expanded",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="app-shell">
      {menuOpen && (
        <button
          className="nav-scrim"
          type="button"
          aria-label="Close navigation"
          onClick={() => setMenuOpen(false)}
        />
      )}
      <aside
        ref={sidebarRef}
        id="primary-navigation"
        className={sidebarClasses}
        aria-label="Primary navigation"
        onClick={handleSidebarBackgroundClick}
        onBlur={handleSidebarBlur}
      >
        <div className="sidebar-header">
          <Link
            className="brand"
            href="/"
            aria-label="XenoDesk Home"
            onMouseEnter={(e) => showRailTooltip("XenoDesk Home", e.currentTarget)}
            onMouseLeave={hideRailTooltip}
            onFocus={(e) => showRailTooltip("XenoDesk Home", e.currentTarget)}
            onBlur={hideRailTooltip}
          >
            {isShrunk ? (
              <img
                className="brand-mark-img"
                src="/brand/xenodesk-mark.png"
                alt="XenoDesk"
                width={36}
                height={36}
                decoding="async"
              />
            ) : (
              <img
                className="brand-logo"
                src="/brand/xenodesk-logo.png"
                alt="XenoDesk"
                width={142}
                height={36}
                decoding="async"
              />
            )}
          </Link>
          <div className="sidebar-header-actions">
            {isShrunk ? (
              <button
                type="button"
                className="sidebar-icon-btn"
                aria-label="Expand sidebar"
                onClick={() => {
                  setTooltip(null);
                  setTempExpanded(true);
                }}
                onMouseEnter={(e) => showRailTooltip("Expand sidebar", e.currentTarget)}
                onMouseLeave={hideRailTooltip}
                onFocus={(e) => showRailTooltip("Expand sidebar", e.currentTarget)}
                onBlur={hideRailTooltip}
              >
                <PanelLeftOpen size={16} aria-hidden="true" />
              </button>
            ) : (
              <>
                {sidebarMode === "shrunk" && (
                  <button
                    type="button"
                    className="sidebar-icon-btn"
                    title="Collapse sidebar"
                    aria-label="Collapse sidebar"
                    onClick={() => setTempExpanded(false)}
                  >
                    <PanelLeftClose size={16} aria-hidden="true" />
                  </button>
                )}
                <button
                  type="button"
                  className={sidebarMode === "expanded" ? "sidebar-icon-btn is-pinned" : "sidebar-icon-btn"}
                  title={sidebarMode === "expanded" ? "Keep compact" : "Lock expanded"}
                  aria-label={sidebarMode === "expanded" ? "Keep compact" : "Lock expanded"}
                  aria-pressed={sidebarMode === "expanded"}
                  onClick={() => persistSidebarMode(sidebarMode === "expanded" ? "shrunk" : "expanded")}
                >
                  {sidebarMode === "expanded" ? (
                    <PinOff size={15} aria-hidden="true" />
                  ) : (
                    <Pin size={15} aria-hidden="true" />
                  )}
                </button>
              </>
            )}
          </div>
        </div>

        <nav onScroll={hideRailTooltip}>
          {groups.map((group, groupIndex) => {
            const visibleLinks = group.links.filter((link) => !link.adminOnly || canManage);
            if (visibleLinks.length === 0) return null;
            return (
              <section key={group.label} className="nav-group">
                {isShrunk ? (
                  groupIndex > 0 && <hr className="nav-divider" aria-hidden="true" />
                ) : (
                  <p className="eyebrow">{group.label}</p>
                )}
                {visibleLinks.map((link) => {
                  const Icon = link.icon;
                  const active = pathname === link.href;
                  return (
                    <Link
                      key={link.href}
                      href={link.href}
                      className={active ? "nav-link active" : "nav-link"}
                      aria-current={active ? "page" : undefined}
                      aria-label={isShrunk ? link.label : undefined}
                      onClick={() => {
                        setTooltip(null);
                        if (sidebarMode === "shrunk") setTempExpanded(false);
                      }}
                      onMouseEnter={(e) => showRailTooltip(link.label, e.currentTarget)}
                      onMouseLeave={hideRailTooltip}
                      onFocus={(e) => showRailTooltip(link.label, e.currentTarget)}
                      onBlur={hideRailTooltip}
                    >
                      <Icon className="nav-icon" size={18} strokeWidth={1.9} aria-hidden="true" />
                      <span className="nav-label">{link.label}</span>
                    </Link>
                  );
                })}
              </section>
            );
          })}
        </nav>

        <div className="sidebar-footer">
          {utilityLinks.map((link) => {
            if (link.adminOnly && !canManage) return null;
            const Icon = link.icon;
            const active = pathname === link.href;
            return (
              <Link
                key={link.href}
                href={link.href}
                className={active ? "settings-link active" : "settings-link"}
                aria-current={active ? "page" : undefined}
                aria-label={isShrunk ? link.label : undefined}
                onClick={() => {
                  setTooltip(null);
                  if (sidebarMode === "shrunk") setTempExpanded(false);
                }}
                onMouseEnter={(e) => showRailTooltip(link.label, e.currentTarget)}
                onMouseLeave={hideRailTooltip}
                onFocus={(e) => showRailTooltip(link.label, e.currentTarget)}
                onBlur={hideRailTooltip}
              >
                <Icon className="nav-icon" size={18} strokeWidth={1.9} aria-hidden="true" />
                <span className="nav-label">{link.label}</span>
              </Link>
            );
          })}
          <div
            className="sidebar-user"
            onMouseEnter={(e) => showRailTooltip(`${user.name || user.email || "Member"} · ${user.role}`, e.currentTarget)}
            onMouseLeave={hideRailTooltip}
          >
            <span className="sidebar-user-avatar" aria-hidden="true">
              {userInitial(user)}
            </span>
            <div className="sidebar-user-meta">
              <span className="sidebar-user-name">{user.name || user.email || "Member"}</span>
              <span className="sidebar-user-role">{user.role}</span>
            </div>
          </div>
        </div>
      </aside>
      {isShrunk && tooltip && (
        <div
          className="rail-tooltip"
          role="tooltip"
          aria-hidden="true"
          style={{ top: tooltip.top, left: tooltip.left }}
        >
          {tooltip.label}
        </div>
      )}
      <main className="main-region">
        <header className="topbar">
          <button
            className="nav-menu-button"
            type="button"
            aria-controls="primary-navigation"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((open) => !open)}
          >
            Menu
          </button>
          <span className="topbar-title">Workspace</span>
          <div className="topbar-actions">
            <Link
              href="/messages"
              className={pathname === "/messages" ? "topbar-pill-btn is-active" : "topbar-pill-btn"}
              aria-current={pathname === "/messages" ? "page" : undefined}
              aria-label={bubbleCount > 0 ? `Messages (${bubbleCount} unread)` : "Messages"}
            >
              <MessageSquare size={14} aria-hidden="true" />
              <span>Messages</span>
              {bubbleCount > 0 && <span className="notif-badge">{bubbleCount}</span>}
            </Link>
            <Link
              href="/notifications"
              className={pathname.startsWith("/notifications") ? "topbar-pill-btn is-active" : "topbar-pill-btn"}
              aria-current={pathname.startsWith("/notifications") ? "page" : undefined}
              aria-label={unreadNotifications > 0 ? `Notifications (${unreadNotifications} unread)` : "Notifications"}
            >
              <Bell size={14} aria-hidden="true" />
              <span>Notifications</span>
              {unreadNotifications > 0 && <span className="notif-badge">{unreadNotifications}</span>}
            </Link>
            <ThemeToggle className="topbar-pill-btn theme-toggle-btn" />
            <button type="button" onClick={() => { clearAccessToken(); router.replace("/login"); }}>
              Sign out
            </button>
          </div>
        </header>
        <div className="workspace-body">
          <div className="content-region">{children}</div>
        </div>
      </main>
    </div>
  );
}
