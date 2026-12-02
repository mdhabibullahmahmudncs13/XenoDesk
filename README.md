# XenoDesk

A sourcing and customer-intelligence workspace for small online sellers in Bangladesh.
It takes a business from "here is a product I want to sell" to "here is the market, the
competition, the local price band and what could go wrong".

FastAPI (Python 3.13) + PostgreSQL/pgvector, Redis, MongoDB, and a Next.js 16 frontend.

## What works today

| Area | Status |
| :--- | :--- |
| **Onboarding** — chat that captures the business profile, one question at a time | Live |
| **Market Intelligence** — demand, competition, BDT prices, risks, data-quality score | Live, free sources only |
| **Sourcing profile** — edit the saved details Market Intelligence reads | Live |
| Product Search, Cart | Routes exist; supplier search is not connected |
| **Customer Genome** — repeat buyers, history, bubbles, Restore Product | Live screens over real APIs |
| Creator Commerce, Agent Workspace | Scaffolded screens and APIs; ads, collaboration and influencer screens are deliberately blocked |

### Market Intelligence

`/research` answers three questions from **free, keyless** public sources:

- **Demand and trends** — Google Trends (geo `BD`, 5 years of relative interest):
  current index, quarter-on-quarter direction, peak months, seasonality ratio,
  interest by division, related queries.
- **Competition** — Daraz Bangladesh's public catalogue endpoint: distinct sellers,
  density, HHI concentration, share of sellers with 50+ reviews, median reviews and
  rating, price dispersion.
- **Prices and risks** — p25 / median / p75 / min / max in BDT after outlier removal,
  median discount, plus risk labels (shelf competition, entrenched sellers,
  seasonality, regional concentration, discount dependence) and an explicit
  **"not assessed"** for supplier cost and import/certification.

A **data-quality score** (0–100, from source coverage, sample size and freshness) is
shown per panel and overall, and each run is stored as a tenant-scoped snapshot with
a 12-hour TTL.

The rule the module is built around: **numbers are computed, never generated**. A
source that fails, or a sample that is too small, yields `available: false` with a
reason — never a default or an estimate. The LLM layer never touches these figures.

```http
POST /api/v1/sourcing/research          {"keyword": "wireless earbuds"}
GET  /api/v1/sourcing/research/latest  ?keyword=wireless%20earbuds
```

Both require a bearer token. Snapshots are scoped to the caller's business by
PostgreSQL RLS.

### Customer Genome

Customer Genome is available at `/customer-genome`.

- **Repeat buyers** (`/customer-genome/repeat-buyers`) and **customer history**
  (`/customer-genome/history`) — derived lists and a chronological order timeline
  with date and product filters. Figures count qualifying orders only. Owners and
  admins can preview and import a historical order CSV and export the filtered list.
  Start from **Repeat buyers → Import orders → Download CSV template**.
- **Returning-customer bubbles** — floated by the shell on every page; expanding one
  shows previous orders, spend and last purchase, plus mark-seen and dismiss.
- **Restore Product** (`/customer-genome/restore-product`, `/waiting-lists`) — staff
  customer search, waiting lists grouped by product *and* variant, and adding a
  customer's interest with channel, address and quantity.
- **Restock events** (`/customer-genome/restock-events`) from the inventory mirror,
  and **batch preview & confirm** per event: recipients, chosen channel, message,
  eligibility with skip reasons, stock warning, owner-only confirm with an
  `Idempotency-Key`, and per-recipient delivery history.
- **Message template** — `GET`/`PUT /api/v1/customer-genome/restock-template`; a save
  creates a new version and deactivates the old one, and a template that promises
  reserved stock is rejected.

```http
GET  /api/v1/customer-genome/repeat-buyers
GET  /api/v1/customer-genome/repeat-buyers/export
GET  /api/v1/customer-genome/data-status
POST /api/v1/customer-genome/order-imports/preview
POST /api/v1/customer-genome/order-imports/confirm
GET  /api/v1/customers/{id}/history
GET  /api/v1/customer-genome/customers?q=...
GET  /api/v1/customer-genome/products
GET  /api/v1/customer-genome/product-interests
GET  /api/v1/customer-genome/restocks
GET  /api/v1/customer-genome/restocks/{id}/notifications
```

