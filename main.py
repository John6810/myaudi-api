#!/usr/bin/env python3
"""
Audi Connect - Standalone connection script
Based on https://github.com/audiconnect/audi_connect_ha/
"""

import argparse
import asyncio
import getpass
import logging
import os
import sys
import webbrowser
from datetime import UTC, datetime

from aiohttp import ClientError
from dotenv import load_dotenv

from audi_connect.actions import validate_climate_precision
from audi_connect.auth0 import uses_auth0
from audi_connect.connection import connect_and_get_vehicles, create_session
from audi_connect.exceptions import (
    AudiConnectError,
    AssertionRejected,
    AuthenticationError,
    CountryNotSupportedError,
    DeviceGrantRefused,
    RefreshTokenRejected,
    RequestTimeoutError,
    SpinRequiredError,
    TemperaturePrecisionError,
    TokenRefreshError,
    VehicleListUnavailable,
    VehicleNotFoundError,
)
from audi_connect.utils import has_coordinates
from audi_connect.watcher import check_vehicles

load_dotenv()

# Default VIN from .env (avoids --vin on every call for single-vehicle users)
DEFAULT_VIN = os.getenv("AUDI_DEFAULT_VIN")

# Audi's API has aggressive rate limits (~6 req/hour).
# Enforcing a 15 min minimum for watch mode to avoid account lockout.
MIN_WATCH_INTERVAL = 15 * 60


def _format_error(e: Exception, *, include_details: bool = True, country: str | None = None) -> str:
    """Convert exceptions to messages; CLI output must omit upstream details."""
    if isinstance(e, (DeviceGrantRefused, AssertionRejected)):
        message = (
            "Device authorization refused (unauthorized_client)."
            if isinstance(e, DeviceGrantRefused)
            else "Legacy token exchange refused (invalid assertion headers)."
        )
        message += " This does not indicate a wrong password. Do not retry the legacy flow."
        if country and len(country) == 2 and country.isascii() and country.isalpha() and uses_auth0(country):
            message += (
                f" For a new Auth0 session, use 'python main.py -c {country.upper()} login'"
                " in a private terminal on the browser host. This contacts Audi."
            )
        return message
    if isinstance(e, AuthenticationError):
        return "Authentication failed. Check your AUDI_USERNAME and AUDI_PASSWORD."
    if isinstance(e, SpinRequiredError):
        return "This action requires an S-PIN. Set AUDI_SPIN in your .env file."
    if isinstance(e, CountryNotSupportedError):
        return "Country not supported. Check AUDI_COUNTRY."
    if isinstance(e, RequestTimeoutError):
        return "Request timed out. Check the vehicle state before repeating an action."
    if isinstance(e, VehicleNotFoundError):
        return "Select exactly one matching vehicle with --vin or AUDI_DEFAULT_VIN."
    if isinstance(e, TemperaturePrecisionError):
        return str(e)
    if isinstance(e, AudiConnectError):
        if include_details:
            return f"Audi Connect error: {e}"
        return "Audi Connect error. Check the vehicle state before repeating an action."
    return "Unexpected error. The operation could not be verified."


def _resolve_vin(args) -> str | None:
    """Return the VIN to use: explicit --vin > env AUDI_DEFAULT_VIN > None."""
    return args.vin or DEFAULT_VIN


def _print_device_verification(info: dict) -> None:
    """Show the one-time device-code approval prompt (EU regions)."""
    if not sys.stdout.isatty():
        print("Device approval required. Use the CLI in a secure terminal.", file=sys.stderr)
        return
    url = info.get("verification_uri_complete") or info.get("verification_uri")
    print("\n" + "=" * 60)
    print("  One-time approval required (myAudi device login)")
    print("=" * 60)
    print("  1. Open this URL in a browser and sign in to your Audi account:")
    print(f"\n     {info.get('verification_uri') or url}\n")
    if info.get("user_code"):
        print(f"  2. When prompted, enter this code: {info['user_code']}")
    if info.get("verification_uri_complete"):
        print(f"\n  (Or open this link — code pre-filled: {info['verification_uri_complete']})")
    print("\n  Waiting for approval... (the refresh token is saved after, so")
    print("  you won't need to do this again).\n")


