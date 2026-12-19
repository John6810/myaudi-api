"""Exercise the image smoke script in separate, isolated host processes."""

import os
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def run_smoke(home, mode):
    script = Path(__file__).with_name("smoke_runtime.py")
    env = {key: value for key, value in os.environ.items() if not key.startswith("AUDI_")}
    env.update(
        HOME=str(home), USERPROFILE=str(home), MYAUDI_SMOKE_TEST_HOME=str(home),
        PYTHON_DOTENV_DISABLED="1", PYTHONDONTWRITEBYTECODE="1", TZ="Europe/Paris",
    )
    return subprocess.run(
        [sys.executable, "-", "--host-fixture", mode], input=script.read_bytes(), cwd=script.resolve().parents[1],
        env=env, capture_output=True, timeout=30, check=False,
    )


def test_runtime_persists_across_processes(tmp_path):
    for mode in ("save", "load"):
        result = run_smoke(tmp_path, mode)
        assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert not (tmp_path / ".audi_connect_tokens.json").exists()


def test_runtime_refuses_existing_fixture(tmp_path):
    folder = tmp_path / ".myaudi-runtime-smoke"
    folder.mkdir()
    fixture = folder / "fixture.json"
    fixture.write_text("unrelated", encoding="ascii")
    for mode in ("save", "load"):
        assert run_smoke(tmp_path, mode).returncode != 0
    assert fixture.read_text("ascii") == "unrelated"


@pytest.mark.parametrize("uid,mode", [(0, 0o700), (1000, 0o755), (1000, 0o770), (1000, 0o700)])
def test_volume_must_be_private_and_owned_by_runtime_user(uid, mode):
    check = runpy.run_path(str(Path(__file__).with_name("smoke_runtime.py")))["check_volume"]
    volume = Mock()
    volume.lstat.return_value = SimpleNamespace(st_uid=uid, st_mode=0o040000 | mode)
    if uid == 1000 and mode == 0o700:
        check(volume)
    else:
        with pytest.raises(RuntimeError):
            check(volume)


@pytest.mark.parametrize("failure", [None, "save", "load"])
def test_linux_image_probe_uses_one_disposable_offline_volume(monkeypatch, failure):
    from scripts.validate_image import validate_image

    calls = []
    volume = "a" * 64
    image = "local/myaudi:validation"

    def run(cmd, **kwargs):
        calls.append(cmd)
        assert kwargs["check"] is True
        if cmd == ["docker", "volume", "create"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=(volume + "\n").encode())
        if cmd[:2] == ["docker", "run"]:
            assert kwargs["input"] == Path(__file__).with_name("smoke_runtime.py").read_bytes()
            assert cmd[cmd.index("--mount") + 1] == f"type=volume,source={volume},target=/data"
            assert cmd[cmd.index("--network") + 1] == "none"
            assert cmd[cmd.index("--pull") + 1] == "never"
            assert "--rm" in cmd and "--no-healthcheck" in cmd and "-i" in cmd
            assert cmd[cmd.index("--entrypoint") + 1] == "python"
            assert cmd[cmd.index(image) + 1:-1] == ["-W", "error", "-"]
            assert "--user" not in cmd and "--env-file" not in cmd
            if cmd[-1] == failure:
                raise subprocess.CalledProcessError(1, cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", run)
    if failure:
        with pytest.raises(subprocess.CalledProcessError):
            validate_image(image)
    else:
        validate_image(image)
    assert [cmd[-1] for cmd in calls[1:-1]] == (["save"] if failure == "save" else ["save", "load"])
    assert calls[-1] == ["docker", "volume", "rm", volume]


@pytest.mark.parametrize("image", ["", "--privileged", "image with spaces"])
def test_invalid_image_does_not_invoke_docker(monkeypatch, image):
    from scripts.validate_image import validate_image

    run = Mock()
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError):
        validate_image(image)
    run.assert_not_called()


@pytest.mark.parametrize("event", ["socket.__new__", "socket.gethostbyname", "socket.sendmsg"])
def test_probe_blocks_network_before_transmission(event):
    guard = runpy.run_path(str(Path(__file__).with_name("smoke_runtime.py")))["block_network"]
    with pytest.raises(RuntimeError, match="Network"):
        guard(event, (None, 2, 1, 0))


def test_injected_host_override_cannot_skip_image_checks(tmp_path, monkeypatch):
    probe = runpy.run_path(str(Path(__file__).with_name("smoke_runtime.py")))
    monkeypatch.setenv("MYAUDI_SMOKE_TEST_HOME", str(tmp_path))
    with pytest.raises(RuntimeError, match="override"):
        probe["check_image_environment"]()
