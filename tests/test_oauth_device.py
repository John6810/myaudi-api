"""Tests for the OAuth device-code (RFC 8628) login flow — EU regions."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from audi_connect.exceptions import AuthenticationError, DeviceGrantRefused
from audi_connect.oauth import (
    DEVICE_CODE_GRANT_TYPE,
    AudiOAuth,
    uses_device_code,
)


class TestUsesDeviceCode:
    @pytest.mark.parametrize("country", ["DE", "FR", "BE", "NL", "de", "es", None])
    def test_european_regions_use_device_code(self, country):
        assert uses_device_code(country) is True

    @pytest.mark.parametrize("country", ["US", "CA", "CN", "us", "ca"])
    def test_password_regions_do_not(self, country):
        assert uses_device_code(country) is False


def _oauth_with_requests(side_effect):
    """Build an AudiOAuth whose api.request yields the given side effects."""
    api = MagicMock()
    api.use_token = MagicMock()
    api.set_xclient_id = MagicMock()
    api.request = AsyncMock(side_effect=side_effect)
    return AudiOAuth(api, country="DE"), api


def _txt(obj):
    """A (response, text) tuple as returned for rsp_wtxt=True calls."""
    return (MagicMock(), json.dumps(obj))


class TestNotifyVerification:
    def test_callback_invoked_when_provided(self):
        cb = MagicMock()
        info = {"verification_uri": "https://x/verify", "user_code": "ABCD-1234"}
        AudiOAuth._notify_verification(info, cb)
        cb.assert_called_once_with(info)

    def test_logs_when_no_callback(self, caplog):
        info = {
            "verification_uri": "https://x/verify",
            "verification_uri_complete": "https://x/verify?code=ABCD-1234",
            "user_code": "ABCD-1234",
        }
        with caplog.at_level("WARNING"):
            AudiOAuth._notify_verification(info, None)
        assert "Device approval required" in caplog.text
        assert "ABCD-1234" not in caplog.text
        assert "https://x/verify" not in caplog.text
        assert not caplog.records[-1].args

    @pytest.mark.asyncio
    async def test_server_approval_private_before_filtering(self, monkeypatch):
        import server

        async def login(*args, on_verification, refresh_after):
            assert refresh_after == server.TOKEN_REFRESH_INTERVAL
            on_verification({
                "verification_uri": "https://private.invalid/approve",
                "verification_uri_complete": "https://private.invalid/approve?user_code=private-marker",
                "user_code": "private-marker",
                "expires_in": 300,
            })
            return []

        client = server.AudiClient()
        client._session = MagicMock()
        auth = MagicMock()
        auth.login = login
        auth.token_age_seconds = 0
        monkeypatch.setattr(server, "AudiAuth", MagicMock(return_value=auth))
        with patch.object(server.log, "warning") as warn:
            assert await client.login()
        warn.assert_called_once()
        message, = warn.call_args.args
        assert "approval" in message and "CLI" in message
        assert "private" not in message and "https://" not in message


class TestPollDeviceToken:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("expires_in, oversleep, errors, expected_waits", [
        (1, 0, [], [1]),
        (2, 0, [], [2]),
        (3, 2, [], [2]),
        (8, 0, ["slow_down"], [2, 6]),
        (21, 0, ["slow_down", "slow_down"], [2, 7, 12]),
        (5, 0, ["authorization_pending", "authorization_pending"], [2, 2, 1]),
    ])
    async def test_no_poll_after_expiry(self, monkeypatch, expires_in, oversleep, errors, expected_waits):
        loop = asyncio.get_running_loop()
        now = loop.time()
        waits = []

        async def advance(seconds):
            nonlocal now
            waits.append(seconds)
            now += seconds + oversleep

        monkeypatch.setattr(loop, "time", lambda: now)
        monkeypatch.setattr(asyncio, "sleep", advance)
        oauth, api = _oauth_with_requests([_txt({"error": error}) for error in errors])
        with pytest.raises(AuthenticationError, match="timed out"):
            await oauth._poll_device_token(
                "https://token", "devcode", "client", {"interval": 2, "expires_in": expires_in}
            )
        assert api.request.await_count == len(errors)
        assert waits == expected_waits

    @pytest.mark.asyncio
    async def test_pending_then_success(self):
        oauth, api = _oauth_with_requests([
            _txt({"error": "authorization_pending"}),
            _txt({"error": "authorization_pending"}),
            _txt({"access_token": "idk_abc", "id_token": "id_abc", "refresh_token": "r"}),
        ])
        with patch("audi_connect.oauth.asyncio.sleep", new=AsyncMock()):
            token = await oauth._poll_device_token(
                "https://token", "devcode", "client", {"interval": 1, "expires_in": 600}
            )
        assert token["access_token"] == "idk_abc"
        assert api.request.await_count == 3
        # A retry inside the transport would bypass our deadline check.
        assert all(call.kwargs.get("single_attempt") is True for call in api.request.await_args_list)
        # Poll body carries the RFC 8628 grant type + device code
        sent_body = api.request.await_args.args[2]
        assert DEVICE_CODE_GRANT_TYPE.replace(":", "%3A") in sent_body or "device_code" in sent_body

    @pytest.mark.asyncio
    async def test_slow_down_increases_interval(self):
        oauth, api = _oauth_with_requests([
            _txt({"error": "slow_down"}),
            _txt({"access_token": "idk_abc"}),
        ])
        sleep = AsyncMock()
        with patch("audi_connect.oauth.asyncio.sleep", new=sleep):
            token = await oauth._poll_device_token(
                "https://token", "devcode", "client", {"interval": 2, "expires_in": 600}
            )
        assert token["access_token"] == "idk_abc"
        # After a slow_down the interval bumped from 2 to 7
        assert sleep.await_args_list[-1].args[0] == 7

    @pytest.mark.asyncio
    @pytest.mark.parametrize("error, expected", [
        ("access_denied", AuthenticationError),
        ("unauthorized_client", DeviceGrantRefused),
        ("private-marker", AuthenticationError),
    ])
    async def test_hard_error_stops_polling_without_echoing_details(self, error, expected, caplog):
        oauth, api = _oauth_with_requests([
            _txt({"error": error, "error_description": "user declined private-marker"}),
        ])
        with patch("audi_connect.oauth.asyncio.sleep", new=AsyncMock()):
            with pytest.raises(expected) as exc:
                await oauth._poll_device_token(
                    "https://token", "devcode", "client", {"interval": 1, "expires_in": 600}
                )
        api.request.assert_awaited_once()
        assert type(exc.value) is expected
        if error == "access_denied":
            assert "access_denied" in str(exc.value)
        assert "private-marker" not in str(exc.value) + caplog.text

    @pytest.mark.asyncio
    async def test_timeout_raises(self):
        # expires_in=0 → deadline already passed → loop never polls
        oauth, api = _oauth_with_requests([])
        with patch("audi_connect.oauth.asyncio.sleep", new=AsyncMock()):
            with pytest.raises(AuthenticationError, match="timed out"):
                await oauth._poll_device_token(
                    "https://token", "devcode", "client", {"interval": 1, "expires_in": 0}
                )
        assert api.request.await_count == 0


class TestLoginDeviceCode:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("field", ["expires_in", "interval"])
    async def test_invalid_timing_is_private_and_never_polled(self, field):
        oauth, api = _oauth_with_requests([_txt({"device_code": "mock", field: "private-marker"})])
        oauth._fetch_login_config = AsyncMock(return_value={
            "client_id": "mock",
            "device_authorization_endpoint": "https://idp.invalid/device",
            "token_endpoint": "https://idp.invalid/token",
        })
        with pytest.raises(AuthenticationError, match="Invalid device authorization timing") as exc:
            await oauth.login_device_code(on_verification=MagicMock())
        assert "private-marker" not in str(exc.value)
        api.request.assert_awaited_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("body, expected", [
        (json.dumps({
            "error": "unauthorized_client",
            "error_description": "client is not allowed to use the device_code grant",
            "trace": "private-marker",
        }), DeviceGrantRefused),
        (json.dumps({"error": "invalid_client", "error_description": "unauthorized_client private-marker"}),
         AuthenticationError),
        ("<html>private-marker</html>", AuthenticationError),
        ("null", AuthenticationError),
    ], ids=["eu-grant-refused", "other-client-error", "non-json", "null"])
    async def test_refusal_precedes_verification_and_polling(self, body, expected, caplog):
        oauth, api = _oauth_with_requests([(MagicMock(status=403), body)])
        oauth._fetch_login_config = AsyncMock(return_value={
            "client_id": "mock",
            "device_authorization_endpoint": "https://idp.invalid/device",
            "token_endpoint": "https://idp.invalid/token",
        })
        oauth._poll_device_token = AsyncMock()
        callback = MagicMock()
        with pytest.raises(AuthenticationError) as exc:
            await oauth.login_device_code(on_verification=callback)
        assert type(exc.value) is expected
        assert "private-marker" not in str(exc.value) + caplog.text
        api.request.assert_awaited_once()
        callback.assert_not_called()
        oauth._poll_device_token.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_device_code_can_expire_during_verification_callback(self, monkeypatch):
        oauth, api = _oauth_with_requests([_txt({"device_code": "mock", "expires_in": 10})])
        oauth._fetch_login_config = AsyncMock(return_value={
            "client_id": "mock",
            "device_authorization_endpoint": "https://idp.invalid/device",
            "token_endpoint": "https://idp.invalid/token",
        })
        loop = asyncio.get_running_loop()
        now = loop.time()
        monkeypatch.setattr(loop, "time", lambda: now)
        sleep = AsyncMock()
        monkeypatch.setattr(asyncio, "sleep", sleep)

        def delayed_callback(info):
            nonlocal now
            now += info["expires_in"]

        with pytest.raises(AuthenticationError, match="timed out"):
            await oauth.login_device_code(on_verification=delayed_callback)
        sleep.assert_not_awaited()
        api.request.assert_awaited_once()  # device authorization only, no token poll

    @pytest.mark.asyncio
    async def test_device_authorization_missing_device_code_raises(self):
        # _fetch_login_config makes 3 JSON calls, then the device-auth POST
        config_markets = {"countries": {"countrySpecifications": {"DE": {"defaultLanguage": "de"}}}}
        oauth, api = _oauth_with_requests([
            config_markets,                       # step 1 markets (json)
            {},                                   # step 2 marketcfg (json)
            {},                                   # step 3 openid (json)
            _txt({"error": "invalid_client"}),    # device authorization (rsp_wtxt)
        ])
        with pytest.raises(AuthenticationError, match="did not return a device_code"):
            await oauth.login_device_code()

    @pytest.mark.asyncio
    async def test_full_device_flow_calls_finalize(self):
        config_markets = {"countries": {"countrySpecifications": {"DE": {"defaultLanguage": "de"}}}}
        cb = MagicMock()
        oauth, api = _oauth_with_requests([
            config_markets,   # markets
            {},               # marketcfg
            {"device_authorization_endpoint": "https://idp/device", "token_endpoint": "https://idp/token"},
            _txt({
                "device_code": "DEV", "user_code": "ABCD-1234",
                "verification_uri": "https://idp/verify",
                "verification_uri_complete": "https://idp/verify?code=ABCD-1234",
                "interval": 1, "expires_in": 600,
            }),
            _txt({"access_token": "idk_abc", "id_token": "id_abc", "refresh_token": "r"}),  # poll
        ])
        # Stub the shared tail so we only exercise the device-code front half.
        oauth._finalize_session = AsyncMock(return_value={"bearer_token": {"access_token": "idk_abc"}})
        with patch("audi_connect.oauth.asyncio.sleep", new=AsyncMock()):
            result = await oauth.login_device_code(on_verification=cb)

        cb.assert_called_once()
        assert cb.call_args.args[0]["user_code"] == "ABCD-1234"
        oauth._finalize_session.assert_awaited_once()
        bearer_arg = oauth._finalize_session.await_args.args[0]
        assert bearer_arg["access_token"] == "idk_abc"
        assert result["bearer_token"]["access_token"] == "idk_abc"
