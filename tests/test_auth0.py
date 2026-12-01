"""Auth0 regression tests: all provider responses are mocked, no live requests."""
import asyncio
from contextlib import asynccontextmanager
import base64
import hashlib
import json
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
from aiohttp.test_utils import make_mocked_request
from aioresponses import aioresponses
import pytest
from yarl import URL

from audi_connect.api import AudiAPI
from audi_connect.auth import AudiAuth
from audi_connect.auth0 import AudiAuth0, BrowserChallenge, REDIRECT_URI, TOKEN_URL
from audi_connect.browser_login import browser_login, callback_app
from audi_connect.exceptions import AuthenticationError, BrowserLoginRequiredError, RefreshTokenRejectedError, TokenRefreshError
from audi_connect.token_store import TokenStore

GRAPHQL = 'https://app-api.live-my.audi.com/vgql/v1/graphql'


@asynccontextmanager
async def mock_http():
    with aioresponses() as http:
        async with aiohttp.ClientSession() as session:
            yield session, http


def token(access='ACCESS_CANARY', refresh='REFRESH_CANARY'):
    return {'access_token': access, 'refresh_token': refresh, 'expires_in': 3600}


def state():
    return AudiAuth0.state_from_token(token(), 'client', 'fr')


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
    response = await match.handler(request)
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
        with pytest.raises(aiohttp.ClientResponseError):
            await auth.finish_browser_login(ch, code)
        cached = json.loads(path.read_text())
        assert cached['auth_method'] == 'auth0'
        assert cached['bearer_token']['refresh_token'] == 'REFRESH_CANARY'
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
async def test_restore_refresh_rotates_once_then_reads_graphql_and_207(tmp_path):
    path = tmp_path / 'tokens.json'
    store = TokenStore(str(path))
    store.save(state(), saved_at=time.time() - 4000)
    async with mock_http() as (session, http):
        http.post(TOKEN_URL, payload=token('NEW_ACCESS', 'NEW_REFRESH'))
        http.post(GRAPHQL, payload={'data': {'userVehicles': [{'vin': 'TESTVIN'}]}})
        import re
        http.get(re.compile(r'https://emea.bff.cariad.digital/vehicle/v1/vehicles/TESTVIN/selectivestatus.*'),
                 status=207, payload={'charging': {'batteryStatus': {'value': {'currentSOC_pct': 76}}}})
        auth = AudiAuth(AudiAPI(session), 'BE', token_store=store)
        assert await auth.login('', '') == [{'vin': 'TESTVIN'}]
        assert (await auth.get_stored_vehicle_data('TESTVIN'))['charging']['batteryStatus']['value']['currentSOC_pct'] == 76
        assert await auth.get_tripdata('TESTVIN', 'shortTerm') == {}
        assert json.loads(path.read_text())['bearer_token']['refresh_token'] == 'NEW_REFRESH'
        assert len(http.requests) == 3  # No IDK, MBB, discovery or password calls.
        assert http.requests[('POST', URL(GRAPHQL))][0].kwargs['headers']['Authorization'] == 'Bearer NEW_ACCESS'
        assert not await auth.refresh_tokens(10)


@pytest.mark.asyncio
@pytest.mark.parametrize('status,payload', [(500, {'error': 'invalid_grant'}), (400, {'error': 'invalid_client'}),
                                          (502, 'SECRET_RAW_RESPONSE'), (200, {'access_token': 'SECRET_NO_EXPIRY'})])
async def test_refresh_failure_preserves_cache_without_fallback(tmp_path, status, payload, caplog):
    path = tmp_path / 'tokens.json'
    store = TokenStore(str(path))
    store.save(state(), saved_at=time.time() - 4000)
    before = path.read_bytes()
    async with mock_http() as (session, http):
        http.post(TOKEN_URL, status=status, payload=payload)
        auth = AudiAuth(AudiAPI(session), 'BE', token_store=store)
        with pytest.raises(TokenRefreshError) as exc:
            await auth.login('', '')
        assert not isinstance(exc.value, RefreshTokenRejectedError)
        assert path.read_bytes() == before
        assert sum(len(v) for v in http.requests.values()) == 1
        assert 'SECRET' not in str(exc.value) + caplog.text


@pytest.mark.asyncio
async def test_rejected_refresh_requires_manual_login(tmp_path):
    path = tmp_path / 'tokens.json'
    store = TokenStore(str(path))
    store.save(state(), saved_at=time.time() - 4000)
    async with mock_http() as (session, http):
        http.post(TOKEN_URL, status=400, payload={'error': 'invalid_grant'})
        with pytest.raises(BrowserLoginRequiredError):
            await AudiAuth(AudiAPI(session), 'BE', token_store=store).login('', '')
        assert sum(len(v) for v in http.requests.values()) == 1


@pytest.mark.asyncio
async def test_refresh_without_rotation_retains_refresh_token():
    async with mock_http() as (session, http):
        http.post(TOKEN_URL, payload={'access_token': 'new', 'expires_in': 3600})
        updated = await AudiAuth0(AudiAPI(session), 'BE').refresh(state())
        assert updated.bearer_token['refresh_token'] == 'REFRESH_CANARY'


