"""Tests for audi_connect.token_store module."""

import json
import os
import stat
import tempfile
import time
from pathlib import Path

import pytest

from audi_connect.oauth_state import OAuthState
from audi_connect.token_store import TokenStore


@pytest.fixture
def tmp_token_file():
    """Create a temporary file path for token storage."""
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    os.remove(path)  # Start clean
    yield path
    if os.path.exists(path):
        os.remove(path)


def _make_state() -> OAuthState:
    return OAuthState(
        bearer_token={"access_token": "bearer_abc", "refresh_token": "br_ref"},
        audi_token={"access_token": "audi_abc"},
        vw_token={"access_token": "vw_abc"},
        mbb_oauth_token={"refresh_token": "mbb_ref", "expires_in": 3600},
        xclient_id="xclient_123",
        client_id="client_456",
        token_endpoint="https://example.com/token",
        authorization_server_base_url="https://example.com/auth",
        mbb_oauth_base_url="https://example.com/mbb",
        language="fr",
    )


class TestTokenStore:
    def test_publish_only_complete_private_file(self, tmp_path, monkeypatch):
        target = tmp_path / "session.json"
        store = TokenStore(str(target))
        original_dump = json.dump
        writes = []

        def inspect_write(data, stream, **kwargs):
            pending = Path(stream.name)
            assert pending.parent == tmp_path
            assert pending != target
            if os.name == "posix":
                assert stat.S_IMODE(os.fstat(stream.fileno()).st_mode) == 0o600
            writes.append(target.exists())
            original_dump(data, stream, **kwargs)

        monkeypatch.setattr(json, "dump", inspect_write)
        store.save(_make_state())
        store.save(_make_state())
        assert writes == [False, True]
        assert list(tmp_path.iterdir()) == [target]
        if os.name == "posix":
            assert stat.S_IMODE(target.stat().st_mode) == 0o600

    @pytest.mark.parametrize("stage", ["write", "sync", "replace"])
    def test_failed_save_preserves_previous_cache(self, tmp_path, monkeypatch, caplog, stage):
        target = tmp_path / "session.json"
        store = TokenStore(str(target))
        store.save(_make_state())
        previous = target.read_bytes()

        def fail(*args, **kwargs):
            if stage == "write":
                args[1].write("{")
            raise OSError("private-error-marker")

        if stage == "write":
            monkeypatch.setattr(json, "dump", fail)
        else:
            monkeypatch.setattr(os, "fsync" if stage == "sync" else "replace", fail)
        store.save(_make_state())
        unchanged = target.read_bytes() == previous
        assert unchanged
        assert list(tmp_path.iterdir()) == [target]
        assert "Failed to save tokens" in caplog.text
        assert "private-error-marker" not in caplog.text

    def test_save_and_load(self, tmp_token_file):
        store = TokenStore(tmp_token_file)
        store.save(_make_state())

        loaded = store.load()
        assert loaded is not None
        assert loaded["bearer_token"]["access_token"] == "bearer_abc"
        assert loaded["xclient_id"] == "xclient_123"
        assert loaded["language"] == "fr"

    def test_load_nonexistent(self, tmp_token_file):
        store = TokenStore(tmp_token_file)
        assert store.load() is None

    def _age_file(self, path, seconds):
        """Rewrite saved_at so the stored tokens look `seconds` old."""
        with open(path, "r") as f:
            data = json.load(f)
        data["saved_at"] = time.time() - seconds
        with open(path, "w") as f:
            json.dump(data, f)

    def test_load_expired(self, tmp_token_file):
        store = TokenStore(tmp_token_file)
        store.save(_make_state())
        self._age_file(tmp_token_file, 7200)  # 2 hours ago

        assert store.load(max_age_seconds=3600) is None
        assert not os.path.exists(tmp_token_file)

    def test_load_default_survives_hours_old_cache(self, tmp_token_file):
        # Access tokens die after ~1h but the refresh tokens live for weeks —
        # a 2-day-old file must still load with defaults (EU device-code:
        # deleting it would force a manual re-approval).
        store = TokenStore(tmp_token_file)
        store.save(_make_state())
        self._age_file(tmp_token_file, 2 * 24 * 3600)  # 2 days ago

        loaded = store.load()
        assert loaded is not None
        assert loaded["bearer_token"]["refresh_token"] == "br_ref"

    def test_load_default_clears_ancient_cache(self, tmp_token_file):
        store = TokenStore(tmp_token_file)
        store.save(_make_state())
        self._age_file(tmp_token_file, 40 * 24 * 3600)  # 40 days ago

        assert store.load() is None
        assert not os.path.exists(tmp_token_file)

    def test_clear(self, tmp_token_file):
        store = TokenStore(tmp_token_file)
        store.save(_make_state())
        assert os.path.exists(tmp_token_file)

        store.clear()
        assert not os.path.exists(tmp_token_file)

    def test_clear_nonexistent(self, tmp_token_file):
        store = TokenStore(tmp_token_file)
        store.clear()  # Should not raise

    def test_load_corrupted_json(self, tmp_token_file):
        with open(tmp_token_file, "w") as f:
            f.write("not json{{{")
        store = TokenStore(tmp_token_file)
        assert store.load() is None
