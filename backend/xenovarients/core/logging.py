"""Structured JSON logging with request correlation and service identity."""

import json
import logging
import sys
from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
service_name_var: ContextVar[str] = ContextVar("service_name", default="api")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "level": record.levelname,
            "service": getattr(record, "service", None) or service_name_var.get(),
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None) or request_id_var.get(),
        }
        for key in (
            "business_id",
            "user_id",
            "route",
            "job_type",
            "job_id",
            "latency_ms",
            "outcome",
        ):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

    # SQLAlchemy's echo is configured separately via Settings.db_echo.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
