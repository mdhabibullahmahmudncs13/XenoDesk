"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import {
  Activity,
  Building2,
  CreditCard,
  FileText,
  Gauge,
  LogOut,
  Megaphone,
  Settings2,
  Shield,
  Users,
} from "lucide-react";
import { ThemeToggle } from "../ThemeToggle";
import { Permission } from "../../lib/admin/rbac";
import { useAdminSession } from "../../lib/admin/session";
import { ROLE_LABELS, type Role } from "../../lib/admin/rbac";

/**
 * The admin shell.
 *
 * **The navigation is the permission matrix, made visible.** A link the
 * signed-in admin's role cannot use is not rendered, rather than rendered and
 * refused. The API refuses it either way — this only saves the operator a
 * pointless 403.
 */
export function AdminShell({ children }: { children: ReactNode }) {
  const { admin, can, signOut, state } = useAdminSession();
  const pathname = usePathname();
  const [signingOut, setSigningOut] = useState(false);

  useEffect(() => {
    if (state === "signed-out" && pathname !== "/admin/login") {
      window.location.replace("/admin/login");
    }
  }, [pathname, state]);

  if (state === "loading" || state === "signed-out") {
    return (
      <div className="admin-shell-loading" role="status" aria-live="polite">
        <span className="skeleton-line skeleton-line--lg" />
        <span className="sr-only">Loading the admin portal…</span>
      </div>
    );
  }

  const role = (admin?.role ?? "analyst") as Role;

  const groups: Array<{
    label: string;
    items: Array<{ href: string; label: string; icon: typeof Gauge; permission: string }>;
  }> = [
    {
      label: "Overview",
      items: [
        { href: "/admin", label: "Dashboard", icon: Gauge, permission: Permission.dashboardView },
        {
          href: "/admin/reports",
          label: "Reports",
          icon: Activity,
          permission: Permission.reportsView,
        },
      ],
    },
    {
      label: "Tenants",
      items: [
        {
          href: "/admin/businesses",
          label: "Businesses",
          icon: Building2,
          permission: Permission.businessView,
        },
        { href: "/admin/users", label: "Users", icon: Users, permission: Permission.userView },
        {
          href: "/admin/usage",
          label: "Usage & limits",
          icon: Activity,
          permission: Permission.usageView,
        },
      ],
    },
    {
      label: "Billing",
      items: [
        {
          href: "/admin/billing/plans",
          label: "Plans",
          icon: FileText,
          permission: Permission.billingView,
        },
        {
          href: "/admin/billing/subscriptions",
          label: "Subscriptions",
          icon: CreditCard,
          permission: Permission.billingView,
        },
        {
          href: "/admin/billing/invoices",
          label: "Invoices & payments",
          icon: FileText,
          permission: Permission.billingView,
        },
        {
          href: "/admin/billing/coupons",
          label: "Coupons",
          icon: FileText,
          permission: Permission.billingView,
        },
      ],
    },
    {
      label: "Operations",
      items: [
        { href: "/admin/logs", label: "Logs", icon: Shield, permission: Permission.logsAuditView },
        {
          href: "/admin/operations",
          label: "Platform",
          icon: Megaphone,
          permission: Permission.flagsManage,
        },
        {
          href: "/admin/settings",
          label: "Settings",
          icon: Settings2,
          permission: Permission.platformSettingsManage,
        },
      ],
    },
  ];

  async function handleSignOut() {
    setSigningOut(true);
    await signOut();
    window.location.replace("/admin/login");
  }

  return (
    <div className="admin-shell">
      <a className="skip-link" href="#admin-main">
        Skip to content
      </a>

      <aside className="admin-sidebar">
        <div className="admin-sidebar-brand">
          <span className="admin-brand-mark" aria-hidden="true">
            XD
          </span>
          <span className="admin-brand-text">
            <strong>XenoDesk</strong>
            <small>Platform admin</small>
          </span>
        </div>

        <nav className="admin-nav" aria-label="Admin sections">
          {groups.map((group) => {
            const visible = group.items.filter((item) => can(item.permission));
            if (visible.length === 0) return null;
            return (
              <div className="admin-nav-group" key={group.label}>
                <p className="eyebrow">{group.label}</p>
                {visible.map((item) => {
                  const Icon = item.icon;
                  const active =
                    item.href === "/admin"
                      ? pathname === "/admin"
                      : pathname.startsWith(item.href);
                  return (
                    <Link
                      key={item.href}
                      href={item.href}
                      className="admin-nav-link"
                      aria-current={active ? "page" : undefined}
                    >
                      <Icon size={17} aria-hidden="true" className="nav-icon" />
                      <span className="nav-label">{item.label}</span>
                    </Link>
                  );
                })}
              </div>
            );
          })}
        </nav>

        <div className="admin-sidebar-footer">
          <div className="admin-user">
            <span className="admin-user-avatar" aria-hidden="true">
              {(admin?.name ?? admin?.email ?? "?").slice(0, 1).toUpperCase()}
            </span>
            <span className="admin-user-meta">
              <span className="admin-user-name">{admin?.name ?? admin?.email}</span>
              <span className="admin-user-role">{ROLE_LABELS[role] ?? role}</span>
            </span>
          </div>
          <button
            type="button"
            className="admin-signout"
            onClick={handleSignOut}
            disabled={signingOut}
          >
            <LogOut size={16} aria-hidden="true" />
            {signingOut ? "Signing out…" : "Sign out"}
          </button>
        </div>
      </aside>

      <div className="admin-main-region">
        <header className="admin-topbar">
          <span className="admin-topbar-title">Platform admin portal</span>
          <div className="admin-topbar-actions">
            <ThemeToggle className="theme-toggle-btn" />
          </div>
        </header>
        <main className="admin-content" id="admin-main">
          {children}
        </main>
      </div>
    </div>
  );
}
