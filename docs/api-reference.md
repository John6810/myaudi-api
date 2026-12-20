# API reference

This document lists every public surface: REST endpoints exposed by `server.py`, CLI subcommands in `main.py`, the Home Assistant `command_line` sensor in `ha_sensor.py`, and the webhook payload shape.

## REST API

The server reads configuration from its process environment. For local use, inject your private settings with `uvicorn server:app --env-file .env --host 127.0.0.1 --port 8000`. Set a new random `AUDI_API_KEY` before starting it. Endpoints below derive from the `@app.get(...)` / `@app.post(...)` decorators in [server.py](../server.py).

**Authentication**: every endpoint except `/health`, `/ready`, `/metrics` requires the `X-API-Key` header to match `AUDI_API_KEY`. See the [Authentication](#authentication-for-rest-api) section below.

**Rate limiting**: per-IP via slowapi. `429 Too Many Requests` past the limit. `/health` allows 60/min; `/ready` and `/metrics` are not rate-limited. The public health probe does not disclose fleet details, even when supplied with a key.

### `GET /health`

The deprecated `vehicles` field is always an empty array, not a fleet count. Use authenticated `GET /vehicles` for inventory.

- Auth: public.
- Rate limit: 60/min.
- Returns: `{"status": "ok" | "degraded", "authenticated": bool, "vehicles": [], "cache_ttl": int, "cache_age": int|null, "timestamp": iso8601}`.
- `status` is `"ok"` when authenticated to Audi, `"degraded"` otherwise. Within the rate limit the endpoint returns 200 — kubelet liveness must not kill the pod just because Audi is down.

```bash
curl http://localhost:8000/health
```

### `GET /ready`

- Auth: public.
- Rate limit: none.
- Returns 200 when authenticated and not cooling down; otherwise 503. This passive probe never initiates login.

### `GET /metrics`

- Auth: public.
- Rate limit: none.
- Returns: Prometheus text format. See [observability.md](observability.md) for the metric catalogue.

### `GET /vehicles`

- Auth: `X-API-Key`.
- Rate limit: 30/min.
- Returns: `{"count": int, "vehicles": [{"vin", "model", "title", "model_year"}]}`.

```bash
curl -H "X-API-Key: $AUDI_API_KEY" http://localhost:8000/vehicles
```

### Vehicle cache

The default data TTL is four hours (`AUDI_CACHE_TTL` in seconds), separate from OAuth renewal. Automatic refresh, invalidation and an explicit confirmation can trigger an earlier read. Reconnection clears the cache. An accepted command invalidates its target, as does a timeout, lost connection or cancellation during dispatch. A definite refusal does not invalidate a previously valid entry. A cache miss is not proof of a physical state change.

For fleet reads, a partial response can include `unavailable` listing the vehicles whose requested data could not be served. With no usable result for the requested vehicles, expect HTTP 503. Check the returned data, not just the HTTP status.

### `GET /status`

`warning_lights` comes from existing status data, never a separate request. Preserve `available`, `count`, `items` and `captured_at`; unavailable is not zero.

- Auth: `X-API-Key`.
- Rate limit: 30/min.
- Query: `?vin=<VIN>` (optional, filters to one vehicle).
- Returns: `{"count": int, "vehicles": [{"vin", "model", "title", **dashboard}]}` — the dashboard dict is `AudiVehicle.get_dashboard()`.
- `access` is the structured vehicle access state. Diagnostic Boolean values are `null` when Audi reports an unknown, unsupported, missing, or contradictory value:

```json
{
  "access": {
    "state": "unlocked",
    "open_access_points": [],
    "doors": {
      "front_left": {"locked": false, "open": false},
      "front_right": {"locked": false, "open": false},
      "rear_left": {"locked": false, "open": false},
      "rear_right": {"locked": false, "open": false}
    },
    "liftgate": {"locked": false, "open": false},
    "hood": {"open": false},
    "windows": {
      "front_left": false,
      "front_right": false,
      "rear_left": null,
      "rear_right": null
    },
    "open_windows": [],
    "sunroof_open": null,
    "roof_cover_open": null,
    "secure": false
  }
}
```

`state` is the primary doors/liftgate condition:

- `locked`: all four doors and the liftgate are explicitly closed and every required lock state is explicitly locked.
- `unlocked`: all five lockable closures are explicitly closed and trustworthy lock data establishes that the vehicle is not fully locked. A lock command should be able to succeed.
- `open`: one or more lockable closures are explicitly open. `open_access_points` identifies them using stable names.
- `unknown`: required lock or closure data is unavailable, unsupported, contradictory, or incomplete.

Windows and sunroof do not affect `state` or whether the vehicle can accept a lock command. `open_windows` lists explicitly open ordinary windows. `sunroof_open` is independent, and `roof_cover_open` keeps the shade/cover separate from the sunroof.

`secure` is `true` only when `state` is `locked`, all four ordinary windows are explicitly closed, and the sunroof is explicitly closed. It is `false` when a required condition is explicitly unsatisfied and `null` when a required condition is unknown. Contradictory telemetry—such as locked fields combined with an open closure—remains visible in the detailed fields, produces `state: "open"`, and should be treated as stale or inconsistent data rather than a normal physical state.

`doors_trunk` is a **legacy combined value** retained for compatibility. It can be `Open`, `Closed`, or `Locked` and must not be treated as a pure lock state; use `access` for new integrations.

Home Assistant uses structured access telemetry. Action confirmations require fresh evidence from the relevant domain, not the legacy summary.

Cold reads: position and last parking request GPS only; brief, watcher and Home Assistant request status and GPS; full status and confirmed REST actions also request both trip histories where supported. Auth0 skips MBB trips. Fresh domains are reused independently. Failed trip reads clear the previous trip and back off for 15 minutes; a 403 suppresses that vehicle’s affected history for 24 hours or until its client is recreated.

### `GET /brief`

- Auth: `X-API-Key`.
- Rate limit: 30/min.
- Query: `?vin=<VIN>` (optional).
- Returns: `{"vehicles": [brief]}` — `brief` is `AudiVehicle.get_brief()` (locked, position, range, battery/fuel).
- `brief["locked"]` is a **legacy combined value** retained for compatibility. It can be `Open`, `Closed`, or `Locked`. Missing access data can also yield `Locked`; this is not confirmation. Use `/status` and its structured `access.state` (`unknown` when evidence is insufficient).

### `GET /position`

Latitude and longitude may each be zero. A complete pair is required for map links, including in the CLI and brief; a missing component is not a zero coordinate.

Only an upstream parking-position 404 is interpreted as movement (the existing
convention, not a speed measurement). On timeout, other HTTP errors or a missing
coordinate pair, coordinates are omitted, `is_moving` is false and the brief reports
`Unknown`. The CLI reports an unavailable position. The low-level position
client now propagates these failures instead of returning `None`.

- Auth: `X-API-Key`.
- Rate limit: 30/min.
- Query: `?vin=<VIN>` (optional).
- Returns: `{"vehicles": [{"vin", "title", "is_moving", "latitude"?, "longitude"?, "google_maps"?}]}`. Coordinates and the maps link are present only when a parking position is known.

### `GET /last-parked`

Returns the last known parking position for a vehicle, with a Google Maps deep link. Uses cached GPS data when available; a cold, expired or invalidated entry can trigger a position lookup.

- Auth: `X-API-Key`.
- Rate limit: 30/min.
- Query: `?vin=<VIN>` (optional). If omitted, the first vehicle in the cached list is used.
- Returns 200:

```json
{
  "vin": "WAUXXXX",
  "parked_at": "2026-04-12T16:45:00+02:00",
  "latitude": 49.684353,
  "longitude": 5.436657,
  "google_maps": "https://www.google.com/maps?q=49.684353,5.436657"
}
```

- Returns 404 when the vehicle has no parking position cached (moving or position unavailable).

```bash
curl -H "X-API-Key: $AUDI_API_KEY" http://localhost:8000/last-parked
curl -H "X-API-Key: $AUDI_API_KEY" "http://localhost:8000/last-parked?vin=WAUXXXX"
```

> Reverse geocoding (an `address` field via Nominatim) is planned for a future PR behind an `AUDI_REVERSE_GEOCODING=true` flag. See issue #8 "Nice to have".

### Action confirmation

All six POST routes support `?confirm=true`. After dispatch, the service waits five seconds and requests an updated dashboard for that vehicle unless a newer command in the same domain or a session change superseded it. The optional `vehicle_status` field is an observation, not an acknowledgement from the vehicle.

| `status` | Meaning |
|---|---|
| `sent` | Dispatch succeeded; confirmation was not requested. |
| `confirmed` | The relevant state is explicit, fresh and matches the request. |
| `pending` | A fresh observation contradicts the request. |
| `sent_unconfirmed` | Missing, stale, contradictory or unavailable evidence, or a superseded request. |

A usable observation needs a timezone-aware capture time after dispatch and after the previous observation, no later than the check. Locks require all four doors and the liftgate to be closed and all lock states to agree. Climate and auxiliary heating use separate telemetry: a climate start accepts heating, cooling or ventilation; auxiliary heating requires heating. Stops require an explicit off state. A confirmation does not verify the exact setpoint or duration. Do not retry a command automatically on inconclusive evidence.

### `POST /{vin}/lock`

- Auth: `X-API-Key` + `AUDI_SPIN` env var must be set on the server.
- Rate limit: 5/min.
- Query: `?confirm=true` to check fresh, uniformly locked and closed access telemetry.
- Returns: `{"status": "sent" | "confirmed" | "pending" | "sent_unconfirmed", "action": "lock", "vin": ..., "vehicle_status"?: dashboard}`.

### `POST /{vin}/unlock`

- Same shape as `/{vin}/lock` with `action: "unlock"` and confirmation requiring fresh, uniformly unlocked and closed access telemetry.
- Note: this action is **not retried** at the metier layer (idempotent-only retry policy from PR #23). A failed unlock surfaces immediately as 500.

### `POST /{vin}/climate/start`

- Auth: `X-API-Key`.
- Rate limit: 5/min.
- Query: `?temp=<float>` (default 21.0, range 16–30) — temperature in Celsius. `?confirm=true` to verify after 5s.
- Returns: `{"status", "action": "climate_start", "temperature": float, "vin"}`.
- Not retried (cycle-restart side effect).

### `POST /{vin}/climate/stop`

- Auth: `X-API-Key`. Rate limit: 5/min. `?confirm=true` supported.
- Idempotent: retried up to 3× on transient errors.

### `POST /{vin}/heater/start`

- Auth: `X-API-Key`. Rate limit: 5/min.
- Query: `?duration=<int>` (default 30, range 10–60 min). `?confirm=true` supported.
- Not retried (heater timer would extend on duplicate).

### `POST /{vin}/heater/stop`

- Auth: `X-API-Key`. Rate limit: 5/min. `?confirm=true` supported.
- Idempotent: retried up to 3× on transient errors.

## CLI commands

Live examples are not offline checks. Follow [agent restrictions](../AGENTS.md); never pass credentials in shell arguments.

Entry point: `python main.py [global flags] <command> [command flags]`. Only `-v/--verbose` is accepted on either side of the subcommand. Global flags: `-u/--username`, `-p/--password`, `-c/--country`, `--spin`, `--api-level`, `--vin`, `-v/--verbose`. Default values are read from environment variables (`AUDI_USERNAME`, `AUDI_PASSWORD`, etc.) — the `.env` file is loaded automatically via `python-dotenv`.

| Command | Args | Description |
|---|---|---|
| `login` | `--no-browser`, `--bind-loopback`, `--read-once` | Explicit [Auth0 browser login](oauth-flow.md). Optional read requires its own traffic budget. |
| `setup` | — | Offline configuration; writes `.env`. Defaults to Auth0 outside US/CN, without collecting account credentials. Legacy password and optional S-PIN prompts use `getpass`. |
| `status` | `--brief` | Show full vehicle status, or only `locked`/`position`/`range`/`battery` with `--brief`. |
| `position` | `--open-maps` | Print GPS position; with `--open-maps`, open Google Maps in the default browser. |
| `lock` | `--confirm` | Lock the vehicle (requires S-PIN). With `--confirm`, wait 5 s and re-fetch state. |
| `unlock` | `--confirm` | Unlock. Same flag. |
| `climate-start` | `--temp <C>` | Start climate at the given temperature (default 21, range 16–30). |
| `climate-stop` | — | Stop climate. |
| `heater-start` | `--duration <min>` | Start auxiliary heater for N minutes (default 30, range 10–60). |
| `heater-stop` | — | Stop heater. |
| `watch` | `--interval <s>` | Poll vehicle state every N seconds (default 900, **min 900** — Audi rate-limit budget). Logs changes; if `AUDI_WEBHOOK_URL` is set, also POSTs them. |

Examples:

```bash
python main.py status --brief
python main.py position --open-maps
python main.py lock --confirm
python main.py climate-start --temp 22
python main.py watch --interval 1800
```

## HA command_line sensor

`ha_sensor.py` connects once and reads status and GPS without trip histories and prints a JSON object to stdout. It is meant to be wired as a Home Assistant `command_line` sensor.

Set `AUDI_DEFAULT_VIN` for a stable selection across fleet reordering. Matching ignores case and surrounding configuration whitespace; missing or duplicate matches fail without updating another vehicle. Without this setting the first vehicle is retained for compatibility (empty fleet: `{}`). Unavailable status produces a generic JSON error and exit 1. GPS failure alone leaves coordinates null.

`doors_locked` requires all four doors and the liftgate to be explicitly closed and locked. `windows_closed` covers the four ordinary windows, not the roof. Both fields can be JSON `null` when evidence is incomplete; do not treat unknown or stale data as secure.

The script reads the same environment variables as the CLI (loaded from `.env` next to the script). Duplicate door or ordinary window records make the respective sensor field unknown.

Fields in the JSON: `vin`, `model`, `mileage`, `range`, `battery_soc`, `charging_state`, `plug_state`, `latitude`, `longitude`, `doors_locked`, `windows_closed`, `climatisation`, `warning_lights_available`, `warning_lights_count`, `warning_lights_items`, `warning_lights_captured_at`. [Warning lights](home-assistant.md) reuse status; missing evidence is not zero. On error, prints `{"error": "<message>"}` and exits 1.

Example HA configuration:

```yaml
command_line:
  - sensor:
      name: My Audi
      command: "/path/to/myaudi-api/.venv/bin/python /path/to/myaudi-api/ha_sensor.py"
      scan_interval: 1800   # 30 min — Audi rate-limit-friendly
      value_template: "{{ value_json.range }}"
      unit_of_measurement: "km"
      json_attributes:
        - vin
        - model
        - mileage
        - battery_soc
        - charging_state
        - plug_state
        - latitude
        - longitude
        - doors_locked
        - windows_closed
        - climatisation
```

Empty HTTP 200/202 or 204 acknowledgements for final commands mean dispatch, not physical confirmation. A malformed or interrupted success body returns `sent_unconfirmed` and invalidates the target cache without replay. Check the actual state before repeating a command. Token exchanges still require their response data.

Action failures use a generic HTTP 500 `detail` rather than upstream response text. A failure is not proof of rejection. Vehicle and parking lookup errors no longer echo identifiers or list the fleet. Use authenticated `GET /vehicles` for inventory.

### Climate precision

CARIAD preserves decimal Celsius inputs. Legacy MBB supports tenths (21.5 °C → 2946 decikelvin); finer values are rejected before sending (HTTP 422 or CLI error), not silently rounded.

## Authentication for REST API

Added in PR #22.

- Set `AUDI_API_KEY` server-side. Generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
- Clients send `X-API-Key: <value>` on every protected endpoint.
- If the header is missing or wrong: **401 Unauthorized**, `{"detail": "Invalid or missing X-API-Key"}`.
- If the server has no `AUDI_API_KEY` set: **503 Service Unavailable**, `{"detail": "API key not configured on server"}`. This fail-closed behaviour prevents an accidentally open API on a misconfigured deploy.

Public endpoints (`/health`, `/ready`, `/metrics`) ignore the header.

## Webhook payloads

When `AUDI_WEBHOOK_URL` is set on the API server, the background watcher POSTs JSON to that URL whenever a vehicle's brief state changes. Payload shape (from `server.py`):

```json
{
  "event": "state_change",
  "vin": "WAUXXXXXXXXXXXXX",
  "title": "My Audi",
  "changes": {
    "locked": {"old": "Locked", "new": "Closed"},
    "range": {"old": "180 km", "new": "175 km"}
  },
  "state": {
    "vehicle": "My Audi",
    "locked": "Closed",
    "position": "50.123, 4.456",
    "maps": "https://www.google.com/maps?q=50.123,4.456",
    "range": "175 km",
    "battery": "65%"
  },
  "timestamp": "2026-05-10T19:42:01.123456+02:00"
}
```

If `AUDI_WEBHOOK_SECRET` is set (PR #24), the request also carries:

```
Content-Type: application/json
X-Audi-Signature: sha256=<hex>
```

Where the hex is `HMAC-SHA256(secret, raw_request_body)`. The receiver MUST verify against the **raw** body (n8n: enable "raw body" on the webhook node before validating). The `state` dict above is the same shape as `AudiVehicle.get_brief()`.

The CLI and watcher use `Unknown` rather than the historical `Locked` fallback for missing, contradictory or duplicate access data. REST compatibility fields are unchanged; use structured access telemetry for decisions.

### goodnight_check event

Sent by the background watcher at `AUDI_GOODNIGHT_HOUR` (local time, using the `TZ` env var) when a vehicle is unlocked, its lock state cannot be established (`lock_unknown`, `checks.locked: null`), or its charging cable is disconnected. Fires once per day at the configured hour. **Not sent when everything is fine** — alert-only, no "all good" notification.

Requires `AUDI_WATCH_INTERVAL > 0` (the goodnight check piggybacks on the watcher loop) and `AUDI_GOODNIGHT_HOUR ∈ [1, 23]`.

For ICE vehicles (no `plug_state` reported by Audi), only the lock check applies; the `plugged` key is absent from `checks` and `"unplugged"` cannot appear in `alerts`.

```json
{
  "event": "goodnight_check",
  "vin": "WAUXXXXXXXXXXXXX",
  "title": "My Audi",
  "alerts": ["unlocked", "unplugged"],
  "checks": {"locked": false, "plugged": false},
  "timestamp": "2026-05-10T22:00:14.123456+02:00"
}
```

Same HMAC signing rules as `state_change` when `AUDI_WEBHOOK_SECRET` is set.
