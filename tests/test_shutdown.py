"""Exercise lifespan ownership without running a server, watcher or real login."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

import server
from audi_connect.api import AudiAPI
from audi_connect.endpoints import AudiEndpoints


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_mode", ["normal", "error", "cancel"])
async def test_lifespan_joins_workers_before_closing_session(monkeypatch, exit_mode):
    client = server.AudiClient()
    session = AsyncMock()
    client._session = session
    monkeypatch.setattr(server, "client", client)
    monkeypatch.setattr(server, "AUDI_USERNAME", "fixture")
    monkeypatch.setattr(server, "AUDI_PASSWORD", "fixture")
    monkeypatch.setattr(server, "WATCH_INTERVAL", 900)
    started = asyncio.Event()
    workers = set()
    events = []

    async def blocked(name):
        workers.add(asyncio.current_task())
        if len(workers) == 2:
            started.set()
        try:
            await asyncio.Event().wait()
        finally:
            # Simulate asynchronous request cleanup that must finish before close.
            await asyncio.sleep(0)
            events.append(name)

    async def close():
        events.append("close")

    session.close.side_effect = close
    monkeypatch.setattr(client, "login", lambda: blocked("login"))
    monkeypatch.setattr(server, "_background_watcher", lambda: blocked("watcher"))

    async def run():
        async with server.lifespan(server.app):
            await asyncio.wait_for(started.wait(), timeout=2)
            if exit_mode == "error":
                raise RuntimeError("application stopped")
            if exit_mode == "cancel":
                await asyncio.Event().wait()

    try:
        if exit_mode == "normal":
            await run()
        elif exit_mode == "error":
            with pytest.raises(RuntimeError, match="application stopped"):
                await run()
        else:
            task = asyncio.create_task(run())
            await asyncio.wait_for(started.wait(), timeout=2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert all(task.done() for task in workers)
        assert sorted(events[:-1]) == ["login", "watcher"]
        assert events[-1] == "close"
        session.close.assert_awaited_once()
        assert client._session is None
        assert not client._auth_lock.locked()
    finally:
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)


@pytest.mark.asyncio
async def test_reopening_lifespan_cannot_reuse_closed_session(monkeypatch):
    client = server.AudiClient()
    monkeypatch.setattr(server, "client", client)
    monkeypatch.setattr(server, "AUDI_USERNAME", "fixture")
    monkeypatch.setattr(server, "AUDI_PASSWORD", "fixture")
    monkeypatch.setattr(server, "WATCH_INTERVAL", 0)
    sessions = []

    async def login():
        client._session = AsyncMock()
        sessions.append(client._session)
        client.authenticated = True
        client._auth_time = server.time.time()
        return True

    monkeypatch.setattr(client, "login", login)
    for count in (1, 2):
        async with server.lifespan(server.app):
            await asyncio.sleep(0)
            assert len(sessions) == count
        sessions[-1].close.assert_awaited_once()
        assert not client.authenticated


@pytest.mark.asyncio
async def test_last_region_reader_joins_cancelled_discovery():
    started = asyncio.Event()
    cleaned = asyncio.Event()
    workers = set()

    async def lookup(url):
        workers.add(asyncio.current_task())
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            cleaned.set()

    api = MagicMock(spec=AudiAPI)
    api.get.side_effect = lookup
    endpoints = AudiEndpoints(api, "US")
    reader = asyncio.create_task(endpoints.home_region("fixture"))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        reader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader
        assert cleaned.is_set()
        assert all(task.done() for task in workers)
        api.get.side_effect = None
        api.get.return_value = {"homeRegion": {"baseUri": {"content": "https://mal-test.example.invalid/api"}}}
        assert await endpoints.home_region("fixture") == "https://fal-test.example.invalid"
        assert api.get.await_count == 2
    finally:
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
