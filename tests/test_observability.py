"""Tests for the observability surface: /metrics, /ready, and request-id middleware."""

import logging
import re
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import server as api_module


def test_uvicorn_error_removes_private_trace_and_request_id():
    logger = logging.getLogger("uvicorn.error")
    token = api_module.request_id_ctx.set("https://example.invalid/private-marker")
    try:
        try:
            raise RuntimeError("private-marker")
        except RuntimeError as exc:
            record = logger.makeRecord(logger.name, 40, "", 0, "Failed", (),
                                       (type(exc), exc, exc.__traceback__))
        api_module.RequestIdFilter().filter(record)
        logger.filter(record)
        output = logging.Formatter("%(request_id)s %(message)s").format(record)
        assert "private-marker" not in output
        assert "RuntimeError" in output
    finally:
        api_module.request_id_ctx.reset(token)


@pytest.fixture
def tc(monkeypatch):
    """TestClient with a configured API key so protected endpoints don't 503."""
    monkeypatch.setattr(api_module, "AUDI_API_KEY", "test-key")
    monkeypatch.setattr(api_module.client, "ensure_auth", AsyncMock(return_value=True))
    monkeypatch.setattr(api_module.client, "update_vehicles", AsyncMock(return_value=None))
    monkeypatch.setattr(api_module.client, "vehicles", [])
    return TestClient(api_module.app)


def test_metrics_endpoint_returns_200_and_text_format(tc):
    response = tc.get("/metrics")
    assert response.status_code == 200
    # Prometheus exposition format is text/plain.
    assert response.headers["content-type"].startswith("text/plain")
    # At least one of our business counters must appear (registered at import time).
    assert "audi_auth_refresh_total" in response.text


def test_metrics_endpoint_does_not_require_api_key(tc):
    # No X-API-Key header — Prometheus has no way to send one.
    response = tc.get("/metrics")
    assert response.status_code == 200


def test_ready_returns_503_when_not_authenticated(tc, monkeypatch):
    monkeypatch.setattr(api_module.client, "authenticated", False)
    response = tc.get("/ready")
    assert response.status_code == 503
    assert response.json()["detail"] == "Not authenticated to Audi Connect"


def test_ready_returns_200_when_authenticated(tc, monkeypatch):
    monkeypatch.setattr(api_module.client, "authenticated", True)
    response = tc.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_ready_during_cooldown_is_passive_and_recovers_at_deadline(tc, monkeypatch):
    client = api_module.client
    monkeypatch.setattr(client, "authenticated", True)
    monkeypatch.setattr(client, "_auth_retry_after", 1000)
    now = 999
    monkeypatch.setattr(api_module, "monotonic", lambda: now)
    assert tc.get("/ready").status_code == 503
    assert tc.get("/health").status_code == 200
    now = 1000
    assert tc.get("/ready").status_code == 200
    client.ensure_auth.assert_not_awaited()


def test_ready_does_not_require_api_key(tc, monkeypatch):
    # /ready is for kubelet — never returns 401, even without the key header.
    monkeypatch.setattr(api_module.client, "authenticated", True)
    response = tc.get("/ready")
    assert response.status_code != 401


def test_request_id_header_returned_when_not_provided(tc):
    response = tc.get("/health")
    assert "X-Request-ID" in response.headers
    rid = response.headers["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{12}", rid), f"unexpected rid format: {rid!r}"


def test_request_id_echoed_when_provided(tc):
    response = tc.get("/health", headers={"X-Request-ID": "abc123"})
    assert response.headers["X-Request-ID"] == "abc123"
