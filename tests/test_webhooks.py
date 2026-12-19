"""Verify outgoing CLI and server webhooks without running either watcher."""

import hashlib
import hmac
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import aiohttp
import pytest

import main
import server


URL = "https://hooks.example.invalid/private-route?key=private-query"
SECRET = "fictional-signing-key"
PAYLOAD = {
    "event": "state_change",
    "vin": "TEST",
    "title": "Véhicule de test",
    "changes": {"locked": {"old": False, "new": True}},
    "state": {"locked": True},
}


@pytest.fixture(params=["cli", "server"])
def webhook(request, monkeypatch):
    session = MagicMock()
    session.__aenter__.return_value = session
    monkeypatch.setattr(aiohttp, "ClientSession", MagicMock(return_value=session))

    async def send(secret=SECRET):
        if request.param == "cli":
            monkeypatch.setenv("AUDI_WEBHOOK_SECRET", secret)
            vehicle = SimpleNamespace(vin=PAYLOAD["vin"], title=PAYLOAD["title"])
            await main._send_webhook(URL, vehicle, PAYLOAD["state"], PAYLOAD["changes"])
        else:
            monkeypatch.setattr(server, "WEBHOOK_URL", URL)
            monkeypatch.setattr(server, "WEBHOOK_SECRET", secret)
            await server._send_webhook(PAYLOAD)
        session.post.assert_called_once()
        assert session.post.call_args.args[0] == URL
        return session.post.call_args.kwargs

    return session.post, send


def assert_no_private_output(capsys, caplog):
    captured = capsys.readouterr()
    output = captured.out + captured.err + caplog.text
    for private in ("hooks.example.invalid", "private-route", "private-query", SECRET):
        assert private not in output


@pytest.mark.asyncio
@pytest.mark.parametrize("secret", [SECRET, ""], ids=["signed", "unsigned"])
async def test_signature_covers_exact_wire_bytes(webhook, secret, capsys, caplog):
    post, send = webhook
    post.return_value.__aenter__.return_value.status = 204
    kwargs = await send(secret)
    body = kwargs["data"]
    assert isinstance(body, bytes)
    assert json.loads(body) == PAYLOAD
    headers = kwargs["headers"]
    assert headers["Content-Type"] == "application/json"
    if secret:
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        assert headers["X-Audi-Signature"] == f"sha256={expected}"
    else:
        assert "X-Audi-Signature" not in headers
    assert_no_private_output(capsys, caplog)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [307, 308])
async def test_redirect_cannot_forward_webhook(webhook, status, capsys, caplog):
    post, send = webhook
    response = post.return_value.__aenter__.return_value
    response.status = status
    response.headers = {"Location": "https://other.example.invalid/"}
    kwargs = await send()
    assert kwargs.get("allow_redirects") is False
    assert_no_private_output(capsys, caplog)


@pytest.mark.asyncio
async def test_transport_error_does_not_disclose_destination_or_secret(webhook, capsys, caplog):
    post, send = webhook
    post.return_value.__aenter__.side_effect = aiohttp.ClientError(f"{URL}: {SECRET}")
    await send()
    assert_no_private_output(capsys, caplog)
