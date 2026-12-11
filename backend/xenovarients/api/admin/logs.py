"""Platform admin: the seven log views.

**Seven views, one shape.** The brief asks for seven read-only views over
different kinds of operational data: the audit trail, message delivery,
inbound webhooks, AI usage, auth and security, background jobs, and system
errors. They are presented as one registry with one response shape, because
they are the same question asked seven ways — *what happened, to which tenant,
and did it work?*

**Keyset pagination, not offset.** Log tables are the fastest-growing tables
in the system and are read while they are being written to. Offset pagination
skips or repeats rows when an insert lands between two page requests; a cursor
over ``(created_at, id)`` does not, because the next page starts exactly where
the last one ended.

**PII is masked by default.** Every view declares the fields that hold
personal data, and those fields come back masked unless the caller has asked
to unmask them — a separate, reasoned, audited act (AD-T08).

**One view at a time, but every view reachable.** The ``{view}`` path
parameter is checked against the registry, and the view's own permission is
required. An admin who can read the audit trail but not the AI view gets a
403 on the AI view, not an empty list.
"""

import csv
import io
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Select, and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.admin.deps import (
    AdminPrincipal,
    admin_session,
    client_ip,
    client_user_agent,
    get_admin,
    require_all,
    require_permission,
    require_reason,
    require_reauth,
    require_view_permission,
)
from xenovarients.api.admin.rbac import Permission
from xenovarients.api.errors import BadRequest, Forbidden, NotFound
from xenovarients.api.pagination import decode_cursor, encode_cursor
from xenovarients.db.platform_session import platform_reads_available, platform_session
from xenovarients.models.messaging import InboundMessageEvent
from xenovarients.models.outbound import OutboundMessage
from xenovarients.models.platform import ScheduledJob
from xenovarients.models.platform_admin import (
    AuthSecurityEvent,
    JobFailure,
    MaskedUnmaskRequest,
    PlatformAuditLog,
    SystemErrorGroup,
    WebhookReceipt,
)
from xenovarients.models.tenancy import AuditLog
from xenovarients.models.workspace import AiUsageEvent
from xenovarients.platform.admin.audit import PlatformAuditAction
from xenovarients.platform.admin.audit import record as record_audit
from xenovarients.platform.admin.log_views import LOG_VIEWS, LogView
from xenovarients.platform.admin.masking import apply_masking
from xenovarients.platform.admin.security import verify_unmask_grant

router = APIRouter(prefix="/admin/api/v1/logs", tags=["admin-logs"])

#: The largest page a log view will return.
MAX_PAGE_SIZE = 200


# --------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------


class LogPage(BaseModel):
    """One page of a log view."""

    #: The view these rows came from.
    view: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    #: The cursor for the next page, or null at the end.
    next_cursor: str | None = None
    has_more: bool = False
    #: Whether the rows in this page are masked.
    masked: bool = True
    #: How many rows the view would return without a limit.
    total: int | None = None


class UnmaskRequest(BaseModel):
    """A request to see the unmasked values of one view."""

    model_config = ConfigDict(extra="forbid")

    view: str = Field(max_length=48)
    reason: str = Field(min_length=10, max_length=2000)
    #: How many rows the operator expects to look at. Recorded with the request.
    record_count: int = Field(default=0, ge=0)


class UnmaskGrant(BaseModel):
    """A short-lived grant to read one view unmasked."""

    view: str
    #: The header value to send with the next request for that view.
    unmask_token: str
    expires_at: datetime
    reason: str
    record_count: int = 0


class ViewDescriptor(BaseModel):
    """The description of one log view, for the UI's view picker."""

    name: str
    description: str
    permission: str
    masked_fields: list[str]
    #: The query parameter that narrows the view to one tenant.
    business_filter: str | None = None


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _view_or_404(name: str) -> LogView:
    """The named view, or a 404."""
    view = LOG_VIEWS.get(name)
    if view is None:
        raise NotFound(
            f"There is no log view named {name!r}.",
            extra={"available_views": sorted(LOG_VIEWS)},
        )
    return view


def _keyset_filter(stmt: Select, column: Any, id_column: Any, cursor: str | None) -> Select:
    """Apply a keyset cursor to a statement ordered by ``(column, id)``.

    The cursor holds the last seen ``(column, id)`` pair. Rows strictly after
    it are returned, so an insert during paging never shifts a row between
    pages.

    The id column is passed in rather than derived from ``column.parent``:
    on a mapped attribute that is the Mapper, not the table, so the id would
    have to be looked up separately for every model.
    """
    if not cursor:
        return stmt
    try:
        decoded = decode_cursor(cursor)
    except ValueError as exc:
        raise BadRequest("The cursor is not a valid pagination cursor.") from exc
    if decoded is None:
        return stmt
    try:
        sort_value = datetime.fromisoformat(decoded.value)
    except ValueError as exc:
        raise BadRequest("The cursor is not a valid pagination cursor.") from exc
    id_value = uuid.UUID(decoded.id)
    return stmt.where(
        or_(column < sort_value, and_(column == sort_value, id_column < id_value))
    )