async def for_each_vehicle(args, callback, *, single=False):
    """Resolve the entire selection before dispatching a physical command."""
    async with create_session() as session:
        _, vehicles = await connect_and_get_vehicles(
            session, args.username, args.password, args.country, args.spin, args.api_level,
            on_verification=_print_device_verification,
            auth0_only=getattr(args, "auth0_only", False),
        )
        target_vin = _resolve_vin(args)
        selected = [
            vehicle for vehicle in vehicles
            if not target_vin or vehicle.vin.upper() == target_vin.upper()
        ]
        if single:
            if args.vin == "" or not selected:
                raise VehicleNotFoundError("No matching vehicle. Check --vin or AUDI_DEFAULT_VIN.")
            if len(selected) != 1:
                raise VehicleNotFoundError("Select exactly one vehicle with --vin or AUDI_DEFAULT_VIN.")
        for vehicle in selected:
            await callback(vehicle, args)


async def cmd_login(args):
    """Explicit interactive Auth0 setup; the API server never starts this itself."""
    from audi_connect.api import AudiAPI
    from audi_connect.auth import AudiAuth
    from audi_connect.browser_login import browser_login

    def show_url(url):
        if args.no_browser or not webbrowser.open(url):
            print("Open this private URL locally. Never share it or the callback.", flush=True)
            print(url, flush=True)

    if not sys.stdout.isatty():
        raise AuthenticationError("Use an interactive terminal for browser login.")
    async with create_session() as session:
        auth = AudiAuth(AudiAPI(session), args.country.upper(), spin=args.spin, api_level=args.api_level)
        vehicles = await browser_login(auth, show_url, bind_host=args.bind_loopback)
        print(f'Browser login complete; credentials saved. Vehicles: {len(vehicles)}.', flush=True)
        if args.read_once:
            selected = [v for v in vehicles if not _resolve_vin(args) or v['vin'].upper() == _resolve_vin(args).upper()]
            if len(selected) != 1:
                raise AuthenticationError('Select exactly one vehicle with --vin for the one-shot read.')
            data = await auth.get_stored_vehicle_data(selected[0]['vin'])
            # Only known section names; no VIN, GPS, bearer or raw server body.
            sections = [key for key in ('access', 'charging', 'measurements', 'climatisation')
                        if isinstance(data, dict) and isinstance(data.get(key), dict)
                        and any(isinstance(block, dict) and isinstance(block.get('value'), dict)
                                and block['value'] for block in data[key].values())]
            if not sections:
                raise AudiConnectError('Status response contained no usable vehicle sections.')
            print('Read-only status received: ' + ', '.join(sections), flush=True)
            from audi_connect.utils import get_attr
            soc = get_attr(data, 'charging.batteryStatus.value.currentSOC_pct')
            if isinstance(soc, (int, float)) and not isinstance(soc, bool) and 0 <= soc <= 100:
                print(f'Battery: {soc}%.', flush=True)


async def cmd_status(args):
    """Display vehicle status (full or brief)."""
    async def _show_status(vehicle, args):
        await vehicle.update(trips=not args.brief)

        if args.brief:
            brief = vehicle.get_brief(strict=True)
            print(f"  {brief.get('vehicle', vehicle.vin)}")
            print(f"  Locked:   {brief.get('locked', '?')}")
            print(f"  Position: {brief.get('position', '?')}")
            if "range" in brief:
                print(f"  Range:    {brief['range']}")
            if "battery" in brief:
                print(f"  Battery:  {brief['battery']}")
            if "fuel" in brief:
                print(f"  Fuel:     {brief['fuel']}")
            print()
            return

        print(f"{'=' * 60}")
        print(f"  {vehicle.title or 'Vehicle'} - {vehicle.model}")
        print(f"  VIN: {vehicle.vin}")
        print(f"{'=' * 60}\n")

        dashboard = vehicle.get_dashboard(strict=True)
        max_key_len = max(len(k) for k in dashboard) if dashboard else 0

        for key, value in dashboard.items():
            if key in ("vehicle", "vin"):
                continue
            label = key.replace("_", " ").title()
            print(f"  {label:<{max_key_len + 5}} {value}")
        print()

    await for_each_vehicle(args, _show_status)


