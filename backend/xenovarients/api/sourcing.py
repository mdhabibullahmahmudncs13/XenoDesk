import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.deps import Principal, get_principal, get_tenant_session
from xenovarients.models.sourcing import (
    MarketSnapshot,
    SourcingCartListing,
    SourcingProfile,
    SupplierQuote,
    TrackedProduct,
)
from xenovarients.platform.market import run_research
from xenovarients.platform.market.brief import generate_market_brief
from xenovarients.platform.market.listing_resolver import resolve_listing
from xenovarients.platform.market.quote_extraction import (
    DraftQuoteItem,
    confirm_supplier_quote,
    preview_supplier_quote,
)
from xenovarients.platform.onboarding import (
    MAX_LENGTHS,
    STEPS,
    Step,
    closing,
    is_usable,
    line,
    next_step,
    parse_budget,
    parse_channels,
    reask_line,
)

router = APIRouter(prefix="/api/v1/sourcing", tags=["sourcing"])


class ProfileIn(BaseModel):
    business_type: str | None = None
    location: str | None = None
    product_idea: str | None = None
    investment_budget: Decimal | None = Field(default=None, ge=0)
    team_size: str | None = None
    account_type: str | None = None
    experience: str | None = None
    sales_channels: list[str] = []


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_type: str | None
    location: str | None
    product_idea: str | None
    investment_budget: Decimal | None
    team_size: str | None
    account_type: str | None
    experience: str | None
    sales_channels: list[str]


class TrackIn(BaseModel):
    keyword: str = Field(min_length=1, max_length=255)


class CartListingIn(BaseModel):
    listing_id: str = Field(min_length=1, max_length=2048)
    marketplace: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1)
    unit_price: Decimal | None = Field(default=None, ge=0)
    currency: str = Field(default="BDT", min_length=1, max_length=8)
    shipping_estimate: str | None = Field(default=None, max_length=512)


class CartListingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    listing_id: str
    marketplace: str
    title: str
    unit_price: Decimal | None
    currency: str
    shipping_estimate: str | None


class ResolveListingIn(BaseModel):
    query: str = Field(min_length=1, max_length=2048)
    marketplace: str | None = Field(default=None, max_length=64)


class ResolveListingOut(BaseModel):
    listing_id: str
    marketplace: str | None = None
    title: str | None = None
    unit_price: Decimal | None = None
    currency: str | None = None
    shipping_estimate: str | None = None
    source: str
    note: str | None = None


class ResearchIn(BaseModel):
    keyword: str | None = Field(default=None, max_length=255)


class ResearchBriefIn(BaseModel):
    keyword: str | None = Field(default=None, max_length=255)
    snapshot_id: uuid.UUID | None = None


class OnboardingAnswerIn(BaseModel):
    answer: str = Field(min_length=1, max_length=1000)


class OnboardingStepOut(BaseModel):
    complete: bool
    field: str | None
    prompt: str
    options: list[str]
    progress: int
    total: int
    profile: ProfileOut | None


# The onboarding lines are written, not generated. A local model asked to rephrase
# them reliably drops the acknowledgment and asks a generic question instead ("Great!
# Where will you be listing your products?"), which is exactly what made onboarding
# read like a form. The script reacts to the answer every time, is instant, and cannot
# invent a question about a field that does not exist.


def _out(
    profile: SourcingProfile | None,
    *,
    prompt: str,
    index: int,
    step: Step | None,
) -> OnboardingStepOut:
    """One onboarding step as the API returns it."""
    return OnboardingStepOut(
        complete=step is None,
        field=step.field if step is not None else None,
        prompt=prompt,
        options=list(step.options) if step is not None else [],
        progress=index,
        total=len(STEPS),
        profile=ProfileOut.model_validate(profile) if profile is not None else None,
    )


async def _get_profile(
    principal: Principal,
    session: AsyncSession,
) -> SourcingProfile | None:
    return cast(
        "SourcingProfile | None",
        await session.scalar(
            select(SourcingProfile).where(SourcingProfile.business_id == principal.business_id)
        ),
    )


