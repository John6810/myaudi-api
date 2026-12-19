"""Auth0 regression tests: all provider responses are mocked, no live requests."""
import asyncio
from contextlib import asynccontextmanager
import base64
import hashlib
import json
import time
import os
import sys

import main
from aiohttp import web
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import AsyncMock, MagicMock

import aiohttp
from aiohttp.test_utils import make_mocked_request
from aioresponses import aioresponses
import pytest
from yarl import URL

from audi_connect.api import AudiAPI
from audi_connect.auth import AudiAuth
from audi_connect.auth0 import AudiAuth0, BrowserChallenge, REDIRECT_URI, TOKEN_URL
from audi_connect.browser_login import browser_login, callback_app
from audi_connect.exceptions import AuthenticationError, VehicleListUnavailable
from audi_connect.token_store import TokenStore

pytestmark = pytest.mark.usefixtures('mock_response_writer')

GRAPHQL = 'https://app-api.live-my.audi.com/vgql/v1/graphql'


@asynccontextmanager
async def mock_http():
    with aioresponses() as http:
        async with aiohttp.ClientSession() as session:
            yield session, http


def token(access='ACCESS_CANARY', refresh='REFRESH_CANARY'):
    return {'access_token': access, 'refresh_token': refresh, 'expires_in': 3600}


def callback(challenge, **extra):
    return REDIRECT_URI + '?' + urlencode({'code': 'CODE_CANARY', 'state': challenge.state, **extra})


@pytest.mark.asyncio
async def test_prepare_only_fetches_market_config_not_idk_or_device_grant():
    async with mock_http() as (session, http):
        http.get('https://content.app.my.audi.com/service/mobileapp/configurations/markets',
                 payload={'countries': {'countrySpecifications': {'BE': {'defaultLanguage': 'fr'}}}})
        http.get('https://content.app.my.audi.com/service/mobileapp/configurations/market/BE/fr?v=4.23.1',
                 payload={'idkClientIDAndroidLive': 'market-client'})
        challenge = await AudiAuth0(AudiAPI(session), 'BE').prepare()
        q = parse_qs(urlsplit(challenge.authorization_url).query)
        expected = base64.urlsafe_b64encode(hashlib.sha256(challenge.verifier.encode()).digest()).decode().rstrip('=')
        assert q['client_id'] == ['market-client']
        assert q['code_challenge'] == [expected]
        assert q['code_challenge_method'] == ['S256']
        assert q['redirect_uri'] == [REDIRECT_URI]
        assert q['scope'] == ['openid profile offline_access']
        assert len(http.requests) == 2


@pytest.mark.parametrize('bad_url', [
    'https://localhost:8080/myaudi-callback', 'http://localhost:8081/myaudi-callback',
    'http://localhost.evil:8080/myaudi-callback', 'http://127.0.0.1:8080/myaudi-callback',
    'http://user@localhost:8080/myaudi-callback', 'http://localhost:8080/other',
    'http://localhost:bad/myaudi-callback',
])
def test_callback_rejects_foreign_destination(bad_url):
    ch = BrowserChallenge('client', 'fr', 'BE')
    with pytest.raises(AuthenticationError):
        ch.accept_callback(bad_url + '?' + urlencode({'code': 'SECRET', 'state': ch.state}))
    assert not ch.consumed


@pytest.mark.parametrize('suffix', ['&state=duplicate', '&code=duplicate', '#fragment'])
def test_callback_rejects_ambiguous_values(suffix):
    ch = BrowserChallenge('client', 'fr', 'BE')
    with pytest.raises(AuthenticationError):
        ch.accept_callback(callback(ch) + suffix)


def test_callback_state_expiry_and_replay():
    ch = BrowserChallenge('client', 'fr', 'BE')
    with pytest.raises(AuthenticationError):
        ch.accept_callback(callback(ch, state='wrong'))
    assert ch.accept_callback(callback(ch)) == 'CODE_CANARY'
    with pytest.raises(AuthenticationError):
        ch.accept_callback(callback(ch))
    expired = BrowserChallenge('client', 'fr', 'BE', created=time.monotonic() - 601)
    with pytest.raises(AuthenticationError):
        expired.accept_callback(callback(expired))


