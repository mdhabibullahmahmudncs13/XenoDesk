"""The Customer Genome endpoints: repeat buyers, customer history, identity links.

Every endpoint reads the tenant from the token, never from the request. The figures
are derived from the authoritative history at read time (CG-09), so a correction in
the source shows up here rather than waiting for the next sync.
"""

import csv
import io
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.deps import Principal, get_principal, get_tenant_session, require_admin
from xenovarients.api.errors import BadRequest, Conflict, NotFound
from xenovarients.api.pagination import Page
from xenovarients.models.customer import Customer, CustomerOrder, OrderItem, Product
from xenovarients.models.messaging import Conversation, IdentityMethod
from xenovarients.models.platform import JobState, JobType, ScheduledJob
from xenovarients.models.tenancy import AuditLog, Business
from xenovarients.platform.genome import (
    RepeatBuyerFilters,
    customer_directory,
    customer_figures,
    customer_history,
    product_catalogue,
    repeat_buyer_groups,
    repeat_buyer_threshold,
    repeat_buyers,
)
from xenovarients.platform.graph.copurchase import query_copurchases
from xenovarients.platform.identity import IdentityAlreadyLinked, link
from xenovarients.platform.order_import import IMPORT_ACTION

router = APIRouter(prefix="/api/v1", tags=["customer-genome"])


class RepeatBuyerOut(BaseModel):
    """One row of the Repeat Buyers list (CG-01)."""

    id: str
    name: str | None = None
    phone_e164: str | None = None
    email_normalised: str | None = None
    order_count: int
    total_spend: str | None
    currency: str
    last_purchase_at: str | None = None
    history_url: str
    has_new_order: bool


class RepeatBuyerSummary(BaseModel):
    total: int
    new_this_week: int
    average_orders: float | None
    average_spend: str | None
    currency: str


class RepeatBuyerPage(Page[RepeatBuyerOut]):
    summary: RepeatBuyerSummary | None = None


class GenomeDataStatus(BaseModel):
    status: Literal["import_required", "ready", "sync_pending", "sync_failed"]
    last_updated_at: datetime | None
    currency: str
    timezone: str
    can_manage_orders: bool


class HistoryItemOut(BaseModel):
    """One product line on an order."""

    product_id: str
    variant_id: str | None = None
    product_name: str
    quantity: int
    line_total: str


class HistoryEntryOut(BaseModel):
    """One order in the timeline (CG-02)."""

    id: str
    source_order_id: str
    ordered_at: str
    status: str
    qualifying: bool
    total_amount: str
    refund_amount: str
    currency: str
    items: list[HistoryItemOut] = []


class CustomerHistoryOut(BaseModel):
    """A customer's order timeline."""

    customer_id: str
    name: str | None = None
    order_count: int
    total_spend: str
    currency: str
    last_purchase_at: str | None = None
    data_as_of: str
    timezone: str
    items: list[HistoryEntryOut] = []
    next_cursor: str | None = None
    has_more: bool = False


class DirectoryCustomerOut(BaseModel):
    """One customer in the searchable directory."""

    id: str
    name: str | None = None
    phone_e164: str | None = None
    email_normalised: str | None = None
    order_count: int
    total_spend: str | None
    currency: str
    last_purchase_at: str | None = None
    is_repeat_buyer: bool
    has_new_order: bool
    history_url: str


class DirectoryOut(BaseModel):
    items: list[DirectoryCustomerOut]
    has_more: bool = False


@router.get("/customer-genome/customers")
async def search_customers(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=25, ge=1, le=100),
) -> DirectoryOut:
    """Search this business's customers by name, phone or email.

    Every customer is searchable, not only repeat buyers, so staff can open a
    history or add a first-time buyer to a waiting list.
    """
    entries, has_more = await customer_directory(
        session, business_id=principal.business_id, query=q, limit=limit
    )
    recent = datetime.now(UTC) - timedelta(days=7)
    return DirectoryOut(
        items=[
            DirectoryCustomerOut(
                id=str(entry.customer_id),
                name=entry.name,
                phone_e164=entry.phone_e164,
                email_normalised=entry.email_normalised,
                order_count=entry.order_count,
                total_spend=str(entry.total_spend) if entry.total_spend is not None else None,
                currency=entry.currency,
                last_purchase_at=(
                    entry.last_purchase_at.isoformat() if entry.last_purchase_at else None
                ),
                is_repeat_buyer=entry.is_repeat_buyer,
                has_new_order=bool(entry.last_purchase_at and entry.last_purchase_at >= recent),
                history_url=f"/customer-genome/history?customer_id={entry.customer_id}",
            )
            for entry in entries
        ],
        has_more=has_more,
    )


