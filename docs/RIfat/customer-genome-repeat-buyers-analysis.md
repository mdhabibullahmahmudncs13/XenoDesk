# Customer Genome: Repeat Buyers

**Reviewed** December 2, 2026  
**Status** Baseline analysis with implementation update

## Implementation update

Owners and admins can now import real order history from the Repeat Buyers screen. The CSV workflow validates and previews a file, then confirms the same file under the operator's business. Repeated confirmation does not duplicate records. A newer `updated_at` can correct an imported order, and the updated eligibility appears in Repeat Buyers and Customer History. The import uses shared customer and order ingestion and schedules no reviews or outbound messages. [CSV import guide](../future%20implementation/customer-genome-csv-order-import.md)

The screen now shows sync or import state, list totals and averages, date and order-count filters, sorting, the recent-order indicator, CSV export for owners/admins, and the linked History, identity, and waiting-list actions. The marker means a qualifying order was placed in the last seven days. History supports product filtering and pagination. The worker persists job completion and enforces its claim batch size. The backend image includes the rules files. [Repeat Buyers screen](../../frontend/src/components/RepeatBuyers.tsx) · [Workflow tests](../../backend/tests/integration/test_repeat_buyers_workflow.py)

The merchant's live source, automatic recurring sync, and real variant inventory still depend on OD-01. When introducing a live connector after CSV, map its external identifiers to the already imported records before ingesting overlapping history. [Data-source decision](../decisions/OD-01.md)

## Baseline summary

