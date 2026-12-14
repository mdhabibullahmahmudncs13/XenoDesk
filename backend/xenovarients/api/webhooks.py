"""Inbound webhook endpoints.

These are the only endpoints without an auth header. The provider's signature *is*
the authentication, so the path carries the business id and the request body carries
the proof.

The response is ``202 Accepted`` with ``{received, duplicate}``. Processing happens
after the response — a provider that waits for slow processing will time out and
retry, and the retry must not create a second event.
"""

import hmac
import json
import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from xenovarients.api.errors import BadRequest, NotFound, Unauthorized
from xenovarients.core.config import get_settings
from xenovarients.db.session import SessionLocal
from xenovarients.db.tenant import (
    bind_tenant,
    clear_tenant,
    install_tenant_filter,
    reset_tenant,
)
from xenovarients.models.tenancy import Business
from xenovarients.platform.inbound import (
    ChannelWebhookAdapter,
    GenericJsonAdapter,
    MetaWebhookAdapter,
    WhatsappWebhookAdapter,
    ingest,
)
from xenovarients.platform.reviews import schedule_review_request
from xenovarients.platform.source import (
    SourceCustomer,
    SourceOrder,
    SourceOrderItem,
    SourceProduct,
)
from xenovarients.platform.sync import (
    load_rules,
    recompute_figures,
    upsert_customer,
    upsert_order,
    upsert_product,
)
from xenovarients.platform.webhooks import SignatureError, verify_hmac_sha256

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

ADAPTERS: dict[str, ChannelWebhookAdapter] = {
    "messenger": MetaWebhookAdapter(),
    "instagram": MetaWebhookAdapter(channel="instagram"),
    "whatsapp": WhatsappWebhookAdapter(),
    "generic": GenericJsonAdapter(),
}

# The channels Meta signs with the app secret rather than a per-business secret.
META_CHANNELS = frozenset({"messenger", "instagram", "whatsapp"})


@router.post("/messaging/{channel}/{business_id}", status_code=202)
async def receive_messaging_webhook(
    channel: str,
    business_id: uuid.UUID,
    request: Request,
    x_signature: str | None = Header(default=None, alias="X-Signature"),
    x_timestamp: str | None = Header(default=None, alias="X-Timestamp"),
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
) -> Response:
    """Accept an inbound messaging event.

    The business id is in the path so the receiver can look up the webhook secret and
    route the event to the right tenant.
    """
    adapter = ADAPTERS.get(channel)
    if adapter is None:
        raise NotFound(f"No inbound adapter for channel '{channel}'.")

    body = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    if x_signature:
        headers["x-signature"] = x_signature
    if x_timestamp:
        headers["x-timestamp"] = x_timestamp
    if x_hub_signature_256:
        headers["x-hub-signature-256"] = x_hub_signature_256

    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            business = await session.get(Business, business_id)
            if business is None:
                raise NotFound("Business not found.")
            secret = business.webhook_secret or (
                get_settings().meta_app_secret if channel in META_CHANNELS else ""
            )
            if not secret:
                raise Unauthorized("This business has no webhook secret configured.")

            # The event lands in a tenant-scoped table, so both isolation layers must
            # be bound to this business before the write. Without the Postgres session
            # variable the RLS policy rejects the insert — which is the point.
            await bind_tenant(session, str(business_id))

            try:
                stored, duplicate = await ingest(
                    session,
                    business_id=business_id,
                    adapter=adapter,
                    body=body,
                    headers=headers,
                    secret=secret,
                )
            except SignatureError as exc:
                raise Unauthorized(str(exc)) from exc
            except ValueError as exc:
                raise BadRequest("Webhook payload is malformed.") from exc
        finally:
            await session.rollback()
            await clear_tenant(session)
            reset_tenant()

    return Response(
        status_code=202,
        content=f'{{"received": true, "duplicate": {"true" if duplicate else "false"}, '
        f'"stored": {stored}}}',
        media_type="application/json",
    )


@router.get("/messaging/{channel}/{business_id}", status_code=200)
async def messaging_webhook_verify(
    channel: str,
    business_id: uuid.UUID,
    request: Request,
) -> Response:
    """Provider handshake: validate optional verify token and echo the challenge."""
    params = dict(request.query_params)
    challenge = params.get("hub.challenge") or params.get("challenge")
    if challenge is None:
        raise BadRequest("Missing challenge parameter.")
    if channel in META_CHANNELS:
        settings = get_settings()
        expected_token = settings.meta_verify_token
        async with SessionLocal() as session:
            business = await session.get(Business, business_id)
            if business is not None and isinstance(business.settings, dict):
                expected_token = business.settings.get("meta_verify_token") or expected_token
        if expected_token:
            provided = params.get("hub.verify_token") or ""
            if not hmac.compare_digest(provided, str(expected_token)):
                raise Unauthorized("Webhook verify token mismatch.")
    return Response(content=challenge, media_type="text/plain")


