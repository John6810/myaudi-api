"""Inert Pod init: no application import, API client, credentials or network."""

import os
import time
from pathlib import Path


def wait_for_approval(directory: Path, timeout: int = 480) -> None:
    uid = (directory / "uid").read_text().strip()
    deadline = time.monotonic() + timeout
    if not uid or (directory / "approved").read_text().strip():
        raise ValueError("Missing Pod UID or unexpected approval at startup")
    while True:
        approval = (directory / "approved").read_text().strip()
        if time.monotonic() >= deadline:
            raise TimeoutError("No matching isolation approval for this Pod")
        if approval == uid:
            return
        time.sleep(2)


if __name__ == "__main__":
    if os.geteuid() != 1000 or os.environ.get("HOME") != "/data":
        raise RuntimeError("Unexpected image user or home")
    wait_for_approval(Path("/gate"))
    private = Path("/scratch/private")
    private.mkdir(mode=0o700)
    private.chmod(0o700)
