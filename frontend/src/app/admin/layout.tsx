import type { Metadata } from "next";
import "../../styles/admin.css";
import { AdminSessionProvider } from "../../lib/admin/session";
import { AdminShell } from "../../components/admin/AdminShell";

export const metadata: Metadata = {
  title: "Platform admin",
  robots: { index: false, follow: false },
};

/**
 * The admin portal's own layout.
 *
 * **A separate layout, a separate provider, a separate stylesheet.** The
 * tenant app and the admin portal share no session state and no navigation,
 * so an operator cannot wander from one into the other with a stale token.
 */
export default function AdminLayout({ children }: { children: React.ReactNode }) {
  return (
    <AdminSessionProvider>
      <AdminShell>{children}</AdminShell>
    </AdminSessionProvider>
  );
}
