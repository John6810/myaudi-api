"""Tests for audi_connect.auth module."""

import json
import time

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from audi_connect.auth import AudiAuth
from audi_connect.client import AudiVehicleClient
from audi_connect.oauth import AudiOAuth
from audi_connect.oauth_state import OAuthState
from audi_connect.exceptions import (
    AccessTokenRejected,
    AuthenticationError,
    RefreshTokenRejected,
    RequestTimeoutError,
    TokenRefreshError,
)


def _make_token_store(cached=None):
    store = MagicMock()
    store.load.return_value = cached
    store.save = MagicMock()
    store.clear = MagicMock()
    return store


def _make_tokens():
    return {
        "bearer_token": {"access_token": "bearer_abc", "refresh_token": "br_ref"},
        "audi_token": {"access_token": "audi_abc"},
        "vw_token": {"access_token": "vw_abc"},
        "mbb_oauth_token": {"refresh_token": "mbb_ref", "expires_in": 3600},
        "xclient_id": "xclient_123",
        "client_id": "client_456",
        "token_endpoint": "https://example.com/token",
        "authorization_server_base_url": "https://example.com/auth",
        "mbb_oauth_base_url": "https://example.com/mbb",
        "language": "fr",
    }


class TestAudiAuthDelegates:
    def test_client_raises_before_login(self):
        api = MagicMock()
        auth = AudiAuth(api, country="DE")
        with pytest.raises(AuthenticationError, match="Not authenticated"):
            _ = auth.client

    def test_actions_raises_before_login(self):
        api = MagicMock()
        auth = AudiAuth(api, country="DE")
        with pytest.raises(AuthenticationError, match="Not authenticated"):
            _ = auth.actions


class TestTokenRestore:
    @pytest.mark.asyncio
    async def test_overdue_cache_without_grant_is_not_reused(self):
        cached = _make_tokens()
        cached["saved_at"] = time.time() - 2800
        del cached["bearer_token"]["refresh_token"]
        store = _make_token_store(cached=cached)
        auth = AudiAuth(MagicMock(), country="DE", token_store=store)
        auth._oauth = AsyncMock()
        auth._oauth.login_device_code.return_value = _make_tokens()
        with patch.object(AudiVehicleClient, "get_vehicle_list", AsyncMock(return_value=[])) as listing:
            await auth.login("demo", "dummy", refresh_after=2700)
        auth._oauth.refresh_tokens.assert_not_awaited()
        auth._oauth.login_device_code.assert_awaited_once()
        listing.assert_awaited_once()
        store.clear.assert_not_called()
        store.save.assert_called_once()

    def test_restore_from_cache(self):
        api = MagicMock()
        api.set_xclient_id = MagicMock()
        tokens = _make_tokens()
        store = _make_token_store(cached=tokens)

        auth = AudiAuth(api, country="DE", token_store=store)
        result = auth._try_restore_tokens()

        assert result is True
        assert auth._state.bearer_token == tokens["bearer_token"]
        assert auth.vw_token == tokens["vw_token"]
        assert auth._client is not None
        assert auth._actions is not None

    def test_restore_fails_with_missing_keys(self):
        api = MagicMock()
        api.set_xclient_id = MagicMock()
        incomplete = {"bearer_token": {"access_token": "x"}}  # Missing keys
        store = _make_token_store(cached=incomplete)

        auth = AudiAuth(api, country="DE", token_store=store)
        result = auth._try_restore_tokens()

        assert result is False
        store.clear.assert_called_once()

    def test_restore_fails_with_no_cache(self):
        api = MagicMock()
        store = _make_token_store(cached=None)

        auth = AudiAuth(api, country="DE", token_store=store)
        result = auth._try_restore_tokens()

        assert result is False