The Repeat Buyers screen, customer search, qualifying-order calculation, and Customer History work with data already stored in PostgreSQL. To make the feature ready for merchants, connect an authoritative customer and order source, run the initial and recurring sync reliably, and expose sync status in the UI. Then complete the CG-01 new-order indicator and the remaining S-02 acceptance criteria. [Product requirements](../Project.md#31-repeat-buyers--customer-history) · [Data-source decision](../decisions/OD-01.md) · [S-02 UI specification](../UI_UX_DESIGN.md#s-02--repeat-buyers)

The screenshot's **No customers yet** message means the current view has no repeat-buyer rows to display. The screen uses the same message before the first sync and after a successful sync that finds nobody with two qualifying orders. Search for a known customer and open **View history** to check their orders and whether each one counts. The screen cannot identify the sync state from the list response alone. [Repeat Buyers component](../../frontend/src/components/RepeatBuyers.tsx) · [Expected empty states](../USER_FLOW.md#41-empty-error-and-unavailable-states)

## Baseline data flow

```mermaid
flowchart LR
    A[Customer, order and inventory source] --> B[Source adapter and source_sync job]
    B --> C[PostgreSQL customer and order mirror]
    C --> D[Repeat buyers query]
    C --> E[Customer directory and history]
    C --> F[Returning Customer Bubbles]
    C --> G[Waiting lists, restocks and reviews]
    D --> H[Repeat Buyers, Dashboard and MCP]
    E --> H
```

1. **Source and sync.** The `source_sync` job uses `StubSource` fixtures today. It syncs inventory, customers, then orders. Stable source IDs let the sync insert or update records for the same business. It normalizes phone numbers to E.164 and lowercases emails. Orders whose customer has yet to be mirrored are skipped. Each order stores its `qualifying` flag and `qualifying_rule_version`. The handler accepts `updated_since` for incremental reads. The repository has no signup trigger for the initial sync or production wiring for a recurring source sync. [Job handler](../../backend/xenovarients/jobs/handlers.py) · [Source adapter](../../backend/xenovarients/platform/source.py) · [Sync](../../backend/xenovarients/platform/sync.py) · [Signup](../../backend/xenovarients/api/auth.py)
2. **Qualifying orders.** Under OD-02 v1, paid and completed orders count. Cancelled, returned, and fully refunded orders are excluded. A partially refunded order still counts, and its contribution to spend is the order total minus the refund. For example, a completed order for BDT 2,400 and a paid order for BDT 1,200 make a customer a repeat buyer with BDT 3,600 in net spend. An additional cancelled order appears in History and contributes zero to the totals. [OD-02](../decisions/OD-02.md) · [Versioned rules](../../configs/qualifying_order_rules.json)
3. **Repeat Buyers list.** The page calls `GET /api/v1/customer-genome/repeat-buyers?limit=25`. The backend groups qualifying orders by customer and keeps customers with at least two. The result includes net spend and the latest qualifying purchase. Rows sort by latest purchase first, with customer UUID as the tie-breaker. **Load more** sends a cursor. The API accepts `name` and `since` filters. When `since` is supplied, both the threshold and spend are calculated from orders in that time window. A correction becomes visible on the next read once the sync updates the mirror. [Genome API](../../backend/xenovarients/api/genome.py) · [Query and aggregation](../../backend/xenovarients/platform/genome.py)
4. **Customer search and history.** Search calls `GET /api/v1/customer-genome/customers?q=…&limit=50` and matches name, stored E.164 phone, or normalized email within the business. Customers with zero or one qualifying order can appear in search, and qualifying repeat buyers receive a badge. **View history** opens `/customer-genome/history?customer_id=…`, which calls `GET /api/v1/customers/{customer_id}/history`. The timeline includes all order statuses, while the summary totals cover the customer's qualifying history. The API supports date and product filters and cursor pagination. The UI currently exposes date filters. [Repeat Buyers component](../../frontend/src/components/RepeatBuyers.tsx) · [History component](../../frontend/src/components/CustomerHistory.tsx) · [Genome API](../../backend/xenovarients/api/genome.py)
5. **Business isolation.** The API resolves the business from the authenticated user's membership and binds the database session to that business. PostgreSQL Row-Level Security enforces the scope in the database. A history request for another business's customer returns 404. [Authentication dependencies](../../backend/xenovarients/api/deps.py) · [Tenant binding](../../backend/xenovarients/db/tenant.py) · [Tenant tests](../../backend/tests/integration/test_genome_api.py)

## Related parts of the project

| Area | Relationship |
| --- | --- |
| **Dashboard and Customer Genome Overview** | Both link to Repeat Buyers. The Dashboard counts the returned rows from a page capped at 100, so it undercounts businesses with more than 100 repeat buyers. [Dashboard](../../frontend/src/components/Dashboard.tsx) · [Overview](../../frontend/src/components/GenomeOverview.tsx) |
| **Customer History and identity matching** | History reads the same order mirror. Verified messaging links, normalized phone numbers or emails, and staff-confirmed links can connect a messaging identity to a customer. A name match in search helps staff find candidates. Identity linking requires stronger evidence. [History](../../frontend/src/components/CustomerHistory.tsx) · [Identity service](../../backend/xenovarients/platform/identity.py) |
| **Returning Customer Bubbles** | A matched customer can get a bubble if they had at least **one** qualifying order before their inbound message. The Repeat Buyers list requires **two** qualifying orders. Both use the same customer and order records. [Bubble engine](../../backend/xenovarients/platform/bubbles.py) · [OD-02](../decisions/OD-02.md) |
| **Restore Product and Restock Events** | Restore Product uses the shared customer directory and inventory mirror. History can open the waiting-list form with the customer preselected, including customers who have yet to buy twice. Restock detection needs variant-level stock. Sending a batch requires owner confirmation. [Restore Product](../../frontend/src/components/RestoreProduct.tsx) · [Restock design](../Project.md#33-restore-product) · [Inventory decision](../decisions/OD-12.md) |
| **Creator Commerce Reviews** | `sync_orders` also evaluates orders for review scheduling. Historical backfill and CSV import need a way to skip that step so old orders do not generate review requests. [Sync](../../backend/xenovarients/platform/sync.py) · [Review scheduling](../../backend/xenovarients/platform/reviews.py) |
| **Agent Workspace and MCP** | The optional Customer Genome MCP server already exposes `list_repeat_buyers` and `get_customer_history`. The list tool reuses the same backend query. The browser screen uses REST directly. [Customer Genome MCP](../../backend/xenovarients/platform/mcp/customer_genome/server.py) · [MCP inventory](../MCP_SUBMISSION_ANSWERS.md) |
| **Sourcing Workspace** | Sourcing shares the Dashboard. Its onboarding, Market Intelligence, and supplier cart use separate data flows. Merchant sales enter through the customer and order adapter. [Project layout](../../README.md#layout) |

## Baseline requirements and gaps

| Requirement | Implemented | Remaining |
| --- | --- | --- |
| **CG-01 - Repeat Buyers** | Qualifying list, contact, count, net spend, last purchase, history link, and cursor pagination. | New-order indicator. S-02 also calls for totals and summary stats, date and order-count filters, sorting, Owner/Admin export, and row actions. |
| **CG-02 - Customer History** | Order timeline, status, line items, totals, and date filters in the UI. The API supports product filtering and cursor pagination. | Expose product filtering and **Load more** in the UI. Interpret date ranges in the business timezone. |
| **CG-03 - Identity matching** | Contact normalization, staff-link API, and conflict handling. | Wire the S-02 row menu to **Link identity** and **Add to waiting list**, with the customer preselected. |
| **CG-04 - Independent data source** | Adapter interface, demo fixtures, order mirror, and foundations for full and incremental sync. | Confirm the merchant source. Add the initial sync trigger, recurring sync, checkpoint, retries, and visible sync status and freshness. |

[Requirements CG-01–CG-04](../PRD.md#6-repeat-buyers--customer-history) · [S-02 and S-03 UI specification](../UI_UX_DESIGN.md#s-02--repeat-buyers) · [Development plan](../DEVELOPMENT_PLAN.md#6-phase-3--m1-customer-genome)

### Blockers found in the baseline

- **Persist worker completion.** In the isolated test, `source_sync` populated the mirror and the worker reported `done: 1`, but PostgreSQL still showed the job as `claimed`. Load the claimed job in the execution session and commit its final state. Enforce the batch limit when claiming jobs. [Worker runner](../../backend/xenovarients/jobs/runner.py) · [Scheduler](../../backend/xenovarients/platform/scheduler.py)
- **Package the qualifying-order rules.** The loader reads the repository-level `configs/qualifying_order_rules.json`. The backend Docker build uses the `backend` directory as its context, and its Dockerfile does not copy the root config. Include the rules in the runtime package or image and run a sync smoke test from the deployed worker. This finding comes from code and configuration review. Production container sync remains unverified. [Rules loader](../../backend/xenovarients/platform/sync.py) · [Dockerfile](../../backend/Dockerfile) · [Compose](../../docker-compose.yml)
- **Keep eligibility and totals consistent.** OD-02 describes rules stored in business settings. The sync loads a JSON file, while the list and directory use a fixed threshold of two. Both agree under v1. Use one rule source before making the threshold configurable. The spend query sums order amounts across currencies and returns one currency label. Require one currency in the first adapter's contract or return totals per currency. Return a server-calculated buyer count for the Dashboard. [OD-02](../decisions/OD-02.md) · [Sync rules](../../backend/xenovarients/platform/sync.py) · [Aggregation](../../backend/xenovarients/platform/genome.py) · [Dashboard](../../frontend/src/components/Dashboard.tsx)

## Implementation sequence

1. **Resolve OD-01 and choose the data source.** Identify the system where merchants record orders and confirm read API or export access. Verify stable customer and order IDs, incremental cursor or update timestamps, status and refund mapping, delivery confirmation, line items, currency, and timezone. Confirm variant IDs and variant-level availability for the separate restock workflow. Use the existing `CustomerOrderSource` interface for a read API. If no API is available, implement the planned CSV import. [OD-01](../decisions/OD-01.md) · [CSV import plan](../future%20implementation/customer-genome-csv-order-import.md)
2. **Make ingestion reliable.** Fix worker completion and rule packaging. Add per-business initial backfill, recurring incremental sync, retries, and a durable checkpoint. Advance the checkpoint only after the associated data commits. Use stable source IDs so retries and resumes do not create duplicate orders. Report unresolved or conflicting records for review. Disable review scheduling and outbound messages during backfill. Keep fixture data in an explicit development demo. [Development plan](../DEVELOPMENT_PLAN.md#6-phase-3--m1-customer-genome) · [Customer and order models](../../backend/xenovarients/models/customer.py)
3. **Finish the merchant workflow.** Show separate states for first sync in progress, no repeat buyers, no search matches, and failed or stale sync. Use the timestamp of the last successful sync for freshness. Calculate the Dashboard total and S-02 stats on the server. Define what makes an order new before implementing the marker. One option is to show it when a qualifying order arrives after a staff member last viewed that customer's history. Then add the documented filters, sort, History product filter and pagination, export permissions, and row actions. [User flow](../USER_FLOW.md#4-flow-cf-1-repeat-buyers--customer-history) · [UI specification](../UI_UX_DESIGN.md#s-02--repeat-buyers)
4. **Verify the release.** Backfill one staging business with the real adapter or an approved export. Verify that the second qualifying order adds a customer to the list and that a cancellation or full refund can remove them. Retry the same input and verify no duplicate order or message. Verify a second business is isolated across search, history, import, and export. Cover failed sync recovery, pagination when purchase timestamps tie, and the Dashboard with more than 100 repeat buyers. [Acceptance tests](../PRD.md#72-acceptance-tests--customer-genome) · [Staging checklist](../STAGING_RELEASE_CHECKLIST.md)

Steps 1 and 2 make real order history available. Steps 3 and 4 complete the Repeat Buyers and Customer History release criteria. Automatic restock detection and outbound delivery have additional dependencies. A reliable delivery date depends on merchant source access, representative sample data, and variant-level stock availability if restock ships in the same release. [Inventory decision](../decisions/OD-12.md) · [Product requirements](../Project.md)

## Future implementation plans identified in the baseline

| Plan | Status and priority |
| --- | --- |
| **Customer Genome CSV order import** | Planned. Merchants would upload, preview, and confirm historical orders. The design covers stable IDs, validation, conflict reporting, idempotent writes, an audit record, and suppression of historical sends. This is the direct fallback for bringing real orders into Repeat Buyers when a read API is unavailable. [CSV import plan](../future%20implementation/customer-genome-csv-order-import.md) |
| **D3.js co-purchase graph** | Planned. It would aggregate product variant pairs from qualifying orders placed by repeat buyers and display them on Genome Overview. It can follow the core list and sync release. [Visualization plan](../future%20implementation/visualization-and-operations-dashboards.md) |
| **Neo4j co-purchase projection** | Planned optional read model for advanced co-purchase queries. PostgreSQL would remain authoritative for customers and orders. The core list already runs on PostgreSQL. [Neo4j plan](../future%20implementation/mongodb-and-neo4j-storage.md#neo4j-for-customer-genome-co-purchase-insights) |
| **MCP export destination** | The optional `export_snapshot` tool can build a read-only Genome snapshot. Exporting it to an external BI destination is still planned. The Customer Genome repeat-buyer read tool is already implemented. [Future MCP plan](../future%20implementation/future-mcp-plan.md) |

## Baseline verification

- The local Repeat Buyers route returned HTTP 200. The API readiness response showed a healthy database.
- In an isolated PostgreSQL database, a new business had an empty directory and repeat list. Running `source_sync` produced **one repeat buyer with two qualifying orders and BDT 3,600 net spend**. History showed three entries, including the cancelled order. A customer with one order appeared in search. A second business saw an empty list and received 404 for the first business's customer history. The sync job row remained `claimed` after the worker reported completion.
- **43 focused tests passed** across the Genome API, related screens, sync, and qualification rules. Real merchant data and production container sync remain unverified. [Genome API tests](../../backend/tests/integration/test_genome_api.py) · [Genome screen tests](../../backend/tests/integration/test_genome_screens_api.py) · [Sync tests](../../backend/tests/integration/test_sync.py) · [Rule tests](../../backend/tests/unit/test_sync_rules.py)
