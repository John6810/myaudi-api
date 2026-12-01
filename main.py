#!/usr/bin/env python3
"""
Audi Connect - Standalone connection script
Based on https://github.com/audiconnect/audi_connect_ha/
"""

import asyncio
import argparse
import getpass
import logging
import sys
import os
import webbrowser

from dotenv import load_dotenv

from audi_connect.connection import create_session, connect_and_get_vehicles
from audi_connect.watcher import check_vehicles
from audi_connect.exceptions import (
    AudiConnectError,
    AuthenticationError,
    DeviceGrantRejectedError,
    SpinRequiredError,
    CountryNotSupportedError,
    RequestTimeoutError,
)
from audi_connect.logging_utils import redact
from audi_connect.auth0 import uses_auth0

load_dotenv()

# Default VIN from .env (avoids --vin on every call for single-vehicle users)
DEFAULT_VIN = os.getenv("AUDI_DEFAULT_VIN")

# Audi's private APIs have endpoint-specific limits.
# Enforcing a 15 min minimum for watch mode to avoid account lockout.
MIN_WATCH_INTERVAL = 15 * 60


def _format_error(e: Exception) -> str:
    """Convert exceptions to user-friendly messages."""
    if isinstance(e, DeviceGrantRejectedError):
        return (
            f"Authentication unavailable: {redact(str(e))}\n"
            "The old device grant is retired. Run 'python main.py login' for "
            "the EU/Canada browser Auth0 flow. Keep existing token files until "
            "the replacement session is saved. See docs/oauth-flow.md."
        )
    if isinstance(e, AuthenticationError):
        return f"Authentication failed: {redact(str(e))}"
    if isinstance(e, SpinRequiredError):
        return "This action requires an S-PIN. Set AUDI_SPIN in your .env file."
    if isinstance(e, CountryNotSupportedError):
        return f"Country not supported: {e}"
    if isinstance(e, RequestTimeoutError):
        return "Request timed out. Check your internet connection and try again."
    if isinstance(e, AudiConnectError):
        return f"Audi Connect error: {e}"
    return f"Unexpected error: {e}"


def _resolve_vin(args) -> str | None:
    """Return the VIN to use: explicit --vin > env AUDI_DEFAULT_VIN > None."""
    return args.vin or DEFAULT_VIN


def _print_device_verification(info: dict) -> None:
    """Show the one-time device-code approval prompt (EU regions)."""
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


async def for_each_vehicle(args, callback):
    """Helper: connect, filter by VIN, and call callback for each vehicle."""
    async with create_session() as session:
        auth, vehicles = await connect_and_get_vehicles(
            session, args.username, args.password, args.country, args.spin, args.api_level,
            on_verification=_print_device_verification,
        )
        target_vin = _resolve_vin(args)
        for vehicle in vehicles:
            if target_vin and vehicle.vin.upper() != target_vin.upper():
                continue
            await callback(vehicle, args)


async def cmd_status(args):
    """Display vehicle status (full or brief)."""
    async def _show_status(vehicle, args):
        await vehicle.update()

        if args.brief:
            brief = vehicle.get_brief()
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

        dashboard = vehicle.get_dashboard()
        max_key_len = max(len(k) for k in dashboard) if dashboard else 0

        for key, value in dashboard.items():
            if key in ("vehicle", "vin"):
                continue
            label = key.replace("_", " ").title()
            print(f"  {label:<{max_key_len + 5}} {value}")
        print()

    await for_each_vehicle(args, _show_status)


async def cmd_login(args):
    """Explicit interactive Auth0 setup; the API server never starts this itself."""
    from audi_connect.api import AudiAPI
    from audi_connect.auth import AudiAuth
    from audi_connect.browser_login import browser_login

    def show_url(url):
        print('Sign in to myAudi in this computer’s browser. Do not paste the callback URL in chat.', flush=True)
        print(url, flush=True)
        if not args.no_browser:
            webbrowser.open(url)

    async with create_session() as session:
        auth = AudiAuth(AudiAPI(session), args.country, spin=args.spin, api_level=args.api_level)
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


async def cmd_position(args):
    """Display vehicle position."""
    async def _show_position(vehicle, args):
        await vehicle.update()
        pos = vehicle.position

        print(f"Vehicle: {vehicle.title} ({vehicle.vin})")
        if pos and pos.get("latitude"):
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


async def cmd_lock(args):
    """Lock the vehicle."""
    async def _lock(vehicle, args):
        print(f"Locking {vehicle.title} ({vehicle.vin})...")
        await vehicle.lock()
        print("Lock command sent!")
        if args.confirm:
            print("Waiting for confirmation...")
            await asyncio.sleep(5)
            await vehicle.update()
            status = vehicle.doors_trunk_status
            print(f"Vehicle status: {status}")

    await for_each_vehicle(args, _lock)


async def cmd_unlock(args):
    """Unlock the vehicle."""
    async def _unlock(vehicle, args):
        print(f"Unlocking {vehicle.title} ({vehicle.vin})...")
        await vehicle.unlock()
        print("Unlock command sent!")
        if args.confirm:
            print("Waiting for confirmation...")
            await asyncio.sleep(5)
            await vehicle.update()
            status = vehicle.doors_trunk_status
            print(f"Vehicle status: {status}")

    await for_each_vehicle(args, _unlock)


async def cmd_climate_start(args):
    """Start climate control."""
    async def _start(vehicle, args):
        temp = args.temp or 21.0
        print(f"Starting climate control ({temp}°C) for {vehicle.title}...")
        await vehicle.start_climatisation(temp_c=temp)
        print("Climate control command sent!")

    await for_each_vehicle(args, _start)


