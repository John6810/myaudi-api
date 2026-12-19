"""Exercise token rotation through the real HTTP client with simulated responses."""

import asyncio
from copy import deepcopy
from unittest.mock import AsyncMock

import aiohttp
import pytest
import pytest_asyncio
from aioresponses import aioresponses

from audi_connect.api import AudiAPI
from audi_connect.exceptions import RefreshTokenRejected, TokenRefreshError
from audi_connect.oauth import AudiOAuth

pytestmark = pytest.mark.usefixtures("mock_response_writer")


URLS = (
    "https://mbb.example.com/mobile/oauth2/v1/token",
    "https://idk.example.com/token",
    "https://azs.example.com/token",
)


@pytest_asyncio.fixture
async def refresh(monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    async with aiohttp.ClientSession() as session:
        oauth = AudiOAuth(AudiAPI(session), "DE")
        monkeypatch.setattr(oauth, "_calculate_x_qmauth", lambda: "mock")
        args = {
            "mbb_oauth_token": {"refresh_token": "old-mbb", "expires_in": 3600},
            "bearer_token": {"refresh_token": "old-idk"},
            "client_id": "mock",
            "token_endpoint": URLS[1],
            "authorization_server_base_url": "https://azs.example.com",
            "mbb_oauth_base_url": "https://mbb.example.com",
            "xclient_id": "mock",
        }
        with aioresponses() as http:
            yield oauth, http, args


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", range(3), ids=["MBB", "IDK", "AZS"])
@pytest.mark.parametrize("failure", [
    400, 401, 429, 503, "timeout", "malformed", "missing", "denied", "unexpected",
])
async def test_failure_does_not_install_partial_rotation(refresh, stage, failure):
    oauth, http, args = refresh
    original = deepcopy(args)
    for url in URLS[:stage]:
        http.post(url, payload={"access_token": "new", "refresh_token": "rotated"})
    url = URLS[stage]
    if isinstance(failure, int):
        http.post(url, status=failure, payload={"error": "invalid_grant", "error_description": "private"})
    elif failure == "timeout":
        http.post(url, exception=TimeoutError())
        http.post(url, status=400, payload={"error": "invalid_grant"})
    elif failure == "malformed":
        http.post(url, body="private")
    elif failure == "missing":
        http.post(url, payload={"access_token": ""})
    elif failure == "denied":
        http.post(url, status=401, payload={"error": "invalid_client"})
    else:
        http.post(url, payload=[])

    with pytest.raises(TokenRefreshError) as raised:
        await oauth.refresh_tokens(**args)
    assert isinstance(raised.value, RefreshTokenRejected) == (stage < 2 and failure in (400, 401))
    assert "private" not in str(raised.value)
    assert args == original
    assert sum(map(len, http.requests.values())) == stage + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("rotate", [True, False])
async def test_success_preserves_or_rotates_refresh_tokens_without_mutation(refresh, rotate):
    oauth, http, args = refresh
    original = deepcopy(args)
    for url, name in zip(URLS, ("mbb", "idk", "azs")):
        payload = {"access_token": name}
        if rotate and name != "azs":
            payload["refresh_token"] = f"new-{name}"
        http.post(url, payload=payload)

    result = await oauth.refresh_tokens(**args)
    assert args == original
    assert result["mbb_oauth_token"]["refresh_token"] == ("new-mbb" if rotate else "old-mbb")
    assert result["bearer_token"]["refresh_token"] == ("new-idk" if rotate else "old-idk")
    assert result["vw_token"]["access_token"] == "mbb"
    assert result["audi_token"]["access_token"] == "azs"
