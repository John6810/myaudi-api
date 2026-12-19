"""Tests for the AudiClient.ensure_auth refresh-first flow in server.py."""

import time
from unittest.mock import AsyncMock, MagicMock

import pytest

import server as api_module
from audi_connect.exceptions import RefreshTokenRejected, TokenRefreshError


@pytest.fixture
def client_in_refresh_window(monkeypatch):
    """Pre-authenticated AudiClient whose token-refresh window has elapsed."""
    c = api_module.client
    monkeypatch.setattr(c, "authenticated", True)
    monkeypatch.setattr(c, "_auth_time", time.time() - (api_module.TOKEN_REFRESH_INTERVAL + 60))
    monkeypatch.setattr(c, "_auth", MagicMock())
    return c


class TestEnsureAuthRefreshFirst:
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