@pytest.mark.asyncio
async def test_callback_receiver_keeps_encoded_code_and_clears_address():
    ch = BrowserChallenge('client', 'fr', 'BE')
    future = asyncio.get_running_loop().create_future()
    app = callback_app(ch, future)
    request = make_mocked_request('GET', '/myaudi-callback?' + urlencode({'code': 'A+B', 'state': ch.state}),
                                  headers={'Host': 'localhost:8080'}, app=app)
    match = await app.router.resolve(request)
    with pytest.raises(web.HTTPSeeOther) as redirect:
        await match.handler(request)
    response = redirect.value
    assert future.result() == 'A+B'
    assert response.status == 303
    assert response.headers['Location'] == '/done'
    assert response.headers['Cache-Control'] == 'no-store'


@pytest.mark.asyncio
async def test_exchange_saved_before_vehicle_failure_and_not_replayed(tmp_path, caplog):
    path = tmp_path / 'tokens.json'
    ch = BrowserChallenge('client', 'fr', 'BE')
    code = ch.accept_callback(callback(ch))
    async with mock_http() as (session, http):
        http.post(TOKEN_URL, payload=token())
        http.post(GRAPHQL, status=503, payload={'error': 'outage'})
        auth = AudiAuth(AudiAPI(session), 'BE', token_store=TokenStore(str(path)))
        with pytest.raises(VehicleListUnavailable):
            await auth.finish_browser_login(ch, code)
        cached = json.loads(path.read_text())
        assert cached['auth_method'] == 'auth0'
        assert cached['bearer_token']['refresh_token'] == 'REFRESH_CANARY'
        if os.name == 'posix':
            assert path.stat().st_mode & 0o777 == 0o600
        call = http.requests[('POST', URL(TOKEN_URL))][0]
        form = parse_qs(call.kwargs['data'])
        assert form['code_verifier'] == [ch.verifier]
        assert form['grant_type'] == ['authorization_code']
        assert call.kwargs['allow_redirects'] is False
        with pytest.raises(AuthenticationError, match='already'):
            await auth.finish_browser_login(ch, code)
        assert len(http.requests[('POST', URL(TOKEN_URL))]) == 1
    assert all(value not in caplog.text for value in ('CODE_CANARY', 'ACCESS_CANARY', 'REFRESH_CANARY', ch.verifier))

@pytest.mark.asyncio
async def test_refusal_and_mismatched_code_never_exchange():
    api = AsyncMock()
    auth = AudiAuth0(api, "BE")
    challenge = BrowserChallenge("client", "fr", "BE")
    with pytest.raises(AuthenticationError):
        challenge.accept_callback(callback(challenge, error="denied"))
    with pytest.raises(AuthenticationError):
        await auth.exchange(challenge, "fake")
    challenge = BrowserChallenge("client", "fr", "BE")
    challenge.accept_callback(callback(challenge))
    with pytest.raises(AuthenticationError):
        await auth.exchange(challenge, "different")
    api.request.assert_not_awaited()


@pytest.mark.asyncio
async def test_wrong_host_does_not_consume_callback():
    ch = BrowserChallenge("client", "fr", "BE")
    future = asyncio.get_running_loop().create_future()
    app = callback_app(ch, future)
    request = make_mocked_request("GET", "/myaudi-callback?code=demo&state=" + ch.state,
                                  headers={"Host": "example.invalid"}, app=app)
    match = await app.router.resolve(request)
    response = await match.handler(request)
    assert response.status == 400 and not future.done() and not ch.consumed


@pytest.mark.asyncio
async def test_loopback_only_and_unsupported_country():
    auth = AsyncMock()
    with pytest.raises(AuthenticationError, match="loopback"):
        await browser_login(auth, MagicMock(), bind_host="0.0.0.0")
    auth.prepare_browser_login.assert_not_awaited()
    api = AsyncMock()
    with pytest.raises(AuthenticationError):
        await AudiAuth0(api, "US").prepare()
    api.request.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "busy", "timeout"])
async def test_local_listener_lifecycle(monkeypatch, outcome):
    auth = AsyncMock()
    challenge = BrowserChallenge("client", "fr", "BE")
    auth.prepare_browser_login.return_value = challenge
    future = asyncio.get_running_loop().create_future()
    def fake_app(ch, result):
        assert ch is challenge
        if outcome == "success":
            result.set_result(ch.accept_callback(callback(ch)))
        future.set_result(result)
        return object()
    import audi_connect.browser_login as module
    monkeypatch.setattr(module, "callback_app", fake_app)
    runner = AsyncMock()
    create_runner = MagicMock(return_value=runner)
    site = AsyncMock()
    if outcome == "busy":
        site.start.side_effect = OSError()
    factory = MagicMock(return_value=site)
    monkeypatch.setattr(web, "AppRunner", create_runner)
    monkeypatch.setattr(web, "TCPSite", factory)
    notify = MagicMock()
    if outcome == "success":
        await browser_login(auth, notify)
        auth.finish_browser_login.assert_awaited_once_with(challenge, "CODE_CANARY")
        notify.assert_called_once_with(challenge.authorization_url)
    else:
        with pytest.raises(AuthenticationError):
            await browser_login(auth, notify, timeout=0)
        auth.finish_browser_login.assert_not_awaited()
    assert create_runner.call_args.kwargs["access_log"] is None
    factory.assert_called_once_with(runner, host="127.0.0.1", port=8080)
    runner.cleanup.assert_awaited_once()
    assert future.result().done()


