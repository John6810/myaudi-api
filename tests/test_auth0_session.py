"""Persisted Auth0 sessions only, no browser or network."""
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import server
from audi_connect.api import AudiAPI
from audi_connect.auth import AudiAuth
from audi_connect.auth0 import AudiAuth0, TOKEN_URL
from audi_connect.token_store import TokenStore
from audi_connect.vehicle import AudiVehicle


def fixture(tmp_path, age=0):
    path = tmp_path / "session.json"
    store = TokenStore(str(path))
    state = AudiAuth0.state_from_token(
        dict(access_token="fake", refresh_token="fixture", expires_in=3600), "fixture", "fr",
    )
    store.save(state)
    data = json.loads(path.read_bytes())
    data["saved_at"] = time.time() - age
    path.write_text(json.dumps(data))
    return path, store


def response(payload, status=200):
    return SimpleNamespace(status=status), json.dumps(payload)


def setup_client(monkeypatch, store, responses):
    monkeypatch.setattr(server, "AUTH0_ONLY", True)
    monkeypatch.setattr(server, "AUDI_COUNTRY", "BE")
    api = AudiAPI(MagicMock())
    api.request = AsyncMock(side_effect=responses)
    monkeypatch.setattr(server, "AudiAPI", lambda session: api)
    monkeypatch.setattr("audi_connect.auth.TokenStore", lambda: store)
    client = server.AudiClient()
    client._session = MagicMock()
    return client, api


@pytest.mark.asyncio
@pytest.mark.parametrize("age", [30, 4000])
async def test_auth0_recovery(monkeypatch, tmp_path, age):
    path, store = fixture(tmp_path, age)
    before = path.read_bytes()
    replies = [response({"data": {"userVehicles": [{"vin": "TEST", "vehicle": None}]},
                         "errors": [{"path": ["userVehicles", 0, "vehicle"],
                                     "extensions": {"code": "INTERNAL_SERVER_ERROR"}}]})]
    if age > 3600:
        replies.insert(0, response(dict(access_token="new", refresh_token="rotated", expires_in=3600)))
    client, api = setup_client(monkeypatch, store, replies)
    assert await client.ensure_auth()
    assert await client.ensure_auth()
    assert isinstance(client.vehicles[0], AudiVehicle)
    assert await client._auth.get_tripdata("TEST", "shortTerm") == {}
    calls = api.request.await_args_list
    assert len(calls) == (2 if age > 3600 else 1)
    assert all(c.kwargs["single_attempt"] for c in calls)
    assert calls[-1].args[1].endswith("/graphql")
    data = store.load()
    assert data["auth_method"] == "auth0" and data["xclient_id"] is None
    if age > 3600:
        assert calls[0].args[1] == TOKEN_URL
        assert data["bearer_token"]["refresh_token"] == "rotated"
        assert calls[-1].kwargs["headers"]["Authorization"] == "Bearer new"
    else:
        assert path.read_bytes() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["missing", "legacy", "expired", "denied", "timeout", "inventory", "disk"])
async def test_no_retry_or_fallback(monkeypatch, tmp_path, case):
    path, store = fixture(tmp_path, 4000 if case != "inventory" else 0)
    if case == "missing":
        path.unlink()
    if case == "legacy":
        path.write_text(path.read_text().replace("auth0", "idk"))
    if case == "expired":
        path, store = fixture(tmp_path, 31 * 86400)
    before = path.read_bytes() if path.exists() else None
    reply = response({"error": "invalid_grant"}, 401)
    if case == "disk":
        reply = response(dict(access_token="new", refresh_token="rotated", expires_in=3600))
        monkeypatch.setattr("audi_connect.token_store.os.replace", MagicMock(side_effect=OSError()))
    client, api = setup_client(monkeypatch, store, [TimeoutError() if case == "timeout" else reply])
    assert not await client.ensure_auth()
    assert not await client.ensure_auth()
    assert client.auth_cooling_down
    assert api.request.await_count == (0 if case in {"missing", "legacy", "expired"} else 1)
    assert (path.read_bytes() if path.exists() else None) == before


@pytest.mark.asyncio
async def test_no_replay_after_transport_error():
    session = MagicMock()
    session.request.side_effect = OSError("offline")
    auth = AudiAuth(AudiAPI(session), "BE")
    with pytest.raises(OSError):
        await auth._api.request("POST", "https://example.invalid", None, single_attempt=True)
    session.request.assert_called_once()
    assert session.request.call_args.kwargs["allow_redirects"] is False


@pytest.mark.asyncio
async def test_rate_limit_stops_followup_reads():
    from aiohttp import ClientResponseError

    session = MagicMock()
    response = session.request.return_value.__aenter__.return_value
    response.status = 429
    response.headers = {"Retry-After": "7200"}
    response.text = AsyncMock(return_value="{}")
    api = AudiAPI(session)
    first, _ = await api.request("POST", "https://example.invalid", None, rsp_wtxt=True)
    assert first.status == 429 and api.retry_after > 7100
    with pytest.raises(ClientResponseError):
        await api.get("https://example.invalid")
    session.request.assert_called_once()
