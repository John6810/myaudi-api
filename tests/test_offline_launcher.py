"""Exercise launcher policy without running another interpreter or making requests."""

import runpy
from pathlib import Path

import pytest

launcher = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "scripts/offline/run.py")
)


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["full", "-s"],
        ["check", "extra"],
        ["target", "--collect-only"],
        ["target", "../tests/test_x.py"],
        ["target", "tests/test_x.py::foo[secret]"],
        ["target", "tests/test_x.py", "-p", "plugin"],
    ],
)
def test_refuse_arbitrary_arguments(args):
    with pytest.raises(SystemExit):
        launcher["validate"](args)


def test_allow_one_node():
    launcher["validate"](["target", "tests/test_vehicle.py::TestVehicle::test_status"])


def test_environment_is_allowlisted(monkeypatch, tmp_path):
    for key in (
        "AUDI_PASSWORD",
        "GITHUB_TOKEN",
        "PYTHONPATH",
        "PYTEST_ADDOPTS",
        "HTTPS_PROXY",
    ):
        monkeypatch.setenv(key, "fixture")
    env = launcher["environment"](tmp_path)
    assert "fixture" not in env.values()
    assert env["HOME"] == env["USERPROFILE"] == str(tmp_path)
    assert env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == env["PYTHON_DOTENV_DISABLED"] == "1"


def test_reject_hardlinked_input(monkeypatch, tmp_path):
    original = tmp_path / "source.py"
    original.write_text("fixture", encoding="ascii")
    (tmp_path / "alias.py").hardlink_to(original)
    copy = launcher["copy_input"]
    monkeypatch.setitem(copy.__globals__, "SOURCE", tmp_path)
    with pytest.raises(SystemExit):
        copy("alias.py", tmp_path / "copied.py")
    assert not (tmp_path / "copied.py").exists()
