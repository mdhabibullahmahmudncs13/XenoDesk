"""Owner/admin preview and confirmation for historical Customer Genome orders."""

import csv
import hashlib
import io
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import APIRouter, Depends, Form, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.api.deps import Principal, get_tenant_session, require_admin
from xenovarients.api.errors import BadRequest, NotFound
from xenovarients.core.config import get_settings
from xenovarients.models.tenancy import Business
from xenovarients.platform import audit, order_import

router = APIRouter(prefix="/api/v1/customer-genome/order-imports", tags=["customer-genome"])


class Preview(order_import.ImportReport):
    confirmation: str


def _preview_key() -> str:
    return "genome-order-preview:" + get_settings().jwt_secret


def _preview_claims(content: bytes, principal: Principal) -> dict[str, str]:
    return {
        "digest": hashlib.sha256(content).hexdigest(),
        "business": str(principal.business_id),
        "user": str(principal.user_id),
    }


async def _read(file: UploadFile) -> bytes:
    content = await file.read(order_import.MAX_FILE_BYTES + 1)
    if len(content) > order_import.MAX_FILE_BYTES:
        raise BadRequest("Upload a CSV at most 1 MiB in size.")
    return content


@router.get("/template")
async def template(_: Principal = Depends(require_admin)) -> Response:
    output = io.StringIO()
    csv.writer(output).writerow(order_import.COLUMNS)
    return Response(
        output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="orders-template.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/preview")
async def preview(
    file: UploadFile,
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> Preview:
    business = await session.get(Business, principal.business_id)
    if business is None:
        raise NotFound("Business not found.")
    content = await _read(file)
    plan = await order_import.plan_import(
        session, business_id=business.id, currency=business.currency, content=content
    )
    claims = _preview_claims(content, principal)
    token = jwt.encode(
        {**claims, "exp": datetime.now(UTC) + timedelta(minutes=15)},
        _preview_key(),
        algorithm="HS256",
    )
    return Preview(**plan.report.model_dump(), confirmation=token)


@router.post("/confirm")
async def confirm(
    file: UploadFile,
    confirmation: str = Form(max_length=1024),
    principal: Principal = Depends(require_admin),
    session: AsyncSession = Depends(get_tenant_session),
) -> order_import.ImportReport:
    content = await _read(file)
    message = "Preview this file again before importing it."
    expected = _preview_claims(content, principal)
    try:
        claims = jwt.decode(
            confirmation, _preview_key(), algorithms=["HS256"], options={"require": ["exp"]}
        )
    except jwt.PyJWTError as exc:
        raise BadRequest(message) from exc
    if any(claims.get(key) != value for key, value in expected.items()):
        raise BadRequest(message)
    # Serialize confirms for this business and validate against the committed mirror again.
    business = await session.scalar(
        select(Business).where(Business.id == principal.business_id).with_for_update()
    )
    if business is None:
        raise NotFound("Business not found.")
    plan = await order_import.plan_import(
        session, business_id=business.id, currency=business.currency, content=content
    )
    if plan.report.issues or not plan.orders:
        return plan.report
    await order_import.apply_import(session, business_id=business.id, plan=plan)
    await audit.record(
        session,
        business_id=business.id,
        actor_user_id=principal.user_id,
        action=order_import.IMPORT_ACTION,
        target_type="customer_orders",
        target_id=expected["digest"],
        metadata=plan.report.model_dump(exclude={"issues"}),
    )
    await session.commit()
    return plan.report
