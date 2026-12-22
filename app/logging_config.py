"""Structured JSON logging with per-request correlation IDs.

Why JSON logs in production?
- Log aggregators (Render logs, Datadog, Loki, CloudWatch) parse fields directly
  instead of relying on fragile regexes.
- Attaching `request_id` via `contextvars` lets us trace one request across
  router -> service -> cache -> DB -> background task in async code safely.
"""

import contextvars
import json
import logging
from datetime import UTC, datetime

# ContextVar is async-safe: each concurrent FastAPI request gets its own isolated ID.
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class JsonLogFormatter(logging.Formatter):
    """Formats every LogRecord as a single compact JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        # Attach optional structured context passed via `logger.info("...", extra={"fields": {...}})`.
        extra_fields = getattr(record, "fields", None)
        if isinstance(extra_fields, dict):
            payload.update(extra_fields)

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger once with JSON formatting."""
    root = logging.getLogger()
    root.setLevel(level.upper())

    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())

    # Replace any existing handlers (e.g., uvicorn defaults) so logs aren't duplicated.
    root.handlers.clear()
    root.addHandler(handler)
