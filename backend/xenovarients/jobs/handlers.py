"""Job handlers.

Each handler does one job type's work. Handlers are registered here so a new job
type is one function — the registry in ``runner.py`` finds it by name.

``retry_delivery`` drives the outbound dispatcher; ``source_sync`` and
``restock_detection`` drives the M1 jobs; ``review_request`` handles due review
requests.
"""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.core.security import decrypt_secret
from xenovarients.jobs.runner import register
from xenovarients.models.outbound import (
    OutboundMessage,
    OutboundPurpose,
    OutboundStatus,
    SkipReason,
)
from xenovarients.models.platform import JobType
from xenovarients.models.restock import BatchState, RestockBatch, RestockEvent
from xenovarients.models.tenancy import Business
from xenovarients.platform import channels
from xenovarients.platform.channels import MessengerAdapter, build_adapters
from xenovarients.platform.eligibility import load_rules
from xenovarients.platform.graph.copurchase import project_business_to_neo4j
from xenovarients.platform.inbound_processing import process_pending_events
from xenovarients.platform.meta_ads_sync import sync_own_ad_insights
from xenovarients.platform.outbound import dispatch_batch
from xenovarients.platform.restock import current_stock, refresh_inventory
from xenovarients.platform.reviews import process_review_request
from xenovarients.platform.scheduler import schedule
from xenovarients.platform.source import StubSource
from xenovarients.platform.sync import sync_customers, sync_orders


