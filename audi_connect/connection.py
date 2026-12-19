"""Shared connection helpers for creating sessions and connecting to Audi Connect."""

import ssl

import aiohttp
import certifi

from .api import AudiAPI
from .auth import AudiAuth
from .vehicle import AudiVehicle


def create_session() -> aiohttp.ClientSession:
    """Create an aiohttp session with proper SSL using certifi CA bundle."""
    ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    connector = aiohttp.TCPConnector(ssl=ssl_ctx)
    return aiohttp.ClientSession(connector=connector)


async def connect_and_get_vehicles(
    session: aiohttp.ClientSession,
    username: str,
    password: str,
    country: str = "DE",
    spin: str | None = None,
    api_level: int = 1,
    on_verification=None,
    *,
    quiet: bool = False,
    use_cache: bool = True,
    auth0_only: bool = False,
) -> tuple[AudiAuth, list[AudiVehicle]]:
    """Authenticate to Audi Connect and return (auth, vehicles).

    `on_verification` is forwarded to the device-code flow (EU regions) to render
    the one-time approval prompt; ignored for the password flow.
    Set ``use_cache=False`` to replace an unrefreshable session without
    deleting its persisted state before the new login succeeds.
    """
    api = AudiAPI(session)
    auth = AudiAuth(api, country=country, spin=spin, api_level=api_level)

    if not quiet:
        print("Connecting to Audi Connect...")
    vehicle_list = await auth.login(
        username, password, on_verification=on_verification, use_cache=use_cache,
        auth0_only=auth0_only,
    )
    if not quiet:
        print("Connected!\n")
        print(f"{len(vehicle_list)} vehicle(s) found\n")

    vehicles = [AudiVehicle(auth, v_info) for v_info in vehicle_list]
    return auth, vehicles
