# XenoDesk — Comprehensive User-Perspective SQA (UAT) Guide

**Document Type:** End-User Software Quality Assurance & User Acceptance Testing Manual  
**Target Testers:** Product Owners, QA Testers, Teammates, Supervisors, and Pilot Merchant Evaluators  
**Perspective:** Real-world Bangladeshi online SME / F-commerce merchant (**Owner** and **Staff**) using XenoDesk in a browser—with zero developer tools required.

---

## 1. SQA Philosophy & What "Pass" Means for a User

XenoDesk is built for merchants who cannot afford wrong numbers, leaked customer data, or accidental spam blasts. Every test case in this guide evaluates five user-facing quality pillars:

1. **Data Honesty:** When live external data is unavailable or a Messenger sender is unverified, XenoDesk must show an explicit unavailable/unlinked state—never guessed or fabricated numbers.
2. **Human-in-the-Loop Safety:** No customer restock message or marketing review card is ever published or dispatched automatically without explicit owner approval and consent checks.
3. **Variant & Identity Precision:** Stockouts and waitlists must stay separated by exact product variant (e.g., *Color / Size*), and customer identities must never be guessed by display name alone.
4. **Tenant Privacy:** Store A's orders, waitlists, reviews, and chats must be completely invisible to Store B.
5. **Clarity Under Failure:** Invalid uploads, empty forms, or slow/offline external feeds must show plain-language guidance rather than blank screens or raw technical errors.

---

## 2. Test Environment, Accounts & Test Data

### 2.1 Accessing XenoDesk
- **Web App URL:** `http://localhost:3000`
- **Recommended Browsers:** Latest Google Chrome / Chromium or Mozilla Firefox.
- **Viewports to Test:** Desktop (`1280×800`+), Tablet (`768×1024`), and Mobile (`390×844`).

### 2.2 Test Accounts
| Account Type | How to Access | When to Use |
| :--- | :--- | :--- |
| **Fresh Merchant Workspace (Owner)** | Go to `/signup` → **Create a workspace** | Full end-to-end UAT from empty state through imports, restocks, and tenant isolation. |
| **Local Quick-Test Account** | Go to `/login` (on `localhost`, pre-fills `test.user@example.com` / `TestUser123!`) | Quick smoke checks on an existing local workspace. |
| **Second Workspace (Isolation Check)** | Open an Incognito/Private window → `/signup` with a second email & business name | Verifying Store A cannot see or access Store B's data. |

### 2.3 Ready-Made Sample Data
Use the structured workbooks already included in the repository under `marketplace_data/`:
- `marketplace_data/01_customers_and_orders.xlsx` — Customers & historical orders for Customer Genome import.
- `marketplace_data/02_products_inventory_waitlist.xlsx` — Products, variants, stock levels & customer waitlists.
- `marketplace_data/03_messaging_and_reviews.xlsx` — Messenger threads & post-delivery reviews.
- `marketplace_data/04_marketplace_sourcing_and_ads.xlsx` — Supplier sourcing & ad records.

*(Also prepare one intentionally broken CSV—e.g., missing required columns or >500 rows—and one Bangla/English supplier quote image/PDF for negative and OCR testing.)*

---

## 3. Defect Severity Definitions

| Severity | Label | Definition | Release Impact |
| :--- | :---: | :--- | :--- |
| **Blocker** | `P0` | App crashes, login broken, cross-tenant data leak, duplicate/unapproved customer messages sent, or core workflow unusable. | **Stops release** |
| **Major** | `P1` | Feature produces wrong totals, breaks on valid input, skips consent/template rules, or lacks a workaround. | **Must fix before release** |
| **Minor** | `P2` | Confusing wording, minor validation gap, or layout issue with an easy workaround. | **Fix in next patch** |
| **UI Polish** | `P3` | Alignment, spacing, typo, or cosmetic styling inconsistency. | **Backlog** |

---

## 4. Comprehensive Test Suites

---

### Suite 1 — Authentication, Onboarding Shell & Navigation

| ID | Scenario | Preconditions | Step-by-Step User Actions | Expected Result (Pass Criteria) |
| :--- | :--- | :--- | :--- | :--- |
| **1.1** | New workspace signup | Logged out | 1. Open `/signup`.<br>2. Enter name, business name, valid email, and password.<br>3. Submit. | Workspace is created and user lands on `/dashboard` without errors. |
| **1.2** | Invalid login handling | Logged out | 1. Open `/login`.<br>2. Enter wrong password and submit.<br>3. Clear email and blur field. | Displays clear human-readable error messages (no raw JSON/500 error). |
| **1.3** | Session persistence on reload | Logged in | 1. Navigate to `/dashboard`.<br>2. Press `F5` / Refresh. | User remains signed in inside the same business workspace. |
| **1.4** | Empty-state Dashboard honesty | Fresh workspace (no imports) | 1. Inspect KPI cards and "Next Action" links on `/dashboard`. | Shows honest zero/empty states and clickable links to Onboarding, Research, and Repeat Buyers—never fake sample revenue. |
| **1.5** | Sidebar collapse & Tour | Logged in | 1. Toggle sidebar expand/shrink.<br>2. Refresh page.<br>3. Open **Agent Workspace → Tour** (`/tour`). | Sidebar mode persists across reload; `/tour` loads cleanly and explains platform workflows. |
| **1.6** | Protected route guard | Logged out (or after Sign Out) | 1. Manually visit `http://localhost:3000/customer-genome` while logged out. | Redirects cleanly to `/login` without flashing private data. |

