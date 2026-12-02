"""Offline Market Intelligence snapshot-to-brief dataset builder (zero PII)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from xenovarients.platform.market.brief import approved_snapshot_fields


def build_training_examples(snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert cleared snapshots into split-safe instruction examples grouped by keyword."""
    examples: list[dict[str, Any]] = []
    for snap in snapshots:
        approved = approved_snapshot_fields(snap)
        keyword = str(approved.get("keyword") or "unknown")
        prices = approved["prices"]
        demand = approved["demand"]
        stale = approved["stale"]
        freshness = "stale" if stale else "fresh"

        if prices["available"]:
            price_en = (
                f"Recorded {prices['currency']} price range is {prices['min']}–{prices['max']} "
                f"(median {prices['median']}, {prices['sample']} listings)."
            )
            price_bn = (
                f"{prices['currency']} মূল্যের পরিসর {prices['min']}–{prices['max']} "
                f"(গড় মধ্যমা {prices['median']}, {prices['sample']}টি লিস্টিং)।"
            )
        else:
            price_en = f"Price data is unavailable ({prices.get('reason') or 'missing'})."
            price_bn = "মূল্যের তথ্য পাওয়া যায়নি।"

        if demand["available"]:
            demand_en = f"Demand level is {demand['level']} (index {demand['current_index']})."
            demand_bn = f"চাহিদার স্তর {demand['level']} (সূচক {demand['current_index']})।"
        else:
            demand_en = f"Demand data is unavailable ({demand.get('reason') or 'missing'})."
            demand_bn = "চাহিদার তথ্য পাওয়া যায়নি।"

        abstained = not prices["available"] and not demand["available"]
        target = {
            "summary_en": (
                f"Snapshot for {keyword} ({freshness}, captured {approved['captured_at']}): "
                f"{price_en} {demand_en}"
            ),
            "summary_bn": f"{keyword} স্ন্যাপশট ({freshness}): {price_bn} {demand_bn}",
            "abstained": abstained,
            "cited_sources": [s["id"] for s in approved["sources"] if s.get("status") == "ok"],
        }
        examples.append(
            {
                "split_group": f"{keyword.lower()}::{str(approved['captured_at'])[:10]}",
                "input": approved,
                "output": target,
            }
        )
    return examples


def split_by_group(
    examples: list[dict[str, Any]], *, holdout_fraction: float = 0.2
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Hold out entire product/period groups so paraphrases stay in a single split."""
    groups = sorted({ex["split_group"] for ex in examples})
    cutoff = max(1, int(len(groups) * (1.0 - holdout_fraction))) if len(groups) > 1 else len(groups)
    train_groups = set(groups[:cutoff])
    train = [ex for ex in examples if ex["split_group"] in train_groups]
    val = [ex for ex in examples if ex["split_group"] not in train_groups]
    return train, val


def export_jsonl(examples: list[dict[str, Any]], out_path: Path) -> None:
    lines = [json.dumps(ex, ensure_ascii=False) for ex in examples]
    out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
