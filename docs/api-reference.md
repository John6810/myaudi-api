# API reference

This document lists every public surface: REST endpoints exposed by `server.py`, CLI subcommands in `main.py`, the Home Assistant `command_line` sensor in `ha_sensor.py`, and the webhook payload shape.

## REST API

The FastAPI server is started with `uvicorn server:app --host 0.0.0.0 --port 8000`. Endpoints below derive from the `@app.get(...)` / `@app.post(...)` decorators in [server.py](../server.py).

**Authentication**: every endpoint except `/health`, `/ready`, `/metrics` requires the `X-API-Key` header to match `AUDI_API_KEY`. See the [Authentication](#authentication-for-rest-api) section below.

**Rate limiting**: per-IP via slowapi. `429 Too Many Requests` past the limit. `/health`, `/ready`, `/metrics` are not rate-limited.

### `GET /health`

- Auth: public.
- Rate limit: 60/min.
- Returns: `{"status": "ok" | "degraded", "authenticated": bool, "vehicles": [{"vin", "model", "title"}], "cache_ttl": int, "cache_age": int|null, "timestamp": iso8601}`.
- `status` is `"ok"` when authenticated to Audi, `"degraded"` otherwise. The endpoint always returns 200 — kubelet liveness must not kill the pod just because Audi is down.

```bash
curl http://localhost:8000/health
```

### `GET /ready`

- Auth: public.
- Rate limit: none.
- Returns 200 with `{"status": "ready"}` when authenticated to Audi Connect, else **503** with `{"detail": "Not authenticated to Audi Connect"}`. Use this for kubelet readiness.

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

### `GET /status`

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

`doors_trunk` is a **legacy combined value** retained for compatibility. It can be `Open`, `Closed`, `Locked`, or `Unknown` and must not be treated as a pure lock state; use `access` for new integrations.

Combined door fields now use explicit structured telemetry: missing or contradictory data is `Unknown`. The Home Assistant `doors_locked` sensor returns `null` for unknown locks. The goodnight check emits `lock_unknown` with `checks.locked: null`. Action confirmation also requires telemetry captured after the command was sent.

The `/status` dashboard also exposes `warning_lights` from the already requested
`vehicleHealthWarnings.warningLights.value` job. No new Audi endpoint or polling
cycle is used:

```json
{"warning_lights": {"available": true, "count": 0, "items": [], "captured_at": null}}
```

Each active item contains only the supplied `text`, `category` and `priority`;
SVG icons and other metadata are omitted. `captured_at` is Audi's report timestamp
when supplied, not the time HA queried the API. An explicit empty report means
zero warnings, including Q4 reports containing only `carCapturedTimestamp` and
`mileage_km` ([Q4 payload](https://github.com/audiconnect/audi_connect_ha/discussions/338)).
Missing, errored or malformed reports return `available: false`
and null count/items/time. An empty warning report alongside errors in all other
readings is also unavailable. Consumers must not display these cases as zero.
Provider priorities are passed through without inventing a severity mapping.

See the upstream payload evidence in
[Audi Connect PR #929](https://github.com/audiconnect/audi_connect_ha/pull/929).

### `GET /brief`

- Auth: `X-API-Key`.
- Rate limit: 30/min.
- Query: `?vin=<VIN>` (optional).
- Returns: `{"vehicles": [brief]}` — `brief` is `AudiVehicle.get_brief()` (locked, position, range, battery/fuel).
- `brief["locked"]` is a **legacy combined value** retained for compatibility. Despite its name, it can be `Open`, `Closed`, `Locked`, or `Unknown`; use `/status` and its structured `access` object when lock and closure state must be distinguished.

### `GET /position`

- Auth: `X-API-Key`.
- Rate limit: 30/min.
- Query: `?vin=<VIN>` (optional).
- Returns: `{"vehicles": [{"vin", "title", "is_moving", "latitude"?, "longitude"?, "google_maps"?}]}`. Coordinates and the maps link are present only when a parking position is known.

### `GET /last-parked`

Returns the last known parking position for a vehicle, with a Google Maps deep link. Reads from the 4h-cached state — no live Audi API call within the cache window.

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

- Returns 404 when the vehicle has no parking position cached (moving, fetch failed, or first startup before the watcher completed a cycle).

```bash
curl -H "X-API-Key: $AUDI_API_KEY" http://localhost:8000/last-parked
curl -H "X-API-Key: $AUDI_API_KEY" "http://localhost:8000/last-parked?vin=WAUXXXX"
```

> Reverse geocoding (an `address` field via Nominatim) is planned for a future PR behind an `AUDI_REVERSE_GEOCODING=true` flag. See issue #8 "Nice to have".

### `POST /{vin}/lock`

- Auth: `X-API-Key` + `AUDI_SPIN` env var must be set on the server.
- Rate limit: 5/min.
- Query: `?confirm=true` to wait 5s and check explicit locked/closed telemetry captured after the command. The shared polling minimum still applies. Missing, stale or unavailable telemetry returns `sent_unconfirmed`; a fresh nonmatching state returns `pending`.
- Returns: `{"status": "sent" | "confirmed" | "pending" | "sent_unconfirmed", "action": "lock", "vin": ..., "vehicle_status"?: dashboard}`.

### `POST /{vin}/unlock`

- Same shape as `/{vin}/lock` with `action: "unlock"`; confirmation requires all four door locks and the liftgate lock to explicitly report unlocked after the command.
- Note: this action is **not retried** at either the action or transport layer. A failed unlock surfaces immediately as 500.

### `POST /{vin}/climate/start`

- Auth: `X-API-Key`.
- Rate limit: 5/min.
- Query: `?temp=<float>` (default 21.0, range 16–30) — temperature in Celsius. `?confirm=true` to verify after 5s.
- Returns: `{"status", "action": "climate_start", "temperature": float, "vin"}`.
- Not retried (cycle-restart side effect). Confirmation accepts fresh `heating`, `cooling` or `ventilation` telemetry; stop requires `off`. Unknown states remain unconfirmed.

### `POST /{vin}/climate/stop`

- Auth: `X-API-Key`. Rate limit: 5/min. `?confirm=true` supported.
- Idempotent: retried up to 3× on transient errors.

### `POST /{vin}/heater/start`

- Auth: `X-API-Key`. Rate limit: 5/min.
- Query: `?duration=<int>` (default 30, range 10–60 min). `?confirm=true` supported.
- Not retried (heater timer would extend on duplicate). Heater start/stop with `confirm=true` returns `sent_unconfirmed` without polling: this client does not yet map reliable heater-state telemetry.

### `POST /{vin}/heater/stop`

- Auth: `X-API-Key`. Rate limit: 5/min. `?confirm=true` supported.
- Idempotent: retried up to 3× on transient errors.

## CLI commands

Entry point: `python main.py <command> [flags]`. Global flags valid both before and after the subcommand: `-u/--username`, `-p/--password`, `-c/--country`, `--spin`, `--api-level`, `--vin`, `-v/--verbose`. Default values are read from environment variables (`AUDI_USERNAME`, `AUDI_PASSWORD`, etc.) — the `.env` file is loaded automatically via `python-dotenv`.

| Command | Args | Description |
|---|---|---|
| `setup` | — | Interactive setup; writes `.env`. Password and S-PIN read via `getpass` (no terminal echo). |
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

`ha_sensor.py` runs the full connect+update cycle once and prints a JSON object to stdout. It is meant to be wired as a Home Assistant `command_line` sensor.

The script reads the same environment variables as the CLI (loaded from `.env` next to the script). It always queries the **first** vehicle returned by `connect_and_get_vehicles()` — no VIN selection.

Fields in the JSON: `vin`, `model`, `mileage`, `range`, `battery_soc`, `charging_state`, `plug_state`, `latitude`, `longitude`, `doors_locked`, `windows_closed`, `climatisation`. On error, prints `{"error": "<message>"}` and exits 1.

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

### goodnight_check event

Sent by the background watcher at `AUDI_GOODNIGHT_HOUR` (local time, using the `TZ` env var) when a vehicle is unlocked or has its charging cable disconnected. Fires once per day at the configured hour. **Not sent when everything is fine** — alert-only, no "all good" notification.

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

### Upstream read failures and polling

Vehicle status failures return HTTP 503 with `Retry-After`, preserving the last successful cache timestamp. Failed refreshes wait at least 15 minutes before another attempt; they do not become fresh four-hour cache entries. All server polling (including confirmations and the watcher) shares this interval. Actions invalidate the cache even without `confirm=true`; the next permitted read refreshes it. A confirmation inside the polling interval can remain `sent_unconfirmed` rather than generating another upstream request. See [request policy](request-policy.md).
