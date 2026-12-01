# OAuth flow

## Browser Auth0 login (2026-12-01)

[majd's upstream PR #905](https://github.com/audiconnect/audi_connect_ha/pull/905),
released in [v2.5.2 on November 10](https://github.com/audiconnect/audi_connect_ha/releases/tag/v2.5.2),
provides a browser PKCE flow for Europe and Canada. Q4 owners reported successful
[2024 authentication](https://github.com/audiconnect/audi_connect_ha/issues/903#issuecomment-6727101533)
and [2022 battery/preheating access](https://github.com/audiconnect/audi_connect_ha/issues/903#issuecomment-6829953191).
Those upstream reports do not establish that every feature works on every car.
Attribution and the upstream MIT notice are in [NOTICE.md](../NOTICE.md).

1. Fetch the anonymous Audi markets/config documents and production Android client ID.
2. Generate a fresh PKCE S256 verifier and random OAuth state locally.
3. Open `https://group.identity.vwgroup.io/authorize` in the user's browser with
   audience `https://api.cariad.com`, scope `openid profile offline_access`, and
   registered redirect `http://localhost:8080/myaudi-callback`.
4. A loopback-only receiver validates state, destination, age and single use,
   then clears the authorization code from the visible address via a redirect.
   No callback access logs are enabled.
5. Exchange the code once at `https://group.identity.vwgroup.io/oauth/token`
   with its verifier. Persist the credentials before fetching the vehicle list.
6. Use the access token directly at CARIAD and Audi GraphQL. Refresh only at
   the Auth0 endpoint; never send an Auth0 refresh token to IDK, AZS or MBB.

Run `python main.py -c BE login --read-once` on the same computer as the browser.
`--no-browser` prints the authorization link. The receiver waits ten minutes;
there is no automatic new login or code-exchange retry. `--bind-loopback ::1`
can use IPv6 when IPv4 port 8080 is occupied, but first verify that the browser's
`http://localhost:8080/done` reaches the pending myAudi receiver. The redirect
hostname/port remains unchanged. Never bind this receiver to the LAN.

The optional one-shot read requests the vehicle list and then one selective
status response; it sends no vehicle commands or wake-up request. The server
uses only a provisioned session. Legacy trips are skipped with Auth0; modern
remote actions still depend on vehicle capability and have not been established
by the authentication tests. Historical investigations follow below.


### Live validation on 2026-12-01

A browser sign-in created an Auth0 session, persisted with mode 0600. The first
vehicle-list response included `INTERNAL_SERVER_ERROR` for optional `vehicle.core`
and `mappingVin` fields. The client now accepts this specific partial-metadata
case when the vehicle VIN list is usable, and handles null model metadata.
Unusable lists and other backend errors preserve the session without triggering
an unnecessary token refresh; explicit authorization errors still fail.

Reusing the saved session then succeeded with one GraphQL read and one CARIAD
selective-status read on an EU Q4 e-tron. Access, charging, measurements and
climatisation data were present. No refresh, vehicle command, wake-up, GPS fetch
or background polling was performed in this check. Cloud telemetry retains the
car's capture timestamp; successful retrieval does not mean the car just updated.
Live long-term renewal and remote actions remain unverified; offline tests cover
renewal and rotation behavior.

## EU login status (2026-10-01)

Historical diagnosis: on 2026-10-01 no verified new EU login was available.
At that time the client tried the device grant; this is superseded by the
Auth0 path above. The low-level device-grant implementation remains available
for diagnostics, but `AudiAuth.login()` no longer starts it for EU/Canada.

The EU request uses `idkClientIDAndroidLive` from the market configuration, or
`09b6cbec-cd19-4589-82fd-363dfa8c24da@apps_vw-dilab_com` as fallback. It posts
`client_id` and `scope` to the discovered `device_authorization_endpoint`, or
`https://identity.vwgroup.io/oidc/v1/device_authorization` as fallback.
Audi/VW has returned HTTP 403 with `unauthorized_client` and
`client is not allowed to use the device_code grant` for this exact client.
This is a refusal of the client's grant **before user authentication**; no
verification URL/code can be shown. It does not establish that the username,
password, S-PIN, country configuration, or vehicle API level is wrong.

The library raises `DeviceGrantRejectedError` (an `AuthenticationError`
subclass) for `unauthorized_client` at this step. Its message identifies the
grant refusal and includes the server's error description when present. The
CLI shows this diagnosis and explains the limitations instead of asking users
to change credentials. Other authentication errors retain their own reason.

- Keep `~/.audi_connect_tokens.json` and its persisted refresh tokens. The
  separate refresh-token grant is still reported working for existing sessions;
  refresh uses a separate grant; transient failures preserve the session and rotated tokens are checkpointed. It cannot create a session without
  an existing valid token, and tokens can still expire or be revoked.
- Do not force the old EU password flow: its authorization-code exchange is
  blocked by Play Integrity attestation (`invalid assertion headers`).
- Some upstream reports describe intermittent success; this is not a reliable
  workaround. The old device implementation is retained for explicit diagnostics.
  The client does not automatically retry this refusal or switch login flows.

Upstream evidence checked on 2026-10-01:

- [audi_connect_ha #846](https://github.com/audiconnect/audi_connect_ha/issues/846)
  reproduces the same 403/client ID and documents working persisted sessions.
  Its closure on 2026-09-28 does **not** establish a repaired device grant.
- [#842](https://github.com/audiconnect/audi_connect_ha/issues/842) describes an
  Auth0 interactive PKCE provider behind a server flag, without a device flow.
  Whether a usable non-app browser flow is exempt from attestation remains
  unresolved; this is not a validated replacement we can port.
- [Upstream authentication code at 1ca3b82](https://github.com/audiconnect/audi_connect_ha/blob/1ca3b82c4b95f9fc81d661107ebe44f02e64429e/custom_components/audiconnect/audi_services.py)
  still requests the IDK device grant and restores sessions via refresh tokens.
- #846 also reports Audi support through
  [VWGroup-Connect's EU Data Act integration](https://github.com/its-me-prash/vwgroup-connect-ha).
  That is a separate data source, not a way to obtain this API's IDK/AZS/MBB
  session. Reports describe read-only data, 15-minute updates, a different
  entity set and sometimes empty continuous feeds on new cars. It is not a
  replacement for remote lock/unlock or a guaranteed complete data feed.

## Follow-up diagnosis (2026-10-08)

The deployed image was verified against its published digest. Its process and
persistent token volume are healthy, but no saved session exists. The single
startup device authorization request received `unauthorized_client`; the server
then stopped further login attempts. `/health` remains 200 and `/ready` remains
503. These probes do not call Audi.

Five anonymous configuration GETs (markets, DE and BE market configuration,
IDK discovery, Auth0 discovery) were made with no retries or account credentials:

- DE and BE publish the same production IDK discovery and Audi proxy URLs.
- Neither market payload includes `idkClientIDAndroidLive`, so this client uses
  its documented fallback client ID.
- IDK discovery advertises device-grant support in general, but no device
  authorization endpoint. General grant support does not authorize our client;
  its device request is explicitly refused.
- The Auth0 discovery URL discussed upstream returned HTTP 400. This alone
  establishes neither a usable browser flow nor the reason for that response.

The inspection also found two discovery defects: the code ignored the market's
production discovery URL, and required the unrelated `authorizationServerBaseURLLive`
key before using `myAudiAuthorizationServerProxyServiceURLProduction`. Both are
corrected with a mocked regression for URL rotation. The published DE/BE URLs
currently match the previous defaults, so this does not resolve the observed
device-grant refusal.

[VWGroup Connect PR #1728](https://github.com/its-me-prash/vwgroup-connect-ha/pull/1728),
merged on October 4, explicitly removes stale claims that Audi device login still
works. It also identifies alternative client IDs as unverified, rather than a
reason to cycle through them on a user's account. The
[maintainer's account test](https://github.com/its-me-prash/vwgroup-connect-ha/issues/1364#issuecomment-5570482595)
reports the app-attestation barrier for new Audi sessions and no replacement
remote-command path for the Q4 e-tron/MEB platform.

### Other GitHub projects checked

| Project | Evidence | Relevance to this refusal |
| --- | --- | --- |
| ioBroker VW Connect | [Issue #451](https://github.com/TA2k/ioBroker.vw-connect/issues/451) reproduces the Audi device-flow 403 and repeated restarts. [v0.9.11 notes](https://github.com/TA2k/ioBroker.vw-connect#0911-2026-09-23) disable classic Audi login. | Its update stops the dead login and uses Data Act/Tibber; it does not reopen the grant. |
| CarConnectivity Audi | [Issue #32](https://github.com/acfischer42/CarConnectivity-connector-audi/issues/32) reproduces `invalid assertion headers`. [PR #33](https://github.com/acfischer42/CarConnectivity-connector-audi/pull/33), still open, switches to device authorization. | Reported successful validations end on September 1, before later refusal reports. This is the same grant already implemented here, not a current independent replacement. |
| evcc | [PR #30364](https://github.com/evcc-io/evcc/pull/30364), merged May 31, routes Audi to Data Act. [PR #30549](https://github.com/evcc-io/evcc/pull/30549), merged June 21, removes the old Audi implementation. | An Audi template working in current evcc does not demonstrate that the native myAudi API login works. |
| Audi Connect HA / VWGroup Connect | [#842](https://github.com/audiconnect/audi_connect_ha/issues/842), [#1364](https://github.com/its-me-prash/vwgroup-connect-ha/issues/1364), and the October 4 correction above. | Existing refresh sessions and new logins must be distinguished. No verified cold-login command path for an EU Q4 was found in these sources. |

Earlier fixes are dated evidence: ioBroker [#423](https://github.com/TA2k/ioBroker.vw-connect/issues/423)
was fixed in May with v0.8.7, while the September refusal in #451 required a
different response. Do not treat an old closed authentication issue as proof
that its workaround still applies. No new account login or vehicle command was
attempted during this follow-up investigation.

The [official EU Data Act portal](https://eu-data-act.drivesomethinggreater.com/)
is a separate read-only candidate. Its landing page currently warns that some
downloads contain `No Content Found`. Portal login, ownership/consent and actual
data delivery must be verified before treating it as a working fallback. It
does not supply the IDK/AZS/MBB session used by this service or restore commands.

## Why a 13-step flow

The password flow uses OAuth2/OIDC with PKCE and an HMAC-signed `X-QMAuth`
header, followed by token exchanges across three backends (IDK / AZS / MBB).
The code emulates the Android client (`X-App-Version: 4.31.0`). This header does
not satisfy EU Play Integrity requirements. The diagram below describes the
password path retained for US/CA/CN. In EU, device authorization/polling replaces
steps 4–9 when allowed; both paths share discovery (1–3) and session setup
(10–13). Each numbered step is annotated in `audi_connect/oauth.py`.

## Sequence diagram

```mermaid
sequenceDiagram
    participant C as Client (us)
    participant CFG as content.app.my.audi.com
    participant CARIAD as bff.cariad.digital
    participant IDK as identity.vwgroup.io
    participant AZS as authorization_server (CARIAD /login/v1/audi)
    participant MBB as mbboauth-1d.prd.ece.vwg-connect.com

    C->>CFG: 1. GET /service/mobileapp/configurations/markets
    CFG-->>C: country/language map
    C->>CFG: 2. GET /service/mobileapp/configurations/market/{c}/{l}?v=4.23.1
    CFG-->>C: client_id, AZS URL, MBB URL
    C->>CARIAD: 3. GET /login/v1/idk/openid-configuration
    CARIAD-->>C: authorization_endpoint, token_endpoint
    Note over C: 4. PKCE generate (code_verifier + S256 code_challenge)
    C->>IDK: 5. GET /oidc/v1/authorize?... (login page)
    IDK-->>C: HTML form (email)
    C->>IDK: 6. POST hidden form + email
    IDK-->>C: HTML form (password) with hmac field
    C->>IDK: 7. POST hidden form + password (+ hmac)
    IDK-->>C: 302 → next URL
    C->>IDK: 8. GET → GET → GET (chain of 3 redirects, manual)
    IDK-->>C: 302 Location: myaudi:///?code=...
    C->>CARIAD: 9. POST /login/v1/idk/token (X-QMAuth header)
    CARIAD-->>C: bearer_token (IDK) — access_token + id_token + refresh_token
    C->>AZS: 10. POST {AZS}/token (grant_type=id_token)
    AZS-->>C: audi_token (AZS)
    C->>MBB: 11. POST /mobile/register/v1
    MBB-->>C: xclient_id
    C->>MBB: 12. POST /mobile/oauth2/v1/token (grant_type=id_token)
    MBB-->>C: mbb_oauth_token (refresh_token + access_token)
    C->>MBB: 13. POST /mobile/oauth2/v1/token (grant_type=refresh_token)
    MBB-->>C: vw_token (final MBB access_token)
```

## Step-by-step reference

All step numbers match the `# Step N:` comments in [audi_connect/oauth.py](../audi_connect/oauth.py).

### 1. Market configuration

- **Endpoint**: `GET https://content.app.my.audi.com/service/mobileapp/configurations/markets`
- **Purpose**: list of supported countries with their default language. Used to validate `AUDI_COUNTRY` and pick the language sent in subsequent requests.
- **Response**: JSON, navigated via `markets_json["countries"]["countrySpecifications"][country]["defaultLanguage"]`.
- **Implemented at**: `oauth.py:100-115`.

### 2. Dynamic config

- **Endpoint**: `GET https://content.app.my.audi.com/service/mobileapp/configurations/market/{country}/{language}?v=4.23.1`
- **Purpose**: per-country IDK client_id, AZS base URL, MBB OAuth base URL. Falls back to hard-coded defaults if the keys are absent.
- **Response keys looked up**: `idkClientIDAndroidLive`, `myAudiAuthorizationServerProxyServiceURLProduction`, `mbbOAuthBaseURLLive`.
- **Implemented at**: `oauth.py:117-138`.

### 3. OpenID discovery

- **Endpoint**: `GET https://emea.bff.cariad.digital/login/v1/idk/openid-configuration` (or `na.bff.cariad.digital` for `US`)
- **Purpose**: standard OIDC discovery — pulls `authorization_endpoint` and `token_endpoint`.
- **Implemented at**: `oauth.py:139-150`.

### 4. PKCE challenge

- **No HTTP call.** Generate `code_verifier` from 32 random bytes, base64-urlsafe encoded; derive `code_challenge` as `SHA-256(code_verifier)` base64-urlsafe encoded. Method `S256`. Plus `state` and `nonce` UUIDs.
- **Implemented at**: `oauth.py:151-165`.

### 5. Authorize / login page

- **Endpoint**: `GET {authorization_endpoint}` (typically `https://identity.vwgroup.io/oidc/v1/authorize`) with query params: `response_type=code`, `client_id`, `redirect_uri=myaudi:///`, `scope` (long list including `mbb openid profile vin email phone …`), `state`, `nonce`, `prompt=login`, `code_challenge`, `code_challenge_method=S256`, `ui_locales=de-de de`.
- **Response**: HTML login form. We keep the cookies for the next step.
- **Implemented at**: `oauth.py:166-191`.

### 6. Submit email

- **Endpoint**: `POST` to the URL extracted from the login form's `<form action=…>`.
- **Payload**: all hidden inputs from the previous HTML + `email`.
- **Response**: HTML password form (with an `hmac` value embedded as JS literal we extract via regex).
- **Implemented at**: `oauth.py:192-202`.

### 7. Submit password

- **Endpoint**: same form action, with `identifier` rewritten to `authenticate` in the path.
- **Payload**: same hidden inputs + `hmac` (extracted via regex from the email-step HTML) + `password`.
- **Response**: 302 redirect with `Location` header pointing to the next URL in the auth chain.
- **Implemented at**: `oauth.py:203-221`.

### 8. Follow redirect chain

- **Endpoints**: three sequential `GET` calls, each one following the `Location` header of the previous, with `allow_redirects=False`. The third response's `Location` is the final `myaudi:///?code=…&state=…` URL.
- **Implemented at**: `oauth.py:222-244`. We then parse the authorization code out of the synthetic `myaudi:///` URL.

### 9. Exchange code for IDK bearer token

- **Endpoint**: `POST {token_endpoint}` (typically `https://emea.bff.cariad.digital/login/v1/idk/token`)
- **Headers**: `X-QMAuth: v1:01da27b0:<HMAC>` (see below), `Content-Type: application/x-www-form-urlencoded`.
- **Payload**: `grant_type=authorization_code`, `code`, `redirect_uri=myaudi:///`, `response_type=token id_token`, `client_id`, `code_verifier`.
- **Response**: `bearer_token_json` containing `access_token` (IDK bearer), `id_token`, `refresh_token`.
- **Implemented at**: `oauth.py:245-268`.

### 10. AZS (Audi) token exchange

- **Endpoint**: `POST {authorization_server_base_url}/token` (typically `https://emea.bff.cariad.digital/login/v1/audi/token`)
- **Headers**: `X-App-Name: myAudi`, `X-App-Version: 4.31.0`, `Content-Type: application/json`.
- **Payload**: `{token: bearer_token.access_token, grant_type: "id_token", stage: "live", config: "myaudi"}`.
- **Response**: `audi_token` — used later for the GraphQL vehicle list.
- **Implemented at**: `oauth.py:269-291`.

### 11. Register MBB OAuth client

- **Endpoint**: `POST {mbb_oauth_base_url}/mobile/register/v1` (typically `https://mbboauth-1d.prd.ece.vwg-connect.com/mbbcoauth/mobile/register/v1`)
- **Payload**: hard-coded device fingerprint emulating a Samsung Galaxy A40: `{client_name: "SM-A405FN", platform: "google", client_brand: "Audi", appName: "myAudi", appVersion: "4.31.0", appId: "de.myaudi.mobile.assistant"}`.
- **Response**: `xclient_id` — used as `X-Client-ID` header on every subsequent legacy MBB call. We also keep the response cookies for step 13.
- **Implemented at**: `oauth.py:292-315`.

### 12. MBB OAuth token (initial)

- **Endpoint**: `POST {mbb_oauth_base_url}/mobile/oauth2/v1/token`
- **Headers**: `X-Client-ID: {xclient_id}`, `Content-Type: application/x-www-form-urlencoded`.
- **Payload**: `grant_type=id_token`, `token={IDK id_token}`, `scope=sc2:fal`.
- **Response**: `mbb_oauth_token` — keep the `refresh_token`, the `access_token` here is short-lived and replaced in step 13.
- **Implemented at**: `oauth.py:316-340`.

### 13. MBB token refresh (immediate)

- **Endpoint**: same `POST {mbb_oauth_base_url}/mobile/oauth2/v1/token`
- **Payload**: `grant_type=refresh_token`, `token={mbb_oauth_token.refresh_token}`, `scope=sc2:fal`.
- **Cookies**: those from step 11 are passed through.
- **Response**: `vw_token` — the actual MBB access token used by `client.py` and `actions.py` for legacy MBB calls (trips, lock/unlock, legacy climate). The Android app does this immediate refresh-after-grant so we mirror it.
- **Implemented at**: `oauth.py:341-358`.

## HMAC X-QMAuth

The `X-QMAuth` header is required on token-exchange calls (step 9). It is computed as:

```
gmtime_100sec = int(now_utc_unix / 100)
xqmauth_val   = HMAC-SHA256(secret, str(gmtime_100sec).encode("ascii"))
header        = "v1:01da27b0:" + hexdigest(xqmauth_val)
```

Where `secret` is a 32-byte array extracted from the myAudi Android APK v4.31.0. It is a static literal in `audi_connect/oauth.py` (`xqmauth_secret`), encoded in two's-complement-ish form (`256 - n` for negative bytes).

The 100-second window means a single computed value is valid for roughly 100 seconds, which is enough slack for clock drift and slow networks. Any rotation of the secret upstream (Audi rebuilding the APK with a new key) breaks every install of every client emulating the app, including ours, until the new secret is extracted and shipped.

## Token types produced

| Token | Source | Used for | Lifetime | Refreshable |
|---|---|---|---|---|
| `bearer_token` (IDK) | step 9 | CARIAD selectivestatus, parkingposition, climatisation, auxiliaryheating | ~1h | yes — refresh via step 9 with `grant_type=refresh_token` |
| `audi_token` (AZS) | step 10 | Audi GraphQL endpoint (vehicle list) | ~1h | yes — re-derived from a fresh IDK `id_token` via step 10 |
| `vw_token` (MBB) | step 13 | Legacy VW Group endpoints (trips, lock/unlock, legacy climate, home-region discovery) | ~1h | yes — `grant_type=refresh_token` against the MBB token endpoint |

`AudiAuth.refresh_tokens()` (in `audi_connect/auth.py`) refreshes all three in 3 upstream calls — see [auth-lifecycle.md](auth-lifecycle.md).

## Failure modes

- **HTML form structure changes upstream** → `BeautifulSoup` parsing breaks, login dies at step 6 or 7. Symptom: `KeyError` on a hidden input name or empty `regex_res` for the `hmac` field.
- **EU device grant refused** → `unauthorized_client` before user sign-in. See the status above; credential changes do not fix the client's grant permission.
- **EU attestation enforcement** → password step 9 returns `invalid assertion headers`. Updating the HMAC secret alone does not supply Play Integrity attestation.
- **Captcha or MFA challenge inserted** → the password POST returns extra hidden fields or a different form. Flow stalls without a clear error.
- **Audi rate limit hit** → 429 with a Retry-After header, or in worse cases the account is locked for hours and the official myAudi app also fails to log in. The conservative request defaults exist precisely to avoid this.
- **Refresh token revoked** (password change or session terminated in myAudi app) → `refresh_tokens()` fails, `ensure_auth()` falls back to a full login, which may be blocked in EU. Track via `audi_auth_refresh_total{result="refresh_failure"}` in Prometheus.

For the safeguards added after PR #63 and community evidence checked on 2026-10-08, see [request policy](request-policy.md).
