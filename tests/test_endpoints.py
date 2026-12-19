"""Tests for audi_connect.endpoints — URL building and home-region cache."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from audi_connect.api import AudiAPI
from audi_connect.endpoints import AudiEndpoints, cariad_url


def test_cariad_url_eu_country_uses_emea_region():
    url = cariad_url("DE", "/login/v1/idk/openid-configuration")
    assert url.startswith("https://emea.bff.cariad.digital/")


def test_cariad_url_us_country_uses_na_region():
    url = cariad_url("US", "/login/v1/idk/openid-configuration")
    assert url.startswith("https://na.bff.cariad.digital/")


def test_cariad_url_for_vin_uppercases_vin():
    api = AsyncMock()
    ep = AudiEndpoints(api, country="DE", api_level=1)
    url = ep.cariad_url_for_vin("wautest1234567890", "selectivestatus")
    assert "/vehicles/WAUTEST1234567890/" in url
    assert url.endswith("/selectivestatus")


@pytest.mark.asyncio
async def test_home_region_eu_api1_returns_static_without_api_call():
    api = AsyncMock()
    ep = AudiEndpoints(api, country="DE", api_level=1)
    home = await ep.home_region("WAUTEST")
    assert home == "https://mal-3a.prd.eu.dp.vwg-connect.com"
    # Static path must not hit the network.
    api.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_home_region_caches_per_vin():
    # Force the legacy path so _fill calls api.get; verify second call is cached.
    api = MagicMock(spec=AudiAPI)
    api.get.return_value = {
        "homeRegion": {"baseUri": {"content": "https://mal-3a.prd.eu.dp.vwg-connect.com/api"}}
    }
    ep = AudiEndpoints(api, country="US", api_level=0)  # legacy path triggers _fill

    await ep.home_region("WAUTEST")
    await ep.home_region("WAUTEST")  # second call must hit cache, not the API
    assert api.get.await_count == 1
    api.use_token.assert_called_once()


REGION = {"homeRegion": {"baseUri": {"content": "https://mal-test.example.invalid/api"}}}


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [True, False])
async def test_shared_discovery_never_publishes_pending_defaults(cancel):
    started, release = asyncio.Event(), asyncio.Event()

    async def lookup(url):
        started.set()
        await release.wait()
        return REGION

    api = MagicMock(spec=AudiAPI)
    api.get.side_effect = lookup
    ep = AudiEndpoints(api, "US")
    first = asyncio.create_task(ep.home_region("car"))
    await asyncio.wait_for(started.wait(), 2)
    second = asyncio.create_task(ep.home_region_setter("CAR"))
    await asyncio.sleep(0)
    if cancel:
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
    release.set()
    assert await second == "https://mal-test.example.invalid"
    if not cancel:
        assert await first == "https://fal-test.example.invalid"
    assert await ep.home_region("car") == "https://fal-test.example.invalid"
    api.get.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [TimeoutError(), None, {"homeRegion": None}])
async def test_fallback_is_not_cached(failure):
    api = MagicMock(spec=AudiAPI)
    api.get.side_effect = [failure, REGION]
    ep = AudiEndpoints(api, "DE", api_level=0)
    assert await ep.home_region("car") == "https://msg.volkswagen.de"
    assert await ep.home_region_setter("car") == "https://mal-test.example.invalid"
    assert await ep.home_region("car") == "https://fal-test.example.invalid"
    assert api.get.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("suffix", ["", "/api/", "/api"])
async def test_default_region_variants_are_cached(suffix):
    base = "https://mal-1a.prd.ece.vwg-connect.com"
    api = MagicMock(spec=AudiAPI)
    api.get.return_value = {"homeRegion": {"baseUri": {"content": base + suffix}}}
    ep = AudiEndpoints(api, "US")
    assert await ep.home_region("car") == "https://msg.volkswagen.de"
    assert await ep.home_region_setter("car") == base
    api.get.assert_awaited_once()