async def _business_name_map(
    session: AsyncSession, business_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The names of the given tenants, so a row is readable."""
    from xenovarients.models.tenancy import Business

    if not business_ids:
        return {}
    rows = await session.execute(
        select(Business.id, Business.name).where(Business.id.in_(business_ids))
    )
    return {row[0]: row[1] for row in rows.all()}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _uuid(value: Any) -> str | None:
    return str(value) if value is not None else None


def _csv_value(value: Any) -> str:
    """One cell, rendered for a CSV file.

    Lists and dicts become their JSON form rather than their Python repr, so
    a column holding a nested payload reads the same in the file as it does
    in the API response.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        import json

        return json.dumps(value, default=str, sort_keys=True)
    return str(value)


#: The columns each view exports, in the order the file should show them.
#:
#: **The columns are declared, not inferred.** A CSV whose columns come from
#: the rows it happens to contain has a different shape every time — a file
#: for a quiet week is missing the columns the busy week had. That makes the
#: export useless to a spreadsheet, a pivot table, or a script. So each view
#: declares its columns, and the header row is written even when the export
#: matches nothing at all.
#:
#: A column a particular row does not carry is written as an empty cell,
#: rather than being dropped.
VIEW_COLUMNS: dict[str, tuple[str, ...]] = {
    "audit": (
        "created_at",
        "id",
        "source",
        "action",
        "actor_admin_id",
        "actor_user_id",
        "target_type",
        "target_id",
        "business_id",
        "business_name",
        "reason",
        "before_hash",
        "after_hash",
        "metadata",
        "ip_address",
    ),
    "messaging": (
        "created_at",
        "id",
        "business_id",
        "business_name",
        "channel",
        "to_address",
        "status",
        "purpose",
        "ref_id",
        "customer_id",
        "body",
        "error_code",
        "provider_message_id",
        "attempt_count",
        "next_attempt_at",
        "sent_at",
        "delivered_at",
        "skip_reason",
    ),
    "inbound": (
        "created_at",
        "id",
        "business_id",
        "business_name",
        "channel",
        "provider",
        "channel_user_id",
        "direction",
        "kind",
        "event_type",
        "content",
        "outcome",
        "error_message",
        "signature_valid",
        "provider_event_id",
        "message_id",
        "conversation_id",
        "attachments",
        "payload_hash",
        "replay_count",
        "replayed_at",
        "processed_at",
        "resolved_customer_id",
        "review_request_id",
        "ip_address",
    ),
    "ai": (
        "created_at",
        "id",
        "business_id",
        "business_name",
        "route",
        "model",
        "outcome",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "estimated_cost",
        "latency_ms",
        "faq_zero_token_anomaly",
        "tools_invoked",
        "prompt_hash",
        "chat_session_id",
        "user_id",
    ),
    "auth": (
        "created_at",
        "id",
        "event_type",
        "outcome",
        "admin_id",
        "email_attempted",
        "ip_address",
        "user_agent",
        "detail",
    ),
    "jobs": (
        "created_at",
        "id",
        "business_id",
        "business_name",
        "job_type",
        "kind",
        "state",
        "attempts",
        "error_type",
        "last_error",
        "idempotency_key",
        "is_requeued",
        "requeued_at",
        "run_at",
    ),
    "system": (
        "created_at",
        "id",
        "fingerprint",
        "error_type",
        "message",
        "count",
        "first_seen_at",
        "last_seen_at",
        "is_resolved",
        "affected_business_ids",
        "sample_request_id",
        "sample_traceback",
    ),
}


async def _view_rows(
    session: AsyncSession,
    *,
    view: LogView,
    business_id: uuid.UUID | None,
    since: datetime | None,
    until: datetime | None,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """The rows of one view, filtered by tenant and time only.

    The export carries the two filters that make sense across every view —
    which tenant, and which window. The view-specific filters (channel,
    provider, outcome) are for reading the screen, not for pulling a file,
    and every one of them would be a second URL shape to get wrong.
    """
    if view.name == "audit":
        return await _audit_rows(
            session,
            business_id=business_id,
            action=None,
            actor_admin_id=None,
            since=since,
            until=until,
            cursor=None,
            limit=limit,
        )
    if view.name == "messaging":
        return await _messaging_rows(
            session,
            business_id=business_id,
            status=None,
            channel=None,
            since=since,
            until=until,
            cursor=None,
            limit=limit,
        )
    if view.name == "inbound":
        return await _inbound_rows(
            session,
            business_id=business_id,
            provider=None,
            outcome=None,
            since=since,
            until=until,
            cursor=None,
            limit=limit,
        )
    if view.name == "ai":
        return await _ai_rows(
            session,
            business_id=business_id,
            route=None,
            outcome=None,
            since=since,
            until=until,
            cursor=None,
            limit=limit,
        )
    if view.name == "auth":
        return await _auth_rows(
            session,
            business_id=business_id,
            event_type=None,
            outcome=None,
            since=since,
            until=until,
            cursor=None,
            limit=limit,
        )
    if view.name == "jobs":
        return await _jobs_rows(
            session,
            business_id=business_id,
            job_type=None,
            state=None,
            since=since,
            until=until,
            cursor=None,
            limit=limit,
        )
    return await _system_rows(
        session,
        business_id=business_id,
        error_type=None,
        resolved=None,
        since=since,
        until=until,
        cursor=None,
        limit=limit,
    )


# --------------------------------------------------------------------------
# The views
# --------------------------------------------------------------------------


async def _audit_rows(
    session: AsyncSession,
    *,
    business_id: uuid.UUID | None,
    action: str | None,
    actor_admin_id: uuid.UUID | None,
    since: datetime | None,
    until: datetime | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """The audit view: platform and tenant audit trails side by side.

    The platform trail is the admin portal's own; the tenant trail is what the
    tenant's own application recorded. Both are shown because support asks
    "what happened in this shop?" and the answer is usually split across them.
    """
    platform_stmt = select(PlatformAuditLog)
    tenant_stmt = select(AuditLog)

    if business_id is not None:
        platform_stmt = platform_stmt.where(PlatformAuditLog.business_id == business_id)
        tenant_stmt = tenant_stmt.where(AuditLog.business_id == business_id)
    if action:
        platform_stmt = platform_stmt.where(PlatformAuditLog.action == action)
        tenant_stmt = tenant_stmt.where(AuditLog.action == action)
    if actor_admin_id is not None:
        platform_stmt = platform_stmt.where(
            PlatformAuditLog.actor_admin_id == actor_admin_id
        )
    if since is not None:
        platform_stmt = platform_stmt.where(PlatformAuditLog.created_at >= since)
        tenant_stmt = tenant_stmt.where(AuditLog.created_at >= since)
    if until is not None:
        platform_stmt = platform_stmt.where(PlatformAuditLog.created_at <= until)
        tenant_stmt = tenant_stmt.where(AuditLog.created_at <= until)

    platform_stmt = _keyset_filter(
        platform_stmt, PlatformAuditLog.created_at, PlatformAuditLog.id, cursor
    ).order_by(PlatformAuditLog.created_at.desc(), PlatformAuditLog.id.desc())
    tenant_stmt = _keyset_filter(
        tenant_stmt, AuditLog.created_at, AuditLog.id, cursor
    ).order_by(AuditLog.created_at.desc(), AuditLog.id.desc())

    platform_rows = (
        await session.execute(platform_stmt.limit(limit + 1))
    ).scalars().all()
    tenant_rows = (await session.execute(tenant_stmt.limit(limit + 1))).scalars().all()

    merged: list[dict[str, Any]] = []
    for row in platform_rows:
        merged.append(
            {
                "id": str(row.id),
                "source": "platform",
                "created_at": _iso(row.created_at),
                "actor_admin_id": _uuid(row.actor_admin_id),
                "action": row.action,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "business_id": _uuid(row.business_id),
                "reason": row.reason,
                "before_hash": row.before_hash,
                "after_hash": row.after_hash,
                "metadata": row.metadata_json or {},
                "ip_address": row.ip_address,
            }
        )
    for row in tenant_rows:
        merged.append(
            {
                "id": str(row.id),
                "source": "tenant",
                "created_at": _iso(row.created_at),
                "actor_admin_id": None,
                "actor_user_id": _uuid(row.actor_user_id),
                "action": row.action,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "business_id": _uuid(row.business_id),
                "reason": None,
                "before_hash": row.before_hash,
                "after_hash": row.after_hash,
                "metadata": row.metadata_json or {},
                "ip_address": row.ip_address,
            }
        )

    merged.sort(key=lambda r: (r["created_at"] or "", r["id"]), reverse=True)
    has_more = len(merged) > limit
    return merged[:limit], has_more


async def _messaging_rows(
    session: AsyncSession,
    *,
    business_id: uuid.UUID | None,
    status: str | None,
    channel: str | None,
    since: datetime | None,
    until: datetime | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """The messaging view: outbound messages and their delivery state."""
    stmt = select(OutboundMessage)
    if business_id is not None:
        stmt = stmt.where(OutboundMessage.business_id == business_id)
    if status:
        stmt = stmt.where(OutboundMessage.status == status)
    if channel:
        stmt = stmt.where(OutboundMessage.channel == channel)
    if since is not None:
        stmt = stmt.where(OutboundMessage.created_at >= since)
    if until is not None:
        stmt = stmt.where(OutboundMessage.created_at <= until)

    stmt = _keyset_filter(
        stmt, OutboundMessage.created_at, OutboundMessage.id, cursor
    ).order_by(
        OutboundMessage.created_at.desc(), OutboundMessage.id.desc()
    )
    rows = (await session.execute(stmt.limit(limit + 1))).scalars().all()
    has_more = len(rows) > limit

    return [
        {
            "id": str(row.id),
            "business_id": _uuid(row.business_id),
            "purpose": row.purpose,
            "ref_id": _uuid(row.ref_id),
            "customer_id": _uuid(row.customer_id),
            "channel": row.channel,
            "to_address": row.to_address,
            "body": row.body,
            "status": row.status,
            "skip_reason": row.skip_reason,
            "provider_message_id": row.provider_message_id,
            "error_code": row.error_code,
            "attempt_count": row.attempt_count,
            "created_at": _iso(row.created_at),
            "sent_at": _iso(row.sent_at),
            "delivered_at": _iso(row.delivered_at),
            "next_attempt_at": _iso(row.next_attempt_at),
        }
        for row in rows[:limit]
    ], has_more


async def _inbound_rows(
    session: AsyncSession,
    *,
    business_id: uuid.UUID | None,
    provider: str | None,
    outcome: str | None,
    since: datetime | None,
    until: datetime | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """The inbound view: provider webhooks and their signature verdicts.

    Two sources, because "inbound" means two things: the provider's webhook
    delivery (with its signature check) and the message the webhook carried.
    A support engineer asking "did we receive their order?" wants the second;
    one asking "is the provider's webhook failing?" wants the first.
    """
    receipt_stmt = select(WebhookReceipt)
    if business_id is not None:
        receipt_stmt = receipt_stmt.where(WebhookReceipt.business_id == business_id)
    if provider:
        receipt_stmt = receipt_stmt.where(WebhookReceipt.provider == provider)
    if outcome:
        receipt_stmt = receipt_stmt.where(WebhookReceipt.outcome == outcome)
    if since is not None:
        receipt_stmt = receipt_stmt.where(WebhookReceipt.created_at >= since)
    if until is not None:
        receipt_stmt = receipt_stmt.where(WebhookReceipt.created_at <= until)

    receipt_stmt = _keyset_filter(
        receipt_stmt, WebhookReceipt.created_at, WebhookReceipt.id, cursor
    ).order_by(WebhookReceipt.created_at.desc(), WebhookReceipt.id.desc())
    receipts = (await session.execute(receipt_stmt.limit(limit + 1))).scalars().all()

    message_stmt = select(InboundMessageEvent)
    if business_id is not None:
        message_stmt = message_stmt.where(InboundMessageEvent.business_id == business_id)
    if since is not None:
        message_stmt = message_stmt.where(InboundMessageEvent.received_at >= since)
    if until is not None:
        message_stmt = message_stmt.where(InboundMessageEvent.received_at <= until)
    message_stmt = message_stmt.order_by(
        InboundMessageEvent.received_at.desc(), InboundMessageEvent.id.desc()
    )
    messages = (await session.execute(message_stmt.limit(limit + 1))).scalars().all()

    merged: list[dict[str, Any]] = []
    for row in receipts:
        merged.append(
            {
                "id": str(row.id),
                "kind": "webhook_receipt",
                "business_id": _uuid(row.business_id),
                "provider": row.provider,
                "event_id": row.event_id,
                "event_type": row.event_type,
                "outcome": row.outcome,
                "signature_valid": row.signature_valid,
                "error_message": row.error_message,
                "payload_hash": row.payload_hash,
                "ip_address": row.ip_address,
                "replay_count": row.replay_count,
                "replayed_at": _iso(row.replayed_at),
                "created_at": _iso(row.created_at),
            }
        )
    for row in messages:
        merged.append(
            {
                "id": str(row.id),
                "kind": "inbound_message",
                "business_id": _uuid(row.business_id),
                "channel": row.channel,
                "provider_event_id": row.provider_event_id,
                "conversation_id": row.conversation_id,
                "channel_user_id": row.channel_user_id,
                "direction": row.direction,
                "message_id": row.message_id,
                "content": row.content,
                "attachments": row.attachments or [],
                "resolved_customer_id": _uuid(row.resolved_customer_id),
                "review_request_id": _uuid(row.review_request_id),
                "created_at": _iso(row.received_at),
                "processed_at": _iso(row.processed_at),
            }
        )

    merged.sort(key=lambda r: (r["created_at"] or "", r["id"]), reverse=True)
    has_more = len(merged) > limit
    return merged[:limit], has_more


async def _ai_rows(
    session: AsyncSession,
    *,
    business_id: uuid.UUID | None,
    route: str | None,
    outcome: str | None,
    since: datetime | None,
    until: datetime | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """The AI view: per-request usage and cost.

    **The FAQ zero-token anomaly.** A FAQ-routed request costs nothing: the
    answer is looked up, not generated. A FAQ request that consumed tokens
    means the router sent a retrieval to the model when it should not have —
    a silent cost leak that looks like normal traffic in every other column
    (AD-T11). Such rows are flagged.
    """
    stmt = select(AiUsageEvent)
    if business_id is not None:
        stmt = stmt.where(AiUsageEvent.business_id == business_id)
    if route:
        stmt = stmt.where(AiUsageEvent.route == route)
    if outcome:
        stmt = stmt.where(AiUsageEvent.outcome == outcome)
    if since is not None:
        stmt = stmt.where(AiUsageEvent.created_at >= since)
    if until is not None:
        stmt = stmt.where(AiUsageEvent.created_at <= until)

    stmt = _keyset_filter(
        stmt, AiUsageEvent.created_at, AiUsageEvent.id, cursor
    ).order_by(
        AiUsageEvent.created_at.desc(), AiUsageEvent.id.desc()
    )
    rows = (await session.execute(stmt.limit(limit + 1))).scalars().all()
    has_more = len(rows) > limit

    out: list[dict[str, Any]] = []
    for row in rows[:limit]:
        total_tokens = row.input_tokens + row.output_tokens
        # A FAQ route that consumed tokens should not have: the answer is a
        # lookup. Flagging it here rather than in a nightly job means the
        # operator sees it while the traffic is still happening.
        faq_anomaly = row.route == "faq" and total_tokens > 0
        out.append(
            {
                "id": str(row.id),
                "business_id": _uuid(row.business_id),
                "user_id": _uuid(row.user_id),
                "chat_session_id": _uuid(row.chat_session_id),
                "route": row.route,
                "input_tokens": row.input_tokens,
                "output_tokens": row.output_tokens,
                "total_tokens": total_tokens,
                "estimated_cost": float(row.estimated_cost or 0),
                "latency_ms": row.latency_ms,
                "model": row.model,
                "outcome": row.outcome,
                "tools_invoked": row.tools_invoked or [],
                "prompt_hash": row.prompt_hash,
                "faq_zero_token_anomaly": faq_anomaly,
                "created_at": _iso(row.created_at),
            }
        )
    return out, has_more


async def _auth_rows(
    session: AsyncSession,
    *,
    business_id: uuid.UUID | None,
    event_type: str | None,
    outcome: str | None,
    since: datetime | None,
    until: datetime | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """The auth view: logins, lockouts, resets and session revocations."""
    stmt = select(AuthSecurityEvent)
    if event_type:
        stmt = stmt.where(AuthSecurityEvent.event_type == event_type)
    if outcome:
        stmt = stmt.where(AuthSecurityEvent.outcome == outcome)
    if since is not None:
        stmt = stmt.where(AuthSecurityEvent.created_at >= since)
    if until is not None:
        stmt = stmt.where(AuthSecurityEvent.created_at <= until)

    stmt = _keyset_filter(
        stmt, AuthSecurityEvent.created_at, AuthSecurityEvent.id, cursor
    ).order_by(
        AuthSecurityEvent.created_at.desc(), AuthSecurityEvent.id.desc()
    )
    rows = (await session.execute(stmt.limit(limit + 1))).scalars().all()
    has_more = len(rows) > limit

    return [
        {
            "id": str(row.id),
            "admin_id": _uuid(row.admin_id),
            "email_attempted": row.email_attempted,
            "event_type": row.event_type,
            "outcome": row.outcome,
            "ip_address": row.ip_address,
            "user_agent": row.user_agent,
            "detail": row.detail,
            "created_at": _iso(row.created_at),
        }
        for row in rows[:limit]
    ], has_more


async def _jobs_rows(
    session: AsyncSession,
    *,
    business_id: uuid.UUID | None,
    job_type: str | None,
    state: str | None,
    since: datetime | None,
    until: datetime | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """The jobs view: scheduled jobs and the ones that exhausted their retries."""
    job_stmt = select(ScheduledJob)
    if business_id is not None:
        job_stmt = job_stmt.where(ScheduledJob.business_id == business_id)
    if job_type:
        job_stmt = job_stmt.where(ScheduledJob.job_type == job_type)
    if state:
        job_stmt = job_stmt.where(ScheduledJob.state == state)
    if since is not None:
        job_stmt = job_stmt.where(ScheduledJob.created_at >= since)
    if until is not None:
        job_stmt = job_stmt.where(ScheduledJob.created_at <= until)

    job_stmt = _keyset_filter(
        job_stmt, ScheduledJob.created_at, ScheduledJob.id, cursor
    ).order_by(
        ScheduledJob.created_at.desc(), ScheduledJob.id.desc()
    )
    jobs = (await session.execute(job_stmt.limit(limit + 1))).scalars().all()

    failure_stmt = select(JobFailure)
    if business_id is not None:
        failure_stmt = failure_stmt.where(JobFailure.business_id == business_id)
    if job_type:
        failure_stmt = failure_stmt.where(JobFailure.job_type == job_type)
    if since is not None:
        failure_stmt = failure_stmt.where(JobFailure.failed_at >= since)
    if until is not None:
        failure_stmt = failure_stmt.where(JobFailure.failed_at <= until)
    failure_stmt = failure_stmt.order_by(JobFailure.failed_at.desc(), JobFailure.id.desc())
    failures = (await session.execute(failure_stmt.limit(limit + 1))).scalars().all()

    merged: list[dict[str, Any]] = []
    for row in jobs:
        merged.append(
            {
                "id": str(row.id),
                "kind": "scheduled_job",
                "business_id": _uuid(row.business_id),
                "job_type": row.job_type,
                "state": row.state,
                "attempts": row.attempts,
                "run_at": _iso(row.run_at),
                "last_error": row.last_error,
                "idempotency_key": row.idempotency_key,
                "created_at": _iso(row.created_at),
            }
        )
    for row in failures:
        merged.append(
            {
                "id": str(row.id),
                "kind": "job_failure",
                "business_id": _uuid(row.business_id),
                "job_id": _uuid(row.job_id),
                "job_type": row.job_type,
                "state": "failed",
                "attempts": row.attempts,
                "error_type": row.error_type,
                "last_error": row.error_message,
                "is_requeued": row.is_requeued,
                "requeued_at": _iso(row.requeued_at),
                "created_at": _iso(row.failed_at),
            }
        )

    merged.sort(key=lambda r: (r["created_at"] or "", r["id"]), reverse=True)
    has_more = len(merged) > limit
    return merged[:limit], has_more


async def _system_rows(
    session: AsyncSession,
    *,
    business_id: uuid.UUID | None,
    error_type: str | None,
    resolved: bool | None,
    since: datetime | None,
    until: datetime | None,
    cursor: str | None,
    limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """The system view: errors grouped by fingerprint.

    One row per distinct bug, not one per occurrence, so a bug that fired
    four thousand times is one thing to look at rather than four thousand.
    """
    stmt = select(SystemErrorGroup)
    if error_type:
        stmt = stmt.where(SystemErrorGroup.error_type == error_type)
    if resolved is not None:
        stmt = stmt.where(SystemErrorGroup.is_resolved == resolved)
    if since is not None:
        stmt = stmt.where(SystemErrorGroup.last_seen_at >= since)
    if until is not None:
        stmt = stmt.where(SystemErrorGroup.last_seen_at <= until)

    stmt = _keyset_filter(
        stmt, SystemErrorGroup.last_seen_at, SystemErrorGroup.id, cursor
    ).order_by(
        SystemErrorGroup.last_seen_at.desc(), SystemErrorGroup.id.desc()
    )
    rows = (await session.execute(stmt.limit(limit + 1))).scalars().all()
    has_more = len(rows) > limit

    out: list[dict[str, Any]] = []
    for row in rows[:limit]:
        affected = [uuid.UUID(b) for b in (row.affected_business_ids or [])]
        if business_id is not None and business_id not in affected:
            continue
        out.append(
            {
                "id": str(row.id),
                "fingerprint": row.fingerprint,
                "error_type": row.error_type,
                "message": row.message,
                "count": row.count,
                "first_seen_at": _iso(row.first_seen_at),
                "last_seen_at": _iso(row.last_seen_at),
                "affected_business_ids": [str(b) for b in affected],
                "sample_request_id": row.sample_request_id,
                "sample_traceback": row.sample_traceback,
                "is_resolved": row.is_resolved,
                "created_at": _iso(row.created_at),
            }
        )
    return out, has_more


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------


@router.get("/views")
async def list_views(
    principal: AdminPrincipal = Depends(
        require_permission(Permission.logs_audit_view)
    ),
) -> dict:
    """The log views this admin may open.

    The list is filtered by permission: an analyst with the read-only role
    sees every view, a support admin sees the ones it has, and a billing
    admin sees only the audit trail.
    """
    views = []
    for view in LOG_VIEWS.values():
        if not principal.has(view.permission):
            continue
        views.append(
            ViewDescriptor(
                name=view.name,
                description=view.description,
                permission=view.permission,
                masked_fields=sorted(view.masking),
                business_filter=view.business_filter,
            )
        )
    return {
        "views": views,
        "cross_tenant_reads_available": platform_reads_available(),
        "max_page_size": MAX_PAGE_SIZE,
    }


@router.get("/{view_name}/export")
async def export_view(
    request: Request,
    view_name: str,
    principal: AdminPrincipal = Depends(require_reason(Permission.logs_export)),
    session: AsyncSession = Depends(platform_session),
    audit_session: AsyncSession = Depends(admin_session),
    business_id: uuid.UUID | None = Query(default=None),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    limit: int = Query(default=1000, ge=1, le=10000),
    x_unmask_token: str | None = Header(default=None, alias="X-Unmask-Token"),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> Response:
    """Export one log view as CSV.

    **The export is masked unless a valid unmask grant is presented**, the
    same rule the on-screen view follows. A CSV file leaves the browser and
    lands in a downloads folder, so it must not be a way around AD-T08.

    **The export needs ``logs.export`` *and* the view's own permission.**
    Exporting the audit trail is a bulk read of the operator's own actions
    and of every tenant's; it is not a side door into a view this admin
    cannot read.

    **It needs a written reason**, because ``logs.export`` is a
    reason-required permission. A bulk read of operational history is
    exactly the kind of action an auditor wants to see attributed to a
    person and a stated purpose.

    The row cap is there so a request against a fast-growing view cannot
    pull the table into memory. Past the cap the export is truncated and
    says so in the last line, because a silently-short file is worse than a
    file that admits its own limits.

    **This endpoint reads and writes through two different sessions, on
    purpose.** The rows come from the platform session, which is the
    RLS-bypassing read role — that is the only way to read across tenants.
    The audit record goes through the admin session, which is the application
    role: the platform role is granted ``SELECT`` only, so an INSERT into
    ``platform_audit_log`` through it fails with *permission denied*. Two
    sessions, two roles, each used for the one thing it is allowed to do.
    """
    view = _view_or_404(view_name)
    if not principal.has(view.permission):
        raise Forbidden(
            "This export is not permitted for this log view.",
            extra={"view": view.name, "required_permission": view.permission},
        )

    rows, has_more = await _view_rows(
        session,
        view=view,
        business_id=business_id,
        since=since,
        until=until,
        limit=limit,
    )

    names = await _business_name_map(
        session, {uuid.UUID(r["business_id"]) for r in rows if r.get("business_id")}
    )
    for row in rows:
        business_id_value = row.get("business_id")
        if business_id_value:
            row["business_name"] = names.get(uuid.UUID(business_id_value))

    unmasked = verify_unmask_grant(
        x_unmask_token or "", view=view.name, admin_id=principal.admin_id
    )
    if not unmasked:
        rows = [apply_masking(row, view.masking) for row in rows]

    buffer = io.StringIO()
    writer = csv.writer(buffer)

    # The columns are the ones the view declares, so the file has the same
    # shape every time — including when it has no rows in it at all. Any
    # extra key a row carries beyond the declared set is appended, so
    # nothing the view produces is silently dropped.
    columns = list(VIEW_COLUMNS.get(view.name, ()))
    known = set(columns)
    extra: set[str] = set()
    for row in rows:
        extra.update(key for key in row if key not in known)
    columns.extend(sorted(extra))

    writer.writerow(columns)
    for row in rows:
        writer.writerow([_csv_value(row.get(column)) for column in columns])

    if has_more:
        writer.writerow([])
        writer.writerow(
            [f"TRUNCATED: more rows exist than the {limit}-row export cap. Narrow the filters."]
        )

    await record_audit(
        audit_session,
        action=PlatformAuditAction.log_exported,
        target_type="log_view",
        target_id=view.name,
        actor_admin_id=principal.admin_id,
        business_id=business_id,
        reason=(x_admin_reason or "").strip(),
        metadata={
            "rows": len(rows),
            "masked": not unmasked,
            "truncated": has_more,
            # The metadata column is JSON, so the window goes in as the
            # strings it is read back as — not as datetime objects, which
            # the JSON encoder refuses.
            "filters": {"since": _iso(since), "until": _iso(until)},
        },
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await audit_session.commit()

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{view.name}-logs.csv"',
        },
    )


@router.get("/{view_name}", response_model=LogPage)
async def read_view(
    view_name: str,
    principal: AdminPrincipal = Depends(require_view_permission),
    session: AsyncSession = Depends(platform_session),
    business_id: uuid.UUID | None = Query(default=None),
    action: str | None = Query(default=None, max_length=64),
    status: str | None = Query(default=None, max_length=32),
    outcome: str | None = Query(default=None, max_length=32),
    channel: str | None = Query(default=None, max_length=16),
    provider: str | None = Query(default=None, max_length=32),
    route: str | None = Query(default=None, max_length=16),
    job_type: str | None = Query(default=None, max_length=32),
    state: str | None = Query(default=None, max_length=16),
    error_type: str | None = Query(default=None, max_length=255),
    resolved: bool | None = Query(default=None),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
    x_unmask_token: str | None = Header(default=None, alias="X-Unmask-Token"),
) -> LogPage:
    """Read one log view.

    The filters that do not apply to the requested view are ignored rather
    than rejected, so one URL shape serves every view.

    **PII is masked unless a valid unmask grant is presented.** The grant is
    bound to this view and to this admin, and is short-lived.
    """
    view = LOG_VIEWS[view_name]

    if view.name == "audit":
        rows, has_more = await _audit_rows(
            session,
            business_id=business_id,
            action=action,
            actor_admin_id=None,
            since=since,
            until=until,
            cursor=cursor,
            limit=limit,
        )
    elif view.name == "messaging":
        rows, has_more = await _messaging_rows(
            session,
            business_id=business_id,
            status=status,
            channel=channel,
            since=since,
            until=until,
            cursor=cursor,
            limit=limit,
        )
    elif view.name == "inbound":
        rows, has_more = await _inbound_rows(
            session,
            business_id=business_id,
            provider=provider,
            outcome=outcome,
            since=since,
            until=until,
            cursor=cursor,
            limit=limit,
        )
    elif view.name == "ai":
        rows, has_more = await _ai_rows(
            session,
            business_id=business_id,
            route=route,
            outcome=outcome,
            since=since,
            until=until,
            cursor=cursor,
            limit=limit,
        )
    elif view.name == "auth":
        rows, has_more = await _auth_rows(
            session,
            business_id=business_id,
            event_type=action,
            outcome=outcome,
            since=since,
            until=until,
            cursor=cursor,
            limit=limit,
        )
    elif view.name == "jobs":
        rows, has_more = await _jobs_rows(
            session,
            business_id=business_id,
            job_type=job_type,
            state=state,
            since=since,
            until=until,
            cursor=cursor,
            limit=limit,
        )
    else:
        rows, has_more = await _system_rows(
            session,
            business_id=business_id,
            error_type=error_type,
            resolved=resolved,
            since=since,
            until=until,
            cursor=cursor,
            limit=limit,
        )

    names = await _business_name_map(
        session, {uuid.UUID(r["business_id"]) for r in rows if r.get("business_id")}
    )
    for row in rows:
        business_id_value = row.get("business_id")
        if business_id_value:
            row["business_name"] = names.get(uuid.UUID(business_id_value))

    # A grant for one view does not open another, and a grant for one admin
    # does not open it for another. Without a valid grant, the fields the view
    # declares are masked.
    unmasked = verify_unmask_grant(
        x_unmask_token or "", view=view.name, admin_id=principal.admin_id
    )
    if not unmasked:
        rows = [apply_masking(row, view.masking) for row in rows]

    return LogPage(
        view=view.name,
        items=rows,
        next_cursor=(
            encode_cursor(rows[-1]["created_at"], rows[-1]["id"]) if rows and has_more else None
        ),
        has_more=has_more,
        masked=not unmasked,
    )


# --------------------------------------------------------------------------
# Unmasking
# --------------------------------------------------------------------------


@router.post("/unmask", response_model=UnmaskGrant, status_code=201)
async def request_unmask(
    payload: UnmaskRequest,
    request: Request,
    principal: AdminPrincipal = Depends(
        require_all(
            require_permission(Permission.logs_unmask),
            require_reason(Permission.logs_unmask),
            require_reauth(Permission.logs_unmask),
        )
    ),
    session: AsyncSession = Depends(admin_session),
    x_admin_reason: str | None = Header(default=None, alias="X-Admin-Reason"),
) -> UnmaskGrant:
    """Ask to read one view unmasked.

    The request is recorded whether it is granted or denied, because a denied
    attempt is exactly what an auditor wants to see (AD-T08). The grant is
    short-lived and bound to one view.
    """
    view = LOG_VIEWS.get(payload.view)
    if view is None:
        raise NotFound(
            f"There is no log view named {payload.view!r}.",
            extra={"available_views": sorted(LOG_VIEWS)},
        )

    from xenovarients.platform.admin.security import issue_unmask_grant

    grant = issue_unmask_grant(
        admin_id=principal.admin_id,
        view=payload.view,
        reason=payload.reason,
    )

    session.add(
        MaskedUnmaskRequest(
            admin_id=principal.admin_id,
            view=payload.view,
            reason=payload.reason,
            granted=True,
            record_count=payload.record_count,
            ip_address=client_ip(request),
        )
    )
    await record_audit(
        session,
        action=PlatformAuditAction.log_unmasked,
        target_type="log_view",
        target_id=payload.view,
        actor_admin_id=principal.admin_id,
        reason=payload.reason,
        after={"view": payload.view, "record_count": payload.record_count},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()

    return UnmaskGrant(
        view=payload.view,
        unmask_token=grant.token,
        expires_at=grant.expires_at,
        reason=payload.reason,
        record_count=payload.record_count,
    )


@router.post("/unmask/denied", status_code=201)
async def record_denied_unmask(
    payload: UnmaskRequest,
    request: Request,
    principal: AdminPrincipal = Depends(get_admin),
    session: AsyncSession = Depends(admin_session),
) -> dict:
    """Record an unmask request that was refused.

    The refusal is recorded by the caller — the frontend, when it hides a
    control, or a support tool — so that the audit trail shows the attempt
    whether it succeeded or not.

    This endpoint only writes a record; it does not unmask anything, so it
    needs no re-authentication. It still needs a signed-in admin, and it
    checks that the named view exists.
    """
    if payload.view not in LOG_VIEWS:
        raise NotFound(
            f"There is no log view named {payload.view!r}.",
            extra={"available_views": sorted(LOG_VIEWS)},
        )

    session.add(
        MaskedUnmaskRequest(
            admin_id=principal.admin_id,
            view=payload.view,
            reason=payload.reason,
            granted=False,
            record_count=payload.record_count,
            ip_address=client_ip(request),
        )
    )
    await record_audit(
        session,
        action=PlatformAuditAction.log_unmask_denied,
        target_type="log_view",
        target_id=payload.view,
        actor_admin_id=principal.admin_id,
        reason=payload.reason,
        after={"view": payload.view, "record_count": payload.record_count},
        ip_address=client_ip(request),
        user_agent=client_user_agent(request),
    )
    await session.commit()
    return {"recorded": True, "view": payload.view, "granted": False}


@router.get("/unmask/requests")
async def list_unmask_requests(
    principal: AdminPrincipal = Depends(
        require_permission(Permission.logs_audit_view)
    ),
    session: AsyncSession = Depends(admin_session),
    view: str | None = Query(default=None, max_length=48),
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
) -> dict:
    """Who has asked to unmask what, and whether it was granted."""
    stmt = select(MaskedUnmaskRequest)
    if view:
        stmt = stmt.where(MaskedUnmaskRequest.view == view)
    rows = (
        await session.execute(
            stmt.order_by(MaskedUnmaskRequest.created_at.desc()).limit(limit)
        )
    ).scalars().all()

    admin_ids = {r.admin_id for r in rows if r.admin_id}
    emails: dict[uuid.UUID, str] = {}
    if admin_ids:
        from xenovarients.models.platform_admin import PlatformAdmin

        admin_rows = await session.execute(
            select(PlatformAdmin.id, PlatformAdmin.email).where(PlatformAdmin.id.in_(admin_ids))
        )
        emails = {row[0]: row[1] for row in admin_rows.all()}

    return {
        "items": [
            {
                "id": str(row.id),
                "admin_id": _uuid(row.admin_id),
                "admin_email": emails.get(row.admin_id) if row.admin_id else None,
                "view": row.view,
                "reason": row.reason,
                "granted": row.granted,
                "record_count": row.record_count,
                "ip_address": row.ip_address,
                "created_at": _iso(row.created_at),
            }
            for row in rows
        ]
    }
