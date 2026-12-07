# XenoDesk — Comprehensive Business & Product Report

**Prepared for:** Supervisor Review  
**Date:** December 7, 2026  
**Project Stage:** Full-Stack MVP Live (Early Access / Pre-Revenue)  
**Repository Reference:** `Ui-sdk` (`6593dfd`)

---

## 1. What problem is your business tackling and why is this problem important? *(Max 150 words)*

Small and mid-sized online sellers in Bangladesh operate across fragmented channels—Facebook Pages, Messenger threads, Daraz stores, and manual spreadsheets—without unified customer or market visibility. When a buyer messages asking about a product, staff cannot see if that person is a loyal repeat customer, leading to generic replies and lost sales. When popular items sell out, sellers lose track of which customers wanted which exact size or color, forfeiting high-intent restock revenue. Meanwhile, deciding what to stock next requires hours of manual checking across search trends, marketplace competitors, and supplier screenshots.

This problem is critical because rising digital ad costs make relying solely on new customer acquisition unsustainable. Small online merchants are a vital driver of local employment and entrepreneurship, yet Western SaaS tools are too expensive and poorly suited to Messenger-first commerce. Without affordable retention and sourcing intelligence, promising businesses stagnate or shut down.

*(Word count: 144 words)*

---

## 2. Please describe your overall market and your main customers. *(Max 100 words)*

XenoDesk targets Bangladesh's rapidly growing e-commerce and social-commerce (F-commerce) market—hundreds of thousands of online boutiques, apparel brands, electronics resellers, and home-goods merchants selling through Facebook Messenger, Daraz, Shopify, WooCommerce, and local couriers—with future expansion across South and Southeast Asia.

Our main customers are growth-stage online sellers handling **100 to 5,000+ monthly orders**, operated by business owners supported by 1–10 managers and chat support staff. They face frequent stockouts, high Messenger inquiry volume, and rising ad spend, and need practical retention, restock, and sourcing tools priced for local SMEs.

*(Word count: 88 words)*

---

## 3. Sustainable Development Goals (SDGs) & Impact

XenoDesk directly advances four UN Sustainable Development Goals through practical digital infrastructure for small merchants:

| SDG | Relevant Target | How XenoDesk Tackles It & Expected Impact |
| :--- | :--- | :--- |
| **SDG 8: Decent Work & Economic Growth** | Targets 8.2 & 8.3 (SME productivity & entrepreneurship) | Helps micro and small online businesses increase repeat-purchase revenue, recover lost stockout sales via variant-safe restock alerts, and save hours of manual chat/research work without needing expensive staff overhead. |
| **SDG 9: Industry, Innovation & Infrastructure** | Target 9.3 (Small-enterprise access to digital tools & markets) | Brings enterprise-grade analytics (repeat-buyer graphs, multi-tenant PostgreSQL security, Bangla/English OCR quote verification, and grounded read-only AI) to underserved local merchants excluded from Western USD-priced tools. |
| **SDG 5: Gender Equality** | Target 5.b (Empowering women through enabling technology) | Bangladesh's F-commerce ecosystem includes a large share of women-led home and boutique businesses. Conversational onboarding, Messenger-native workflows, and no-code CSV/Excel imports lower technical barriers for solo and women entrepreneurs. |
| **SDG 12: Responsible Consumption & Production** | Target 12.2 (Efficient resource use & waste reduction) | Local demand validation (Google Trends BD + Daraz price/competition analysis) and variant-level waiting lists help sellers restock exact demanded sizes/colors rather than over-ordering speculative inventory that becomes dead stock. |

---

## 4. How does your solution/business solve this problem?

XenoDesk unifies four core merchant workflows inside one calm, tenant-isolated workspace:

1. **Sourcing Workspace & Market Intelligence ("What should I sell?")**
   - Conversational onboarding captures the seller's profile, budget, and channels one question at a time.
   - Generates live Bangladesh demand trends (5-year Chart.js seasonality & peak months), Daraz competition metrics, outlier-trimmed BDT price bands, risk warnings, and 0–100 data quality scores—plus a grounded AI executive brief.
   - Includes **Supplier Quote OCR** (`ben+eng` Tesseract extraction with `source_line` audit trails and manual fallback) and a **Sourcing Cart** to compare marketplace/supplier listings (Daraz, 1688, Alibaba, AliExpress).

