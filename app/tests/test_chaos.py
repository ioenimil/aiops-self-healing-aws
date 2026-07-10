"""Chaos endpoint + state tests (contracts/app-api.md, data-model.md invariants).

Covers param validation (422, state unchanged), error-rate statistical
behavior with a seeded RNG, reset semantics, and the /health + /chaos/*
exemption from injected faults.
"""

import time

from fastapi.testclient import TestClient

from app import chaos
from app.main import app

client = TestClient(app)


def setup_function():
    client.post("/chaos/reset")
    chaos.rng.seed(1234)


# --- Parameter validation: invalid input -> 422, state unchanged ---


def test_error_rate_out_of_range_rejected_state_unchanged():
    client.post("/chaos/errors?rate=0.3")
    assert chaos.state.error_rate == 0.3
    assert client.post("/chaos/errors?rate=1.5").status_code == 422
    assert client.post("/chaos/errors?rate=-0.1").status_code == 422
    assert client.post("/chaos/errors").status_code == 422  # missing param
    assert chaos.state.error_rate == 0.3  # unchanged by the rejected calls


def test_latency_out_of_range_rejected():
    client.post("/chaos/latency?ms=100")
    assert chaos.state.latency_ms == 100
    assert client.post("/chaos/latency?ms=-5").status_code == 422
    assert client.post("/chaos/latency?ms=30001").status_code == 422
    assert chaos.state.latency_ms == 100


def test_cpu_out_of_range_rejected():
    assert client.post("/chaos/cpu?seconds=-1").status_code == 422
    assert client.post("/chaos/cpu?seconds=301").status_code == 422
    assert chaos.state.is_burning() is False  # no thread started


# --- Error-rate statistical behavior (seeded RNG ~ rate) ---


def test_error_rate_statistical_behavior():
    chaos.rng.seed(42)
    resp = client.post("/chaos/errors?rate=0.5")
    assert resp.status_code == 200
    assert resp.json()["error_rate"] == 0.5

    n, errors = 400, 0
    for _ in range(n):
        if client.get("/").status_code == 500:
            errors += 1
    assert 0.4 < errors / n < 0.6


def test_rate_one_errors_all_root_requests():
    client.post("/chaos/errors?rate=1.0")
    for _ in range(15):
        assert client.get("/").status_code == 500


def test_rate_zero_never_errors():
    client.post("/chaos/errors?rate=0.0")
    for _ in range(15):
        assert client.get("/").status_code == 200


# --- Reset clears all state ---


def test_reset_clears_all_state():
    client.post("/chaos/errors?rate=0.9")
    client.post("/chaos/latency?ms=1000")
    body = client.post("/chaos/reset").json()
    assert body == {"error_rate": 0.0, "latency_ms": 0, "cpu_burning": False}
    assert chaos.state.error_rate == 0.0
    assert chaos.state.latency_ms == 0
    assert chaos.state.is_burning() is False


# --- Fault exemptions: /health and /chaos/* never fail from injected faults ---


def test_health_exempt_from_error_injection():
    client.post("/chaos/errors?rate=1.0")
    for _ in range(20):
        assert client.get("/health").status_code == 200


def test_chaos_routes_reachable_under_full_error_rate():
    client.post("/chaos/errors?rate=1.0")
    # reset must always be reachable to recover the instance.
    assert client.post("/chaos/reset").status_code == 200


def test_latency_not_applied_to_health():
    client.post("/chaos/latency?ms=800")
    start = time.perf_counter()
    client.get("/health")
    assert (time.perf_counter() - start) < 0.5  # no injected delay on /health


# --- Endpoint response shapes ---


def test_errors_echoes_new_state():
    assert client.post("/chaos/errors?rate=0.25").json() == {"error_rate": 0.25}


def test_latency_echoes_new_state():
    assert client.post("/chaos/latency?ms=1200").json() == {"latency_ms": 1200}


def test_cpu_burn_starts_and_reset_stops():
    resp = client.post("/chaos/cpu?seconds=2")
    assert resp.status_code == 200
    body = resp.json()
    assert body["cpu_burn_seconds"] == 2
    assert "burning_until" in body
    assert chaos.state.is_burning() is True
    client.post("/chaos/reset")
    assert chaos.state.is_burning() is False
