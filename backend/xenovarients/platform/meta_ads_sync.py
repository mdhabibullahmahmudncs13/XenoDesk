"""Read-only Meta Marketing API insights sync into `ad_insight_snapshots`."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xenovarients.core.security import decrypt_secret
from xenovarients.models.ads import (
    AdAccountConnection,
    AdInsightSnapshot,
    AdObjective,
    AdScope,
    AdSourceTier,
)
from xenovarients.platform.channels import META_GRAPH_URL

logger = logging.getLogger(__name__)

_OBJECTIVE_MAP = {
    "CONVERSIONS": AdObjective.sales.value,
    "OUTCOME_SALES": AdObjective.sales.value,
    "PRODUCT_CATALOG_SALES": AdObjective.sales.value,
    "LINK_CLICKS": AdObjective.traffic.value,
    "OUTCOME_TRAFFIC": AdObjective.traffic.value,
    "LEAD_GENERATION": AdObjective.leads.value,
    "OUTCOME_LEADS": AdObjective.leads.value,
}


@dataclass(frozen=True)
class AdsSyncResult:
    synced: int
    accounts_checked: int
    errors: tuple[str, ...] = ()


def _float_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _action_count(actions: Any, target_types: set[str]) -> float | None:
    if not isinstance(actions, list):
        return None
    total = 0.0
    found = False
    for row in actions:
        if not isinstance(row, dict):
            continue
        if str(row.get("action_type") or "") in target_types:
            val = _float_or_none(row.get("value"))
            if val is not None:
                total += val
                found = True
    return total if found else None


def _parse_insight_row(row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    raw_obj = str(row.get("objective") or "").upper()
    objective = _OBJECTIVE_MAP.get(raw_obj, AdObjective.sales.value)
    spend = _float_or_none(row.get("spend"))
    conversions = _action_count(
        row.get("actions"), {"purchase", "offsite_conversion.fb_pixel_purchase"}
    )
    leads = _action_count(row.get("actions"), {"lead", "onsite_conversion.lead_grouped"})
    cpa = round(spend / conversions, 4) if spend is not None and conversions else None
    cost_per_lead = round(spend / leads, 4) if spend is not None and leads else None

    metrics: dict[str, Any] = {
        "ad_name": row.get("ad_name"),
        "impressions": _int_or_none(row.get("impressions")),
        "clicks": _int_or_none(row.get("clicks")),
        "spend": spend,
        "ctr": _float_or_none(row.get("ctr")),
        "cpc": _float_or_none(row.get("cpc")),
        "conversions": conversions,
        "cpa": cpa,
        "roas": _float_or_none(row.get("purchase_roas")),
        "leads": leads,
        "cost_per_lead": cost_per_lead,
    }
    return objective, metrics


async def sync_own_ad_insights(
    session: AsyncSession,
    *,
    business_id: uuid.UUID,
) -> AdsSyncResult:
    """Pull read-only ad insights from connected Meta ad accounts."""
    connections = list(
        (
            await session.execute(
                select(AdAccountConnection).where(
                    AdAccountConnection.business_id == business_id,
                    AdAccountConnection.provider == "meta",
                )
            )
        )
        .scalars()
        .all()
    )
    if not connections:
        return AdsSyncResult(
            synced=0,
            accounts_checked=0,
            errors=("No Meta ad account connected yet.",),
        )

    synced = 0
    errors: list[str] = []
    now = datetime.now(UTC)

    async with httpx.AsyncClient(timeout=10.0) as client:
        for conn in connections:
            token = decrypt_secret(conn.access_token_encrypted)
            if not token:
                errors.append(f"Account {conn.external_account_id} has unreadable token.")
                continue
            account_path = (
                conn.external_account_id
                if conn.external_account_id.startswith("act_")
                else f"act_{conn.external_account_id}"
            )
            try:
                resp = await client.get(
                    f"{META_GRAPH_URL}/{account_path}/insights",
                    params={
                        "level": "ad",
                        "date_preset": "last_7d",
                        "fields": (
                            "ad_id,ad_name,objective,impressions,clicks,spend,cpc,ctr,actions"
                        ),
                    },
                    headers={"Authorization": f"Bearer {token}"},
                )
                payload = resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                errors.append(f"Account {conn.external_account_id}: {exc}")
                continue

            if resp.status_code >= 400 or not isinstance(payload, dict):
                err = payload.get("error") if isinstance(payload, dict) else None
                msg = (
                    err.get("message")
                    if isinstance(err, dict) and err.get("message")
                    else f"HTTP {resp.status_code}"
                )
                errors.append(f"Account {conn.external_account_id}: {msg}")
                continue

            rows = payload.get("data")
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                objective, metrics = _parse_insight_row(row)
                session.add(
                    AdInsightSnapshot(
                        business_id=business_id,
                        scope=AdScope.own.value,
                        account_id=conn.external_account_id,
                        ad_id=str(row.get("ad_id") or "") or None,
                        objective=objective,
                        source_tier=AdSourceTier.meta_api.value,
                        metrics=metrics,
                        fetched_at=now,
                        synced_at=now,
                    )
                )
                synced += 1

    if synced:
        await session.flush()
    return AdsSyncResult(synced=synced, accounts_checked=len(connections), errors=tuple(errors))
