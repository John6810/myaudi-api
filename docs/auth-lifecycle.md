# Auth lifecycle

How tokens are obtained, cached, refreshed, and re-used across the three caching layers in this project.

## Three layers of caching/refresh

1. **In-memory tokens** — held by an `AudiAuth` instance as a single `OAuthState` (frozen dataclass with 10 fields: bearer_token, audi_token, vw_token, mbb_oauth_token, xclient_id, client_id, token_endpoint, authorization_server_base_url, mbb_oauth_base_url, language). Lives for the duration of the process.
2. **Filesystem token cache** — [TokenStore](../audi_connect/token_store.py) retains refresh credentials for up to 30 days, independently of access token lifetimes. Unix file mode: `0600`.
3. **Server-side refresh interval** — The 45-minute interval includes time spent in the disk cache. On restore, the server checks the saved timestamp and requests a refresh immediately if the deadline has passed. A token restored at age 20 minutes has 25 minutes left before the next refresh is due. The server measures elapsed time with a monotonic clock. Protected requests and watcher cycles trigger renewal on demand.

## Token state machine

```mermaid
stateDiagram-v2
    [*] --> Unauthenticated
    Unauthenticated --> Authenticating: ensure_auth()
    Authenticating --> Authenticated: login() success
    Authenticating --> Unauthenticated: login() failure
    Authenticated --> NeedsRefresh: 45 min elapsed
    NeedsRefresh --> Refreshing: ensure_auth() called
    Refreshing --> Authenticated: refresh_tokens() success
    Refreshing --> Authenticating: missing grant or explicit refresh rejection
    Refreshing --> NeedsRefresh: temporary failure (keep cache)
    Authenticated --> [*]: shutdown
```

## Restore and refresh decisions

- A restored session refreshes stale credentials, then validates the vehicle list.
  At the REST deadline, a missing refresh grant requires a fresh login.
  The existing cache stays on disk until replacement succeeds.
  A 401 or GraphQL `UNAUTHENTICATED` on a previously fresh session triggers
  one forced refresh and one validation retry. A timeout, 429 or 5xx does not.
- Only a structured `invalid_grant` on an MBB or IDK refresh request (400/401)
  discards the session and requests a new login. AZS uses a different grant.
  European accounts may need operator approval; US/CA/CN use the password flow.
- A successful periodic refresh costs three requests and does not reload the
  vehicle list. The service advances its timestamp only after success.
- After a temporary refresh failure or a failed login, the server waits
  15 minutes before allowing another attempt. Protected requests return 503
  immediately during that window. The watcher skips the cycle. Both share
  one monotonic deadline in memory. The first request or watcher cycle after
  the deadline retries. Restarting the process clears this cooldown.
- `/ready` returns 503 during the cooldown. If the session is still authenticated,
  it returns 200 at the deadline so that a request can trigger recovery even
  with the watcher disabled. Probes never initiate authentication. A failed
  login leaves the service unready until authentication succeeds.
- The on-disk snapshot is replaced only once all three refresh responses are
  usable. Refresh POSTs are not replayed after a lost response. If the issuer
  already rotated a grant before a later step failed, the preserved snapshot
  may still require reapproval on a subsequent explicit rejection.

## Operational notes

- Before first European server sign-in, [initialize the session privately with the CLI](oauth-flow.md#device-authorization-europe). No approval code or URL is provided in logs. Restrict access to server logs and the writable home directory. A replacement container without persistent storage may require new approval.
- The token store replaces the previous snapshot atomically after writing a private temporary file in the same directory. This does not coordinate concurrent writers; keep a single replica.
- Monitor `audi_auth_refresh_total{result}` for refresh and login failures. The count depends on activity. Repeated transient failures do not justify clearing the cache.

## Long-running CLI surveillance

Before each poll the CLI checks the restored session age plus monotonic elapsed time. It refreshes after 45 minutes or earlier if a telemetry token is within five minutes of expiry. A transient failure skips the poll and preserves the last reliable state until the next regular interval. A rejected or missing refresh grant triggers fresh login and fleet reconstruction. If login itself fails with an authentication error (including declined or expired device approval), the CLI stops rather than repeatedly requesting approval. A failed status read never replaces the comparison baseline.
