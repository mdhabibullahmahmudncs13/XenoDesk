export type NavItem = {
  id: string;
  label: string;
  href: string;
  external?: boolean;
};

export type PricingPlan = {
  id: string;
  name: string;
  badge: string;
  priceLabel: string;
  description: string;
  features: string[];
  ctaLabel: string;
  ctaHref: string;
  highlighted?: boolean;
};

export type FaqItem = {
  question: string;
  answer: string;
};

export const siteCopy = {
  brand: "XENODESK",
  contactEmail: "hello@xenodesk.app",
  navLinks: [
    { id: "features", label: "Features", href: "#features" },
    { id: "how-it-works", label: "How it works", href: "#how-it-works" },
    { id: "pricing", label: "Pricing", href: "#pricing" },
    { id: "faq", label: "FAQ", href: "#faq" },
    { id: "contact", label: "Contact", href: "mailto:hello@xenodesk.app", external: true },
  ] satisfies NavItem[],
  hero: {
    eyebrow: "CUSTOMER GENOME · CONSENT-FIRST REVIEWS · READ-ONLY AI",
    headline: "Know your customers. Act with confidence.",
    subhead:
      "XenoDesk brings repeat-customer history, variant-safe restock lists, consent-aware reviews, and a read-only business assistant into one calm workspace.",
    primaryCta: "Create your workspace",
    secondaryCta: "Sign in",
    reassurance: "Consent-first. Read-only AI. No credit card required.",
  },
  trustStrip: [
    { label: "Consent-aware by design", detail: "Active permission before any review export" },
    { label: "Read-only AI assistant", detail: "Answers from your store data, never sends unapproved replies" },
    { label: "Variant-safe restock lists", detail: "Size and color waitlists never mix" },
    { label: "Built for online sellers", detail: "Works with CSV order imports and Messenger" },
  ],
  features: [
    {
      id: "genome",
      badge: "Customer Genome",
      title: "Understand repeat customers",
      description:
        "See who buys again, what variants they prefer, and when to bring waiting buyers back without guesswork.",
      bullets: [
        "Authoritative purchase timelines filtered by date and product",
        "Returning-customer bubbles linked safely by phone or email",
        "Variant-specific restock waiting lists with owner batch approval",
      ],
    },
    {
      id: "reviews",
      badge: "Consent-aware Reviews",
      title: "Keep consent in control",
      description:
        "Capture honest buyer replies after delivery, keep their exact words intact, and publish only with active permission.",
      bullets: [
        "Original customer feedback preserved verbatim on every card",
        "Supports named, anonymous, and instant consent revocation",
        "Revoked reviews are automatically excluded from exports",
      ],
    },
    {
      id: "workspace",
      badge: "Agent Workspace",
      title: "Ask without giving up control",
      description:
        "Give your team fast answers from FAQs, order counts, and grounded documents without risking automated actions.",
      bullets: [
        "Strict read-only AI with citation verification and PII masking",
        "Deterministic metrics lookups separate from LLM summaries",
        "Zero autonomous customer outreach or silent database writes",
      ],
    },
  ],
  howItWorks: {
    eyebrow: "HOW IT WORKS",
    title: "From raw orders to clear decisions in three steps",
    steps: [
      {
        number: "01",
        title: "Connect your sales data",
        description:
          "Import historical orders via CSV in minutes or stream live orders and Messenger conversations into your isolated workspace.",
      },
      {
        number: "02",
        title: "Understand customers",
        description:
          "XenoDesk computes repeat-buyer metrics, identifies co-purchased items, and keeps variant restock waitlists organized automatically.",
      },
      {
        number: "03",
        title: "Ask and act safely",
        description:
          "Ask the read-only assistant any business question, export consented reviews, and approve restock notifications only when you choose.",
      },
    ],
  },
  safety: {
    eyebrow: "SAFETY & CONSENT",
    title: "Automation that never goes behind your back",
    description:
      "Most tools blur analysis with action. XenoDesk separates what the AI can read from what only a business owner can approve.",
    pillars: [
      {
        title: "Strictly read-only AI",
        description:
          "Your assistant inspects FAQs and verified records to answer questions, and refuses prompts asking it to message buyers or alter data.",
      },
      {
        title: "No unapproved outreach",
        description:
          "Restock events alert you first. Messages go out only after an owner reviews eligibility, sees skip reasons, and confirms a batch.",
      },
      {
        title: "Permission-gated reviews",
        description:
          "Review cards and exports check active consent every time—honoring anonymous preferences and revocations immediately.",
      },
    ],
  },
  pricing: {
    eyebrow: "PRICING",
    title: "Simple plans during early access",
    subtitle:
      "XenoDesk is currently onboarding online sellers in early access. Join now to lock in founding workspace support.",
    plans: [
      {
        id: "early-access",
        name: "Early Access Workspace",
        badge: "Free during beta",
        priceLabel: "Early access",
        description:
          "Full access to Customer Genome, CSV order imports, consent-first reviews, and your read-only business assistant.",
        features: [
          "Repeat-buyer timelines & returning-customer bubbles",
          "Variant-safe Restore Product waitlists & restock previews",
          "Consent-gated review library & marketing card generator",
          "Read-only Agent Workspace with grounded citations",
        ],
        ctaLabel: "Create your workspace",
        ctaHref: "/signup",
        highlighted: true,
      },
      {
        id: "guided-onboarding",
        name: "Multi-Channel Team",
        badge: "Concierge setup",
        priceLabel: "Contact us",
        description:
          "For growing seller teams connecting Meta Business Suite, custom order webhooks, and dedicated onboarding.",
        features: [
          "Everything in Early Access Workspace",
          "Guided Meta Business Suite & Messenger media setup",
          "Direct store webhook integration & multi-user roles",
          "Priority support for catalog & historical order migration",
        ],
        ctaLabel: "Contact our team",
        ctaHref: "mailto:hello@xenodesk.app?subject=XenoDesk%20Early%20Access",
      },
    ] satisfies PricingPlan[],
  },
  faqs: [
    {
      question: "Can the AI assistant message customers or edit orders on its own?",
      answer:
        "No. Agent Workspace is strictly read-only. It can answer business questions from FAQs and retrieved records, but write actions and outbound customer messages always require an explicit human confirmation step.",
    },
    {
      question: "How does XenoDesk match returning customers on Facebook Messenger?",
      answer:
        "XenoDesk matches by verified platform links, exact phone number, or exact email—never by display name. When an identity is uncertain, it hides purchase totals and lets your staff link the profile manually.",
    },
    {
      question: "How do variant-safe restock lists work?",
      answer:
        "Customers waiting for Size M in Black are tracked separately from Size L or White. When stock returns, XenoDesk notifies you first and generates a preview showing eligible buyers and consent status before anything is sent.",
    },
    {
      question: "What happens if a customer revokes review permission?",
      answer:
        "Their review consent state updates immediately with an audit record. Future exports and marketing card workflows exclude revoked reviews automatically while keeping original feedback unaltered.",
    },
    {
      question: "Do I need an active Shopify or custom store API to start?",
      answer:
        "No. You can download a UTF-8 CSV template inside Repeat Buyers and import up to 500 historical orders per upload right away, or push live orders later using the signed order webhook.",
    },
    {
      question: "Is my store data isolated from other businesses?",
      answer:
        "Yes. Every database query and storage path is scoped strictly to your business account using PostgreSQL Row-Level Security.",
    },
  ] satisfies FaqItem[],
  finalCta: {
    eyebrow: "GET STARTED",
    title: "Ready to know your customers better?",
    description:
      "Set up your workspace in under two minutes. Import an order CSV or connect your store whenever you are ready.",
    buttonLabel: "Create your workspace",
    buttonHref: "/signup",
  },
  footer: {
    tagline: "Customer intelligence, consent-aware reviews, and read-only AI for online sellers.",
    roadmapBadge: "Ads Intelligence · Coming soon",
    columns: [
      {
        heading: "Product",
        links: [
          { label: "Features", href: "#features" },
          { label: "How it works", href: "#how-it-works" },
          { label: "Pricing", href: "#pricing" },
          { label: "FAQ", href: "#faq" },
        ],
      },
      {
        heading: "Company",
        links: [
          { label: "Sign in", href: "/login" },
          { label: "Create workspace", href: "/signup" },
          { label: "Contact", href: "mailto:hello@xenodesk.app" },
        ],
      },
      {
        heading: "Legal & Trust",
        links: [
          { label: "Safety & consent", href: "#safety" },
          { label: "Privacy", href: "#privacy-note" },
          { label: "Terms", href: "#terms-note" },
        ],
      },
    ],
  },
};
