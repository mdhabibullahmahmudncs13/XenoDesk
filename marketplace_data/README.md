# XenoDesk External & Marketplace Data Templates

This folder contains ready-to-use Excel (`.xlsx`) workbooks structured directly around XenoDesk's backend data models (`backend/xenovarients/models/`). Use these files to prepare, audit, or import external data from marketplaces, storefronts, messaging channels, and ad platforms required to run all XenoDesk operations.

## Workbooks Included

| File | Sheets Included | XenoDesk Operations Powered |
| --- | --- | --- |
| [`xenodesk_master_external_data.xlsx`](./xenodesk_master_external_data.xlsx) | All 12 sheets (`README_Data_Guide` + all operational tables below) | Complete end-to-end platform snapshot in one workbook |
| [`01_customers_and_orders.xlsx`](./01_customers_and_orders.xlsx) | `Customers`, `Orders`, `Order_Items` | Customer Genome, repeat-buyer metrics, qualifying orders (`OD-02`), co-purchase network graph, order history |
| [`02_products_inventory_waitlist.xlsx`](./02_products_inventory_waitlist.xlsx) | `Products_Catalog`, `Product_Variants_Inventory`, `Waitlist_Product_Interests` | Catalog sync, variant-level stock tracking (`is_available` / `stock_on_hand`), Restore Product waiting lists, Restock Events |
| [`03_messaging_and_reviews.xlsx`](./03_messaging_and_reviews.xlsx) | `Messaging_Identities_Consent`, `Inbound_Messages`, `Customer_Reviews_Consent` | `/messages` inbox, verified Messenger/WhatsApp identity linking, outreach permissions (`RP-08`), verbatim reviews & marketing cards (`RV-09` / `RV-10`) |
| [`04_marketplace_sourcing_and_ads.xlsx`](./04_marketplace_sourcing_and_ads.xlsx) | `Marketplace_Sourcing_Listings`, `Ads_and_Creators` | Product Search, Sourcing Cart landed-cost comparisons (Daraz, 1688, Alibaba, AliExpress), Ads Intelligence, Own Meta Ads, Collaborations & Influencers |

## Key Field Rules

- **Phone numbers (`phone_e164`):** Use international E.164 format (e.g., `+8801712345601`) for deterministic identity matching.
- **Emails (`email_normalised`):** Lowercase, trimmed email addresses.
- **Timestamps:** ISO-8601 UTC format (`YYYY-MM-DDTHH:MM:SSZ`).
- **Qualifying orders (`qualifying`):** `TRUE` only for paid/completed orders where `is_cancelled`, `is_returned`, and `is_refunded` are all `FALSE`.
- **Variant-safe restock (`is_available`, `stock_on_hand`):** Track availability per variant (`source_variant_id`), never only at the parent product level.
- **Consent separation (`consent_purposes`, `consent_state`):** Outreach consent (`restock`, `review_request`, `support`) and marketing review consent (`approved`, `anonymous`, `declined`, `revoked`) are tracked separately.
- **Ad source tiers (`source_tier`):** Keep `meta_api`, `licensed_provider`, and `manual_intake` separated when comparing ad performance.
