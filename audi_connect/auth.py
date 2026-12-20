"""Authentication coordinator for Audi Connect — manages tokens and delegates to client/actions."""

import logging
import time

from .actions import AudiVehicleActions
from .api import AudiAPI
from .auth0 import AudiAuth0, BrowserChallenge
from .client import AudiVehicleClient
from .endpoints import AudiEndpoints
from .exceptions import (
    AccessTokenRejected,
    AuthenticationError,
    RefreshTokenRejected,
    TokenRefreshError,
)
from .oauth import AudiOAuth, uses_device_code
from .oauth_state import OAuthState
from .token_store import TokenStore
from .utils import parse_int

_LOGGER = logging.getLogger(__name__)


class AudiAuth:
    """Manages Audi Connect authentication state and delegates to client/actions."""

    def __init__(self, api: AudiAPI, country: str, spin: str | None = None, api_level: int = 1, token_store: TokenStore | None = None):
        self._api = api
        self._country = country or "DE"
        self._language: str | None = None
        self._spin = spin
        self._api_level = api_level if api_level is not None else 0
        self._token_store = token_store or TokenStore()
        self._endpoints = AudiEndpoints(api, country=self._country, api_level=self._api_level)
        self._oauth = AudiOAuth(api, country)

        self._state: OAuthState | None = None
        self._restored_age_sec: int = 0  # age of cache-restored tokens (0 = fresh login)
        self._state_adopted_at = time.monotonic()

        # Delegates (created after login)
        self._client: AudiVehicleClient | None = None
        self._actions: AudiVehicleActions | None = None

    @property
    def client(self) -> AudiVehicleClient:
        if self._client is None:
            raise AuthenticationError("Not authenticated - call login() first")
        return self._client

    @property
    def actions(self) -> AudiVehicleActions:
        if self._actions is None:
            raise AuthenticationError("Not authenticated - call login() first")
        return self._actions

    @property
    def retry_after(self) -> float:
        """Seconds remaining on the current transport's rate limit."""
        return self._api.retry_after

    # --- Backwards-compat property proxies (read-only) ---
    # TODO: remove in a follow-up once external readers are gone.
    @property
    def vw_token(self) -> dict | None:
        return self._state.vw_token if self._state else None

    @property
    def audi_token(self) -> dict | None:
        return self._state.audi_token if self._state else None

    @property
    def mbb_oauth_token(self) -> dict | None:
        return self._state.mbb_oauth_token if self._state else None

    @property
    def xclient_id(self) -> str | None:
        return self._state.xclient_id if self._state else None

    def _set_state(self, state: OAuthState) -> None:
        """Adopt a new OAuth state and propagate to api and endpoints."""
        self._state = state
        self._state_adopted_at = time.monotonic()
        self._restored_age_sec = 0
        self._language = state.language
        self._api.set_xclient_id(state.xclient_id)

    def _build_delegates(self) -> None:
        """Create client and actions instances after successful auth."""
        assert self._state is not None
        self._endpoints.set_vw_token(self._state.vw_token)
        self._client = AudiVehicleClient(
            api=self._api,
            endpoints=self._endpoints,
            bearer_token=self._state.bearer_token,
            vw_token=self._state.vw_token,
            audi_token=self._state.audi_token,
            xclient_id=self._state.xclient_id,
            country=self._country,
            language=self._language,
            auth_method=self._state.auth_method,
            api_level=self._api_level,
        )
        self._actions = AudiVehicleActions(
            api=self._api,
            endpoints=self._endpoints,
            bearer_token=self._state.bearer_token,
            vw_token=self._state.vw_token,
            xclient_id=self._state.xclient_id,
            country=self._country,
            spin=self._spin,
            api_level=1 if self._state.auth_method == "auth0" else self._api_level,
        )

    # --- Convenience methods (delegate to client/actions) ---

    async def get_vehicle_list(self) -> list[dict]:
        return await self.client.get_vehicle_list()

    async def get_stored_vehicle_data(self, vin: str) -> dict:
        return await self.client.get_stored_vehicle_data(vin)

    async def get_stored_position(self, vin: str) -> dict | None:
        return await self.client.get_stored_position(vin)

    async def get_tripdata(self, vin: str, kind: str) -> dict:
        return await self.client.get_tripdata(vin, kind)

    async def set_vehicle_lock(self, vin: str, lock: bool) -> None:
        await self.actions.set_vehicle_lock(vin, lock)

    async def start_climate_control(self, vin: str, temp_c: float = 21.0) -> None:
        await self.actions.start_climate_control(vin, temp_c)

    async def stop_climate_control(self, vin: str) -> None:
        await self.actions.stop_climate_control(vin)

    async def start_preheater(self, vin: str, duration: int = 30) -> None:
        await self.actions.start_preheater(vin, duration)

    async def stop_preheater(self, vin: str) -> None:
        await self.actions.stop_preheater(vin)

    # --- Token persistence ---

    def _try_restore_tokens(self, *, auth0_only: bool = False) -> bool:
        """Try to restore tokens from cache. Returns True if successful.

        Records the cache age in ``_restored_age_sec`` so login() can refresh
        stale access tokens instead of falling back to a full (interactive on
        EU) login.
        """
        cached = self._token_store.load(preserve=True) if auth0_only else self._token_store.load()
        if auth0_only and (not isinstance(cached, dict) or cached.get("auth_method") != "auth0"):
            return False
        if cached is None:
            return False

        try:
            self._set_state(OAuthState.from_dict(cached))
            self._build_delegates()
            self._restored_age_sec = max(0, int(time.time() - cached.get("saved_at", 0)))
            _LOGGER.info("Restored tokens from cache (age: %ds)", self._restored_age_sec)
            return True
        except (KeyError, TypeError) as e:
            if cached.get("auth_method") == "auth0":
                raise AuthenticationError("Invalid persisted Auth0 session") from None
            _LOGGER.debug("Failed to restore cached tokens: %s", type(e).__name__)
            self._token_store.clear()
            return False

    def _save_tokens(self) -> None:
        """Persist current tokens to cache."""
        if self._state is not None:
            self._token_store.save(self._state)

    # --- Login ---

    async def login(
        self, user: str, password: str, on_verification=None, *,
        use_cache: bool = True, refresh_after: int | None = None, auth0_only: bool = False,
    ) -> list[dict]:
        """Full authentication flow. Uses cached tokens if available.

        For European regions this uses the device-code flow (Audi enforces Play
        Integrity attestation on the password flow there since July 2026), which
        requires a one-time manual approval; `on_verification` is called with the
        approval prompt details (see AudiOAuth.login_device_code). US/CA/CN keep
        the username/password flow.

        Returns the validated vehicle list (so callers can avoid an extra
        get_vehicle_list() round-trip; the list is fetched as part of token
        validation either way).
        """
        restored = use_cache and self._try_restore_tokens(auth0_only=auth0_only)
        if restored and self._state is not None and self._state.auth_method == "auth0":
            # Never fall back to another grant or replay a rejected inventory request.
            due = refresh_after is not None and self._restored_age_sec >= refresh_after
            await self.refresh_tokens(self._restored_age_sec, force=due)
            return await self.client.get_vehicle_list()
        if auth0_only:
            raise AuthenticationError("An existing Auth0 session is required")
        if restored:
            try:
                # The REST refresh deadline may precede the MBB expiry threshold.
                due = refresh_after is not None and self._restored_age_sec >= refresh_after
                refreshed = await self.refresh_tokens(self._restored_age_sec, force=due)
                # Without a usable grant an overdue cache would otherwise be
                # restored again on every request. Use the existing login path.
                if refreshed or not due:
                    try:
                        return await self.client.get_vehicle_list()
                    except AccessTokenRejected:
                        # AZS can expire before MBB. Retry validation only once.
                        if refreshed:
                            raise
                        if await self.refresh_tokens(self._restored_age_sec, force=True):
                            return await self.client.get_vehicle_list()
            except RefreshTokenRejected:
                _LOGGER.info("Refresh grant rejected; requesting a new session.")

        _LOGGER.info("Starting login to Audi Connect...")
        if uses_device_code(self._country):
            tokens = await self._oauth.login_device_code(on_verification=on_verification)
        else:
            tokens = await self._oauth.login(user, password)
        self._set_state(OAuthState.from_dict(tokens))
        self._build_delegates()
        self._save_tokens()
        _LOGGER.info("Login successful!")
        return await self.client.get_vehicle_list()

    def _reset_auth_state(self) -> None:
        """Drop cached tokens and delegates ahead of a fresh full login."""
        self._token_store.clear()
        self._state = None
        self._client = None
        self._actions = None

    @property
    def token_age_seconds(self) -> int:
        """Include time spent in the cache until a fresh token set is adopted."""
        return self._restored_age_sec + int(time.monotonic() - self._state_adopted_at)

    async def prepare_browser_login(self) -> BrowserChallenge:
        """Explicit local CLI sign-in only. Never used by server startup."""
        return await AudiAuth0(self._api, self._country).prepare()

    async def finish_browser_login(self, challenge: BrowserChallenge, code: str) -> list[dict]:
        state = await AudiAuth0(self._api, self._country).exchange(challenge, code)
        # Keep the new session even when vehicle discovery fails.
        self._token_store.save(state)
        self._set_state(state)
        self._build_delegates()
        return await self.client.get_vehicle_list()

    async def refresh_for_watch(self) -> bool:
        """Return whether the next CLI poll has a usable authentication context."""
        if self._state is None:
            return False
        age = self.token_age_seconds
        # AZS is only used for GraphQL vehicle discovery, not telemetry.
        refresh_at = 45 * 60
        for token in (self._state.bearer_token, self._state.vw_token, self._state.mbb_oauth_token):
            lifetime = parse_int(token.get("expires_in")) if token else None
            if lifetime is not None:
                refresh_at = min(refresh_at, lifetime - 5 * 60)
        if age < refresh_at:
            return True
        return await self.refresh_tokens(age, force=True)

    async def refresh_tokens(self, elapsed_sec: int, force: bool = False) -> bool:
        """Refresh all tokens if they are about to expire.

        Called by AudiClient.ensure_auth() before falling back to a
        full login. Costs 3 upstream round-trips (MBB + IDK + AZS)
        vs ~10 for a full login.

        ``force=True`` bypasses the freshness gate (which keys off the MBB
        expiry) — used when a restored session fails validation because a
        shorter-lived token (AZS, ~10min) already died.

        Returns True if a refresh actually happened, False if the
        existing tokens are still valid enough not to need refreshing.
        """
        if self._state is not None and self._state.auth_method == "auth0":
            if not force and elapsed_sec + 300 < self._state.bearer_token.get("expires_in", 0):
                return False
            rotated = await AudiAuth0(self._api).refresh(self._state)
            self._token_store.save(rotated)
            self._set_state(rotated)
            self._build_delegates()
            return True
        if self._state is None or self._state.mbb_oauth_token is None:
            return False
        if not self._state.mbb_oauth_token.get("refresh_token") or not self._state.bearer_token.get("refresh_token"):
            return False
        if not force:
            lifetime = parse_int(self._state.mbb_oauth_token.get("expires_in"))
            if lifetime is None or elapsed_sec + 5 * 60 < lifetime:
                return False

        try:
            _LOGGER.info("Refreshing tokens...")
            refreshed = await self._oauth.refresh_tokens(
                mbb_oauth_token=self._state.mbb_oauth_token,
                bearer_token=self._state.bearer_token,
                client_id=self._state.client_id,
                token_endpoint=self._state.token_endpoint,
                authorization_server_base_url=self._state.authorization_server_base_url,
                mbb_oauth_base_url=self._state.mbb_oauth_base_url,
                xclient_id=self._state.xclient_id,
            )
            self._set_state(self._state.with_refresh(refreshed))
            self._build_delegates()
            self._save_tokens()
            _LOGGER.info("Token refresh successful!")
            return True

        except RefreshTokenRejected:
            self._reset_auth_state()
            raise
        except TokenRefreshError:
            raise
        except Exception as e:
            raise TokenRefreshError("Token refresh failed (network or upstream error)") from e
