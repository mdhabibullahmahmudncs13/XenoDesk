"""FastAPI application factory."""

from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient

from xenovarients.api import (
    ads,
    auth,
    bubbles,
    events,
    genome,
    genome_import,
    inbox,
    integrations,
    notifications,
    restock,
    review_permissions,
    reviews,
    sourcing,
    webhooks,
    workspace,
)
from xenovarients.api.admin import auth as admin_auth
from xenovarients.api.admin import billing as admin_billing
from xenovarients.api.admin import businesses as admin_businesses
from xenovarients.api.admin import dashboard as admin_dashboard
from xenovarients.api.admin import logs as admin_logs
from xenovarients.api.admin import operations as admin_operations
from xenovarients.api.admin import usage as admin_usage
from xenovarients.api.admin import users as admin_users
from xenovarients.api.errors import register_exception_handlers
from xenovarients.api.idempotency import IdempotencyMiddleware
from xenovarients.api.middleware import RequestContextMiddleware
from xenovarients.core.config import get_settings
from xenovarients.core.logging import configure_logging
from xenovarients.platform.documents.repository import (
    close_mongo_client,
    failed_trace_write_count,
    init_mongo_client,
)
from xenovarients.platform.metrics import render_prometheus
from xenovarients.platform.observability import configure_otel


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    # The MCP servers are an optional extra (``pip install -e ".[mcp]"``). Without it the
    # product is unchanged: same routes, same health checks, no import of the SDK.
    mcp_app = None
    inner_mcp_lifespan = None
    try:
        import mcp.server.mcpserver  # noqa: F401 - presence check for the optional extra
    except ImportError:  # pragma: no cover - depends on the installed extras
        pass
    else:
        from xenovarients.platform.mcp.app import create_mcp_app, mcp_lifespan

        mcp_app = create_mcp_app()
        inner_mcp_lifespan = mcp_lifespan(mcp_app)

    @asynccontextmanager
    async def app_lifespan(fastapi_app: FastAPI) -> Any:
        init_mongo_client()
        try:
            if inner_mcp_lifespan is not None:
                async with inner_mcp_lifespan(fastapi_app):
                    yield
            else:
                yield
        finally:
            await close_mongo_client()

    app = FastAPI(
        lifespan=app_lifespan,
        title="XenoDesk API",
        version="0.1.0",
        description=(
            "Customer Genome · Creator Commerce · Agent Workspace. "
            "All product endpoints are tenant-scoped; business_id is derived from the "
            "access token and never accepted from the request body."
        ),
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )

    # Starlette wraps middleware in reverse order of addition: the last added is the
    # outermost. The idempotency middleware must run *inside* the request context
    # middleware, because it reads the validated Idempotency-Key off the request
    # state that the context middleware sets.
    app.add_middleware(IdempotencyMiddleware)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        # Any loopback origin: the dev frontend is opened as localhost, 127.0.0.1 or [::1]
        # depending on how the server was reached, and a mismatch here shows up in the
        # browser as "Failed to fetch" rather than as a CORS error.
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id", "Idempotent-Replay"],
    )

    register_exception_handlers(app)
    app.include_router(auth.router)
    app.include_router(ads.router)
    app.include_router(workspace.router)
    app.include_router(events.router)
    app.include_router(bubbles.router)
    app.include_router(inbox.router)
    app.include_router(genome.router)
    app.include_router(genome_import.router)
    app.include_router(notifications.router)
    app.include_router(restock.router)
    app.include_router(reviews.router)
    app.include_router(review_permissions.router)
    app.include_router(sourcing.router)
    app.include_router(integrations.router)
    app.include_router(webhooks.router)
    # Platform admin portal. Physically separate prefix, separate audience,
    # separate token type — a tenant token cannot reach these routes.
    app.include_router(admin_auth.router)
    app.include_router(admin_businesses.router)
    app.include_router(admin_users.router)
    app.include_router(admin_billing.router)
    app.include_router(admin_usage.router)
    app.include_router(admin_logs.router)
    app.include_router(admin_dashboard.router)
    app.include_router(admin_operations.router)

    if mcp_app is not None:
        # /mcp/<server> — read-only tools, authenticated by the same bearer token.
        app.mount("/mcp", mcp_app)

    configure_otel(app)

    @app.get("/health", tags=["ops"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    async def metrics() -> Response:
        return Response(
            content=render_prometheus(mongo_trace_failures=failed_trace_write_count()),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.get("/health/ready", tags=["ops"])
    async def ready(response: Response) -> dict[str, str]:
        """Checks the database round-trip. Used by the container healthcheck."""
        from sqlalchemy import text

        from xenovarients.db.session import engine

        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception:  # noqa: BLE001 - readiness reports any connection failure
            response.status_code = 503
            return {"status": "degraded", "database": "unavailable"}
        return {"status": "ok", "database": "ok"}

    @app.get("/health/dependencies", tags=["ops"])
    async def dependencies() -> dict[str, object]:
        """Report optional dependency status without making core readiness fail."""
        from xenovarients.core.config import get_settings
        from xenovarients.platform.realtime import get_redis

        settings = get_settings()
        result: dict[str, object] = {}
        redis = get_redis()
        try:
            await redis.ping()
            result["redis"] = "ok"
        except Exception as exc:  # noqa: BLE001 - dependency status is explicit
            result["redis"] = f"degraded: {type(exc).__name__}"
        finally:
            await redis.aclose()

        mongo: AsyncIOMotorClient[Any] = AsyncIOMotorClient(
            settings.mongo_uri, serverSelectionTimeoutMS=1000
        )
        try:
            await mongo.admin.command("ping")
            result["mongo"] = "ok"
        except Exception as exc:  # noqa: BLE001 - dependency status is explicit
            result["mongo"] = f"degraded: {type(exc).__name__}"
        finally:
            mongo.close()

        try:
            async with httpx.AsyncClient(timeout=1) as client:
                response = await client.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
            response.raise_for_status()
            result["ollama"] = "ok"
        except (httpx.HTTPError, ValueError) as exc:
            result["ollama"] = f"degraded: {type(exc).__name__}"
        return {"status": "ok", "dependencies": result}

    return app


app = create_app()
