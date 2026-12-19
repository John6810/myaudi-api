"""Warning lamps use the existing shared poll and never turn missing data into zero."""

import copy
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from audi_connect.models import VehicleDataResponse
from audi_connect.vehicle import AudiVehicle
import server


STAMP = "2026-12-18T06:00:00Z"
LAMP = {"text": "Please add washer fluid", "category": "LIGHTING", "priority": "1",
        "icon": "data:image/svg+xml;base64,large-image", "privateMetadata": "omit"}


def payload(value):
    return {"vehicleHealthWarnings": {"warningLights": {"value": value}}}


def vehicle(data):
    v = AudiVehicle(AsyncMock(), {"vin": "TEST"})
    v._vehicle_data = VehicleDataResponse(data)
    v.status_available = True
    return v


def test_active_warning_is_sanitized_and_has_capture_time():
    data = payload({"warningLights": [LAMP], "carCapturedTimestamp": STAMP})
    original = copy.deepcopy(data)
    result = vehicle(data).get_dashboard()["warning_lights"]
    assert result == {"available": True, "count": 1,
                      "items": [{k: LAMP[k] for k in ("text", "category", "priority")}],
                      "captured_at": STAMP}
    assert data == original


@pytest.mark.parametrize("value", [{}, {"warningLights": []}])
def test_reported_empty_value_is_zero(value):
    assert vehicle(payload(value)).warning_lights == {
        "available": True, "count": 0, "items": [], "captured_at": None}


def test_q4_report_with_timestamp_and_mileage_but_no_lamps():
    # https://github.com/audiconnect/audi_connect_ha/discussions/338
    result = vehicle(payload({"carCapturedTimestamp": STAMP, "mileage_km": 12357})).warning_lights
    assert result == {"available": True, "count": 0, "items": [], "captured_at": STAMP}


@pytest.mark.parametrize("data", [
    {}, {"vehicleHealthWarnings": None}, {"vehicleHealthWarnings": {"error": "failed"}},
    {"vehicleHealthWarnings": {"warningLights": {"error": {"message": "failed"}}}},
    payload(None), payload([]), payload({"warningLights": None}),
    payload({"unexpectedField": "not an empty report"}),
    payload({"warningLights": {"text": "unexpected shape"}}),
    payload({"warningLights": [LAMP, "malformed lamp"]}),
])
def test_missing_or_unreadable_is_not_no_warnings(data):
    assert vehicle(data).warning_lights == {
        "available": False, "count": None, "items": None, "captured_at": None}


def test_empty_warnings_do_not_mask_outage_of_other_jobs():
    data = payload({})
    data["measurements"] = {"odometerStatus": {"error": {"message": "Bad Gateway"}}}
    assert vehicle(data).warning_lights["available"] is False
    # A partial error alongside real readings does not invalidate the warning report.
    data["charging"] = {"batteryStatus": {"value": {"currentSOC_pct": 64, "carCapturedTimestamp": STAMP}}}
    assert vehicle(data).warning_lights["count"] == 0


def test_unknown_lamp_fields_do_not_reduce_count():
    assert vehicle(payload({"warningLights": [{"futureField": "unknown"}]})).warning_lights["count"] == 1


@pytest.mark.asyncio
async def test_warning_clears_and_missing_report_becomes_unavailable():
    v = vehicle({})
    v._auth.get_stored_vehicle_data = AsyncMock(side_effect=[
        payload({"warningLights": [LAMP]}), payload({}), {},
    ])
    for expected in (1, 0, None):
        await v._fetch_vehicle_data()
        assert v.warning_lights["count"] == expected
    assert v._auth.get_stored_vehicle_data.await_count == 3


def test_status_endpoint_reuses_one_shared_poll_and_cache(monkeypatch):
    v = vehicle({})
    v._auth.get_stored_vehicle_data = AsyncMock(return_value=payload({"warningLights": [LAMP]}))
    v._auth.get_stored_position = AsyncMock(return_value=None)
    v._auth.get_tripdata = AsyncMock(return_value={})
    client = server.AudiClient()
    client.authenticated = True
    client.ensure_auth = AsyncMock(return_value=True)
    client.vehicles = [v]
    monkeypatch.setattr(server, "client", client)
    monkeypatch.setattr(server, "AUDI_API_KEY", "offline-test")
    tc = TestClient(server.app)
    for _ in range(2):
        response = tc.get("/status", headers={"X-API-Key": "offline-test"})
        assert response.status_code == 200
        assert response.json()["vehicles"][0]["warning_lights"]["count"] == 1
    v._auth.get_stored_vehicle_data.assert_awaited_once_with("TEST")
    v._auth.get_stored_position.assert_awaited_once_with("TEST")
    # The existing update path is unchanged, including its legacy-trip stubs.
    assert v._auth.get_tripdata.await_count == 2
