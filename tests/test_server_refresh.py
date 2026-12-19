"""Regression tests for the server's periodic token refresh (ensure_auth).

The 45-min refresh interval is shorter than the MBB expiry (1h) that
AudiAuth.refresh_tokens' freshness gate keys on. ensure_auth must therefore
call with force=True — without it the gate declined every periodic call, the
timestamp was reset anyway, and the tokens silently died at the 1h mark
(every Audi call 401'd until a pod restart).
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

import server as api_module
from audi_connect.client import AudiVehicleClient


def _stale_client():
    """An AudiClient whose last refresh is past TOKEN_REFRESH_INTERVAL."""
    c = api_module.AudiClient()
    c.authenticated = True
    c._auth = MagicMock()
    c._auth_time = api_module.monotonic() - api_module.TOKEN_REFRESH_INTERVAL - 60
    return c


class TestEnsureAuthRefresh:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("cached_minutes,initial_refreshes", [(20, 0), (45, 1), (70, 1)])
    async def test_restored_age_counts_until_actual_refresh(self, monkeypatch, cached_minutes, initial_refreshes):
        clock = MagicMock()
        clock.time.return_value = 10_000
        clock.monotonic.return_value = 100
        monkeypatch.setattr("audi_connect.auth.time", clock)
        monkeypatch.setattr(api_module, "time", clock)
        monkeypatch.setattr(api_module, "monotonic", clock.monotonic)
        tokens = {
            "bearer_token": {"refresh_token": "fixture"}, "audi_token": {}, "vw_token": {},
            "mbb_oauth_token": {"refresh_token": "fixture", "expires_in": 3600},
            "xclient_id": "fixture", "client_id": "fixture", "language": "en",
            "token_endpoint": "https://example.invalid/token",
            "authorization_server_base_url": "https://example.invalid",
            "mbb_oauth_base_url": "https://example.invalid",
        }
        store = MagicMock()
        store.load.return_value = {**tokens, "saved_at": clock.time() - cached_minutes * 60}
        auth = api_module.AudiAuth(MagicMock(), country="DE", token_store=store)
        auth._oauth = AsyncMock()
        auth._oauth.refresh_tokens.return_value = tokens
        monkeypatch.setattr(api_module, "AudiAuth", MagicMock(return_value=auth))
        monkeypatch.setattr(AudiVehicleClient, "get_vehicle_list", AsyncMock(return_value=[]))
        client = api_module.AudiClient()
        client._session = MagicMock()
        assert await client.ensure_auth()
        assert auth._oauth.refresh_tokens.await_count == initial_refreshes

        # A wall-clock correction must not extend the lifetime of a restored token.
        clock.time.return_value = 0
        age = 0 if initial_refreshes else cached_minutes * 60
        clock.monotonic.return_value += api_module.TOKEN_REFRESH_INTERVAL - age - 1
        assert await client.ensure_auth()
        assert auth._oauth.refresh_tokens.await_count == initial_refreshes
        clock.monotonic.return_value += 1
        assert all(await asyncio.gather(*(client.ensure_auth() for _ in range(5))))
        assert auth._oauth.refresh_tokens.await_count == initial_refreshes + 1
        clock.monotonic.return_value += 16 * 60
        assert await client.ensure_auth()
        assert auth._oauth.refresh_tokens.await_count == initial_refreshes + 1
        auth._oauth.login_device_code.assert_not_awaited()
        auth._oauth.login.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_periodic_refresh_forces_past_the_freshness_gate(self):
        client = _stale_client()
        client._auth.refresh_tokens = AsyncMock(return_value=True)

        assert await client.ensure_auth() is True

        client._auth.refresh_tokens.assert_awaited_once()
        # force=True is what keeps the 45-min cycle actually refreshing.
        assert client._auth.refresh_tokens.await_args.kwargs.get("force") is True
        # Clock reset only after an actual refresh.
        assert 0 <= api_module.monotonic() - client._auth_time < 5

    @pytest.mark.asyncio
    async def test_refresh_declined_falls_back_to_full_login(self):
        # False now only means "no usable auth context" — must trigger login,
        # never a silent timestamp bump.
        client = _stale_client()
        client._auth.refresh_tokens = AsyncMock(return_value=False)
        client.login = AsyncMock(return_value=True)

        assert await client.ensure_auth() is True
        client.login.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_fresh_tokens_skip_refresh_entirely(self):
        client = api_module.AudiClient()
        client.authenticated = True
        client._auth = MagicMock()
        client._auth.refresh_tokens = AsyncMock()
        client._auth_time = api_module.monotonic()  # just refreshed

        assert await client.ensure_auth() is True
        client._auth.refresh_tokens.assert_not_awaited()