class CatalogueVariantOut(BaseModel):
    id: str
    name: str
    is_available: bool
    stock_on_hand: int


class CatalogueProductOut(BaseModel):
    id: str
    name: str
    category: str | None = None
    variants: list[CatalogueVariantOut] = []


class CatalogueOut(BaseModel):
    items: list[CatalogueProductOut] = []


@router.get("/customer-genome/products")
async def list_products(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=50, ge=1, le=200),
) -> CatalogueOut:
    """Products and their variants — the waiting-list form's choices (RP-02)."""
    products = await product_catalogue(
        session, business_id=principal.business_id, query=q, limit=limit
    )
    return CatalogueOut(
        items=[
            CatalogueProductOut(
                id=str(product.product_id),
                name=product.name,
                category=product.category,
                variants=[
                    CatalogueVariantOut(
                        id=str(variant.variant_id),
                        name=variant.name,
                        is_available=variant.is_available,
                        stock_on_hand=variant.stock_on_hand,
                    )
                    for variant in product.variants
                ],
            )
            for product in products
        ]
    )


class LinkIdentityRequest(BaseModel):
    """The staff "Link customer" action (CG-03, CG-10)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    channel: str = Field(min_length=1, max_length=32)
    channel_user_id: str = Field(min_length=1, max_length=255)
    method: str = IdentityMethod.staff_link.value


class LinkIdentityOut(BaseModel):
    id: str
    channel: str
    channel_user_id: str
    customer_id: str
    method: str


async def _business(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> Business:
    business = await session.get(Business, principal.business_id)
    if business is None:
        raise NotFound("Business not found.")
    return business


def _date_range(
    business: Business, from_date: date | None, to_date: date | None
) -> tuple[datetime | None, datetime | None]:
    if from_date and to_date and from_date > to_date:
        raise BadRequest("The start date must be on or before the end date.")
    if to_date == date.max:
        raise BadRequest("Select an end date before the end of year 9999.")
    zone = ZoneInfo(business.timezone)
    start = datetime.combine(from_date, time.min, tzinfo=zone) if from_date else None
    # Use an exclusive upper bound so purchases in the final fractional second count.
    end = datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=zone) if to_date else None
    return start, end


def _repeat_filters(
    business: Business = Depends(_business),
    name: str | None = Query(default=None, max_length=120),
    since: datetime | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    min_orders: int | None = Query(default=None, ge=2),
    max_orders: int | None = Query(default=None, ge=2),
    sort: Literal["recent", "orders"] = "recent",
) -> RepeatBuyerFilters:
    start, end = _date_range(business, from_date, to_date)
    if min_orders is not None and max_orders is not None and min_orders > max_orders:
        raise BadRequest("The minimum order count must be at most the maximum.")
    if since is not None and since.tzinfo is None:
        since = since.replace(tzinfo=ZoneInfo(business.timezone))
    return RepeatBuyerFilters(
        name_contains=name,
        since=start or since,
        before=end,
        min_orders=min_orders,
        max_orders=max_orders,
        sort=sort,
    )


async def _repeat_summary(
    session: AsyncSession, business: Business, filters: RepeatBuyerFilters
) -> RepeatBuyerSummary:
    zone = ZoneInfo(business.timezone)
    today = datetime.now(zone).date()
    monday = datetime.combine(today - timedelta(days=today.weekday()), time.min, tzinfo=zone)
    groups = repeat_buyer_groups(business.id, filters)
    earlier = (
        select(CustomerOrder.customer_id, func.count().label("orders"))
        .where(
            CustomerOrder.business_id == business.id,
            CustomerOrder.qualifying.is_(True),
            CustomerOrder.ordered_at < monday,
        )
        .group_by(CustomerOrder.customer_id)
        .subquery()
    )
    row = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(
                    groups.c.last_purchase >= monday,
                    func.coalesce(earlier.c.orders, 0) < repeat_buyer_threshold(),
                ),
                func.avg(groups.c.order_count),
                func.avg(groups.c.spend),
                func.max(groups.c.currency_count),
                func.min(groups.c.currency),
                func.max(groups.c.currency),
            ).select_from(groups.outerjoin(earlier, earlier.c.customer_id == groups.c.id))
        )
    ).one()
    spend = row[3] if row[4] == 1 and row[5] == row[6] else None
    return RepeatBuyerSummary(
        total=row[0],
        new_this_week=row[1],
        average_orders=float(row[2]) if row[2] is not None else None,
        average_spend=f"{spend:.2f}" if spend is not None else None,
        currency=row[5] or business.currency,
    )


@router.get("/customer-genome/data-status")
async def genome_data_status(
    business: Business = Depends(_business),
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> GenomeDataStatus:
    latest = await session.scalar(
        select(ScheduledJob)
        .where(
            ScheduledJob.business_id == business.id, ScheduledJob.job_type == JobType.source_sync
        )
        .order_by(ScheduledJob.updated_at.desc())
        .limit(1)
    )
    last_import = await session.scalar(
        select(func.max(AuditLog.created_at)).where(
            AuditLog.business_id == business.id, AuditLog.action == IMPORT_ACTION
        )
    )
    last_sync = await session.scalar(
        select(func.max(ScheduledJob.updated_at)).where(
            ScheduledJob.business_id == business.id,
            ScheduledJob.job_type == JobType.source_sync,
            ScheduledJob.state == JobState.done,
        )
    )
    latest_data = max((value for value in (last_import, last_sync) if value), default=None)
    has_orders = latest_data is not None
    if not has_orders:
        has_orders = (
            await session.scalar(
                select(CustomerOrder.id).where(CustomerOrder.business_id == business.id).limit(1)
            )
        ) is not None

    status: Literal["import_required", "ready", "sync_pending", "sync_failed"]
    if latest and (latest_data is None or latest.updated_at > latest_data):
        if latest.state == JobState.failed:
            status = "sync_failed"
        elif latest.state in {JobState.pending, JobState.claimed}:
            status = "sync_pending"
        else:
            status = "ready" if has_orders else "import_required"
    else:
        status = "ready" if has_orders else "import_required"
    return GenomeDataStatus(
        status=status,
        last_updated_at=latest_data,
        currency=business.currency,
        timezone=business.timezone,
        can_manage_orders=principal.has_role("owner", "admin"),
    )


@router.get("/customer-genome/repeat-buyers")
async def list_repeat_buyers(
    business: Business = Depends(_business),
    session: AsyncSession = Depends(get_tenant_session),
    filters: RepeatBuyerFilters = Depends(_repeat_filters),
    limit: int = Query(default=25, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=512),
    include_summary: bool = False,
) -> RepeatBuyerPage:
    """Customers with at least two qualifying orders in the selected purchase window."""
    try:
        buyers, next_cursor = await repeat_buyers(
            session, business_id=business.id, limit=limit, cursor=cursor, filters=filters
        )
    except (ValueError, OverflowError) as exc:
        raise BadRequest("Invalid pagination cursor.") from exc
    recent = datetime.now(UTC) - timedelta(days=7)
    return RepeatBuyerPage(
        items=[
            RepeatBuyerOut(
                id=str(buyer.customer_id),
                name=buyer.name,
                phone_e164=buyer.phone_e164,
                email_normalised=buyer.email_normalised,
                order_count=buyer.order_count,
                total_spend=str(buyer.total_spend) if buyer.total_spend is not None else None,
                currency=buyer.currency,
                last_purchase_at=(
                    buyer.last_purchase_at.isoformat() if buyer.last_purchase_at else None
                ),
                history_url=f"/customers/{buyer.customer_id}/history",
                has_new_order=bool(buyer.last_purchase_at and buyer.last_purchase_at >= recent),
            )
            for buyer in buyers
        ],
        next_cursor=next_cursor,
        has_more=next_cursor is not None,
        summary=await _repeat_summary(session, business, filters) if include_summary else None,
    )


def _csv_cell(value: str | Decimal | datetime | int | None) -> str | Decimal | datetime | int:
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value if value is not None else ""


@router.get("/customer-genome/repeat-buyers/export")
async def export_repeat_buyers(
    business: Business = Depends(_business),
    _: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
    filters: RepeatBuyerFilters = Depends(_repeat_filters),
) -> Response:
    buyers, next_cursor = await repeat_buyers(
        session, business_id=business.id, filters=filters, limit=10_000
    )
    if next_cursor:
        raise BadRequest("Use filters to export at most 10,000 repeat buyers at a time.")
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        (
            "customer_id",
            "name",
            "phone",
            "email",
            "orders",
            "net_spend",
            "currency",
            "last_purchase_at",
        )
    )
    for buyer in buyers:
        writer.writerow(
            map(
                _csv_cell,
                (
                    str(buyer.customer_id),
                    buyer.name,
                    buyer.phone_e164,
                    buyer.email_normalised,
                    buyer.order_count,
                    buyer.total_spend,
                    buyer.currency if buyer.total_spend is not None else None,
                    buyer.last_purchase_at.isoformat() if buyer.last_purchase_at else None,
                ),
            )
        )
    return Response(
        output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="repeat-buyers.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/customers/{customer_id}/history")
async def get_customer_history(
    customer_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    business: Business = Depends(_business),
    session: AsyncSession = Depends(get_tenant_session),
    limit: int = Query(default=25, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=512),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    product_id: uuid.UUID | None = Query(default=None),
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
) -> CustomerHistoryOut:
    """A customer's order timeline, with date and product filters (CG-02)."""
    customer = await session.scalar(
        select(Customer).where(
            Customer.business_id == principal.business_id,
            Customer.id == customer_id,
        )
    )
    if customer is None:
        raise NotFound("No such customer.")

    figures = await customer_figures(
        session, business_id=principal.business_id, customer_id=customer_id
    )
    start, end = _date_range(business, from_date, to_date)
    try:
        page = await customer_history(
            session,
            business_id=principal.business_id,
            customer_id=customer_id,
            limit=limit,
            cursor=cursor,
            since=start or since,
            until=(end.astimezone(UTC) - timedelta(microseconds=1)) if end else until,
            product_id=product_id,
        )
    except (ValueError, OverflowError) as exc:
        raise BadRequest("Invalid pagination cursor.") from exc

    return CustomerHistoryOut(
        customer_id=str(customer_id),
        name=customer.name,
        order_count=figures.order_count,
        total_spend=str(figures.total_spend),
        currency=figures.currency,
        last_purchase_at=(
            figures.last_purchase_at.isoformat() if figures.last_purchase_at else None
        ),
        data_as_of=figures.data_as_of.isoformat(),
        timezone=business.timezone,
        items=[
            HistoryEntryOut(
                id=entry.order_id,
                source_order_id=entry.source_order_id.removeprefix("csv:"),
                ordered_at=entry.ordered_at.isoformat(),
                status=entry.status,
                qualifying=entry.qualifying,
                total_amount=str(entry.total_amount),
                refund_amount=str(entry.refund_amount),
                currency=entry.currency,
                items=[
                    HistoryItemOut(
                        product_id=item["product_id"],
                        variant_id=item["variant_id"],
                        product_name=item["product_name"],
                        quantity=item["quantity"],
                        line_total=item["line_total"],
                    )
                    for item in entry.items
                ],
            )
            for entry in page.entries
        ],
        next_cursor=page.next_cursor,
        has_more=page.has_more,
    )