2. **Customer Genome & Restore Product ("Who already buys from me?")**
   - Computes deterministic repeat-buyer metrics, chronological order timelines, and an interactive **D3.js Co-Purchase Network Graph** from CSV order imports (up to 500 orders/file) or live store webhooks.
   - **Restore Product** tracks customer waitlists down to the exact product **variant** (e.g., *Indigo / Size M* vs. *Size L*) and runs a safety-first, 5-step customer restock notification flow:
     1. **Waitlist Capture:** Records each out-of-stock customer request against the exact product variant, requested quantity, and preferred contact channel.
     2. **Stock-Return Detection & Owner Alert:** When inventory transitions from unavailable to available, XenoDesk logs a restock event and notifies the **business owner first**—nothing is ever sent to customers automatically.
     3. **Consent & Low-Stock Preview:** Before sending, XenoDesk filters recipients by per-channel messaging permissions and sticky opt-out status, shows who will be notified alongside explicit skip reasons for opted-out/ineligible contacts, and warns the owner if returned stock is lower than waitlist demand.
     4. **Non-Reservation Templates:** Uses owner-managed, versioned message templates that strictly forbid promising reserved stock so customers are never misled about availability.
     5. **Owner-Confirmed Idempotent Dispatch:** Only the Owner can press confirm once to queue a restock batch (protected by an idempotency key to prevent duplicate sends). The background worker re-verifies that stock is still above zero at send time and dispatches the notification through the configured outbound channel adapter (e.g., email/messaging).

3. **Messenger-First Customer Inbox & Consent-Aware Creator Commerce ("What do I say to them?")**
   - A dedicated 3-pane Facebook Messenger-style `/messages` inbox supports image, audio, and video attachments via Meta Business Suite webhooks, automatically surfacing verified returning-buyer context (linked strictly by phone, email, or verified platform ID—never guessed by display name).
   - Separates customer chats strictly from operational/management notifications.
   - Captures verbatim post-delivery customer reviews with explicit publishing consent (named, anonymous, or instantly revocable) for ethical marketing cards.

4. **Read-Only Agent Workspace ("Help me without losing control")**
   - Routes questions through zero-cost FAQs → deterministic database lookups → opt-in read-only MCP servers (7 built) → local-first grounded RAG (`Ollama`).
   - Masks Bangla/English PII before LLM prompts, isolates untrusted text, enforces strict source citations, and blocks all autonomous writes or unapproved customer messaging.

---

## 5. Competitors & Why They Compete

| Competitor Category | Key Players | Why They Compete | Where They Fall Short for Our Market |
| :--- | :--- | :--- | :--- |
| **Global E-Commerce & Retention Suites** | Shopify + Klaviyo, HubSpot, Zoho CRM | Offer mature CRM, email/SMS automation, and analytics. | Priced in USD ($30–$300+/mo), built around clean western storefronts, weak support for messy Messenger-first F-commerce, no local Daraz/BDT market intelligence. |
| **Chat & F-Commerce Automation Bots** | ManyChat, Chatfuel, Kommo, local BD F-commerce order bots | Target Facebook Messenger and WhatsApp sellers for chat replies and basic order logging. | Focus on scripted auto-replies rather than authoritative repeat-buyer analytics, co-purchase graphs, or variant-safe owner-approved restock workflows; risky automated messaging can spam buyers. |
| **Product Research & Sourcing Tools** | Jungle Scout, Helium 10, manual spreadsheets | Help merchants research product demand and competitor pricing. | Built for Amazon US/EU—not Bangladesh Google Trends, Daraz BDT price bands, or Bengali/English supplier quote screenshots. |
| **Status Quo (Manual Ops)** | Excel/Google Sheets, WhatsApp/Messenger native inbox, paper ledgers | Free and familiar to solo sellers. | Breaks down past ~100 orders/month; zero returning-buyer visibility inside chat, forgotten waitlists, and hours wasted compiling market data manually. |

---

## 6. Unique Selling Proposition (USP) & Competitive Advantage

