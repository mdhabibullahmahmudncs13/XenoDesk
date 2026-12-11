# XenoDesk

> **Sourcing, customer retention, and workspace intelligence for online sellers in Bangladesh.**  
> Built with **FastAPI (Python 3.13)**, **PostgreSQL + pgvector (Row-Level Security)**, **Redis**, **MongoDB**, **Ollama**, and **Next.js 16 (Chart.js + D3)**.

XenoDesk takes a merchant from *"here is a product I want to sell"* to *"here is local demand, Daraz competition, BDT price bands, supplier quote verification, repeat-buyer intelligence, and grounded customer support."*

---

## Table of Contents

- [Capabilities at a Glance](#capabilities-at-a-glance)
- [Architecture](#architecture)
- [Core Modules & Endpoints](#core-modules--endpoints)
  - [1. Market Intelligence & Supplier Quotes](#1-market-intelligence--supplier-quotes)
  - [2. Customer Genome & Co-Purchase Graph](#2-customer-genome--co-purchase-graph)
  - [3. Agent Workspace, AI Guardrails & Evals](#3-agent-workspace-ai-guardrails--evals)
  - [4. Read-Only MCP Servers](#4-read-only-mcp-servers)
  - [5. Platform Admin Portal](#5-platform-admin-portal)
- [Quickstart (Local Development)](#quickstart-local-development)
- [Docker & Single-Host Deployment](#docker--single-host-deployment)
- [Observability & Operations](#observability--operations)
- [Configuration](#configuration)
- [Development Checks & CI/CD](#development-checks--cicd)
- [Repository Layout](#repository-layout)
- [Known Limitations](#known-limitations)
- [Documentation](#documentation)

---

## Capabilities at a Glance

| Module | What it Does | Status |
| :--- | :--- | :--- |
| **Onboarding** | Conversational intake capturing business profile one question at a time | **Live** |
| **Market Intelligence** | Demand trends (Google Trends `BD`), Daraz competition & BDT price bands, risk labels, quality scores, Chart.js trend charts, and concise AI brief | **Live** (free keyless sources) |
| **Supplier Quote Extraction** | PNG/JPEG upload, `ben+eng` Tesseract OCR (with manual fallback), grounded item extraction (`source_line` verified), draft preview & confirm | **Live** |
| **Product Search & Sourcing Cart** | Resolve marketplace listing URLs and shortlist supplier/market candidates | **Live** (`/listings/resolve`, `/cart`); live supplier search unconnected |
| **Customer Genome** | Repeat buyers, chronological order timelines, CSV order import (preview/confirm/template), returning-buyer bubbles, Restore Product waitlists, restock batch approval, D3 co-purchase network graph | **Live** over tenant-isolated APIs |
| **Agent Workspace & AI Ops** | FAQ match, deterministic lookups, Bangla/English PII redaction, delimiter isolation, cited `GroundedAnswer` validation, opt-in MCP host calls, MongoDB execution traces | **Live** |
| **Creator Commerce & Meta Ads** | Scaffolded models/routers; ad mutation and influencer workflows remain blocked by design | **Scaffolded / Read-only** |
| **Platform Admin Portal** | Internal back-office: cross-tenant businesses, users, plans & subscriptions, invoices & refunds, entitlements, usage limits, seven read-only log views, feature flags — with 4-role RBAC, reason + re-auth guards, and an append-only audit trail | **Live** (separate API surface, `aud: xenodesk-platform`) |

---

## Architecture

```mermaid
flowchart LR
    Browser["Next.js 16 Frontend<br/>(Chart.js · D3 · :3000)"] -->|REST + Bearer JWT| API["FastAPI API Server<br/>(:8001 · /mcp/* · /metrics)"]
    Worker["Background Worker<br/>(:9101 /metrics)"] -->|Scheduled & Async Jobs| PG[("PostgreSQL 16 + pgvector<br/>Tenant RLS via xenovarients_app")]
    API --> PG
    API --> Redis[("Redis 7<br/>Cache · Quotas · Realtime")]
    Worker --> Redis
    API -->|Post-commit traces| Mongo[("MongoDB 8<br/>TTL Workspace Traces")]
    API -->|Chat & Embeddings| Ollama["Ollama<br/>(qwen2.5:7b · bge-m3)"]
    API -.->|Optional Vector Backend| Qdrant[("Qdrant")]
    Worker -.->|Optional Graph Profile| Neo4j[("Neo4j 5")]
    API -.->|Email Dev / SMTP| Mail["MailHog / SMTP"]
```

**Core design invariants:**

- **Strict Multi-Tenant Isolation:** `business_id` is derived exclusively from the verified JWT/principal, enforced in both SQLAlchemy session filters and PostgreSQL Row-Level Security (`xenovarients_app` non-owner role).
- **Computed Numbers First:** Market figures, quality scores, and analytics are deterministically computed from retrieved data (`available: false` when missing or undersampled) rather than estimated by an LLM.
- **Explicit Approval Gates:** Quote confirmations, CSV order imports, and restock customer messages always require a preview + explicit confirmation step.

---

## Core Modules & Endpoints

### 1. Market Intelligence & Supplier Quotes

`/research` answers demand, competition, and pricing questions using free public sources (`BD` Google Trends + Daraz Bangladesh catalogue) stored as tenant-scoped snapshots with a 12-hour TTL:

- **Demand (`Chart.js`)**: Monthly 5-year interest chart, quarter-on-quarter direction, peak months, seasonality ratio, division breakdown, and related queries.
- **Competition & Pricing**: Distinct seller count, HHI concentration, share with 50+ reviews, outlier-trimmed `p25 / median / p75 / min / max` BDT pricing, median discount, risk flags, and per-panel data quality scores (`0–100`).
- **Executive Brief**: Synthesizes snapshot facts concisely (`POST /api/v1/sourcing/research/brief`).
- **Supplier Quote OCR & Verification**: Upload PNG/JPEG supplier screenshots (`/api/v1/sourcing/quotes/preview`), extract structured line items linked to OCR `source_line` indices (falling back cleanly to manual entry when `tesseract` is absent), edit/confirm (`/quotes/{draft_id}/confirm`), and list saved quotes (`/quotes`). Confirmed quotes stay separate from automated Daraz/Trends snapshots.

| Method & Path | Purpose |
| :--- | :--- |
| `POST /api/v1/sourcing/research` | Run demand, competition, and BDT pricing research for a keyword |
| `GET /api/v1/sourcing/research/latest` | Fetch cached snapshot by `?keyword=...` |
| `POST /api/v1/sourcing/research/brief` | Generate grounded summary brief from the latest snapshot |
| `POST /api/v1/sourcing/listings/resolve` | Resolve a product listing URL into structured details |
| `GET / POST / DELETE /api/v1/sourcing/cart` | Manage Sourcing Cart shortlisted items |
| `POST /api/v1/sourcing/quotes/preview` | Upload & OCR-extract a supplier quote draft |
| `POST /api/v1/sourcing/quotes/{draft_id}/confirm` | Confirm audited quote items into `supplier_quotes` |
| `GET /api/v1/sourcing/quotes` | List confirmed supplier quotes for the business |

---

### 2. Customer Genome & Co-Purchase Graph

Available at `/customer-genome`:

- **Repeat Buyers & Order Timeline**: Derived repeat-buyer lists, CSV export, and per-customer timeline filtered by date/product (`/customer-genome/repeat-buyers`, `/customer-genome/history`).
- **Historical CSV Order Import**: Owners and admins can download a CSV template, validate a preview (up to 500 orders/file, supporting `updated_at` corrections), and commit without firing review/message side effects ([CSV import guide](docs/future%20implementation/customer-genome-csv-order-import.md)).
- **Co-Purchase Network (`D3.js`)**: Aggregates frequent variant pairs bought together in PostgreSQL (and projects to Neo4j via background job `JobType.graph_projection` when configured), rendered interactively on the Customer Genome overview screen.
- **Restore Product & Restock Batches**: Track customer waitlists per product *and* variant, adjust local variant stock, maintain versioned templates rejecting stock-reservation promises, preview eligible recipients/skip reasons, and dispatch owner-confirmed emails with `Idempotency-Key` protection.

| Method & Path | Purpose |
| :--- | :--- |
| `GET /api/v1/customer-genome/repeat-buyers` & `/export` | Cursor-paginated repeat buyers & CSV export |
| `GET / POST /api/v1/customer-genome/order-imports/*` | Download `template`, `preview`, and `confirm` CSV order imports |
| `GET /api/v1/customers/{id}/history` | Customer order timeline and aggregate totals |
| `GET /api/v1/customer-genome/co-purchases` | Frequent co-purchased product/variant pairs |
| `GET / POST /api/v1/customer-genome/product-interests` | Manage Restore Product waiting lists & consent |
| `POST /api/v1/customer-genome/inventory/stock` | Update variant stock levels (owner/admin) |
| `GET / PUT /api/v1/customer-genome/restock-template` | Versioned restock notification templates |
| `GET / POST /api/v1/customer-genome/restocks/*` | Preview batches & owner-confirm delivery |

---

### 3. Agent Workspace, AI Guardrails & Evals

`/api/v1/agent-workspace/` routes questions safely through ordered resolution layers:

1. **FAQ Match & Blocked-Intent Filter** (`AnswerType.faq` / `blocked`)
2. **Deterministic Tool Lookups** (e.g., active ad counts)
3. **Opt-In MCP Tool Calls** (`MCP_CLIENT_ENABLED=true`, Redis per-tenant/user rate limit, `AnswerType.mcp`)
4. **Grounded RAG (`OllamaClient`)**:
   - **Bangla + English PII Redaction (`sanitize_for_llm`)**: Masks BD phone numbers (`+8801...`/`01...`), emails, and addresses before prompt construction.
   - **Delimiter Isolation (`build_prompt`)**: Escapes and wraps untrusted user text (`<untrusted-user-question>`) and retrieved chunks (`<retrieved-data>`).
   - **Strict Citation Validation (`validate_grounded_answer`)**: Enforces `GroundedAnswer` JSON (`answer`, `abstained`, `evidence_ids`) against retrieved chunk IDs and abstains if citations are empty or ungrounded.
   - **Telemetry & Traces**: Records tokens and `AiUsageEvent.outcome`; emits non-blocking post-commit traces to MongoDB with configurable TTL (`GET /api/v1/agent-workspace/traces`).

**Offline Evaluation & Adaptation Suite (`backend/evals/`):**

```bash
cd backend
python -m evals.runner --fixtures evals/fixtures.json        # 50-case guardrail/abstention/citation eval
python -m evals.market_brief.dataset                         # Build Market Brief training JSONL
```

---

### 4. Read-Only MCP Servers

Seven read-only MCP servers live in `backend/xenovarients/platform/mcp/` and are enabled by installing the optional `[mcp]` extra (`pip install -e ".[dev,mcp]"`):

- **Streamable HTTP (mounted at `/mcp/<server>/` inside the API):** `customer_genome`, `restock`, `reviews`, `meta_ads`, `sourcing`, and `analytics` (authenticated with `Authorization: Bearer ...` and `X-Business-Id`).
- **Stdio Server (`faq_server`):**
  ```bash
  XENODESK_BUSINESS_ID=<business-uuid> python -m xenovarients.platform.mcp.faq_server
  ```
- **Optional External Adapters:** Four tools support external URLs (`MCP_OUTBOUND_GATEWAY_URL`, `MCP_DEMAND_SIGNAL_URL`, `MCP_SOCIAL_LISTENING_URL`, `MCP_ANALYTICS_EXPORT_URL`). When unset, they report `available: false` with `reason: "not_configured"` without altering local behavior. See [`docs/future implementation/future-mcp-plan.md`](docs/future%20implementation/future-mcp-plan.md).

---

### 5. Platform Admin Portal

An **internal back-office** for the operator — physically separate from the customer dashboard. It manages every tenant at once: businesses, users, plans and subscriptions, invoices and refunds, entitlements, usage limits, seven read-only log views, and platform operations (feature flags, announcements, cross-tenant content).

```text
/admin/api/v1/…   — its own API surface, its own token audience ("xenodesk-platform")
/admin             — its own Next.js UI, its own session, its own stylesheet
```

| Guarantee | How |
| :--- | :--- |
| A tenant token can never reach it | Platform JWTs carry a separate `aud` and `typ`; a tenant token is rejected at the dependency boundary — and the browser holds the two tokens under separate keys, in separate API clients |
| Cross-tenant reads don't weaken RLS | Three database roles — `xenovarients_app` (RLS-restricted), `xenovarients_platform` (BYPASSRLS, **SELECT only**), `xenovarients` (owner) |
| Destructive actions are attributable | A written reason in `X-Admin-Reason` and a single-use, action-bound re-auth token in `X-Reauth-Token` — collected by a dialog *before* the request, so the operator is never met with a 400 |
| The audit trail can't be rewritten | A PostgreSQL trigger raises on any UPDATE or DELETE of `platform_audit_log` |
| Log exports can't leak PII | The CSV export is masked like the view it comes from, and is only clear when a valid unmask grant travels with the request |

Roles: **Super Admin**, **Billing Admin**, **Support**, **Analyst** — enforced on the API and reflected in the UI.

Full documentation: [`docs/ADMIN_PORTAL.md`](docs/ADMIN_PORTAL.md) · schema: [`docs/ADMIN_PORTAL_ERD.md`](docs/ADMIN_PORTAL_ERD.md) · decisions: [`docs/decisions-admin/`](docs/decisions-admin)

---

## Quickstart (Local Development)

**Prerequisites:** Docker + Compose plugin, Python **3.13+**, Node **22+** (optional `tesseract-ocr` + `tesseract-ocr-ben` + `tesseract-ocr-eng` on the host if testing native OCR outside Docker).

```bash
# 1. Start core infrastructure:
#    Postgres+pgvector (55432), Redis (56379), MongoDB (57017), MailHog (1025/8025), Ollama (11435)
docker compose up -d

# 2. Backend setup & migration
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,mcp]"
cp .env.example .env            # Set JWT_SECRET (32+ random characters)
alembic upgrade head            # Creates schema, RLS policies & xenovarients_app role

# 3. Run API & Background Worker (separate terminals)
uvicorn xenovarients.main:app --host 127.0.0.1 --port 8001 --reload
xenovarients-worker             # Prometheus worker metrics on :9101

# 4. Run Frontend
cd ../frontend
npm install
npm run dev                     # http://localhost:3000 (calls http://localhost:8001 by default)
```

- **Swagger UI:** <http://localhost:8001/api/docs>
- **MailHog UI:** <http://localhost:8025>
- **Health Checks:** `/health`, `/health/ready`, `/health/dependencies`
- **Auth Note:** Always open the app on `http://localhost:3000` (not `127.0.0.1`), because auth tokens are stored in `localStorage` and origin must stay consistent. Override the API URL with `NEXT_PUBLIC_API_BASE`.

**Optional Infrastructure Profiles:**

```bash
docker compose --profile qdrant up -d qdrant    # Optional Qdrant vector backend (VECTOR_BACKEND=qdrant)
docker compose --profile neo4j up -d neo4j      # Optional Neo4j graph store (:7474 / :7687)
```

---

## Docker & Single-Host Deployment

### Full-Stack Containers (`app` profile)

```bash
cp backend/.env.example backend/.env   # Set JWT_SECRET + optional provider keys
docker compose --profile app up -d --build
```

- `api` runs `alembic upgrade head` on startup and passes `/health/ready` before `worker` and `frontend` start (`backend/Dockerfile` bundles `tesseract-ocr` with `eng` + `ben`).
- Because `NEXT_PUBLIC_API_BASE` is compiled into the Next.js standalone bundle at build time, rebuild the `frontend` image if its API origin changes:

```bash
NEXT_PUBLIC_API_BASE=https://api.example.com docker compose --profile app build frontend
docker compose --profile app up -d frontend
```

### Single-Origin Production Overlay (`deploy/`)

`deploy/docker-compose.override.yml` + `deploy/nginx.conf` switch `api`/`worker` to production mode (`ENVIRONMENT=production`, `DEBUG=false`), keep `NEXT_PUBLIC_API_BASE` relative (empty), and expose only Nginx on port `80` proxying `/`, `/api/`, `/health`, and `/mcp/`.

```bash
docker compose -f docker-compose.yml -f deploy/docker-compose.override.yml \
  --profile app up -d --build
```

Verify readiness on port `80`:

```bash
curl http://127.0.0.1/health/ready   # {"status":"ok","database":"ok"}
curl -I http://127.0.0.1/            # 200 OK
```

> Put a TLS reverse proxy in front of port `80` and firewall off published dev DB/Redis/Mongo ports on internet-facing hosts. For quick ad-hoc testing without opening inbound ports: `cloudflared tunnel --url http://localhost:80 --no-autoupdate`.

---

## Observability & Operations

- **Prometheus Metrics:**
  - API (`/metrics` on `:8001`): `xenodesk_http_requests_total`, `xenodesk_http_request_duration_ms`, `xenodesk_ollama_calls_total`, `xenodesk_mcp_calls_total`, `xenodesk_mongo_trace_failures_total`.
  - Worker (`/metrics` on `WORKER_METRICS_PORT`, default `9101`): `xenodesk_jobs_total`, duration histograms, and trace failure counters.
- **Structured Logging:** JSON logs include `service`, `logger`, `request_id` / `correlation_id`, and event metadata (`core/logging.py`, `api/middleware.py`).
- **OpenTelemetry:** Disabled by default; set `OTEL_ENABLED=true`, `OTEL_SERVICE_NAME`, and `OTEL_EXPORTER_OTLP_ENDPOINT`.
- **Optional Monitoring Stack (`deploy/observability/`):** Includes [prometheus.yml](deploy/observability/prometheus.yml), pre-provisioned Grafana dashboard [xenodesk-ops.json](deploy/observability/grafana/dashboards/xenodesk-ops.json), [filebeat.yml](deploy/observability/filebeat.yml), and [docker-compose.observability.yml](deploy/observability/docker-compose.observability.yml):

```bash
docker compose -f deploy/observability/docker-compose.observability.yml up -d
```

---

## Configuration

All environment variables are documented in [`backend/.env.example`](backend/.env.example).

| Group | Key Variables | Notes |
| :--- | :--- | :--- |
| **Security** | `JWT_SECRET`, `JWT_ALGORITHM` | No default secret; `JWT_SECRET` must be 32+ chars |
| **PostgreSQL** | `DATABASE_URL`, `MIGRATION_DATABASE_URL` | `DATABASE_URL` uses RLS-restricted `xenovarients_app`; Alembic uses owner role |
| **Datastores** | `REDIS_URL`, `MONGO_URI`, `MONGO_TRACE_TTL_SECONDS`, `VECTOR_BACKEND`, `QDRANT_URL`, `NEO4J_URI` | `VECTOR_BACKEND` supports `pgvector` (default) or `qdrant`; Neo4j sync is optional |
| **LLM & Brief** | `OLLAMA_BASE_URL`, `LLM_CHAT_MODEL`, `MARKET_INTELLIGENCE_CHAT_MODEL`, `EMBEDDING_MODEL` | Defaults: `qwen2.5:7b` and `bge-m3` |
| **MCP Client** | `MCP_CLIENT_ENABLED`, `MCP_BASE_URL`, `MCP_RATE_LIMIT_PER_MINUTE`, `MCP_CALL_TIMEOUT_SECONDS` | Opt-in host invocation with Redis sliding quota |
| **Quote OCR** | `QUOTE_STORAGE_DIR`, `QUOTE_MAX_BYTES`, `QUOTE_MAX_PIXELS`, `QUOTE_OCR_TIMEOUT_SECONDS`, `QUOTE_RETENTION_HOURS` | Enforces image limits and bounded Tesseract runtime |
| **Telemetry** | `WORKER_METRICS_PORT`, `OTEL_ENABLED`, `OTEL_EXPORTER_OTLP_ENDPOINT` | Metrics port defaults to `9101` |

---

## Development Checks & CI/CD

### Local Verification Commands

```bash
# Backend
cd backend
ruff check xenovarients evals tests
pytest tests/unit -q -m "not integration and not mcp"   # Fast unit tests (no external services)
pytest tests/unit -m mcp -q                            # MCP unit suite (requires .[mcp])
REDIS_URL=redis://localhost:56379/0 pytest -q          # Full unit + integration + RLS suite

# Frontend
cd ../frontend
npx tsc --noEmit
npm run build
```

### GitHub Actions ([`.github/workflows/`](.github/workflows))

- **[`ci.yml`](.github/workflows/ci.yml)** runs on push to `master` and pull requests:
  - **Backend — lint and unit tests:** `.[dev]`, `ruff check xenovarients tests`, unit tests excluding `integration` and `mcp`.
  - **Backend — MCP unit tests:** `.[dev,mcp]`, `pytest tests/unit -m mcp -q`.
  - **Backend — integration tests:** `pgvector/pgvector:pg16` + `redis:7-alpine`, `alembic upgrade head`, and full `pytest -q`.
  - **Frontend — typecheck and build:** `npm ci`, `npm audit --omit=dev --audit-level=high`, `npx tsc --noEmit`, `npm run build`.
  - **Images — build and compose validation:** Validates `deploy/docker-compose.override.yml`, builds API & frontend images, and verifies packaged rule files.
- **[`deploy.yml`](.github/workflows/deploy.yml)** deploys automatically on green `master` CI using `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`, optional `DEPLOY_PATH` (default `~/xenodesk`), and optional `DEPLOY_KNOWN_HOSTS`.

> Strict full-repo `mypy` (older untouched modules have pre-existing annotations outside strict scope) and Next 16 `npm run lint` (`next lint` was removed in Next 16) are intentionally not CI gates; targeted `mypy --follow-imports=silent` is clean across recently implemented modules.

---

## Repository Layout

```text
.
├── backend/
│   ├── alembic/versions/          # PostgreSQL DDL, xenovarients_app grants & RLS policies
│   ├── evals/                     # 50-case AI evaluation harness & market_brief LoRA trainer
│   ├── tests/                     # unit/, integration/, security/, and RLS test harness
│   └── xenovarients/
│       ├── api/                   # FastAPI routers (auth, sourcing, genome, workspace, etc.)
│       │   └── admin/             # Platform admin portal routers (/admin/api/v1/…)
│       ├── core/                  # Pydantic settings & structured JSON logging
│       ├── db/                    # Async engine, tenant filter, PostgreSQL RLS helpers
│       ├── jobs/                  # Job runner, scheduled handlers, worker entrypoint (:9101)
│       ├── models/                # SQLAlchemy ORM models (tenant-scoped by default)
│       │   └── platform_admin.py  # Admin portal tables (billing, entitlements, flags, audit)
│       └── platform/              # Pure logic & adapters (market, llm, mcp, graph, documents, vector, metrics)
│           └── admin/             # Admin portal domain logic (RBAC, audit, billing, logs, seed)
├── deploy/
│   ├── docker-compose.override.yml
│   ├── nginx.conf
│   └── observability/             # Prometheus, Grafana dashboard & Filebeat configs
├── docs/                          # PRD, TRD, ERD, architecture, ADRs, runbook & feature specs
├── frontend/
│   └── src/
│       ├── app/                   # Next.js 16 App Router pages
│       │   └── admin/             # Platform admin portal routes (/admin/…)
│       ├── components/            # SourcingWorkspace, DemandChart, SupplierQuoteUpload, CoPurchaseGraph, etc.
│       │   └── admin/             # Admin portal screens & shared primitives
│       ├── lib/                   # API client & helpers
│       │   └── admin/             # Admin API client, session, RBAC mirror, types
│       └── styles/                # Global stylesheet (+ admin.css for the portal)
├── .github/workflows/             # CI and automated single-host deploy workflows
└── docker-compose.yml             # Local infra + app, qdrant, and neo4j compose profiles
```

---

## Known Limitations

- **Google Trends & Daraz are unofficial endpoints:** They can rate-limit or change response shapes; XenoDesk retries a `429` once and explicitly reports `available: false` instead of estimating values. Commercial deployments should swap behind `platform/market/trends.py` and `daraz.py`.
- **Supplier Cost / Customs / Certifications:** Sourcing snapshots report `"not assessed"` for automated landed costs; confirmed quotes come strictly from user-uploaded and reviewed supplier screenshots.
- **Merchant Order Sync:** Live external store connectors and scheduled sync remain behind `StubSource` pending [OD-01](docs/decisions/OD-01.md); historical orders use CSV import (`order-imports/*`).
- **Host OCR Binary:** Native Python runs require `tesseract` (`eng` + `ben`) on `PATH` for OCR text extraction; without it, quote preview safely falls back to `ocr_status: "ocr_unavailable"` with manual editing (Docker builds include Tesseract).

---

## Documentation

| Document | Topic |
| :--- | :--- |
| [`docs/Project.md`](docs/Project.md) | Consolidated product requirements |
| [`docs/TRD.md`](docs/TRD.md) | Technical requirements |
| [`docs/SYSTEM_DESIGN.md`](docs/SYSTEM_DESIGN.md) | System architecture and data design |
| [`docs/ERD.md`](docs/ERD.md) | Entity-relationship schema |
| [`docs/ADMIN_PORTAL.md`](docs/ADMIN_PORTAL.md) | Platform admin portal — back-office for businesses, users, billing, usage & logs |
| [`docs/ADMIN_PORTAL_ERD.md`](docs/ADMIN_PORTAL_ERD.md) | Admin portal entity-relationship schema |
| [`docs/decisions-admin/`](docs/decisions-admin) | Admin portal design decisions (OD-14…OD-18) |
| [`docs/xenovarients_features_structure_and_user_workflow.md`](docs/xenovarients_features_structure_and_user_workflow.md) | Feature specs and user workflows |
| [`docs/OPERATIONS_RUNBOOK.md`](docs/OPERATIONS_RUNBOOK.md) | Running, monitoring, and troubleshooting |
| [`docs/future implementation/`](docs/future%20implementation) | Implementation specs for MCP, CSV import, AI guardrails/evals, quotes OCR, graph/traces & telemetry |
