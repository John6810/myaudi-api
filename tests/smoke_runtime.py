"""Offline image check: pipe this file to python - save, then python - load."""

import os
import stat
import sys
from pathlib import Path


def block_network(event, args):
    if event.startswith("socket.") and event != "socket.gethostname":
        raise RuntimeError("Network access is forbidden in the runtime smoke test")


def check_volume(home):
    info = home.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 1000 or stat.S_IMODE(info.st_mode) != 0o700:
        raise RuntimeError("Expected a private 0700 home volume owned by UID 1000")


def check_image_environment():
    if os.environ.get("MYAUDI_SMOKE_TEST_HOME") or any(k.startswith("AUDI_") for k in os.environ):
        raise RuntimeError("Unexpected test override or Audi configuration in image")
    if sys.platform != "linux" or os.geteuid() != 1000:
        raise RuntimeError("Expected effective UID 1000 on Linux")


def main(mode, *, host=False):
    sys.addaudithook(block_network)
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    home = Path.home()
    # Only pytest supplies a temporary host directory. The image must work
    # without overriding its configured HOME or user.
    host_home = os.environ.get("MYAUDI_SMOKE_TEST_HOME")
    if host and host_home:
        assert home == Path(host_home) == Path(os.environ["USERPROFILE"])
    else:
        check_image_environment()
        assert home == Path("/data")
        check_volume(home)
    assert home == Path(os.environ["HOME"])

    import server
    from audi_connect.oauth_state import OAuthState
    from audi_connect.startup_probe import reserve_probe
    from audi_connect.token_store import DEFAULT_TOKEN_FILE, TokenStore

    assert server.app is not None
    assert server.TZ.key == "Europe/Paris"
    assert Path(DEFAULT_TOKEN_FILE).parent == home
    if not host:
        if mode == "save":
            reserve_probe()
        else:
            try:
                reserve_probe()
            except FileExistsError:
                pass
            else:
                raise RuntimeError("Probe reservation did not survive container replacement")
    state = OAuthState(
        bearer_token={"access_token": "fixture"}, audi_token={}, vw_token={},
        mbb_oauth_token={}, xclient_id="fixture", client_id="fixture",
        token_endpoint="https://example.invalid/token",
        authorization_server_base_url="https://example.invalid",
        mbb_oauth_base_url="https://example.invalid", language="fr",
    )
    # Never use the default cache. An exclusive directory prevents overwriting
    # an earlier run; only reload the exact fixture created by the save step.
    folder = home / ".myaudi-runtime-smoke"
    path = folder / "fixture.json"
    marker = folder / "saved"
    store = TokenStore(str(path))
    if mode == "save":
        folder.mkdir(mode=0o700, exist_ok=False)
        store.save(state)
    if folder.is_symlink() or folder.resolve() != home.resolve() / folder.name:
        raise RuntimeError("Unexpected smoke directory")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise RuntimeError("Expected a private smoke fixture")
    if sys.platform == "linux":
        assert stat.S_IMODE(info.st_mode) == 0o600
        assert info.st_uid == os.getuid()
    identity = f"{info.st_ino}:{info.st_size}:{info.st_mtime_ns}"
    if mode == "save":
        with marker.open("x", encoding="ascii") as output:
            output.write(identity)
    else:
        if not stat.S_ISREG(marker.lstat().st_mode) or marker.read_text("ascii") != identity:
            raise RuntimeError("Refusing to load an unknown fixture")
        restored = store.load()
        assert restored is not None and OAuthState.from_dict(restored) == state


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Runtime checks require Python assertions")
    host = sys.argv[1:2] == ["--host-fixture"]
    if host:
        del sys.argv[1]
    if sys.argv[1:] not in (["save"], ["load"]):
        raise SystemExit("Usage: python - save|load")
    main(sys.argv[1], host=host)
