"""One supervised Auth0 restore per persistent volume, never a service session."""

import os
import stat
from pathlib import Path
from urllib.parse import parse_qs

from .api import AudiAPI
from .auth0 import TOKEN_URL
from .client import INVENTORY_URL
from .exceptions import AuthenticationError

MARKER = ".myaudi-startup-probe.used"


def _private_mount() -> Path:
    home = Path("/data")
    if os.environ.get("HOME") != "/data" or os.geteuid() != 1000:
        raise OSError("Unexpected probe environment")
    info = home.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 1000 or stat.S_IMODE(info.st_mode) != 0o700:
        raise OSError("Expected private probe storage")
    # Bind mounts can share the parent filesystem. PVC identity and continuity
    # must also be verified in GitOps; mountinfo alone cannot prove durability.
    with open("/proc/self/mountinfo", "rb") as mounts:
        if not any(line.split()[4] == b"/data" for line in mounts):
            raise OSError("Missing probe mount")
    return home


def reserve_probe() -> None:
    """Spend the entire attempt before network I/O, even on failure or cancellation."""
    home = _private_mount()
    directory = os.open(home, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        fd = os.open(MARKER, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        os.fsync(directory)
    finally:
        os.close(directory)


class ProbeAPI(AudiAPI):
    """Allow at most one optional refresh and one final inventory POST."""

    def __init__(self, session):
        super().__init__(session)
        self._allowed = {TOKEN_URL, INVENTORY_URL}

    async def request(self, method, url, data, **kwargs):
        if method != "POST" or url not in self._allowed:
            raise AuthenticationError("Request outside startup probe")
        if url == TOKEN_URL and parse_qs(data).get("grant_type") != ["refresh_token"]:
            raise AuthenticationError("Only refresh is permitted")
        # Consume before awaiting. A lost response must never enable a replay.
        self._allowed.clear()
        kwargs["single_attempt"] = True
        response, body = await super().request(method, url, data, **kwargs)
        if url == TOKEN_URL and 200 <= response.status < 300:
            self._allowed.add(INVENTORY_URL)
        return response, body