class TestLogin:
    @pytest.mark.asyncio
    async def test_revoked_cache_reapproval_persists_latest_grant(self, monkeypatch):
        store = _make_token_store(cached={**_make_tokens(), "saved_at": time.time() - 7200})
        api = MagicMock()

        def response(body, status=200):
            return MagicMock(status=status, cookies={}), json.dumps(body)

        api.request = AsyncMock(side_effect=[
            response({"error": "invalid_grant"}, 400),
            {"countries": {"countrySpecifications": {"DE": {"defaultLanguage": "de"}}}},
            {}, {},
            response({"device_code": "demo", "expires_in": 300, "interval": 1}),
            response({"access_token": "demo", "id_token": "demo", "refresh_token": "demo"}),
            response({"access_token": "demo"}),
            response({"client_id": "demo"}),
            response({"refresh_token": "initial", "expires_in": 3600}),
            response({"access_token": "demo", "refresh_token": "rotated"}),
            response({"data": {"userVehicles": []}}),
        ])
        monkeypatch.setattr("audi_connect.oauth.asyncio.sleep", AsyncMock())
        approve = MagicMock()
        auth = AudiAuth(api, country="DE", token_store=store)
        assert await auth.login("demo", "dummy", on_verification=approve) == []
        approve.assert_called_once()
        store.clear.assert_called_once()
        store.save.assert_called_once()
        assert store.save.call_args.args[0].mbb_oauth_token["refresh_token"] == "rotated"

    @pytest.mark.asyncio
    async def test_login_with_valid_cache(self):
        api = MagicMock()
        api.set_xclient_id = MagicMock()
        tokens = _make_tokens()
        store = _make_token_store(cached=tokens)

        auth = AudiAuth(api, country="DE", token_store=store)

        # Mock the client's get_vehicle_list to succeed
        with patch.object(auth, '_try_restore_tokens', return_value=True):
            mock_client = AsyncMock()
            mock_client.get_vehicle_list = AsyncMock(return_value=[{"vin": "TEST"}])
            auth._client = mock_client
            result = await auth.login("user@test.com", "password123")

        assert result == [{"vin": "TEST"}]

    @pytest.mark.asyncio
    async def test_login_stale_cache_refreshes_instead_of_full_login(self):
        """A restored-but-stale cache must refresh via refresh tokens, not
        fall through to a full (interactive on EU) login."""
        api = MagicMock()
        api.set_xclient_id = MagicMock()
        api.use_token = MagicMock()
        cached = _make_tokens()
        cached["saved_at"] = time.time() - 7200  # 2h old: access tokens dead
        store = _make_token_store(cached=cached)

        auth = AudiAuth(api, country="DE", token_store=store)
        auth._oauth = AsyncMock()
        auth._oauth.refresh_tokens = AsyncMock(return_value={
            "bearer_token": {"access_token": "new_bearer", "refresh_token": "br_ref2"},
            "audi_token": {"access_token": "new_audi"},
            "vw_token": {"access_token": "new_vw"},
            "mbb_oauth_token": {"refresh_token": "mbb_ref", "expires_in": 3600},
        })

        with patch.object(AudiVehicleClient, "get_vehicle_list", AsyncMock(return_value=[{"vin": "X"}])):
            result = await auth.login("user@test.com", "password123")

        assert result == [{"vin": "X"}]
        auth._oauth.refresh_tokens.assert_awaited_once()
        auth._oauth.login_device_code.assert_not_awaited()
        auth._oauth.login.assert_not_awaited()
        assert auth._state.bearer_token["access_token"] == "new_bearer"

    @pytest.mark.asyncio
    async def test_login_dead_azs_token_forces_refresh_not_full_login(self):
        """Prod scenario: cache fresh per the MBB gate (<55min) but the AZS
        token (~10min TTL) is dead — validation fails, a FORCED refresh must
        rescue the session instead of demanding a device-code re-approval."""
        api = MagicMock()
        api.set_xclient_id = MagicMock()
        api.use_token = MagicMock()
        cached = _make_tokens()
        cached["saved_at"] = time.time() - 700  # ~12min: passes MBB gate, AZS dead
        store = _make_token_store(cached=cached)

        auth = AudiAuth(api, country="DE", token_store=store)
        auth._oauth = AsyncMock()
        auth._oauth.refresh_tokens = AsyncMock(return_value={
            "bearer_token": {"access_token": "new_bearer", "refresh_token": "br_ref2"},
            "audi_token": {"access_token": "new_audi"},
            "vw_token": {"access_token": "new_vw"},
            "mbb_oauth_token": {"refresh_token": "mbb_ref", "expires_in": 3600},
        })

        # First validation fails (dead AZS token), post-refresh retry succeeds.
        calls = AsyncMock(side_effect=[AccessTokenRejected("token expired"), [{"vin": "X"}]])
        with patch.object(AudiVehicleClient, "get_vehicle_list", calls):
            result = await auth.login("user@test.com", "password123")

        assert result == [{"vin": "X"}]
        auth._oauth.refresh_tokens.assert_awaited_once()  # the forced refresh
        auth._oauth.login_device_code.assert_not_awaited()  # NO re-approval
        store.clear.assert_not_called()  # refresh tokens preserved on disk

    @pytest.mark.asyncio
    async def test_login_dead_refresh_token_falls_back_to_device_code(self):
        """Only a dead refresh token justifies a new interactive login."""
        api = MagicMock()
        api.set_xclient_id = MagicMock()
        api.use_token = MagicMock()
        cached = _make_tokens()
        cached["saved_at"] = time.time() - 7200
        store = _make_token_store(cached=cached)

        auth = AudiAuth(api, country="DE", token_store=store)
        auth._oauth = AsyncMock()
        auth._oauth.refresh_tokens = AsyncMock(side_effect=RefreshTokenRejected("invalid_grant"))
        auth._oauth.login_device_code = AsyncMock(return_value=_make_tokens())

        with patch.object(AudiVehicleClient, "get_vehicle_list", AsyncMock(return_value=[])):
            await auth.login("user@test.com", "password123")

        auth._oauth.login_device_code.assert_awaited_once()
        store.clear.assert_called()  # stale cache dropped before re-login

    @pytest.mark.asyncio
    @pytest.mark.parametrize("error", [AuthenticationError, RequestTimeoutError])
    async def test_validation_outage_does_not_force_refresh_or_consent(self, error):
        store = _make_token_store(cached={**_make_tokens(), "saved_at": time.time()})
        auth = AudiAuth(MagicMock(), country="DE", token_store=store)
        auth._oauth = AsyncMock()
        validate = AsyncMock(side_effect=error("GraphQL unavailable"))
        with patch.object(AudiVehicleClient, "get_vehicle_list", validate):
            with pytest.raises(error, match="GraphQL unavailable"):
                await auth.login("demo", "dummy")

        validate.assert_awaited_once()
        auth._oauth.refresh_tokens.assert_not_awaited()
        auth._oauth.login_device_code.assert_not_awaited()
        auth._oauth.login.assert_not_awaited()
        store.clear.assert_not_called()
        store.save.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("forced", [False, True], ids=["stale-cache", "expired-access"])
    async def test_refresh_timeout_preserves_cache_without_consent(self, forced):
        age = 60 if forced else 7200
        store = _make_token_store(cached={**_make_tokens(), "saved_at": time.time() - age})
        auth = AudiAuth(MagicMock(), country="DE", token_store=store)
        auth._oauth = AsyncMock()
        auth._oauth.refresh_tokens.side_effect = RequestTimeoutError("temporary outage")
        validate = AsyncMock(side_effect=AccessTokenRejected("expired"))
        with patch.object(AudiVehicleClient, "get_vehicle_list", validate):
            with pytest.raises(TokenRefreshError) as exc:
                await auth.login("demo", "dummy")

        assert not isinstance(exc.value, RefreshTokenRejected)
        assert validate.await_count == (1 if forced else 0)
        auth._oauth.refresh_tokens.assert_awaited_once()
        auth._oauth.login_device_code.assert_not_awaited()
        auth._oauth.login.assert_not_awaited()
        store.clear.assert_not_called()
        store.save.assert_not_called()

    @pytest.mark.asyncio
    async def test_login_fresh_when_no_cache_eu_uses_device_code(self):
        api = MagicMock()
        api.set_xclient_id = MagicMock()
        store = _make_token_store(cached=None)
        tokens = _make_tokens()

        # DE is a device-code region since July 2026 (Play Integrity).
        auth = AudiAuth(api, country="DE", token_store=store)

        auth._oauth = AsyncMock()
        auth._oauth.login_device_code = AsyncMock(return_value=tokens)

        cb = MagicMock()
        # login() now ends with await self.client.get_vehicle_list() — patch it
        # on the AudiVehicleClient class so the freshly built delegate is mocked.
        with patch.object(AudiVehicleClient, "get_vehicle_list", AsyncMock(return_value=[])):
            await auth.login("user@test.com", "password123", on_verification=cb)

        auth._oauth.login_device_code.assert_awaited_once_with(on_verification=cb)
        auth._oauth.login.assert_not_awaited()
        store.save.assert_called_once()
        assert auth._client is not None

    @pytest.mark.asyncio
    async def test_login_fresh_when_no_cache_us_uses_password(self):
        api = MagicMock()
        api.set_xclient_id = MagicMock()
        store = _make_token_store(cached=None)
        tokens = _make_tokens()

        # US keeps the legacy username/password flow.
        auth = AudiAuth(api, country="US", token_store=store)

        auth._oauth = AsyncMock()
        auth._oauth.login = AsyncMock(return_value=tokens)

        with patch.object(AudiVehicleClient, "get_vehicle_list", AsyncMock(return_value=[])):
            await auth.login("user@test.com", "password123")

        auth._oauth.login.assert_awaited_once_with("user@test.com", "password123")
        auth._oauth.login_device_code.assert_not_awaited()
        store.save.assert_called_once()
        assert auth._client is not None


