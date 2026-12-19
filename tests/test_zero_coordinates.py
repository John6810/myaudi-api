"""Zero is a real coordinate; an incomplete pair never makes a map link."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

import main
import server
from audi_connect.vehicle import AudiVehicle


@pytest.fixture(params=[(0, 7), (3, 0), (0.0, 0.0), (None, 7), (3, None)])
def parked(request):
    lat, lon = request.param
    car = AudiVehicle(AsyncMock(), {"vin": "DEMO"})
    car._position = {"data": {"lat": lat, "lon": lon, "carCapturedTimestamp": "now"}}
    car.update = AsyncMock()
    return car, lat, lon


def test_vehicle_coordinates(parked):
    car, lat, lon = parked
    brief = car.get_brief()
    dashboard = car.get_dashboard()
    if lat is None or lon is None:
        assert brief["position"] == "Unknown"
        assert "maps" not in brief
        assert "position" not in dashboard
    else:
        assert brief["position"] == dashboard["position"] == f"{lat}, {lon}"
        assert brief["maps"].endswith(f"?q={lat},{lon}")


@pytest.mark.asyncio
async def test_rest_coordinates(parked, monkeypatch):
    car, lat, lon = parked
    client = server.AudiClient()
    client.vehicles = [car]
    client.ensure_auth = AsyncMock(return_value=True)
    client.update_vehicles = AsyncMock(return_value=set())
    monkeypatch.setattr(server, "client", client)
    result = await server.get_position.__wrapped__(None, vin=car.vin)
    position = result["vehicles"][0]
    assert position["is_moving"] is False
    if lat is None or lon is None:
        assert not {"latitude", "longitude", "google_maps"}.intersection(position)
        with pytest.raises(HTTPException) as exc:
            await server.get_last_parked.__wrapped__(None, vin=car.vin)
        assert exc.value.status_code == 404
    else:
        last = await server.get_last_parked.__wrapped__(None, vin=car.vin)
        assert last["parked_at"] == "now"
        for item in (position, last):
            assert (item["latitude"], item["longitude"]) == (lat, lon)
            assert item["google_maps"].endswith(f"?q={lat},{lon}")


@pytest.mark.asyncio
async def test_cli_coordinates(parked, monkeypatch, capsys):
    car, lat, lon = parked

    async def select(args, callback):
        await callback(car, args)

    monkeypatch.setattr(main, "for_each_vehicle", select)
    browser = MagicMock()
    monkeypatch.setattr(main.webbrowser, "open", browser)
    await main.cmd_position(SimpleNamespace(open_maps=True))
    out = capsys.readouterr().out
    if lat is None or lon is None:
        browser.assert_not_called()
        assert "Position not available" in out
    else:
        browser.assert_called_once_with(f"https://www.google.com/maps?q={lat},{lon}")
        assert f"Position: {lat}, {lon}" in out
