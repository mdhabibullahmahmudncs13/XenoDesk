import { Faq } from "./landing/Faq";
import { Features } from "./landing/Features";
import { FinalCta } from "./landing/FinalCta";
import { Footer } from "./landing/Footer";
import { Hero } from "./landing/Hero";
import { HowItWorks } from "./landing/HowItWorks";
import { Navbar } from "./landing/Navbar";
import { Pricing } from "./landing/Pricing";
import { SafetySection } from "./landing/SafetySection";
import { ScrollReveal } from "./landing/ScrollReveal";
import { TrustStrip } from "./landing/TrustStrip";

export function LandingPage() {
  return (
    <div className="landing-root">
      <ScrollReveal />
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>
      <Navbar />
      <main id="main-content" tabIndex={-1}>
        <Hero />
        <TrustStrip />
        <Features />
        <HowItWorks />
        <SafetySection />
        <Pricing />
        <Faq />
        <FinalCta />
      </main>
      <Footer />
    </div>
  );
}
