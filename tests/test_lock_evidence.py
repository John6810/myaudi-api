"""Incomplete access telemetry cannot prove that the vehicle is locked."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import main
import server
from audi_connect.vehicle import AudiVehicle
from audi_connect.watcher import check_vehicles


def vehicle_with(doors):
    auth = AsyncMock()
    auth.get_stored_vehicle_data.return_value = {
        "fuelStatus": {"rangeStatus": {"value": {"totalRange_km": 50, "carCapturedTimestamp": "now"}}},
        "access": {"accessStatus": {"value": {"doors": doors}}},
    }
    auth.get_stored_position.return_value = None
    auth.get_tripdata.return_value = {}
    return AudiVehicle(auth, {"vin": "demo"})


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["missing", "duplicate", "contradiction", "locked", "unlocked", "open"])
async def test_night_and_watch_use_explicit_access(kind):
    doors = [{"name": name, "status": ["closed", "locked"]}
             for name in ("frontLeft", "frontRight", "rearLeft", "rearRight", "trunk")]
    if kind == "missing":
        doors.clear()
    elif kind == "duplicate":
        doors.insert(0, {"name": "trunk", "status": ["closed", "unlocked"]})
    elif kind == "contradiction":
        doors[-1]["status"].append("unlocked")
    elif kind == "unlocked":
        doors[-1]["status"] = ["closed", "unlocked"]
    elif kind == "open":
        doors[-1]["status"] = ["open", "locked"]
    car = vehicle_with(doors)
    states, alert = {}, AsyncMock()
    await check_vehicles([car], states)
    await server._goodnight_check([car], alert)
    if kind == "locked":
        alert.assert_not_awaited()
        assert states[car.vin]["locked"] == "Locked"
    elif kind in ("open", "unlocked"):
        alert.assert_awaited_once_with(car, ["unlocked"], {"locked": False})
        assert states[car.vin]["locked"] != "Locked"
    else:
        alert.assert_awaited_once_with(car, ["lock_unknown"], {"locked": None})
        assert states[car.vin]["locked"] == "Unknown"
        assert car.sensor_access[0] is None
        assert car.access_state["state"] == "unknown"
        assert car.secure is not True


@pytest.mark.asyncio
async def test_duplicate_window_cannot_prove_security():
    names = ("frontLeft", "frontRight", "rearLeft", "rearRight")
    car = vehicle_with([{"name": name, "status": ["closed", "locked"]} for name in (*names, "trunk")])
    access = car._auth.get_stored_vehicle_data.return_value["access"]["accessStatus"]["value"]
    access["windows"] = [{"name": "frontLeft", "status": ["open"]}]
    access["windows"].extend({"name": name, "status": ["closed"]} for name in (*names, "sunRoof"))
    await car.update(trips=False)
    assert car.access_state["state"] == "locked"
    assert car.access_state["secure"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("brief", [True, False])
async def test_cli_partial_status_does_not_claim_locked(monkeypatch, capsys, brief):
    car = vehicle_with([])

    async def select(args, callback):
        await callback(car, args)

    monkeypatch.setattr(main, "for_each_vehicle", select)
    await main.cmd_status(SimpleNamespace(brief=brief))
    output = capsys.readouterr().out
    assert "Unknown" in output and "50 km" in output
    assert not any(line.endswith("Locked") for line in output.splitlines())
