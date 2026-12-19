"""Exercise individual polls, never the background loop."""

import asyncio
from unittest.mock import AsyncMock

import pytest

import server
from audi_connect.vehicle import AudiVehicle
from audi_connect.watcher import check_vehicles


@pytest.mark.asyncio
@pytest.mark.parametrize("rest", [False, True])
async def test_one_refresh_per_poll(monkeypatch, rest):
    auth = AsyncMock()
    auth.get_stored_vehicle_data.return_value = {
        "fuelStatus": {"rangeStatus": {"value": {
            "totalRange_km": 200, "carCapturedTimestamp": "2026-01-01T12:00:00Z",
        }}}
    }
    auth.get_stored_position.return_value = None
    auth.get_tripdata.return_value = {}
    car = AudiVehicle(auth, {"vin": "DEMO"})
    client = server.AudiClient()
    client.vehicles = [car]
    monkeypatch.setattr(server, "client", client)
    states = {car.vin: {"locked": "Closed"}}
    changed = AsyncMock()
    if rest:
        await asyncio.gather(server._poll_vehicles(states, changed), client.update_vehicles())
    else:
        await check_vehicles([car], states, on_change=changed)
    changed.assert_awaited_once()
    assert states[car.vin] == car.get_brief(strict=True)
    assert states[car.vin]["locked"] == "Unknown"
    auth.get_stored_vehicle_data.assert_awaited_once()
    auth.get_stored_position.assert_awaited_once()
    # Only the concurrent full read needs trips.
    assert auth.get_tripdata.await_count == (2 if rest else 0)


@pytest.mark.asyncio
async def test_failed_status_cycle_keeps_last_reliable_state():
    auth = AsyncMock()
    auth.get_stored_vehicle_data.return_value = {"fuelStatus": {"rangeStatus": {"value": {
        "totalRange_km": 50, "carCapturedTimestamp": "now",
    }}}}
    auth.get_stored_position.return_value = None
    car = AudiVehicle(auth, {"vin": "demo"})
    before = {"locked": "Closed", "range": "100 km"}
    states = {car.vin: before}
    changed, error = AsyncMock(), AsyncMock()
    auth.get_stored_vehicle_data.side_effect = TimeoutError()
    await check_vehicles([car], states, on_change=changed, on_error=error)
    changed.assert_not_awaited()
    error.assert_awaited_once()
    assert states[car.vin] is before
    auth.get_stored_vehicle_data.side_effect = None
    await check_vehicles([car], states, on_change=changed, on_error=error)
    changed.assert_awaited_once()
    assert changed.await_args.args[1]["range"] == {"old": "100 km", "new": "50 km"}
