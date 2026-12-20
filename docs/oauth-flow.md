# Regional OAuth sign-in

## Interactive Auth0 sign-in for Europe and Canada

All live flows below require explicit operation-specific approval under [AGENTS.md](../AGENTS.md), including discovery, polling and any optional reads. Only run `python main.py -c BE login` when live access is intended. Replace BE with your country. Use a private terminal on the browser host. The CLI obtains market configuration, prepares a PKCE challenge and opens the browser. The callback at `http://localhost:8080/myaudi-callback` checks the state and accepts one code within ten minutes. The CLI exchanges it once and saves the session atomically before fetching the vehicle list. An inventory failure can therefore occur after a successful sign-in. Stop and review sanitized evidence; never open the session file or retry automatically.

Use `--no-browser` to show the private link in an interactive terminal or `--bind-loopback ::1` for IPv6. The default listener uses 127.0.0.1. Never forward the port or share URLs. The optional `--read-once` requests vehicle status for one vehicle after login. Select it with `--vin` before the subcommand when needed.

The CLI stores the session under `~/.audi_connect_tokens.json`. Without username/password, supported markets require that saved Auth0 session for ordinary commands. Set `AUDI_AUTH0_ONLY=1` to enforce the same rule with legacy credentials present. Server startup never launches the interactive receiver. Keep the server volume separate from local tests and avoid simultaneous writers.

### Recovering from a legacy rejection (Germany example)

If device authorization returns `unauthorized_client` before an approval link appears, the issuer refused the client, not the user's password. Forcing the password flow can instead fail with `invalid assertion headers` at token exchange. Do not retry either path, change the S-PIN or copy tokens from a phone.

1. Keep any working session. Do not overwrite an existing configuration just to switch modes. For a fresh installation, offline `setup` defaults to browser sign-in in DE, writes `AUDI_AUTH0_ONLY=1` and does not ask for the account password. It does not sign in.
2. Only if a new session is needed and live access is authorized, use `python main.py -c DE login` on a trusted computer with a local browser. For a headless Raspberry Pi or Docker host, the browser and CLI must still run on the same machine. Do not expose the callback port. Follow the private provisioning guidance below.
3. Use `AUDI_AUTH0_ONLY=1` on the consuming CLI, server or command-line sensor to prevent legacy fallback. A missing session then fails without starting device authorization. Inventory success does not prove status, future renewal or remote command support. Auth0 does not provide legacy MBB trips.

See [issue #62](https://github.com/John6810/myaudi-api/issues/62) and the [upstream Auth0 change](https://github.com/audiconnect/audi_connect_ha/pull/905). Their Home Assistant callback instructions do not apply to this CLI.

### What the endpoint evidence establishes

The [community inventory for #62](https://github.com/John6810/myaudi-api/issues/62#issuecomment-6439420736)
distinguishes 57 observed routes from 62 static candidates. Neither static
references nor a successful native-app request establish permission for another
client. Do not copy mobile credentials or replay captured traffic.

| Surface | Conclusion for this client |
|---|---|
| Vehicle list | GraphQL can return usable inventory alongside missing metadata. Listing is not proof of status access. |
| Selective status | HTTP 207 can carry partial results. Use the available domains; a missing warning report is unknown, not zero. No separate lamp request. |
| Lock and unlock | Auth0 selects the CARIAD access routes rather than MBB. Existing S-PIN requirements still apply. A transport acknowledgement is not proof of physical completion. |
| Climate and auxiliary heating | Simulated requests verify bearer selection and a single dispatch, not vehicle support, entitlement or outcome. |
| Honk and flash | A native-app observation is insufficient to add or test a new physical command. No new action is exposed. |

The [offline routing tests](../tests/test_auth0_session.py) cover all six existing
actions with a simulated Auth0 session even when the legacy API level is configured.
Never repeat an ambiguous command to obtain confirmation.

## Legacy flows

The legacy password and device paths use market configuration and OpenID discovery. [Region selection](../audi_connect/oauth.py) uses the password path for US, CA and CN and the device grant elsewhere. These paths converge at step 10. A legacy device grant may be refused even with valid credentials.

## Device authorization (Europe)

Legacy only; not an Auth0 recovery procedure.

1. **D1:** request a device code and a user-facing approval link. Follow the CLI prompt in a private, unrecorded terminal. The server and library log only a generic warning; they cannot be used to retrieve the link or code. Sign in through your browser and approve the request before the indicated deadline. Do not share the link, user code or logs.
2. **D2:** poll the token endpoint at the issuer’s interval. A `slow_down` response increases the interval. The deadline includes time spent presenting the prompt. Denial or expiration ends the attempt without a password fallback.
3. After approval, complete the shared AZS and MBB exchanges (steps 10–13). Protect and persist the process home so the next run can reuse the refresh credentials. The [disk cache](auth-lifecycle.md) is valid for up to 30 days from its last save, not for the lifetime of a single access token. A missing, expired or explicitly revoked grant can require approval again.

For a headless server, complete the first sign-in with the CLI from a trusted checkout outside CI. With the server stopped, securely provision the resulting session in its private writable home (`/data/.audi_connect_tokens.json` in Docker, owner UID 1000, home mode `0700`, file mode `0600`). Do not bake credentials into the image or capture terminal output. Repeat this private initialization if approval is required again; never run two writers against the same session cache.

## Password flow (US, CA and CN)

The sequence below describes the password path only. Device authorization replaces steps 4–9 and does not send the password-flow `X-QMAuth` header.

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
| `bearer_token` (IDK) | D2 or step 9 | CARIAD selectivestatus, parkingposition, climatisation, auxiliaryheating | ~1h | yes — refresh via step 9 with `grant_type=refresh_token` |
| `audi_token` (AZS) | step 10 | Audi GraphQL endpoint (vehicle list) | ~1h | yes — re-derived from a fresh IDK `id_token` via step 10 |
| `vw_token` (MBB) | step 13 | Legacy VW Group endpoints (trips, lock/unlock, legacy climate, home-region discovery) | ~1h | yes — `grant_type=refresh_token` against the MBB token endpoint |

`AudiAuth.refresh_tokens()` (in `audi_connect/auth.py`) refreshes all three in 3 upstream calls — see [auth-lifecycle.md](auth-lifecycle.md).

## Failure modes

- **HTML form structure changes upstream** → `BeautifulSoup` parsing breaks, login dies at step 6 or 7. Symptom: `KeyError` on a hidden input name or empty `regex_res` for the `hmac` field.
- **X-QMAuth secret rotation** → step 9 returns 401/403. This affects password sign-in, not device authorization.
- **Captcha or MFA challenge inserted** → the password POST returns extra hidden fields or a different form. Flow stalls without a clear error.
- **Audi rate limit hit** → 429 with a Retry-After header, or in worse cases the account is locked for hours and the official myAudi app also fails to log in. The `~6 req/h` budget defaults exist precisely to avoid this.
- **Refresh token explicitly rejected** → a structured `invalid_grant` on MBB or IDK renewal prompts fresh sign-in. Transient errors retain the saved session. Track via `audi_auth_refresh_total{result="refresh_failure"}` in Prometheus.
