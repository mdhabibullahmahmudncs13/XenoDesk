"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { fetchApi } from "../lib/api";
import { DemandChart } from "./DemandChart";
import { SupplierQuoteUpload } from "./SupplierQuoteUpload";

type Profile = {
  business_type?: string;
  location?: string;
  product_idea?: string;
  investment_budget?: number;
  team_size?: string;
  account_type?: string;
  experience?: string;
  sales_channels: string[];
};

type ChatMessage = {
  role: "assistant" | "user";
  text: string;
};

type OnboardingStep = {
  complete: boolean;
  field: string | null;
  prompt: string;
  options: string[];
  progress: number;
  total: number;
  profile: Profile | null;
};

type CartListing = {
  id: string;
  listing_id: string;
  marketplace: string;
  title: string;
  unit_price: number | null;
  currency: string;
  shipping_estimate: string | null;
};

type ResolvedListing = {
  listing_id: string;
  marketplace: string | null;
  title: string | null;
  unit_price: number | string | null;
  currency: string | null;
  shipping_estimate: string | null;
  source: string;
  note: string | null;
};

type Quality = { score: number; label: string; reasons?: string[] };

type MarketPanel = { available: boolean; reason?: string; quality: Quality };

type MarketExampleListing = {
  listing_id: string;
  title: string;
  url: string | null;
  price_bdt: number | null;
  original_price_bdt: number | null;
  units_sold: number | null;
  reviews: number | null;
  rating: number | null;
  seller_name: string | null;
  location: string | null;
  in_stock: boolean;
};

type MarketDemandSegment = {
  label: string;
  listing_count: number;
  total_units_sold: number | null;
  total_reviews: number | null;
  median_price_bdt: number | null;
  examples: MarketExampleListing[];
};

type MarketSnapshot = {
  keyword: string;
  captured_at: string;
  expires_at: string;
  cached?: boolean;
  stale?: boolean;
  quality: { score: number; label: string; panels: Record<string, number> };
  demand: MarketPanel & {
    level?: string;
    current_index?: number;
    change_pct?: number | null;
    direction?: string;
    peak_months?: string[];
    seasonality?: { label: string; ratio: number | null };
    regions?: { region: string; index: number }[];
    related_queries?: { query: string }[];
    rising_queries?: { query: string }[];
    series?: { month: string; index: number }[];
    window?: { months: number; from: string; to: string };
  };
  competition: MarketPanel & {
    seller_count?: number;
    listing_count?: number;
    density?: string;
    hhi?: number;
    top_seller_share_pct?: number;
    established_seller_share_pct?: number;
    median_reviews?: number | null;
    median_rating?: number | null;
  };
  prices: MarketPanel & {
    currency?: string;
    median?: number;
    p25?: number;
    p75?: number;
    min?: number;
    max?: number;
    median_discount_pct?: number | null;
    median_units_sold?: number | null;
    sample?: number;
    outliers_removed?: number;
    basis?: string;
  };
  high_demand?: {
    available: boolean;
    reason?: string;
    segments?: MarketDemandSegment[];
    top_listings?: MarketExampleListing[];
  };
  facebook?: {
    available: boolean;
    reason?: string;
    ad_library_url?: string;
    active_ads_sampled?: number;
    advertiser_count?: number;
    top_advertisers?: { page_name: string; ad_count: number }[];
    platforms?: Record<string, number>;
    recent_ads?: {
      ad_id: string;
      page_name: string | null;
      created_at: string | null;
      snapshot_url: string | null;
      platforms: string[];
    }[];
  };
  risks: { id: string; label: string; level: string; detail: string }[];
  sources: { id: string; label: string; status: string; detail: string; url: string }[];
  method: string;
};

const emptyProfile: Profile = {
  business_type: "",
  location: "",
  product_idea: "",
  investment_budget: undefined,
  team_size: "",
  account_type: "",
  experience: "",
  sales_channels: [],
};

// The onboarding assistant's name, used on every bubble so the chat reads as one
// person talking rather than a sequence of system prompts.
const ASSISTANT = "Xeni";

export const EXCHANGE_RATES: Record<string, number> = {
  BDT: 1,
  USD: 122,
  CNY: 17.2,
};

export const TARGET_MARKETPLACES = [
  {
    id: "alibaba",
    name: "Alibaba",
    role: "Global B2B Wholesale",
    badge: "Trade Assurance · Bulk MOQ",
    description: "Primary international B2B platform for volume orders directly from verified Chinese and Asian manufacturers.",
    portalUrl: "https://offer.alibaba.com/cps/dnqh1l8c?bm=cps&src=saf",
    getSearchUrl: (k: string) =>
      `https://offer.alibaba.com/cps/dnqh1l8c?bm=cps&src=saf&SearchText=${encodeURIComponent(k)}`,
    note: "Prices in USD. MOQ applies. Air/Sea cargo clearance required.",
  },
  {
    id: "dhgate",
    name: "DHgate",
    role: "Cross-Border Wholesale",
    badge: "Low MOQ · English Catalog",
    description: "Fast wholesale marketplace with smaller minimum orders, direct door-to-door shipping, and buyer protection.",
    portalUrl: "https://www.dhgate.com/",
    getSearchUrl: (k: string) =>
      `https://www.dhgate.com/wholesale/search.do?act=search&sus=&searchkey=${encodeURIComponent(k)}`,
    note: "Prices in USD. Lower minimum order requirements.",
  },
  {
    id: "1688",
    name: "1688 (Alibaba Domestic)",
    role: "China Factory Wholesale",
    badge: "Lowest Factory Prices",
    description: "Alibaba's domestic wholesale marketplace. Real ex-factory rates without international middleman markup.",
    portalUrl: "https://www.1688.com/",
    getSearchUrl: (k: string) =>
      `https://air.1688.com/k/search.html?keywords=${encodeURIComponent(k)}`,
    note: "Prices in CNY (¥). Best sourced via Bangladeshi forwarding agent.",
  },
  {
    id: "pinduoduo",
    name: "Pinduoduo (Mobile)",
    role: "Direct Manufacturer Deals",
    badge: "Factory Direct · Ultra Low",
    description: "Mobile-first Chinese marketplace with aggressive factory-direct pricing and group wholesale discounts.",
    portalUrl: "https://mobile.yangkeduo.com/",
    getSearchUrl: (k: string) =>
      `https://mobile.yangkeduo.com/search_result.html?search_key=${encodeURIComponent(k)}`,
    note: "Mobile interface in Chinese. Prices in CNY (¥).",
  },
  {
    id: "goofish",
    name: "Goofish (Xianyu)",
    role: "Overstock & Liquidation",
    badge: "Factory Surplus · Clearance",
    description: "Alibaba's liquidation and surplus platform. Ideal for finding excess factory inventory and liquidation lots at deep discounts.",
    portalUrl: "https://www.goofish.com/",
    getSearchUrl: (k: string) =>
      `https://www.goofish.com/search?q=${encodeURIComponent(k)}`,
    note: "Single lot / surplus inventory. Prices in CNY (¥).",
  },
  {
    id: "skybuybd",
    name: "SkyBuyBD",
    role: "Local BD Procurement Agent",
    badge: "BDT Payment · Air/Sea Cargo to BD",
    description: "Dhaka-based procurement and logistics platform allowing Bangladeshi sellers to buy from 1688/Taobao with local payment & customs clearance.",
    portalUrl: "https://skybuybd.com/",
    getSearchUrl: (k: string) =>
      `https://skybuybd.com/search?keyword=${encodeURIComponent(k)}`,
    note: "Direct BDT pricing (Bkash/Nagad/Bank). Doorstep delivery in Bangladesh.",
  },
];

