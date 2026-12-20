# Architecture

## Overview

`myaudi-api` is a standalone Python client and FastAPI server for the Audi Connect (myAudi) service. The client implements reverse-engineered service protocols — there is no documented public API. The codebase is async-first (`aiohttp`, `asyncio.gather`) and single-replica by design (in-memory cache, slowapi limiter, filesystem token store, single watcher loop).

## Layered architecture

```mermaid
flowchart TD
    subgraph Entry["Entry points"]
        main[main.py — CLI]
        server[server.py — FastAPI]
        ha[ha_sensor.py — HA command_line]
    end

    subgraph Domain["Domain layer"]
        vehicle[vehicle.py — AudiVehicle]
        watcher[watcher.py — poll/diff]
    end

    subgraph Coord["Coordination"]
        auth[auth.py — AudiAuth]
        token[token_store.py]
        oauth_state[oauth_state.py — OAuthState]
    end

    subgraph Ops["Operations"]
        client[client.py — read]
        actions[actions.py — write]
    end

    subgraph Transport["Transport"]
        api[api.py — HTTP]
        oauth[oauth.py — legacy IDK]
        browser[browser_login.py — CLI callback]
        auth0[auth0.py — PKCE and refresh]
        models[models.py — parsing]
        endpoints[endpoints.py — URL central]
        logging_utils[logging_utils.py — RedactingFilter]
        exc[exceptions.py]
        connection[connection.py — session helper]
    end

    main --> vehicle
    server --> vehicle
    ha --> vehicle
    server --> watcher
    main --> watcher
    vehicle --> auth
    watcher --> auth
    auth --> client
    auth --> actions
    main --> browser
    browser --> auth
    auth --> auth0
    auth --> oauth
    auth --> token
    auth --> oauth_state
    auth --> endpoints
    client --> api
    actions --> api
    oauth --> api
    client --> endpoints
    actions --> endpoints
    api --> exc
    client --> models
    actions --> models
    main --> connection
    ha --> connection
```

## Module responsibilities

The table below covers `audi_connect/`. Public symbols are those re-exported by `audi_connect/__init__.py` plus those used outside the package (notably `OAuthState`, `AudiEndpoints`, `RedactingFilter`).

| Module | Responsibility | Public types/functions |
|---|---|---|
| `audi_connect/api.py` | Low-level HTTP client (timeout 30s, up to three attempts on eligible transport errors; no transport replay of command submissions). | `AudiAPI` |
| `audi_connect/auth.py` | Coordinator: holds an `OAuthState`, wires `client`/`actions`/`oauth`/`token_store`/`endpoints`. Exposes `login` (returns vehicle list) and `refresh_tokens`. | `AudiAuth` |
| `audi_connect/auth0.py` | Browser challenge, code exchange and renewal. | `BrowserChallenge`, `AudiAuth0` |
| `audi_connect/browser_login.py` | One-use loopback callback for explicit CLI login. | `browser_login` |
| `audi_connect/oauth.py` | Legacy device or password flow. HTML form scraping, PKCE, X-QMAuth HMAC. | `AudiOAuth` |
| `audi_connect/oauth_state.py` | Immutable credentials and endpoints with an `auth_method` discriminator (default `idk`). `from_dict` / `to_dict` / `with_refresh`. | `OAuthState` |
| `audi_connect/client.py` | Read-only API calls (selective status, parking position, trip data). | `AudiVehicleClient` |
| `audi_connect/actions.py` | Write API calls (protocol-specific lock/unlock, climate, heater). | `AudiVehicleActions` |
| `audi_connect/endpoints.py` | CARIAD URLs and shared MBB discovery per normalized VIN. Reads and actions share one lookup; transient fallback is not cached. | `AudiEndpoints`, `cariad_url` |
| `audi_connect/vehicle.py` | `AudiVehicle` — domain object with properties (range, doors, climate, etc.) and idempotent-only retry on actions. | `AudiVehicle`, `MIN_/MAX_*` constants |
| `audi_connect/watcher.py` | Shared poll + state-diff logic used by both CLI watch and API background watcher. | `diff_states`, `check_vehicles` |
| `audi_connect/models.py` | Partial responses keep valid measurements. Malformed access entries and invalid trip numbers are treated as unknown; trips are ordered by numeric mileage. `VehicleDataResponse` indexes fields/states by name for O(1) lookup. | `VehicleDataResponse`, `TripDataResponse`, `LockState`, `DoorState`, `WindowState` |
| `audi_connect/token_store.py` | Filesystem persistence of `OAuthState` (`~/.audi_connect_tokens.json`, 30-day default maximum age, 0o600 on Unix). | `TokenStore` |
| `audi_connect/connection.py` | `create_session()` (SSL via certifi) + `connect_and_get_vehicles()` shortcut for one-shot CLI flows. | `create_session`, `connect_and_get_vehicles` |
| `audi_connect/logging_utils.py` | `RedactingFilter` masks bearer tokens, OAuth JSON, X-QMAuth, emails from log records. | `redact`, `RedactingFilter` |
| `audi_connect/utils.py` | Helpers (`get_attr`, `parse_int`, `parse_float`, `parse_datetime`, `to_byte_array`). | `get_attr`, `parse_int`, `parse_float`, `parse_datetime`, `to_byte_array` |
| `audi_connect/exceptions.py` | Exception hierarchy. | `AudiConnectError`, `AuthenticationError`, `TokenRefreshError`, `VehicleNotFoundError`, `ActionFailedError`, `SpinRequiredError`, `CountryNotSupportedError`, `RequestTimeoutError` |

