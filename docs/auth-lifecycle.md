# Auth lifecycle

How tokens are obtained, cached, refreshed, and re-used across the three caching layers in this project.

## Three layers of caching/refresh

1. **In-memory tokens** — held by an `AudiAuth` instance as a single `OAuthState` (frozen dataclass with 10 fields: bearer_token, audi_token, vw_token, mbb_oauth_token, xclient_id, client_id, token_endpoint, authorization_server_base_url, mbb_oauth_base_url, language). Lives for the duration of the process.
2. **Filesystem token cache** — [TokenStore](../audi_connect/token_store.py) retains refresh credentials for up to 30 days, independently of access token lifetimes. Unix file mode: `0600`.
3. **Server-side refresh interval** — `server.py` declares `TOKEN_REFRESH_INTERVAL = 45 * 60` (45 minutes). Beyond this, `AudiClient._needs_refresh()` returns True and `ensure_auth()` is allowed to renew tokens. The 45-min budget sits comfortably under the 1-hour token lifetime so refreshes happen before tokens expire.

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
  A 401 or GraphQL `UNAUTHENTICATED` on a previously fresh session triggers
  one forced refresh and one validation retry. A timeout, 429 or 5xx does not.
- Only a structured `invalid_grant` on an MBB or IDK refresh request (400/401)
  discards the session and requests a new login. AZS uses a different grant.
  European accounts may need operator approval; US/CA/CN use the password flow.
- A successful periodic refresh costs three requests and does not reload the
  vehicle list. The service advances its timestamp only after success. On
  temporary failure a protected request returns 503; the next request can
  retry without clearing the stored credentials or prompting for consent.
- The on-disk snapshot is replaced only once all three refresh responses are
  usable. Refresh POSTs are not replayed after a lost response. If the issuer
  already rotated a grant before a later step failed, the preserved snapshot
  may still require reapproval on a subsequent explicit rejection.

## Operational notes

- Watch `audi_auth_refresh_total{result}` in Grafana. Healthy distribution over 24h with a single replica + active background watcher:
  - ~32 `refresh_success` (one every 45 min)
  - 0–1 `refresh_failure`
  - 1–2 `success` (fallback full login)
  - ~0 `failure` (only on Audi outage or rate-limit lockout)
- **Many `refresh_failure` falling through to login** → typically the password was changed in the myAudi app, or a session was revoked. Re-running `python main.py setup` and a one-shot login resolves it.
- **Many `failure` (login)** → captcha rolled out, IP block, or X-QMAuth secret was rotated upstream. The latter is the worst case and requires re-extracting the secret from a fresh APK.
- Repeated refresh failures may indicate service unavailability. Do not delete the cache as a first response.
