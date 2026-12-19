"""Tests for the X-API-Key auth dependency on the FastAPI server."""

from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientConnectionError
from fastapi.testclient import TestClient

import server as api_module
from audi_connect.exceptions import ActionFailedError
from audi_connect.vehicle import AudiVehicle


@pytest.fixture
def client_with_key(monkeypatch):
    """TestClient with AUDI_API_KEY=test-key configured and the Audi backend mocked."""
    monkeypatch.setattr(api_module, "AUDI_API_KEY", "test-key")
    monkeypatch.setattr(api_module.client, "ensure_auth", AsyncMock(return_value=True))
    monkeypatch.setattr(api_module.client, "update_vehicles", AsyncMock(return_value=None))
    monkeypatch.setattr(api_module.client, "vehicles", [])
    monkeypatch.setattr(api_module.client, "authenticated", True)
    return TestClient(api_module.app)


def test_endpoint_returns_401_without_header(client_with_key):
    response = client_with_key.get("/brief")
    assert response.status_code == 401
    assert "Invalid or missing X-API-Key" in response.json()["detail"]


@pytest.mark.parametrize("level,temp,status", [(0, 21.5, 200), (1, 21.55, 200), (0, 21.55, 422)])
def test_climate_precision_contract(client_with_key, monkeypatch, level, temp, status):
    auth = AsyncMock()
    car = AudiVehicle(auth, {"vin": "DEMO"})
    backend = api_module.AudiClient()
    backend.ensure_auth = AsyncMock(return_value=True)
    backend.vehicles = [car]
    monkeypatch.setattr(api_module, "client", backend)
    monkeypatch.setattr(api_module, "AUDI_API_LEVEL", level)
    response = client_with_key.post(
        "/DEMO/climate/start", params={"temp": temp}, headers={"X-API-Key": "test-key"}
    )
    assert response.status_code == status
    if status == 422:
        auth.start_climate_control.assert_not_awaited()
        assert not backend.latest_actions
        assert "0.1" in response.json()["detail"]
    else:
        auth.start_climate_control.assert_awaited_once_with("DEMO", temp_c=temp)
        assert response.json() == {
            "status": "sent", "action": "climate_start", "vin": "DEMO", "temperature": temp,
        }


def test_endpoint_returns_401_with_wrong_key(client_with_key):
    response = client_with_key.get("/brief", headers={"X-API-Key": "wrong-key"})
    assert response.status_code == 401


def test_endpoint_returns_503_when_key_not_configured(monkeypatch):
    monkeypatch.setattr(api_module, "AUDI_API_KEY", "")
    monkeypatch.setattr(api_module.client, "ensure_auth", AsyncMock(return_value=True))
    monkeypatch.setattr(api_module.client, "update_vehicles", AsyncMock(return_value=None))
    monkeypatch.setattr(api_module.client, "vehicles", [])
    with TestClient(api_module.app) as tc:
        response = tc.get("/brief", headers={"X-API-Key": "anything"})
    assert response.status_code == 503
    assert "API key not configured" in response.json()["detail"]


def test_endpoint_returns_200_with_valid_key(client_with_key):
    response = client_with_key.get("/brief", headers={"X-API-Key": "test-key"})
    assert response.status_code == 200
    assert response.json() == {"vehicles": []}


def test_health_endpoint_remains_public(client_with_key):
    # /health must stay open so Kubernetes liveness probes don't need the key.
    response = client_with_key.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] in ("ok", "degraded")


@pytest.mark.parametrize("authenticated", [True, False])
def test_health_never_discloses_fleet(client_with_key, monkeypatch, authenticated):
    car = AudiVehicle(AsyncMock(), {"vin": "private-car", "nickname": "private-title"})
    car.model = "private-model"
    monkeypatch.setattr(api_module.client, "vehicles", [car])
    monkeypatch.setattr(api_module.client, "authenticated", authenticated)
    for headers in ({}, {"X-API-Key": "test-key"}):
        response = client_with_key.get("/health", headers=headers)
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == ("ok" if authenticated else "degraded")
        assert data["authenticated"] is authenticated
        assert data["vehicles"] == []
        assert "private-" not in response.text
        assert {"cache_ttl", "cache_age", "timestamp"} <= data.keys()
    api_module.client.ensure_auth.assert_not_awaited()
    assert client_with_key.get("/vehicles").status_code == 401
    protected = client_with_key.get("/vehicles", headers={"X-API-Key": "test-key"})
    assert protected.json()["vehicles"][0]["vin"] == car.vin


@pytest.mark.parametrize("route,method,error", [
    ("lock", "set_vehicle_lock", ActionFailedError), ("unlock", "set_vehicle_lock", ActionFailedError),
    ("climate/start", "start_climate_control", ActionFailedError), ("climate/stop", "stop_climate_control", ActionFailedError),
    ("heater/start", "start_preheater", ActionFailedError), ("heater/stop", "stop_preheater", ActionFailedError),
    ("unlock", "set_vehicle_lock", ClientConnectionError),
    ("heater/start", "start_preheater", OSError),
])
def test_action_failure_does_not_echo_backend(client_with_key, monkeypatch, route, method, error):
    auth = AsyncMock()
    getattr(auth, method).side_effect = error("https://example.invalid/private-marker")
    client = api_module.AudiClient()
    client.ensure_auth = AsyncMock(return_value=True)
    client.vehicles = [AudiVehicle(auth, {"vin": "demo"})]
    monkeypatch.setattr(api_module, "client", client)
    monkeypatch.setattr(api_module.limiter, "enabled", False)
    response = client_with_key.post(f"/demo/{route}", headers={"X-API-Key": "test-key"})
    assert response.status_code == 500
    assert "private-marker" not in response.text
    assert "vehicle state" in response.json()["detail"]
    getattr(auth, method).assert_awaited_once()


@pytest.mark.parametrize("path", ["/status?vin=private-query", "/last-parked"])
def test_not_found_does_not_echo_inventory(client_with_key, monkeypatch, path):
    car = AudiVehicle(AsyncMock(), {"vin": "private-inventory"})
    monkeypatch.setattr(api_module.client, "vehicles", [car])
    response = client_with_key.get(path, headers={"X-API-Key": "test-key"})
    assert response.status_code == 404
    assert "private-" not in response.text