- **Built for Emerging-Market Social Commerce Reality:** Designed specifically for Bangladesh's fragmented stack (Facebook Messenger + Daraz + CSV/Excel + BDT + Bengali/English OCR and PII masking), not retrofitted from US Shopify assumptions.
- **"No Fabricated Data" Engineering Guarantee:** Every metric is deterministically computed from real records or explicitly flagged as `available: false`—never guessed by an LLM. Unknown Messenger senders show zero financial figures until staff verify and link them.
- **Consent-First, Human-in-the-Loop Safety:** Unlike aggressive chat-spam bots, XenoDesk's AI is strictly read-only, restock batches require explicit owner confirmation with idempotency protection, and review exports honor instant customer consent revocation.
- **Strong Technical Moat & Low AI Unit Cost:** Multi-tenant PostgreSQL Row-Level Security (`xenovarients_app`), 7 read-only MCP servers, a 50-case offline AI guardrail eval suite, and a zero-cost FAQ + local-first LLM (`Ollama`) routing architecture keep operating costs low enough for SME pricing.
- **Unified Lifecycle (Sourcing → Retention → Proof):** Eliminates paying for 3–4 disconnected tools by linking market research, repeat-buyer history, Messenger support, and consent-gated reviews in one workspace.

---

## 7. Market Traction

*Honest Current Status (aligned with internal documentation): **Pre-Revenue / Early Access MVP**.*

| Segment | Current Active / Paying Count | % Share | Notes / Pipeline Status |
| :--- | :---: | :---: | :--- |
| **Businesses (Online SMEs / F-Commerce)** | 0 paying *(Pilot cohort: 5–10 founding sellers targeted)* | 0% | Ready for design-partner onboarding via CSV/Excel templates (`marketplace_data/`) and live Meta Messenger integration. |
| **Government** | 0 | 0% | Not a primary target segment in Phase 1. |
| **NGOs** | 0 | 0% | Potential future partnership channel for women-entrepreneur digital literacy programs (SDG 5/8). |
| **Individuals / Solo Sellers** | 0 paying *(Early Access open)* | 0% | Free Early Access workspace live at landing page `/signup`. |
| **Others** | 0 | 0% | — |

**Verified Product & Engineering Traction (Nov 17 – Dec 5, 2026):**
- **49 commits** shipped across full-stack backend, AI guardrails, Meta webhooks, and Next.js 16 frontend.
- **90 REST API endpoints** (20 routers) + **7 read-only MCP servers** + **15 PostgreSQL RLS migrations**.
- **359 automated tests** across 55 test suites + **50-case offline AI guardrail evaluation harness**.
- **37 frontend UI components** live (including dark mode, collapsible sidebar, `/messages` inbox, D3 co-purchase graph, Chart.js trends, visual Meta setup) + **5 formatted Excel merchant data templates** (`12` sheets).

---

## 8. Unit Selling Price (Product & Service)

### Current Beta Status (Live on Landing Page)
- **Early Access Workspace:** **Free during beta** (full Customer Genome, CSV order import, variant-safe waitlists, consent-first reviews, read-only AI assistant).
- **Multi-Channel Team (Concierge Setup):** **Custom / Contact Us** during beta.

### Proposed Post-Beta Unit Pricing *(Illustrative — Founder to confirm final pricing)*

| Offering | Type | Target Customer | Proposed Unit Price (BDT) | Approx. USD | What's Included |
| :--- | :--- | :--- | :---: | :---: | :--- |
| **Starter Plan** | SaaS Product (Monthly) | Solo / micro F-commerce sellers (up to 500 orders/mo) | **BDT 1,500 / month** | ~$12.50 / mo | 1 user, Market Intelligence, CSV imports, Repeat Buyers, Restore Product waitlists, basic AI queries. |
| **Growth Plan** | SaaS Product (Monthly) | Growing online brands (up to 3,000 orders/mo) | **BDT 4,500 / month** | ~$37.50 / mo | Up to 5 seats (Owner/Admin/Staff), live `/messages` Messenger inbox, Meta integration, Quote OCR, Review cards, higher AI quota. |
| **Pro / Multi-Channel Team** | SaaS Product (Monthly) | Established multi-store sellers (unlimited/high volume) | **BDT 12,000 / month** | ~$100 / mo | Up to 15 seats, live Shopify/WooCommerce/Daraz connectors, WhatsApp Business delivery, Creator/Ads analytics, priority SLA. |
| **Guided Onboarding & Data Migration** | One-Time Service | Teams migrating messy sheets & Meta webhooks | **BDT 5,000 – 15,000** *(one-time)* | ~$42 – $125 | Historical Excel/CSV cleanup, Meta Business Suite webhook verification, catalog variant setup & staff training. |

