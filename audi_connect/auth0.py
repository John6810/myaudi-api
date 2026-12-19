"""Renew an existing Auth0 session. See NOTICE.md for attribution."""
import json
import math
from urllib.parse import urlencode

from .exceptions import RefreshTokenRejected, TokenRefreshError
from .oauth_state import OAuthState

TOKEN_URL = 'https://group.identity.vwgroup.io/oauth/token'
AUDIENCE = 'https://api.cariad.com'
SCOPE = 'openid profile offline_access'


class AudiAuth0:
    def __init__(self, api):
        self.api = api

    async def _token_request(self, data):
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
                if response.status in (400, 401) and result.get('error') == 'invalid_grant':
                    raise RefreshTokenRejected('Auth0 refresh token rejected; browser login required.')
                raise TokenRefreshError(f'Auth0 token request failed (HTTP {response.status}); no automatic login attempted.')
            if not isinstance(result.get('access_token'), str) or not result['access_token']:
                raise ValueError
            if result.get('token_type', 'Bearer').lower() != 'bearer':
                raise ValueError
            expiry = float(result.get('expires_in', 0))
            if not math.isfinite(expiry) or expiry <= 0:
                raise ValueError
            result['expires_in'] = expiry
            if 'refresh_token' not in result:
                result['refresh_token'] = data['refresh_token']
            if not isinstance(result.get('refresh_token'), str) or not result['refresh_token']:
                raise ValueError
            # Discard ID-token/user claims: this client only needs the API credentials.
            return {k: result[k] for k in ('access_token', 'refresh_token', 'expires_in')}
        except (RefreshTokenRejected, TokenRefreshError):
            raise
        except Exception:
            # Never include response bodies, callback URLs or exception payloads.
            raise TokenRefreshError('Auth0 token exchange failed or returned an invalid response.') from None

    @staticmethod
    def state_from_token(token, client_id, language):
        return OAuthState(
            bearer_token=token, audi_token=dict(token), vw_token=dict(token),
            mbb_oauth_token={}, xclient_id=None, client_id=client_id,
            token_endpoint=TOKEN_URL, authorization_server_base_url='',
            mbb_oauth_base_url='', language=language, auth_method='auth0',
        )

    async def refresh(self, state):
        refresh_token = state.bearer_token.get('refresh_token')
        if not refresh_token:
            raise RefreshTokenRejected('Missing Auth0 refresh token; browser login required.')
        token = await self._token_request({
            'client_id': state.client_id, 'grant_type': 'refresh_token',
            'refresh_token': refresh_token, 'audience': AUDIENCE, 'scope': SCOPE,
        })
        return self.state_from_token(token, state.client_id, state.language)
