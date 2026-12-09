import { notFound } from "next/navigation";
import { AuthForm } from "../../components/AuthForm";
import { Chat } from "../../components/Chat";
import { CustomerHistory } from "../../components/CustomerHistory";
import { Screen } from "../../components/Screen";
import { SignupForm } from "../../components/SignupForm";
import { Tour } from "../../components/Tour";
import { Dashboard } from "../../components/Dashboard";
import { SourcingWorkspace } from "../../components/SourcingWorkspace";
import { BatchPreview } from "../../components/BatchPreview";
import { CreatorAdsWorkspace } from "../../components/CreatorAdsWorkspace";
import { GenomeOverview } from "../../components/GenomeOverview";
import { MetaBusinessSuite } from "../../components/MetaBusinessSuite";
import { AdminSettings } from "../../components/AdminSettings";
import { MessagesInbox } from "../../components/MessagesInbox";
import { Notifications } from "../../components/Notifications";
import { RepeatBuyers } from "../../components/RepeatBuyers";
import { RestockEvents } from "../../components/RestockEvents";
import { RestoreProduct } from "../../components/RestoreProduct";
import { ReviewsWorkspace } from "../../components/ReviewsWorkspace";

const screens: Record<string, { title: string; endpoint?: string; blocked?: boolean }> = {
  login: { title: "Sign in" },
  signup: { title: "Sign up" },
  "auth/login": { title: "Sign in" },
  "auth/signup": { title: "Sign up" },
  dashboard: { title: "Dashboard", endpoint: "/api/v1/notifications?limit=1", },
  onboarding: { title: "Onboarding" },
  "en/onboarding": { title: "Onboarding" },
  research: { title: "Market Intelligence" },
  "en/research": { title: "Market Intelligence" },
  "research/products": { title: "Product Search" },
  "en/research/products": { title: "Product Search" },
  cart: { title: "Cart" },
  "en/cart": { title: "Cart" },
  "en/dashboard": { title: "Dashboard" },
  "customer-genome/history": { title: "Customer history" },
  "customer-genome/restore-product": { title: "Restore product" },
  "customer-genome/waiting-lists": { title: "Waiting lists" },
  "customer-genome/restock-events": { title: "Restock events" },
  "customer-genome/batch-preview": { title: "Batch preview" },
  "customer-genome/repeat-buyers": { title: "Repeat buyers" },
  "customer-genome/product-interests": { title: "Restore product" },
  "creator-commerce/reviews": {
    title: "Reviews",
    endpoint: "/api/v1/creator-commerce/reviews/library",
  },
  "creator-commerce/reviews/detail": {
    title: "Review detail",
    endpoint: "/api/v1/creator-commerce/reviews/library",
  },
  "creator-commerce/reviews/settings": {
    title: "Review settings",
    endpoint: "/api/v1/creator-commerce/reviews/settings",
  },
  "creator-commerce/reviews/export": {
    title: "Review export",
    endpoint: "/api/v1/creator-commerce/reviews/export",
  },
  "creator-commerce/reviews/cards": {
    title: "Marketing cards",
    endpoint: "/api/v1/creator-commerce/reviews/library",
  },
  "creator-commerce/ads": { title: "Ads intelligence" },
  "creator-commerce/ads/insights": { title: "Ads insights" },
  "creator-commerce/ads/own": { title: "My ads performance" },
  "creator-commerce/ads/performance": { title: "My ads performance" },
  "creator-commerce/collaborations": { title: "Collaboration finder" },
  "creator-commerce/influencers": { title: "Influencer suggestions" },
  "creator-commerce/collaborations/influencers": { title: "Influencer suggestions" },
  "agent-workspace": {
    title: "Agent workspace",
    endpoint: "/api/v1/agent-workspace/faqs",
  },
  "agent-workspace/faqs": {
    title: "FAQ management",
    endpoint: "/api/v1/agent-workspace/faqs",
  },
  "agent-workspace/tours": {
    title: "Tour management",
    endpoint: "/api/v1/agent-workspace/tours/steps",
  },
  "workspace/chat": { title: "Chat" },
  "workspace/faqs": { title: "FAQ management", endpoint: "/api/v1/agent-workspace/faqs" },
  "workspace/tour": { title: "Tour management", endpoint: "/api/v1/agent-workspace/tours/steps" },
  "notifications": {
    title: "Notifications",
    endpoint: "/api/v1/notifications",
  },
  messages: { title: "Messages" },
  settings: { title: "Settings" },
  "settings/integrations": { title: "Meta Business Suite" },
  "settings/account": { title: "Account settings", endpoint: "/api/v1/auth/me" },
  "settings/profile": { title: "Sourcing profile" },
  chat: { title: "Chat", endpoint: "/api/v1/agent-workspace/faqs" },
  "customer-genome": { title: "Customer genome" },
  "creator-commerce": { title: "Creator commerce", blocked: true },
  tour: { title: "Product tour", endpoint: "/api/v1/agent-workspace/tours/steps" },
};