---

## 9. What do you plan to achieve in the next 3 years and how?

| Year | Primary Goals | How We Will Achieve It |
| :--- | :--- | :--- |
| **Year 1 (2027) — Product-Market Fit & Local Connectors** | • Onboard 5–10 design-partner pilots (Q1) → **350 paying Bangladesh SMEs** by Year 1 end.<br>• Validate measurable repeat-purchase lift & restock recovery revenue.<br>• Achieve >85% monthly merchant retention. | • Ship live Shopify, WooCommerce, and Daraz Seller API adapters (replacing `StubSource`).<br>• Run high-touch Dhaka/Chattogram merchant onboarding using `marketplace_data/` Excel templates.<br>• Launch commercial billing tiers & referral incentives among seller communities. |
| **Year 2 (2028) — Scale & Omnichannel Messaging** | • Grow to **1,500+ paying merchants** across Bangladesh.<br>• Launch WhatsApp Business API & Instagram DM alongside Messenger.<br>• Transition market research to licensed commercial data feeds. | • Build partner channel with local courier platforms, digital agencies, and e-commerce training communities.<br>• Release full Creator Commerce suite (approved Meta Marketing API insights + creator collaboration workflows).<br>• Expand local sales & customer success team. |
| **Year 3 (2029) — Regional Expansion & Profitability** | • Scale to **4,000–5,000+ paying merchants** across Bangladesh and initial South/Southeast Asian markets (e.g., Pakistan, Sri Lanka, Nepal, or Indonesia F-commerce hubs).<br>• Achieve sustainable unit economics & Series A readiness. | • Replicate pluggable marketplace/language adapters (`CustomerOrderSource`, localized OCR/PII redaction).<br>• Introduce supplier-network marketplace & premium analytics add-ons.<br>• Strengthen enterprise reliability, SOC-aligned security posture, and multi-region cloud hosting. |

---

## 10. Challenges Faced / Facing & Solutions

| Challenge | Status | Solution & How It Was/Is Being Addressed |
| :--- | :---: | :--- |
| **Multi-tenant data security & cross-business leakage risk** | **Solved** | Enforced JWT-derived `business_id` across all 90 API routes plus PostgreSQL Row-Level Security under a restricted non-owner database role (`xenovarients_app`), verified by automated security/RLS tests. |
| **AI hallucinations & customer PII exposure (Bangla + English)** | **Solved** | Built deterministic analytics first (`available: false` when data is missing), Bangla/English PII redaction (`sanitize_for_llm`), delimiter isolation, strict `GroundedAnswer` citation validation, and a 50-case offline eval harness. |
| **Unreliable customer matching on Facebook Messenger** | **Solved** | Replaced fuzzy name matching with deterministic phone/email/verified-PSID links; unresolved chats hide financial history and route cleanly to a manual staff-linking queue (`identity_conflicts`). |
| **Unstructured supplier quotes in Bengali/English screenshots** | **Solved** | Implemented `ben+eng` Tesseract OCR extraction bound to `source_line` references with bounded timeouts/limits and graceful manual edit/confirm fallback when OCR is unavailable. |
| **Messy, fragmented seller order sources (no unified API)** | **Partially Solved / In Progress** | Built UTF-8 CSV order importer (up to 500 orders/file), signed order webhook, and `marketplace_data/` Excel templates. Next step: plug live Shopify/WooCommerce/Daraz adapters into the existing `CustomerOrderSource` interface (`OD-01`). |
| **Unofficial Google Trends & Daraz endpoints rate-limiting at scale** | **Mitigated / Planned** | Added 12-hour tenant snapshot caching, retry handling, and explicit unavailability flags. Commercial scale requires swapping licensed data vendors behind `trends.py` and `daraz.py` (pluggable by design). |
| **Meta API review & outbound messaging compliance** | **In Progress** | Built self-serve Meta Business Suite visual credential guides, webhook verification, and consent/opt-out gates (`RP-08`). Next step: complete Meta App Review for production merchant pages and WhatsApp Business API. |

---