class _OrderWebhookItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    product_id: str = Field(min_length=1, max_length=250)
    product_name: str = Field(min_length=1, max_length=255)
    variant_id: str | None = Field(default=None, max_length=250)
    variant_name: str | None = Field(default=None, max_length=255)
    quantity: int = Field(default=1, ge=1, le=1_000_000)
    line_total: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)


class _OrderWebhookCustomer(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    source_customer_id: str = Field(min_length=1, max_length=250)
    name: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=320)


class _OrderWebhookIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    source_order_id: str = Field(min_length=1, max_length=250)
    status: str = Field(min_length=1, max_length=32)
    ordered_at: datetime
    delivered_at: datetime | None = None
    total_amount: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    refund_amount: Decimal = Field(default=Decimal("0.00"), ge=0, max_digits=12, decimal_places=2)
    currency: str = Field(default="BDT", min_length=3, max_length=3)
    customer: _OrderWebhookCustomer
    items: list[_OrderWebhookItem] = Field(default_factory=list, max_length=200)


@router.post("/orders/{business_id}", status_code=202)
async def receive_order_webhook(
    business_id: uuid.UUID,
    request: Request,
    x_signature: str | None = Header(default=None, alias="X-Signature"),
    x_timestamp: str | None = Header(default=None, alias="X-Timestamp"),
) -> dict[str, object]:
    """Signed live store/social-commerce order ingestion (OD-01 push option)."""
    body = await request.body()
    try:
        parsed_ts = int(x_timestamp) if x_timestamp else None
    except ValueError as exc:
        raise Unauthorized("Invalid X-Timestamp header.") from exc

    async with SessionLocal() as session:
        install_tenant_filter(session)
        try:
            business = await session.get(Business, business_id)
            if business is None:
                raise NotFound("Business not found.")
            secret = business.webhook_secret
            if not secret:
                raise Unauthorized("This business has no webhook secret configured.")
            try:
                verify_hmac_sha256(
                    body=body,
                    signature=x_signature or "",
                    secret=secret,
                    timestamp=parsed_ts,
                )
            except SignatureError as exc:
                raise Unauthorized(str(exc)) from exc

            try:
                payload = _OrderWebhookIn.model_validate(json.loads(body))
            except (ValueError, ValidationError) as exc:
                raise BadRequest("Order webhook payload is malformed.") from exc

            await bind_tenant(session, str(business_id))
            seen_products: set[str] = set()
            for item in payload.items:
                if item.product_id in seen_products:
                    continue
                seen_products.add(item.product_id)
                await upsert_product(
                    session,
                    business_id=business_id,
                    record=SourceProduct(
                        source_product_id=item.product_id,
                        name=item.product_name,
                    ),
                )

            customer = await upsert_customer(
                session,
                business_id=business_id,
                record=SourceCustomer(
                    source_customer_id=payload.customer.source_customer_id,
                    name=payload.customer.name,
                    phone=payload.customer.phone,
                    email=payload.customer.email,
                    first_seen_at=payload.ordered_at,
                    last_seen_at=payload.ordered_at,
                    updated_at=payload.ordered_at,
                ),
            )
            order_record = SourceOrder(
                source_order_id=payload.source_order_id,
                source_customer_id=payload.customer.source_customer_id,
                status=payload.status,
                ordered_at=payload.ordered_at,
                delivered_at=payload.delivered_at,
                total_amount=payload.total_amount,
                refund_amount=payload.refund_amount,
                currency=payload.currency.upper(),
                items=tuple(
                    SourceOrderItem(
                        source_product_id=item.product_id,
                        product_name=item.product_name,
                        source_variant_id=item.variant_id,
                        variant_name=item.variant_name,
                        quantity=item.quantity,
                        line_total=item.line_total,
                    )
                    for item in payload.items
                ),
                updated_at=payload.ordered_at,
            )
            order = await upsert_order(
                session,
                business_id=business_id,
                record=order_record,
                rules=load_rules(),
            )
            await recompute_figures(session, business_id=business_id)
            review_req = await schedule_review_request(session, business=business, order=order)
            await session.commit()
            return {
                "received": True,
                "customer_id": str(customer.id),
                "order_id": str(order.id),
                "qualifying": order.qualifying,
                "review_request_scheduled": review_req is not None,
            }
        finally:
            await session.rollback()
            await clear_tenant(session)
            reset_tenant()
