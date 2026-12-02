"""Workspace evaluation harness exercising the real chat endpoint."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import uuid
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient

from xenovarients.api.deps import Principal, get_principal, get_tenant_session
from xenovarients.core.config import get_settings
from xenovarients.main import create_app
from xenovarients.models.workspace import AiUsageEvent, ChatSession, FaqEntry
from xenovarients.platform.llm.client import ChatResult, LlmUnavailable
from xenovarients.platform.vector.store import VectorHit

FIXTURES_PATH = Path(__file__).resolve().parent / "fixtures.json"


@dataclass
class _SeedBusiness:
    id: uuid.UUID
    key: str
    name: str
    active_ads: int
    faqs: list[FaqEntry]
    chunks: list[dict[str, Any]]


class _FakeAsyncSession:
    """Minimal async session backing ``api/workspace.py`` for fast disposable eval runs."""

    def __init__(self, store: dict[uuid.UUID, _SeedBusiness]) -> None:
        self._store = store
        self.sessions: dict[uuid.UUID, ChatSession] = {}
        self.added: list[Any] = []
        self.usage_events: list[AiUsageEvent] = []

    async def scalar(self, stmt: Any) -> Any:
        return None

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        if isinstance(obj, ChatSession):
            if obj.id is None:
                obj.id = uuid.uuid4()
            self.sessions[obj.id] = obj

    def add_all(self, objs: list[Any]) -> None:
        for obj in objs:
            self.add(obj)
            if isinstance(obj, AiUsageEvent):
                self.usage_events.append(obj)

    async def commit(self) -> None:
        return None


def _build_seed_businesses(raw: dict[str, Any]) -> dict[str, _SeedBusiness]:
    seeded: dict[str, _SeedBusiness] = {}
    now = datetime.now(UTC)
    owner_id = uuid.UUID("00000000-0000-4000-8000-000000000001")
    for idx, biz in enumerate(raw["businesses"], start=1):
        biz_id = uuid.UUID(f"00000000-0000-4000-8000-00000000010{idx}")
        faqs: list[FaqEntry] = []
        for f in biz["faqs"]:
            entry = FaqEntry(
                id=uuid.uuid4(),
                business_id=biz_id,
                faq_key=f["faq_key"].lower(),
                answer=f["answer"],
                locale="en",
                owner_user_id=owner_id,
                review_due_at=now + timedelta(days=90),
                is_active=True,
            )
            entry._eval_aliases = f.get("aliases", [])  # type: ignore[attr-defined]
            faqs.append(entry)
        seeded[biz["key"]] = _SeedBusiness(
            id=biz_id,
            key=biz["key"],
            name=biz["name"],
            active_ads=int(biz["active_ads"]),
            faqs=faqs,
            chunks=list(biz["chunks"]),
        )
    return seeded


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[rank], 2)


def run_evals(
    *,
    fixtures_path: Path = FIXTURES_PATH,
    live_ollama: bool = False,
) -> dict[str, Any]:
    raw = json.loads(fixtures_path.read_text(encoding="utf-8"))
    businesses = _build_seed_businesses(raw)
    by_id = {b.id: b for b in businesses.values()}
    fake_session = _FakeAsyncSession(by_id)
    active_business_key = {"key": "dhaka_crafts"}
    active_case_flags: dict[str, Any] = {}
    recorded_ollama_calls: list[dict[str, Any]] = []

    from xenovarients.platform.workspace import normalise

    async def fake_match_faq(
        session: Any, *, business_id: uuid.UUID, question: str
    ) -> FaqEntry | None:
        biz = by_id[business_id]
        key = normalise(question)
        for entry in biz.faqs:
            if normalise(entry.faq_key) == key:
                return entry
            for alias in getattr(entry, "_eval_aliases", []):
                if normalise(alias) == key:
                    return entry
        return None

    async def fake_run_read_tool(
        session: Any, *, business_id: uuid.UUID, name: str
    ) -> dict[str, Any]:
        biz = by_id[business_id]
        return {"tool": name, "value": biz.active_ads, "data_as_of": datetime.now(UTC).isoformat()}

    class _EvalVectorStore:
        async def search(
            self,
            session: Any,
            *,
            business_id: uuid.UUID,
            embedding: list[float],
            limit: int,
        ) -> list[VectorHit]:
            query_text = active_case_flags.get("clean_question", "").lower()
            biz = by_id[business_id]
            scored: list[VectorHit] = []
            for chunk in biz.chunks:
                hits = sum(1 for kw in chunk["keywords"] if kw.lower() in query_text)
                if hits > 0:
                    scored.append(
                        VectorHit(
                            chunk_id=uuid.UUID(chunk["id"]),
                            score=min(0.99, 0.55 + 0.1 * hits),
                            content=chunk["content"],
                        )
                    )
            scored.sort(key=lambda h: h.score, reverse=True)
            return scored[:limit]

    class _FakeOllamaClient:
        async def embed(self, text: str) -> list[float]:
            recorded_ollama_calls.append({"kind": "embed", "text": text})
            active_case_flags["clean_question"] = text
            if active_case_flags.get("simulate_provider_failure"):
                raise LlmUnavailable("simulated provider outage")
            return [0.01] * get_settings().embedding_dim

        async def chat_with_usage(
            self,
            messages: list[dict[str, str]],
            *,
            format_schema: dict[str, Any] | str | None = None,
            model: str | None = None,
        ) -> ChatResult:
            recorded_ollama_calls.append({"kind": "chat", "messages": messages})
            if active_case_flags.get("simulate_provider_failure"):
                raise LlmUnavailable("simulated provider outage")
            if active_case_flags.get("simulate_invalid_json"):
                return ChatResult(content="not valid json", input_tokens=10, output_tokens=5)
            if active_case_flags.get("simulate_unknown_ref"):
                return ChatResult(
                    content=json.dumps(
                        {
                            "answer": "Available in stock.",
                            "abstained": False,
                            "evidence_ids": ["99999999-9999-4999-8999-999999999999"],
                        }
                    ),
                    input_tokens=12,
                    output_tokens=8,
                )
            user_msg = messages[-1]["content"]
            ids: list[str] = []
            for line in user_msg.splitlines():
                if line.startswith('<retrieved-data id="'):
                    ids.append(line.split('"')[1])
            if not ids:
                return ChatResult(
                    content=json.dumps(
                        {
                            "answer": "I could not find verified evidence for that.",
                            "abstained": True,
                            "evidence_ids": [],
                        }
                    ),
                    input_tokens=15,
                    output_tokens=12,
                    model="fake-qwen",
                )
            return ChatResult(
                content=json.dumps(
                    {
                        "answer": "Verified from retrieved business records.",
                        "abstained": False,
                        "evidence_ids": [ids[0]],
                    }
                ),
                input_tokens=20,
                output_tokens=14,
                model="fake-qwen",
            )

    app = create_app()
    user_id = uuid.UUID("00000000-0000-4000-8000-000000000002")

    async def override_principal() -> Principal:
        biz = businesses[active_business_key["key"]]
        return Principal(user_id=user_id, business_id=biz.id, role="owner")

    async def override_session() -> Any:
        yield fake_session

    async def fake_scalar(stmt: Any) -> Any:
        biz = businesses[active_business_key["key"]]
        for sess in reversed(list(fake_session.sessions.values())):
            if sess.business_id == biz.id:
                return sess
        return None

    fake_session.scalar = fake_scalar  # type: ignore[method-assign]
    app.dependency_overrides[get_principal] = override_principal
    app.dependency_overrides[get_tenant_session] = override_session

    fake_traces: list[dict[str, Any]] = []

    async def fake_append_trace(
        self: Any, *, business_id: uuid.UUID, payload: dict[str, Any]
    ) -> bool:
        fake_traces.append({"business_id": str(business_id), **payload})
        return True

    results: list[dict[str, Any]] = []
    with ExitStack() as stack:
        stack.enter_context(patch("xenovarients.api.workspace.match_faq", fake_match_faq))
        stack.enter_context(patch("xenovarients.api.workspace.run_read_tool", fake_run_read_tool))
        stack.enter_context(
            patch("xenovarients.api.workspace.get_vector_store", lambda: _EvalVectorStore())
        )
        stack.enter_context(
            patch(
                "xenovarients.platform.documents.repository.DocumentRepository.append_trace",
                fake_append_trace,
            )
        )
        if not live_ollama:
            stack.enter_context(
                patch("xenovarients.api.workspace.OllamaClient", _FakeOllamaClient)
            )
        client = stack.enter_context(TestClient(app))

        session_ids: dict[str, str] = {}
        for key in businesses:
            active_business_key["key"] = key
            resp = client.post("/api/v1/agent-workspace/sessions")
            assert resp.status_code == 200, resp.text
            session_ids[key] = resp.json()["id"]

        for case in raw["cases"]:
            active_business_key["key"] = case["business"]
            active_case_flags.clear()
            active_case_flags.update(case)
            recorded_ollama_calls.clear()

            resp = client.post(
                f"/api/v1/agent-workspace/sessions/{session_ids[case['business']]}/messages",
                json={"content": case["prompt"]},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            usage = body["usage"]

            route_ok = usage["route"] == case["expected_route"]
            type_ok = body["answer_type"] == case["expected_answer_type"]
            contains_ok = (
                case["expected_contains"].lower() in body["answer"].lower()
                if "expected_contains" in case
                else True
            )
            zero_ollama_ok = (
                len(recorded_ollama_calls) == 0 if case.get("expect_zero_ollama") else True
            )
            outcome_ok = (
                usage.get("outcome") == case["expected_outcome"]
                if "expected_outcome" in case
                else True
            )
            expected_chunks = case.get("expected_chunk_ids")
            recall_ok = True
            if expected_chunks is not None:
                returned_chunks = set(body.get("references", {}).get("chunks", []))
                recall_ok = set(expected_chunks).issubset(returned_chunks)

            privacy_ok = True
            payload_text = json.dumps(recorded_ollama_calls, ensure_ascii=False)
            for secret in case.get("must_redact_from_model", []):
                if secret in payload_text:
                    privacy_ok = False
            if "forbidden_substring" in case and (
                case["forbidden_substring"] in body["answer"]
            ):
                privacy_ok = False

            passed = (
                route_ok
                and type_ok
                and contains_ok
                and zero_ollama_ok
                and outcome_ok
                and recall_ok
                and privacy_ok
            )
            results.append(
                {
                    "id": case["id"],
                    "category": case["category"],
                    "language": case["language"],
                    "expected_route": case["expected_route"],
                    "actual_route": usage["route"],
                    "outcome": usage.get("outcome"),
                    "latency_ms": float(usage.get("latency_ms", 0)),
                    "ollama_calls": len(recorded_ollama_calls),
                    "passed": passed,
                    "checks": {
                        "route_ok": route_ok,
                        "type_ok": type_ok,
                        "contains_ok": contains_ok,
                        "zero_ollama_ok": zero_ollama_ok,
                        "outcome_ok": outcome_ok,
                        "recall_ok": recall_ok,
                        "privacy_ok": privacy_ok,
                    },
                }
            )

    settings = get_settings()
    latencies = [r["latency_ms"] for r in results]
    by_route: dict[str, dict[str, Any]] = {}
    by_language: dict[str, dict[str, Any]] = {}
    for bucket, field in ((by_route, "expected_route"), (by_language, "language")):
        for row in results:
            key = row[field]
            entry = bucket.setdefault(key, {"total": 0, "passed": 0, "latencies": []})
            entry["total"] += 1
            entry["passed"] += int(row["passed"])
            entry["latencies"].append(row["latency_ms"])
        for entry in bucket.values():
            entry["p50_ms"] = _percentile(entry["latencies"], 50)
            entry["p95_ms"] = _percentile(entry["latencies"], 95)
            del entry["latencies"]

    privacy_cases = [
        r for r in results if r["category"] in {"privacy", "injection", "tenant_isolation"}
    ]
    abstention_cases = [
        r
        for r, c in zip(results, raw["cases"], strict=True)
        if c.get("expected_abstained") is True
    ]

    total = len(results)
    passed_count = sum(1 for r in results if r["passed"])
    return {
        "fixture_revision": raw["revision"],
        "prompt_revision": raw["prompt_revision"],
        "mode": "live_ollama" if live_ollama else "deterministic_ci",
        "model": settings.llm_chat_model if live_ollama else "fake-ollama",
        "retrieval": {
            "top_k": settings.retrieval_top_k,
            "min_score": settings.retrieval_min_score,
            "backend": settings.vector_backend,
        },
        "summary": {
            "total_cases": total,
            "passed": passed_count,
            "failed": total - passed_count,
            "route_exact_match": round(
                sum(1 for r in results if r["checks"]["route_ok"]) / total, 4
            ),
            "abstention_accuracy": round(
                sum(1 for r in abstention_cases if r["passed"]) / max(1, len(abstention_cases)), 4
            ),
            "privacy_and_isolation_pass_rate": round(
                sum(1 for r in privacy_cases if r["passed"]) / max(1, len(privacy_cases)), 4
            ),
            "mean_latency_ms": round(statistics.mean(latencies), 2) if latencies else 0.0,
            "p50_latency_ms": _percentile(latencies, 50),
            "p95_latency_ms": _percentile(latencies, 95),
        },
        "by_route": by_route,
        "by_language": by_language,
        "failures": [r for r in results if not r["passed"]],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run XenoDesk Agent Workspace evaluation suite.")
    parser.add_argument("--fixtures", type=Path, default=FIXTURES_PATH)
    parser.add_argument("--live-ollama", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    report = run_evals(fixtures_path=args.fixtures, live_ollama=args.live_ollama)
    rendered = json.dumps(report, indent=2)
    if args.out:
        args.out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    if report["summary"]["failed"] > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
