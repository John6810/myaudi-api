"""REST command ordering across real vehicle retries, without network or delays."""

import asyncio
from unittest.mock import AsyncMock

import pytest

import server
from audi_connect.exceptions import RequestTimeoutError
from audi_connect.vehicle import AudiVehicle


@pytest.mark.asyncio
@pytest.mark.parametrize("same_vehicle", [True, False], ids=["same-vin", "other-vin"])
@pytest.mark.parametrize("first, retry_method, second, opposite_method", [
    ("lock", "lock", "unlock", "unlock"),
    ("climate_stop", "stop_climatisation", "climate_start", "start_climatisation"),
    ("heater_stop", "stop_preheater", "heater_start", "start_preheater"),
])
async def test_opposite_action_during_backoff(
    monkeypatch, same_vehicle, first, retry_method, second, opposite_method,
):
    auth = AsyncMock()
    car = AudiVehicle(auth, {"vin": "DEMO-A"})
    other = AudiVehicle(auth, {"vin": "DEMO-B"})
    target = car if same_vehicle else other
    client = server.AudiClient()
    client.vehicles = [car, other]
    monkeypatch.setattr(server, "client", client)
    in_backoff = asyncio.Event()
    resume = asyncio.Event()
    competing = asyncio.Event()
    sends = []

    async def backoff(delay):
        in_backoff.set()
        await resume.wait()

    def record(vin, action):
        sends.append((vin, action))
        if len(sends) == 1:
            raise RequestTimeoutError("temporary timeout")

    auth.set_vehicle_lock.side_effect = lambda vin, lock: record(vin, "lock" if lock else "unlock")
    auth.stop_climate_control.side_effect = lambda vin: record(vin, "climate_stop")
    auth.start_climate_control.side_effect = lambda vin, temp_c: record(vin, "climate_start")
    auth.stop_preheater.side_effect = lambda vin: record(vin, "heater_stop")
    auth.start_preheater.side_effect = lambda vin, duration: record(vin, "heater_start")
    retrying = getattr(car, retry_method)
    monkeypatch.setattr(retrying.retry, "sleep", backoff)

    async def compete():
        competing.set()
        return await server._track_action(second, target, getattr(target, opposite_method), confirm=False)

    async with asyncio.timeout(3):
        async with asyncio.TaskGroup() as group:
            group.create_task(server._track_action(first, car, retrying, confirm=False))
            await in_backoff.wait()
            rival = group.create_task(compete())
            await competing.wait()
            if not same_vehicle:
                await rival
            resume.set()

    attempt = (car.vin, first)
    opposite = (target.vin, second)
    assert sends == ([attempt, attempt, opposite] if same_vehicle else [attempt, opposite, attempt])
