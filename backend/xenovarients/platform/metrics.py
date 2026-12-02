"""Lightweight Prometheus-format metrics registry with strictly bounded labels."""

from __future__ import annotations

import threading
from collections import defaultdict

_LOCK = threading.Lock()

_http_requests: dict[tuple[str, str, str], int] = defaultdict(int)
_http_duration_buckets: dict[tuple[str, str], int] = defaultdict(int)
_http_duration_sum: dict[str, float] = defaultdict(float)
_http_duration_count: dict[str, int] = defaultdict(int)
_jobs_total: dict[tuple[str, str], int] = defaultdict(int)
_ollama_calls: dict[str, int] = defaultdict(int)
_mcp_calls: dict[tuple[str, str, str], int] = defaultdict(int)

_LATENCY_BUCKETS_MS = (10, 50, 100, 250, 500, 1000, 2500, 5000)


def _esc(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def record_http_request(*, method: str, route: str, status: int, duration_ms: float) -> None:
    status_str = str(status)
    with _LOCK:
        _http_requests[(method, route, status_str)] += 1
        _http_duration_sum[route] += duration_ms
        _http_duration_count[route] += 1
        for bound in _LATENCY_BUCKETS_MS:
            if duration_ms <= bound:
                _http_duration_buckets[(route, str(bound))] += 1
        _http_duration_buckets[(route, "+Inf")] += 1


def record_job_outcome(*, job_type: str, outcome: str) -> None:
    with _LOCK:
        _jobs_total[(job_type, outcome)] += 1


def record_ollama_outcome(*, outcome: str) -> None:
    with _LOCK:
        _ollama_calls[outcome] += 1


def record_mcp_outcome(*, server: str, tool: str, outcome: str) -> None:
    with _LOCK:
        _mcp_calls[(server, tool, outcome)] += 1


def render_prometheus(*, mongo_trace_failures: int = 0) -> str:
    """Render all metrics in Prometheus text exposition format 0.0.4."""
    lines: list[str] = []
    with _LOCK:
        lines.append(
            "# HELP xenodesk_http_requests_total Total HTTP requests by method, route, status."
        )
        lines.append("# TYPE xenodesk_http_requests_total counter")
        for (method, route, status), count in sorted(_http_requests.items()):
            lines.append(
                f'xenodesk_http_requests_total{{method="{_esc(method)}",'
                f'route="{_esc(route)}",status="{_esc(status)}"}} {count}'
            )

        lines.append(
            "# HELP xenodesk_http_request_duration_ms HTTP request duration histogram in ms."
        )
        lines.append("# TYPE xenodesk_http_request_duration_ms histogram")
        for route in sorted(_http_duration_count):
            for bound in (*[str(b) for b in _LATENCY_BUCKETS_MS], "+Inf"):
                bval = _http_duration_buckets.get((route, bound), 0)
                lines.append(
                    f'xenodesk_http_request_duration_ms_bucket{{route="{_esc(route)}",'
                    f'le="{bound}"}} {bval}'
                )
            lines.append(
                f'xenodesk_http_request_duration_ms_sum{{route="{_esc(route)}"}} '
                f"{_http_duration_sum[route]:.3f}"
            )
            lines.append(
                f'xenodesk_http_request_duration_ms_count{{route="{_esc(route)}"}} '
                f"{_http_duration_count[route]}"
            )

        lines.append("# HELP xenodesk_jobs_total Background job executions by type and outcome.")
        lines.append("# TYPE xenodesk_jobs_total counter")
        for (job_type, outcome), count in sorted(_jobs_total.items()):
            lines.append(
                f'xenodesk_jobs_total{{job_type="{_esc(job_type)}",'
                f'outcome="{_esc(outcome)}"}} {count}'
            )

        lines.append("# HELP xenodesk_ollama_calls_total Workspace Ollama calls by outcome.")
        lines.append("# TYPE xenodesk_ollama_calls_total counter")
        for outcome, count in sorted(_ollama_calls.items()):
            lines.append(f'xenodesk_ollama_calls_total{{outcome="{_esc(outcome)}"}} {count}')

        lines.append("# HELP xenodesk_mcp_calls_total Workspace MCP tool invocations.")
        lines.append("# TYPE xenodesk_mcp_calls_total counter")
        for (server, tool, outcome), count in sorted(_mcp_calls.items()):
            lines.append(
                f'xenodesk_mcp_calls_total{{server="{_esc(server)}",'
                f'tool="{_esc(tool)}",outcome="{_esc(outcome)}"}} {count}'
            )

        lines.append("# HELP xenodesk_mongo_trace_failures_total Failed MongoDB trace writes.")
        lines.append("# TYPE xenodesk_mongo_trace_failures_total counter")
        lines.append(f"xenodesk_mongo_trace_failures_total {mongo_trace_failures}")

    return "\n".join(lines) + "\n"
