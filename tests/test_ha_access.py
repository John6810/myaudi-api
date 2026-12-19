"""Exercise the sensor with actual telemetry parsing and no network."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

import ha_sensor
from audi_connect.vehicle import AudiVehicle


@pytest.mark.asyncio
@pytest.mark.parametrize("trunk,window,locked,closed", [
    (["locked", "closed"], ["closed"], True, True),
    ("duplicate", ["closed"], None, True),
    ("reverse", ["closed"], None, True),
    (["locked", "closed"], "reverse", True, None),
    (["locked", "closed"], "duplicate", True, None),
    (["unlocked", "closed"], ["open"], False, False),
    (["locked", "open"], None, False, None),
    (None, ["closed"], None, True),
    (["locked"], ["unsupported"], None, None),
    (["unlocked", "locked", "closed"], ["closed", "open"], None, None),
])
async def test_sensor_access(monkeypatch, trunk, window, locked, closed):
    names = ["frontLeft", "frontRight", "rearLeft", "rearRight"]
    doors = [{"name": name, "status": ["closed", "locked"]} for name in names]
    if trunk in ("duplicate", "reverse"):
        doors.extend([{"name": "trunk", "status": [lock, "closed"]} for lock in ("unlocked", "locked")])
        if trunk == "reverse":
            doors.reverse()
    elif trunk is not None:
        doors.append({"name": "trunk", "status": trunk})
    windows = [{"name": name, "status": ["closed"]} for name in names]
    if window in ("duplicate", "reverse"):
        windows.insert(0, {"name": "frontLeft", "status": ["open"]})
        if window == "reverse":
            windows.reverse()
    else:
        windows[0]["status"] = window
    auth = AsyncMock()
    auth.get_stored_vehicle_data.return_value = {"access": {"accessStatus": {"value": {
        "doors": doors, "windows": windows,
    }}}}
    auth.get_stored_position.side_effect = TimeoutError()
    auth.get_tripdata.return_value = {}
    car = AudiVehicle(auth, {"vin": "car"})
    monkeypatch.setattr(ha_sensor, "create_session", MagicMock())
    monkeypatch.setattr(ha_sensor, "connect_and_get_vehicles", AsyncMock(return_value=(auth, [car])))
    data = await ha_sensor.get_vehicle_data()
    assert data["doors_locked"] is locked
    assert data["windows_closed"] is closed
    assert data["latitude"] is data["longitude"] is None
    auth.get_stored_vehicle_data.assert_awaited_once()


def test_sensor_stdout_contains_only_json(monkeypatch, capsys):
    from audi_connect import connection

    monkeypatch.setattr(ha_sensor, "create_session", MagicMock())
    auth = AsyncMock()
    auth.login.return_value = []
    monkeypatch.setattr(connection, "AudiAuth", MagicMock(return_value=auth))
    ha_sensor.main()
    assert json.loads(capsys.readouterr().out) == {}
