"""FastAPI demo service for the self-healing lab.

Always-on ``GET /`` and ``GET /health`` plus operator-triggered ``/chaos/*``
fault-injection routes, all covered by a per-request middleware that emits one
structured JSON log line (data-model.md RequestLogEntry). Faults apply to ``/``
only — ``/health`` and ``/chaos/*`` are always exempt (Constitution III).
"""

from __future__ import annotations

import asyncio
import time
import urllib.error
import urllib.request
from functools import lru_cache

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app import chaos
from app.logging_config import build_log_entry, log_request

app = FastAPI(title="aiops-selfheal demo app")

# EC2 IMDSv2 metadata endpoints for the instance id, with a local fallback.
_IMDS_TOKEN_URL = "http://169.254.169.254/latest/api/token"
_IMDS_ID_URL = "http://169.254.169.254/latest/meta-data/instance-id"


@lru_cache(maxsize=1)
def get_instance_id() -> str:
    """Return the EC2 instance id (IMDSv2), or ``local`` when off-instance.

    Cached: the id is stable for the life of the process, and we never want a
    metadata timeout on the hot request path.
    """
    try:
        token_req = urllib.request.Request(
            _IMDS_TOKEN_URL,
            method="PUT",
            headers={"X-aws-ec2-metadata-token-ttl-seconds": "21600"},
        )
        token = urllib.request.urlopen(token_req, timeout=0.3).read().decode()
        id_req = urllib.request.Request(
            _IMDS_ID_URL, headers={"X-aws-ec2-metadata-token": token}
        )
        return urllib.request.urlopen(id_req, timeout=0.3).read().decode()
    except (urllib.error.URLError, OSError, TimeoutError):
        return "local"


def chaos_snapshot() -> dict:
    """Current chaos state, included in every request log line."""
    return chaos.state.snapshot()


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Emit exactly one RequestLogEntry JSON line per request."""
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000.0
    log_request(
        build_log_entry(
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            duration_ms=duration_ms,
            instance_id=get_instance_id(),
            chaos=chaos_snapshot(),
        )
    )
    return response


@app.get("/")
async def root() -> JSONResponse:
    """Normal traffic endpoint — subject to injected error/latency faults."""
    # Error injection first: an errored request is not delayed.
    if chaos.state.should_error():
        raise HTTPException(status_code=500, detail="chaos: injected error")
    # Latency injection: fixed delay on successful responses only.
    if chaos.state.latency_ms > 0:
        await asyncio.sleep(chaos.state.latency_ms / 1000.0)
    return JSONResponse({"message": "ok", "instance_id": get_instance_id()})


@app.get("/health")
async def health() -> JSONResponse:
    """ALB health-check target — never affected by chaos faults."""
    return JSONResponse({"status": "healthy", "instance_id": get_instance_id()})


# --- Chaos-injection endpoints (contracts/app-api.md). Query bounds give 422
# automatically and leave state unchanged on invalid input. Never faulted. ---


@app.post("/chaos/errors")
async def chaos_errors(
    rate: float = Query(..., ge=chaos.RATE_MIN, le=chaos.RATE_MAX)
) -> dict:
    chaos.state.set_error_rate(rate)
    return {"error_rate": chaos.state.error_rate}


@app.post("/chaos/latency")
async def chaos_latency(
    ms: int = Query(..., ge=chaos.LATENCY_MIN_MS, le=chaos.LATENCY_MAX_MS)
) -> dict:
    chaos.state.set_latency(ms)
    return {"latency_ms": chaos.state.latency_ms}


@app.post("/chaos/cpu")
async def chaos_cpu(
    seconds: int = Query(..., ge=chaos.CPU_MIN_S, le=chaos.CPU_MAX_S)
) -> dict:
    deadline = chaos.state.start_cpu_burn(seconds)
    return {
        "cpu_burn_seconds": seconds,
        "burning_until": deadline.isoformat().replace("+00:00", "Z"),
    }


@app.post("/chaos/reset")
async def chaos_reset() -> dict:
    chaos.state.reset()
    return chaos.state.snapshot()