@register("retry_delivery")
async def retry_delivery(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Dispatch the outbound messages that are due on each channel.

    The payload names the channels to dispatch; an empty payload means "every
    channel this deployment has an adapter for".
    """
    business_id = payload.get("business_id")
    if business_id is None:
        raise ValueError("retry_delivery needs a business_id in its payload.")

    adapters = build_adapters()
    business = await session.get(Business, UUID(str(business_id)))
    if business is not None and isinstance(business.settings, dict):
        token = decrypt_secret(business.settings.get("meta_page_access_token"))
        if token:
            adapters["messenger"] = MessengerAdapter(page_access_token=token)
    wanted: list[str] = payload.get("channels") or list(adapters)

    redis = _redis()
    try:
        for channel in wanted:
            adapter = adapters.get(channel)
            if adapter is None:
                continue
            await dispatch_batch(
                session,
                business_id=business_id,
                adapter=adapter,
                rules=load_rules(),
                redis=redis,
                exclude_restock=True,
            )
    finally:
        if redis is not None:
            await redis.aclose()


@register(JobType.restock_batch_dispatch.value)
async def dispatch_restock_batch(session: AsyncSession, payload: dict[str, Any]) -> None:
    business_id = UUID(payload["business_id"])
    batch_id = UUID(payload["batch_id"])
    batch = await session.scalar(
        select(RestockBatch)
        .where(RestockBatch.id == batch_id, RestockBatch.business_id == business_id)
        .with_for_update()
    )
    if batch is None or batch.state in (BatchState.cancelled, BatchState.completed):
        return
    pending = (
        OutboundMessage.business_id == business_id,
        OutboundMessage.ref_id == batch_id,
        OutboundMessage.purpose == OutboundPurpose.restock,
        OutboundMessage.status == OutboundStatus.pending,
    )
    event = await session.get(RestockEvent, batch.restock_event_id)
    if event is None or await current_stock(session, event) <= 0:
        await session.execute(
            update(OutboundMessage)
            .where(*pending)
            .values(
                status=OutboundStatus.skipped,
                error_code="stock_unavailable",
                skip_reason=SkipReason.channel_ineligible,
                next_attempt_at=None,
            )
        )
        batch.state = BatchState.completed
        return
    batch.state = BatchState.sending
    rules = load_rules()
    redis = _redis()
    try:
        adapters = channels.restock_adapters()
        await session.execute(
            update(OutboundMessage)
            .where(*pending, OutboundMessage.channel.not_in(adapters))
            .values(
                status=OutboundStatus.skipped,
                error_code="channel_provider_not_configured",
                skip_reason=SkipReason.channel_ineligible,
                next_attempt_at=None,
            )
        )
        for adapter in adapters.values():
            await dispatch_batch(
                session,
                business_id=business_id,
                adapter=adapter,
                rules=rules,
                redis=redis,
                restock_batch_id=batch_id,
            )
    finally:
        if redis is not None:
            await redis.aclose()

    now = datetime.now(UTC)
    next_attempt = await session.scalar(
        select(func.min(func.coalesce(OutboundMessage.next_attempt_at, now))).where(*pending)
    )
    if next_attempt is None:
        batch.state = BatchState.completed
        return
    sequence = int(payload.get("sequence", 0)) + 1
    await schedule(
        session,
        business_id=business_id,
        job_type=JobType.restock_batch_dispatch,
        run_at=max(now, next_attempt),
        idempotency_key=f"restock:{batch_id}:{sequence}",
        payload={**payload, "sequence": sequence},
    )


def _redis() -> Any:
    """The Redis client for the rate limiter.

    None when Redis is unreachable: the limiter fails open, so the sends go out
    and the provider's own throttle handles the overflow.
    """
    from xenovarients.platform.realtime import get_redis

    try:
        return get_redis()
    except Exception:  # noqa: BLE001 — a missing Redis must not stop dispatch
        return None


@register("review_request")
async def review_request(session: AsyncSession, payload: dict[str, Any]) -> None:
    request_id = payload.get("review_request_id")
    business_id = payload.get("business_id")
    if request_id is None or business_id is None:
        raise ValueError("review_request needs business_id and review_request_id.")
    await process_review_request(
        session,
        business_id=UUID(business_id),
        request_id=UUID(request_id),
    )


@register("source_sync")
async def source_sync(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Pull the source's data into the mirror (CG-04).

    The payload may carry ``updated_since`` to read only what changed since the
    last run. A missing value means a full backfill.

    The source is the stub until OD-01 is answered; swapping in a real adapter is a
    one-class change (see ``platform/source.py``).
    """
    business_id = payload.get("business_id")
    if business_id is None:
        raise ValueError("source_sync needs a business_id in its payload.")

    updated_since = _as_datetime(payload.get("updated_since"))
    source = StubSource()

    await refresh_inventory(session, business_id=business_id, source=source)
    await sync_customers(
        session, business_id=business_id, source=source, updated_since=updated_since
    )
    await sync_orders(session, business_id=business_id, source=source, updated_since=updated_since)


def _as_datetime(value: Any) -> datetime | None:
    """The payload's timestamp, or None when there is none."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value)
    raise ValueError(f"updated_since must be a timestamp, got {type(value).__name__}.")


@register("restock_detection")
async def restock_detection(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Poll the inventory source for a restock and refresh the mirror (RP-04).

    Detection and the mirror update consume the same inventory observation.

    The job writes ``restock_events`` and an owner notification only. It has no route
    to the outbound gateway; a batch goes out when an owner confirms one.
    """
    business_id = payload.get("business_id")
    if business_id is None:
        raise ValueError("restock_detection needs a business_id in its payload.")

    source = StubSource()
    await refresh_inventory(session, business_id=business_id, source=source)


@register("process_inbound")
async def process_inbound(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Turn the stored inbound events into Returning Customer bubbles.

    The webhook endpoint only stores and acknowledges; this handler does the work
    afterwards, so a slow resolution never makes a provider time out.
    """
    business_id = payload.get("business_id")
    if business_id is None:
        raise ValueError("process_inbound needs a business_id in its payload.")

    redis = _redis()
    await process_pending_events(
        session,
        business_id=business_id,
        limit=int(payload.get("limit") or 50),
        redis=redis,
    )


# The scheduler's own job-type names, bound to the handlers that already do the work.
# A job scheduled with one of these used to fail as "no handler registered", which is
# silent: the worker records the failure and the feature simply never runs.
# ``inventory_poll`` is the polling loop for restock detection; ``restock_batch_dispatch``
# drains the outbound rows a confirmed batch queued, channel by channel.
register(JobType.inventory_poll.value)(restock_detection)


@register(JobType.graph_projection.value)
async def graph_projection(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Project committed Customer -> Order -> ProductVariant rows to Neo4j."""
    business_id = payload.get("business_id")
    if business_id is None:
        raise ValueError("graph_projection needs a business_id in its payload.")
    await project_business_to_neo4j(session, business_id=UUID(str(business_id)))


@register(JobType.ads_sync.value)
async def ads_sync(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Pull read-only Meta ad insights for connected ad accounts."""
    business_id = payload.get("business_id")
    if business_id is None:
        raise ValueError("ads_sync needs a business_id in its payload.")
    await sync_own_ad_insights(session, business_id=UUID(str(business_id)))
