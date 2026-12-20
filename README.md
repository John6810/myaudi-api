# myaudi-api

Python client and REST API for the **Audi Connect** (myAudi) service. Check your vehicle status and execute remote actions via CLI or HTTP API.

Based on the open-source [audiconnect/audi_connect_ha](https://github.com/audiconnect/audi_connect_ha/) project.

> **Disclaimer:** For personal and educational use only. Not affiliated with, endorsed by, or sponsored by Audi AG or Volkswagen Group. Use at your own risk — usage of the Audi Connect service is subject to Audi AG's terms of service.

> ⚠️ **Rate limits:** Audi's API is known to enforce aggressive rate limits (~6 requests/hour). Excessive polling will temporarily lock your account **and** the official myAudi app until the window resets. The default settings here are conservative (4h cache, background watcher disabled, 15 min minimum poll interval) — don't override them unless you know what you're doing.

## Features

- Full vehicle status (mileage, range, fuel level, oil level, AdBlue)
- Quick status mode — locked, position, range in one glance
- GPS position with Google Maps link (auto-open in browser)
- Door, trunk, hood and window states
- Charging data (EV/PHEV): SoC, power, remaining time, plug state
- Remote lock / unlock (requires S-PIN) with confirmation
- Remote climate control (start/stop, 16-30°C)
- Auxiliary heater (start/stop, 10-60 min)
- Trip data (short-term and long-term)
- **REST API** (FastAPI) with Docker deployment and rate limiting
- **Watch mode** — monitor changes and send webhook notifications
- **Action retry** — only lock, climate stop and heater stop are retried on eligible transient failures; unlock and starts are never replayed
- Home Assistant integration via command_line sensor, including [warning lights](docs/home-assistant.md)
- OAuth token caching to avoid re-authenticating on every run
- Interactive setup (`python main.py setup`)

## Documentation

In-depth technical reference is in [`docs/`](docs/README.md):

- [Architecture](docs/architecture.md) — module layout, layered design
- [OAuth flow](docs/oauth-flow.md) — regional sign-in and shared token exchange
- [Auth lifecycle](docs/auth-lifecycle.md) — refresh vs login
- [API reference](docs/api-reference.md) — REST + CLI
- [Observability](docs/observability.md) — metrics, health, logs
- [Deployment](docs/deployment.md) — K8s + ArgoCD + secrets
- [Development](docs/development.md) — tests, patterns, pitfalls

## Quick Start

```bash
git clone https://github.com/John6810/myaudi-api.git
cd myaudi-api
pip install -r requirements.txt
python main.py -c BE login          # Interactive Auth0 sign-in for Belgium
python main.py -c BE status --brief # Separate live read using the saved session
```

Use your own country code. Both commands contact the provider. Run them only when live access is intended. For Europe and Canada, use a private terminal and a browser on the same computer. Never share the sign-in or callback link. See [regional authentication](docs/oauth-flow.md) for alternatives and session storage.

## CLI Usage

### Setup

Run the interactive setup to create your `.env` file:

```bash
python main.py setup
```

In Europe and Canada, accept the browser sign-in default for new installations. Setup only writes configuration; it does not contact Audi. For an existing installation, see [recovery after a legacy refusal](docs/oauth-flow.md#recovering-from-a-legacy-rejection-germany-example) before replacing anything.

Or copy the template:

```bash
cp .env.example .env
```

Or create `.env` manually for a provisioned Auth0 session:

```env
AUDI_AUTH0_ONLY=1
AUDI_COUNTRY=DE
AUDI_SPIN=1234
AUDI_API_LEVEL=1
AUDI_DEFAULT_VIN=WAUXXXXXXXXXXXXX
AUDI_WEBHOOK_URL=https://n8n.example.com/webhook/audi
```

### Configuration

| Variable | Description | Default |
|---|---|---|
| `AUDI_AUTH0_ONLY` | Require an existing Auth0 session, with no legacy fallback | `0` (CLI also selects strict mode without complete credentials in eligible markets) |
| `AUDI_USERNAME` | myAudi account email | Legacy only |
| `AUDI_PASSWORD` | Password | Legacy only |
| `AUDI_COUNTRY` | Country code (DE, FR, US, etc.) | `DE` |
| `AUDI_SPIN` | S-PIN for lock/unlock | (optional) |
| `AUDI_API_LEVEL` | `0` = legacy MBB, `1` = new CARIAD API | `1` |
| `AUDI_DEFAULT_VIN` | Default VIN — skip `--vin` for single-vehicle users | (optional) |
| `AUDI_WEBHOOK_URL` | Webhook URL for state change notifications | (optional) |
| `AUDI_WEBHOOK_SECRET` | If set, webhooks are signed with HMAC-SHA256 in the `X-Audi-Signature` header | (optional) |
| `AUDI_WATCH_INTERVAL` | Background poll interval in seconds (API server only) | `0` (disabled) |
| `AUDI_CACHE_TTL` | Data cache TTL in seconds | `14400` (4h) |
| `AUDI_API_KEY` | Required header `X-API-Key` on all endpoints except `/health`, `/ready`, `/metrics`. Set to a strong random token. | **required for protected REST routes** |

### Commands

```bash
# Quick status (locked, position, range)
python main.py status --brief

# Full vehicle status (with debug logs)
python main.py status -v

# GPS position (opens in browser)
python main.py position --open-maps

# Lock with confirmation (waits 5s and checks)
python main.py lock --confirm

# Unlock
python main.py unlock --confirm

# Climate control
python main.py climate-start --temp 22
python main.py climate-stop

# Auxiliary heater
python main.py heater-start --duration 30
python main.py heater-stop

# Watch mode — monitor changes, send webhooks
python main.py watch --interval 900

# Target a specific VIN (if multiple vehicles)
python main.py --vin WAUXXXXXXXXXXXXX status
```

## REST API

### Run locally

The server reads process environment variables at import time. Unlike the CLI it does not automatically load a local file. Set the required credentials and a **new random** `AUDI_API_KEY` as described below, then inject them before startup. Do not use the example key or commit your private configuration. These commands connect to Audi; they are not offline tests.

```bash
uvicorn server:app --env-file .env --host 127.0.0.1 --port 8000
```

### Run with Docker

```bash
docker build -t audi-connect .
docker run --env-file .env --mount type=volume,source=myaudi-home,target=/data -p 127.0.0.1:8000:8000 audi-connect
```

For European accounts, **before starting the server**, [provision Auth0 privately with the CLI](docs/oauth-flow.md#interactive-auth0-sign-in-for-europe-and-canada) and set `AUDI_AUTH0_ONLY=1`. The server image does not include the CLI. Seed the private `myaudi-home` volume with the resulting session using a secure transfer, not build arguments or logs. An empty volume alone cannot authorize a new account.

### Kubernetes

Inject `AUDI_API_KEY` and applicable settings from a managed Secret via `envFrom`. Use `AUDI_AUTH0_ONLY=1` with a provisioned Auth0 session instead of legacy credentials. Do not place values in command history. Keep one replica with a `Recreate` strategy; see [deployment](docs/deployment.md).

### Authentication

All application endpoints except `/health`, `/ready` and `/metrics` require an `X-API-Key` header.

Set `AUDI_API_KEY` server-side (in the K8s secret or your `.env`):

```bash
# Generate a strong key
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Add it to your `.env` along with the other required vars:

```env
AUDI_AUTH0_ONLY=1
AUDI_COUNTRY=DE
AUDI_SPIN=1234
AUDI_API_LEVEL=1
AUDI_API_KEY=<generated_key>
```

Make the same key available in the calling shell as `AUDI_API_KEY` (the server’s environment is separate), and send it as a header on protected calls:

```bash
curl -H "X-API-Key: $AUDI_API_KEY" http://localhost:8000/brief
```

Without the header (or with a wrong key), endpoints return 401. If `AUDI_API_KEY` is unset on the server, all protected endpoints return 503.

### Observability

#### Metrics

`GET /metrics` exposes Prometheus metrics in text format. In addition to the standard FastAPI HTTP metrics, four custom business metrics are emitted:

- `audi_auth_refresh_total{result="success|failure"}` — login/refresh attempts
- `audi_cache_operation_total{operation="hit|miss|backoff|invalidate"}` — cache events
- `audi_action_total{action, result}` — remote actions counts
- `audi_backend_request_duration_seconds{endpoint}` — upstream Audi latency

The `/metrics`, `/health` and `/ready` endpoints are excluded from HTTP request metrics to avoid kubelet probes drowning the signal.

#### Probes

- `GET /health` — liveness. Returns 200 even when Audi Connect is degraded (don't kill the pod just because upstream is down).
- `GET /ready` — readiness. Returns 503 before authentication and during the 15-minute OAuth cooldown. The probe makes no upstream requests.

#### Request correlation

Every request gets an `X-Request-ID` header (provided by the client if present, otherwise generated). The same value is included in log records under `[rid=...]` so requests can be correlated end-to-end in Loki/Grafana.

### Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | public | Liveness check + cache info. 200 even when Audi is degraded. |
| `GET` | `/ready` | public | Readiness probe. 503 when unauthenticated or during OAuth cooldown. |
| `GET` | `/metrics` | public | Prometheus metrics in text format. |
| `GET` | `/vehicles` | X-API-Key | List vehicles |
| `GET` | `/status` | X-API-Key | Full vehicle status (optional `?vin=`) |
| `GET` | `/brief` | X-API-Key | Quick status: locked, position, range |
| `GET` | `/position` | X-API-Key | GPS position (optional `?vin=`) |
| `POST` | `/{vin}/lock` | X-API-Key | Lock vehicle (`?confirm=true` to verify) |
| `POST` | `/{vin}/unlock` | X-API-Key | Unlock vehicle (`?confirm=true` to verify) |
| `POST` | `/{vin}/climate/start` | X-API-Key | Start climate (`?temp=21&confirm=true`) |
| `POST` | `/{vin}/climate/stop` | X-API-Key | Stop climate |
| `POST` | `/{vin}/heater/start` | X-API-Key | Start heater (`?duration=30&confirm=true`) |
| `POST` | `/{vin}/heater/stop` | X-API-Key | Stop heater |

A successful POST returns `sent` unless `?confirm=true` is set. Confirmation waits five seconds and requests an updated dashboard for that vehicle. Only a fresh matching observation yields `confirmed`; a fresh contrary observation yields `pending`. Missing, stale or ambiguous evidence yields `sent_unconfirmed`. Never automatically repeat a command just because it has not been confirmed. See [confirmation semantics](docs/api-reference.md#action-confirmation).

A successful dispatch invalidates the target vehicle’s cached data. A lost response or cancellation also invalidates it because the outcome may be unknown. A new read does not guarantee that the car has already published the new state.

**Rate limiting**: read endpoints allow 30 requests/min, action endpoints allow 5 requests/min. Exceeding returns HTTP 429. `/health` allows 60 requests/min; `/ready` and `/metrics` have no application limit. None of the three requires `X-API-Key` — they are intended for kubelet probes and Prometheus scraping.

### Example responses

```bash
curl -H "X-API-Key: $AUDI_API_KEY" http://localhost:8000/brief
```
```json
{
  "vehicles": [{
    "vehicle": "My Audi",
    "locked": "Locked",
    "position": "50.123, 4.456",
    "maps": "https://www.google.com/maps?q=50.123,4.456",
    "range": "200 km",
    "battery": "51%"
  }]
}
```

```bash
curl -H "X-API-Key: $AUDI_API_KEY" http://localhost:8000/status
```
```json
{
  "count": 1,
  "vehicles": [{
    "vin": "WAUXXXXX",
    "mileage": "4,391 km",
    "range": "200 km",
    "battery_soc": "51%",
    "charging": "notReadyForCharging",
    "doors_trunk": "Locked",
    "windows": "Closed",
    "climatisation": "off"
  }]
}
```

```bash
curl -H "X-API-Key: $AUDI_API_KEY" -X POST "http://localhost:8000/WAUXXXXX/lock?confirm=true"
```
```json
{
  "status": "confirmed",
  "action": "lock",
  "vin": "WAUXXXXX",
  "vehicle_status": {"doors_trunk": "Locked", "windows": "Closed", "range": "200 km"}
}
```

### Webhooks

Set `AUDI_WEBHOOK_URL` and `AUDI_WATCH_INTERVAL` to enable background monitoring. The API server will poll vehicle data at the configured interval and POST state changes:

```json
{
  "event": "state_change",
  "vin": "WAUXXXXX",
  "title": "My Audi",
  "changes": {
    "locked": {"old": "Locked", "new": "Closed"}
  },
  "state": {"vehicle": "My Audi", "locked": "Closed", "position": "50.123, 4.456", "range": "200 km"},
  "timestamp": "2026-04-12T22:30:00+02:00"
}
```

Works with n8n, Home Assistant webhooks, Discord webhooks, or any HTTP endpoint.

### Webhook signing (optional)

Set `AUDI_WEBHOOK_SECRET` to enable HMAC-SHA256 signing. Each request will include an `X-Audi-Signature: sha256=<hex>` header computed over the raw request body. The receiver must recompute the HMAC over the raw body and reject mismatches.

Example n8n verification (Function node — webhook node must be configured to use **raw body**, otherwise n8n re-serialises the payload and the signature won't match):

```javascript
const crypto = require('crypto');
const secret = $env.AUDI_WEBHOOK_SECRET;
const sig = $request.headers['x-audi-signature'];
const expected = 'sha256=' + crypto
  .createHmac('sha256', secret)
  .update($request.body.raw)
  .digest('hex');
if (!sig || !crypto.timingSafeEqual(
    Buffer.from(sig), Buffer.from(expected))) {
  throw new Error('Invalid signature');
}
return items;
```

## Home Assistant Integration

The `ha_sensor.py` script outputs vehicle data as JSON to stdout, compatible with Home Assistant's `command_line` sensor:

```yaml
command_line:
  - sensor:
      name: "Audi Connect"
      command: "python3 /config/scripts/myaudi-api/ha_sensor.py"
      value_template: "{{ value_json.range }}"
      json_attributes:
        - vin
        - model
        - mileage
        - range
        - battery_soc
        - charging_state
        - plug_state
        - latitude
        - longitude
        - doors_locked
        - windows_closed
        - climatisation
      scan_interval: 1800  # independent of the REST cache
```

## Architecture

```
myaudi-api/
  server.py                # FastAPI REST API (cache, webhooks, confirm)
  main.py                  # CLI (setup, status, watch, actions)
  ha_sensor.py             # Home Assistant script
  Dockerfile
  requirements.txt
  audi_connect/
    oauth.py               # Regional OAuth2/OIDC login flows
    oauth_state.py         # Frozen OAuthState dataclass (10 token fields, from_dict / to_dict / with_refresh)
    auth.py                # Token coordinator (delegates to oauth.py / client / actions)
    endpoints.py           # cariad_url() helper + AudiEndpoints (URL building + home-region cache)
    client.py              # Read-only API calls (status, position, trips)
    actions.py             # Remote actions (lock, climate, heater)
    api.py                 # Low-level HTTP client (retry, timeout)
    connection.py          # Shared connection helpers
    vehicle.py             # AudiVehicle (properties, validation, brief/dashboard, idempotent-only retry)
    watcher.py             # Shared watch logic (diff_states, check_vehicles callbacks)
    models.py              # Response parsing + LockState/DoorState/WindowState enums
    utils.py               # Utility functions
    exceptions.py          # Custom exceptions
    token_store.py         # Token persistence (restricted file permissions)
    logging_utils.py       # redact() + RedactingFilter (masks bearer tokens, OAuth JSON, X-QMAuth, emails in logs)
  tests/                   # Offline tests (pytest + pytest-asyncio + aioresponses)
    test_vehicle.py        # is_moving, parallel fetch, validation, brief, idempotent retry policy
    test_actions.py        # S-PIN hash, climate (CARIAD + legacy), heater
    test_auth.py           # Token restore, login (returns vehicle list), refresh, OAuth helpers
    test_integration.py    # Integration tests (real HTTP stack, mocked network)
    test_watcher.py        # State diff, vehicle polling callbacks
    test_models.py         # Response parsing, enums, indexed get_field/get_state
    test_cli.py            # Error formatting, VIN resolution
    test_utils.py          # Utility functions
    test_token_store.py    # OAuthState round-trip persistence
    test_exceptions.py     # Exception hierarchy
    test_endpoints.py      # cariad_url + AudiEndpoints home-region cache
    test_logging_utils.py  # redact patterns + RedactingFilter
    test_observability.py  # /metrics, /ready, X-Request-ID middleware
    test_api_auth.py       # X-API-Key dependency on protected endpoints
  .github/workflows/
    build.yml              # DEV tests and optional candidate publishing
    image-check.yml        # PR and manual checks without publishing
    p19-build-offline.yml  # Manual private archive for the isolated lab
    promote-prod.yml       # Manual promotion via a reviewed GitOps PR
```

## Tests

Use the project Python 3.12 `.venv` with [development dependencies](CONTRIBUTING.md). The [offline launcher](docs/codex.md) checks Python network restrictions before collection. Use only simulated data.

```bash
python -I -S scripts/offline/run.py full
```

The offline suite covers: authentication flow, OAuth helpers, OAuthState dataclass + token persistence, vehicle data parsing, action validation, idempotent-only retry policy, parallel fetching, error formatting, enums, state watcher, integration tests with mocked HTTP, URL building / home-region cache, log secret redaction, X-API-Key dependency, /metrics + /ready + request-id middleware.

## How It Works

Explicit browser sign-in uses Auth0 with PKCE and a local callback. The legacy paths use market configuration and OpenID discovery: US, CA and CN use password login; other markets use device authorization, which can be refused even with valid credentials.

Only the legacy paths manage three token families in parallel:
- **IDK/CARIAD**: for the new vehicle API
- **AZS**: for the Audi GraphQL API (vehicle list)
- **MBB/VW**: for the legacy API (trips, lock/unlock)

The private disk cache (`~/.audi_connect_tokens.json`, Unix mode `0600`) retains refresh credentials for up to **30 days** from the last save. Access tokens normally last about one hour. The API checks whether renewal is due on authenticated requests and watcher cycles after 45 minutes, not on a dedicated timer. See [auth lifecycle](docs/auth-lifecycle.md).

## Dependencies

- `aiohttp` - Async HTTP client
- `beautifulsoup4` - HTML parsing (authentication flow)
- `python-dotenv` - `.env` file loading
- `certifi` - CA bundle for SSL validation
- `tenacity` - Retry with exponential backoff
- `fastapi` - REST API framework
- `uvicorn` - ASGI server
- `slowapi` - Rate limiting
- `prometheus-fastapi-instrumentator` - Standard FastAPI HTTP metrics + custom business metrics on `/metrics`
- `pytest` + `pytest-asyncio` + `aioresponses` - Testing

## License

MIT License. See [LICENSE](LICENSE) for details.

Usage of the Audi Connect API is subject to Audi AG's terms of service.