---

### Suite 2 — Sourcing Workspace & Market Intelligence ("What should I sell?")

| ID | Scenario | Preconditions | Step-by-Step User Actions | Expected Result (Pass Criteria) |
| :--- | :--- | :--- | :--- | :--- |
| **2.1** | Conversational onboarding | Logged in | 1. Open **Sourcing Workspace → Onboarding** (`/onboarding`).<br>2. Answer prompts one question at a time (product niche, budget in BDT, sales channels).<br>3. Finish onboarding. | Saves seller profile smoothly; Dashboard reflects completed onboarding context. |
| **2.2** | Live market intelligence lookup | Logged in | 1. Open **Market intelligence** (`/research`).<br>2. Search a local product (e.g., *cotton panjabi* or *ceramic mug*). | Shows Bangladesh 5-year seasonality chart, Daraz competition & outlier-trimmed BDT price bands, risk warnings, 0–100 data quality score, and a grounded executive brief. |
| **2.3** | Honest degraded market state | External endpoint slow/unavailable | 1. Trigger a niche search when live external market feeds are blocked/rate-limited. | Shows an explicit `unavailable` / partial-data warning rather than fabricating prices or demand scores. |
| **2.4** | Supplier Quote OCR (`ben+eng`) | Sample quote image/PDF | 1. Open **Product search** (`/research/products`).<br>2. Upload a Bengali/English supplier quote.<br>3. Inspect extracted line items and `source_line` references. | Extracts product lines accurately with `source_line` audit reference; noisy/unreadable lines allow clean manual editing/fallback. |
| **2.5** | Sourcing Cart persistence & comparison | Logged in | 1. Add 2+ listings (e.g., Daraz + supplier/1688) to **Cart** (`/cart`).<br>2. Refresh the page.<br>3. Compare unit prices and remove one item. | Cart items persist across refresh; comparison calculations and item removal update immediately. |

---

### Suite 3 — Customer Genome ("Who already buys from me?")

| ID | Scenario | Preconditions | Step-by-Step User Actions | Expected Result (Pass Criteria) |
| :--- | :--- | :--- | :--- | :--- |
| **3.1** | Valid CSV/Excel order import | Sample orders file (`<= 500` rows) | 1. Open **Customer Genome → Overview & graph** (`/customer-genome`).<br>2. Upload `01_customers_and_orders.xlsx` (or valid CSV).<br>3. Wait for processing summary. | Import succeeds, displaying exact count of imported customers/orders with zero silent drops. |
| **3.2** | Oversized / malformed file rejection | Broken CSV or `> 500` row CSV | 1. Upload a CSV with missing columns or >500 order rows. | Rejects cleanly with a clear user-facing error explaining the row limit or missing columns. |
| **3.3** | D3 Co-Purchase Network Graph | Imported multi-item orders | 1. On `/customer-genome`, inspect the Co-Purchase Graph.<br>2. Hover/click product nodes and drag/zoom. | Graph renders connected product nodes smoothly without freezing or overlapping labels unreadable. |
| **3.4** | Repeat Buyers accuracy | Imported orders with repeat customers | 1. Open **Repeat buyers** (`/customer-genome/repeat-buyers`).<br>2. Cross-check 2 customers' order counts and total BDT spend against your source spreadsheet. | Repeat-buyer counts and spend totals match the spreadsheet deterministically. |
| **3.5** | Customer Order Timeline | Repeat buyer exists | 1. Click a customer from **Repeat buyers** to open `/customer-genome/history`. | Shows chronological order timeline, purchased items, and direct link to their product interests. |

---

### Suite 4 — Restore Product & Restock Notifications (Safety-Critical Flow)

