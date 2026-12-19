"""CLI writes require one unambiguous target; reads can still span a fleet."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import main
from audi_connect.exceptions import AudiConnectError
from audi_connect.vehicle import AudiVehicle


@pytest.fixture
def fleet(monkeypatch):
    vehicles = [AsyncMock(vin=name, title="Demo") for name in ("FIRST", "SECOND")]
    monkeypatch.setattr(main, "DEFAULT_VIN", None)
    monkeypatch.setattr(main, "create_session", MagicMock())
    monkeypatch.setattr(main, "connect_and_get_vehicles", AsyncMock(return_value=(None, vehicles)))
    return vehicles


@pytest.fixture
def args():
    return SimpleNamespace(
        username="", password="", spin=None, api_level=1, country="DE",
        vin=None, confirm=False, temp=21, duration=30, brief=True,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("command", [
    main.cmd_lock, main.cmd_unlock, main.cmd_climate_start, main.cmd_climate_stop,
    main.cmd_heater_start, main.cmd_heater_stop,
])
@pytest.mark.parametrize("target", [None, "MISSING", "duplicate", "empty", "blank"])
async def test_invalid_write_target_sends_nothing(fleet, args, command, target):
    if target == "duplicate":
        fleet[1].vin = fleet[0].vin
        args.vin = fleet[0].vin
    elif target == "empty":
        fleet.clear()
    elif target == "blank":
        args.vin = ""
        fleet.pop()
    else:
        args.vin = target
    with pytest.raises(AudiConnectError):
        await command(args)
    assert not any(vehicle.method_calls for vehicle in fleet)


@pytest.mark.asyncio
@pytest.mark.parametrize("selection", ["single", "default", "explicit"])
async def test_one_selected_vehicle(fleet, args, monkeypatch, selection):
    if selection == "single":
        fleet.pop()
    elif selection == "default":
        monkeypatch.setattr(main, "DEFAULT_VIN", "first")
    else:
        monkeypatch.setattr(main, "DEFAULT_VIN", "SECOND")
        args.vin = "first"
    await main.cmd_unlock(args)
    fleet[0].unlock.assert_awaited_once()
    for other in fleet[1:]:
        other.unlock.assert_not_awaited()


@pytest.mark.asyncio
async def test_fleet_read_is_preserved(fleet, args):
    callback = AsyncMock()
    await main.for_each_vehicle(args, callback)
    assert callback.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("command", [main.cmd_lock, main.cmd_unlock])
async def test_cli_no_capture_is_not_locked(fleet, args, command, monkeypatch, capsys):
    auth = AsyncMock()
    auth.get_stored_vehicle_data.return_value = {}
    auth.get_tripdata.return_value = {}
    fleet[:] = [AudiVehicle(auth, {"vin": "DEMO"})]
    monkeypatch.setattr(main.asyncio, "sleep", AsyncMock())
    args.confirm = True
    await command(args)
    output = capsys.readouterr().out
    assert "sent_unconfirmed" in output
    assert "Vehicle status: Locked" not in output
