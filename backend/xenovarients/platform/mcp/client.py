"""Request-scoped MCP host client for Agent Workspace."""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any

from xenovarients.core.config import get_settings
from xenovarients.platform.metrics import record_mcp_outcome
from xenovarients.platform.observability import trace_span

logger = logging.getLogger("xenovarients.mcp.host")

ALLOWED_HOST_TOOLS: dict[tuple[str, str], tuple[str, ...]] = {
    ("restock", "list_restock_events"): ("product_id", "limit"),
    ("restock", "list_waiting_lists"): ("product_id", "variant_id", "limit"),
    ("restock", "preview_batch"): ("event_id", "template_id"),
    ("sourcing", "get_market_prices"): ("keyword",),
    ("meta_ads", "rank_ads"): ("scope", "limit"),
}


@dataclass(frozen=True)
class McpHostResult:
    """Outcome of a Workspace MCP host invocation."""

    ok: bool
    server: str
    tool: str
    outcome: str
    latency_ms: int
    data: dict[str, Any] | None = None
    error: str | None = None
    detail: str | None = None


def endpoint_url_for(server: str, *, base_url: str | None = None) -> str:
    """Build the exact trailing-slash URL under ``/mcp/<server>/`` from trusted config."""
    root = (base_url or get_settings().mcp_base_url).strip().rstrip("/")
    return f"{root}/{server}/"


def _validate_arguments(
    *,
    server: str,
    tool: str,
    arguments: dict[str, Any],
    input_schema: dict[str, Any] | None,
) -> str | None:
    allowed_keys = set(ALLOWED_HOST_TOOLS[(server, tool)])
    unknown = set(arguments) - allowed_keys
    if unknown:
        return f"Unsupported arguments: {', '.join(sorted(unknown))}."
    if not input_schema:
        return None
    properties = input_schema.get("properties")
    if isinstance(properties, dict):
        schema_unknown = set(arguments) - set(properties)
        if schema_unknown:
            return f"Arguments not in tool schema: {', '.join(sorted(schema_unknown))}."
    required = input_schema.get("required") or []
    missing = [key for key in required if key not in arguments or arguments[key] is None]
    if missing:
        return f"Missing required arguments: {', '.join(missing)}."
    return None


def _parse_tool_payload(result: Any) -> dict[str, Any] | None:
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        return structured
    texts = [
        item.text
        for item in getattr(result, "content", ())
        if isinstance(getattr(item, "text", None), str) and item.text
    ]
    for text in texts:
        try:
            parsed = json.loads(text)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return {"text": "\n".join(texts)} if texts else None