@pytest.mark.parametrize("interactive,manual", [(True, True), (True, False), (False, True)])
def test_cli_login_is_explicit(monkeypatch, capsys, interactive, manual):
    import audi_connect.browser_login as module
    monkeypatch.setattr(sys.stdout, "isatty", lambda: interactive)
    monkeypatch.setattr(main, "create_session", MagicMock())
    monkeypatch.setattr(main.webbrowser, "open", MagicMock(return_value=True))
    async def simulate(auth, notify, bind_host):
        assert auth._country == "BE"
        notify("https://example.invalid/private-login")
        return [{"vin": "FICTIONAL"}]
    monkeypatch.setattr(module, "browser_login", AsyncMock(side_effect=simulate))
    monkeypatch.setattr(sys, "argv", ["main.py", "-c", "BE", "login"] + (["--no-browser"] if manual else []))
    if interactive:
        main.main()
        module.browser_login.assert_awaited_once()
    else:
        with pytest.raises(SystemExit):
            main.main()
        main.create_session.assert_not_called()
    out = capsys.readouterr().out
    assert ("private-login" in out) == (interactive and manual)
    assert "FICTIONAL" not in out
    assert main.webbrowser.open.call_count == int(interactive and not manual)


@pytest.mark.asyncio
async def test_failed_exchange_cannot_be_retried(tmp_path):
    path = tmp_path / "session.json"
    path.write_text("unchanged")
    api = MagicMock()
    api.request = AsyncMock(side_effect=TimeoutError())
    auth = AudiAuth(api, "BE", token_store=TokenStore(str(path)))
    ch = BrowserChallenge("client", "fr", "BE")
    code = ch.accept_callback(callback(ch))
    with pytest.raises(AuthenticationError):
        await auth.finish_browser_login(ch, code)
    with pytest.raises(AuthenticationError):
        await auth.finish_browser_login(ch, code)
    api.request.assert_awaited_once()
    assert api.request.await_args.kwargs["single_attempt"] is True
    assert path.read_text() == "unchanged"


def test_followup_cli_uses_only_saved_session(monkeypatch):
    monkeypatch.setattr(main, "create_session", MagicMock())
    monkeypatch.setattr(main, "connect_and_get_vehicles", AsyncMock(return_value=(None, [])))
    monkeypatch.setattr(sys, "argv", ["main.py", "-c", "BE", "status"])
    monkeypatch.setattr(main, "DEFAULT_VIN", None)
    main.main()
    assert main.connect_and_get_vehicles.await_args.kwargs["auth0_only"] is True


@pytest.mark.asyncio
async def test_optional_read_is_scoped_to_one_vehicle(monkeypatch, capsys):
    import audi_connect.browser_login as module
    from types import SimpleNamespace

    auth = AsyncMock()
    auth.get_stored_vehicle_data.return_value = {
        "charging": {"batteryStatus": {"value": {"currentSOC_pct": 40}}},
    }
    monkeypatch.setattr("audi_connect.auth.AudiAuth", MagicMock(return_value=auth))
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(main, "create_session", MagicMock())
    monkeypatch.setattr(main, "DEFAULT_VIN", None)
    monkeypatch.setattr(module, "browser_login", AsyncMock(return_value=[{"vin": "ONE"}, {"vin": "TWO"}]))
    args = SimpleNamespace(country="BE", spin=None, api_level=1, bind_loopback="localhost",
                           read_once=True, vin=None)
    with pytest.raises(AuthenticationError):
        await main.cmd_login(args)
    auth.get_stored_vehicle_data.assert_not_awaited()
    args.vin = "two"
    await main.cmd_login(args)
    auth.get_stored_vehicle_data.assert_awaited_once_with("TWO")
    output = capsys.readouterr().out
    assert "40%" in output and "TWO" not in output
