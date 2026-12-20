# Auth lifecycle

[OAuthState](../audi_connect/oauth_state.py) records the method (older snapshots default to `idk`). [TokenStore](../audi_connect/token_store.py) replaces a private file atomically, not under a cross-process lock. Its default 30-day age limit is neither an access-token lifetime nor the vehicle cache TTL. Keep one writer, a private home (0700) and file (0600) on Unix. Never inspect credentials or roll back a rotation.

## Auth0

- Explicit [browser login](oauth-flow.md) is available outside US/CN, including Canada. Market configuration, PKCE, one local callback with state validation (600 seconds) and one code exchange precede persistence. Inventory follows the save, so inventory failure does not justify another exchange.
- Ordinary CLI commands select strict mode with incomplete legacy credentials in eligible markets or with `AUDI_AUTH0_ONLY=1`. The server requires the explicit flag for strict mode. It never opens a browser. Startup itself can contact the provider even with the watcher off.
- [Restore](../audi_connect/auth.py) requires a usable Auth0 snapshot in strict mode. If due, renew once before inventory. A successful response without a replacement refresh token retains the prior grant. Persist rotation before adopting it. No inventory replay or legacy fallback in strict mode. Actions use API level 1; MBB trips are skipped.
- [Server](../server.py) serializes renewal on demand, accounting for saved age and monotonic elapsed time. The strict renewal deadline is at most 45 minutes, earlier for short lifetimes: subtract the smaller of five minutes and half the lifetime, with a one-second floor. A failed strict login or refresh exception blocks further authentication for the process; readiness returns 503. Do not retry by restarting. See [runbook](runbook.md).

Regression references: [sessions](../tests/test_auth0_session.py), [browser](../tests/test_browser_login.py).

## Legacy IDK session without strict mode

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

See [legacy grant selection](oauth-flow.md#legacy-flows) and [refresh tests](../tests/test_oauth_refresh.py). Never log or retrieve approval links from server logs.

## Long-running CLI surveillance

The CLI checks session age before polling. A failed read must not replace the last reliable comparison state. Strict mode does not turn a rejected grant into a new interactive login. The watcher is not an offline diagnostic tool.
