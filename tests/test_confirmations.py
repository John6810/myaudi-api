"""Exercise the REST action handlers with simulated Audi telemetry only."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx
import pytest

import server
from audi_connect.vehicle import AudiVehicle

SENT = datetime(2026, 1, 1, tzinfo=UTC)
FRESH = (SENT + timedelta(seconds=2)).isoformat()
ACTIONS = {
    "lock": ("locked", "unlocked"),
    "unlock": ("unlocked", "locked"),
    "climate/start": ("cooling", "off"),
    "climate/stop": ("off", "heating"),
    "heater/start": ("heating", "off"),
    "heater/stop": ("off", "heating"),
}


def telemetry(path, state, stamp=FRESH):
    value = {"carCapturedTimestamp": stamp}
    if path in ("lock", "unlock"):
        value["doors"] = [
            {"name": name, "status": [state, "closed"]}
            for name in ("frontLeft", "frontRight", "rearLeft", "rearRight", "trunk")
        ]
        return {"access": {"accessStatus": {"value": value}}}
    section = "climatisationStatus" if path.startswith("climate") else "auxiliaryHeatingStatus"
    value["climatisationState"] = state
    return {"climatisation": {section: {"value": value}}}


@pytest.fixture
def vehicle(monkeypatch):
    auth = AsyncMock()
    auth.get_stored_position.return_value = None
    auth.get_tripdata.return_value = {}
    car = AudiVehicle(auth, {"vin": "DEMO"})
    client = server.AudiClient()
    client.vehicles = [car]
    client.ensure_auth = AsyncMock(return_value=True)
    monkeypatch.setattr(server, "client", client)
    monkeypatch.setattr(server, "AUDI_API_KEY", "fake")
    monkeypatch.setattr(server.limiter, "enabled", False)

    class Clock(datetime):
        instant = SENT

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz)

    async def advance(seconds):
        Clock.instant += timedelta(seconds=seconds)

    monkeypatch.setattr(server, "datetime", Clock)
    monkeypatch.setattr(server.asyncio, "sleep", advance)
    return car


async def send(path, confirm=True):
    transport = httpx.ASGITransport(app=server.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            f"/DEMO/{path}", params={"confirm": confirm}, headers={"X-API-Key": "fake"}
        )
    assert response.status_code == 200
    return response.json()


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ACTIONS)
@pytest.mark.parametrize("case, expected", [
    ("match", "confirmed"), ("opposite", "pending"), ("missing", "sent_unconfirmed"),
    ("stale", "sent_unconfirmed"), ("error", "sent_unconfirmed"), ("plain", "sent"),
])
async def test_confirmation(vehicle, path, case, expected):
    target, opposite = ACTIONS[path]
    fetch = vehicle._auth.get_stored_vehicle_data
    fetch.return_value = telemetry(path, target if case != "opposite" else opposite)
    if case == "missing":
        fetch.return_value = {}
    elif case in ("stale", "error"):
        fetch.return_value = telemetry(path, target, SENT.isoformat())
        if case == "error":
            await vehicle.update()
            fetch.reset_mock()
            fetch.side_effect = TimeoutError()
    result = await send(path, confirm=case != "plain")
    assert result["status"] == expected
    assert fetch.await_count == (0 if case == "plain" else 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("stamp", [None, "invalid", "2026-01-01T00:00:02", "2026-01-01T00:01:00Z"])
async def test_invalid_capture(vehicle, stamp):
    vehicle._auth.get_stored_vehicle_data.return_value = telemetry("lock", "locked", stamp)
    assert (await send("lock"))["status"] == "sent_unconfirmed"


@pytest.mark.asyncio
@pytest.mark.parametrize("path, source", [("heater/start", "climate/start"), ("climate/start", "heater/start")])
async def test_wrong_thermal_source(vehicle, path, source):
    vehicle._auth.get_stored_vehicle_data.return_value = telemetry(source, "heating")
    assert (await send(path))["status"] == "sent_unconfirmed"


@pytest.mark.asyncio
async def test_partial_access_is_not_proof(vehicle):
    data = telemetry("lock", "locked")
    data["access"]["accessStatus"]["value"]["doors"].pop()
    vehicle._auth.get_stored_vehicle_data.return_value = data
    assert (await send("lock"))["status"] == "sent_unconfirmed"


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["lock", "unlock"])
async def test_conflicting_door_records(vehicle, path):
    target, opposite = ACTIONS[path]
    data = telemetry(path, target)
    doors = data["access"]["accessStatus"]["value"]["doors"]
    doors.insert(0, {"name": "frontLeft", "status": [opposite, "closed"]})
    vehicle._auth.get_stored_vehicle_data.return_value = data
    assert (await send(path))["status"] == "sent_unconfirmed"


@pytest.mark.asyncio
@pytest.mark.parametrize("stamp", ["2026-01-01T00:00:02Z", "2026-01-01T02:00:02+0200"])
async def test_offset_aware_timestamp(vehicle, stamp):
    vehicle._auth.get_stored_vehicle_data.return_value = telemetry("unlock", "unlocked", stamp)
    assert (await send("unlock"))["status"] == "confirmed"


@pytest.mark.asyncio
async def test_repeated_capture_is_not_proof(vehicle):
    vehicle._auth.get_stored_vehicle_data.return_value = telemetry("lock", "locked")
    await vehicle.update()
    assert (await send("lock"))["status"] == "sent_unconfirmed"


@pytest.mark.asyncio
async def test_reconnected_vehicle_cannot_confirm_previous_command(vehicle):
    async def replace_on_send(*args, **kwargs):
        server.client.vehicles = [AudiVehicle(AsyncMock(), {"vin": "DEMO"})]

    vehicle._auth.set_vehicle_lock.side_effect = replace_on_send
    assert (await send("lock"))["status"] == "sent_unconfirmed"


@pytest.mark.asyncio
async def test_superseded_action_cannot_confirm(vehicle, monkeypatch):
    # The second send can proceed during confirmation, not inside the first send.
    advance = server.asyncio.sleep

    async def override(seconds):
        await advance(seconds)
        await send("unlock", confirm=False)

    monkeypatch.setattr(server.asyncio, "sleep", override)
    vehicle._auth.get_stored_vehicle_data.return_value = telemetry("lock", "locked")
    assert (await send("lock"))["status"] == "sent_unconfirmed"
