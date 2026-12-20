#!/usr/bin/env python3
"""
Audi Connect API — Internal REST microservice.

Exposes vehicle status, position, and remote actions
for an Audi Connect account through an internal HTTP API.

Endpoints:
  GET  /health              Health check
  GET  /vehicles            List vehicles
  GET  /status              Full vehicle status
  GET  /position            Vehicle GPS position
  GET  /last-parked         Last known parking position
  POST /{vin}/lock          Lock vehicle (requires S-PIN)
  POST /{vin}/unlock        Unlock vehicle (requires S-PIN)
  POST /{vin}/climate/start Start climate control
  POST /{vin}/climate/stop  Stop climate control
  POST /{vin}/heater/start  Start auxiliary heater
  POST /{vin}/heater/stop   Stop auxiliary heater

Requires: pip install fastapi uvicorn aiohttp beautifulsoup4 certifi tenacity
"""

# ---------------------------------------------------------------------------
# SINGLE-REPLICA INVARIANT — DO NOT scale this Deployment beyond replicas: 1.
#
# This service holds in-process state that is NOT safe to run concurrently:
#   * AudiClient (module-global) — caches OAuth tokens, vehicle data, and a
#     ~4h response cache. Two replicas would each hit Audi independently and
#     rapidly exceed the ~6 req/hour upstream rate limit, locking the account.
#   * slowapi Limiter — default in-memory backend; per-replica counters break
#     the documented 30/min-read, 5/min-write quotas.
#   * _background_watcher — one polling loop per replica = 2x the budget.
#   * TokenStore — writes ~/.audi_connect_tokens.json inside the container's
#     filesystem; two replicas would race on the same path on shared volumes
#     and diverge on ephemeral ones.
#
# If you ever need HA, you must first: move the cache + rate limiter to Redis,
# move tokens to a shared store (Secret/CRD/Redis), and gate the watcher
# behind leader election. None of that is implemented here. Keep replicas: 1.
# ---------------------------------------------------------------------------

import asyncio
import contextvars
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import ssl
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from time import monotonic
from zoneinfo import ZoneInfo

import aiohttp
import certifi
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from prometheus_client import Counter, Gauge, Histogram
from prometheus_fastapi_instrumentator import Instrumentator
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address
from starlette.middleware.base import BaseHTTPMiddleware

from audi_connect.actions import validate_climate_precision
from audi_connect.api import AudiAPI
from audi_connect.auth import AudiAuth
from audi_connect.connection import create_session
from audi_connect.startup_probe import ProbeAPI, reserve_probe
from audi_connect.exceptions import (
    AudiConnectError,
    CommandResponseError,
    RefreshTokenRejected,
    RequestTimeoutError,
    SpinRequiredError,
    TemperaturePrecisionError,
)
from audi_connect.utils import has_coordinates
from audi_connect.vehicle import AudiVehicle
from audi_connect.watcher import check_vehicles

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
AUDI_USERNAME = os.getenv("AUDI_USERNAME", "")
AUDI_PASSWORD = os.getenv("AUDI_PASSWORD", "")
AUTH0_ONLY = os.getenv("AUDI_AUTH0_ONLY", "0") == "1"
STARTUP_PROBE_ONLY = os.getenv("AUDI_STARTUP_PROBE_ONLY", "0")
AUDI_COUNTRY = os.getenv("AUDI_COUNTRY", "DE")
AUDI_SPIN = os.getenv("AUDI_SPIN")
AUDI_API_LEVEL = int(os.getenv("AUDI_API_LEVEL", "1"))

# API key required on all endpoints except /health.
# When unset, protected endpoints fail-closed with 503 to avoid an open API.
AUDI_API_KEY = os.getenv("AUDI_API_KEY", "")

TZ = ZoneInfo(os.getenv("TZ", "Europe/Paris"))

# Re-authenticate every 45 minutes (tokens expire after ~1h)
TOKEN_REFRESH_INTERVAL = 45 * 60
AUTH_FAILURE_COOLDOWN = 15 * 60

# Cache vehicle data to avoid hammering Audi's API (default: 4 hours)
DATA_CACHE_TTL = int(os.getenv("AUDI_CACHE_TTL", "14400"))

# Webhook URL for state change notifications (optional)
WEBHOOK_URL = os.getenv("AUDI_WEBHOOK_URL")

# Optional HMAC-SHA256 signing secret for outgoing webhooks. When set, every
# webhook POST carries an X-Audi-Signature: sha256=<hex> header computed over
# the raw request body. The receiver must verify on the raw body.
WEBHOOK_SECRET = os.getenv("AUDI_WEBHOOK_SECRET", "")

# Watch interval for background polling (default: 0 = disabled)
# Audi's API has aggressive rate limits (~6 req/hour). Enforcing a 15 min minimum
# to avoid account lockout. Set to 0 to disable background polling entirely.
MIN_WATCH_INTERVAL = 15 * 60
_raw_watch_interval = int(os.getenv("AUDI_WATCH_INTERVAL", "0"))
if _raw_watch_interval > 0 and _raw_watch_interval < MIN_WATCH_INTERVAL:
    WATCH_INTERVAL = MIN_WATCH_INTERVAL
