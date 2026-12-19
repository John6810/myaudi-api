"""Exercise individual CLI polls with a simulated clock, OAuth issuer and fleet."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import main
from audi_connect import connection
from audi_connect.auth import AudiAuth
from audi_connect.client import AudiVehicleClient
from audi_connect.exceptions import (
    AccessTokenRejected,
    AuthenticationError,
    RefreshTokenRejected,
    RequestTimeoutError,
    TokenRefreshError,
)
from audi_connect.oauth import AudiOAuth
from audi_connect.vehicle import AudiVehicle


def tokens():
    return {
        "bearer_token": {"access_token": "demo", "refresh_token": "demo", "expires_in": 3600},
        "audi_token": {"access_token": "demo"},
        "vw_token": {"access_token": "demo"},
        "mbb_oauth_token": {"refresh_token": "demo", "expires_in": 3600},
        "xclient_id": "demo", "client_id": "demo", "language": "en",
        "token_endpoint": "https://idk.invalid",
        "authorization_server_base_url": "https://azs.invalid",
        "mbb_oauth_base_url": "https://mbb.invalid",
    }


@pytest.fixture
def watch(monkeypatch):
    clock = MagicMock()
    clock.time.return_value = 10_000
    clock.monotonic.return_value = 100
    monkeypatch.setattr("audi_connect.auth.time", clock)
    store = MagicMock()
    store.load.return_value = {**tokens(), "saved_at": 10_000}
    auth = AudiAuth(MagicMock(), country="DE", token_store=store)
    auth._oauth = AsyncMock()
    auth._oauth.refresh_tokens.return_value = tokens()
    args = SimpleNamespace(username="", password="", spin=None, country="DE", api_level=1, vin="demo")
    fleet = [AudiVehicle(auth, {"vin": "DEMO"})]
    states = {"DEMO": {"locked": "Closed"}}
    poll = AsyncMock()
    connect = AsyncMock()
    monkeypatch.setattr(main, "check_vehicles", poll)
    monkeypatch.setattr(main, "connect_and_get_vehicles", connect)
    return SimpleNamespace(
        clock=clock, store=store, auth=auth, args=args, session=MagicMock(), fleet=fleet,
        states=states, poll=poll, connect=connect, changed=AsyncMock(),
    )


async def cycle(watch):
    watch.auth, watch.fleet = await main._watch_cycle(
        watch.session, watch.args, watch.auth, watch.fleet, watch.states, on_change=watch.changed,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [408, 429, 503])
async def test_temporary_inventory_outage_waits_for_next_cycle(watch, monkeypatch, status):
    initial = watch.auth
    initial._api.request = AsyncMock(side_effect=[
        (SimpleNamespace(status=status), ""),
        (SimpleNamespace(status=200), '{"data":{"userVehicles":[{"vin":"DEMO"}]}}'),
    ])
    monkeypatch.setattr(main, "connect_and_get_vehicles", connection.connect_and_get_vehicles)
    monkeypatch.setattr(connection, "AudiAuth", MagicMock(return_value=initial))
    watch.auth, watch.fleet = None, []
    await cycle(watch)
    watch.poll.assert_not_awaited()
    initial._api.request.assert_awaited_once()
    await cycle(watch)
    watch.poll.assert_awaited_once()
    initial._oauth.login_device_code.assert_not_awaited()
    watch.store.clear.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("reconnect", [False, True])
async def test_login_refusal_stops_watch(watch, monkeypatch, reconnect):
    if reconnect:
        watch.auth = AsyncMock()
        watch.auth.refresh_for_watch.side_effect = RefreshTokenRejected()
    else:
        watch.auth = None
    api = AsyncMock()
    api.request.return_value = (MagicMock(), '{"error":"access_denied"}')
    issuer = AudiOAuth(api, country="DE")
    monkeypatch.setattr("audi_connect.oauth.asyncio.sleep", AsyncMock())

    async def declined(*args, **kwargs):
        return await issuer._poll_device_token(
            "https://issuer.invalid", "demo", "client", {"interval": 1, "expires_in": 600}
        )

    watch.connect.side_effect = declined
    with pytest.raises(AuthenticationError, match="access_denied"):
        await cycle(watch)
    watch.connect.assert_awaited_once()
    watch.poll.assert_not_awaited()
    watch.changed.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("with_expiry", [True, False])
async def test_first_poll_refreshes_already_old_cache(watch, with_expiry):
    watch.store.load.return_value["saved_at"] -= 2700
    if not with_expiry:
        del watch.store.load.return_value["mbb_oauth_token"]["expires_in"]
    assert watch.auth._try_restore_tokens()
    watch.connect.return_value = (watch.auth, watch.fleet)
    watch.auth, watch.fleet = None, []
    await cycle(watch)
    watch.auth._oauth.refresh_tokens.assert_awaited_once()
    watch.poll.assert_awaited_once()
    watch.connect.assert_awaited_once()


@pytest.mark.asyncio
async def test_restored_age_and_monotonic_time_drive_refresh(watch):
    watch.store.load.return_value["saved_at"] -= 2400
    assert watch.auth._try_restore_tokens()
    watch.clock.time.return_value = 0  # wall clock adjustment must not delay refresh
    watch.clock.monotonic.return_value += 299
    await cycle(watch)
    watch.auth._oauth.refresh_tokens.assert_not_awaited()
    watch.clock.monotonic.return_value += 1
    await cycle(watch)
    watch.clock.monotonic.return_value += 900
    await cycle(watch)
    watch.auth._oauth.refresh_tokens.assert_awaited_once()
    watch.store.save.assert_called_once()
    watch.connect.assert_not_awaited()
    assert watch.poll.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("token", ["bearer_token", "vw_token", "mbb_oauth_token"])
async def test_shorter_access_lifetime_refreshes_before_poll(watch, token):
    watch.store.load.return_value[token]["expires_in"] = 1200
    assert watch.auth._try_restore_tokens()
    watch.clock.monotonic.return_value += 900

    async def check_after_refresh(*args, **kwargs):
        watch.auth._oauth.refresh_tokens.assert_awaited_once()

    watch.poll.side_effect = check_after_refresh
    await cycle(watch)
    watch.poll.assert_awaited_once()


@pytest.mark.asyncio
async def test_login_refresh_does_not_count_old_cache_age_twice(watch, monkeypatch):
    watch.store.load.return_value["saved_at"] -= 7200
    monkeypatch.setattr(AudiVehicleClient, "get_vehicle_list", AsyncMock(return_value=[]))
    await watch.auth.login("", "")
    await cycle(watch)
    watch.auth._oauth.refresh_tokens.assert_awaited_once()
    watch.poll.assert_awaited_once()


@pytest.mark.asyncio
async def test_temporary_outage_skips_poll_and_retries_next_cycle(watch):
    assert watch.auth._try_restore_tokens()
    watch.clock.monotonic.return_value += 2700
    watch.auth._oauth.refresh_tokens.side_effect = [RequestTimeoutError(), tokens()]
    original = watch.auth
    await cycle(watch)
    assert watch.auth is original
    assert watch.states == {"DEMO": {"locked": "Closed"}}
    watch.store.clear.assert_not_called()
    watch.connect.assert_not_awaited()
    watch.poll.assert_not_awaited()
    watch.changed.assert_not_awaited()
    watch.clock.monotonic.return_value += 900
    await cycle(watch)
    assert watch.auth._oauth.refresh_tokens.await_count == 2
    watch.poll.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("outage", [False, True])
async def test_revocation_reconnects_and_rebuilds_fleet(watch, outage):
    assert watch.auth._try_restore_tokens()
    watch.clock.monotonic.return_value += 2700
    watch.auth._oauth.refresh_tokens.side_effect = RefreshTokenRejected()
    replacement = MagicMock(spec=AudiAuth)
    replacement.refresh_for_watch.return_value = True
    fleet = [AudiVehicle(replacement, {"vin": "DEMO"})]
    watch.connect.side_effect = ([TokenRefreshError()] if outage else []) + [(replacement, fleet)]
    if outage:
        await cycle(watch)
        watch.poll.assert_not_awaited()
        assert watch.states == {"DEMO": {"locked": "Closed"}}
    await cycle(watch)
    watch.store.clear.assert_called_once()
    assert watch.auth is replacement
    assert watch.fleet is fleet
    assert watch.connect.await_args.kwargs["on_verification"] is main._print_device_verification
    watch.poll.assert_awaited_once_with(fleet, watch.states, target_vin="demo", on_change=watch.changed)


@pytest.mark.asyncio
@pytest.mark.parametrize("outage", [False, True])
@pytest.mark.parametrize("missing", ["mbb_oauth_token", "bearer_token"])
async def test_missing_grant_bypasses_cache_without_deleting_it(watch, monkeypatch, outage, missing):
    del watch.store.load.return_value[missing]["refresh_token"]
    assert watch.auth._try_restore_tokens()
    watch.clock.monotonic.return_value += 2700
    replacement = AudiAuth(MagicMock(), country="DE", token_store=watch.store)
    replacement._oauth = AsyncMock()
    if outage:
        replacement._oauth.login_device_code.side_effect = RequestTimeoutError()
    else:
        replacement._oauth.login_device_code.return_value = tokens()
    monkeypatch.setattr(main, "connect_and_get_vehicles", connection.connect_and_get_vehicles)
    monkeypatch.setattr(connection, "AudiAuth", MagicMock(return_value=replacement))
    monkeypatch.setattr(AudiVehicleClient, "get_vehicle_list", AsyncMock(return_value=[{"vin": "DEMO"}]))

    await cycle(watch)
    replacement._oauth.login_device_code.assert_awaited_once_with(on_verification=main._print_device_verification)
    watch.store.load.assert_called_once()  # initial restore only
    watch.store.clear.assert_not_called()
    if outage:
        watch.store.save.assert_not_called()
        watch.poll.assert_not_awaited()
        assert watch.states == {"DEMO": {"locked": "Closed"}}
    else:
        watch.store.save.assert_called_once()
        assert watch.auth is replacement
        assert watch.fleet[0]._auth is replacement
        watch.poll.assert_awaited_once()


@pytest.mark.asyncio
async def test_refresh_cancellation_propagates(watch):
    assert watch.auth._try_restore_tokens()
    watch.clock.monotonic.return_value += 2700
    watch.auth._oauth.refresh_tokens.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await cycle(watch)
    watch.poll.assert_not_awaited()
    watch.connect.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("outage", [True, False])
async def test_initial_rejected_access_without_grant_does_not_loop(watch, monkeypatch, outage):
    del watch.store.load.return_value["mbb_oauth_token"]["refresh_token"]
    initial = watch.auth
    initial._oauth.login_device_code.return_value = tokens()
    if outage:
        initial._oauth.login_device_code.side_effect = RequestTimeoutError()
    monkeypatch.setattr(main, "connect_and_get_vehicles", connection.connect_and_get_vehicles)
    monkeypatch.setattr(connection, "AudiAuth", MagicMock(return_value=initial))
    validate = AsyncMock(side_effect=[AccessTokenRejected(), [{"vin": "DEMO"}]])
    monkeypatch.setattr(AudiVehicleClient, "get_vehicle_list", validate)
    watch.auth, watch.fleet = None, []
    await cycle(watch)
    initial._oauth.login_device_code.assert_awaited_once()
    watch.store.clear.assert_not_called()
    if outage:
        watch.poll.assert_not_awaited()
        watch.store.save.assert_not_called()
    else:
        watch.poll.assert_awaited_once()
        assert validate.await_count == 2