async def cmd_position(args):
    """Display vehicle position."""
    async def _show_position(vehicle, args):
        await vehicle.update(status=False, trips=False)
        pos = vehicle.position

        print(f"Vehicle: {vehicle.title} ({vehicle.vin})")
        if has_coordinates(pos):
            lat, lon = pos["latitude"], pos["longitude"]
            print(f"Position: {lat}, {lon}")
            maps_url = f"https://www.google.com/maps?q={lat},{lon}"
            print(f"Google Maps: {maps_url}")
            if args.open_maps:
                webbrowser.open(maps_url)
                print("(Opened in browser)")
        elif vehicle.is_moving:
            print("Vehicle is moving")
        else:
            print("Position not available")
        print()

    await for_each_vehicle(args, _show_position)


async def _access_command(args, action):
    async def send(vehicle, args):
        print(f"{action.capitalize()}ing vehicle...")
        previous = vehicle.action_observation(action)[0] if args.confirm else None
        sent_at = datetime.now(UTC)
        if action == "lock":
            await vehicle.lock()
        else:
            await vehicle.unlock()
        print(f"{action.capitalize()} command sent!")
        if args.confirm:
            print("Waiting for confirmation...")
            await asyncio.sleep(5)
            await vehicle.update(position=False, trips=False)
            status = vehicle.confirmation_status(action, sent_at, previous, datetime.now(UTC))
            print(f"Confirmation: {status}")
            if status != "sent_unconfirmed":
                print(f"Vehicle status: {vehicle.doors_trunk_status}")

    await for_each_vehicle(args, send, single=True)


async def cmd_lock(args):
    """Lock the vehicle."""
    await _access_command(args, "lock")


async def cmd_unlock(args):
    """Unlock the vehicle."""
    await _access_command(args, "unlock")


async def cmd_climate_start(args):
    """Start climate control."""
    validate_climate_precision(args.temp, args.api_level)

    async def _start(vehicle, args):
        temp = args.temp or 21.0
        print(f"Starting climate control ({temp}°C)...")
        await vehicle.start_climatisation(temp_c=temp)
        print("Climate control command sent!")

    await for_each_vehicle(args, _start, single=True)


async def cmd_climate_stop(args):
    """Stop climate control."""
    async def _stop(vehicle, args):
        print("Stopping climate control...")
        await vehicle.stop_climatisation()
        print("Climate stop command sent!")

    await for_each_vehicle(args, _stop, single=True)


async def cmd_heater_start(args):
    """Start auxiliary heater."""
    async def _start(vehicle, args):
        duration = args.duration or 30
        print(f"Starting heater ({duration} min)...")
        await vehicle.start_preheater(duration=duration)
        print("Heater command sent!")

    await for_each_vehicle(args, _start, single=True)


async def cmd_heater_stop(args):
    """Stop auxiliary heater."""
    async def _stop(vehicle, args):
        print("Stopping heater...")
        await vehicle.stop_preheater()
        print("Heater stop command sent!")

    await for_each_vehicle(args, _stop, single=True)


async def _watch_cycle(session, args, auth, vehicles, prev_states, **callbacks):
    """Refresh before reading telemetry; never diff an unauthenticated cycle."""
    async def connect(*, use_cache=True):
        return await connect_and_get_vehicles(
            session, args.username, args.password, args.country, args.spin, args.api_level,
            on_verification=_print_device_verification, use_cache=use_cache,
            auth0_only=getattr(args, "auth0_only", False),
        )

    try:
        if auth is None:
            # Even the first connection may have restored an older session.
            auth, vehicles = await connect()
        try:
            ready = await auth.refresh_for_watch()
        except RefreshTokenRejected:
            if getattr(args, "auth0_only", False):
                raise AuthenticationError("Browser sign-in required") from None
            # The issuer explicitly rejected the grant and AudiAuth cleared it.
            ready = False
        if not ready:
            auth = None  # If reconnection fails, never reuse the rejected session.
            auth, vehicles = await connect(use_cache=False)
    # A rejected login must reach the CLI instead of asking for approval again.
    except (TokenRefreshError, RequestTimeoutError, VehicleListUnavailable, ClientError, OSError):
        print("[!] Authentication unavailable. Skipping this update.")
        return auth, vehicles

    await check_vehicles(vehicles, prev_states, target_vin=_resolve_vin(args), **callbacks)
    return auth, vehicles


