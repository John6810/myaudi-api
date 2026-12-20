# Observability

## Prometheus metrics

`GET /metrics` exposes Prometheus text format. The exporter is `prometheus-fastapi-instrumentator` configured in `server.py` to skip `/metrics`, `/health`, `/ready` from HTTP-side metrics so kubelet and Prometheus scrapes don't drown the signal.

### Standard HTTP metrics (added by `Instrumentator`)

These are emitted automatically for every other route:

- `http_requests_total{handler, method, status}` — Counter.
- `http_request_duration_seconds{handler, method}` — Histogram.
- `http_request_size_bytes{handler, method}` — Summary.
- `http_response_size_bytes{handler, method}` — Summary.
- `http_requests_inprogress{handler, method}` — Gauge.

### Business metrics

Defined in `server.py`:

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `audi_auth_refresh_total` | Counter | `result` | Login or token-refresh attempts. Values: `success` / `failure` (full login), `refresh_success` / `refresh_failure` (incremental refresh). See [auth-lifecycle.md](auth-lifecycle.md). |
| `audi_cache_operation_total` | Counter | `operation` | Vehicle data cache events. Values: `hit` / `miss` / `invalidate`. |
| `audi_action_total` | Counter | `action`, `result` | Remote actions. `action` ∈ `{lock, unlock, climate_start, climate_stop, heater_start, heater_stop}`. `result` ∈ `{success, failure}`. |
| `audi_backend_request_duration_seconds` | Histogram | `endpoint` | Latency of upstream Audi/CARIAD calls. `endpoint` ∈ `{login, update, lock, unlock, climate_start, climate_stop, heater_start, heater_stop}`. Buckets: 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 20.0, 30.0, 60.0 seconds. |

## Health endpoints

| Endpoint | Semantics |
|---|---|
| `GET /health` | Liveness. Returns 200 with `{"status": "ok"\|"degraded", "authenticated": bool, "vehicles": [], "cache_ttl": int, "cache_age": int\|null, "timestamp": iso8601}`. The legacy array is always empty; inventory requires authenticated `/vehicles`. **200** within the 60/min limit while the process is alive — Audi being unreachable is `degraded`, not unhealthy. Kubelet must use this for `livenessProbe`. |
| `GET /ready` | Passive readiness: 503 without authentication or during authentication backoff, otherwise 200. A strict Auth0 block does not expire on a timer. See [session decisions](auth-lifecycle.md). |

## Request-ID middleware

Installed as `RequestIdMiddleware` in `server.py` (PR #26).

- Reads the inbound `X-Request-ID` header. If missing, generates a 12-hex-char id (`uuid.uuid4().hex[:12]`).
- Echoes the value back on the response `X-Request-ID` header.
- Propagates via a `contextvars.ContextVar` so the value is visible from inside any awaited code.

A separate `RequestIdFilter` (logging filter) reads the contextvar and stamps `record.request_id`. The format string `"%(asctime)s [%(levelname)s] [rid=%(request_id)s] %(name)s: %(message)s"` renders it as `[rid=...]` on every log line. End-to-end correlation in Loki/Grafana: filter by `rid` value.

The filter is also installed in `main.py` for symmetry with the CLI, where the rid stays at the default `"-"` since there's no HTTP middleware to populate it.

## Log redaction

`audi_connect/logging_utils.py` — `RedactingFilter`. Installed on the root logger handlers in both `server.py` and `main.py`. Patterns:

| Pattern | Matches | Redacts to |
|---|---|---|
| `_JSON_KEY_PATTERN` | JSON keys: `access_token`, `refresh_token`, `id_token`, `securityToken`, `securityPinHash`, `hmac`, `password`, `spin`, `client_secret`, `code_verifier` (case-insensitive) | `"<key>": "***"` |
| `_BEARER_PATTERN` | `Bearer <opaque-token>` (case-insensitive) | `Bearer ***` |
| `_QMAUTH_PATTERN` | `v1:<hex>:<hex>{8,}` (the X-QMAuth header value) | `v1:<hex>:***` |
| `_EMAIL_PATTERN` | `<chars1-3><rest>@<domain>` | `<chars1-3>***@<domain>` (keeps the first 1–3 characters and the domain — enough to recognise an account, not enough to disclose the full address) |

Vehicle identifiers, names, locations, raw errors and webhook URLs are omitted from routine diagnostics. Uvicorn access logs omit client addresses and request targets. CLI status and position still show explicitly requested data. The server logs only a generic EU approval warning. Use the [private CLI prompt](oauth-flow.md#device-authorization-europe) outside log collection. The CLI withholds the approval link and code when stdout is redirected. A recorded interactive terminal can still capture both. Webhooks still contain vehicle data: configure the final trusted URL directly; 3xx redirects are never followed, signed or unsigned.

`aiohttp.client`, `aiohttp.internal`, `aiohttp.web`, `aiohttp.access` loggers are pinned to WARNING regardless of the root level (PR #24) — defence in depth so a future debug-mode change upstream cannot accidentally leak request bodies.

## Passive session and traffic monitoring

The [Grafana dashboard](../monitoring/myaudi-dashboard.json) uses a Prometheus
data source variable. The [Prometheus rule file](../monitoring/myaudi.rules.yml)
is optional. Review target labels and scrape coverage, including unready targets,
before importing either artifact. Neither changes polling or installs itself.
Restrict metrics access to trusted infrastructure.

| Series | Interpretation |
|---|---|
| `audi_upstream_requests_total` | HTTP dispatches through the service's AudiAPI transport, including retries and the guarded startup probe. Excludes local refusals, internal redirects and other clients. Not remaining account quota. |
| `audi_upstream_responses_total{status}` | Received responses: 401, 403, 429 or other. A transport failure may yield no response. |
| `audi_upstream_last_denial_timestamp_seconds{status}` | Last 401, 403 or 429 since process start, zero if unseen. The 15-minute rules can detect a denial before the first scrape when clocks agree and the process remains observable. |
| `audi_upstream_backoff_seconds` | Remaining 429 cooldown on the current service transport, not the separate startup probe. |
| `audi_auth0_refresh_due_seconds` / `audi_auth0_access_expires_seconds` | Strict Auth0 service only: time to on-demand renewal / access expiry, floored at zero. NaN means unavailable. Neither predicts refresh-grant expiry. |
| `audi_auth_blocked` | Automatic service authentication suspended indefinitely in this process. Do not restart to clear it. |

An access token with under five minutes remaining for a minute generates an
informational alert, not a request to sign in. An idle service may legitimately
reach zero. A 403 can be feature-specific. A 429 requires respecting backoff.
Never use a forced read as an alert handler.

At 24 and 48 hours, compare per-instance increases of
`audi_auth_refresh_total{result=~"refresh_success|refresh_failure"}` and
`audi_upstream_responses_total{status=~"401|403|429"}` with process restarts,
gaps and existing sanitized evidence of fresh HA capture times. A login can
include a restore or rotation; it is not an incremental refresh. A healthy
probe, a flat counter or a dashboard with no data cannot establish delivery.
Check cache hits and misses separately from upstream traffic.
