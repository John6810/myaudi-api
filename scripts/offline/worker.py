"""Internal worker. Install the guard before adding packages or importing tests."""

import os
import runpy
import socket
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "src"
PREFIX = [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(Path(__file__).resolve())]
STATE = threading.local()
PAIR = socket.socketpair


def local_pair():
    # Windows asyncio wakes its event loop with a pair of loopback sockets.
    STATE.pair = True
    try:
        return PAIR()
    finally:
        STATE.pair = False


def audit(event, args):
    if event == "subprocess.Popen":
        exe, command, _, _ = args
        if exe not in (None, sys.executable) or command != getattr(
            STATE, "command", None
        ):
            raise PermissionError("Unapproved process")
    if event in {
        "os.system",
        "os.startfile",
        "os.spawn",
        "os.exec",
        "os.posix_spawn",
        "os.fork",
    }:
        raise PermissionError("External command")
    if event.startswith("socket.") and event != "socket.gethostname":
        if getattr(STATE, "pair", False):
            if event == "socket.__new__":
                return
            if event in ("socket.connect", "socket.bind") and args[1][0] in (
                "127.0.0.1",
                "::1",
            ):
                return
        raise PermissionError("Network disabled")


class GuardedProcess(subprocess.Popen):
    """Allow only the fixture and manifest checks, bootstrapping this guard again."""

    def __init__(self, args, **kwargs):
        if (
            not isinstance(args, list)
            or args[:1] != [sys.executable]
            or kwargs.get("shell")
            or kwargs.get("executable")
        ):
            raise PermissionError("Unexpected process")
        if args[1:] in (
            ["-", "--host-fixture", "save"],
            ["-", "--host-fixture", "load"],
        ):
            child = ["fixture", args[-1]]
        elif (
            len(args) in (3, 4)
            and args[1] == str(ROOT / "scripts/check_deployment.py")
            and Path(args[2]).resolve().is_relative_to(ROOT.parent / "home")
        ):
            child = ["manifest", *args[2:]]
        elif args[1:] == ["--offline-probe"]:
            child = ["probe"]
        else:
            raise PermissionError("Unexpected arguments")
        command = PREFIX + child
        STATE.command = subprocess.list2cmdline(command) if os.name == "nt" else command
        try:
            super().__init__(command, **kwargs)
        finally:
            STATE.command = None


def must_deny(func, *args):
    try:
        func(*args)
    except PermissionError:
        return
    raise SystemExit("Missing guard")


def verify():
    for family in (socket.AF_INET, socket.AF_INET6):
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            must_deny(socket.socket, family, kind)
    # Synthetic audit events never issue a DNS query or send a packet.
    for event in ("getaddrinfo", "gethostbyname", "connect", "sendto", "bind"):
        must_deny(sys.audit, "socket." + event, None, ("192.0.2.1", 1))
    must_deny(sys.audit, "subprocess.Popen", None, "unapproved", None, None)
    must_deny(subprocess.run, [sys.executable, "-c", "pass", "--host-fixture"])
    a, b = socket.socketpair()
    a.close()
    b.close()


def main():
    if (
        not sys.flags.isolated
        or not sys.flags.no_site
        or Path.cwd() != ROOT
        or os.environ.get("PYTHON_DOTENV_DISABLED") != "1"
        or any(k.startswith("AUDI_") for k in os.environ)
        or not Path.home().resolve().is_relative_to(ROOT.parent / "home")
    ):
        raise SystemExit("Unsafe worker environment")
    sys.addaudithook(audit)
    socket.socketpair = local_pair
    subprocess.Popen = GuardedProcess
    verify()
    mode = sys.argv[1]
    if mode == "check":
        subprocess.run([sys.executable, "--offline-probe"], check=True)
        return
    if mode == "probe":
        print("isolated")
        return
    # -S skips .pth files and sitecustomize, including in child processes.
    venv = Path(sys.executable).parent.parent
    packages = (
        "Lib/site-packages" if os.name == "nt" else "lib/python3.12/site-packages"
    )
    sys.path.extend([str(ROOT), str(venv / packages)])
    if mode == "tests":
        sys.argv = ["pytest", *sys.argv[2:]]
        runpy.run_module("pytest", run_name="__main__")
    elif mode == "manifest":
        sys.argv = [str(ROOT / "scripts/check_deployment.py"), *sys.argv[2:]]
        runpy.run_path(sys.argv[0], run_name="__main__")
    elif mode == "fixture":
        sys.argv = ["-", "--host-fixture", sys.argv[2]]
        script = ROOT / "tests/smoke_runtime.py"
        if sys.stdin.buffer.read() != script.read_bytes():
            raise SystemExit("Unexpected fixture")
        runpy.run_path(str(script), run_name="__main__")
    else:
        raise SystemExit("Unexpected worker mode")


if __name__ == "__main__":
    main()