class TestRefreshTokens:
    @pytest.mark.asyncio
    async def test_no_refresh_when_not_expired(self):
        api = MagicMock()
        auth = AudiAuth(api, country="DE")
        auth._set_state(OAuthState.from_dict(_make_tokens()))
        # elapsed_sec=100, threshold=100+300=400 < 3600 → no refresh
        result = await auth.refresh_tokens(elapsed_sec=100)
        assert result is False

    @pytest.mark.asyncio
    async def test_no_refresh_without_token(self):
        api = MagicMock()
        auth = AudiAuth(api, country="DE")
        # No state set — refresh_tokens must short-circuit on None.
        result = await auth.refresh_tokens(elapsed_sec=9999)
        assert result is False

    @pytest.mark.asyncio
    async def test_refresh_calls_oauth(self):
        api = MagicMock()
        api.set_xclient_id = MagicMock()
        tokens = _make_tokens()
        store = _make_token_store()

        auth = AudiAuth(api, country="DE", token_store=store)
        auth._set_state(OAuthState.from_dict(tokens))
        auth._build_delegates()

        fresh_tokens = {
            "bearer_token": {"access_token": "new_bearer", "refresh_token": "new_ref"},
            "audi_token": {"access_token": "new_audi"},
            "vw_token": {"access_token": "new_vw"},
            "mbb_oauth_token": {"refresh_token": "new_mbb", "expires_in": 3600},
        }
        auth._oauth = AsyncMock()
        auth._oauth.refresh_tokens = AsyncMock(return_value=fresh_tokens)

        # elapsed > expires_in - 5min → should refresh
        result = await auth.refresh_tokens(elapsed_sec=3500)

        assert result is True
        assert auth._state.bearer_token["access_token"] == "new_bearer"
        store.save.assert_called_once()

    @pytest.mark.asyncio
    async def test_refresh_failure_raises(self):
        api = MagicMock()
        api.set_xclient_id = MagicMock()
        tokens = _make_tokens()

        auth = AudiAuth(api, country="DE")
        auth._set_state(OAuthState.from_dict(tokens))
        auth._build_delegates()

        auth._oauth = AsyncMock()
        auth._oauth.refresh_tokens = AsyncMock(side_effect=Exception("network"))

        with pytest.raises(TokenRefreshError, match="network"):
            await auth.refresh_tokens(elapsed_sec=3500)