export function SourcingWorkspace({ view }: { view: "onboarding" | "research" | "products" | "cart" | "settings" }) {
  const router = useRouter();
  const [profile, setProfile] = useState<Profile>(emptyProfile);
  const [cart, setCart] = useState<CartListing[]>([]);
  const [snapshot, setSnapshot] = useState<MarketSnapshot | null>(null);
  const [keyword, setKeyword] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [chatAnswer, setChatAnswer] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [currentStep, setCurrentStep] = useState<OnboardingStep | null>(null);
  const [selectedChannels, setSelectedChannels] = useState<string[]>([]);
  const chatListRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const atBottomRef = useRef(true);
  const [atBottom, setAtBottom] = useState(true);

  // States for Listing Importer (Option 2)
  const [importMarketplace, setImportMarketplace] = useState("Alibaba");
  const [importListingUrl, setImportListingUrl] = useState("");
  const [importTitle, setImportTitle] = useState("");
  const [importPrice, setImportPrice] = useState("");
  const [importCurrency, setImportCurrency] = useState("USD");
  const [importShipping, setImportShipping] = useState("");
  const [importFeedback, setImportFeedback] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [importResolveStatus, setImportResolveStatus] = useState("");
  const [isResolvingListing, setIsResolvingListing] = useState(false);
  const [isImporting, setIsImporting] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const resolveAbortRef = useRef<AbortController | null>(null);
  const lastResolvedRef = useRef("");
  const editedFieldsRef = useRef({
    title: false,
    price: false,
    currency: false,
    shipping: false,
  });

  useEffect(() => {
    if (view === "onboarding") {
      fetchApi<OnboardingStep>("/api/v1/sourcing/onboarding")
        .then((step) => {
          setCurrentStep(step);
          setProfile(step.profile || emptyProfile);
          if (step.profile?.product_idea) setKeyword(step.profile.product_idea);
          // A returning reader still gets the last line, even when it is the closing one.
          setChatMessages([{ role: "assistant", text: step.prompt }]);
          setLoaded(true);
        })
        .catch((error: Error) => {
          setMessage(error.message);
          setLoaded(true);
        });
      return;
    }

    if (view === "products" || view === "cart") {
      fetchApi<CartListing[]>("/api/v1/sourcing/cart")
        .then((items) => setCart(items))
        .catch(() => {});
    }

    if (view !== "research" && view !== "products" && view !== "settings") {
      setLoaded(true);
      return;
    }

    fetchApi<Profile | null>("/api/v1/sourcing/profile")
      .then((saved) => {
        if (saved) {
          setProfile(saved);
          if (saved.product_idea) setKeyword(saved.product_idea);
        }
        setLoaded(true);
      })
      .catch((error: Error) => {
        setMessage(error.message);
        setLoaded(true);
      });
  }, [view]);

  async function refreshCart() {
    try {
      const items = await fetchApi<CartListing[]>("/api/v1/sourcing/cart");
      setCart(items);
    } catch {
      // ignore
    }
  }

  async function removeFromCart(listingId: string) {
    setDeletingId(listingId);
    try {
      await fetchApi(`/api/v1/sourcing/cart/${encodeURIComponent(listingId)}`, {
        method: "DELETE",
      });
      setCart((prev) => prev.filter((item) => item.listing_id !== listingId && item.id !== listingId));
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Failed to remove listing.");
    } finally {
      setDeletingId(null);
    }
  }

  async function resolveListingDetails(rawQuery: string, marketplace: string) {
    const trimmed = rawQuery.trim();
    if (!trimmed) {
      resolveAbortRef.current?.abort();
      setIsResolvingListing(false);
      setImportResolveStatus("");
      lastResolvedRef.current = "";
      return;
    }

    const requestKey = `${marketplace}::${trimmed}`;
    if (lastResolvedRef.current === requestKey) return;

    resolveAbortRef.current?.abort();
    const controller = new AbortController();
    resolveAbortRef.current = controller;
    setIsResolvingListing(true);
    setImportResolveStatus("Looking up listing details…");

    try {
      const resolved = await fetchApi<ResolvedListing>("/api/v1/sourcing/listings/resolve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({ query: trimmed, marketplace }),
      });
      if (controller.signal.aborted) return;

      const effectiveMarketplace = resolved.marketplace ?? marketplace;
      lastResolvedRef.current = `${effectiveMarketplace}::${trimmed}`;

      if (resolved.marketplace) {
        setImportMarketplace(resolved.marketplace);
      }
      if (resolved.title) {
        const nextTitle = resolved.title;
        setImportTitle((prev) =>
          !editedFieldsRef.current.title || !prev.trim() ? nextTitle : prev,
        );
      }
      if (resolved.unit_price !== null && resolved.unit_price !== undefined) {
        const nextPrice = String(resolved.unit_price);
        setImportPrice((prev) =>
          !editedFieldsRef.current.price || !prev.trim() ? nextPrice : prev,
        );
      }
      if (resolved.currency) {
        const nextCurrency = resolved.currency;
        setImportCurrency((prev) =>
          !editedFieldsRef.current.currency ? nextCurrency : prev,
        );
      }
      if (resolved.shipping_estimate) {
        const nextShipping = resolved.shipping_estimate;
        setImportShipping((prev) =>
          !editedFieldsRef.current.shipping || !prev.trim() ? nextShipping : prev,
        );
      }

      if (resolved.source === "cart") {
        setImportResolveStatus("Loaded saved details from your sourcing cart.");
      } else if (resolved.source === "page" && resolved.unit_price !== null) {
        setImportResolveStatus(
          `Auto-filled details from ${resolved.marketplace ?? "listing"}.`,
        );
      } else if (resolved.note) {
        setImportResolveStatus(resolved.note);
      } else {
        setImportResolveStatus("");
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      if (!controller.signal.aborted) {
        setImportResolveStatus("");
      }
    } finally {
      if (!controller.signal.aborted) {
        setIsResolvingListing(false);
      }
    }
  }

  useEffect(() => {
    if (view !== "products") return;
    const trimmed = importListingUrl.trim();
    if (!trimmed) {
      resolveAbortRef.current?.abort();
      setIsResolvingListing(false);
      setImportResolveStatus("");
      lastResolvedRef.current = "";
      return;
    }
    const looksLikeUrl = trimmed.startsWith("http") || trimmed.includes(".");
    if (!looksLikeUrl && trimmed.length < 3) return;

    const timer = window.setTimeout(() => {
      void resolveListingDetails(trimmed, importMarketplace);
    }, 450);
    return () => window.clearTimeout(timer);
  }, [view, importListingUrl, importMarketplace]);

  async function handleImportListing(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setImportFeedback(null);
    const title = importTitle.trim();
    if (!title) {
      setImportFeedback({ type: "error", text: "Please provide a product title." });
      return;
    }
    const rawPrice = parseFloat(importPrice);
    if (isNaN(rawPrice) || rawPrice <= 0) {
      setImportFeedback({ type: "error", text: "Please enter a valid positive unit price." });
      return;
    }

    setIsImporting(true);
    try {
      const rate = EXCHANGE_RATES[importCurrency] ?? 1;
      const bdtPrice = Math.round(rawPrice * rate);
      const cleanUrl = importListingUrl.trim();
      const listingId = cleanUrl || `${importMarketplace.toLowerCase().replace(/[^a-z0-9]/g, "")}-${Date.now()}`;

      let finalShipping = importShipping.trim();
      if (importCurrency !== "BDT") {
        const origQuote = `Orig: ${importCurrency} ${rawPrice.toFixed(2)}`;
        finalShipping = finalShipping ? `${finalShipping} (${origQuote})` : origQuote;
      }

      await fetchApi<CartListing>("/api/v1/sourcing/cart", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          listing_id: listingId,
          marketplace: importMarketplace,
          title: title,
          unit_price: bdtPrice,
          currency: "BDT",
          shipping_estimate: finalShipping || null,
        }),
      });

      setImportFeedback({
        type: "success",
        text: `Added "${title}" from ${importMarketplace} (est. ৳${bdtPrice.toLocaleString("en-US")} BDT).`,
      });
      setImportTitle("");
      setImportPrice("");
      setImportListingUrl("");
      setImportShipping("");
      setImportResolveStatus("");
      lastResolvedRef.current = "";
      editedFieldsRef.current = {
        title: false,
        price: false,
        currency: false,
        shipping: false,
      };
      await refreshCart();
    } catch (err) {
      setImportFeedback({
        type: "error",
        text: err instanceof Error ? err.message : "Unable to save listing.",
      });
    } finally {
      setIsImporting(false);
    }
  }

  function launchAllMarketplaces() {
    const k = keyword.trim() || profile.product_idea || "products";
    TARGET_MARKETPLACES.forEach((m) => {
      window.open(m.getSearchUrl(k), "_blank", "noopener,noreferrer");
    });
  }

  // The list is the only scroll container, so scrolling it never moves the page.
  function scrollToLatest(behavior: ScrollBehavior = "auto") {
    const list = chatListRef.current;
    if (list) list.scrollTo({ top: list.scrollHeight, behavior });
  }

  useEffect(() => {
    // Follow the conversation only while the reader is already at the bottom;
    // otherwise they are reading back and a "Jump to latest" button appears.
    // No animation frame here: a background tab never paints, and the follow must not
    // depend on the tab being visible.
    if (atBottom) scrollToLatest();
  }, [chatMessages, busy, atBottom]);

  useEffect(() => {
    // The composer grows with the text up to about four lines, then scrolls.
    const input = composerRef.current;
    if (!input) return;
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 132)}px`;
  }, [chatAnswer]);

  function handleChatScroll() {
    const list = chatListRef.current;
    if (!list) return;
    const nearBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 72;
    atBottomRef.current = nearBottom;
    setAtBottom(nearBottom);
  }

  useEffect(() => {
    // A shorter list (a resize, the suggestion row, the closing card) would otherwise
    // leave the newest line below the fold. Follow the bottom while the reader was there.
    const list = chatListRef.current;
    if (!list || typeof ResizeObserver === "undefined") return;
    const keepAtBottom = new ResizeObserver(() => {
      if (atBottomRef.current) list.scrollTop = list.scrollHeight;
    });
    keepAtBottom.observe(list);
    return () => keepAtBottom.disconnect();
  }, [loaded]);

  useEffect(() => {
    if (view !== "cart") return;
    fetchApi<CartListing[]>("/api/v1/sourcing/cart")
      .then(setCart)
      .catch((error: Error) => setMessage(error.message));
  }, [view]);

  useEffect(() => {
    if (view !== "research") return;
    // A saved snapshot costs nothing to show and keeps the previous reading visible
    // until the reader asks for a fresh one.
    fetchApi<MarketSnapshot | null>("/api/v1/sourcing/research/latest")
      .then(setSnapshot)
      .catch(() => setSnapshot(null));
  }, [view]);

  async function saveProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      const saved = await fetchApi<Profile>("/api/v1/sourcing/profile", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(profile),
      });
      setProfile(saved);
      setKeyword(saved.product_idea || "");
      setMessage("Profile saved. Market Intelligence can use this idea.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Unable to save onboarding.");
    } finally {
      setBusy(false);
    }
  }

  async function submitOnboardingAnswer(answer: string) {
    const text = answer.trim();
    if (!text || busy) return;
    setBusy(true);
    setMessage("");
    setChatMessages((messages) => [...messages, { role: "user", text }]);
    setChatAnswer("");
    // Sending is deliberate: follow the new message even if reading back.
    atBottomRef.current = true;
    setAtBottom(true);
    try {
      const step = await fetchApi<OnboardingStep>("/api/v1/sourcing/onboarding/answer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ answer: text }),
      });
      setCurrentStep(step);
      setProfile(step.profile || emptyProfile);
      if (step.profile?.product_idea) setKeyword(step.profile.product_idea);
      setSelectedChannels([]);
      if (step.complete) {
        // The server's closing line says back what it understood.
        setChatMessages((messages) => [
          ...messages,
          { role: "assistant", text: step.prompt },
        ]);
      } else {
        setChatMessages((messages) => [
          ...messages,
          { role: "assistant", text: step.prompt },
        ]);
      }
    } catch (error) {
      setChatMessages((messages) => [
        ...messages,
        { role: "assistant", text: error instanceof Error ? error.message : "Unable to save that answer." },
      ]);
    } finally {
      setBusy(false);
      composerRef.current?.focus();
    }
  }

  async function trackProduct(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setMessage("");
    try {
      await fetchApi<{ keyword: string }>("/api/v1/sourcing/products", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ keyword }),
      });
      setMessage(`Tracking saved for ${keyword.trim()}.`);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Unable to save product.");
    } finally {
      setBusy(false);
    }
  }

  async function runResearch(event?: FormEvent<HTMLFormElement>, overrideKeyword?: string) {
    event?.preventDefault();
    const term = (overrideKeyword ?? keyword).trim();
    if (overrideKeyword !== undefined) {
      setKeyword(overrideKeyword);
    }
    if (!term) {
      setMessage("Enter a product idea first.");
      return;
    }
    setBusy(true);
    setMessage("");
    try {
      const fresh = await fetchApi<MarketSnapshot>("/api/v1/sourcing/research", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ keyword: term }),
      });
      setSnapshot(fresh);
      if (!fresh.demand.available && !fresh.competition.available) {
        setMessage("Neither free source answered. Nothing was estimated.");
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Unable to run research.");
    } finally {
      setBusy(false);
    }
  }

  function toggleSalesChannel(channel: string) {
    setProfile((current) => ({
      ...current,
      sales_channels: current.sales_channels.includes(channel)
        ? current.sales_channels.filter((item) => item !== channel)
        : [...current.sales_channels, channel],
    }));
  }

  if (view === "onboarding") {
    if (!loaded) {
      return <section className="screen" aria-live="polite"><div className="state-card">Loading onboarding…</div></section>;
    }
    const complete = currentStep?.complete ?? false;
    const total = currentStep?.total ?? 0;
    const progress = currentStep?.progress ?? 0;
    const options = currentStep?.options ?? [];
    const multiSelect = currentStep?.field === "sales_channels";
    const lastRole = chatMessages[chatMessages.length - 1]?.role;
    return (
      <section className="screen screen-chat" aria-labelledby="onboarding-title">
        <div className="chat-column">
          <header className="chat-heading">
            <div>
              <p className="eyebrow">GETTING STARTED</p>
              <h1 id="onboarding-title">Nice to meet you</h1>
              <p className="muted">A quick chat, about a minute. Type your answer or pick a suggestion.</p>
            </div>
            {!complete && total > 0 && (
              <div className="chat-progress">
                <span className="chat-progress-label">Step {Math.min(progress + 1, total)} of {total}</span>
                <div
                  className="chat-progress-track"
                  role="progressbar"
                  aria-label="Onboarding progress"
                  aria-valuemin={0}
                  aria-valuemax={total}
                  aria-valuenow={progress}
                >
                  <div className="chat-progress-fill" style={{ width: `${(progress / total) * 100}%` }} />
                </div>
              </div>
            )}
          </header>
          <div className="chat-scroll">
                <div className="chat-fade top" aria-hidden="true" />
                <div
                  className="chat-list"
                  role="log"
                  aria-live="polite"
                  aria-label={`Conversation with ${ASSISTANT}`}
                  ref={chatListRef}
                  onScroll={handleChatScroll}
                >
                  {chatMessages.map((item, index) => {
                    const grouped = chatMessages[index - 1]?.role === item.role;
                    return (
                      <div className={`chat-row ${item.role}${grouped ? " grouped" : ""}`} key={`${item.role}-${index}`}>
                        {item.role === "assistant" &&
                          (grouped
                            ? <span className="chat-avatar-spacer" aria-hidden="true" />
                            : <span className="chat-avatar" aria-hidden="true">X</span>)}
                        <div className="chat-bubble">{item.text}</div>
                      </div>
                    );
                  })}
                  {busy && (
                    <div className={`chat-row assistant${lastRole === "assistant" ? " grouped" : ""}`}>
                      <span className="chat-avatar" aria-hidden="true">X</span>
                      <div className="chat-bubble typing" role="status" aria-label={`${ASSISTANT} is typing`}>
                        <span className="typing-dots" aria-hidden="true"><i /><i /><i /></span>
                      </div>
                    </div>
                  )}
                </div>
            <div className="chat-fade bottom" aria-hidden="true" />
            {!atBottom && (
              <button
                className="jump-latest"
                type="button"
                onClick={() => { setAtBottom(true); scrollToLatest("smooth"); }}
              >
                Jump to latest
              </button>
            )}
          </div>
          {message && <p className="error-text chat-error" role="status">{message}</p>}
          {complete ? (
            <div className="onboarding-complete state-card">
              <strong>You&apos;re all set</strong>
              <p>
                {profile.product_idea
                  ? <>Your profile is saved — Market Intelligence can use <b>{profile.product_idea}</b> now.</>
                  : "Your profile is saved."}
              </p>
              <button className="primary-action" type="button" onClick={() => router.push("/research")}>Open Market Intelligence</button>
            </div>
          ) : (
              <div className="chat-composer">
                {options.length > 0 && !busy && (
                  <div className="chat-suggestions" role="group" aria-label="Suggested answers">
                    {options.map((option) =>
                      multiSelect ? (
                        <button
                          className={selectedChannels.includes(option) ? "chat-suggestion selected" : "chat-suggestion"}
                          type="button"
                          key={option}
                          aria-pressed={selectedChannels.includes(option)}
                          onClick={() => setSelectedChannels((current) => current.includes(option) ? current.filter((item) => item !== option) : [...current, option])}
                        >
                          {option}
                        </button>
                      ) : (
                        <button
                          className="chat-suggestion"
                          type="button"
                          key={option}
                          disabled={busy}
                          // "Other" means "I'll type it", so it hands over to the composer.
                          onClick={() => (option === "Other" ? composerRef.current?.focus() : void submitOnboardingAnswer(option))}
                        >
                          {option}
                        </button>
                      )
                    )}
                    {multiSelect && (
                      <button
                        className="chat-send"
                        type="button"
                        disabled={busy || selectedChannels.length === 0}
                        onClick={() => void submitOnboardingAnswer(selectedChannels.join(", "))}
                      >
                        {busy ? "Saving…" : "Send"}
                      </button>
                    )}
                  </div>
                )}
                {!multiSelect && (
                  <form
                    className="chat-composer-form"
                    onSubmit={(event) => { event.preventDefault(); void submitOnboardingAnswer(chatAnswer); }}
                  >
                    <label htmlFor="onboarding-answer" className="visually-hidden">Your answer</label>
                    <textarea
                      id="onboarding-answer"
                      name="answer"
                      rows={1}
                      ref={composerRef}
                      value={chatAnswer}
                      onChange={(event) => setChatAnswer(event.target.value)}
                      onKeyDown={(event) => {
                        // Enter sends, Shift+Enter is a new line, like every chat app.
                        if (event.key === "Enter" && !event.shiftKey) {
                          event.preventDefault();
                          void submitOnboardingAnswer(chatAnswer);
                        }
                      }}
                      inputMode={currentStep?.field === "investment_budget" ? "numeric" : "text"}
                      enterKeyHint="send"
                      placeholder="Type your message…"
                      aria-label={`Message ${ASSISTANT}`}
                      autoComplete="off"
                      autoFocus
                    />
                    <button
                      className="chat-send"
                      type="submit"
                      disabled={busy || !chatAnswer.trim()}
                      aria-label={`Send message to ${ASSISTANT}`}
                    >
                      {busy ? "Sending…" : "Send"}
                    </button>
                  </form>
                )}
              </div>
          )}
        </div>
      </section>
    );
  }

  if (view === "settings") {
    if (!loaded) {
      return <section className="screen" aria-live="polite"><div className="state-card">Loading profile…</div></section>;
    }
    return (
      <section className="screen" aria-labelledby="profile-settings-title">
        <div className="screen-heading">
          <div>
            <p className="eyebrow">ACCOUNT</p>
            <h1 id="profile-settings-title">Sourcing profile</h1>
            <p className="muted">Saved onboarding details used by Market Intelligence.</p>
          </div>
        </div>
        <form className="onboarding-form" onSubmit={saveProfile}>
          <label htmlFor="profile-business-type">Business type
            <select id="profile-business-type" name="business_type" value={profile.business_type || ""} onChange={(event) => setProfile({ ...profile, business_type: event.target.value })}>
              <option value="">Select</option>
              <option>Retail</option>
              <option>Online store</option>
              <option>Wholesale</option>
              <option>Manufacturing</option>
            </select>
          </label>
          <label htmlFor="profile-location">Location
            <input id="profile-location" name="location" value={profile.location || ""} onChange={(event) => setProfile({ ...profile, location: event.target.value })} />
          </label>
          <label htmlFor="profile-product-idea">Product idea
            <input id="profile-product-idea" name="product_idea" required value={profile.product_idea || ""} onChange={(event) => setProfile({ ...profile, product_idea: event.target.value })} />
          </label>
          <label htmlFor="profile-investment-budget">Investment budget (BDT)
            <input id="profile-investment-budget" name="investment_budget" type="number" min="0" value={profile.investment_budget ?? ""} onChange={(event) => setProfile({ ...profile, investment_budget: event.target.value ? Number(event.target.value) : undefined })} />
          </label>
          <label htmlFor="profile-team-size">Team size
            <input id="profile-team-size" name="team_size" value={profile.team_size || ""} onChange={(event) => setProfile({ ...profile, team_size: event.target.value })} />
          </label>
          <label htmlFor="profile-account-type">Account type
            <select id="profile-account-type" name="account_type" value={profile.account_type || ""} onChange={(event) => setProfile({ ...profile, account_type: event.target.value })}>
              <option value="">Select</option>
              <option>Individual</option>
              <option>Business</option>
            </select>
          </label>
          <label htmlFor="profile-experience">Experience
            <select id="profile-experience" name="experience" value={profile.experience || ""} onChange={(event) => setProfile({ ...profile, experience: event.target.value })}>
              <option value="">Select</option>
              <option>New</option>
              <option>Some experience</option>
              <option>Experienced</option>
            </select>
          </label>
          <fieldset>
            <legend>Main sales channels</legend>
            {["Website", "Facebook", "WhatsApp", "Marketplace"].map((channel) => (
              <label className="check-label" key={channel}>
                <input
                  type="checkbox"
                  name="sales_channels"
                  value={channel}
                  checked={profile.sales_channels.includes(channel)}
                  onChange={() => toggleSalesChannel(channel)}
                />
                {channel}
              </label>
            ))}
          </fieldset>
          <button className="primary-action" type="submit" disabled={busy}>{busy ? "Saving…" : "Save profile"}</button>
        </form>
        {message && <p className="error-text" role="status">{message}</p>}
      </section>
    );
  }

  if (view === "research") {
    return (
      <section className="screen" aria-labelledby="research-title">
        <div className="mi-top">
          <div className="screen-heading mi-screen-heading">
            <div>
              <p className="eyebrow">SOURCING WORKSPACE</p>
              <h1 id="research-title">Market Intelligence</h1>
              <p className="muted">Demand, competition and BDT prices read from free public sources. Every figure shows its source and how much data stands behind it.</p>
            </div>
          </div>
          <form className="mi-research-form" onSubmit={runResearch}>
            <label className="mi-research-field" htmlFor="research-idea">
              <span>Product idea</span>
              <input
                id="research-idea"
                value={keyword}
                onChange={(event) => setKeyword(event.target.value)}
                placeholder="e.g. wireless earbuds"
                autoComplete="off"
              />
            </label>
            <button className="primary-action mi-research-submit" type="submit" disabled={busy || !keyword.trim()}>
              {busy ? "Reading sources…" : "Run research"}
            </button>
          </form>
        </div>
        {message && <p className="error-text" role="status">{message}</p>}
        {!loaded || busy ? (
          <div className="state-card" role="status">
            <strong>{busy ? "Reading Google Trends and Daraz Bangladesh…" : "Loading research…"}</strong>
            <p>{busy ? "A few seconds. Nothing is stored until both sources have answered or failed." : ""}</p>
          </div>
        ) : !snapshot ? (
          <div className="state-card" role="status">
            <strong>No research yet</strong>
            <p>Run research to read live Google Trends interest and current Daraz listings. Anything that cannot be measured stays blank — nothing is estimated.</p>
          </div>
        ) : (
          <div className="mi">
            <div className="mi-meta">
              <strong>{snapshot.keyword}</strong>
              <span>Captured {new Date(snapshot.captured_at).toLocaleString()}</span>
              <span className={`mi-score ${snapshot.quality.label}`} title="Weighted data quality across the three panels">
                {snapshot.quality.score}/100 quality
              </span>
              {snapshot.stale && <span className="mi-pill medium">saved snapshot</span>}
            </div>

            <div className="mi-grid">
              <article className="mi-panel" aria-labelledby="mi-demand">
                <div className="mi-panel-head">
                  <div><p className="eyebrow">DEMAND</p><h2 id="mi-demand">Demand and trends</h2></div>
                  <PanelQuality quality={snapshot.demand.quality} />
                </div>
                {snapshot.demand.available ? (
                  <>
                    <div className="mi-figures">
                      <div>
                        <span className="mi-big">{snapshot.demand.current_index ?? "—"}</span>
                        <span className="muted">Interest index, last 3 months (this idea&apos;s own peak = 100)</span>
                      </div>
                      <div>
                        <span className={`mi-big ${snapshot.demand.direction === "falling" ? "mi-down" : "mi-up"}`}>
                          {snapshot.demand.change_pct === null || snapshot.demand.change_pct === undefined
                            ? "—"
                            : `${snapshot.demand.change_pct > 0 ? "+" : ""}${snapshot.demand.change_pct}%`}
                        </span>
                        <span className="muted">{snapshot.demand.direction} vs the previous quarter</span>
                      </div>
                    </div>
                    {(snapshot.demand.series?.length ?? 0) > 1 && (
                      <DemandChart series={snapshot.demand.series ?? []} keyword={snapshot.keyword} />
                    )}
                    <dl className="mi-facts">
                      <div><dt>Seasonality</dt><dd>{seasonalityLabel(snapshot.demand)}</dd></div>
                      <div><dt>Peak months</dt><dd>{snapshot.demand.peak_months?.join(", ") || "None above average"}</dd></div>
                      <div>
                        <dt>History</dt>
                        <dd>
                          {snapshot.demand.window
                            ? `${snapshot.demand.window.from} – ${snapshot.demand.window.to} · ${snapshot.demand.window.months} months`
                            : "—"}
                        </dd>
                      </div>
                    </dl>
                    {(snapshot.demand.regions?.length ?? 0) > 0 && (
                      <div className="mi-bars">
                        {snapshot.demand.regions?.slice(0, 4).map((region) => (
                          <div className="mi-bar-row" key={region.region}>
                            <span>{region.region}</span>
                            <div className="mi-bar-track">
                              <div className="mi-bar-fill" style={{ width: `${Math.min(100, region.index)}%` }} />
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                    {(snapshot.demand.related_queries?.length ?? 0) > 0 && (
                      <div className="mi-chips">
                        {snapshot.demand.related_queries?.slice(0, 5).map((item) => (
                          <button
                            type="button"
                            className="mi-chip mi-chip-btn"
                            key={item.query}
                            disabled={busy}
                            onClick={() => runResearch(undefined, item.query)}
                            title={`Research "${item.query}"`}
                          >
                            {item.query}
                          </button>
                        ))}
                      </div>
                    )}
                  </>
                ) : (
                  <p className="muted">{snapshot.demand.reason}</p>
                )}
              </article>

              <article className="mi-panel" aria-labelledby="mi-competition">
                <div className="mi-panel-head">
                  <div><p className="eyebrow">COMPETITION</p><h2 id="mi-competition">Who is already selling</h2></div>
                  <PanelQuality quality={snapshot.competition.quality} />
                </div>
                {snapshot.competition.available ? (
                  <>
                    <div className="mi-figures">
                      <div>
                        <span className="mi-big">{snapshot.competition.seller_count ?? "—"}</span>
                        <span className="muted">distinct sellers across {snapshot.competition.listing_count ?? 0} listings</span>
                      </div>
                      <div>
                        <span className="mi-big">{snapshot.competition.established_seller_share_pct ?? "—"}%</span>
                        <span className="muted">sellers with 50+ reviews</span>
                      </div>
                    </div>
                    <dl className="mi-facts">
                      <div><dt>Density</dt><dd>{snapshot.competition.density}</dd></div>
                      <div><dt>Concentration (HHI)</dt><dd>{snapshot.competition.hhi} / 10,000</dd></div>
                      <div><dt>Biggest seller share</dt><dd>{snapshot.competition.top_seller_share_pct ?? "—"}%</dd></div>
                      <div><dt>Median reviews</dt><dd>{snapshot.competition.median_reviews ?? "—"}</dd></div>
                      <div><dt>Median rating</dt><dd>{snapshot.competition.median_rating ?? "—"}</dd></div>
                    </dl>
                  </>
                ) : (
                  <p className="muted">{snapshot.competition.reason}</p>
                )}
              </article>

              <article className="mi-panel" aria-labelledby="mi-prices">
                <div className="mi-panel-head">
                  <div><p className="eyebrow">PRICES</p><h2 id="mi-prices">Local price range</h2></div>
                  <PanelQuality quality={snapshot.prices.quality} />
                </div>
                {snapshot.prices.available ? (
                  <>
                    <div className="mi-figures">
                      <div>
                        <span className="mi-big">{formatBdt(snapshot.prices.median)}</span>
                        <span className="muted">median retail price</span>
                      </div>
                      <div>
                        <span className="mi-big">{snapshot.prices.median_discount_pct ?? "—"}%</span>
                        <span className="muted">median listed discount</span>
                      </div>
                    </div>
                    <dl className="mi-facts">
                      <div><dt>Middle half</dt><dd>{formatBdt(snapshot.prices.p25)} – {formatBdt(snapshot.prices.p75)}</dd></div>
                      <div><dt>Full range</dt><dd>{formatBdt(snapshot.prices.min)} – {formatBdt(snapshot.prices.max)}</dd></div>
                      <div>
                        <dt>Listings used</dt>
                        <dd>
                          {snapshot.prices.sample}
                          {snapshot.prices.outliers_removed ? ` · ${snapshot.prices.outliers_removed} outliers removed` : ""}
                        </dd>
                      </div>
                      <div><dt>Median units sold</dt><dd>{snapshot.prices.median_units_sold ?? "not shown"}</dd></div>
                    </dl>
                    <p className="mi-footnote">{snapshot.prices.basis}</p>
                  </>
                ) : (
                  <p className="muted">{snapshot.prices.reason}</p>
                )}
              </article>
            </div>

            {snapshot.high_demand ? (
              snapshot.high_demand.available && (
                <section className="mi-section" aria-labelledby="mi-high-demand">
                <h2 id="mi-high-demand">High-demand types &amp; product examples</h2>

                {(snapshot.high_demand.segments?.length ?? 0) > 0 && (
                  <div className="mi-segments">
                    {snapshot.high_demand.segments?.map((segment) => (
                      <article className="mi-segment-card" key={segment.label}>
                        <div className="mi-segment-head">
                          <button
                            type="button"
                            className="mi-segment-title"
                            disabled={busy}
                            onClick={() => runResearch(undefined, segment.label)}
                            title={`Run research for "${segment.label}"`}
                          >
                            {segment.label}
                          </button>
                          <span className="mi-pill">
                            {segment.listing_count} {segment.listing_count === 1 ? "listing" : "listings"}
                          </span>
                        </div>
                        <p className="mi-segment-stats">
                          {segment.total_units_sold !== null
                            ? `${segment.total_units_sold.toLocaleString()} sold`
                            : "Sales count not shown"}
                          {segment.total_reviews !== null
                            ? ` · ${segment.total_reviews.toLocaleString()} reviews`
                            : ""}
                          {segment.median_price_bdt !== null
                            ? ` · Median ${formatBdt(segment.median_price_bdt)}`
                            : ""}
                        </p>
                        {segment.examples.length > 0 && (
                          <ul className="mi-segment-examples">
                            {segment.examples.map((ex) => (
                              <li key={ex.listing_id}>
                                {ex.url ? (
                                  <a href={ex.url} target="_blank" rel="noopener noreferrer">
                                    {ex.title}
                                  </a>
                                ) : (
                                  <span>{ex.title}</span>
                                )}
                                <span className="muted">
                                  {formatBdt(ex.price_bdt)}
                                  {ex.units_sold !== null ? ` · ${ex.units_sold.toLocaleString()} sold` : ""}
                                </span>
                              </li>
                            ))}
                          </ul>
                        )}
                      </article>
                    ))}
                  </div>
                )}

                {(snapshot.high_demand.top_listings?.length ?? 0) > 0 && (
                  <div className="mi-examples-wrap">
                    <h3>Top-selling Daraz listings for &ldquo;{snapshot.keyword}&rdquo;</h3>
                    <ul className="mi-examples">
                      {snapshot.high_demand.top_listings?.map((item) => (
                        <li className="mi-example-row" key={item.listing_id}>
                          <div className="mi-example-main">
                            {item.url ? (
                              <a href={item.url} target="_blank" rel="noopener noreferrer">
                                {item.title}
                              </a>
                            ) : (
                              <strong>{item.title}</strong>
                            )}
                            <p className="muted">
                              {item.seller_name || "Daraz seller"}
                              {item.location ? ` · ${item.location}` : ""}
                              {item.rating !== null ? ` · ★ ${item.rating.toFixed(1)}` : ""}
                              {item.reviews !== null ? ` (${item.reviews.toLocaleString()} reviews)` : ""}
                            </p>
                          </div>
                          <div className="mi-example-metrics">
                            <strong>{formatBdt(item.price_bdt)}</strong>
                            <span className="muted">
                              {item.units_sold !== null ? `${item.units_sold.toLocaleString()} sold` : "—"}
                            </span>
                          </div>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </section>
              )
            ) : (
              <section className="mi-section" aria-labelledby="mi-high-demand-stale">
                <div className="mi-example-row">
                  <div className="mi-example-main">
                    <strong id="mi-high-demand-stale">High-demand types &amp; product links</strong>
                    <p className="muted">
                      This is a previously saved snapshot. Run a fresh search to load specific product types and Daraz links.
                    </p>
                  </div>
                  <button
                    type="button"
                    className="primary-action"
                    disabled={busy}
                    onClick={() => runResearch(undefined, snapshot.keyword)}
                  >
                    {busy ? "Loading…" : "Refresh results"}
                  </button>
                </div>
              </section>
            )}

            <section className="mi-section" aria-labelledby="mi-facebook">
              <h2 id="mi-facebook">Facebook &amp; Instagram ad trends (Meta Ad Library)</h2>
              {snapshot.facebook?.available ? (
                <article className="mi-panel">
                  <div className="mi-figures">
                    <div>
                      <span className="mi-big">{snapshot.facebook.active_ads_sampled ?? 0}</span>
                      <span className="muted">active BD ads sampled</span>
                    </div>
                    <div>
                      <span className="mi-big">{snapshot.facebook.advertiser_count ?? 0}</span>
                      <span className="muted">distinct advertisers</span>
                    </div>
                  </div>
                  {snapshot.facebook.platforms && Object.keys(snapshot.facebook.platforms).length > 0 && (
                    <div className="mi-chips">
                      {Object.entries(snapshot.facebook.platforms).map(([platform, count]) => (
                        <span className="mi-chip" key={platform}>{platform}: {count}</span>
                      ))}
                    </div>
                  )}
                  {(snapshot.facebook.top_advertisers?.length ?? 0) > 0 && (
                    <dl className="mi-facts">
                      {snapshot.facebook.top_advertisers?.map((adv) => (
                        <div key={adv.page_name}>
                          <dt>{adv.page_name}</dt>
                          <dd>{adv.ad_count} {adv.ad_count === 1 ? "ad" : "ads"}</dd>
                        </div>
                      ))}
                    </dl>
                  )}
                  {(snapshot.facebook.recent_ads?.length ?? 0) > 0 && (
                    <ul className="mi-examples">
                      {snapshot.facebook.recent_ads?.map((ad) => (
                        <li className="mi-example-row" key={ad.ad_id}>
                          <div className="mi-example-main">
                            {ad.snapshot_url ? (
                              <a href={ad.snapshot_url} target="_blank" rel="noopener noreferrer">
                                {ad.page_name || "Meta advertiser"} — view ad snapshot
                              </a>
                            ) : (
                              <strong>{ad.page_name || "Meta advertiser"}</strong>
                            )}
                            <p className="muted">
                              {ad.platforms.join(", ") || "Meta"}
                              {ad.created_at ? ` · Started ${new Date(ad.created_at).toLocaleDateString()}` : ""}
                            </p>
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                  {snapshot.facebook.ad_library_url && (
                    <p className="mi-footnote">
                      <a href={snapshot.facebook.ad_library_url} target="_blank" rel="noopener noreferrer">
                        Open full Meta Ad Library search for &ldquo;{snapshot.keyword}&rdquo; (BD)
                      </a>
                    </p>
                  )}
                </article>
              ) : (
                <div className="mi-example-row">
                  <div className="mi-example-main">
                    <strong>Meta Ad Library (Bangladesh)</strong>
                    <p className="muted">
                      {snapshot.facebook?.reason ||
                        "Refresh results to check active Facebook & Instagram ads in Bangladesh."}
                    </p>
                  </div>
                  <a
                    className="secondary-action"
                    href={
                      snapshot.facebook?.ad_library_url ||
                      `https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=BD&q=${encodeURIComponent(snapshot.keyword)}`
                    }
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Open Meta Ad Library
                  </a>
                </div>
              )}
            </section>

            <section className="mi-section" aria-labelledby="mi-risks">
              <h2 id="mi-risks">Risks</h2>
              <ul className="mi-risks">
                {snapshot.risks.map((risk) => (
                  <li key={risk.id}>
                    <span className={`mi-pill ${risk.level}`}>{risk.level === "unknown" ? "not assessed" : risk.level}</span>
                    <div>
                      <strong>{risk.label}</strong>
                      <p className="muted">{risk.detail}</p>
                    </div>
                  </li>
                ))}
              </ul>
            </section>

            <section className="mi-section" aria-labelledby="mi-sources">
              <h2 id="mi-sources">Where these numbers came from</h2>
              <ul className="mi-sources">
                {snapshot.sources.map((source) => (
                  <li key={source.id}>
                    <span className={`mi-pill ${source.status === "ok" ? "low" : source.status === "unconfigured" || source.status === "external" ? "unknown" : "high"}`}>{source.status}</span>
                    <div>
                      <a href={source.url} target="_blank" rel="noreferrer">{source.label}</a>
                      <p className="muted">{source.detail}</p>
                    </div>
                  </li>
                ))}
              </ul>
              <p className="mi-footnote">{snapshot.method}</p>
            </section>

            <div className="dashboard-actions">
              <button className="primary-action" type="button" onClick={() => router.push("/research/products")}>
                Continue to Products
              </button>
              <button className="secondary-action" type="button" onClick={() => void runResearch()} disabled={busy}>
                Run again
              </button>
            </div>
          </div>
        )}
        <SupplierQuoteUpload defaultKeyword={keyword.trim() || profile.product_idea || ""} />
      </section>
    );
  }

  if (view === "products") {
    const searchTarget = keyword.trim() || profile.product_idea || "products";
    const prices = cart.map((c) => c.unit_price).filter((p): p is number => p !== null && p > 0);
    const minPrice = prices.length > 0 ? Math.min(...prices) : null;
    const maxPrice = prices.length > 0 ? Math.max(...prices) : null;
    const spread = minPrice !== null && maxPrice !== null ? maxPrice - minPrice : null;

    const parsedPrice = parseFloat(importPrice);
    const estBdt = !isNaN(parsedPrice) && parsedPrice > 0
      ? Math.round(parsedPrice * (EXCHANGE_RATES[importCurrency] ?? 1))
      : null;

    return (
      <section className="screen sourcing-hub" aria-labelledby="products-title">
        <div className="screen-heading">
          <div>
            <p className="eyebrow">SOURCING WORKSPACE</p>
            <h1 id="products-title">Product Search & Sourcing Hub</h1>
          </div>
          <div className="topbar-actions">
            <button
              className="secondary-action"
              type="button"
              onClick={() => router.push("/cart")}
            >
              View Cart ({cart.length}) →
            </button>
          </div>
        </div>

        <p className="hub-intro">
          Search wholesale supplier marketplaces directly across China and Bangladesh, compare landed pricing in BDT, and shortlist candidates into your sourcing cart.
        </p>

        {/* Search Bar / Tracker */}
        <search>
          <form className="research-form" role="search" onSubmit={trackProduct}>
            <label htmlFor="product-keyword">
              Sourcing keyword
              <input
                id="product-keyword"
                required
                value={keyword}
                placeholder="e.g. wireless earbuds, smart watch..."
                onChange={(event) => setKeyword(event.target.value)}
              />
            </label>
            <div style={{ display: "flex", gap: "10px", alignItems: "center" }}>
              <button className="primary-action" type="submit" disabled={busy}>
                {busy ? "Saving…" : "Track keyword"}
              </button>
              {message && <span className="cg-success" role="status">{message}</span>}
            </div>
          </form>
        </search>

        {/* Section 1: Multi-Marketplace Search Hub (Option 1) */}
        <section className="marketplace-section" aria-labelledby="target-marketplaces-title">
          <div className="marketplace-section-head">
            <div>
              <h2 id="target-marketplaces-title">
                1. Target Marketplaces {keyword.trim() && <span>· Searching &ldquo;{keyword.trim()}&rdquo;</span>}
              </h2>
              <p className="muted">Direct deep-linking into your 6 verified supplier and procurement portals.</p>
            </div>
            <button
              className="primary-action"
              type="button"
              onClick={launchAllMarketplaces}
              title="Open searches on all 6 platforms in separate tabs"
            >
              Open All 6 Portals ↗
            </button>
          </div>

          <div className="marketplace-grid">
            {TARGET_MARKETPLACES.map((m) => (
              <article className="marketplace-card" key={m.id}>
                <div className="marketplace-card-head">
                  <div className="marketplace-title-row">
                    <h3>{m.name}</h3>
                    <span className="marketplace-badge">{m.role}</span>
                  </div>
                  <span className="chip" style={{ justifySelf: "start" }}>{m.badge}</span>
                  <p className="marketplace-desc">{m.description}</p>
                  <p className="marketplace-note">{m.note}</p>
                </div>
                <div className="marketplace-actions">
                  <a
                    className="primary-action"
                    href={m.getSearchUrl(searchTarget)}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Search on {m.name} ↗
                  </a>
                  <a
                    className="secondary-action"
                    href={m.portalUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    Portal ↗
                  </a>
                </div>
              </article>
            ))}
          </div>
        </section>

        {/* Section 2: Listing Importer to Cart (Option 2) */}
        <section className="importer-section" aria-labelledby="importer-title">
          <div>
            <h2 id="importer-title">2. Import Supplier Listing to Cart</h2>
            <p className="muted">Found a product? Paste the details here to convert prices to BDT and compare landed costs.</p>
          </div>

          {importFeedback && (
            <div
              className={importFeedback.type === "success" ? "cg-success" : "error-text"}
              role="status"
              aria-live="polite"
            >
              {importFeedback.text}
            </div>
          )}

          <form onSubmit={handleImportListing} aria-labelledby="importer-title">
            <fieldset className="importer-fieldset">
              <legend>Listing Details</legend>
              <div className="importer-grid">
                <div className="importer-field">
                  <label htmlFor="import-marketplace">Marketplace <span aria-hidden="true">*</span></label>
                  <select
                    id="import-marketplace"
                    name="marketplace"
                    value={importMarketplace}
                    onChange={(e) => setImportMarketplace(e.target.value)}
                  >
                    <option value="Alibaba">Alibaba</option>
                    <option value="DHgate">DHgate</option>
                    <option value="1688">1688 (Alibaba Domestic)</option>
                    <option value="Pinduoduo">Pinduoduo (Mobile)</option>
                    <option value="Goofish">Goofish (Xianyu)</option>
                    <option value="SkyBuyBD">SkyBuyBD</option>
                    <option value="Other">Other Supplier</option>
                  </select>
                </div>

                <div className="importer-field">
                  <label htmlFor="import-url">Listing URL or ID</label>
                  <input
                    id="import-url"
                    name="listing_url"
                    type="text"
                    value={importListingUrl}
                    placeholder="https://... or item ID"
                    autoCorrect="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    aria-describedby={importResolveStatus ? "import-url-status" : undefined}
                    onChange={(e) => setImportListingUrl(e.target.value)}
                    onBlur={(e) => {
                      const trimmed = e.target.value.trim();
                      if (trimmed) void resolveListingDetails(trimmed, importMarketplace);
                    }}
                  />
                  {importResolveStatus && (
                    <span id="import-url-status" role="status" aria-live="polite">
                      {isResolvingListing ? "Looking up listing details…" : importResolveStatus}
                    </span>
                  )}
                </div>

                <div className="importer-field importer-full">
                  <label htmlFor="import-title">Product Title <span aria-hidden="true">*</span></label>
                  <input
                    id="import-title"
                    name="title"
                    type="text"
                    required
                    value={importTitle}
                    placeholder="e.g. Wireless Noise-Cancelling Earbuds (White)"
                    onChange={(e) => {
                      editedFieldsRef.current.title = e.target.value.trim().length > 0;
                      setImportTitle(e.target.value);
                    }}
                  />
                </div>

                <div className="importer-field">
                  <label htmlFor="import-price">Unit Price <span aria-hidden="true">*</span></label>
                  <div className="currency-input-group">
                    <input
                      id="import-price"
                      name="unit_price"
                      type="number"
                      step="0.01"
                      min="0.01"
                      required
                      placeholder="0.00"
                      value={importPrice}
                      onChange={(e) => {
                        editedFieldsRef.current.price = e.target.value.trim().length > 0;
                        setImportPrice(e.target.value);
                      }}
                    />
                    <select
                      id="import-currency"
                      name="currency"
                      value={importCurrency}
                      onChange={(e) => {
                        editedFieldsRef.current.currency = true;
                        setImportCurrency(e.target.value);
                      }}
                      aria-label="Currency"
                    >
                      <option value="USD">USD ($)</option>
                      <option value="CNY">CNY (¥)</option>
                      <option value="BDT">BDT (৳)</option>
                    </select>
                  </div>
                  {estBdt !== null && importCurrency !== "BDT" && (
                    <span className="price-est-hint">
                      ≈ ৳ {estBdt.toLocaleString("en-US")} BDT (at ~{EXCHANGE_RATES[importCurrency]} BDT/{importCurrency})
                    </span>
                  )}
                </div>

                <div className="importer-field">
                  <label htmlFor="import-shipping">Estimated Shipping & Delivery</label>
                  <input
                    id="import-shipping"
                    name="shipping_estimate"
                    type="text"
                    value={importShipping}
                    placeholder="e.g. Air Cargo 7-10 days (৳850/kg) or Sea 30 days"
                    onChange={(e) => {
                      editedFieldsRef.current.shipping = e.target.value.trim().length > 0;
                      setImportShipping(e.target.value);
                    }}
                  />
                </div>
              </div>

              <div style={{ marginTop: "12px" }}>
                <button className="primary-action" type="submit" disabled={isImporting}>
                  {isImporting ? "Adding to Cart…" : "Add to Sourcing Cart"}
                </button>
              </div>
            </fieldset>
          </form>
        </section>

        {/* Section 3: Sourcing Comparison & Shortlist */}
        <section className="comparison-section" aria-labelledby="shortlist-title">
          <div className="comparison-section-head">
            <div>
              <h2 id="shortlist-title">3. Sourcing Comparison & Shortlist ({cart.length})</h2>
              <p className="muted">Compare shortlisted supplier quotes side-by-side in Bangladeshi Taka.</p>
            </div>
            {cart.length > 0 && (
              <button
                className="secondary-action"
                type="button"
                onClick={() => router.push("/cart")}
              >
                Go to Full Cart →
              </button>
            )}
          </div>

          {cart.length === 0 ? (
            <div className="state-card" role="status">
              <strong>No shortlisted listings yet</strong>
              <p>Search any of the 6 marketplaces above, find a supplier listing, and import it to compare prices and shipping.</p>
            </div>
          ) : (
            <>
              <div className="comparison-kpis">
                <div className="comparison-kpi">
                  <span className="muted">Shortlisted</span>
                  <strong>{cart.length} listings</strong>
                </div>
                <div className="comparison-kpi">
                  <span className="muted">Lowest Price</span>
                  <strong className="unit-price-highlight">{formatBdt(minPrice)}</strong>
                </div>
                <div className="comparison-kpi">
                  <span className="muted">Highest Price</span>
                  <strong>{formatBdt(maxPrice)}</strong>
                </div>
                <div className="comparison-kpi">
                  <span className="muted">Price Spread</span>
                  <strong>{spread !== null ? formatBdt(spread) : "—"}</strong>
                </div>
              </div>

              <div className="comparison-table-wrap">
                <table className="comparison-table" aria-label="Shortlisted supplier listings">
                  <thead>
                    <tr>
                      <th scope="col">Marketplace</th>
                      <th scope="col">Product Title</th>
                      <th scope="col">Unit Price (BDT)</th>
                      <th scope="col">Shipping Estimate</th>
                      <th scope="col">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {cart.map((listing) => (
                      <tr key={listing.id}>
                        <td>
                          <span className="marketplace-badge">{listing.marketplace}</span>
                        </td>
                        <td>
                          {listing.listing_id.startsWith("http") ? (
                            <a
                              className="listing-title listing-link"
                              href={listing.listing_id}
                              target="_blank"
                              rel="noopener noreferrer"
                              title={listing.title}
                            >
                              {listing.title} ↗
                            </a>
                          ) : (
                            <span className="listing-title" title={listing.title}>
                              {listing.title}
                            </span>
                          )}
                        </td>
                        <td>
                          <span className="unit-price-highlight">
                            {listing.unit_price === null ? "Price unavailable" : formatBdt(listing.unit_price)}
                          </span>
                        </td>
                        <td>
                          <span className="muted">{listing.shipping_estimate || "Standard"}</span>
                        </td>
                        <td>
                          <button
                            type="button"
                            className="action-delete-btn"
                            disabled={deletingId === listing.listing_id}
                            onClick={() => removeFromCart(listing.listing_id)}
                          >
                            {deletingId === listing.listing_id ? "Removing…" : "Remove"}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      </section>
    );
  }

  return (
    <section className="screen sourcing-hub" aria-labelledby="cart-title">
      <div className="screen-heading">
        <div>
          <p className="eyebrow">SOURCING WORKSPACE</p>
          <h1 id="cart-title">Sourcing Cart ({cart.length})</h1>
        </div>
        <button
          className="primary-action"
          type="button"
          onClick={() => router.push("/research/products")}
        >
          + Search More Products
        </button>
      </div>

      {cart.length === 0 ? (
        <div className="state-card" role="status">
          <strong>No saved listings in cart</strong>
          <p>Your sourcing cart is empty. Use Product Search to explore the 6 target marketplaces and save shortlisted listings.</p>
          <div style={{ marginTop: "16px" }}>
            <button
              className="primary-action"
              type="button"
              onClick={() => router.push("/research/products")}
            >
              Go to Product Search →
            </button>
          </div>
        </div>
      ) : (
        <>
          <div className="comparison-kpis">
            <div className="comparison-kpi">
              <span className="muted">Total Listings</span>
              <strong>{cart.length} items</strong>
            </div>
            <div className="comparison-kpi">
              <span className="muted">Lowest Price</span>
              <strong className="unit-price-highlight">
                {formatBdt(
                  cart
                    .map((c) => c.unit_price)
                    .filter((p): p is number => p !== null && p > 0)
                    .reduce((min, p) => (min === null || p < min ? p : min), null as number | null)
                )}
              </strong>
            </div>
            <div className="comparison-kpi">
              <span className="muted">Average Price</span>
              <strong>
                {formatBdt(
                  (() => {
                    const valid = cart
                      .map((c) => c.unit_price)
                      .filter((p): p is number => p !== null && p > 0);
                    return valid.length > 0 ? Math.round(valid.reduce((a, b) => a + b, 0) / valid.length) : null;
                  })()
                )}
              </strong>
            </div>
            <div className="comparison-kpi">
              <span className="muted">Highest Price</span>
              <strong>
                {formatBdt(
                  cart
                    .map((c) => c.unit_price)
                    .filter((p): p is number => p !== null && p > 0)
                    .reduce((max, p) => (max === null || p > max ? p : max), null as number | null)
                )}
              </strong>
            </div>
          </div>

          <div className="comparison-table-wrap">
            <table className="comparison-table" aria-label="Sourcing cart listings">
              <thead>
                <tr>
                  <th scope="col">Marketplace</th>
                  <th scope="col">Product Title</th>
                  <th scope="col">Unit Landed Price (BDT)</th>
                  <th scope="col">Shipping Estimate</th>
                  <th scope="col">Action</th>
                </tr>
              </thead>
              <tbody>
                {cart.map((listing) => (
                  <tr key={listing.id}>
                    <td>
                      <span className="marketplace-badge">{listing.marketplace}</span>
                    </td>
                    <td>
                      {listing.listing_id.startsWith("http") ? (
                        <a
                          className="listing-title listing-link"
                          href={listing.listing_id}
                          target="_blank"
                          rel="noopener noreferrer"
                          title={listing.title}
                        >
                          {listing.title} ↗
                        </a>
                      ) : (
                        <span className="listing-title" title={listing.title}>
                          {listing.title}
                        </span>
                      )}
                    </td>
                    <td>
                      <span className="unit-price-highlight">
                        {listing.unit_price === null ? "Price unavailable" : formatBdt(listing.unit_price)}
                      </span>
                    </td>
                    <td>
                      <span className="muted">{listing.shipping_estimate || "Standard"}</span>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="action-delete-btn"
                        disabled={deletingId === listing.listing_id}
                        onClick={() => removeFromCart(listing.listing_id)}
                      >
                        {deletingId === listing.listing_id ? "Removing…" : "Remove"}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {message && <p className="error-text" role="alert">{message}</p>}
    </section>
  );
}

function formatBdt(value?: number | null): string {
  if (value === null || value === undefined) return "—";
  return `৳ ${Math.round(value).toLocaleString("en-US")}`;
}

function seasonalityLabel(demand: MarketSnapshot["demand"]): string {
  if (!demand.seasonality) return "Not measured";
  const { label, ratio } = demand.seasonality;
  return ratio ? `${label} · peak ${ratio.toFixed(2)}× the average month` : label;
}

function PanelQuality({ quality }: { quality: Quality }) {
  return (
    <span className={`mi-score ${quality.label}`} title={quality.reasons?.join(" ") ?? `Data quality ${quality.score}/100`}>
      {quality.score}/100
    </span>
  );
}
