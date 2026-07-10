"""Contract tests for the always-on endpoints (contracts/app-api.md).

GET /       -> 200 {"message": "ok", "instance_id": "<...>"}
GET /health -> 200 {"status": "healthy", "instance_id": "<...>"}
"""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_root_returns_ok_with_instance_id():
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.json()
    assert body["message"] == "ok"
    assert "instance_id" in body
    assert isinstance(body["instance_id"], str)
    assert body["instance_id"]  # non-empty


def test_health_returns_healthy_with_instance_id():
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "healthy"
    assert "instance_id" in body
    assert isinstance(body["instance_id"], str)
    assert body["instance_id"]


def test_health_is_never_impacted_by_default_state():
    # With no chaos configured, health must be a clean 200.
    for _ in range(10):
        assert client.get("/health").status_code == 200
