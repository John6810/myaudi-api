"""Token persistence - save and load OAuth tokens to avoid re-authenticating every time."""

# Note: this store writes a single JSON file (default: ~/.audi_connect_tokens.json).
# Concurrent writers — including two replicas of the API server sharing a volume —
# can still overwrite newer tokens. The service is single-replica
# by design; do not change that without redesigning persistence.

import json
import logging
import os
import tempfile
import time
from pathlib import Path

from .oauth_state import OAuthState

_LOGGER = logging.getLogger(__name__)

DEFAULT_TOKEN_FILE = os.path.join(Path.home(), ".audi_connect_tokens.json")

# Access tokens only live ~1h, but the file also carries the refresh tokens,
# which live for weeks — and with the EU device-code flow, losing them costs a
# manual re-approval. So the file is kept generously long; stale access tokens
# are refreshed on restore (see AudiAuth.login), and the file is only dropped
# when it is old enough that the refresh tokens themselves are surely dead.
DEFAULT_MAX_AGE_SECONDS = 30 * 24 * 3600  # 30 days


class TokenStore:
    """Persists OAuth tokens to a JSON file for reuse across sessions."""

    def __init__(self, filepath: str = DEFAULT_TOKEN_FILE):
        self._filepath = filepath

    def save(self, state: OAuthState) -> None:
        """Save the OAuth state to disk.

        Adds a ``saved_at`` timestamp so :meth:`load` can enforce a max age.
        The on-disk JSON shape matches the pre-OAuthState format (10 token
        fields + ``saved_at``), so existing files migrate silently.
        """
        data = state.to_dict()
        data["saved_at"] = time.time()
        pending = None
        try:
            # Private from creation (0600 on POSIX), on the destination filesystem.
            # Windows requires the temporary handle to be closed before replacement.
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=Path(self._filepath).parent, delete=False,
            ) as f:
                pending = f.name
                json.dump(data, f, default=str)
                f.flush()
                os.fsync(f.fileno())
            os.replace(pending, self._filepath)
            pending = None
            _LOGGER.debug("Tokens saved")
        except OSError as e:
            if state.auth_method == "auth0":
                raise
            _LOGGER.warning("Failed to save tokens: %s", type(e).__name__)
        finally:
            if pending is not None:
                try:
                    Path(pending).unlink(missing_ok=True)
                except OSError as e:
                    _LOGGER.warning("Failed to remove temporary token file: %s", type(e).__name__)

    def load(self, max_age_seconds: int = DEFAULT_MAX_AGE_SECONDS, *, preserve: bool = False) -> dict | None:
        """Load tokens from disk if they exist and are not too old.

        The returned dict includes ``saved_at`` so callers can decide whether
        the access tokens are stale and need a refresh (AudiAuth does this on
        restore). The file is only cleared past ``max_age_seconds``, when the
        refresh tokens themselves are presumed dead — deleting it earlier would
        force a manual device-code re-approval on EU accounts.

        Args:
            max_age_seconds: Maximum age of saved tokens in seconds (default: 30 days).

        Returns:
            Token data dict or None if unavailable/expired.
        """
        if not os.path.exists(self._filepath):
            return None

        try:
            with open(self._filepath, "r") as f:
                data = json.load(f)

            saved_at = data.get("saved_at", 0)
            age = time.time() - saved_at

            if age > max_age_seconds:
                _LOGGER.debug("Saved tokens expired (age: %.0fs, max: %ds)", age, max_age_seconds)
                if not preserve and data.get("auth_method") != "auth0":
                    self.clear()
                return None

            _LOGGER.debug("Loaded tokens from %s (age: %.0fs)", self._filepath, age)
            return data

        except (OSError, json.JSONDecodeError, KeyError) as e:
            _LOGGER.warning("Failed to load tokens: %s", e)
            return None

    def clear(self) -> None:
        """Delete the saved token file."""
        try:
            if os.path.exists(self._filepath):
                os.remove(self._filepath)
                _LOGGER.debug("Token file removed: %s", self._filepath)
        except OSError as e:
            _LOGGER.warning("Failed to remove token file: %s", e)