## 11. Revenue Model — Historical & 3-Year Prediction

### Revenue Streams
1. **Recurring B2B SaaS Subscriptions (Primary — ~85–90% of revenue):** Monthly/annual tiered plans (Starter, Growth, Pro) billed in BDT/USD.
2. **Guided Onboarding & Integration Setup Fees (~10% of revenue):** One-time migration, Meta webhook setup, and catalog/history cleanup for larger teams.
3. **Usage Add-Ons (Year 2–3 — ~5% of revenue):** Extra AI/OCR packs, high-volume WhatsApp/SMS message pass-through margins, and premium commercial market reports.

### Historical Revenue
- **FY 2026 (Nov – Dec 2026, MVP Development Phase):** **BDT 0 / USD 0** *(Pre-revenue; engineering & early access preparation phase).*

### 3-Year Revenue Projection *(Illustrative Model — Founder to adjust assumptions)*

*Assumptions: Exchange rate ~120 BDT/USD; blended monthly ARPU growing from BDT 2,800 (~$23) in Year 1 to BDT 3,800 (~$32) in Year 3 as merchants upgrade to Growth/Pro plans; average active paying merchants ≈ 55–65% of year-end base.*

| Metric | Historical (2026) | Year 1 (2027) | Year 2 (2028) | Year 3 (2029) |
| :--- | :---: | :---: | :---: | :---: |
| **Year-End Paying Merchants** | 0 | 350 | 1,500 | 4,500 |
| **Avg. Active Paying Merchants** | 0 | 160 | 850 | 2,850 |
| **Blended Monthly ARPU (BDT / USD)** | 0 | BDT 2,800 ($23) | BDT 3,300 ($28) | BDT 3,800 ($32) |
| **Annual SaaS Revenue (BDT)** | BDT 0 | BDT 5.38M | BDT 33.66M | BDT 129.96M |
| **Onboarding & Add-On Revenue (BDT)** | BDT 0 | BDT 0.60M | BDT 3.30M | BDT 11.00M |
| **Total Annual Revenue (BDT)** | **BDT 0** | **BDT 5.98M** | **BDT 36.96M** | **BDT 140.96M** |
| **Total Annual Revenue (Approx. USD)** | **$0** | **~$49.8K** | **~$308K** | **~$1.17M** |
| **Year-End Exit ARR (Approx. USD)** | **$0** | **~$98K** | **~$495K** | **~$1.71M** |

---

## 12. Team Details

*Populated from verified repository contributors; please fill in bracketed `[...]` personal experience, exact titles, and any additional non-engineering co-founders/advisors before submitting.*

| Name | Designation | Experience | Core Responsibilities |
| :--- | :--- | :--- | :--- |
| **MD Habibullah Mahmud** | Co-Founder / Lead Engineer *(confirm exact title)* | `[Add years & background, e.g., Full-Stack & AI Systems]` | End-to-end platform architecture, FastAPI backend, PostgreSQL RLS multi-tenancy, Next.js 16 frontend, Meta Messenger integration, AI guardrails/MCP, DevOps & CI/CD. |
| **MD. Minhajul Islam Rifat** | Product / Engineering Contributor *(confirm exact title)* | `[Add years & background]` | Customer Genome analysis & domain specs (Repeat Buyers, Restore Product, Restock Events), data validation, product workflow documentation. |
| **Sadik Ahmed Talukdar** | Research, Design & Creative Head; Communication Lead | `[Add years & background]` | Market/user research, UI/UX & creative direction, brand identity, and external/merchant communication lead. |
| **Protiva Datta** | Support Research & Resource Management | `[Add years & background]` | Supporting research initiatives, operational resource planning, and coordination across product & merchant discovery. |
| **Marjana Sultana Aurthee** | ML & Reinforcement Learning | `[Add years & background]` | Machine learning & reinforcement learning models, demand/retention intelligence, and AI evaluation workflows. |
| **MD JOBAYER ARAFAT** | System Design & AI Automation | `[Add years & background]` | System architecture design, AI workflow automation, and reliable agent/service orchestration. |
| `[Add Advisor / Mentor Name — if any]` | `[e.g., E-Commerce / Technical Advisor]` | `[Add background]` | Strategic guidance on Bangladesh e-commerce distribution, compliance, and fundraising. |

---