class HistoryProductOut(BaseModel):
    id: uuid.UUID
    name: str


@router.get("/customers/{customer_id}/history/products")
async def list_history_products(
    customer_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[HistoryProductOut]:
    business_id = principal.business_id
    products = await session.execute(
        select(Product.id, Product.name)
        .join(OrderItem, OrderItem.product_id == Product.id)
        .join(CustomerOrder, CustomerOrder.id == OrderItem.order_id)
        .where(
            Product.business_id == business_id,
            CustomerOrder.business_id == business_id,
            CustomerOrder.customer_id == customer_id,
        )
        .distinct()
        .order_by(Product.name, Product.id)
    )
    return [HistoryProductOut(id=product.id, name=product.name) for product in products]


class CoPurchasePairOut(BaseModel):
    source_id: str
    source_label: str
    target_id: str
    target_label: str
    order_count: int


class CoPurchaseNodeOut(BaseModel):
    id: str
    label: str
    degree_weight: int


class CoPurchaseOut(BaseModel):
    available: bool
    source: str
    freshness: str | None = None
    reason: str | None = None
    nodes: list[CoPurchaseNodeOut] = []
    pairs: list[CoPurchasePairOut] = []


@router.get("/customer-genome/co-purchases", response_model=CoPurchaseOut)
async def get_co_purchases(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    min_count: int = Query(default=1, ge=1, le=100),
    limit: int = Query(default=40, ge=1, le=200),
) -> CoPurchaseOut:
    """Product-variant pairs co-purchased in qualifying orders by repeat buyers."""
    res = await query_copurchases(
        session,
        business_id=principal.business_id,
        since=since,
        until=until,
        min_count=min_count,
        limit=limit,
    )
    return CoPurchaseOut(
        available=res.available,
        source=res.source,
        freshness=res.freshness,
        reason=res.reason,
        nodes=[CoPurchaseNodeOut(**node) for node in res.nodes],
        pairs=[
            CoPurchasePairOut(
                source_id=p.source_id,
                source_label=p.source_label,
                target_id=p.target_id,
                target_label=p.target_label,
                order_count=p.order_count,
            )
            for p in res.pairs
        ],
    )


async def _merge_inbox_thread(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
    channel: str,
    channel_user_id: str,
    customer_id: uuid.UUID,
) -> None:
    """Re-key the anonymous inbox thread for this identity onto the customer.

    Without this the customer's messages would show up twice in the inbox: once
    under the anonymous key and once under the customer.
    """
    from xenovarients.platform.inbox import merge_conversation_into_customer, thread_key_for

    anonymous_key = thread_key_for(
        customer_id=None, channel=channel, channel_user_id=channel_user_id
    )
    conversation = await session.scalar(
        select(Conversation).where(
            Conversation.business_id == business_id,
            Conversation.thread_key == anonymous_key,
        )
    )
    if conversation is None:
        return
    await merge_conversation_into_customer(
        session,
        business_id=business_id,
        conversation_id=conversation.id,
        customer_id=customer_id,
    )


@router.post("/customers/{customer_id}/link-identity", status_code=201)
async def link_identity(
    customer_id: uuid.UUID,
    body: LinkIdentityRequest,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> LinkIdentityOut:
    """Link a channel identity to a customer — the staff "Link customer" action.

    Re-linking the same identity to the same customer is a no-op. Linking it to a
    *different* customer raises a conflict rather than overwriting the first link.
    """
    customer = await session.scalar(
        select(Customer).where(
            Customer.business_id == principal.business_id,
            Customer.id == customer_id,
        )
    )
    if customer is None:
        raise NotFound("No such customer.")

    method = (
        IdentityMethod(body.method)
        if body.method in {m.value for m in IdentityMethod}
        else IdentityMethod.staff_link
    )
    try:
        row = await link(
            session,
            business_id=principal.business_id,
            channel=body.channel,
            channel_user_id=body.channel_user_id,
            customer_id=customer_id,
            method=method,
            verified_by_user_id=principal.user_id,
        )
    except IdentityAlreadyLinked as exc:
        raise Conflict(str(exc)) from exc

    # The inbox thread for this identity was anonymous until now. Linking the
    # identity re-keys it onto the customer, so the thread does not appear twice.
    await _merge_inbox_thread(
        session,
        business_id=principal.business_id,
        channel=body.channel,
        channel_user_id=body.channel_user_id,
        customer_id=customer_id,
    )
    await session.commit()

    return LinkIdentityOut(
        id=str(row.id),
        channel=row.channel,
        channel_user_id=row.channel_user_id,
        customer_id=str(row.customer_id),
        method=row.method,
    )
