"""Passive service telemetry with a synthetic clock and simulated transport."""

import math
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aioresponses import aioresponses
from prometheus_client import REGISTRY
from tenacity import wait_none

import server
from audi_connect.api import AudiAPI
from audi_connect.auth import AudiAuth
from audi_connect.exceptions import RefreshTokenRejected


URL = "https://example.invalid/fixture"


def sample(metric, **labels):
    value = REGISTRY.get_sample_value("audi_" + metric, labels)
    assert value is not None
    return value


@pytest.mark.asyncio
@pytest.mark.parametrize("status, mode", [(401, "raw_reply"), (403, "rsp_wtxt"), (429, "rsp_wtxt")])
async def test_response_count_and_local_rate_limit(monkeypatch, mock_response_writer, status, mode):
    client = server.AudiClient()
    monkeypatch.setattr(server, "client", client)
    assert sample("upstream_backoff_seconds") == 0
    attempts = sample("upstream_requests_total")
    responses = sample("upstream_responses_total", status=str(status))
    async with aiohttp.ClientSession() as session:
        api = AudiAPI(session)
        api.observe_http = server._observe_http
        client._auth = AudiAuth(api, country="DE")
        with aioresponses() as http:
            http.get(URL, status=status, headers={"Retry-After": "7200"}, body="{}")
            await api.request("GET", URL, None, **{mode: True})
            if status == 429:
                assert 7100 < sample("upstream_backoff_seconds") <= 7200
                with pytest.raises(aiohttp.ClientResponseError) as error:
                    await api.get(URL)
                assert error.value.status == 429
            else:
                assert sample("upstream_backoff_seconds") == 0
    assert sample("upstream_requests_total") == attempts + 1
    assert sample("upstream_responses_total", status=str(status)) == responses + 1
    assert sample("upstream_last_denial_timestamp_seconds", status=str(status)) > 0


@pytest.mark.asyncio
async def test_transport_retry_counts_two_attempts_one_response(monkeypatch, mock_response_writer):
    monkeypatch.setattr(AudiAPI.request.retry, "wait", wait_none())
    attempts = sample("upstream_requests_total")
    responses = sample("upstream_responses_total", status="other")
    async with aiohttp.ClientSession() as session:
        api = AudiAPI(session)
        api.observe_http = server._observe_http
        with aioresponses() as http:
            http.get(URL, exception=OSError("offline"))
            http.get(URL, status=207, payload={"partial": True})
            assert await api.get(URL) == {"partial": True}
    assert sample("upstream_requests_total") == attempts + 2
    assert sample("upstream_responses_total", status="other") == responses + 1


@pytest.mark.asyncio
async def test_observer_failure_cannot_replay_or_hide_ack(caplog):
    session = MagicMock()
    session.request.return_value.__aenter__.return_value.status = 204
    api = AudiAPI(session)
    api.observe_http = MagicMock(side_effect=OSError("private fixture"))
    assert await api.request("POST", URL, None, command_ack=True, single_attempt=True) == {}
    session.request.assert_called_once()
    assert api.observe_http.call_count == 2
    assert "private fixture" not in caplog.text


@pytest.mark.parametrize("expiry, age, due, remaining", [
    (3600, 1200, 1500, 2400),
    (1200, 900, 0, 300),
    (120, 59, 1, 61),
    (120, 121, 0, 0),
])
def test_scrape_uses_session_age_without_authentication(monkeypatch, expiry, age, due, remaining):
    client = server.AudiClient()
    monkeypatch.setattr(server, "client", client)
    monkeypatch.setattr(server, "monotonic", lambda: 10_000)
    monkeypatch.setattr(server, "AUTH0_ONLY", True)
    client.login = AsyncMock()
    client._auth = MagicMock(audi_token={"expires_in": expiry}, retry_after=0)
    client._auth.refresh_tokens = AsyncMock()
    client._auth_time = 10_000 - age
    assert math.isnan(sample("auth0_access_expires_seconds"))
    client.authenticated = True
    assert sample("auth0_refresh_due_seconds") == due
    assert sample("auth0_access_expires_seconds") == remaining
    assert client._needs_refresh() is (due == 0)
    monkeypatch.setattr(server, "AUTH0_ONLY", False)
    assert math.isnan(sample("auth0_refresh_due_seconds"))
    assert math.isnan(sample("auth0_access_expires_seconds"))
    client.login.assert_not_called()
    client._auth.refresh_tokens.assert_not_called()


@pytest.mark.asyncio
async def test_rejected_refresh_reports_one_failure_and_persistent_block(monkeypatch):
    client = server.AudiClient()
    monkeypatch.setattr(server, "client", client)
    monkeypatch.setattr(server, "AUTH0_ONLY", True)
    client.authenticated = True
    client._auth_time = server.monotonic() - 4000
    client._auth = MagicMock(audi_token={"expires_in": 3600}, retry_after=0)
    client._auth.refresh_tokens = AsyncMock(side_effect=RefreshTokenRejected("fixture"))
    client.login = AsyncMock()
    assert sample("auth_blocked") == 0
    server.audi_auth_refresh_total.labels(result="refresh_failure")
    failures = sample("auth_refresh_total", result="refresh_failure")
    assert not await client.ensure_auth()
    assert not await client.ensure_auth()
    assert sample("auth_blocked") == 1
    assert sample("auth_refresh_total", result="refresh_failure") == failures + 1
    client._auth.refresh_tokens.assert_awaited_once()
    client.login.assert_not_called()