A restock event records the event and notifies the owner. Owner confirmation queues
messages. For a workspace without a live inventory feed, an owner or admin can use
**Restore product → Manage variant stock**. Staff can record consent and add the
customer to the waiting list. The owner can preview a subsequent restock event and
approve delivery. Configure the restock SMTP transport in the backend environment
to send approved email.

Historical CSV import populates the customer and order mirror without
scheduling reviews or sending customer messages. It accepts up to 500 orders per file
and supports corrections with a newer `updated_at`. The scheduled source adapter is
still `StubSource` pending [OD-01](docs/decisions/OD-01.md).
[CSV import guide](docs/future%20implementation/customer-genome-csv-order-import.md)

## Quickstart

Requirements: Docker, Python 3.13+, Node 22+.

```bash
# 1. Infrastructure: Postgres (55432), Redis (56379), Mongo (57017),
#    MailHog (1025/8025), Ollama (11435)
docker compose up -d

# 2. Backend
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env          # then set JWT_SECRET to 32+ random characters
alembic upgrade head          # also creates the restricted xenovarients_app role

# 3. Frontend
cd ../frontend
npm install
npm run dev                   # http://localhost:3000
```

Then start the API and the job worker in separate terminals:

```bash
cd backend && . .venv/bin/activate
uvicorn xenovarients.main:app --host 127.0.0.1 --port 8001 --reload

# second terminal, same venv
xenovarients-worker
```

- API docs: <http://127.0.0.1:8001/api/docs>
- Health: `/health`, `/health/ready`, `/health/dependencies`
- Create the first account at `/signup`; the workspace needs a signed-in session.
- The frontend calls `http://localhost:8001` by default; override with
  `NEXT_PUBLIC_API_BASE`.

Sign in through `localhost`, not `127.0.0.1` — tokens live in `localStorage` and the
origin must stay stable.

## Docker (full stack)

The whole project also runs in containers. Secrets still come from `backend/.env` —
the container URLs (Postgres, Redis, Mongo, Ollama) are set in `docker-compose.yml`.

```bash
docker compose --profile app up -d --build
```

- frontend <http://localhost:3000>, API <http://localhost:8001/api/docs>
- `api` — `docker compose --profile app logs -f api`; it runs `alembic upgrade head` on
  start, so the schema and the `xenovarients_app` role exist before it serves traffic.
- `worker` — the job scheduler; starts only once the API healthcheck passes, so two
  containers never migrate at the same time.
- `frontend` — standalone Next.js build (`output: "standalone"`), non-root, port 3000.

Without a profile, `docker compose up -d` still starts only the infrastructure services
used by the local Python/Node workflow.

`NEXT_PUBLIC_API_BASE` is inlined into the browser bundle at build time, so rebuild the
frontend image after changing where the API lives:

```bash
NEXT_PUBLIC_API_BASE=https://api.example.com docker compose --profile app build frontend
docker compose --profile app up -d frontend
```

Images are `backend/Dockerfile` (API and worker share it) and `frontend/Dockerfile`.
Neither terminates TLS; put a reverse proxy in front of ports 8001 and 3000 for a real
deployment, and keep `backend/.env` out of the image (it is in `.dockerignore`).

## Deployment (single host)

The `deploy/` overlay turns this compose project into a single-origin deployment:
`deploy/docker-compose.override.yml` switches `api`/`worker` to production settings and
adds nginx, and `deploy/nginx.conf` serves the frontend at `/` and the API at `/api/`
(plus `/health` and the `/mcp/` servers) from the same host. Because the browser only
ever talks to one origin, the API's loopback-only CORS allowlist is never consulted
and no application setting has to change.

```bash
cp backend/.env.example backend/.env    # then set JWT_SECRET to 32+ random characters

docker compose -f docker-compose.yml -f deploy/docker-compose.override.yml \
  --profile app up -d --build
```

- Run it from the repository root: the overlay's `./deploy/nginx.conf` bind mount
  resolves against the project directory, which is the directory of the first compose
  file.
- Only port 80 is published. nginx proxies to `frontend:3000` and `api:8001` over the
  compose network, so the API is not reachable directly, and it resolves those
  upstreams per request through Docker's DNS, so it starts even while a service is
  still coming up.