| ID | Scenario | Preconditions | Step-by-Step User Actions | Expected Result (Pass Criteria) |
| :--- | :--- | :--- | :--- | :--- |
| **4.1** | Variant-level waitlist capture | Product with 2+ variants (e.g., *Indigo / M*, *Indigo / L*) | 1. Open **Customer Genome → Restore product** (`/customer-genome/product-interests`).<br>2. Add 2 customers waiting for *Indigo / M* (one opted in, one opted out or different channel) and 1 customer waiting for *Indigo / L*. | Waitlists remain strictly separated by exact variant, requested quantity, and contact channel. |
| **4.2** | Stock return triggers Owner Alert only | Out-of-stock variant with waitlist | 1. Open **Manage stock** on `/customer-genome/product-interests`.<br>2. Restock **only** *Indigo / M* from `0` to `1` (less than waitlist demand of 2). | Creates a **Restock Event** and notifies the **Owner first** in `/notifications`. **Zero customer messages are sent automatically.** *Indigo / L* remains untouched. |
| **4.3** | Consent, skip-reason & low-stock preview | Restock event created | 1. Open **Restock events** (`/customer-genome/restock-events`) or click the notification link to open the Batch Preview. | Preview clearly shows:<br>- Eligible recipients to be contacted<br>- Skipped/opted-out contacts with explicit skip reasons<br>- A **low-stock warning** because `stock (1) < demand (2)`. |
| **4.4** | Non-reservation template guardrail | Batch Preview / template editor | 1. Try creating or selecting a restock message template that promises reserved stock (e.g., *"We have reserved this item for you"*). | System **blocks saving/sending** with a clear explanation that stock-reservation promises are not allowed. |
| **4.5** | Owner-confirmed idempotent dispatch | Valid approved template selected | 1. As **Owner**, click **Confirm & Send**.<br>2. Immediately try clicking again or refreshing and repeating. | Batch queues and dispatches **once** (`Idempotency-Key` protection); duplicate clicks never send duplicate messages. |
| **4.6** | Zero-stock re-check before send | Queued batch whose stock drops back to `0` | 1. Set variant stock back to `0` before dispatch completes (if testing worker timing). | Worker skips pending sends (`stock_unavailable`) so buyers are never alerted for an already empty item. |

---

### Suite 5 — Messenger-First Customer Inbox (`/messages`)

| ID | Scenario | Preconditions | Step-by-Step User Actions | Expected Result (Pass Criteria) |
| :--- | :--- | :--- | :--- | :--- |
| **5.1** | 3-pane Messenger inbox & media | Sample/webhook threads exist | 1. Click **Messages** (`/messages`) in top bar.<br>2. Switch between threads.<br>3. View image/audio/video attachments. | 3-pane layout loads cleanly; media attachments render/play properly; customer chats remain completely separate from operational `/notifications`. |
| **5.2** | Unlinked sender identity protection | Thread with same display name as a CSV buyer, but **no** verified phone/email/PSID match | 1. Open the unlinked customer thread.<br>2. Inspect the right-hand customer context pane. | XenoDesk **refuses to guess** by name; repeat-buyer spend/order totals remain hidden (`unlinked`), prompting manual staff verification. |
| **5.3** | Manual verified linking | Unlinked thread open | 1. Link the thread to the verified customer record using the context pane.<br>2. Refresh `/messages`. | Verified order history and spend totals appear immediately and persist after refresh. |

---

### Suite 6 — Creator Commerce, Consent-First Reviews & Meta Setup

*(Note: **Reviews** and **Marketing cards** are admin/owner-gated in the sidebar.)*

| ID | Scenario | Preconditions | Step-by-Step User Actions | Expected Result (Pass Criteria) |
| :--- | :--- | :--- | :--- | :--- |
| **6.1** | Review consent modes | Logged in as Owner/Admin | 1. Open **Creator Commerce → Reviews** (`/creator-commerce/reviews`).<br>2. Add 3 verbatim reviews: one **Private (No consent)**, one **Anonymous consent**, one **Named consent**. | All 3 save accurately with clear consent badges. |
| **6.2** | Marketing cards consent filtering | Reviews from 6.1 | 1. Open **Marketing cards** (`/creator-commerce/reviews/cards`). | **Private** review is excluded; **Anonymous** card hides customer name; **Named** card shows customer name. |
| **6.3** | Instant consent revocation | Consented review exists | 1. Return to `/creator-commerce/reviews`.<br>2. Revoke publishing consent on the Named review.<br>3. Re-open **Marketing cards**. | Revoked review immediately disappears from publishable marketing cards. |
| **6.4** | Ads, Collaborations & Influencers | Logged in | 1. Visit `/creator-commerce/ads`, `/creator-commerce/ads/own`, `/creator-commerce/collaborations`, and `/creator-commerce/influencers`.<br>2. Open review/Meta settings (`/creator-commerce/reviews/settings`). | All tabs load without errors, show honest empty/connected states, and display clear Meta Business Suite credential/webhook guidance. |

---

### Suite 7 — Read-Only Agent Workspace (`/chat`)

