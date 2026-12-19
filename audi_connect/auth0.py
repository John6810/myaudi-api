"""myAudi browser OAuth/PKCE, based on majd's audi_connect_ha PR #905 (MIT).

See NOTICE.md. Tokens are issued/refreshed by Auth0 and used directly at
CARIAD/GraphQL; they must never be exchanged at legacy IDK/MBB endpoints.
"""
import base64
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import math
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit

from .exceptions import AuthenticationError, RefreshTokenRejected, TokenRefreshError
from .oauth import AudiOAuth
from .oauth_state import OAuthState

AUTHORIZE_URL = 'https://group.identity.vwgroup.io/authorize'
TOKEN_URL = 'https://group.identity.vwgroup.io/oauth/token'
REDIRECT_URI = 'http://localhost:8080/myaudi-callback'
AUDIENCE = 'https://api.cariad.com'
SCOPE = 'openid profile offline_access'


def uses_auth0(country):
    return (country or 'DE').upper() not in {'US', 'CN'}


@dataclass(repr=False)
class BrowserChallenge:
    client_id: str
    language: str
    country: str
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(48))
    state: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    created: float = field(default_factory=time.monotonic)
    consumed: bool = False
    exchanged: bool = False
    _accepted_code: str | None = field(default=None, init=False)

    @property
    def authorization_url(self):
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode('ascii')).digest()).decode().rstrip('=')
        return AUTHORIZE_URL + '?' + urlencode({
            'client_id': self.client_id, 'audience': AUDIENCE,
            'redirect_uri': REDIRECT_URI, 'response_type': 'code', 'scope': SCOPE,
            'code_challenge': challenge, 'code_challenge_method': 'S256',
            'state': self.state, 'ui_locales': f'{self.language}-{self.country.upper()}',
        })

    def accept_callback(self, url):
        if self.consumed or time.monotonic() - self.created >= 600:
            raise AuthenticationError('Browser login expired or already used; start a new login.')
        try:
            parsed = urlsplit(url)
            if (len(url) > 8192 or parsed.scheme != 'http' or parsed.hostname != 'localhost'
                    or parsed.port != 8080 or parsed.path != '/myaudi-callback'
                    or parsed.netloc != 'localhost:8080' or '#' in url):
                raise ValueError
            query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=16)
            states = query.get('state', [])
            if len(states) != 1 or not hmac.compare_digest(states[0], self.state):
                raise ValueError
            if 'error' in query:
                self.consumed = True
                raise AuthenticationError('Audi browser authorization was declined or failed.')
            codes = query.get('code', [])
            if len(codes) != 1 or not codes[0] or len(codes[0]) > 4096:
                raise ValueError
        except (ValueError, TypeError, UnicodeError):
            raise AuthenticationError('Invalid browser callback or mismatched login state.') from None
        self.consumed = True
        self._accepted_code = codes[0]
        return codes[0]


class AudiAuth0:
    def __init__(self, api, country=None):
        self.api = api
        self.country = country or 'DE'

    async def prepare(self):
        if not uses_auth0(self.country):
            raise AuthenticationError('Browser Auth0 login is supported for Europe and Canada.')
        config = await AudiOAuth(self.api, self.country)._fetch_login_config(discover_oidc=False)
        return BrowserChallenge(config['client_id'], config['language'], self.country)

    async def _token_request(self, data, refresh=False):
        error_class = TokenRefreshError if refresh else AuthenticationError
        try:
            response, body = await self.api.request(
                'POST', TOKEN_URL, urlencode(data),
                headers={'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded'},
                single_attempt=True, rsp_wtxt=True,
            )
            result = json.loads(body)
            if not isinstance(result, dict):
                raise ValueError
            if not 200 <= response.status < 300 or 'error' in result:
                if refresh and response.status in (400, 401) and result.get('error') == 'invalid_grant':
                    raise RefreshTokenRejected('Auth0 refresh token rejected; browser login required.')
                raise error_class(f'Auth0 token request failed (HTTP {response.status}); no automatic login attempted.')
            if not isinstance(result.get('access_token'), str) or not result['access_token']:
                raise ValueError
            if result.get('token_type', 'Bearer').lower() != 'bearer':
                raise ValueError
            expiry = float(result.get('expires_in', 0))
            if not math.isfinite(expiry) or expiry <= 0:
                raise ValueError
            result['expires_in'] = expiry
            if refresh and 'refresh_token' not in result:
                result['refresh_token'] = data['refresh_token']
            if not isinstance(result.get('refresh_token'), str) or not result['refresh_token']:
                raise ValueError
            # Discard ID-token/user claims: this client only needs the API credentials.
            return {k: result[k] for k in ('access_token', 'refresh_token', 'expires_in')}
        except (RefreshTokenRejected, error_class):
            raise
        except Exception:
            # Never include response bodies, callback URLs or exception payloads.
            raise error_class('Auth0 token exchange failed or returned an invalid response.') from None

    @staticmethod
    def state_from_token(token, client_id, language):
        return OAuthState(
            bearer_token=token, audi_token=dict(token), vw_token=dict(token),
            mbb_oauth_token={}, xclient_id=None, client_id=client_id,
            token_endpoint=TOKEN_URL, authorization_server_base_url='',
            mbb_oauth_base_url='', language=language, auth_method='auth0',
        )

    async def exchange(self, challenge, code):
        if (not challenge.consumed or not code or code != challenge._accepted_code
                or challenge.exchanged or time.monotonic() - challenge.created >= 600):
            raise AuthenticationError('Authorization code was not accepted or has already been exchanged.')
        challenge.exchanged = True
        challenge._accepted_code = None
        token = await self._token_request({
            'client_id': challenge.client_id, 'grant_type': 'authorization_code',
            'code': code, 'code_verifier': challenge.verifier, 'redirect_uri': REDIRECT_URI,
        })
        return self.state_from_token(token, challenge.client_id, challenge.language)

    async def refresh(self, state):
        refresh_token = state.bearer_token.get('refresh_token')
        if not refresh_token:
            raise RefreshTokenRejected('Missing Auth0 refresh token; browser login required.')
        token = await self._token_request({
            'client_id': state.client_id, 'grant_type': 'refresh_token',
            'refresh_token': refresh_token, 'audience': AUDIENCE, 'scope': SCOPE,
        }, refresh=True)
        return self.state_from_token(token, state.client_id, state.language)