## Design constraints

- **Single-replica only.** Vehicle data cache, slowapi rate limiter, token store on local filesystem, and the background watcher loop all assume one process. Banner enforced in headers of `server.py` and `audi_connect/token_store.py`.
- **Budget.** Treat six upstream requests per hour as an estimate, not a guarantee. REST limits (30 reads and 5 actions per minute per route and IP) do not cap upstream fan-out. A 429 pauses the affected HTTP client for at least an hour, longer if Retry-After requires it. The optional watcher defaults to off and clamps positive intervals to at least 15 minutes.
- **Authentication.** See [session decisions](auth-lifecycle.md). Only the legacy password path parses HTML. Never share one session between processes.
- **Storage.** No database. Vehicle data, retry deadlines and operation tracking are process-local; only credentials persist.

### Reads and commands

[FastAPI](../server.py) coalesces concurrent reads by vehicle and data domain. Position and last-parked need position only; brief adds status; full status also requests trips where supported. The default data TTL is four hours; failed reads have a 15-minute backoff. Forbidden trips are suppressed for 24 hours per vehicle and trip type. Auth0 skips MBB trips. [Warning lights](../tests/test_warning_lights.py) reuse status: preserve `available`, `count`, `items` and `captured_at`. Missing data is not an observed zero.

Commands serialize submission per vehicle and domain, not the five-second confirmation delay. Success or uncertain transmission invalidates affected data. Only lock and stop operations allow up to three business attempts for eligible network or server failures. Never infer success from acceptance or resend because evidence is missing.

| Result | Evidence |
| --- | --- |
| sent | Submitted without verification |
| confirmed | New explicit matching observation |
| pending | New contradictory observation |
| sent_unconfirmed | Insufficient evidence or superseded command |

See [cache](../tests/test_server_cache.py), [concurrency](../tests/test_action_concurrency.py) and [confirmation](../tests/test_confirmations.py) tests.

### Shutdown order

The application cancels and joins its startup login and watcher before closing the HTTP session, even on exceptional exit. Shared region discovery survives a single reader cancellation but is stopped and awaited when its last reader leaves. Closing the client discards session-bound vehicles, data and action tracking.

### MBB command region

[GraphQL inventory](../audi_connect/client.py) uses a distinct US host, independently of [MBB region resolution](../audi_connect/endpoints.py). Auth0 forces level 1 for actions. CARIAD sends the S-PIN in the HTTPS JSON body; never log it. MBB level 0 uses a rolesrights challenge, a SHA-512 S-PIN proof and an rlu_v1 security token. Some EVs lack rlu_v1; a 403 does not justify retrying or switching protocols. See [action tests](../tests/test_actions.py).

Legacy lock and unlock resolve the MBB write region once per attempt. A temporary fallback stays fixed for the challenge, exchange and final command, but is not cached for the next transaction.
