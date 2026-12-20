"""One-time directory metadata repair. No traversal, credentials or application imports."""

import os
import stat


def repair():
    if os.geteuid() != 0:
        raise RuntimeError("Unexpected maintenance UID")
    with open("/proc/self/mountinfo", "rb") as mounts:
        if not any(line.split()[4] == b"/data" for line in mounts):
            raise RuntimeError("Missing data mount")
    info = os.lstat("/data")
    if not stat.S_ISDIR(info.st_mode):
        raise RuntimeError("Unexpected mount type")
    if (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (1000, 1000, 0o700):
        return
    fd = os.open("/data", os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        current = os.fstat(fd)
        if not os.path.samestat(info, current) or (current.st_uid, current.st_gid) != (0, 1000):
            raise RuntimeError("Unexpected data owner")
        # A previous interruption after chmod but before chown is recoverable.
        if stat.S_IMODE(current.st_mode) not in (0o2775, 0o700):
            raise RuntimeError("Unexpected data mode")
        os.fchmod(fd, 0o700)
        os.fchown(fd, 1000, 1000)
        os.fsync(fd)
        final = os.fstat(fd)
        if (final.st_uid, final.st_gid, stat.S_IMODE(final.st_mode)) != (1000, 1000, 0o700):
            raise RuntimeError("Data directory not private")
    finally:
        os.close(fd)


if __name__ == "__main__":
    repair()
