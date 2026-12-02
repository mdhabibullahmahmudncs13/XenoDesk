"""Restore Product endpoints: waiting list, batch preview, confirmation, history.

The confirmation is the only endpoint in this module that results in a message, and it
requires the Owner role plus an ``Idempotency-Key`` (RP-07, RP-08). Everything else
reads or records an interest a staff member entered.
"""

import json
import re
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.deps import (
    Principal,
    get_principal,
    get_tenant_session,
    require_admin,
    require_owner,
)
from xenovarients.api.errors import BadRequest, Conflict, NotFound
from xenovarients.core.security import hash_payload
from xenovarients.models.customer import Customer, Product, ProductVariant
from xenovarients.models.messaging import ContactPermission
from xenovarients.models.outbound import MessageTemplate, OutboundPurpose
from xenovarients.models.platform import JobType
from xenovarients.models.restock import ProductInterest, RestockEvent
from xenovarients.models.tenancy import Business
from xenovarients.platform import audit, restock
from xenovarients.platform.identity import normalise_phone
from xenovarients.platform.scheduler import schedule

router = APIRouter(prefix="/api/v1/customer-genome", tags=["customer-genome"])

CHANNELS = {"email", "sms", "messenger", "whatsapp"}
CHANNEL_OVERRIDES = TypeAdapter(dict[str, str])


class WaitingEntryOut(BaseModel):
    """One customer waiting for one variant (RP-02)."""

    interest_id: str
    customer_id: str
    customer_name: str | None = None
    contact_channel: str
    contact_value: str
    requested_at: str
    quantity: int | None = None


class WaitingGroupOut(BaseModel):
    """One variant's waiting list (RP-03)."""

    product_id: str
    product_name: str
    variant_id: str
    variant_name: str
    stock_on_hand: int
    is_available: bool
    waiting_count: int
    entries: list[WaitingEntryOut] = []


class WaitingListOut(BaseModel):
    items: list[WaitingGroupOut]
    has_more: bool = False


def _entry_out(entry: restock.WaitingEntry) -> WaitingEntryOut:
    return WaitingEntryOut(
        interest_id=str(entry.interest_id),
        customer_id=str(entry.customer_id),
        customer_name=entry.customer_name,
        contact_channel=entry.contact_channel,
        contact_value=entry.contact_value,
        requested_at=entry.requested_at.isoformat(),
        quantity=entry.quantity,
    )


@router.get("/product-interests")
async def list_product_interests(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
    product_id: uuid.UUID | None = Query(default=None),
    variant_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=2_147_483_647),
) -> WaitingListOut:
    """The waiting lists, grouped by product and variant — variants are never mixed."""
    groups, has_more = await restock.waiting_list(
        session,
        business_id=principal.business_id,
        product_id=product_id,
        variant_id=variant_id,
        limit=limit,
        offset=offset,
    )
    return WaitingListOut(
        items=[
            WaitingGroupOut(
                product_id=str(group.product_id),
                product_name=group.product_name,
                variant_id=str(group.variant_id),
                variant_name=group.variant_name,
                stock_on_hand=group.stock_on_hand,
                is_available=group.is_available,
                waiting_count=group.waiting_count,
                entries=[_entry_out(entry) for entry in group.entries],
            )
            for group in groups
        ],
        has_more=has_more,
    )


class InterestIn(BaseModel):
    """The staff "Add to waiting list" action (RP-02)."""

    customer_id: uuid.UUID
    product_id: uuid.UUID
    variant_id: uuid.UUID
    contact_channel: str = "email"
    contact_value: str | None = Field(default=None, max_length=320)
    quantity: int | None = Field(default=None, ge=1, le=2_147_483_647)
    consent_confirmed: bool = False


async def _lock_business(session: AsyncSession, business_id: uuid.UUID) -> None:
    # The idempotency reservation already holds a foreign-key lock on the business.
    await session.scalar(
        select(Business.id).where(Business.id == business_id).with_for_update(key_share=True)
    )


class StockIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    product_id: uuid.UUID | None = None
    product_name: str | None = Field(default=None, min_length=1, max_length=255)
    variant_id: uuid.UUID | None = None
    variant_name: str | None = Field(default=None, min_length=1, max_length=255)
    stock_on_hand: int = Field(ge=0, le=2_147_483_647)


@router.post("/inventory/stock")
async def update_variant_stock(
    body: StockIn,
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict[str, str | None]:
    """Enter stock manually for a variant without an external inventory feed."""
    business_id = principal.business_id
    await _lock_business(session, business_id)
    if body.product_id:
        product = await session.scalar(
            select(Product).where(Product.business_id == business_id, Product.id == body.product_id)
        )
        if product is None:
            raise NotFound("No such product.")
    elif body.product_name and body.variant_name and body.variant_id is None:
        source_id = "manual:" + hash_payload(body.product_name.casefold())
        product = await session.scalar(
            select(Product).where(
                Product.business_id == business_id, Product.source_product_id == source_id
            )
        )
        if product is None:
            product = Product(
                business_id=business_id, name=body.product_name, source_product_id=source_id
            )
            session.add(product)
            await session.flush()
    else:
        raise BadRequest("Select a product or enter a new product and variant name.")

    if not body.variant_id and not body.variant_name:
        raise BadRequest("Select a variant or enter a new variant name.")
    variant_key = "manual:" + hash_payload(f"{product.id}:{(body.variant_name or '').casefold()}")
    variant = await session.scalar(
        select(ProductVariant)
        .where(
            ProductVariant.business_id == business_id,
            ProductVariant.product_id == product.id,
            ProductVariant.id == body.variant_id
            if body.variant_id
            else ProductVariant.source_variant_id == variant_key,
        )
        .with_for_update()
    )
    existing = variant is not None
    if variant is None:
        if body.variant_id:
            raise NotFound("No such variant for this product.")
        variant = ProductVariant(
            business_id=business_id,
            product_id=product.id,
            name=body.variant_name,
            source_variant_id=variant_key,
        )
        session.add(variant)
    elif variant.source_variant_id and not variant.source_variant_id.startswith("manual:"):
        raise Conflict("Update this variant in its connected inventory source.")

    previous = variant.stock_on_hand if existing and variant.is_available else 0
    moment = datetime.now(UTC)
    variant.stock_on_hand = body.stock_on_hand
    variant.is_available = body.stock_on_hand > 0
    variant.last_inventory_sync_at = moment
    await session.flush()
    event = None
    if existing and previous == 0 and variant.is_available:
        event, _ = await restock.record_restock(
            session,
            variant=variant,
            product_name=product.name,
            stock=variant.stock_on_hand,
            moment=moment,
            source="manual",
            source_ref=f"manual:{uuid.uuid4()}",
        )
    await audit.record(
        session,
        business_id=business_id,
        actor_user_id=principal.user_id,
        action="inventory.stock_updated",
        target_type="product_variant",
        target_id=str(variant.id),
        metadata={"previous_stock": previous, "stock_on_hand": body.stock_on_hand},
    )
    await session.commit()
    return {
        "product_id": str(product.id),
        "variant_id": str(variant.id),
        "restock_event_id": str(event.id) if event else None,
    }


@router.post("/product-interests", status_code=201)
async def add_product_interest(
    body: InterestIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> WaitingEntryOut:
    """Add a customer to a variant's waiting list."""
    if body.contact_channel not in CHANNELS:
        raise BadRequest(f"Unknown channel '{body.contact_channel}'.")

    customer = await session.scalar(
        select(Customer).where(
            Customer.business_id == principal.business_id,
            Customer.id == body.customer_id,
        )
    )
    if customer is None:
        raise NotFound("No such customer.")

    product = await session.scalar(
        select(Product).where(
            Product.business_id == principal.business_id,
            Product.id == body.product_id,
        )
    )
    if product is None:
        raise NotFound("No such product.")

    variant = await session.scalar(
        select(ProductVariant).where(
            ProductVariant.business_id == principal.business_id,
            ProductVariant.id == body.variant_id,
        )
    )
    if variant is None or variant.product_id != product.id:
        raise BadRequest("That variant does not belong to that product.")

    value = (body.contact_value or "").strip() or _default_contact(customer, body.contact_channel)
    if not value:
        raise BadRequest("The customer has no address on this channel; pass contact_value.")
    if body.contact_channel == "email":
        value = value.lower()
        if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", value):
            raise BadRequest("Enter a valid email address.")
    if body.contact_channel in {"sms", "whatsapp"}:
        value = normalise_phone(value)
        if not re.fullmatch(r"\+[1-9][0-9]{7,14}", value):
            raise BadRequest("Enter a valid phone number with its country code.")

    await _lock_business(session, principal.business_id)
    if body.consent_confirmed:
        if body.contact_channel not in {"email", "sms"}:
            raise BadRequest("Record permission for email or SMS.")
        permission = await session.scalar(
            select(ContactPermission)
            .where(
                ContactPermission.business_id == principal.business_id,
                ContactPermission.customer_id == customer.id,
                ContactPermission.channel == body.contact_channel,
            )
            .with_for_update()
        )
        if permission is None:
            permission = ContactPermission(
                business_id=principal.business_id,
                customer_id=customer.id,
                channel=body.contact_channel,
                contact_value=value,
                eligible=True,
                source="staff_restock",
                purposes=[OutboundPurpose.restock.value],
            )
            session.add(permission)
        else:
            if permission.opted_out_at is not None:
                raise Conflict(
                    "This channel is opted out. Resolve the opt-out before recording consent."
                )
            if permission.contact_value and permission.contact_value != value:
                raise Conflict("The existing consent is for a different address on this channel.")
            if not permission.eligible:
                permission.eligible = True
                permission.purposes = [OutboundPurpose.restock.value]
            elif permission.purposes and OutboundPurpose.restock.value not in permission.purposes:
                permission.purposes = [*permission.purposes, OutboundPurpose.restock.value]
            permission.contact_value = value
        await audit.record(
            session,
            business_id=principal.business_id,
            actor_user_id=principal.user_id,
            action=audit.AuditAction.consent_changed,
            target_type="customer",
            target_id=str(customer.id),
            metadata={"purpose": OutboundPurpose.restock.value, "channel": body.contact_channel},
        )

    row = await restock.add_interest(
        session,
        business_id=principal.business_id,
        customer_id=customer.id,
        product_id=product.id,
        variant_id=variant.id,
        contact_channel=body.contact_channel,
        contact_value=value,
        quantity=body.quantity,
        created_by_user_id=principal.user_id,
    )
    await session.commit()

    return WaitingEntryOut(
        interest_id=str(row.id),
        customer_id=str(row.customer_id),
        customer_name=customer.name,
        contact_channel=row.contact_channel,
        contact_value=row.contact_value,
        requested_at=row.requested_at.isoformat(),
        quantity=row.quantity,
    )


@router.post("/product-interests/{interest_id}/withdraw-consent")
async def withdraw_restock_consent(
    interest_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict[str, bool]:
    interest = await session.scalar(
        select(ProductInterest).where(
            ProductInterest.id == interest_id, ProductInterest.business_id == principal.business_id
        )
    )
    if interest is None:
        raise NotFound("No such waiting-list entry.")
    permission = await session.scalar(
        select(ContactPermission)
        .where(
            ContactPermission.business_id == principal.business_id,
            ContactPermission.customer_id == interest.customer_id,
            ContactPermission.channel == interest.contact_channel,
        )
        .with_for_update()
    )
    if permission is not None:
        purposes = permission.purposes or [purpose.value for purpose in OutboundPurpose]
        permission.purposes = [
            purpose for purpose in purposes if purpose != OutboundPurpose.restock
        ]
        if not permission.purposes:
            permission.eligible = False
        await audit.record(
            session,
            business_id=principal.business_id,
            actor_user_id=principal.user_id,
            action=audit.AuditAction.consent_revoked,
            target_type="customer",
            target_id=str(interest.customer_id),
            metadata={
                "purpose": OutboundPurpose.restock.value,
                "channel": interest.contact_channel,
            },
        )
        await session.commit()
    return {"withdrawn": True}


class RestockEventOut(BaseModel):
    """One detected restock, with its waiting demand (RP-04, RP-09)."""

    id: str
    product_id: str
    product_name: str
    variant_id: str
    variant_name: str
    detected_at: str
    stock_after: int
    waiting_count: int
    batch_count: int
    last_batch_at: str | None = None
    preview_url: str


class RestockEventsOut(BaseModel):
    items: list[RestockEventOut] = []


def _event_out(event: restock.RestockEventSummary) -> RestockEventOut:
    return RestockEventOut(
        id=str(event.event_id),
        product_id=str(event.product_id),
        product_name=event.product_name,
        variant_id=str(event.variant_id),
        variant_name=event.variant_name,
        detected_at=event.detected_at.isoformat(),
        stock_after=event.stock_after,
        waiting_count=event.waiting_count,
        batch_count=event.batch_count,
        last_batch_at=event.last_batch_at.isoformat() if event.last_batch_at else None,
        preview_url=f"/customer-genome/restock-events/{event.event_id}/preview",
    )


@router.get("/restocks")
async def list_restock_events(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
    product_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
) -> RestockEventsOut:
    """Restock events for this business. A restock is a notification, not a send."""
    events = await restock.restock_events(
        session,
        business_id=principal.business_id,
        product_id=product_id,
        limit=limit,
    )
    return RestockEventsOut(items=[_event_out(event) for event in events])


@router.get("/restocks/{event_id}")
async def get_restock_event(
    event_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> RestockEventOut:
    events = await restock.restock_events(
        session, business_id=principal.business_id, event_id=event_id, limit=1
    )
    if not events:
        raise NotFound("No such restock event.")
    return _event_out(events[0])


class TemplateOut(BaseModel):
    """The restock message template the owner edits (RP-05)."""

    id: str | None = None
    body: str
    version: int
    is_default: bool = False
    merge_fields: list[str] = []


class TemplateIn(BaseModel):
    body: str


@router.get("/restock-template")
async def get_restock_template(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> TemplateOut:
    """The active restock template, or the default body when none is saved.

    Reading never creates the template: the preview renders the default until the
    owner saves their own words.
    """
    template = await restock.active_template(session, business_id=principal.business_id)
    if template is None:
        return TemplateOut(
            id=None,
            body=restock.DEFAULT_TEMPLATE_BODY,
            version=0,
            is_default=True,
            merge_fields=list(restock.MERGE_FIELDS),
        )
    return TemplateOut(
        id=str(template.id),
        body=template.body,
        version=template.version,
        is_default=False,
        merge_fields=list(restock.MERGE_FIELDS),
    )


@router.put("/restock-template")
async def save_restock_template(
    body: TemplateIn,
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> TemplateOut:
    """Save a new template version. Owner and Admin only."""
    text = body.body.strip()
    if not text:
        raise BadRequest("The template body cannot be empty.")
    await _lock_business(session, principal.business_id)
    try:
        template = await restock.set_template(session, business_id=principal.business_id, body=text)
    except restock.ReservationLanguageRejected as exc:
        raise BadRequest(str(exc)) from exc
    await session.commit()
    return TemplateOut(
        id=str(template.id),
        body=template.body,
        version=template.version,
        is_default=False,
        merge_fields=list(restock.MERGE_FIELDS),
    )


class PreviewRecipientOut(BaseModel):
    """One recipient, with the channel chosen and the reason if skipped (RP-06)."""

    customer_id: str
    customer_name: str | None = None
    channel: str
    contact_value: str
    message: str
    eligible: bool
    skip_reason: str | None = None


class PreviewOut(BaseModel):
    """The batch preview the owner confirms (RP-05, RP-07, RP-09)."""

    restock_event_id: str
    revision: str
    template_id: uuid.UUID | None = None
    template_version: int
    waiting_count: int
    eligible_count: int
    skipped_count: int
    stock_after: int
    stock_warning: dict[str, Any] | None = None
    recipients: list[PreviewRecipientOut] = []


def _preview_revision(
    event_id: uuid.UUID, template: MessageTemplate, preview: restock.BatchPreview
) -> str:
    snapshot = [event_id, template.id, template.version, template.body, asdict(preview)]
    return hash_payload(json.dumps(snapshot, sort_keys=True, default=str))


def _validated_overrides(overrides: dict[str, str] | None) -> dict[str, str]:
    overrides = overrides or {}
    unknown = set(overrides.values()) - CHANNELS
    if unknown:
        raise BadRequest(f"Unknown channel in channel_overrides: {', '.join(sorted(unknown))}.")
    return overrides


@router.get("/restocks/{event_id}/preview")
async def preview_restock(
    event_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
    template_id: uuid.UUID | None = Query(default=None),
    channel_overrides: str | None = Query(default=None, max_length=10_000),
) -> PreviewOut:
    """What confirming this event would send. Writes nothing.

    Without ``template_id`` the active template is used, or the default body when the
    owner has not saved one yet.
    """
    event = await _event_or_404(session, principal.business_id, event_id)
    if template_id is not None:
        template = await _template_or_404(session, principal.business_id, template_id)
    else:
        template = await restock.template_for_preview(session, business_id=principal.business_id)

    try:
        overrides = (
            CHANNEL_OVERRIDES.validate_json(channel_overrides) if channel_overrides else None
        )
        batch_preview = await restock.preview(
            session,
            business_id=principal.business_id,
            event=event,
            template=template,
            channel_overrides=_validated_overrides(overrides),
        )
    except ValidationError as exc:
        raise BadRequest("Channel overrides must map customer IDs to channels.") from exc
    except restock.ReservationLanguageRejected as exc:
        raise BadRequest(str(exc)) from exc

    return PreviewOut(
        restock_event_id=str(event.id),
        revision=_preview_revision(event.id, template, batch_preview),
        template_id=template.id,
        template_version=template.version,
        waiting_count=batch_preview.waiting_count,
        eligible_count=batch_preview.eligible_count,
        skipped_count=batch_preview.skipped_count,
        stock_after=batch_preview.stock_after,
        stock_warning=batch_preview.stock_warning,
        recipients=[
            PreviewRecipientOut(
                customer_id=str(recipient.customer_id),
                customer_name=recipient.customer_name,
                channel=recipient.channel,
                contact_value=recipient.contact_value,
                message=recipient.body,
                eligible=recipient.eligible,
                skip_reason=recipient.skip_reason,
            )
            for recipient in batch_preview.recipients
        ],
    )


class ConfirmIn(BaseModel):
    """The owner's confirmation of a previewed batch (RP-07)."""

    template_id: uuid.UUID | None = None
    template_version: int | None = None
    channel_overrides: dict[str, str] | None = None
    preview_revision: str | None = Field(default=None, max_length=64)


class SkippedOut(BaseModel):
    customer_id: str
    reason: str


class ConfirmOut(BaseModel):
    batch_id: str
    queued: int
    duplicates: int = 0
    skipped: list[SkippedOut] = []
    stock_warning: dict[str, Any] | None = None


@router.post("/restocks/{event_id}/notifications", status_code=201)
async def confirm_restock_batch(
    event_id: uuid.UUID,
    body: ConfirmIn,
    request: Request,
    principal: Principal = Depends(require_owner),
    session: AsyncSession = Depends(get_tenant_session),
) -> ConfirmOut:
    """Queue the batch. Owner only, and only with an Idempotency-Key."""
    key = getattr(request.state, "idempotency_key", None)
    if not key:
        raise BadRequest("This endpoint requires an Idempotency-Key header.")
    if not body.preview_revision:
        raise BadRequest("Preview this batch before confirming it.")

    await _lock_business(session, principal.business_id)
    event = await _event_or_404(session, principal.business_id, event_id)
    if body.template_id is None:
        template = await restock.template_for_preview(session, business_id=principal.business_id)
    else:
        template = await _template_or_404(session, principal.business_id, body.template_id)
    if body.template_version is not None and body.template_version != template.version:
        raise Conflict("The template changed after the preview. Preview again.")

    try:
        batch_preview = await restock.preview(
            session,
            business_id=principal.business_id,
            event=event,
            template=template,
            channel_overrides=_validated_overrides(body.channel_overrides),
        )
    except restock.ReservationLanguageRejected as exc:
        raise BadRequest(str(exc)) from exc

    if body.preview_revision != _preview_revision(event.id, template, batch_preview):
        raise Conflict(
            "The stock, message, or recipients changed. Preview again before confirming."
        )
    if batch_preview.stock_after <= 0:
        raise Conflict("The variant is out of stock. Review current stock before confirming.")
    if not batch_preview.eligible_count:
        raise Conflict("This batch has no eligible recipients on a configured channel.")

    if template.id is None:
        template = await restock.set_template(
            session, business_id=principal.business_id, body=template.body
        )

    confirmation = await restock.confirm_batch(
        session,
        business_id=principal.business_id,
        event=event,
        template=template,
        batch_preview=batch_preview,
        approved_by_user_id=principal.user_id,
        idempotency_key=restock.batch_key(business_id=principal.business_id, request_key=key),
    )
    if confirmation.queued:
        batch_id = str(confirmation.batch.id)
        await schedule(
            session,
            business_id=principal.business_id,
            job_type=JobType.restock_batch_dispatch,
            idempotency_key=f"restock:{batch_id}:0",
            run_at=datetime.now(UTC),
            payload={"business_id": str(principal.business_id), "batch_id": batch_id},
        )
    await session.commit()

    return ConfirmOut(
        batch_id=str(confirmation.batch.id),
        queued=confirmation.queued,
        duplicates=confirmation.duplicates,
        skipped=[
            SkippedOut(customer_id=str(customer_id), reason=reason)
            for customer_id, reason in confirmation.skipped
        ],
        stock_warning=confirmation.stock_warning,
    )


class DeliveryItemOut(BaseModel):
    """One recipient's delivery state (RP-10)."""

    id: str
    customer_id: str
    channel: str
    status: str
    skip_reason: str | None = None
    error_code: str | None = None
    attempt_count: int
    provider_message_id: str | None = None
    sent_at: str | None = None
    delivered_at: str | None = None


class DeliveryHistoryOut(BaseModel):
    items: list[DeliveryItemOut] = []


@router.get("/restocks/{event_id}/notifications")
async def restock_delivery_history(
    event_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> DeliveryHistoryOut:
    """Per recipient: pending, sent, delivered, failed or skipped with the reason."""
    await _event_or_404(session, principal.business_id, event_id)
    messages = await restock.delivery_history(
        session, business_id=principal.business_id, event_id=event_id
    )
    return DeliveryHistoryOut(
        items=[
            DeliveryItemOut(
                id=str(message.id),
                customer_id=str(message.customer_id),
                channel=message.channel,
                status=message.status,
                skip_reason=message.skip_reason,
                error_code=message.error_code,
                attempt_count=message.attempt_count,
                provider_message_id=message.provider_message_id,
                sent_at=message.sent_at.isoformat() if message.sent_at else None,
                delivered_at=message.delivered_at.isoformat() if message.delivered_at else None,
            )
            for message in messages
        ]
    )


def _default_contact(customer: Customer, channel: str) -> str | None:
    """The customer's own address for this channel, when the body carries none."""
    if channel == "email":
        return customer.email_normalised
    if channel == "sms":
        return customer.phone_e164
    return None


async def _event_or_404(
    session: AsyncSession, business_id: uuid.UUID, event_id: uuid.UUID
) -> RestockEvent:
    event = await session.scalar(
        select(RestockEvent).where(
            RestockEvent.business_id == business_id,
            RestockEvent.id == event_id,
        )
    )
    if event is None:
        raise NotFound("No such restock event.")
    return event


async def _template_or_404(
    session: AsyncSession, business_id: uuid.UUID, template_id: uuid.UUID
) -> MessageTemplate:
    template = await session.scalar(
        select(MessageTemplate).where(
            MessageTemplate.business_id == business_id,
            MessageTemplate.id == template_id,
            MessageTemplate.is_active.is_(True),
        )
    )
    if template is None:
        raise NotFound("No such message template.")
    return template