- `api` and `worker` run with `ENVIRONMENT=production` and `DEBUG=false`; secrets still
  come from `backend/.env` (`JWT_SECRET`, provider keys), and container URLs come from
  `docker-compose.yml`.
- `NEXT_PUBLIC_API_BASE` is inlined into the browser bundle, so it is fixed at build
  time. The overlay leaves it **empty**, which means "same origin": the bundle calls
  `/api/v1/...` relative to whatever host served the page, so one image works behind the
  bare IP, a tunnel, or a future domain with no rebuild. Only set it when the API is on a
  different origin from the site:

  ```bash
  NEXT_PUBLIC_API_BASE=https://api.example.com \
    docker compose -f docker-compose.yml -f deploy/docker-compose.override.yml \
    --profile app build frontend
  ```

- The base file still publishes the infrastructure ports (Postgres 55432, Redis 56379,
  Mongo 57017, MailHog, Ollama). On an internet-facing host, drop those mappings or
  keep the host firewall closed to them.
- nginx speaks plain HTTP on port 80 and does not terminate TLS. Put a TLS terminator
  in front of it for a real domain and allow the matching inbound TCP port; sessions
  live in `localStorage`, so the origin must stay stable.
- If the provider's security list still blocks port 80, the stack is reachable through a
  Cloudflare quick tunnel without changing any cloud setting. The URL changes on every
  restart, so treat it as a stopgap until the inbound rule exists:

  ```bash
  cloudflared tunnel --url http://localhost:80 --no-autoupdate
  ```
- Pushes to `master` deploy this on their own once CI is green
  ([`deploy.yml`](.github/workflows/deploy.yml)); the command above is the same
  sequence run by hand, and is what the workflow does on the host.

Check it, then create the first account at `/signup`:

```bash
curl http://127.0.0.1/health/ready    # {"status":"ok","database":"ok"}
curl -I http://127.0.0.1/             # 200, the frontend
```

## MCP servers

The seven read-only MCP servers are an optional extra: `pip install -e ".[mcp]"`. Without
it the API is unchanged; with it, six of them are mounted inside the API process at
`/mcp/<server>` — `customer_genome`, `restock`, `reviews`, `meta_ads`, `sourcing`,
`analytics` — over Streamable HTTP, using the same `Authorization: Bearer …` and
`X-Business-Id` headers as the API. The seventh runs over stdio and takes its tenant
from the environment:

```bash
XENODESK_BUSINESS_ID=<business uuid> python -m xenovarients.platform.mcp.faq_server
```

Every tool is read-only: they preview, compute or report, and never write.

Four tools can add an **optional** third-party MCP source on top of the local answer:
`list_sendable_batches`/`get_batch_status` (outbound gateway),
`get_enriched_demand` (demand signal), `get_social_sentiment` (social listening) and
`export_snapshot` (export destination). Each is disabled until its URL is set
(`MCP_<SOURCE>_URL` in `backend/.env`); while unconfigured the tool answers
`available: false` with `reason: "not_configured"` and the local data is unchanged.
`export_snapshot` builds the snapshot but never pushes it — writing to a destination
stays an owner action. See
[`docs/future implementation/future-mcp-plan.md`](docs/future%20implementation/future-mcp-plan.md).

## Configuration

All settings come from the environment (`backend/.env`, see
[`backend/.env.example`](backend/.env.example)). There are no secret defaults:
`JWT_SECRET` is required and must be at least 32 characters.

Two database URLs are intentional:

- `DATABASE_URL` — the app connects as `xenovarients_app`, a non-owner role that is
  subject to Row Level Security.
- `MIGRATION_DATABASE_URL` — Alembic connects as the schema owner, which alone has
  DDL rights.

Provider keys (Meta, SMS, email, hosted LLM) are optional and left empty until the
matching feature is enabled.

## Development checks

```bash
cd backend
pip install -e ".[dev,mcp]"
ruff check xenovarients tests
pytest tests/unit -q -m "not integration"  # no services needed
pytest -q                     # full suite, needs Postgres + Redis

cd ../frontend
npx tsc --noEmit
npm run build
```

## CI/CD

Two workflows live in [`.github/workflows/`](.github/workflows).

**`ci.yml`** runs on every push to `master` and every pull request, and cancels runs
superseded by a newer push:

| Job | What it proves |
| :--- | :--- |
| Backend — lint and unit tests | `ruff` is clean and the fast suite passes with no services running |
| Backend — integration tests | `pgvector/pgvector:pg16` and `redis:7-alpine` service containers. `alembic upgrade head` creates the schema and app role, then the full backend suite runs against real services. |
| Frontend — typecheck and build | `npm ci`, the production dependency audit, `tsc --noEmit` and `next build` |
| Images — build and compose validation | both Dockerfiles build, and the production overlay passes `docker compose config` |

**`deploy.yml`** deploys after a green `ci.yml` run on `master`, or on manual dispatch.
It fetches `origin/master`, resets the host checkout, rebuilds and restarts the stack
with the overlay, then waits for `/health/ready` on the host and on the public origin. A
health check that does not pass fails the run and prints the API and nginx log tails.

Repository secrets:

| Secret | Purpose |
| :--- | :--- |
| `DEPLOY_HOST` | Hostname or IP of the server |
| `DEPLOY_USER` | SSH user (needs `docker` group membership) |
| `DEPLOY_SSH_KEY` | Private key for that user |
| `DEPLOY_PATH` | Optional checkout path, default `~/xenodesk` |

The host needs `git`, Docker and the compose plugin, and `DEPLOY_PATH` must be a clone
of this repository whose `origin` the deploy user can fetch — the public HTTPS URL needs
no credentials. `backend/.env` is untracked, so the deploy's `git reset --hard` leaves it
in place; if the path currently holds an unpacked copy rather than a clone, move it
aside, clone once and copy `backend/.env` back:

```bash
git clone <this repository> ~/xenodesk && mv ~/old-copy/backend/.env ~/xenodesk/backend/.env
```

`ssh-keyscan` records the host key on first use; if you would rather pin it, add a
`DEPLOY_KNOWN_HOSTS` secret and append that instead of the `ssh-keyscan` line.

Two checks are deliberately not gates yet: `mypy` is configured strict in
`backend/pyproject.toml` but the code does not pass it (18 errors in `xenovarients`,
26 with tests), and `npm run lint` fails under Next 16, which removed `next lint`
(it now reads `lint` as a directory). Adding either today would only create a
permanently red job.

## Layout

```
backend/
  xenovarients/
    api/           routers: auth, sourcing, genome, reviews, ads, workspace, …
    models/        SQLAlchemy models (tenant-scoped by default)
    platform/      adapters and pure logic: market/, source/, llm/, vector/, …
    jobs/          job runner, handlers and the worker entrypoint
    db/            session, tenant filter, RLS binding
  alembic/         migrations (owner role, RLS policies, app-role grants)
  tests/           unit (no services) and integration (live services)
frontend/
  src/app/         routes
  src/components/  screens, including SourcingWorkspace (onboarding + research)
  src/styles/      one global stylesheet
deploy/            production overlay: compose override and the nginx single-origin config
docs/              PRD, TRD, ERD, architecture, runbook and feature specs
```

## Known limitations

- **Google Trends and Daraz are unofficial endpoints.** They are free but can change
  shape or rate-limit; the UI reports that honestly instead of guessing. A persistent
  429 is retried once, then surfaced. Both live behind small adapters
  (`platform/market/trends.py`, `daraz.py`) so a licensed provider can replace them.
- **Daraz's `robots.txt` disallows `/catalog/`.** The adapter makes one polite request
  per research run, but commercial use needs a licensed data vendor or a partner
  agreement behind the same `fetch_listings()` interface.
- **No supplier cost, landed price, customs duty or certification.** The module says
  "not assessed" rather than estimating them.
- **Merchant order imports use CSV.** A live connector and scheduled merchant sync
  depend on OD-01. Variant inventory comes from the inventory source.

## Documentation

- [`docs/Project.md`](docs/Project.md) — consolidated product requirements
- [`docs/TRD.md`](docs/TRD.md) — technical requirements
- [`docs/SYSTEM_DESIGN.md`](docs/SYSTEM_DESIGN.md) — architecture and data design
- [`docs/xenovarients_features_structure_and_user_workflow.md`](docs/xenovarients_features_structure_and_user_workflow.md) — feature specs and journeys
- [`docs/OPERATIONS_RUNBOOK.md`](docs/OPERATIONS_RUNBOOK.md) — running and troubleshooting
