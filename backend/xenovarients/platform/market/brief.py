"""Optional Market Intelligence snapshot-to-brief summary path."""

import json
import re
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from xenovarients.core.config import get_settings
from xenovarients.platform.llm.client import LlmUnavailable, OllamaClient
from xenovarients.platform.llm.guard import sanitize_for_llm

_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_BANGLA_TO_ASCII = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


class MarketBriefPayload(BaseModel):
    summary_en: str = Field(min_length=1, max_length=2000)
    summary_bn: str = Field(min_length=1, max_length=2000)
    abstained: bool = False
    cited_sources: list[str] = Field(default_factory=list, max_length=8)


def approved_snapshot_fields(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Extract only non-PII, verified snapshot fields for brief generation."""
    prices = snapshot.get("prices") or {}
    demand = snapshot.get("demand") or {}
    competition = snapshot.get("competition") or {}
    quality = snapshot.get("quality") or {}
    sources = snapshot.get("sources") or []
    return {
        "keyword": snapshot.get("keyword"),
        "captured_at": snapshot.get("captured_at"),
        "expires_at": snapshot.get("expires_at"),
        "stale": bool(snapshot.get("stale", False)),
        "quality": {
            "score": quality.get("score"),
            "label": quality.get("label"),
        },
        "prices": {
            "available": bool(prices.get("available")),
            "reason": prices.get("reason"),
            "currency": prices.get("currency"),
            "min": prices.get("min"),
            "p25": prices.get("p25"),
            "median": prices.get("median"),
            "p75": prices.get("p75"),
            "max": prices.get("max"),
            "sample": prices.get("sample"),
        },
        "demand": {
            "available": bool(demand.get("available")),
            "reason": demand.get("reason"),
            "level": demand.get("level"),
            "current_index": demand.get("current_index"),
            "change_pct": demand.get("change_pct"),
            "direction": demand.get("direction"),
        },
        "competition": {
            "available": bool(competition.get("available")),
            "reason": competition.get("reason"),
            "seller_count": competition.get("seller_count"),
            "listing_count": competition.get("listing_count"),
            "density": competition.get("density"),
        },
        "sources": [
            {"id": s.get("id"), "label": s.get("label"), "status": s.get("status")}
            for s in sources
            if isinstance(s, dict)
        ],
    }


def _snapshot_numbers(approved: dict[str, Any]) -> set[str]:
    text = json.dumps(approved).translate(_BANGLA_TO_ASCII)
    return {m.group(0) for m in _NUMBER_RE.finditer(text)}


def _extract_json(raw: str) -> Any:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            text = "\n".join(lines[1:-1]).strip()
    return json.loads(text)


async def generate_market_brief(
    snapshot: dict[str, Any],
    *,
    client: OllamaClient | None = None,
) -> dict[str, Any]:
    """Generate a bilingual brief for ``snapshot`` or return a graceful disabled/fallback view."""
    settings = get_settings()
    model_tag = (settings.market_intelligence_chat_model or "").strip()
    if not model_tag:
        return {
            "available": False,
            "reason": "disabled",
            "model": None,
            "snapshot": snapshot,
        }

    approved = approved_snapshot_fields(snapshot)
    allowed_sources = {
        str(s["id"]) for s in approved["sources"] if isinstance(s.get("id"), str)
    }
    allowed_numbers = _snapshot_numbers(approved)

    prompt = [
        {
            "role": "system",
            "content": (
                "Summarize the verified market snapshot in concise English (`summary_en`) "
                "and Bangla (`summary_bn`). State freshness and missing panels explicitly. "
                "Never invent prices, counts, or demand numbers not present in the snapshot. "
                "Respond as JSON with keys summary_en, summary_bn, abstained, cited_sources."
            ),
        },
        {
            "role": "user",
            "content": sanitize_for_llm(json.dumps(approved, ensure_ascii=False)),
        },
    ]

    llm = client or OllamaClient(chat_model=model_tag)
    try:
        chat_res = await llm.chat_with_usage(
            prompt,
            format_schema=MarketBriefPayload.model_json_schema(),
            model=model_tag,
        )
        brief = MarketBriefPayload.model_validate(_extract_json(chat_res.content))
    except (LlmUnavailable, ValueError, ValidationError):
        return {
            "available": False,
            "reason": "model_unavailable",
            "model": model_tag,
            "snapshot": snapshot,
        }

    cited = [s for s in brief.cited_sources if s in allowed_sources]
    if len(cited) != len(brief.cited_sources):
        return {
            "available": False,
            "reason": "invalid_source_reference",
            "model": model_tag,
            "snapshot": snapshot,
        }

    combined_summary = f"{brief.summary_en} {brief.summary_bn}".translate(_BANGLA_TO_ASCII)
    emitted_numbers = {m.group(0) for m in _NUMBER_RE.finditer(combined_summary)}
    if not emitted_numbers.issubset(allowed_numbers):
        return {
            "available": False,
            "reason": "unverified_numeric_claim",
            "model": model_tag,
            "snapshot": snapshot,
        }

    return {
        "available": True,
        "model": chat_res.model or model_tag,
        "summary_en": brief.summary_en,
        "summary_bn": brief.summary_bn,
        "abstained": brief.abstained,
        "cited_sources": cited,
        "snapshot": snapshot,
    }
