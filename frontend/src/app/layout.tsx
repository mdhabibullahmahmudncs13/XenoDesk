import type { Metadata } from "next";
import "../styles/globals.css";
import { AppShell } from "../components/AppShell";

export const metadata: Metadata = {
  title: {
    default: "XenoDesk — Customer Genome, Reviews & Read-Only AI Workspace",
    template: "%s | XenoDesk",
  },
  description:
    "XenoDesk brings repeat-customer history, variant-safe restock lists, consent-aware reviews, and a read-only business assistant into one workspace for online sellers.",
  openGraph: {
    title: "XenoDesk — Know your customers. Act with confidence.",
    description:
      "Customer Genome, consent-aware reviews, and a read-only AI workspace built for online sellers.",
    type: "website",
    siteName: "XenoDesk",
  },
  twitter: {
    card: "summary",
    title: "XenoDesk — Customer Intelligence for Online Sellers",
    description:
      "Repeat-customer history, variant-safe restock alerts, consent-first reviews, and read-only AI.",
  },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
