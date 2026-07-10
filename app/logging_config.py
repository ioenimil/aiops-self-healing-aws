"""Structured JSON logging for the demo app (data-model.md RequestLogEntry, research.md R4).

One JSON object is emitted to stdout per request; Docker's awslogs driver ships
stdout to the CloudWatch log group. The keys match RequestLogEntry exactly so
later log-based root-cause analysis can parse them.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import Any


class JsonFormatter(logging.Formatter):
    """Render a log record as a single-line JSON object.

    If the record carries a ``request`` dict (our RequestLogEntry payload) it is
    emitted verbatim; otherwise a minimal envelope is produced so stray log
    lines are still valid JSON.
    """

    def format(self, record: logging.LogRecord) -> str:
        payload = getattr(record, "request", None)
        if isinstance(payload, dict):
            return json.dumps(payload, separators=(",", ":"))
        envelope: dict[str, Any] = {
            "timestamp": _now_iso(),
            "level": record.levelname,
            "message": record.getMessage(),
        }
        return json.dumps(envelope, separators=(",", ":"))


def _now_iso() -> str:
    """UTC ISO-8601 timestamp with millisecond precision and trailing Z."""
    return (
        datetime.now(timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%S.") + f"{datetime.now(timezone.utc).microsecond // 1000:03d}Z"
    )


def get_request_logger() -> logging.Logger:
    """Return the singleton request logger wired to stdout with JSON output."""
    logger = logging.getLogger("app.request")
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def build_log_entry(
    *,
    method: str,
    path: str,
    status: int,
    duration_ms: float,
    instance_id: str,
    chaos: dict[str, Any],
) -> dict[str, Any]:
    """Assemble a RequestLogEntry dict (data-model.md)."""
    return {
        "timestamp": _now_iso(),
        "level": "ERROR" if status >= 500 else "INFO",
        "method": method,
        "path": path,
        "status": status,
        "duration_ms": round(duration_ms, 2),
        "instance_id": instance_id,
        "chaos": chaos,
    }


def log_request(entry: dict[str, Any]) -> None:
    """Emit one RequestLogEntry as a JSON line."""
    logger = get_request_logger()
    level = logging.ERROR if entry.get("status", 200) >= 500 else logging.INFO
    logger.log(level, "request", extra={"request": entry})