@router.get("/onboarding", response_model=OnboardingStepOut)
async def get_onboarding_step(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> OnboardingStepOut:
    profile = await _get_profile(principal, session)
    index, step = next_step(profile)
    if step is None:
        return _out(profile, prompt=closing(profile), index=index, step=None)
    return _out(profile, prompt=line(profile), index=index, step=step)


@router.post("/onboarding/answer", response_model=OnboardingStepOut)
async def answer_onboarding_step(
    body: OnboardingAnswerIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> OnboardingStepOut:
    profile = await _get_profile(principal, session)
    if profile is None:
        profile = SourcingProfile(
            business_id=principal.business_id,
            user_id=principal.user_id,
            sales_channels=[],
        )
        session.add(profile)
        await session.flush()

    index, step = next_step(profile)
    if step is None:
        await session.commit()
        return _out(profile, prompt=closing(profile), index=index, step=None)

    answer = body.answer.strip()
    if step.field == "investment_budget":
        amount = parse_budget(answer)
        if amount is None:
            # Stay on the question and say it the way a person would, rather than
            # answering a chat message with a 400 and a form error.
            return _out(profile, prompt=reask_line(step.field), index=index, step=step)
        setattr(profile, step.field, amount)
    elif step.field == "sales_channels":
        channels = parse_channels(answer)
        if not channels:
            return _out(profile, prompt=reask_line(step.field), index=index, step=step)
        setattr(profile, step.field, channels)
    else:
        # A greeting or a stray word is not an answer to "where are you selling
        # from?" — stay on the question instead of recording it and echoing it back.
        if not is_usable(step.field, answer):
            return _out(profile, prompt=reask_line(step.field), index=index, step=step)
        setattr(profile, step.field, answer[: MAX_LENGTHS.get(step.field, 255)])

    await session.commit()
    await session.refresh(profile)
    index, upcoming = next_step(profile)
    if upcoming is None:
        return _out(profile, prompt=closing(profile), index=index, step=None)
    return _out(
        profile,
        prompt=line(profile, answered=step.field),
        index=index,
        step=upcoming,
    )


@router.get("/dashboard")
async def dashboard(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict[str, int | str | None]:
    profile = await session.scalar(
        select(SourcingProfile).where(SourcingProfile.business_id == principal.business_id)
    )
    tracked_count = len((await session.execute(select(TrackedProduct.id))).all())
    cart_count = len((await session.execute(select(SourcingCartListing.id))).all())
    return {
        "tracked_product_count": tracked_count,
        "saved_landed_cost": None,
        "net_financial_result": None,
        "next_action": "Open onboarding" if profile is None else "Research",
        "cart_count": cart_count,
    }


def _snapshot_payload(snapshot: MarketSnapshot, *, cached: bool) -> dict[str, Any]:
    payload = dict(snapshot.payload)
    payload["snapshot_id"] = str(snapshot.id)
    payload["cached"] = cached
    payload["stale"] = snapshot.expires_at <= datetime.now(UTC)
    return payload


@router.get("/research/latest")
async def latest_research(
    keyword: str | None = None,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict[str, Any] | None:
    """The newest snapshot for a keyword, so a revisit is free.

    Nothing is recomputed here: this returns exactly what was captured, with its
    original ``captured_at`` and quality score, or ``None`` when nothing was run.
    """
    profile = await _get_profile(principal, session)
    chosen = (keyword or (profile.product_idea if profile else None) or "").strip()
    if not chosen:
        return None
    snapshot = await session.scalar(
        select(MarketSnapshot)
        .where(MarketSnapshot.keyword == chosen.lower())
        .order_by(MarketSnapshot.captured_at.desc())
        .limit(1)
    )
    if snapshot is None:
        return None
    return _snapshot_payload(snapshot, cached=True)


@router.post("/research")
async def run_market_research(
    body: ResearchIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict[str, Any]:
    """Read the free sources, compute the metrics, store and return one snapshot."""
    profile = await _get_profile(principal, session)
    keyword = (body.keyword or (profile.product_idea if profile else None) or "").strip()
    if not keyword:
        raise HTTPException(
            status_code=400,
            detail="Save a product idea in Onboarding first.",
        )
    payload = await run_research(keyword)
    snapshot = MarketSnapshot(
        business_id=principal.business_id,
        user_id=principal.user_id,
        keyword=keyword.lower(),
        captured_at=datetime.fromisoformat(payload["captured_at"]),
        expires_at=datetime.fromisoformat(payload["expires_at"]),
        quality_score=int(payload["quality"]["score"]),
        payload=payload,
    )
    session.add(snapshot)
    await session.commit()
    await session.refresh(snapshot)
    return _snapshot_payload(snapshot, cached=False)


@router.post("/research/brief")
async def summarize_market_research(
    body: ResearchBriefIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict[str, Any]:
    """Generate an optional bilingual market brief from an existing tenant snapshot."""
    snapshot: MarketSnapshot | None = None
    if body.snapshot_id is not None:
        snapshot = await session.scalar(
            select(MarketSnapshot).where(
                MarketSnapshot.business_id == principal.business_id,
                MarketSnapshot.id == body.snapshot_id,
            )
        )
    else:
        profile = await _get_profile(principal, session)
        chosen = (body.keyword or (profile.product_idea if profile else None) or "").strip()
        if chosen:
            snapshot = await session.scalar(
                select(MarketSnapshot)
                .where(
                    MarketSnapshot.business_id == principal.business_id,
                    MarketSnapshot.keyword == chosen.lower(),
                )
                .order_by(MarketSnapshot.captured_at.desc())
                .limit(1)
            )
    if snapshot is None:
        raise HTTPException(status_code=404, detail="No market snapshot found for brief.")
    return await generate_market_brief(_snapshot_payload(snapshot, cached=True))


@router.get("/profile", response_model=ProfileOut | None)
async def get_profile(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> SourcingProfile | None:
    return await _get_profile(principal, session)


@router.put("/profile", response_model=ProfileOut)
async def save_profile(
    body: ProfileIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> SourcingProfile:
    profile = await session.scalar(
        select(SourcingProfile).where(SourcingProfile.business_id == principal.business_id)
    )
    if profile is None:
        profile = SourcingProfile(
            business_id=principal.business_id,
            user_id=principal.user_id,
        )
        session.add(profile)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    await session.commit()
    await session.refresh(profile)
    return profile


@router.post("/products")
async def track_product(
    body: TrackIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict[str, str]:
    keyword = body.keyword.strip().lower()
    existing = await session.scalar(
        select(TrackedProduct).where(
            TrackedProduct.business_id == principal.business_id,
            TrackedProduct.keyword == keyword,
        )
    )
    if existing is None:
        session.add(
            TrackedProduct(
                business_id=principal.business_id,
                user_id=principal.user_id,
                keyword=keyword,
            )
        )
        await session.commit()
    return {"keyword": keyword}


@router.post("/listings/resolve", response_model=ResolveListingOut)
async def resolve_cart_listing(
    body: ResolveListingIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> ResolveListingOut:
    cleaned = body.query.strip()
    existing = await session.scalar(
        select(SourcingCartListing).where(
            SourcingCartListing.business_id == principal.business_id,
            SourcingCartListing.listing_id == cleaned,
        )
    )
    if existing is not None:
        return ResolveListingOut(
            listing_id=existing.listing_id,
            marketplace=existing.marketplace,
            title=existing.title,
            unit_price=existing.unit_price,
            currency=existing.currency,
            shipping_estimate=existing.shipping_estimate,
            source="cart",
            note="Loaded existing listing from your sourcing cart.",
        )

    resolved = await resolve_listing(cleaned, marketplace=body.marketplace)
    return ResolveListingOut(
        listing_id=resolved.listing_id,
        marketplace=resolved.marketplace,
        title=resolved.title,
        unit_price=resolved.unit_price,
        currency=resolved.currency,
        shipping_estimate=resolved.shipping_estimate,
        source=resolved.source,
        note=resolved.note,
    )


class QuoteConfirmIn(BaseModel):
    supplier_name: str | None = Field(default=None, max_length=255)
    keyword: str | None = Field(default=None, max_length=255)
    source_reference: str | None = Field(default=None, max_length=255)
    items: list[DraftQuoteItem] = Field(min_length=1, max_length=50)


class SupplierQuoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    keyword: str | None
    supplier_name: str | None
    source_reference: str | None
    items: list[dict[str, Any]]
    confirmed_at: datetime


@router.get("/quotes", response_model=list[SupplierQuoteOut])
async def list_supplier_quotes(
    keyword: str | None = None,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> list[SupplierQuote]:
    """List confirmed supplier quotes separately from Daraz/Trends snapshots."""
    stmt = select(SupplierQuote).where(SupplierQuote.business_id == principal.business_id)
    if keyword and keyword.strip():
        stmt = stmt.where(SupplierQuote.keyword == keyword.strip().lower())
    stmt = stmt.order_by(SupplierQuote.confirmed_at.desc()).limit(100)
    rows = await session.execute(stmt)
    return list(rows.scalars())


@router.post("/quotes/preview")
async def preview_quote_upload(
    file: UploadFile = File(...),
    keyword: str | None = Form(default=None),
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> dict[str, Any]:
    """Validate PNG/JPEG screenshot, run bounded OCR, and extract draft supplier quote items."""
    raw = await file.read()
    try:
        return await preview_supplier_quote(
            session,
            business_id=principal.business_id,
            uploader_user_id=principal.user_id,
            image_bytes=raw,
            keyword=keyword,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/quotes/{draft_id}/confirm", response_model=SupplierQuoteOut)
async def confirm_quote_upload(
    draft_id: uuid.UUID,
    body: QuoteConfirmIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> SupplierQuote:
    """Revalidate and persist confirmed supplier quote evidence idempotently."""
    try:
        return await confirm_supplier_quote(
            session,
            business_id=principal.business_id,
            actor_user_id=principal.user_id,
            draft_id=draft_id,
            supplier_name=body.supplier_name,
            keyword=body.keyword,
            source_reference=body.source_reference,
            items=body.items,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/cart", response_model=list[CartListingOut])
async def list_cart(
    session: AsyncSession = Depends(get_tenant_session),
) -> list[SourcingCartListing]:
    rows = await session.execute(
        select(SourcingCartListing).order_by(SourcingCartListing.created_at)
    )
    return list(rows.scalars())


@router.post("/cart", response_model=CartListingOut)
async def add_cart_listing(
    body: CartListingIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> SourcingCartListing:
    listing = await session.scalar(
        select(SourcingCartListing).where(
            SourcingCartListing.business_id == principal.business_id,
            SourcingCartListing.listing_id == body.listing_id,
        )
    )
    if listing is None:
        listing = SourcingCartListing(
            business_id=principal.business_id,
            user_id=principal.user_id,
            listing_id=body.listing_id,
            marketplace=body.marketplace,
            title=body.title,
            unit_price=body.unit_price,
            currency=body.currency,
            shipping_estimate=body.shipping_estimate,
        )
        session.add(listing)
    else:
        listing.marketplace = body.marketplace
        listing.title = body.title
        listing.unit_price = body.unit_price
        listing.currency = body.currency
        listing.shipping_estimate = body.shipping_estimate
    await session.commit()
    await session.refresh(listing)
    return listing


@router.delete("/cart/{listing_id}", status_code=204)
async def remove_cart_listing(
    listing_id: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_tenant_session),
) -> None:
    listing = await session.scalar(
        select(SourcingCartListing).where(
            SourcingCartListing.business_id == principal.business_id,
            SourcingCartListing.listing_id == listing_id,
        )
    )
    if listing is None:
        try:
            uid = uuid.UUID(listing_id)
            listing = await session.scalar(
                select(SourcingCartListing).where(
                    SourcingCartListing.business_id == principal.business_id,
                    SourcingCartListing.id == uid,
                )
            )
        except ValueError:
            pass

    if listing is not None:
        await session.delete(listing)
        await session.commit()
