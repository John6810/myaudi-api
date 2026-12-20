"""Run trusted local tests with an empty home and a Python network guard."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]
FILES = [
    "main.py",
    "server.py",
    "ha_sensor.py",
    "monitoring/myaudi-dashboard.json",
    "monitoring/myaudi.rules.yml",
    "pytest.ini",
    "README.md",
    ".dockerignore",
    "Dockerfile",
    "requirements.txt",
    "requirements.lock",
    "requirements-dev.txt",
    ".github/dependabot.yml",
    ".github/required-checks.json",
]
DEFAULTS = [
    "tests/test_" + name + ".py"
    for name in ("auth0_session", "browser_login", "publication", "runtime", "homelab")
]
NODE = re.compile(r"tests/test_[a-zA-Z0-9_]+\.py(?:::[a-zA-Z_]\w*){0,2}", re.ASCII)


def copy_input(relative, dest):
    path = SOURCE / relative
    if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise SystemExit("Missing or linked test input")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, dest)


def prepare(root):
    copy_input("scripts/offline/run.py", root / "scripts/offline/run.py")
    for name in FILES:
        copy_input(name, root / name)
    for folder, pattern in [
        ("audi_connect", "*.py"),
        ("tests", "*.py"),
        ("scripts", "*.py"),
        (".github/workflows", "*.yml"),
    ]:
        directory = SOURCE / folder
        if directory.resolve() != directory or not directory.is_dir():
            raise SystemExit("Missing or linked source directory")
        for path in directory.glob(pattern):
            if not path.name.startswith("."):
                relative = path.relative_to(SOURCE)
                copy_input(relative, root / relative)


def environment(home):
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    for key in (
        "HOME",
        "USERPROFILE",
        "TEMP",
        "TMP",
        "TMPDIR",
        "APPDATA",
        "LOCALAPPDATA",
    ):
        env[key] = str(home)
    env.update(
        PATH=str(Path(sys.executable).parent),
        PYTHON_DOTENV_DISABLED="1",
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        COVERAGE_FILE=str(home / ".coverage"),
    )
    return env


def main(args):
    if (
        not sys.flags.isolated
        or not sys.flags.no_site
        or sys.version_info[:2] != (3, 12)
    ):
        raise SystemExit("Use Python 3.12 with -I -S")
    if Path(sys.executable).parent.parent != SOURCE / ".venv":
        raise SystemExit("Use the workspace .venv")
    validate(args)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        home, root = base / "home", base / "src"
        home.mkdir()
        root.mkdir()
        prepare(root)
        worker = base / "worker.py"
        copy_input("scripts/offline/worker.py", worker)
        return execute(args, root, home, worker)


def validate(args):
    if (
        not args
        or args[0] not in ("check", "target", "full")
        or (
            len(args) > 1
            and (args[0] != "target" or not all(NODE.fullmatch(a) for a in args[1:]))
        )
    ):
        raise SystemExit(
            "Expected check, full or target [tests/test_file.py::test_name ...]"
        )


def execute(args, root, home, worker):
    command = [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(worker)]
    env = environment(home)
    probe = subprocess.run(
        [*command, "check"], cwd=root, env=env, check=False, capture_output=True
    )
    if probe.returncode or probe.stdout.strip() != b"isolated":
        raise SystemExit("Offline checks failed. No tests started.")
    print("Python network and child checks passed.", flush=True)
    if args == ["check"]:
        return 0
    options = [
        "-p",
        "no:cacheprovider",
        "-p",
        "pytest_asyncio.plugin",
        "-W",
        "error",
        "-q",
        "--tb=short",
    ]
    if args[0] == "target":
        options.extend(args[1:] or DEFAULTS)
    else:
        options.extend(
            [
                "-p",
                "pytest_cov.plugin",
                "tests/",
                "--cov=audi_connect",
                "--cov=main",
                "--cov=server",
                "--cov-precision=2",
                "--cov-fail-under=90",
                "--cov-report=term-missing",
            ]
        )
    result = subprocess.run(
        [*command, "tests", *options],
        cwd=root,
        env=env,
        check=False,
        capture_output=True,
        encoding="utf8",
        errors="replace",
    )
    # Never relay raw tracebacks, captured output or parametrized values.
    for line in result.stdout.splitlines():
        line = line.replace(chr(92), "/")
        if re.fullmatch(
            r"(TOTAL|(?:audi_connect/)?\w+\.py) +[\d., %>\-]+", line
        ) or re.fullmatch(
            r"\d+ (?:passed|failed|errors?)(?:, \d+ \w+)* in [0-9.]+s", line
        ):
            print(line)
        elif match := re.match(r"(FAILED|ERROR) (tests/test_\w+\.py(?:::\w+)*)", line):
            print(match[0])
    if result.returncode:
        print("Offline test process failed:", result.returncode)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