class TestAudiOAuthHelpers:
    def test_calculate_x_qmauth(self):
        result = AudiOAuth._calculate_x_qmauth()
        assert result.startswith("v1:01da27b0:")
        # HMAC hex is 64 chars
        assert len(result.split(":")[-1]) == 64

    def test_get_cariad_url_eu(self):
        api = MagicMock()
        oauth = AudiOAuth(api, country="DE")
        url = oauth._get_cariad_url("/auth/v1/idk/oidc/openid-configuration")
        assert "emea.bff.cariad.digital" in url
        assert "openid-configuration" in url

    def test_get_cariad_url_us(self):
        api = MagicMock()
        oauth = AudiOAuth(api, country="US")
        url = oauth._get_cariad_url("/auth/v1/idk/oidc/openid-configuration")
        assert "na.bff.cariad.digital" in url

    def test_get_post_url_absolute(self):
        html = '<form action="https://identity.vwgroup.io/submit"><input type="hidden" name="a" value="1"></form>'
        result = AudiOAuth._get_post_url(html, "https://example.com")
        assert result == "https://identity.vwgroup.io/submit"

    def test_get_post_url_relative(self):
        html = '<form action="/submit"><input type="hidden" name="a" value="1"></form>'
        result = AudiOAuth._get_post_url(html, "https://identity.vwgroup.io/login")
        assert result == "https://identity.vwgroup.io/submit"

    def test_get_hidden_form_data(self):
        html = '<form><input type="hidden" name="csrf" value="abc123"><input type="hidden" name="relay" value="xyz"></form>'
        result = AudiOAuth._get_hidden_html_input_form_data(html, {"email": "test@test.com"})
        assert result["email"] == "test@test.com"
        assert result["csrf"] == "abc123"
        assert result["relay"] == "xyz"
