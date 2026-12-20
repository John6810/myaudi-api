"""Home Assistant sensor selection and JSON output, with simulated Audi data."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

import ha_sensor
from audi_connect.vehicle import AudiVehicle


def make_vehicle(vin, range_km):
    auth = AsyncMock()
    auth.get_stored_vehicle_data.return_value = {
        "fuelStatus": {"rangeStatus": {"value": {
            "totalRange_km": range_km,
            "carCapturedTimestamp": "2026-01-01T10:00:00Z",
        }}}
    }
    auth.get_stored_position.return_value = {"data": {"lat": 0.0, "lon": -1.25}}
    auth.get_tripdata.return_value = {}
    return AudiVehicle(auth, {"vin": vin, "vehicle": {"media": {"longName": "Demo"}}})


@pytest.fixture
def fleet(monkeypatch):
    cars = [make_vehicle("DEMO-A", 210), make_vehicle("DEMO-B", 320)]
    monkeypatch.delenv("AUDI_DEFAULT_VIN", raising=False)
    monkeypatch.setattr(ha_sensor, "create_session", MagicMock())
    monkeypatch.setattr(ha_sensor, "connect_and_get_vehicles", AsyncMock(return_value=(None, cars)))
    return cars


@pytest.mark.parametrize("configured, reverse", [(True, False), (True, True), (False, False), (False, True)])
def test_sensor_selects_one_vehicle(fleet, monkeypatch, capsys, configured, reverse):
    if reverse:
        fleet.reverse()
    if configured:
        monkeypatch.setenv("AUDI_DEFAULT_VIN", "  demo-b  ")
    selected = "DEMO-B" if configured or reverse else "DEMO-A"

    ha_sensor.main()

    assert json.loads(capsys.readouterr().out) == {
        "vin": selected, "model": "Demo", "mileage": None,
        "range": 320 if selected == "DEMO-B" else 210,
        "battery_soc": None, "charging_state": None, "plug_state": None,
        "latitude": 0.0, "longitude": -1.25,
        "doors_locked": None, "windows_closed": None, "climatisation": None,
        "warning_lights_available": False, "warning_lights_count": None,
        "warning_lights_items": None, "warning_lights_captured_at": None,
    }
    for car in fleet:
        if car.vin == selected:
            car._auth.get_stored_vehicle_data.assert_awaited_once_with(selected)
        else:
            assert not car._auth.method_calls


@pytest.mark.parametrize("lamps, expected", [
    (None, None), ([], []), ([{"text": "Demo", "icon": "private"}], [{"text": "Demo"}]),
])
def test_sensor_reuses_warning_report(fleet, capsys, lamps, expected):
    auth = fleet[0]._auth
    stamp = "2026-01-01T10:00:00Z"
    auth.get_stored_vehicle_data.return_value["vehicleHealthWarnings"] = {
        "warningLights": {"value": {"warningLights": lamps, "carCapturedTimestamp": stamp}}
    }
    ha_sensor.main()
    data = json.loads(capsys.readouterr().out)
    assert data["warning_lights_available"] is (expected is not None)
    assert data["warning_lights_count"] == (None if expected is None else len(expected))
    assert data["warning_lights_items"] == expected
    assert data["warning_lights_captured_at"] == (None if expected is None else stamp)
    auth.get_stored_vehicle_data.assert_awaited_once_with("DEMO-A")
    auth.get_stored_position.assert_awaited_once_with("DEMO-A")
    auth.get_tripdata.assert_not_awaited()
    assert not fleet[1]._auth.method_calls


@pytest.mark.parametrize("flag, strict", [(None, False), ("0", False), ("1", True)])
def test_empty_fleet_preserves_empty_json(fleet, capsys, monkeypatch, flag, strict):
    if flag is None:
        monkeypatch.delenv("AUDI_AUTH0_ONLY", raising=False)
    else:
        monkeypatch.setenv("AUDI_AUTH0_ONLY", flag)
    fleet.clear()
    ha_sensor.main()
    assert ha_sensor.connect_and_get_vehicles.await_args.kwargs["auth0_only"] is strict
    assert json.loads(capsys.readouterr().out) == {}


@pytest.mark.parametrize("case", ["missing", "duplicate", "status-outage"])
def test_sensor_failure_is_generic_json(fleet, monkeypatch, capsys, case):
    monkeypatch.setenv("AUDI_DEFAULT_VIN", "DEMO-B")
    if case == "missing":
        fleet.pop()
    elif case == "duplicate":
        fleet.append(make_vehicle("demo-b", 90))
    else:
        fleet[1]._auth.get_stored_vehicle_data.side_effect = TimeoutError("private-backend-detail")

    with pytest.raises(SystemExit) as exc:
        ha_sensor.main()

    assert exc.value.code == 1
    out, err = capsys.readouterr()
    result = json.loads(out)
    assert set(result) == {"error"}
    assert isinstance(result["error"], str) and result["error"].strip()
    for private in ("demo-a", "demo-b", "private-backend-detail", "traceback"):
        assert private not in (out + err).lower()
    if case != "status-outage":
        assert not any(car._auth.method_calls for car in fleet)
    else:
        fleet[1]._auth.get_stored_vehicle_data.assert_awaited_once_with("DEMO-B")
        assert not fleet[0]._auth.method_calls