async def call_workspace_tool(
    *,
    server: str,
    tool: str,
    arguments: dict[str, Any] | None = None,
    authorization: str | None,
    business_id: uuid.UUID,
    timeout_seconds: float | None = None,
    transport_override: Any | None = None,
) -> McpHostResult:
    """Discover and call one allowlisted read-only MCP tool with per-request credentials."""
    started = time.monotonic()
    args = dict(arguments or {})

    def _finish(
        *,
        ok: bool,
        outcome: str,
        data: dict[str, Any] | None = None,
        error: str | None = None,
        detail: str | None = None,
    ) -> McpHostResult:
        latency_ms = int((time.monotonic() - started) * 1000)
        record_mcp_outcome(server=server, tool=tool, outcome=outcome)
        logger.info(
            "Workspace MCP call",
            extra={
                "business_id": str(business_id),
                "route": f"mcp:{server}.{tool}",
                "latency_ms": latency_ms,
                "outcome": outcome,
            },
        )
        return McpHostResult(
            ok=ok,
            server=server,
            tool=tool,
            outcome=outcome,
            latency_ms=latency_ms,
            data=data,
            error=error,
            detail=detail,
        )

    if (server, tool) not in ALLOWED_HOST_TOOLS:
        return _finish(
            ok=False,
            outcome="tool_not_allowed",
            error="tool_not_allowed",
            detail=f"Tool '{server}.{tool}' is not on the Workspace allowlist.",
        )

    if not authorization or not authorization.lower().startswith("bearer "):
        return _finish(
            ok=False,
            outcome="unauthenticated",
            error="unauthenticated",
            detail="Authenticated bearer credentials are required for MCP tool calls.",
        )

    try:
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client
        from mcp.shared._httpx_utils import create_mcp_http_client
    except ImportError:
        return _finish(
            ok=False,
            outcome="sdk_unavailable",
            error="sdk_unavailable",
            detail="The optional MCP SDK is not installed.",
        )

    deadline = (
        timeout_seconds
        if timeout_seconds is not None
        else get_settings().mcp_call_timeout_seconds
    )

    with trace_span(
        "workspace.mcp.call",
        {"mcp.server": server, "mcp.tool": tool, "business_id": str(business_id)},
    ) as span:
        try:
            async with asyncio.timeout(deadline):
                headers = {
                    "Authorization": authorization,
                    "X-Business-Id": str(business_id),
                }
                async with contextlib.AsyncExitStack() as stack:
                    if transport_override is not None:
                        transport = transport_override
                    else:
                        http_client = create_mcp_http_client(headers=headers)
                        await stack.enter_async_context(http_client)
                        transport = streamable_http_client(
                            endpoint_url_for(server), http_client=http_client
                        )
                    client = await stack.enter_async_context(
                        Client(transport, read_timeout_seconds=deadline)
                    )
                    discovered = await client.list_tools()
                    matching = next(
                        (item for item in discovered.tools if item.name == tool),
                        None,
                    )
                    if matching is None:
                        if span is not None:
                            span.set_attribute("mcp.outcome", "tool_unavailable")
                        return _finish(
                            ok=False,
                            outcome="tool_unavailable",
                            error="tool_unavailable",
                            detail=f"Server '{server}' did not advertise tool '{tool}'.",
                        )

                    arg_error = _validate_arguments(
                        server=server,
                        tool=tool,
                        arguments=args,
                        input_schema=getattr(matching, "inputSchema", None),
                    )
                    if arg_error is not None:
                        if span is not None:
                            span.set_attribute("mcp.outcome", "invalid_arguments")
                        return _finish(
                            ok=False,
                            outcome="invalid_arguments",
                            error="invalid_arguments",
                            detail=arg_error,
                        )

                    tool_result = await client.call_tool(
                        tool, args, read_timeout_seconds=deadline
                    )
        except TimeoutError:
            if span is not None:
                span.set_attribute("mcp.outcome", "timeout")
            return _finish(
                ok=False,
                outcome="timeout",
                error="timeout",
                detail=f"MCP call to {server}.{tool} timed out after {deadline:.1f}s.",
            )
        except Exception as exc:  # noqa: BLE001
            if span is not None:
                span.set_attribute("mcp.outcome", "transport_error")
            return _finish(
                ok=False,
                outcome="transport_error",
                error="transport_error",
                detail=f"{type(exc).__name__}: {exc}"[:200],
            )

        payload = _parse_tool_payload(tool_result)
        is_error = bool(getattr(tool_result, "isError", False))
        if is_error or (isinstance(payload, dict) and payload.get("ok") is False):
            err_code = (
                str(payload.get("error"))
                if isinstance(payload, dict) and payload.get("error")
                else "tool_refused"
            )
            err_detail = (
                str(payload.get("detail"))
                if isinstance(payload, dict) and payload.get("detail")
                else "MCP tool refused the request."
            )
            if span is not None:
                span.set_attribute("mcp.outcome", "tool_refused")
            return _finish(
                ok=False,
                outcome="tool_refused",
                data=payload,
                error=err_code,
                detail=err_detail,
            )

        if span is not None:
            span.set_attribute("mcp.outcome", "success")
        return _finish(ok=True, outcome="success", data=payload)