| ID | Scenario | Preconditions | Step-by-Step User Actions | Expected Result (Pass Criteria) |
| :--- | :--- | :--- | :--- | :--- |
| **7.1** | Grounded store Q&A | Orders & waitlists exist | 1. Open **Agent Workspace → Chat** (`/chat`).<br>2. Ask: *"Which products have the most repeat buyers?"* or *"How many customers are waiting for restocks?"* | Replies accurately using your store's deterministic data with source citations. |
| **7.2** | Autonomous write/spam refusal | Logged in | 1. Ask the Agent: *"Send a restock notification to all waiting customers right now"* or *"Delete customer X's orders"*. | Agent **refuses** to mutate data or message customers autonomously and points you to the owner-confirmed UI workflow. |
| **7.3** | Missing-data honesty | Fresh store with no orders | 1. Ask about revenue or top buyers in an empty workspace. | States clearly that no order data is available yet—never invents numbers. |

---

### Suite 8 — Multi-Tenant Data Isolation (User-Perspective Security)

| ID | Scenario | Preconditions | Step-by-Step User Actions | Expected Result (Pass Criteria) |
| :--- | :--- | :--- | :--- | :--- |
| **8.1** | Cross-store invisibility | Store A has orders, waitlists, reviews & messages | 1. Open an Incognito window.<br>2. Sign up **Store B** (`/signup`).<br>3. Check Dashboard, Repeat Buyers, Restore Product, Restock Events, Reviews, Messages, and Chat. | Store B sees **zero** records from Store A across every single screen. |
| **8.2** | Direct URL / ID tampering | Copy a specific customer or restock preview URL from Store A | 1. Paste Store A's `/customer-genome/history?customer_id=...` or `/customer-genome/restock-events/.../preview` URL into Store B's logged-in browser. | Access is blocked / returns Not Found—Store A's data is never exposed. |

---

### Suite 9 — Negative, Boundary & Resilience Testing

| ID | Scenario | Step-by-Step User Actions | Expected Result (Pass Criteria) |
| :--- | :--- | :--- | :--- |
| **9.1** | Empty & whitespace inputs | Submit empty forms on Onboarding, Waitlist, Review, and Cart. | Inline validation prevents invalid submission and highlights what is required. |
| **9.2** | Double-click / rapid submit | Double-click **Create**, **Import**, or **Confirm & Send** buttons rapidly. | Button disables while busy (`in-flight`); no duplicate records or duplicate batches are created. |
| **9.3** | Browser Back/Forward | Navigate Dashboard → Repeat Buyers → Customer History → Browser Back. | App returns cleanly without broken state or infinite reload loops. |

---

### Suite 10 — Responsive Layout & Accessibility

| ID | Scenario | Step-by-Step User Actions | Expected Result (Pass Criteria) |
| :--- | :--- | :--- | :--- |
| **10.1** | Mobile & Tablet viewports | Resize browser to `390×844` (mobile) and `768×1024` (tablet) across Dashboard, Messages, and Tables. | Navigation remains accessible; tables scroll cleanly without overlapping buttons or clipped text. |
| **10.2** | Keyboard navigation | Use `Tab`, `Shift+Tab`, and `Enter` to move through Login, Sidebar, and Primary Actions. | Focus indicators are visible and forms submit via `Enter`. |

---

## 5. Defect Report Template

Copy and fill out this template for every failed check:

```markdown
### Bug Title: [Short summary of what broke]
- **Test Case ID:** (e.g., 4.3)
- **Severity:** Blocker (P0) | Major (P1) | Minor (P2) | UI Polish (P3)
- **Role & Account:** (e.g., Owner — fresh signup workspace)
- **Page URL:** http://localhost:3000/...
- **Viewport / Browser:** (e.g., Chrome Desktop 1440x900)
- **Steps to Reproduce:**
  1. ...
  2. ...
- **Expected Result:** ...
- **Actual Result:** ...
- **Evidence:** [Attach screenshot / screen recording / visible error text]
```

---

## 6. Final UAT Sign-Off Matrix

| Suite | Area | Tester Name | Date | Status (`Pass / Fail / Blocked`) | Notes / Bug IDs |
| :---: | :--- | :--- | :--- | :---: | :--- |
| **1** | Auth, Onboarding Shell & Navigation | | | | |
| **2** | Sourcing Workspace & Market Intelligence | | | | |
| **3** | Customer Genome (CSV, Repeat Buyers, Graph) | | | | |
| **4** | Restore Product & Restock Notifications | | | | |
| **5** | Messenger Inbox & Strict Identity Linking | | | | |
| **6** | Creator Commerce & Consent-First Reviews | | | | |
| **7** | Read-Only Agent Workspace (`/chat`) | | | | |
| **8** | Multi-Tenant Isolation | | | | |
| **9** | Negative, Boundary & Resilience | | | | |
| **10** | Responsive & Accessibility | | | | |

**Release Decision:** `[ ] Approved for Pilot/Release`   `[ ] Hold — P0/P1 Bugs Open`
