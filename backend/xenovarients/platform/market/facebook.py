"""Meta Ad Library (Facebook & Instagram) ad trend signal source for Bangladesh."""

from typing import Any
from urllib.parse import quote_plus

import httpx

from xenovarients.core.config import get_settings
from xenovarients.platform.channels import META_GRAPH_URL
from xenovarients.platform.market.daraz import MarketSourceError
from xenovarients.platform.market.types import FacebookAdItem, FacebookAdSummary

_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
_AD_LIBRARY_FIELDS = (
    "id,ad_creation_time,page_id,page_name,ad_snapshot_url,publisher_platforms"
)


class FacebookSourceUnconfigured(MarketSourceError):
    """Raised when no Meta Ad Library access token is configured."""


def ad_library_web_url(keyword: str) -> str:
    """Public Meta Ad Library search URL filtered to active ads in Bangladesh."""
    encoded = quote_plus(keyword.strip())
    return (
        "https://www.facebook.com/ads/library/"
        f"?active_status=active&ad_type=all&country=BD&q={encoded}&search_type=keyword_unordered"
    )


def parse_ad_library(payload: dict[str, Any], *, source_url: str) -> FacebookAdSummary:
    """Map Meta Graph ``ads_archive`` JSON to normalised ``FacebookAdSummary``."""
    items = payload.get("data")
    if not isinstance(items, list):
        raise MarketSourceError("Meta Ad Library returned an unexpected payload.")
    ads: list[FacebookAdItem] = []
    for row in items:
        if not isinstance(row, dict):
            continue
        ad_id = str(row.get("id") or "").strip()
        if not ad_id:
            continue
        raw_platforms = row.get("publisher_platforms") or []
        platforms = tuple(
            str(p).strip().lower()
            for p in raw_platforms
            if isinstance(p, str) and p.strip()
        )
        ads.append(
            FacebookAdItem(
                ad_id=ad_id,
                page_id=str(row.get("page_id") or "").strip() or None,
                page_name=str(row.get("page_name") or "").strip() or None,
                created_at=str(row.get("ad_creation_time") or "").strip() or None,
                snapshot_url=str(row.get("ad_snapshot_url") or "").strip() or None,
                platforms=platforms,
            )
        )
    return FacebookAdSummary(ads=tuple(ads), source_url=source_url)


async def fetch_facebook_ads(
    keyword: str,
    *,
    access_token: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> FacebookAdSummary:
    """Fetch active Facebook/Instagram ads in Bangladesh for ``keyword``."""
    settings = get_settings()
    token = (
        access_token
        or settings.meta_ad_library_token
        or settings.meta_page_access_token
        or ""
    ).strip()
    source_url = ad_library_web_url(keyword)
    if not token:
        raise FacebookSourceUnconfigured(
            "Meta Ad Library token not configured (set META_AD_LIBRARY_TOKEN)."
        )

    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=True)
    try:
        response = await client.get(
            f"{META_GRAPH_URL}/ads_archive",
            params={
                "access_token": token,
                "search_terms": keyword.strip(),
                "ad_reached_countries": '["BD"]',
                "ad_active_status": "ACTIVE",
                "ad_type": "ALL",
                "fields": _AD_LIBRARY_FIELDS,
                "limit": 25,
            },
        )
        if response.status_code != 200:
            detail = ""
            try:
                err_body = response.json()
                detail = str((err_body.get("error") or {}).get("message") or "").strip()
            except ValueError:
                pass
            raise MarketSourceError(
                f"Meta Ad Library answered HTTP {response.status_code}"
                + (f": {detail}" if detail else ".")
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise MarketSourceError("Meta Ad Library returned non-JSON data.") from exc
        return parse_ad_library(payload, source_url=source_url)
    except httpx.HTTPError as exc:
        raise MarketSourceError(
            f"Meta Ad Library did not respond ({exc.__class__.__name__})."
        ) from exc
    finally:
        if owns_client:
            await client.aclose()
