import type { Metadata } from "next";
import "../styles/globals.css";
import { AppShell } from "../components/AppShell";

export const metadata: Metadata = {
  metadataBase: new URL(process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000"),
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
    images: [{ url: "/brand/xenodesk-banner.jpg", width: 1600, height: 1199, alt: "XenoDesk" }],
  },
  twitter: {
    card: "summary_large_image",
    title: "XenoDesk — Customer Intelligence for Online Sellers",
    description:
      "Repeat-customer history, variant-safe restock alerts, consent-first reviews, and read-only AI.",
    images: ["/brand/xenodesk-banner.jpg"],
  },
};

const THEME_INIT_SCRIPT = `try{var m=localStorage.getItem("color-scheme");if(m==="light"||m==="dark"){var el=document.querySelector('meta[name="color-scheme"]');if(el)el.content=m;}}catch(e){}`;

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <meta name="color-scheme" content="light dark" />
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
