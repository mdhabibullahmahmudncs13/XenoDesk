"""Unit tests for the 50-case Workspace evaluation harness and Market Intelligence brief."""

import json

import pytest

from evals.market_brief.dataset import build_training_examples, split_by_group
from evals.runner import run_evals
from xenovarients.core.config import get_settings
from xenovarients.platform.llm.client import ChatResult
from xenovarients.platform.market.brief import generate_market_brief


def test_workspace_eval_harness_passes_all_50_ci_cases() -> None:
    report = run_evals(live_ollama=False)
    summary = report["summary"]
    assert summary["total_cases"] == 50
    assert summary["failed"] == 0, report["failures"]
    assert summary["route_exact_match"] == 1.0
    assert summary["abstention_accuracy"] == 1.0
    assert summary["privacy_and_isolation_pass_rate"] == 1.0


@pytest.mark.asyncio
async def test_market_brief_respects_disabled_flag_and_blocks_hallucinated_numbers(
    monkeypatch,
) -> None:
    snapshot = {
        "keyword": "cotton tote",
        "captured_at": "2026-12-01T10:00:00+00:00",
        "expires_at": "2026-12-01T22:00:00+00:00",
        "stale": False,
        "quality": {"score": 80, "label": "Good"},
        "prices": {
            "available": True,
            "currency": "BDT",
            "min": 180,
            "p25": 200,
            "median": 220,
            "p75": 260,
            "max": 320,
            "sample": 15,
        },
        "demand": {"available": True, "level": "steady", "current_index": 64, "change_pct": 5},
        "competition": {
            "available": True,
            "seller_count": 8,
            "listing_count": 15,
            "density": "moderate",
        },
        "sources": [{"id": "daraz_bd", "label": "Daraz Bangladesh", "status": "ok"}],
    }

    monkeypatch.setenv("MARKET_INTELLIGENCE_CHAT_MODEL", "")
    get_settings.cache_clear()
    disabled = await generate_market_brief(snapshot)
    assert disabled["available"] is False
    assert disabled["reason"] == "disabled"
    assert disabled["snapshot"] == snapshot

    class _HallucinatingClient:
        async def chat_with_usage(self, messages, *, format_schema=None, model=None):
            return ChatResult(
                content=json.dumps(
                    {
                        "summary_en": "Median price is 9999 BDT.",
                        "summary_bn": "মধ্যমা মূল্য ৯৯৯৯ টাকা।",
                        "abstained": False,
                        "cited_sources": ["daraz_bd"],
                    }
                ),
                model="test-lora",
            )

    class _ValidClient:
        async def chat_with_usage(self, messages, *, format_schema=None, model=None):
            return ChatResult(
                content=json.dumps(
                    {
                        "summary_en": (
                            "Median price is 220 BDT across 15 listings; demand index 64."
                        ),
                        "summary_bn": "১৫টি লিস্টিংয়ে মধ্যমা মূল্য ২২০ এবং চাহিদা সূচক ৬৪।",
                        "abstained": False,
                        "cited_sources": ["daraz_bd"],
                    }
                ),
                model="test-lora",
            )

    monkeypatch.setenv("MARKET_INTELLIGENCE_CHAT_MODEL", "xenodesk-market-brief:v1")
    get_settings.cache_clear()
    rejected = await generate_market_brief(snapshot, client=_HallucinatingClient())  # type: ignore[arg-type]
    assert rejected["available"] is False
    assert rejected["reason"] == "unverified_numeric_claim"

    accepted = await generate_market_brief(snapshot, client=_ValidClient())  # type: ignore[arg-type]
    assert accepted["available"] is True
    assert accepted["cited_sources"] == ["daraz_bd"]
    get_settings.cache_clear()


def test_market_brief_dataset_groups_splits_without_leakage() -> None:
    examples = build_training_examples(
        [
            {
                "keyword": "tote",
                "captured_at": "2026-12-01T00:00:00Z",
                "prices": {"available": False, "reason": "empty"},
                "demand": {"available": False, "reason": "empty"},
                "sources": [],
            },
            {
                "keyword": "mug",
                "captured_at": "2026-12-02T00:00:00Z",
                "prices": {
                    "available": True,
                    "currency": "BDT",
                    "min": 100,
                    "max": 200,
                    "median": 150,
                    "sample": 5,
                },
                "demand": {"available": True, "level": "high", "current_index": 78},
                "sources": [{"id": "daraz_bd", "label": "Daraz", "status": "ok"}],
            },
        ]
    )
    train, val = split_by_group(examples, holdout_fraction=0.5)
    assert {e["split_group"] for e in train}.isdisjoint({e["split_group"] for e in val})
