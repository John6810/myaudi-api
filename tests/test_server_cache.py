"""Cache behaviour with an artificial clock and simulated vehicle reads."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

import server
from audi_connect.exceptions import RequestTimeoutError
from audi_connect.vehicle import AudiVehicle


def make_vehicle(name):
    auth = AsyncMock()
    auth.token_age_seconds = 0
    auth.get_stored_vehicle_data.return_value = {
        "fuelStatus": {"rangeStatus": {"value": {
            "totalRange_km": 200, "carCapturedTimestamp": "2026-01-01T12:00:00Z",
        }}}
    }
    auth.get_stored_position.return_value = None
    auth.get_tripdata.return_value = {}
    return AudiVehicle(auth, {"vin": name})


@pytest.fixture
def fleet(monkeypatch):
    client = server.AudiClient()
    client.vehicles = [make_vehicle("FIRST"), make_vehicle("SECOND")]
    client.ensure_auth = AsyncMock(return_value=True)
    monkeypatch.setattr(server, "client", client)
    clock = MagicMock(return_value=100.0)
    monkeypatch.setattr(server, "monotonic", clock, raising=False)
    return client, *client.vehicles, clock


def reads(car):
    return car._auth.get_stored_vehicle_data.await_count


@pytest.mark.asyncio
async def test_ttl_and_coalesced_reads(fleet):
    client, first, second, clock = fleet
    await asyncio.gather(client.update_vehicles(), client.update_vehicles(force=True))
    assert (reads(first), reads(second)) == (1, 1)
    clock.return_value += server.DATA_CACHE_TTL - 1
    await client.update_vehicles()
    assert reads(first) == 1
    clock.return_value += 1
    await asyncio.gather(client.update_vehicles(), client.update_vehicles())
    assert (reads(first), reads(second)) == (2, 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("route", [server.get_status, server.get_brief, server.get_position, server.get_last_parked])
async def test_only_selected_vehicle_is_read(fleet, route):
    _, first, second, _ = fleet
    if route is server.get_last_parked:
        with pytest.raises(HTTPException) as exc:
            await route.__wrapped__(None, vin=None)
        assert exc.value.status_code == 404
    else:
        await route.__wrapped__(None, vin="first")
    assert reads(first) == int(route in (server.get_status, server.get_brief))
    assert reads(second) == 0
    first._auth.get_stored_position.assert_awaited_once()
    assert first._auth.get_tripdata.await_count == (2 if route is server.get_status else 0)
    with pytest.raises(HTTPException) as exc:
        await route.__wrapped__(None, vin="missing")
    assert exc.value.status_code == 404
    assert reads(second) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("confirm", [False, True])
async def test_success_only_invalidates_target(fleet, monkeypatch, confirm):
    client, first, second, _ = fleet
    monkeypatch.setattr(server.asyncio, "sleep", AsyncMock())
    await client.update_vehicles()
    await server._track_action("lock", first, first.lock, confirm)
    assert reads(first) == 1 + int(confirm)
    await client.update_vehicles()
    assert (reads(first), reads(second)) == (2, 1)


@pytest.mark.asyncio
async def test_invalidation_during_refresh(fleet):
    client, first, second, _ = fleet
    started, resume = asyncio.Event(), asyncio.Event()

    async def delayed(vin):
        started.set()
        await resume.wait()
        return first._auth.get_stored_vehicle_data.return_value

    first._auth.get_stored_vehicle_data.side_effect = delayed
    async with asyncio.timeout(3):
        task = asyncio.create_task(client.update_vehicles())
        await started.wait()
        await server._track_action("lock", first, first.lock, False)
        resume.set()
        await task
        await client.update_vehicles()
    assert (reads(first), reads(second)) == (2, 1)


@pytest.mark.asyncio
async def test_failed_status_is_not_a_cache_hit_or_a_change(fleet):
    client, first, second, clock = fleet
    await client.update_vehicles()
    clock.return_value += server.DATA_CACHE_TTL
    first._auth.get_stored_vehicle_data.side_effect = TimeoutError()
    second._auth.get_tripdata.side_effect = PermissionError()
    states = {first.vin: {"locked": "Closed"}}
    changed = AsyncMock()
    await server._poll_vehicles(states, changed)
    changed.assert_not_awaited()
    assert states[first.vin] == {"locked": "Closed"}
    assert client.cache_age is None
    with pytest.raises(HTTPException) as exc:
        await server.get_status.__wrapped__(None, vin=first.vin)
    assert exc.value.status_code == 503
    assert reads(first) == 2
    first._auth.get_stored_vehicle_data.side_effect = None
    clock.return_value += server.MIN_WATCH_INTERVAL
    await client.update_vehicles()
    assert (reads(first), reads(second)) == (3, 2)
    assert client.cache_age == server.MIN_WATCH_INTERVAL


@pytest.mark.asyncio
async def test_login_discards_old_cache(fleet, monkeypatch):
    client, first, _, _ = fleet
    await client.update_vehicles()
    client._session = MagicMock()
    auth = make_vehicle("other")._auth
    auth.login.return_value = [{"vin": first.vin}]
    monkeypatch.setattr(server, "AudiAuth", MagicMock(return_value=auth))
    assert await client.login()
    assert client.cache_age is None
    await client.update_vehicles()
    auth.get_stored_vehicle_data.assert_awaited_once()


@pytest.mark.asyncio
async def test_failed_action_keeps_warm_data(fleet):
    client, first, _, _ = fleet
    await client.update_vehicles()
    with pytest.raises(PermissionError):
        await server._track_action("unlock", first, AsyncMock(side_effect=PermissionError()), False)
    await client.update_vehicles()
    assert reads(first) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_data", [None, {}, {"access": {}}])
async def test_empty_status_does_not_replace_valid_reading(fleet, bad_data):
    client, first, _, clock = fleet
    await client.update_vehicles()
    clock.return_value += server.DATA_CACHE_TTL
    first._auth.get_stored_vehicle_data.return_value = bad_data
    await client.update_vehicles()
    assert first.range_km == 200
    assert client.cache_age is None


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [RequestTimeoutError(), asyncio.CancelledError(), ConnectionError()])
async def test_uncertain_send_invalidates_without_replay(fleet, error):
    client, first, second, _ = fleet
    await client.update_vehicles()
    send = AsyncMock(side_effect=error)
    with pytest.raises(type(error)):
        await server._track_action("unlock", first, send, False)
    send.assert_awaited_once()
    await client.update_vehicles()
    assert (reads(first), reads(second)) == (2, 1)


@pytest.mark.asyncio
async def test_replacement_during_dispatch(fleet, monkeypatch):
    client, first, _, _ = fleet
    replacement = make_vehicle("first")
    client._session = MagicMock()
    auth = replacement._auth
    auth.login.return_value = [{"vin": replacement.vin}]
    monkeypatch.setattr(server, "AudiAuth", MagicMock(return_value=auth))

    async def reconnect():
        assert await client.login()
        await client.update_vehicles()

    await server._track_action("lock", first, reconnect, False)
    await client.update_vehicles()
    assert reads(replacement) == 2


@pytest.mark.asyncio
async def test_invalidation_while_read_is_queued(fleet):
    client, first, _, _ = fleet
    async with client._update_lock:
        waiting = asyncio.create_task(client.update_vehicles(vehicles=[first]))
        await asyncio.sleep(0)
        client.invalidate_cache(first)
    assert not await waiting
    assert reads(first) == 1


@pytest.mark.asyncio
async def test_warm_target_does_not_wait_for_unrelated_refresh(fleet):
    client, first, second, _ = fleet
    await client.update_vehicles()
    client.invalidate_cache(first)
    async with client._update_lock:
        async with asyncio.timeout(0.5):
            assert not await client.update_vehicles(vehicles=[second])
    assert reads(second) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("route", [server.get_status, server.get_brief])
async def test_partial_fleet_does_not_hide_healthy_vehicle(fleet, route):
    _, first, second, _ = fleet
    first._auth.get_stored_vehicle_data.side_effect = TimeoutError()
    result = await route.__wrapped__(None, vin=None)
    assert result["unavailable"] == [first.vin]
    assert len(result["vehicles"]) == 1
    assert reads(second) == 1


@pytest.mark.asyncio
async def test_valid_parking_position_survives_status_failure(fleet):
    _, first, _, _ = fleet
    first._auth.get_stored_vehicle_data.side_effect = TimeoutError()
    first._auth.get_stored_position.return_value = {"lat": 1, "lon": 2}
    result = await server.get_last_parked.__wrapped__(None, vin=None)
    assert result["vin"] == first.vin


@pytest.mark.asyncio
async def test_progressive_reads_only_fill_missing_domains(fleet):
    client, first, _, clock = fleet
    await server.get_position.__wrapped__(None, vin=first.vin)
    assert client.cache_age is None and reads(first) == 0
    await server.get_brief.__wrapped__(None, vin=first.vin)
    assert reads(first) == 1 and not first._auth.get_tripdata.await_count
    await server.get_status.__wrapped__(None, vin=first.vin)
    assert first._auth.get_tripdata.await_count == 2
    first._auth.get_stored_position.assert_awaited_once()
    clock.return_value += server.DATA_CACHE_TTL
    await server.get_position.__wrapped__(None, vin=first.vin)
    assert reads(first) == 1
    await server.get_status.__wrapped__(None, vin=first.vin)
    assert reads(first) == 2 and first._auth.get_stored_position.await_count == 2


@pytest.mark.asyncio
async def test_trip_forbidden_is_temporarily_scoped_to_vehicle_and_kind(fleet, monkeypatch):
    from aiohttp import ClientResponseError
    from audi_connect import vehicle

    _, first, second, clock = fleet
    monkeypatch.setattr(vehicle, "monotonic", clock, raising=False)

    async def trips(vin, kind):
        if kind == "shortTerm":
            raise ClientResponseError(None, (), status=403)
        return {}

    first._auth.get_tripdata.side_effect = trips
    await first.update()
    await first.update()
    await second.update()
    assert first._auth.get_tripdata.await_count == 3
    assert second._auth.get_tripdata.await_count == 2
    clock.return_value += 86400
    await first.update()
    assert first._auth.get_tripdata.await_count == 5


@pytest.mark.asyncio
async def test_failed_trip_does_not_republish_old_trip(fleet):
    client, car, _, clock = fleet
    car._auth.get_tripdata.return_value = {"tripDataList": {"tripData": [{"mileage": 11}]}}
    await client.update_vehicles(vehicles=[car])
    assert car.trip_shortterm.mileage == 11
    clock.return_value += server.DATA_CACHE_TTL
    car._auth.get_tripdata.side_effect = TimeoutError()
    await client.update_vehicles(vehicles=[car])
    assert car.trip_shortterm is car.trip_longterm is None
    clock.return_value += server.MIN_WATCH_INTERVAL
    car._auth.get_tripdata.side_effect = None
    await client.update_vehicles(vehicles=[car])
    assert car.trip_shortterm.mileage == 11
    assert reads(car) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [True, False])
async def test_interrupted_trip_upgrade_preserves_brief(fleet, monkeypatch, cancel):
    client, car, _, clock = fleet
    await client.update_vehicles(vehicles=[car], brief=True)
    original = car.update
    broken = AsyncMock(side_effect=asyncio.CancelledError() if cancel else RuntimeError())
    monkeypatch.setattr(car, "update", broken)
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            await client.update_vehicles(vehicles=[car])
    else:
        assert await client.update_vehicles(vehicles=[car]) == {car}
        assert await client.update_vehicles(vehicles=[car]) == {car}
    assert not await client.update_vehicles(vehicles=[car], brief=True)
    broken.assert_awaited_once()
    monkeypatch.setattr(car, "update", original)
    clock.return_value += server.MIN_WATCH_INTERVAL
    assert not await client.update_vehicles(vehicles=[car])
    assert reads(car) == 1
    assert car._auth.get_tripdata.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("invalidate", [True, False])
async def test_brief_during_trip_upgrade(fleet, monkeypatch, invalidate):
    client, car, _, _ = fleet
    await client.update_vehicles(vehicles=[car], brief=True)
    started, release = asyncio.Event(), asyncio.Event()
    original = car.update

    async def delayed(**domains):
        started.set()
        await release.wait()
        if invalidate:
            raise RuntimeError("interrupted")
        await original(**domains)

    monkeypatch.setattr(car, "update", delayed)
    upgrade = asyncio.create_task(client.update_vehicles(vehicles=[car]))
    try:
        async with asyncio.timeout(2):
            await started.wait()
            assert not await client.update_vehicles(vehicles=[car], brief=True)
            assert not upgrade.done()
            if invalidate:
                client.invalidate_cache(car)
    finally:
        release.set()
        failed = await upgrade
    assert failed == ({car} if invalidate else set())
    monkeypatch.setattr(car, "update", original)
    assert not await client.update_vehicles(vehicles=[car], brief=True)
    assert reads(car) == car._auth.get_stored_position.await_count == 1 + int(invalidate)
