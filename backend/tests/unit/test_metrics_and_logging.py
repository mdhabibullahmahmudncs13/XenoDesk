"""Unit tests for Prometheus metrics exposition and JSON structured logging correlation."""

import json
import logging

from fastapi.testclient import TestClient

from xenovarients.core.logging import JsonFormatter, request_id_var, service_name_var
from xenovarients.main import create_app
from xenovarients.platform.metrics import (
    record_http_request,
    record_job_outcome,
    record_mcp_outcome,
    record_ollama_outcome,
    render_prometheus,
)


def test_prometheus_metrics_endpoint_and_labels() -> None:
    record_http_request(method="GET", route="/health", status=200, duration_ms=4.5)
    record_job_outcome(job_type="graph_projection", outcome="done")
    record_ollama_outcome(outcome="provider_fallback")
    record_mcp_outcome(server="restock", tool="preview_batch", outcome="success")

    text = render_prometheus(mongo_trace_failures=2)
    assert 'xenodesk_http_requests_total{method="GET",route="/health",status="200"}' in text
    assert 'xenodesk_jobs_total{job_type="graph_projection",outcome="done"}' in text
    assert 'xenodesk_ollama_calls_total{outcome="provider_fallback"}' in text
    assert (
        'xenodesk_mcp_calls_total{server="restock",tool="preview_batch",outcome="success"}'
        in text
    )
    assert "xenodesk_mongo_trace_failures_total 2" in text

    app = create_app()
    with TestClient(app) as client:
        resp = client.get("/metrics")
    assert resp.status_code == 200
    assert "xenodesk_http_requests_total" in resp.text


def test_json_formatter_includes_service_and_correlation_fields() -> None:
    formatter = JsonFormatter()
    tok_req = request_id_var.set("req-corr-42")
    tok_svc = service_name_var.set("worker")
    try:
        record = logging.LogRecord(
            name="xenovarients.jobs.runner",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Job completed",
            args=(),
            exc_info=None,
        )
        record.job_type = "source_sync"
        record.outcome = "done"
        parsed = json.loads(formatter.format(record))
    finally:
        request_id_var.reset(tok_req)
        service_name_var.reset(tok_svc)

    assert parsed["service"] == "worker"
    assert parsed["request_id"] == "req-corr-42"
    assert parsed["job_type"] == "source_sync"
    assert parsed["outcome"] == "done"
