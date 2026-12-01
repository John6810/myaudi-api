# Auth lifecycle

## Session persistence

`AudiAuth` holds an `OAuthState` tagged with `auth_method`: `auth0` for browser
sessions, or `idk` for legacy files (also the default when the tag is absent). `TokenStore` persists that state to `AUDI_TOKEN_FILE` (default
`~/.audi_connect_tokens.json`) using
an owner-only temporary file and atomic replacement. The default maximum file
age is 30 days; access-token lifetimes are shorter. Keep this file across restarts.

A successful MBB or IDK refresh can rotate a refresh token before the next
exchange fails. Each rotation is checkpointed immediately. Checkpoints retain the
previous `saved_at`; only the complete refresh writes a fresh timestamp. Responses
that omit a new refresh token retain the existing one.

## Restore and refresh

1. Restore an eligible cache and refresh if its expiry gate requires it (Auth0
   access-token lifetime, or the legacy MBB lifetime, with a five-minute margin).
2. Validate the session by fetching the vehicle list once.
3. If a fresh-cache validation is rejected for authentication, force one token
   refresh to account for the shorter-lived AZS token, then validate once more.
4. Network errors, 429s and other transient failures preserve the token file and
   propagate. They do not trigger another refresh or full login in the same call.
5. An explicit `invalid_grant` on a refresh-token grant clears the rejected session
   and permits a full login. `invalid_grant` on the AZS exchange does not prove
   that a refresh token is invalid, so it also preserves the session.

The server normally refreshes every 45 minutes, on demand, or earlier when an
Auth0 token approaches expiry. A restart preserves the saved token age. Concurrent requests
share an authentication lock. After a transient failure it waits at least 15
minutes, or longer if the upstream 429 backoff is still active. The existing
vehicle list stays available for a successful incremental recovery. A full login
replaces the list and invalidates vehicle-data caching.

## EU/Canada browser sessions

New sessions require an explicit local `python main.py login`. A missing or
rejected EU/Canada session raises `BrowserLoginRequiredError`; the API server
blocks subsequent attempts until an operator provisions credentials and restarts
it. It does not try the old password or device-code grants.

Auth0 refresh uses one form-encoded request at the fixed Auth0 endpoint. A
rotated refresh token is saved immediately, atomically, before further API reads;
if the response omits a replacement refresh token, the previous one is retained.
Persistence failure stops unattended authentication instead of silently running
with an unsaved rotation. HTTP 400/401 `invalid_grant` is terminal; 5xx, rate
limits and malformed responses preserve the cache and follow the shared backoff.
Only one consumer may use a session file, including any copied file: a second
consumer can invalidate the first one's refresh token. Stop the local consumer
before handing the file to a server. See [provisioning](deployment.md#browser-session-provisioning).

Old IDK caches remain supported. Their separate rotation checkpoints described
above are unchanged. The low-level rejected device grant remains covered by
regression tests, but is no longer an automatic cold-start path. Provider
acceptance is separate from passing offline tests.

## Partial vehicle metadata

GraphQL may return usable VINs together with `INTERNAL_SERVER_ERROR` on optional
`vehicle` or `mappingVin` metadata. This case is accepted with a generic warning,
and null model fields are safe. Missing VINs, other error paths and unusable lists
fail without refreshing an otherwise valid token. Explicit authorization errors
remain eligible for the single forced refresh described above.

## Observability

`audi_auth_refresh_total` distinguishes login success/failure and incremental
refresh success/failure. `/ready` is unavailable after an auth failure. The data
cache only advances its successful-update timestamp after status reads succeed;
failed reads return 503 with `Retry-After`, rather than masquerading as fresh data.