async def cmd_watch(args):
    """Watch vehicle status and print changes."""
    interval = args.interval
    if interval < MIN_WATCH_INTERVAL:
        print(
            f"Warning: interval {interval}s is below the {MIN_WATCH_INTERVAL}s minimum "
            f"(Audi rate limits ~6 req/hour). Clamped to {MIN_WATCH_INTERVAL}s to avoid "
            f"account lockout.\n"
        )
        interval = MIN_WATCH_INTERVAL
    webhook_url = os.getenv("AUDI_WEBHOOK_URL")
    print(f"Watching vehicle status every {interval}s (Ctrl+C to stop)\n")

    prev_states: dict[str, dict] = {}

    async def _on_initial(vehicle, state):
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] Initial vehicle state received.")

    async def _on_change(vehicle, changes, state):
        ts = datetime.now().strftime("%H:%M:%S")
        fields = [key for key in ("locked", "position", "range", "battery", "fuel") if key in changes]
        print(f"[{ts}] Changes detected: {', '.join(fields) or 'vehicle state'}")
        if webhook_url:
            await _send_webhook(webhook_url, vehicle, state, changes)

    async def _on_error(vehicle, exc):
        print("[!] Vehicle update failed.")

    async with create_session() as session:
        auth, vehicles = None, []
        while True:
            auth, vehicles = await _watch_cycle(
                session, args, auth, vehicles, prev_states,
                on_change=_on_change,
                on_initial=_on_initial,
                on_error=_on_error,
            )
            await asyncio.sleep(interval)