## 13. CAP Table *(Template — Founder to confirm exact ownership before submission)*

> **Note:** Exact share counts and ownership percentages are not stored in the code repository. Complete the bracketed figures below to match your incorporation/founder agreement before submitting to your supervisor.

| Shareholder / Pool | Role / Category | Share Class | Shares Issued | Ownership (%) | Vesting / Notes |
| :--- | :--- | :--- | :---: | :---: | :--- |
| **MD Habibullah Mahmud** | Founder | Ordinary / Common | `[e.g., 5,000,000]` | `[e.g., XX%]` | `[e.g., 4-yr vesting, 1-yr cliff]` |
| **MD. Minhajul Islam Rifat** *(if equity holder)* | Co-Founder / Team | Ordinary / Common | `[e.g., X,XXX,XXX]` | `[e.g., XX%]` | `[e.g., 4-yr vesting, 1-yr cliff]` |
| `[Additional Co-Founder(s)]` | Co-Founder | Ordinary / Common | `[e.g., X,XXX,XXX]` | `[e.g., XX%]` | `[e.g., 4-yr vesting, 1-yr cliff]` |
| **Employee Stock Option Pool (ESOP)** | Unallocated Option Pool | Options | `[e.g., 1,000,000]` | `[e.g., 10–15%]` | Reserved for key engineering, sales & customer success hires. |
| **Pre-Seed / Angel Investors** | External Equity / SAFE | `[Preferred / SAFE]` | `[0 currently]` | `[0% — TBD on round]` | Planned allocation for upcoming pre-seed fundraising round. |
| **Total (Fully Diluted)** | — | — | **`[10,000,000]`** | **`100.0%`** | Pre-institutional financing baseline. |

---

## 14. Plans to Build Team Capacities

1. **Technical & AI Systems Mastery:**
   - Run monthly internal engineering reviews on LLM evaluation benchmarks (expanding the 50-case eval suite to 200+ real Bangla/English merchant edge cases), PostgreSQL performance/RLS security hardening, and Meta/marketplace API integration standards.
   - Cross-train engineers across FastAPI, Next.js 16, and Docker/Prometheus observability to eliminate single-point-of-failure knowledge silos.
2. **Merchant Empathy & Field Immersion:**
   - Mandate direct "shadowing sessions" where engineering and product team members sit with founding F-commerce sellers in Dhaka/Chattogram to observe live Messenger handling, stockout workflows, and order entry pain points.
3. **Commercial, Sales & Customer Success Capability:**
   - Build repeatable onboarding playbooks around `marketplace_data/` Excel templates and guided Meta setup so non-technical Customer Success hires can onboard new merchants in under 30 minutes.
   - Train founders/growth leads on B2B SaaS unit economics (CAC, LTV, churn cohorts, expansion revenue) via startup accelerators/incubators.
4. **Advisory & Governance Network:**
   - Engage domain advisors in Bangladesh e-commerce logistics/payments, Meta Business Partner compliance, and SaaS legal/data privacy to guide scale-up decisions before Year 2 expansion.

---

## 15. What do you plan to achieve with your solution in the next 3 years — How and Why?

- **What:** Establish XenoDesk as the **default customer intelligence and operations workspace for online SMEs in Bangladesh**, expanding into neighboring South/Southeast Asian social-commerce markets—serving **4,500+ paying merchants** and managing millions of repeat-buyer interactions, variant restocks, and verified product sourcing decisions.
- **How:** By executing a disciplined three-phase strategy:
  1. *Prove measurable retention ROI* with founding pilot sellers using Messenger-native returning-buyer recognition and variant-safe restock recovery.
  2. *Eliminate manual friction* through pluggable live connectors (Shopify, WooCommerce, Daraz, WhatsApp Business) and licensed commercial market feeds.
  3. *Compound data network advantages safely* (strictly tenant-isolated per store, while improving Bangla/English commerce models, OCR accuracy, and anonymized market benchmarks).
- **Why:** Small online sellers are the backbone of emerging-market digital commerce, yet they are squeezed between rising ad costs and enterprise tools they cannot afford or trust. By combining **honest deterministic data, consent-first customer relationships, and safe local-first AI**, XenoDesk empowers everyday merchants to keep the customers they worked hard to win—building durable, profitable, and resilient businesses.
