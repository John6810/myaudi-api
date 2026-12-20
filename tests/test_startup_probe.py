"""Use only synthetic sessions, temporary storage and simulated HTTP responses."""

import asyncio
import json
import logging
import os
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from fastapi.testclient import TestClient

import server
from audi_connect import startup_probe as probe
from audi_connect.auth0 import AudiAuth0
from audi_connect.exceptions import AuthenticationError
from audi_connect.token_store import TokenStore


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "STARTUP_PROBE_ONLY", "1")
    monkeypatch.setattr(server, "AUTH0_ONLY", True)
    monkeypatch.setattr(server, "WATCH_INTERVAL", 0)
    monkeypatch.setattr(server, "AUDI_COUNTRY", "DE")
    monkeypatch.setattr(server, "AUDI_API_KEY", "fixture")
    monkeypatch.setattr(server, "client", server.AudiClient())
    monkeypatch.setattr(server.client, "ensure_auth", AsyncMock())
    monkeypatch.setattr(server, "_background_watcher", AsyncMock())
    monkeypatch.setattr(server, "create_session", MagicMock())
    monkeypatch.setattr(server, "reserve_probe", Mock(side_effect=lambda: (tmp_path / probe.MARKER).touch(exist_ok=False)))
    store = TokenStore(str(tmp_path / "synthetic.json"))
    monkeypatch.setattr("audi_connect.auth.TokenStore", lambda: store)
    return store


def reply(status, body):
    context = MagicMock()
    response = context.__aenter__.return_value
    response.status = status
    response.headers = {}
    response.text = AsyncMock(return_value=json.dumps(body))
    return context


@pytest.mark.asyncio
@pytest.mark.parametrize("case, count", [
    ("missing", 0), ("fresh", 1), ("rotate", 2), ("429", 1), ("lost", 1), ("inventory", 2),
])
async def test_single_restore_across_concurrent_and_later_starts(isolated, case, count, caplog):
    caplog.set_level(logging.INFO)
    if case != "missing":
        isolated.save(AudiAuth0.state_from_token(
            dict(access_token="fake", refresh_token="initial", expires_in=3600 if case == "fresh" else 60),
            "fixture", "de",
        ))
    session = server.create_session.return_value.__aenter__.return_value
    inventory = reply(503 if case == "inventory" else 200, {"data": {"userVehicles": []}})
    refresh = reply(200, dict(access_token="new", refresh_token="rotated", expires_in=3600))
    session.request = MagicMock(side_effect={
        "fresh": [inventory], "429": [reply(429, {"error": "private-marker"})],
        "lost": [OSError("private-marker")],
    }.get(case, [refresh, inventory]))
    await asyncio.gather(server._startup_probe(), server._startup_probe())
    await server._startup_probe()
    server.create_session.assert_called_once()
    assert session.request.call_count == count
    assert all(c.kwargs["allow_redirects"] is False for c in session.request.call_args_list)
    assert ("inventory accepted" in caplog.text) == (case in {"fresh", "rotate"})
    assert "private-marker" not in caplog.text
    if count == 2:
        assert isolated.load()["bearer_token"]["refresh_token"] == "rotated"
    assert not server.client.authenticated


@pytest.mark.asyncio
@pytest.mark.parametrize("flag, strict, interval", [("bad", True, 0), ("1", False, 0), ("1", True, 900)])
async def test_invalid_probe_never_starts_normal_workers(isolated, monkeypatch, flag, strict, interval):
    monkeypatch.setattr(server, "STARTUP_PROBE_ONLY", flag)
    monkeypatch.setattr(server, "AUTH0_ONLY", strict)
    monkeypatch.setattr(server, "WATCH_INTERVAL", interval)
    async with server.lifespan(server.app):
        await asyncio.sleep(0)
    server.reserve_probe.assert_not_called()
    server.create_session.assert_not_called()
    server.client.ensure_auth.assert_not_awaited()
    server._background_watcher.assert_not_awaited()


def test_probe_never_serves_reads_or_actions(isolated):
    client = TestClient(server.app)
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 503
    assert client.get("/status").status_code == 401
    headers = {"X-API-Key": "fixture"}
    assert client.get("/status", headers=headers).status_code == 503
    assert client.post("/DEMO/unlock", headers=headers).status_code == 503
    server.client.ensure_auth.assert_not_awaited()
    server.create_session.assert_not_called()


@pytest.mark.asyncio
async def test_cancelled_startup_does_not_rearm_probe(isolated, monkeypatch):
    entered = asyncio.Event()

    async def wait_for_shutdown(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(server.AudiAuth, "login", wait_for_shutdown)
    async with server.lifespan(server.app):
        await asyncio.wait_for(entered.wait(), 2)
    await server._startup_probe()
    server.create_session.assert_called_once()
    server.client.ensure_auth.assert_not_awaited()


@pytest.mark.asyncio
async def test_storage_failure_prevents_opening_session(isolated):
    server.reserve_probe.side_effect = PermissionError()
    await server._startup_probe()
    server.create_session.assert_not_called()


@pytest.mark.asyncio
async def test_transport_refuses_replays_and_other_grants():
    session = MagicMock()
    session.request.return_value = reply(200, {})
    api = probe.ProbeAPI(session)
    async def post(url, data=""):
        await api.request("POST", url, data, rsp_wtxt=True)
    with pytest.raises(AuthenticationError):
        await post(probe.TOKEN_URL, "grant_type=authorization_code")
    with pytest.raises(AuthenticationError):
        await post("https://example.invalid/status")
    await post(probe.TOKEN_URL, "grant_type=refresh_token")
    with pytest.raises(AuthenticationError):
        await post(probe.TOKEN_URL, "grant_type=refresh_token")
    await post(probe.INVENTORY_URL)
    with pytest.raises(AuthenticationError):
        await post(probe.INVENTORY_URL)
    assert session.request.call_count == 2


@pytest.mark.skipif(os.name != "posix", reason="Linux container directory descriptors")
@pytest.mark.parametrize("fail_at", [None, 1, 2])
def test_durable_reservation_never_rearmed(monkeypatch, tmp_path, fail_at):
    monkeypatch.setattr(probe, "_private_mount", lambda: tmp_path)
    sync = Mock(side_effect=[OSError()] if fail_at == 1 else [None, OSError()] if fail_at else os.fsync)
    monkeypatch.setattr(os, "fsync", sync)
    if fail_at:
        with pytest.raises(OSError):
            probe.reserve_probe()
    else:
        probe.reserve_probe()
    assert sync.call_count == (fail_at or 2)
    with pytest.raises(FileExistsError):
        probe.reserve_probe()
    assert (tmp_path / probe.MARKER).stat().st_mode & 0o777 == 0o600