export default async function RoutedScreen({
  params,
}: {
  params: Promise<{ slug: string[] }>;
}) {
  const { slug } = await params;
  const key = slug.join("/");
  let screen = screens[key];
  if (!screen && key.startsWith("customer-genome/restock-events/") && key.endsWith("/preview")) {
    screen = { title: "Batch preview and confirm" };
  }
  if (!screen && key.startsWith("creator-commerce/reviews/") && key.split("/").length === 3) {
    const reviewId = key.split("/")[2];
    screen = { title: "Review detail", endpoint: `/api/v1/creator-commerce/reviews/${reviewId}` };
  }
  if (!screen) notFound();
  if (key === "login" || key === "auth/login") return <AuthForm />;
  if (key === "signup" || key === "auth/signup") return <SignupForm />;
  if (key === "dashboard") return <Dashboard />;
  if (key === "en/dashboard") return <Dashboard />;
  if (key === "onboarding" || key === "en/onboarding") return <SourcingWorkspace view="onboarding" />;
  if (key === "settings/profile") return <SourcingWorkspace view="settings" />;
  if (key === "research" || key === "en/research") return <SourcingWorkspace view="research" />;
  if (key === "research/products" || key === "en/research/products") return <SourcingWorkspace view="products" />;
  if (key === "cart" || key === "en/cart") return <SourcingWorkspace view="cart" />;
  if (key === "chat" || key === "workspace/chat") return <Chat />;
  if (key === "tour" || key === "workspace/tour") return <Tour />;
  if (key === "customer-genome/history") return <CustomerHistory />;
  if (key === "customer-genome") return <GenomeOverview />;
  if (key === "notifications") return <Notifications />;
  if (key === "messages") return <MessagesInbox />;
  if (key === "settings/integrations") return <MetaBusinessSuite />;
  if (key === "settings") return <AdminSettings />;
  if (key === "creator-commerce/reviews" || key === "creator-commerce/reviews/detail") {
    return <ReviewsWorkspace tab="library" />;
  }
  if (key === "creator-commerce/reviews/cards") return <ReviewsWorkspace tab="cards" />;
  if (key === "creator-commerce/reviews/export") return <ReviewsWorkspace tab="export" />;
  if (key === "creator-commerce/reviews/settings") return <ReviewsWorkspace tab="settings" />;
  if (key === "creator-commerce/ads" || key === "creator-commerce/ads/insights") {
    return <CreatorAdsWorkspace view="intelligence" />;
  }
  if (key === "creator-commerce/ads/own" || key === "creator-commerce/ads/performance") {
    return <CreatorAdsWorkspace view="own" />;
  }
  if (key === "creator-commerce/collaborations") {
    return <CreatorAdsWorkspace view="collaborations" />;
  }
  if (
    key === "creator-commerce/influencers" ||
    key === "creator-commerce/collaborations/influencers"
  ) {
    return <CreatorAdsWorkspace view="influencers" />;
  }
  if (key === "customer-genome/repeat-buyers") return <RepeatBuyers />;
  if (
    key === "customer-genome/product-interests" ||
    key === "customer-genome/restore-product" ||
    key === "customer-genome/waiting-lists"
  ) {
    return <RestoreProduct />;
  }
  if (key === "customer-genome/restock-events" || key === "customer-genome/batch-preview") {
    return <RestockEvents />;
  }
  if (key.startsWith("customer-genome/restock-events/") && key.endsWith("/preview")) {
    return <BatchPreview key={slug[2]} eventId={slug[2]} />;
  }
  return (
    <Screen
      title={screen.title}
      description="Live data from the XenoDesk API."
      endpoint={screen.endpoint}
      blocked={screen.blocked}
      list={Boolean(screen.endpoint)}
    />
  );
}
