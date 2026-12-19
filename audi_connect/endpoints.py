"""URL building and home-region resolution shared by client, actions, and OAuth.

Encapsulates the two pieces of cross-module knowledge that previously caused
client and actions to reach into each other's private methods:
  - CARIAD URL composition (region by country)
  - Legacy MBB home-region discovery (per-VIN, cached)
"""

import asyncio
from urllib.parse import urlsplit

from .api import AudiAPI


def cariad_url(country: str, path_and_query: str, **kwargs: object) -> str:
    """Build a CARIAD API URL for the given country region.

    Stateless. Used during OAuth (before any per-vehicle context exists).
    """
    region = "emea" if country.upper() != "US" else "na"
    base_url = f"https://{region}.bff.cariad.digital"
    return base_url.rstrip("/") + "/" + path_and_query.format(**kwargs).lstrip("/")


class AudiEndpoints:
    """Resolves Audi/CARIAD URLs and per-VIN home regions.

    Owns the home-region cache so client and actions share the same lookups.
    The VW token used for home-region discovery is set after login (and
    refreshed via :meth:`set_vw_token`).
    """

    def __init__(self, api: AudiAPI, country: str, api_level: int = 1):
        self._api = api
        self._country = (country or "DE").upper()
        self._api_level = api_level
        self._vw_token: dict | None = None
        self._regions: dict[str, tuple[str, str]] = {}
        self._pending: dict[str, asyncio.Task[tuple[str, str]]] = {}
        self._readers: dict[str, int] = {}

    def set_vw_token(self, token: dict | None) -> None:
        self._vw_token = token

    # --- URL builders (stateless) ---

    def cariad_url(self, path_and_query: str, **kwargs: object) -> str:
        return cariad_url(self._country, path_and_query, **kwargs)

    def cariad_url_for_vin(self, vin: str, path_and_query: str, **kwargs: object) -> str:
        base = self.cariad_url("/vehicle/v1/vehicles/{vin}", vin=vin.upper())
        return base.rstrip("/") + "/" + path_and_query.format(**kwargs).lstrip("/")

    # --- Home region (cached, one upstream call per VIN) ---

    async def home_region(self, vin: str) -> str:
        return (await self._resolve(vin.upper()))[0]

    async def home_region_setter(self, vin: str) -> str:
        return (await self._resolve(vin.upper()))[1]

    async def _resolve(self, vin: str) -> tuple[str, str]:
        if self._country != "US" and self._api_level == 1:
            base = "https://mal-3a.prd.eu.dp.vwg-connect.com"
            return base, base
        if vin in self._regions:
            return self._regions[vin]
        if vin not in self._pending:
            self._pending[vin] = asyncio.create_task(self._discover(vin))
        task = self._pending[vin]
        self._readers[vin] = self._readers.get(vin, 0) + 1
        try:
            # One cancelled reader must not interrupt another reader or action.
            return await asyncio.shield(task)
        finally:
            self._readers[vin] -= 1
            if not self._readers[vin]:
                del self._readers[vin]
                del self._pending[vin]
                # Never leave a discovery using a session after its last owner exits.
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def _discover(self, vin: str) -> tuple[str, str]:
        default = "https://mal-1a.prd.ece.vwg-connect.com"
        fallback = ("https://msg.volkswagen.de", default)
        try:
            self._api.use_token(self._vw_token)
            res = await self._api.get(f"{default}/api/cs/vds/v1/vehicles/{vin}/homeRegion")
            uri = res["homeRegion"]["baseUri"]["content"]
            parsed = urlsplit(uri)
            if parsed.scheme != "https" or not parsed.hostname or parsed.path.rstrip("/") not in ("", "/api"):
                return fallback
            setter = f"https://{parsed.netloc}"
            pair = fallback if setter == default else (setter.replace("mal-", "fal-", 1), setter)
            self._regions[vin] = pair
            return pair
        except Exception:
            # A transient fallback is shared only by this batch of callers.
            return fallback