else:
    WATCH_INTERVAL = _raw_watch_interval

# Goodnight check: local hour at which to verify the vehicle is locked and plugged.
# 0 = disabled. 1-23 = local hour (TZ-aware). Webhook fires only when at least
# one alert is raised; no notification on "all good".
GOODNIGHT_HOUR = int(os.getenv("AUDI_GOODNIGHT_HOUR", "0"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [rid=%(request_id)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# Request-ID propagation: contextvar set by middleware, read by filter at log-emit
# time. Defined and installed BEFORE any log call so the format string's
# %(request_id)s always resolves (otherwise the watch-interval warning below
# would crash with KeyError before the middleware ever runs).
request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")


class RequestIdFilter(logging.Filter):
    """Stamp record.request_id from the contextvar so the format string can render it."""

    def filter(self, record: logging.LogRecord) -> bool:
        rid = request_id_ctx.get()
        record.request_id = rid if re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", rid) and len(rid) != 17 else "-"
        return True


for _h in logging.getLogger().handlers:
    _h.addFilter(RequestIdFilter())

from audi_connect.logging_utils import RedactingFilter

logging.getLogger("uvicorn.access").addFilter(RedactingFilter())
logging.getLogger("uvicorn.error").addFilter(RedactingFilter())
for _h in logging.getLogger().handlers:
    _h.addFilter(RedactingFilter())

# Belt-and-suspenders: pin aiohttp loggers to WARNING regardless of root level,
# in case aiohttp adds verbose client logging in future versions or someone
# enables DEBUG on the root logger.
for _name in ("aiohttp.client", "aiohttp.internal", "aiohttp.web", "aiohttp.access"):
    logging.getLogger(_name).setLevel(logging.WARNING)

log = logging.getLogger("audi-api")

if _raw_watch_interval > 0 and _raw_watch_interval < MIN_WATCH_INTERVAL:
    log.warning(
        "AUDI_WATCH_INTERVAL=%ds is below the %ds minimum (Audi rate limits ~6 req/hour). "
        "Clamped to %ds to avoid account lockout.",
        _raw_watch_interval, MIN_WATCH_INTERVAL, WATCH_INTERVAL,
    )


# ---------------------------------------------------------------------------
# Prometheus metrics (business-level — HTTP metrics added by Instrumentator)
# ---------------------------------------------------------------------------
audi_upstream_requests_total = Counter(
    "audi_upstream_requests_total",
    "AudiAPI HTTP attempts, including transport retries but not local refusals.",
)
audi_upstream_responses_total = Counter(
    "audi_upstream_responses_total",
    "AudiAPI HTTP responses grouped by selected status codes.",
    ["status"],
)
_response_counters = {
    status: audi_upstream_responses_total.labels(status=str(status))
    for status in (401, 403, 429)
}
_other_responses = audi_upstream_responses_total.labels(status="other")
_last_denial = Gauge(
    "audi_upstream_last_denial_timestamp_seconds",
    "Unix time of the last selected HTTP denial since process start, or zero.",
    ["status"],
)
_denial_times = {code: _last_denial.labels(status=str(code)) for code in _response_counters}


def _observe_http(status: int | None) -> None:
    if status is None:
        audi_upstream_requests_total.inc()
    else:
        _response_counters.get(status, _other_responses).inc()
        if status in _denial_times:
            _denial_times[status].set_to_current_time()


audi_auth_refresh_total = Counter(
    "audi_auth_refresh_total",
    "Audi Connect login or token-refresh attempts. result is one "
    "of: success | failure (full login), refresh_success | "
    "refresh_failure (incremental token refresh).",
    ["result"],
)
for _result in ("success", "failure", "refresh_success", "refresh_failure"):
    audi_auth_refresh_total.labels(result=_result)

audi_cache_operation_total = Counter(
    "audi_cache_operation_total",
    "Vehicle data cache events.",
    ["operation"],
)
audi_action_total = Counter(
    "audi_action_total",
    "Remote vehicle actions issued to Audi Connect.",
    ["action", "result"],
)
audi_backend_request_duration_seconds = Histogram(
    "audi_backend_request_duration_seconds",
    "Latency of upstream Audi/CARIAD calls as seen by this service.",
    ["endpoint"],
    buckets=(0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 30.0, 60.0),
)


# ---------------------------------------------------------------------------
# Audi Connect Client (cached auth, fully async)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _Read:
    updated: float | None
    next_read: float
    unavailable: bool = False


@dataclass(frozen=True)
class _CacheEntry:
    status: _Read | None = None
    position: _Read | None = None
    trips: _Read | None = None


class AudiClient:
    """Async API client for Audi Connect with cached authentication."""

    def __init__(self):
        self._session: aiohttp.ClientSession | None = None
        self._auth: AudiAuth | None = None
        self.vehicles: list[AudiVehicle] = []
        self.authenticated = False
        self._auth_time = 0.0  # Monotonic origin of the current token set.
        self._auth_retry_after = 0.0
        self._auth_lock = asyncio.Lock()
        self._cache: dict[AudiVehicle, _CacheEntry] = {}
        self._update_lock = asyncio.Lock()
        self.latest_actions: dict[tuple[str, str], object] = {}
        self.action_locks: dict[tuple[str, str], asyncio.Lock] = {}

    @staticmethod
    def _auth0_refresh_interval(expiry: float) -> float:
        return min(TOKEN_REFRESH_INTERVAL, max(1, expiry - min(300, expiry / 2)))

    def auth0_remaining(self, *, refresh: bool) -> float:
        """Read the service session clock only; never restore or renew at scrape time."""
        auth = self._auth
        if not AUTH0_ONLY or not self.authenticated or auth is None:
            return float("nan")
        expiry = (auth.audi_token or {}).get("expires_in")
        if not isinstance(expiry, (int, float)) or not 0 < expiry < float("inf"):
            return float("nan")
        interval = self._auth0_refresh_interval(expiry) if refresh else expiry
        return max(0.0, interval - (monotonic() - self._auth_time))

    @property
    def upstream_backoff(self) -> float:
        auth = self._auth
        return auth.retry_after if auth is not None else 0.0

    def _needs_refresh(self) -> bool:
        if not self.authenticated:
            return True
        interval = TOKEN_REFRESH_INTERVAL
        if AUTH0_ONLY and self._auth is not None:
            expiry = self._auth.audi_token["expires_in"]
            interval = self._auth0_refresh_interval(expiry)
        return (monotonic() - self._auth_time) >= interval

    @property
    def auth_cooling_down(self) -> bool:
        return monotonic() < self._auth_retry_after

    async def ensure_auth(self) -> bool:
        """Login if needed (expired or missing). Thread-safe via lock.

        Tries an incremental token refresh first (3 upstream calls vs ~10
        for a full login); reauthenticate only for a rejected or missing grant.
        """
        if not self._needs_refresh():
            return True
        async with self._auth_lock:
            if not self._needs_refresh():
                return True
            # Recheck inside the lock so queued requests share the same failure.
            if self.auth_cooling_down:
                return False
            if self._auth is not None and self.authenticated:
                elapsed = int(monotonic() - self._auth_time)
                try:
                    # force=True: our refresh interval (45min) is shorter than
                    # the MBB expiry the freshness gate keys on (1h). Without
                    # force, the gate declined every 45min call, the timestamp
                    # was reset anyway, and elapsed never reached the gate's
                    # threshold — tokens silently died at the 1h mark and every
                    # Audi call 401'd until a pod restart. Seen in prod.
                    if await self._auth.refresh_tokens(elapsed, force=True):
                        self._auth_time = monotonic()
                        log.info("Tokens refreshed (no full re-login)")
                        audi_auth_refresh_total.labels(result="refresh_success").inc()
                        return True
                    # False — no usable auth context (e.g. missing refresh
                    # token): fall through to full login.
                except RefreshTokenRejected:
                    audi_auth_refresh_total.labels(result="refresh_failure").inc()
                    if AUTH0_ONLY:
                        self._auth_retry_after = float("inf")
                        self.authenticated = False
                        return False
                    log.warning("Refresh grant rejected; starting a new session")
                except Exception as exc:
                    self._auth_retry_after = float("inf") if AUTH0_ONLY else monotonic() + AUTH_FAILURE_COOLDOWN
                    log.warning("Refresh unavailable: %s", type(exc).__name__)
                    audi_auth_refresh_total.labels(result="refresh_failure").inc()
                    return False
            if await self.login():
                return True
            self._auth_retry_after = float("inf") if AUTH0_ONLY else monotonic() + AUTH_FAILURE_COOLDOWN
            return False

    async def login(self) -> bool:
        """Full authentication flow."""
        log.info("Connecting to Audi Connect...")
        t0 = time.time()
        try:
            if self._session is None:
                ssl_ctx = ssl.create_default_context(cafile=certifi.where())
                connector = aiohttp.TCPConnector(ssl=ssl_ctx)
                self._session = aiohttp.ClientSession(connector=connector)

            api = AudiAPI(self._session)
            api.observe_http = _observe_http
            self._auth = AudiAuth(api, country=AUDI_COUNTRY, spin=AUDI_SPIN, api_level=AUDI_API_LEVEL)

            def _on_verification(_info: dict) -> None:
                # The prompt is a credential, never a server diagnostic.
                log.warning(
                    "myAudi device approval required. Use the CLI in a secure terminal "
                    "to initialize the persistent session before starting the server."
                )

            vehicle_list = await self._auth.login(
                AUDI_USERNAME, AUDI_PASSWORD, on_verification=_on_verification,
                refresh_after=TOKEN_REFRESH_INTERVAL,
                **({"auth0_only": True} if AUTH0_ONLY else {}),
            )
            self.vehicles = [AudiVehicle(self._auth, v) for v in vehicle_list]
            self._cache.clear()

            # A successful inventory lookup can reuse tokens issued well before startup.
            self._auth_time = monotonic() - self._auth.token_age_seconds
            self.authenticated = True
            log.info("Authenticated — %d vehicle(s)", len(self.vehicles))
            audi_auth_refresh_total.labels(result="success").inc()
            audi_backend_request_duration_seconds.labels(endpoint="login").observe(time.time() - t0)
            return True

        except Exception as e:
            log.error("Authentication failed: %s", type(e).__name__)
            self.authenticated = False
            audi_auth_refresh_total.labels(result="failure").inc()
            return False

    @property
    def cache_age(self) -> int | None:
        """Age of the oldest successful status, or unknown for an incomplete fleet."""
        times = []
        for vehicle in self.vehicles:
            entry = self._cache.get(vehicle)
            if not entry or not entry.status or entry.status.updated is None:
                return None
            times.append(entry.status.updated)
        return int(monotonic() - min(times)) if times else None

    async def update_vehicles(
        self, force: bool = False, *, vehicles: list[AudiVehicle] | None = None,
        position_only: bool = False, brief: bool = False,
    ) -> set[AudiVehicle]:
        """Coalesce concurrent reads independently for each requested domain."""
        targets = self.vehicles if vehicles is None else vehicles
        domains = ("position",) if position_only else ("status", "position")
        if not position_only and not brief:
            domains += ("trips",)
        before = {v: self._cache.get(v, _CacheEntry()) for v in targets}

        def due(vehicle, entry, domain):
            read = getattr(entry, domain)
            return read is None or (
                read is getattr(before[vehicle], domain) and (force or monotonic() >= read.next_read)
            )

        def missing():
            failed = set()
            for vehicle in targets:
                entry = self._cache.get(vehicle)
                if not entry or any(
                    (read := getattr(entry, key)) is None or read.unavailable for key in domains
                ):
                    failed.add(vehicle)
            return failed

        if not any(due(v, entry, key) for v, entry in before.items() for key in domains):
            unavailable = missing()
            audi_cache_operation_total.labels(operation="backoff" if unavailable else "hit").inc()
            return unavailable
        async with self._update_lock:
            started = monotonic()
            fetched = False
            for vehicle in targets:
                if vehicle not in self.vehicles:
                    continue
                entry = self._cache.get(vehicle, _CacheEntry())
                needed = {key for key in domains if due(vehicle, entry, key)}
                if not needed:
                    continue
                fetched = True
                # Only domains being mutated become unavailable during a refresh.
                pending = replace(entry, **dict.fromkeys(needed))
                self._cache[vehicle] = pending
                try:
                    await vehicle.update(status="status" in needed, position="position" in needed,
                                         trips="trips" in needed)
                except Exception as exc:
                    log.error("Vehicle update failed: %s", type(exc).__name__)
                    if self._cache.get(vehicle) is pending:
                        outage = _Read(None, monotonic() + MIN_WATCH_INTERVAL, unavailable=True)
                        self._cache[vehicle] = replace(entry, **dict.fromkeys(needed, outage))
                    continue
                if self._cache.get(vehicle) is not pending:
                    continue
                now = monotonic()
                fresh = _Read(now, now + DATA_CACHE_TTL)
                failed = _Read(None, now + MIN_WATCH_INTERVAL)
                status = fresh if vehicle.status_available else replace(failed, unavailable=True)
                position = fresh if vehicle.position is not None or vehicle.is_moving else failed
                trips = failed if vehicle.trip_read_failed else fresh
                self._cache[vehicle] = _CacheEntry(
                    status if "status" in needed else entry.status,
                    position if "position" in needed else entry.position,
                    trips if "trips" in needed else entry.trips,
                )
            unavailable = missing()
            operation = "miss" if fetched else "backoff" if unavailable else "hit"
            audi_cache_operation_total.labels(operation=operation).inc()
            if fetched:
                audi_backend_request_duration_seconds.labels(endpoint="update").observe(monotonic() - started)
            return unavailable

    def invalidate_cache(self, vehicle: AudiVehicle | None = None) -> None:
        """Discard the affected data and prevent in-flight reads from restoring it."""
        audi_cache_operation_total.labels(operation="invalidate").inc()
        for target in self.vehicles:
            if vehicle is None or target.vin.upper() == vehicle.vin.upper():
                self._cache[target] = _CacheEntry()

    def get_vehicle(self, vin: str) -> AudiVehicle | None:
        """Find a vehicle by VIN (case-insensitive)."""
        for v in self.vehicles:
            if v.vin.upper() == vin.upper():
                return v
        return None

    async def close(self) -> None:
        """Drop all state tied to the outgoing HTTP session."""
        session, self._session = self._session, None
        self._auth_retry_after = 0.0
        self.authenticated = False
        self._auth = None
        self.vehicles.clear()
        self._cache.clear()
        self.latest_actions.clear()
        self.action_locks.clear()
        if session is not None:
            await session.close()


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
client = AudiClient()

Gauge(
    "audi_upstream_backoff_seconds",
    "Remaining HTTP 429 backoff on the active service transport.",
).set_function(lambda: client.upstream_backoff)
Gauge(
    "audi_auth0_refresh_due_seconds",
    "Seconds until Auth0 refresh is due on demand, or NaN if unknown.",
).set_function(lambda: client.auth0_remaining(refresh=True))
Gauge(
    "audi_auth0_access_expires_seconds",
    "Seconds until Auth0 access token expiry, or NaN if unknown.",
).set_function(lambda: client.auth0_remaining(refresh=False))
Gauge(
    "audi_auth_blocked",
    "One when automatic service authentication is indefinitely suspended.",
).set_function(lambda: float(client._auth_retry_after == float("inf")))


# Date (local TZ) on which the last goodnight check fired. Used to ensure
# a single fire per day across multiple watcher cycles. None = never fired.
_last_goodnight_date = None


async def _goodnight_check(vehicles, on_alert) -> None:
    """Inspect each vehicle and call on_alert(vehicle, alerts, checks) when at
    least one alert is raised.

    Alerts:
      - "unlocked" for explicit open or unlocked access
      - "lock_unknown" when access telemetry is insufficient
      - "unplugged" if vehicle.plug_state is not None and != "connected"

    For ICE vehicles (plug_state is None), the plug check is skipped silently
    and only the lock check applies.
    """
    for vehicle in vehicles:
        alerts = []
        checks = {}

        # Lock check — always applicable
        locked = vehicle.sensor_access[0]
        checks["locked"] = locked
        if locked is None:
            alerts.append("lock_unknown")
        elif not locked:
            alerts.append("unlocked")

        # Plug check — only when the vehicle reports a plug state at all
        plug_state = vehicle.plug_state
        if plug_state is not None:
            plugged = plug_state == "connected"
            checks["plugged"] = plugged
            if not plugged:
                alerts.append("unplugged")

        if alerts:
            await on_alert(vehicle, alerts, checks)


async def _send_webhook(payload: dict) -> None:
    """POST a JSON payload to the configured webhook URL.

    Signs the request with HMAC-SHA256 over the raw body when AUDI_WEBHOOK_SECRET
    is set; otherwise sends an unsigned request (backwards compatible default).
    """
    if not WEBHOOK_URL:
        return
    body = json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if WEBHOOK_SECRET:
        sig = hmac.new(WEBHOOK_SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
        headers["X-Audi-Signature"] = f"sha256={sig}"
    try:
        async with aiohttp.ClientSession() as session, session.post(
            WEBHOOK_URL, data=body, headers=headers, allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status >= 300:
                log.warning("Webhook returned HTTP %d", resp.status)
    except Exception as e:
        log.warning("Webhook failed: %s", type(e).__name__)


async def _poll_vehicles(prev_states, on_change):
    """Run one REST poll using the shared cache coordinator."""
    vehicles = client.vehicles
    failed = await client.update_vehicles(force=True, brief=True)
    fresh = [v for v in vehicles if v not in failed and v in client.vehicles]
    await check_vehicles(fresh, prev_states, on_change=on_change, refresh=False)
    return fresh


async def _background_watcher() -> None:
    """Background task that polls vehicle data and sends webhooks on state changes."""
    prev_states: dict[str, dict] = {}
    log.info("Background watcher started (interval: %ds, webhook: %s)", WATCH_INTERVAL, bool(WEBHOOK_URL))

    async def _on_change(vehicle, changes, state):
        log.info("State change: %s", sorted(changes))
        await _send_webhook({
            "event": "state_change",
            "vin": vehicle.vin,
            "title": vehicle.title,
            "changes": changes,
            "state": state,
            "timestamp": datetime.now(TZ).isoformat(),
        })

    async def _on_goodnight_alert(vehicle, alerts, checks):
        log.warning("Goodnight alert (%d items)", len(alerts))
        await _send_webhook({
            "event": "goodnight_check",
            "vin": vehicle.vin,
            "title": vehicle.title,
            "alerts": alerts,
            "checks": checks,
            "timestamp": datetime.now(TZ).isoformat(),
        })

    while True:
        await asyncio.sleep(WATCH_INTERVAL)
        try:
            if not await client.ensure_auth():
                continue
            fresh = await _poll_vehicles(prev_states, _on_change)

            # Goodnight check — fire once per day at the configured local hour.
            # The WATCH_INTERVAL (>=15min) is fine-grained enough that the
            # target hour window is always caught.
            if GOODNIGHT_HOUR > 0 and fresh:
                global _last_goodnight_date
                now = datetime.now(TZ)
                if now.hour == GOODNIGHT_HOUR and _last_goodnight_date != now.date():
                    _last_goodnight_date = now.date()
                    try:
                        await _goodnight_check(fresh, _on_goodnight_alert)
                    except Exception as e:
                        log.error("Goodnight check failed: %s", type(e).__name__)
        except Exception as e:
            log.error("Watcher error: %s", type(e).__name__)


async def _startup_probe() -> None:
    """Never expose the probe's credentials or inventory to the serving client."""
    if STARTUP_PROBE_ONLY != "1" or not AUTH0_ONLY or WATCH_INTERVAL != 0:
        log.error("Startup probe blocked: invalid configuration")
        return
    try:
        await asyncio.to_thread(reserve_probe)
    except FileExistsError:
        log.warning("Startup probe already consumed")
        return
    except Exception:
        log.error("Startup probe blocked: storage unavailable")
        return
    try:
        async with create_session() as session:
            api = ProbeAPI(session)
            api.observe_http = _observe_http
            auth = AudiAuth(api, country=AUDI_COUNTRY)
            await auth.login("", "", auth0_only=True, refresh_after=TOKEN_REFRESH_INTERVAL)
    except Exception as exc:
        log.error("Startup probe failed: %s", type(exc).__name__)
    else:
        log.info("Startup probe completed: Auth0 inventory accepted")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Log in on startup, start watcher if configured, close on shutdown.

    The initial login runs as a background task rather than blocking startup:
    for EU accounts the device-code flow can wait minutes for a one-time manual
    approval, and blocking here would freeze the
    ASGI app — `/health`/`/ready` must stay responsive so K8s probes don't kill
    the pod mid-approval. `/ready` reports 503 until `client.authenticated` flips.
    """
    workers = []
    try:
        if STARTUP_PROBE_ONLY != "0":
            workers.append(asyncio.create_task(_startup_probe()))
        elif not AUTH0_ONLY and (not AUDI_USERNAME or not AUDI_PASSWORD):
            log.error("AUDI_USERNAME and AUDI_PASSWORD env vars are required")
        else:
            # The auth lock keeps startup and watcher logins mutually exclusive.
            workers.append(asyncio.create_task(client.ensure_auth()))
        if STARTUP_PROBE_ONLY == "0" and WATCH_INTERVAL > 0:
            workers.append(asyncio.create_task(_background_watcher()))
        yield
    finally:
        for task in workers:
            task.cancel()
        try:
            # Join both workers even if one already failed or was cancelled.
            for result in await asyncio.gather(*workers, return_exceptions=True):
                if isinstance(result, Exception):
                    log.error("Background task failed: %s", type(result).__name__)
        finally:
            await client.close()


limiter = Limiter(key_func=get_remote_address)


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Attach an X-Request-ID to every request and propagate it via contextvar.

    Uses a client-provided X-Request-ID when present, otherwise generates a
    12-hex-char uuid. The same value is echoed back in the response header.
    """

    async def dispatch(self, request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        token = request_id_ctx.set(rid)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            request_id_ctx.reset(token)


app = FastAPI(
    title="Audi Connect API",
    description="Internal API for Audi Connect vehicle management",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(RequestIdMiddleware)
app.state.limiter = limiter

Instrumentator(
    should_group_status_codes=True,
    excluded_handlers=["/metrics", "/health", "/ready"],
).instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)


@app.exception_handler(RateLimitExceeded)
async def _rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"detail": "Rate limit exceeded. Try again later."},
    )


async def require_api_key(x_api_key: str = Header(default="", alias="X-API-Key")):
    """Authn guard: every protected endpoint requires X-API-Key matching AUDI_API_KEY.

    Fails closed (503) when AUDI_API_KEY is unset on the server, so a misconfigured
    deploy can't accidentally serve an open API.
    """
    if not AUDI_API_KEY:
        raise HTTPException(status_code=503, detail="API key not configured on server")
    if not secrets.compare_digest(x_api_key, AUDI_API_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")
    if STARTUP_PROBE_ONLY != "0":
        raise HTTPException(status_code=503, detail="Startup probe only")


async def _require_auth():
    if not await client.ensure_auth():
        raise HTTPException(status_code=503, detail="Cannot connect to Audi Connect")


def _get_vehicle_or_404(vin: str) -> AudiVehicle:
    vehicle = client.get_vehicle(vin)
    if not vehicle:
        raise HTTPException(status_code=404, detail="Vehicle not found")
    return vehicle


# --- Health ---
@app.get("/health")
@limiter.limit("60/minute")
async def health(request: Request):
    return {
        "status": "ok" if client.authenticated else "degraded",
        "authenticated": client.authenticated,
        "vehicles": [],  # Compatibility only; fleet details require GET /vehicles.
        "cache_ttl": DATA_CACHE_TTL,
        "cache_age": client.cache_age,
        "timestamp": datetime.now(TZ).isoformat(),
    }


# --- Readiness ---
@app.get("/ready")
async def ready(request: Request):
    """Passive probe. Allow demand-driven recovery once the cooldown expires."""
    if STARTUP_PROBE_ONLY != "0":
        raise HTTPException(status_code=503, detail="Startup probe only")
    if not client.authenticated:
        raise HTTPException(status_code=503, detail="Not authenticated to Audi Connect")
    if client.auth_cooling_down:
        raise HTTPException(status_code=503, detail="Authentication temporarily unavailable")
    return {"status": "ready"}


# --- Vehicles ---
@app.get("/vehicles", dependencies=[Depends(require_api_key)])
@limiter.limit("30/minute")
async def list_vehicles(request: Request):
    await _require_auth()
    return {
        "count": len(client.vehicles),
        "vehicles": [
            {"vin": v.vin, "model": v.model, "title": v.title, "model_year": v.model_year}
            for v in client.vehicles
        ],
    }


async def _read_vehicles(vin: str | None, *, position_only: bool = False, brief: bool = False):
    vehicles = [_get_vehicle_or_404(vin)] if vin else client.vehicles
    failed = await client.update_vehicles(vehicles=vehicles, position_only=position_only, brief=brief) or set()
    if failed and len(failed) == len(vehicles):
        raise HTTPException(status_code=503, detail="Vehicle data unavailable; retry later")
    partial = {"unavailable": [v.vin for v in vehicles if v in failed]} if failed else {}
    return [v for v in vehicles if v not in failed], partial


# --- Status ---
@app.get("/status", dependencies=[Depends(require_api_key)])
@limiter.limit("30/minute")
async def get_status(request: Request, vin: str | None = Query(None, description="Filter by VIN")):
    await _require_auth()
    vehicles, partial = await _read_vehicles(vin)

    return {
        **partial,
        "count": len(vehicles),
        "vehicles": [
            {"vin": v.vin, "model": v.model, "title": v.title, **v.get_dashboard()}
            for v in vehicles
        ],
    }


# --- Brief status ---
@app.get("/brief", dependencies=[Depends(require_api_key)])
@limiter.limit("30/minute")
async def get_brief(request: Request, vin: str | None = Query(None, description="Filter by VIN")):
    """Quick status: locked, position, range — the essentials."""
    await _require_auth()
    vehicles, partial = await _read_vehicles(vin, brief=True)

    return {
        **partial,
        "vehicles": [v.get_brief() for v in vehicles],
    }


# --- Position ---
@app.get("/position", dependencies=[Depends(require_api_key)])
@limiter.limit("30/minute")
async def get_position(request: Request, vin: str | None = Query(None, description="Filter by VIN")):
    await _require_auth()
    vehicles, partial = await _read_vehicles(vin, position_only=True)

    results = []
    for vehicle in vehicles:
        pos = vehicle.position
        data = {"vin": vehicle.vin, "title": vehicle.title, "is_moving": vehicle.is_moving}
        if has_coordinates(pos):
            data["latitude"] = pos["latitude"]
            data["longitude"] = pos["longitude"]
            data["google_maps"] = f"https://www.google.com/maps?q={pos['latitude']},{pos['longitude']}"
        results.append(data)

    return {"vehicles": results, **partial}


# --- Last parked ---
@app.get("/last-parked", dependencies=[Depends(require_api_key)])
@limiter.limit("30/minute")
async def get_last_parked(
    request: Request,
    vin: str | None = Query(None, description="Filter by VIN. If omitted, the first vehicle is used."),
):
    """Last known parking position for a vehicle, with Google Maps link.

    Reads from the 4h-cached vehicle state — no live Audi API call
    in the cache window. Returns 404 if no parking position is
    currently available (vehicle moving, fetch failed, or first
    startup before watcher cycle completed).
    """
    await _require_auth()
    if vin:
        vehicle = _get_vehicle_or_404(vin)
    else:
        if not client.vehicles:
            raise HTTPException(status_code=404, detail="No vehicles available")
        vehicle = client.vehicles[0]

    await _read_vehicles(vehicle.vin, position_only=True)
    pos = vehicle.position
    if not has_coordinates(pos):
        raise HTTPException(
            status_code=404,
            detail="No parking position available (vehicle may be moving or fetch failed)",
        )

    lat = pos["latitude"]
    lon = pos["longitude"]
    return {
        "vin": vehicle.vin,
        "parked_at": pos.get("timestamp"),
        "latitude": lat,
        "longitude": lon,
        "google_maps": f"https://www.google.com/maps?q={lat},{lon}",
    }


_ACTION_FAILURE_DETAIL = "Command outcome uncertain. Check vehicle state before repeating the command."


# --- Lock / Unlock ---
@app.post("/{vin}/lock", dependencies=[Depends(require_api_key)])
@limiter.limit("5/minute")
async def lock_vehicle(request: Request, vin: str, confirm: bool = Query(False, description="Wait and confirm action status")):
    await _require_auth()
    vehicle = _get_vehicle_or_404(vin)
    try:
        return await _track_action("lock", vehicle, vehicle.lock, confirm)
    except SpinRequiredError:
        raise HTTPException(status_code=400, detail="S-PIN not configured")
    except (AudiConnectError, aiohttp.ClientError, OSError):
        raise HTTPException(status_code=500, detail=_ACTION_FAILURE_DETAIL) from None


@app.post("/{vin}/unlock", dependencies=[Depends(require_api_key)])
@limiter.limit("5/minute")
async def unlock_vehicle(request: Request, vin: str, confirm: bool = Query(False, description="Wait and confirm action status")):
    await _require_auth()
    vehicle = _get_vehicle_or_404(vin)
    try:
        return await _track_action("unlock", vehicle, vehicle.unlock, confirm)
    except SpinRequiredError:
        raise HTTPException(status_code=400, detail="S-PIN not configured")
    except (AudiConnectError, aiohttp.ClientError, OSError):
        raise HTTPException(status_code=500, detail=_ACTION_FAILURE_DETAIL) from None


# --- Climate ---
@app.post("/{vin}/climate/start", dependencies=[Depends(require_api_key)])
@limiter.limit("5/minute")
async def start_climate(request: Request, vin: str, temp: float = Query(21.0, ge=16, le=30, description="Temperature in C"), confirm: bool = Query(False)):
    try:
        validate_climate_precision(temp, AUDI_API_LEVEL)
    except TemperaturePrecisionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await _require_auth()
    vehicle = _get_vehicle_or_404(vin)
    try:
        return await _track_action("climate_start", vehicle, lambda: vehicle.start_climatisation(temp_c=temp), confirm, temperature=temp)
    except (AudiConnectError, aiohttp.ClientError, OSError):
        raise HTTPException(status_code=500, detail=_ACTION_FAILURE_DETAIL) from None


@app.post("/{vin}/climate/stop", dependencies=[Depends(require_api_key)])
@limiter.limit("5/minute")
async def stop_climate(request: Request, vin: str, confirm: bool = Query(False)):
    await _require_auth()
    vehicle = _get_vehicle_or_404(vin)
    try:
        return await _track_action("climate_stop", vehicle, vehicle.stop_climatisation, confirm)
    except (AudiConnectError, aiohttp.ClientError, OSError):
        raise HTTPException(status_code=500, detail=_ACTION_FAILURE_DETAIL) from None


# --- Heater ---
@app.post("/{vin}/heater/start", dependencies=[Depends(require_api_key)])
@limiter.limit("5/minute")
async def start_heater(request: Request, vin: str, duration: int = Query(30, ge=10, le=60, description="Duration in minutes"), confirm: bool = Query(False)):
    await _require_auth()
    vehicle = _get_vehicle_or_404(vin)
    try:
        return await _track_action("heater_start", vehicle, lambda: vehicle.start_preheater(duration=duration), confirm, duration=duration)
    except (AudiConnectError, aiohttp.ClientError, OSError):
        raise HTTPException(status_code=500, detail=_ACTION_FAILURE_DETAIL) from None


@app.post("/{vin}/heater/stop", dependencies=[Depends(require_api_key)])
@limiter.limit("5/minute")
async def stop_heater(request: Request, vin: str, confirm: bool = Query(False)):
    await _require_auth()
    vehicle = _get_vehicle_or_404(vin)
    try:
        return await _track_action("heater_stop", vehicle, vehicle.stop_preheater, confirm)
    except (AudiConnectError, aiohttp.ClientError, OSError):
        raise HTTPException(status_code=500, detail=_ACTION_FAILURE_DETAIL) from None


async def _track_action(action: str, vehicle: AudiVehicle, send, confirm: bool, **details):
    """Send once at the route level; verify separately from the send metrics."""
    domain = "access" if action in ("lock", "unlock") else action.partition("_")[0]
    key = (vehicle.vin.upper(), domain)
    generation = object()
    # Hold through all business retries, but never through the confirmation delay.
    async with client.action_locks.setdefault(key, asyncio.Lock()):
        if client.get_vehicle(vehicle.vin) is not vehicle:
            raise HTTPException(status_code=409, detail="Vehicle session changed before dispatch")
        client.latest_actions[key] = generation
        previous = vehicle.action_observation(action)[0] if confirm else None
        sent_at = datetime.now(UTC)
        t0 = time.time()
        try:
            await send()
            client.invalidate_cache(vehicle)
        except CommandResponseError:
            client.invalidate_cache(vehicle)
            audi_action_total.labels(action=action, result="failure").inc()
            return {
                "status": "sent_unconfirmed", "action": action, "vin": vehicle.vin, **details,
                "detail": "Incomplete response. Check vehicle state before repeating the command.",
            }
        except (Exception, asyncio.CancelledError) as exc:
            # A lost response doesn't establish that Audi rejected the command.
            if isinstance(exc, (RequestTimeoutError, TimeoutError, ConnectionError,
                                aiohttp.ClientConnectionError, asyncio.CancelledError)):
                client.invalidate_cache(vehicle)
            audi_action_total.labels(action=action, result="failure").inc()
            raise
        finally:
            audi_backend_request_duration_seconds.labels(endpoint=action).observe(time.time() - t0)
    audi_action_total.labels(action=action, result="success").inc()
    result = {"status": "sent", "action": action, "vin": vehicle.vin, **details}
    if not confirm:
        return result

    def current():
        return client.get_vehicle(vehicle.vin) is vehicle and client.latest_actions.get(key) is generation

    result["status"] = "sent_unconfirmed"
    await asyncio.sleep(5)
    if not current():
        return result
    try:
        failed = await client.update_vehicles(force=True, vehicles=[vehicle])
        if failed or not current():
            return result
        result["vehicle_status"] = vehicle.get_dashboard()
        result["status"] = vehicle.confirmation_status(action, sent_at, previous, datetime.now(UTC))
    except Exception as exc:
        log.warning("Could not confirm action: %s", type(exc).__name__)
        result["detail"] = "Vehicle status unavailable"
    return result


# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