async def _send_webhook(url: str, vehicle, state: dict, changes: dict) -> None:
    """POST state changes to a webhook URL.

    Signs with HMAC-SHA256 over the raw body when AUDI_WEBHOOK_SECRET is set.
    """
    import hashlib
    import hmac
    import json

    import aiohttp
    payload = {
        "event": "state_change",
        "vin": vehicle.vin,
        "title": vehicle.title,
        "changes": changes,
        "state": state,
    }
    body = json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    secret = os.getenv("AUDI_WEBHOOK_SECRET", "")
    if secret:
        sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        headers["X-Audi-Signature"] = f"sha256={sig}"
    try:
        async with aiohttp.ClientSession() as session, session.post(
            url, data=body, headers=headers, allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status < 300:
                print(f"  [webhook] Sent (HTTP {resp.status})")
            else:
                print(f"  [webhook] Failed: HTTP {resp.status}")
    except Exception:
        print("  [webhook] Delivery failed.")


def cmd_setup(args):
    """Interactive setup — create .env file with credentials."""
    env_path = os.path.join(os.path.dirname(__file__), ".env")

    if os.path.exists(env_path):
        print(f".env file already exists at {env_path}")
        resp = input("Overwrite? [y/N] ").strip().lower()
        if resp != "y":
            print("Aborted.")
            return

    print("\n--- Audi Connect Setup ---\n")
    country = input("Country code [DE]: ").strip().upper() or "DE"
    if len(country) != 2 or not country.isascii() or not country.isalpha():
        raise SystemExit("Expected a two-letter country code.")
    browser = uses_auth0(country) and input(
        "Use browser sign-in (Auth0) instead of legacy credentials? [Y/n] "
    ).strip().lower() not in {"n", "no"}
    lines = [f"AUDI_COUNTRY={country}"]
    if browser:
        lines.append("AUDI_AUTH0_ONLY=1")
    else:
        username = input("myAudi email: ").strip()
        password = getpass.getpass("myAudi password: ").strip()
        lines.extend([f"AUDI_USERNAME={username}", f"AUDI_PASSWORD={password}"])
    spin = getpass.getpass("S-PIN (for lock/unlock, leave empty to skip): ").strip()
    api_level = "1"
    if not browser:
        api_level = input("API level (0=legacy, 1=new CARIAD) [1]: ").strip() or "1"
    default_vin = input("Default VIN (leave empty to skip): ").strip()
    webhook_url = input("Webhook URL for notifications (leave empty to skip): ").strip()

    if spin:
        lines.append(f"AUDI_SPIN={spin}")
    lines.append(f"AUDI_API_LEVEL={api_level}")
    if default_vin:
        lines.append(f"AUDI_DEFAULT_VIN={default_vin}")
    if webhook_url:
        lines.append(f"AUDI_WEBHOOK_URL={webhook_url}")

    with open(env_path, "w") as f:
        f.write("\n".join(lines) + "\n")

    print(f"\n.env saved to {env_path}")
    if browser:
        print(f"For a new session only: python main.py -c {country} login")
        print("This contacts Audi. Use a private terminal on the browser host. Never share the callback.")
    else:
        print("Test your connection with: python main.py status --brief")


def main():
    parser = argparse.ArgumentParser(
        description="Audi Connect - Control your Audi vehicle",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py setup                      # Interactive setup
  python main.py -c BE login                # Local browser sign-in
  python main.py status --brief             # Quick status (locked, position, range)
  python main.py status                     # Full vehicle status
  python main.py position --open-maps       # Show position and open in browser
  python main.py lock --confirm             # Lock and wait for confirmation
  python main.py climate-start --temp 22
  python main.py watch --interval 900       # Monitor changes every 15 min (Audi rate limit min)

Environment variables (or .env file):
  AUDI_AUTH0_ONLY    Require a saved Auth0 session (1)
  AUDI_USERNAME      Legacy myAudi account email
  AUDI_PASSWORD      Legacy password
  AUDI_COUNTRY       Country code (DE, FR, US, etc.)
  AUDI_SPIN          S-PIN (for lock/unlock)
  AUDI_API_LEVEL     API level (0=legacy, 1=new)
  AUDI_DEFAULT_VIN   Default VIN (skip --vin for single-vehicle)
  AUDI_WEBHOOK_URL   Webhook URL for watch mode notifications
""",
    )

    parser.add_argument("-u", "--username", default=os.getenv("AUDI_USERNAME"), help="myAudi account email")
    parser.add_argument("-p", "--password", default=os.getenv("AUDI_PASSWORD"), help="Password")
    parser.add_argument("-c", "--country", default=os.getenv("AUDI_COUNTRY", "DE"), help="Country code (default: DE)")
    parser.add_argument("--spin", default=os.getenv("AUDI_SPIN"), help="S-PIN for lock/unlock")
    parser.add_argument("--api-level", type=int, default=int(os.getenv("AUDI_API_LEVEL", "1")), choices=[0, 1], help="API level (0=legacy, 1=new CARIAD)")
    parser.add_argument("--vin", help="Specific VIN (if multiple vehicles)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Debug mode")

    # Shared parent so -v works both before and after the subcommand
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("-v", "--verbose", action="store_true", help="Debug mode")

    subparsers = parser.add_subparsers(dest="command", help="Command to execute")

    # Setup
    subparsers.add_parser("setup", parents=[shared], help="Interactive setup — create .env file")

    login_parser = subparsers.add_parser("login", parents=[shared], help="EU/Canada browser sign-in on localhost:8080")
    login_parser.add_argument("--no-browser", action="store_true", help="Print the login link without opening the default browser")
    login_parser.add_argument("--read-once", action="store_true", help="Read vehicle status once after login (no commands)")
    login_parser.add_argument("--bind-loopback", choices=["localhost", "127.0.0.1", "::1"], default="localhost",
                              help="Callback listener address; redirect remains localhost:8080")

    # Status
    status_parser = subparsers.add_parser("status", parents=[shared], help="Show vehicle status")
    status_parser.add_argument("--brief", action="store_true", help="Show only essentials (locked, position, range)")

    # Position
    position_parser = subparsers.add_parser("position", parents=[shared], help="Show vehicle position")
    position_parser.add_argument("--open-maps", action="store_true", help="Open Google Maps in browser")

    # Lock / Unlock
    lock_parser = subparsers.add_parser("lock", parents=[shared], help="Lock the vehicle (requires S-PIN)")
    lock_parser.add_argument("--confirm", action="store_true", help="Wait and confirm action")
    unlock_parser = subparsers.add_parser("unlock", parents=[shared], help="Unlock the vehicle (requires S-PIN)")
    unlock_parser.add_argument("--confirm", action="store_true", help="Wait and confirm action")

    # Climate
    climate_start = subparsers.add_parser("climate-start", parents=[shared], help="Start climate control")
    climate_start.add_argument("--temp", type=float, default=21.0, help="Temperature in °C (default: 21)")
    subparsers.add_parser("climate-stop", parents=[shared], help="Stop climate control")

    # Heater
    heater_start = subparsers.add_parser("heater-start", parents=[shared], help="Start auxiliary heater")
    heater_start.add_argument("--duration", type=int, default=30, help="Duration in minutes (default: 30)")
    subparsers.add_parser("heater-stop", parents=[shared], help="Stop auxiliary heater")

    # Watch
    watch_parser = subparsers.add_parser("watch", parents=[shared], help="Monitor vehicle and report changes")
    watch_parser.add_argument("--interval", type=int, default=900, help="Poll interval in seconds (default: 900, min: 900 — Audi rate limits)")

    args = parser.parse_args()

    log_level = logging.DEBUG if args.verbose and args.command != "login" else logging.WARNING
    logging.basicConfig(level=log_level, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    from audi_connect.logging_utils import RedactingFilter
    for _h in logging.getLogger().handlers:
        _h.addFilter(RedactingFilter())

    # Belt-and-suspenders: pin aiohttp loggers to WARNING regardless of root level,
    # in case aiohttp adds verbose client logging in future versions or someone
    # enables DEBUG on the root logger.
    for _name in ("aiohttp.client", "aiohttp.internal", "aiohttp.web", "aiohttp.access"):
        logging.getLogger(_name).setLevel(logging.WARNING)

    if not args.command:
        parser.print_help()
        sys.exit(1)

    # Setup doesn't need credentials
    if args.command == "setup":
        cmd_setup(args)
        return

    missing_credentials = not args.username or not args.password
    args.auth0_only = os.getenv("AUDI_AUTH0_ONLY") == "1" or (missing_credentials and uses_auth0(args.country))
    if args.command != "login" and missing_credentials and not args.auth0_only:
        print("Error: Username and password are required.")
        print("Run 'python main.py setup' to create a .env file, or use --username/--password.")
        sys.exit(1)

    commands = {
        "login": cmd_login,
        "status": cmd_status,
        "position": cmd_position,
        "lock": cmd_lock,
        "unlock": cmd_unlock,
        "climate-start": cmd_climate_start,
        "climate-stop": cmd_climate_stop,
        "heater-start": cmd_heater_start,
        "heater-stop": cmd_heater_stop,
        "watch": cmd_watch,
    }

    cmd_func = commands.get(args.command)
    if cmd_func:
        try:
            asyncio.run(cmd_func(args))
        except KeyboardInterrupt:
            print("\nStopped.")
        except Exception as e:
            if args.command == "login":
                print("Browser sign-in or inventory check failed. Use a private terminal and check localhost:8080. No automatic retry.")
            elif args.auth0_only and isinstance(e, (AuthenticationError, RefreshTokenRejected)):
                print("Auth0 session or vehicle inventory unavailable. Check the session before using 'python main.py login'.")
            else:
                print(f"\n{_format_error(e, include_details=False, country=args.country)}")
            sys.exit(1)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
