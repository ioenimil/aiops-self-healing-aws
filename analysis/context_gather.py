"""Evidence gathering for the analysis Lambda (contracts/analysis-flow.md
step 3).

Everything here is best-effort: each source is wrapped individually and a
failure becomes a `gather_errors` caveat passed to the prompt, never an
exception out of gather(). Truncation rules (data-model.md): log line ≤ 500
chars, scaling-activity cause ≤ 300 chars, whole bundle ≤ ~24 KB.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:  # circular-import guard: engine imports this module
    from analysis.engine import Config, Deps

logger = logging.getLogger(__name__)

LOG_LINE_MAX_CHARS = 500
CAUSE_MAX_CHARS = 300
BUNDLE_MAX_BYTES = 24_000
MAX_LOG_LINES = 50
MAX_ACTIVITIES = 10
LOG_WINDOW_MINUTES = 15
ACTIVITY_WINDOW_HOURS = 1
INSIGHTS_POLL_INTERVAL_SECONDS = 2

INSIGHTS_QUERY = (
    'fields @timestamp, @message | filter level = "ERROR" '
    "| sort @timestamp desc | limit 50"
)


@dataclass
class LogLine:
    timestamp: str
    message: str  # the raw JSON log line, clipped to LOG_LINE_MAX_CHARS

    def render(self) -> str:
        return f"{self.timestamp} {self.message}"


@dataclass
class ScalingActivity:
    start_time: str
    status: str
    description: str
    cause: str  # clipped to CAUSE_MAX_CHARS

    def render(self) -> str:
        return f"{self.start_time} [{self.status}] {self.description} — {self.cause}"


@dataclass
class AnalysisContext:
    """The evidence bundle handed to the model. Size-capped (research.md R3)."""

    alarm_name: str
    alarm_description: str
    alarm_reason: str
    state_changed_at: str
    error_logs: list[LogLine] = field(default_factory=list)
    scaling_activities: list[ScalingActivity] = field(default_factory=list)
    gather_errors: list[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        """No log AND no scaling evidence — triggers the grounding guard (R5)."""
        return not self.error_logs and not self.scaling_activities

    def size_bytes(self) -> int:
        parts = [
            self.alarm_name,
            self.alarm_description,
            self.alarm_reason,
            self.state_changed_at,
            *(line.render() for line in self.error_logs),
            *(activity.render() for activity in self.scaling_activities),
            *self.gather_errors,
        ]
        return sum(len(part.encode("utf-8", errors="replace")) for part in parts)

    def truncate_to_budget(self) -> None:
        """Drop the oldest log lines (list tail — newest first) until the
        bundle fits BUNDLE_MAX_BYTES."""
        while self.error_logs and self.size_bytes() > BUNDLE_MAX_BYTES:
            self.error_logs.pop()


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def alarm_fields(event: dict[str, Any]) -> AnalysisContext:
    """Extract the alarm section of the context from the EventBridge event
    (no API call)."""
    detail = event.get("detail") or {}
    state = detail.get("state") or {}
    configuration = detail.get("configuration") or {}
    return AnalysisContext(
        alarm_name=detail.get("alarmName") or "unknown",
        alarm_description=configuration.get("description") or "",
        alarm_reason=state.get("reason") or "",
        state_changed_at=state.get("timestamp") or "",
    )


def _gather_error_logs(context: AnalysisContext, cfg: Config, deps: Deps) -> None:
    """Logs Insights over [state ts − 15 min, state ts + settle], ERROR-level,
    limit 50, polled at 2 s up to cfg.insights_poll_seconds."""
    try:
        state_ts = _parse_iso(context.state_changed_at)
    except (ValueError, AttributeError, TypeError):
        state_ts = deps.now()
    start = state_ts - timedelta(minutes=LOG_WINDOW_MINUTES)
    end = state_ts + timedelta(seconds=cfg.settle_seconds)

    query_id = deps.start_insights_query(
        cfg.log_group_name,
        int(start.timestamp()),
        int(end.timestamp()),
        INSIGHTS_QUERY,
    )
    deadline = deps.now() + timedelta(seconds=cfg.insights_poll_seconds)
    while True:
        result = deps.get_insights_results(query_id)
        status = result.get("status")
        if status == "Complete":
            break
        if status in ("Failed", "Cancelled", "Timeout"):
            raise RuntimeError(f"insights query ended with status {status}")
        if deps.now() >= deadline:
            raise TimeoutError(
                f"insights query still {status} after {cfg.insights_poll_seconds}s"
            )
        deps.sleep(INSIGHTS_POLL_INTERVAL_SECONDS)

    for row in result.get("results", [])[:MAX_LOG_LINES]:
        values = {cell.get("field"): cell.get("value", "") for cell in row}
        context.error_logs.append(
            LogLine(
                timestamp=values.get("@timestamp", ""),
                message=(values.get("@message") or "")[:LOG_LINE_MAX_CHARS],
            )
        )


def _gather_scaling_activities(
    context: AnalysisContext, cfg: Config, deps: Deps
) -> None:
    cutoff = deps.now() - timedelta(hours=ACTIVITY_WINDOW_HOURS)
    activities = deps.describe_scaling_activities(cfg.asg_name)
    kept: list[ScalingActivity] = []
    for activity in activities:
        start_time = activity.get("StartTime")
        if isinstance(start_time, datetime):
            if start_time < cutoff:
                continue
            start_rendered = start_time.astimezone(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
        else:
            start_rendered = str(start_time or "")
        kept.append(
            ScalingActivity(
                start_time=start_rendered,
                status=activity.get("StatusCode", ""),
                description=activity.get("Description", ""),
                cause=(activity.get("Cause") or "")[:CAUSE_MAX_CHARS],
            )
        )
        if len(kept) >= MAX_ACTIVITIES:
            break
    context.scaling_activities = kept


def gather(event: dict[str, Any], cfg: Config, deps: Deps) -> AnalysisContext:
    """Assemble the evidence bundle. Never raises: partial failures become
    gather_errors caveats and an empty bundle still proceeds (FR-007)."""
    context = alarm_fields(event)

    try:
        _gather_error_logs(context, cfg, deps)
    except Exception as error:  # noqa: BLE001 — best-effort by contract
        logger.exception("error-log gathering failed")
        context.gather_errors.append(f"error-log query failed: {error}")

    try:
        _gather_scaling_activities(context, cfg, deps)
    except Exception as error:  # noqa: BLE001 — best-effort by contract
        logger.exception("scaling-activity gathering failed")
        context.gather_errors.append(f"scaling-activity lookup failed: {error}")

    context.truncate_to_budget()
    return context
