"""Validate quick-start examples without running the shell, Uvicorn or Docker."""

import shlex
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import httpx
import pytest

import server
from audi_connect.vehicle import AudiVehicle

README = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
COMMANDS = README.replace(chr(92) + chr(10), " ").splitlines()


@pytest.mark.parametrize("program", ["uvicorn", "docker run"])
def test_launch_example_injects_configuration(program):
    # Both programs read --env-file before the application imports server.py.
    argv = shlex.split(next(line for line in COMMANDS if line.startswith(program + " ")))
    assert "--env-file" in argv
    assert argv[argv.index("--env-file") + 1] == ".env"
    if program == "docker run":
        assert argv.index("--env-file") < len(argv) - 2


@pytest.mark.asyncio
async def test_quickstart_requests_are_accepted_by_the_asgi_app(monkeypatch):
    auth = AsyncMock()
    auth.get_stored_vehicle_data.return_value = {"fuelStatus": {"rangeStatus": {"value": {
        "totalRange_km": 200, "carCapturedTimestamp": "2025-01-01T00:00:00Z",
    }}}}
    auth.get_stored_position.return_value = None
    auth.get_tripdata.return_value = {}
    backend = server.AudiClient()
    backend.vehicles = [AudiVehicle(auth, {"vin": "DEMO"})]
    backend.ensure_auth = AsyncMock(return_value=True)
    monkeypatch.setattr(server, "client", backend)
    monkeypatch.setattr(server, "AUDI_API_KEY", "example-only")
    monkeypatch.setattr(server.limiter, "enabled", False)
    monkeypatch.setattr(server.asyncio, "sleep", AsyncMock())
    transport = httpx.ASGITransport(app=server.app)
    paths = set()
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for line in COMMANDS:
            if not line.startswith("curl "):
                continue
            args = shlex.split(line.replace("$AUDI_API_KEY", "example-only"))
            url = urlsplit(args[-1])
            method = args[args.index("-X") + 1] if "-X" in args else "GET"
            headers = {}
            if "-H" in args:
                key, value = args[args.index("-H") + 1].split(":", 1)
                headers[key] = value.strip()
            path = url.path.replace("WAUXXXXX", "DEMO")
            paths.add(path)
            response = await client.request(method, path, headers=headers, params=url.query)
            assert response.status_code == 200, path
            if method == "POST":
                assert response.json()["status"] == "sent_unconfirmed"
                assert "vehicle_status" in response.json()
            else:
                assert response.json()["vehicles"][0]["range"] == "200 km"
    assert {"/brief", "/status", "/DEMO/lock"} <= paths
    auth.set_vehicle_lock.assert_awaited_once_with("DEMO", lock=True)
    # The confirmed request invalidates the previously cached status.
    assert auth.get_stored_vehicle_data.await_count == 2