@pytest.mark.asyncio
@pytest.mark.parametrize('country', ['BE', 'DE', 'FR', 'CA'])
async def test_headless_cold_start_makes_no_audi_request(country):
    async with mock_http() as (session, http):
        with pytest.raises(BrowserLoginRequiredError):
            await AudiAuth(AudiAPI(session), country).login('', '')
        assert not http.requests


@pytest.mark.asyncio
async def test_server_blocks_repeated_browser_login_requests(monkeypatch):
    import server
    client = server.AudiClient()
    monkeypatch.setattr(server, 'AUDI_COUNTRY', 'BE')
    with aioresponses() as http:
        try:
            assert not await client.ensure_auth()
            assert client._auth_blocked
            assert not await client.ensure_auth()
            assert not http.requests
        finally:
            if client._session:
                await client._session.close()


def test_atomic_write_failure_keeps_original_and_surfaces_error(tmp_path):
    path = tmp_path / 'tokens.json'
    store = TokenStore(str(path))
    store.save(state())
    before = path.read_bytes()
    with patch('audi_connect.token_store.os.replace', side_effect=OSError('disk unavailable')):
        with pytest.raises(BrowserLoginRequiredError):
            store.save(state(), strict=True)
    assert path.read_bytes() == before


@pytest.mark.asyncio
async def test_callback_cannot_listen_on_lan():
    auth = MagicMock()
    with pytest.raises(AuthenticationError, match='loopback'):
        await browser_login(auth, MagicMock(), bind_host='0.0.0.0')
    auth._auth0.prepare.assert_not_called()


@pytest.mark.asyncio
async def test_auth0_rate_limit_blocks_further_calls_and_keeps_cache(tmp_path):
    path = tmp_path / 'tokens.json'
    store = TokenStore(str(path))
    store.save(state(), saved_at=time.time() - 4000)
    before = path.read_bytes()
    async with mock_http() as (session, http):
        http.post(TOKEN_URL, status=429, headers={'Retry-After': '7200'})
        auth = AudiAuth(AudiAPI(session), 'BE', token_store=store)
        for _ in range(2):
            with pytest.raises(TokenRefreshError):
                await auth.login('', '')
        assert path.read_bytes() == before
        assert auth.retry_after > 7190
        assert sum(len(v) for v in http.requests.values()) == 1


def test_server_honors_restored_auth0_age_and_short_lifetime(tmp_path):
    import server
    auth = AudiAuth(MagicMock(), 'BE', token_store=TokenStore(str(tmp_path / 'tokens.json')))
    auth._set_state(state())
    auth._tokens_saved_at = time.time() - 3200
    client = server.AudiClient()
    client._auth = auth
    client.authenticated = True
    client._auth_time = time.time()  # A restart must not reset the token's age.
    assert not client._needs_refresh()
    auth._tokens_saved_at -= 150
    assert client._needs_refresh()
    auth._tokens_saved_at = time.time() - 350
    auth._state.bearer_token['expires_in'] = 600
    assert client._needs_refresh()


@pytest.mark.asyncio
async def test_partial_graphql_metadata_keeps_session_and_constructs_vehicle(tmp_path):
    from audi_connect.vehicle import AudiVehicle
    path = tmp_path / 'tokens.json'
    store = TokenStore(str(path))
    store.save(state())
    body = {
        'data': {'userVehicles': [{'vin': 'TESTVIN', 'mappingVin': None, 'vehicle': {'core': None, 'media': None}}]},
        'errors': [{'message': 'PRIVATE_PROVIDER_MESSAGE', 'path': ['userVehicles', 0, field],
                    'extensions': {'code': 'INTERNAL_SERVER_ERROR'}} for field in ('vehicle', 'mappingVin')],
    }
    async with mock_http() as (session, http):
        http.post(GRAPHQL, payload=body)
        auth = AudiAuth(AudiAPI(session), 'BE', token_store=store)
        vehicles = await auth.login('', '')
        vehicle = AudiVehicle(auth, vehicles[0])
        assert vehicle.vin == 'TESTVIN'
        assert vehicle.title == vehicle.model == vehicle.model_year == ''
        assert sum(len(v) for v in http.requests.values()) == 1  # No unnecessary token refresh.


@pytest.mark.asyncio
@pytest.mark.parametrize('bad_data,path', [(None, ['userVehicles']),
    ({'userVehicles': [{'vin': None}]}, ['userVehicles', 0, 'vin']),
    ({'userVehicles': [{'vin': 'TESTVIN'}]}, ['userVehicles', 0, 'userRole'])])
async def test_unusable_graphql_data_does_not_refresh_tokens(tmp_path, bad_data, path):
    from audi_connect.exceptions import AudiConnectError
    store = TokenStore(str(tmp_path / 'tokens.json'))
    store.save(state())
    async with mock_http() as (session, http):
        http.post(GRAPHQL, payload={'data': bad_data, 'errors': [{'path': path, 'extensions': {'code': 'INTERNAL_SERVER_ERROR'}}]})
        auth = AudiAuth(AudiAPI(session), 'BE', token_store=store)
        with pytest.raises(AudiConnectError) as error:
            await auth.login('', '')
        assert not isinstance(error.value, AuthenticationError)
        assert sum(len(v) for v in http.requests.values()) == 1