async def cmd_climate_stop(args):
    """Stop climate control."""
    async def _stop(vehicle, args):
        print(f"Stopping climate control for {vehicle.title}...")
        await vehicle.stop_climatisation()
        print("Climate stop command sent!")

    await for_each_vehicle(args, _stop)


async def cmd_heater_start(args):
    """Start auxiliary heater."""
    async def _start(vehicle, args):
        duration = args.duration or 30
        print(f"Starting heater ({duration} min) for {vehicle.title}...")
        await vehicle.start_preheater(duration=duration)
        print("Heater command sent!")

    await for_each_vehicle(args, _start)


async def cmd_heater_stop(args):
    """Stop auxiliary heater."""
    async def _stop(vehicle, args):
        print(f"Stopping heater for {vehicle.title}...")
        await vehicle.stop_preheater()
        print("Heater stop command sent!")

    await for_each_vehicle(args, _stop)


async def cmd_watch(args):
    """Watch vehicle status and print changes."""
    interval = args.interval
    if interval < MIN_WATCH_INTERVAL:
        print(
            f"Warning: interval {interval}s is below the {MIN_WATCH_INTERVAL}s minimum "
            f"(local upstream protection). Clamped to {MIN_WATCH_INTERVAL}s to avoid "
            f"account lockout.\n"
        )
        interval = MIN_WATCH_INTERVAL
    webhook_url = os.getenv("AUDI_WEBHOOK_URL")
    print(f"Watching vehicle status every {interval}s (Ctrl+C to stop)\n")

    prev_states: dict[str, dict] = {}

    async def _on_initial(vehicle, state):
        from datetime import datetime
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] {vehicle.title} — Initial state:")
        for key, val in state.items():
            if key not in ("vehicle", "maps"):
                print(f"  {key}: {val}")

    async def _on_change(vehicle, changes, state):
        from datetime import datetime
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] {vehicle.title} — Changes detected:")
        for key, diff in changes.items():
            print(f"  {key}: {diff['old']} -> {diff['new']}")
        if webhook_url:
            await _send_webhook(webhook_url, vehicle, state, changes)

    async def _on_error(vehicle, exc):
        print(f"[!] Update failed for {vehicle.vin}: {exc}")

    async with create_session() as session:
        auth, vehicles = await connect_and_get_vehicles(
            session, args.username, args.password, args.country, args.spin, args.api_level
        )
        target_vin = _resolve_vin(args)

        while True:
            await check_vehicles(
                vehicles, prev_states,
                on_change=_on_change,
                on_initial=_on_initial,
                on_error=_on_error,
                target_vin=target_vin,
            )
            await asyncio.sleep(interval)


async def _send_webhook(url: str, vehicle, state: dict, changes: dict) -> None:
    """POST state changes to a webhook URL.

    Signs with HMAC-SHA256 over the raw body when AUDI_WEBHOOK_SECRET is set.
    """
    import aiohttp
    import hashlib
    import hmac
    import json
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
        async with aiohttp.ClientSession() as session:
            async with session.post(
                url, data=body, headers=headers,
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status < 300:
                    print(f"  [webhook] Sent to {url} (HTTP {resp.status})")
                else:
                    print(f"  [webhook] Failed: HTTP {resp.status}")
    except Exception as e:
        print(f"  [webhook] Error: {e}")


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
    username = input("myAudi email: ").strip()
    password = getpass.getpass("myAudi password: ").strip()
    country = input("Country code [DE]: ").strip().upper() or "DE"
    spin = getpass.getpass("S-PIN (for lock/unlock, leave empty to skip): ").strip()
    api_level = input("API level (0=legacy, 1=new CARIAD) [1]: ").strip() or "1"
    default_vin = input("Default VIN (leave empty to skip): ").strip()
    webhook_url = input("Webhook URL for notifications (leave empty to skip): ").strip()

    lines = [
        f"AUDI_USERNAME={username}",
        f"AUDI_PASSWORD={password}",
        f"AUDI_COUNTRY={country}",
    ]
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
    print("Test your connection with: python main.py status --brief")


def main():
    parser = argparse.ArgumentParser(
        description="Audi Connect - Control your Audi vehicle",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py setup                      # Interactive setup
  python main.py login --read-once           # EU/Canada browser login + one status read
  python main.py status --brief             # Quick status (locked, position, range)
  python main.py status                     # Full vehicle status
  python main.py position --open-maps       # Show position and open in browser
  python main.py lock --confirm             # Lock and wait for confirmation
  python main.py climate-start --temp 22
  python main.py watch --interval 900       # Monitor changes every 15 min (Audi rate limit min)

Environment variables (or .env file):
  AUDI_USERNAME      myAudi account email
  AUDI_PASSWORD      Password
  AUDI_COUNTRY       Country code (DE, FR, US, etc.)
  AUDI_SPIN          S-PIN (for lock/unlock)
  AUDI_API_LEVEL     API level (0=legacy, 1=new)
  AUDI_DEFAULT_VIN   Default VIN (skip --vin for single-vehicle)
  AUDI_TOKEN_FILE    Token file path (default: ~/.audi_connect_tokens.json)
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

    log_level = logging.DEBUG if args.verbose else logging.WARNING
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

    if args.command != "login" and not uses_auth0(args.country) and (not args.username or not args.password):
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
            print(f"\n{_format_error(e)}")
            if args.verbose and args.command != "login":
                import traceback
                traceback.print_exc()
            sys.exit(1)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
