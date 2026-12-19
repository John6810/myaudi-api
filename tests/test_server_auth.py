"""Tests for the AudiClient.ensure_auth refresh-first flow in server.py."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

import server as api_module
from audi_connect.exceptions import RefreshTokenRejected, TokenRefreshError


@pytest.fixture
def client_in_refresh_window(monkeypatch):
    """Pre-authenticated AudiClient whose token-refresh window has elapsed."""
    c = api_module.AudiClient()
    monkeypatch.setattr(c, "authenticated", True)
    monkeypatch.setattr(c, "_auth_time", api_module.monotonic() - (api_module.TOKEN_REFRESH_INTERVAL + 60))
    monkeypatch.setattr(c, "_auth", MagicMock())
    return c


class TestEnsureAuthRefreshFirst:
    @pytest.mark.asyncio
    async def test_shared_cooldown_after_refresh_outage(self, client_in_refresh_window, monkeypatch):
        c = client_in_refresh_window
        now = api_module.monotonic()
        last_success = c._auth_time
        monkeypatch.setattr(api_module, "monotonic", lambda: now)

        async def outage(*args, **kwargs):
            nonlocal now
            await asyncio.sleep(0)  # Let the other callers queue on the auth lock.
            now += 10
            raise TimeoutError()

        c._auth.refresh_tokens = AsyncMock(side_effect=outage)
        c.login = AsyncMock(return_value=False)
        assert await asyncio.gather(*(c.ensure_auth() for _ in range(5))) == [False] * 5
        c._auth.refresh_tokens.assert_awaited_once()
        now += 899
        monkeypatch.setattr(api_module, "client", c)
        with pytest.raises(api_module.HTTPException) as not_ready:
            await api_module.ready(None)
        assert not_ready.value.status_code == 503
        with pytest.raises(api_module.HTTPException) as unavailable:
            await api_module._require_auth()
        assert unavailable.value.status_code == 503
        assert c._auth_time == last_success
        c._auth.refresh_tokens.assert_awaited_once()
        now += 1
        c._auth.refresh_tokens.side_effect = None
        c._auth.refresh_tokens.return_value = True
        assert all(await asyncio.gather(*(c.ensure_auth() for _ in range(5))))
        assert c._auth.refresh_tokens.await_count == 2
        assert await api_module.ready(None) == {"status": "ready"}
        c.login.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_failed_login_is_throttled(self, monkeypatch):
        c = api_module.AudiClient()
        now = 1.0
        monkeypatch.setattr(api_module, "monotonic", lambda: now)
        c.login = AsyncMock(side_effect=[False, False, True])
        for _ in range(2):
            assert not await c.ensure_auth()
            now += 899
            assert not await c.ensure_auth()
            now += 1
        assert await c.ensure_auth()
        assert c.login.await_count == 3

    @pytest.mark.asyncio
    async def test_refresh_called_before_full_login(self, client_in_refresh_window, monkeypatch):
        """ensure_auth tries refresh_tokens before falling back to login."""
        c = client_in_refresh_window
        c._auth.refresh_tokens = AsyncMock(return_value=True)
        login_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(c, "login", login_mock)

        result = await c.ensure_auth()

        assert result is True
        c._auth.refresh_tokens.assert_awaited_once()
        login_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_refresh_rejection_falls_back_to_login(self, client_in_refresh_window, monkeypatch):
        """Only explicit rejection warrants a new login after refresh fails."""
        c = client_in_refresh_window
        c._auth.refresh_tokens = AsyncMock(side_effect=RefreshTokenRejected("invalid_grant"))
        login_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(c, "login", login_mock)

        result = await c.ensure_auth()

        assert result is True
        c._auth.refresh_tokens.assert_awaited_once()
        login_mock.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_refresh_outage_does_not_login(self, client_in_refresh_window, monkeypatch):
        c = client_in_refresh_window
        last_success = c._auth_time
        c._auth.refresh_tokens = AsyncMock(side_effect=TokenRefreshError("temporary outage"))
        login_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(c, "login", login_mock)

        assert await c.ensure_auth() is False
        assert c._auth_time == last_success
        c._auth.refresh_tokens.assert_awaited_once()
        login_mock.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_no_refresh_when_no_auth_context(self, monkeypatch):
        """First-ever ensure_auth (no _auth) goes straight to login."""
        c = api_module.client
        monkeypatch.setattr(c, "authenticated", False)
        monkeypatch.setattr(c, "_auth", None)
        monkeypatch.setattr(c, "_auth_time", 0.0)
        login_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(c, "login", login_mock)

        result = await c.ensure_auth()

        assert result is True
        login_mock.assert_awaited_once()
