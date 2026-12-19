"""Run two network-isolated smoke containers against an already built local image."""

import argparse
import re
import subprocess
from pathlib import Path

SMOKE = Path(__file__).resolve().parents[1] / "tests" / "smoke_runtime.py"


def validate_image(image: str) -> None:
    """Check the runtime user and persistence without starting the application."""
    if not image or image.startswith("-") or any(c.isspace() for c in image):
        raise ValueError("Expected one local image reference")
    script = SMOKE.read_bytes()
    result = subprocess.run(["docker", "volume", "create"], stdout=subprocess.PIPE, check=True)
    volume = result.stdout.decode("ascii").strip()
    # Do not mount or remove anything other than a Docker-generated volume ID.
    if not re.fullmatch(r"[0-9a-f]{64}", volume):
        raise RuntimeError("Unexpected anonymous Docker volume identifier")
    try:
        for phase in ("save", "load"):
            subprocess.run(
                [
                    "docker", "run", "--rm", "-i", "--pull", "never", "--network", "none",
                    "--no-healthcheck", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                    "--mount", f"type=volume,source={volume},target=/data",
                    "--env", "MYAUDI_SMOKE_TEST_HOME=", "--entrypoint", "python",
                    image, "-W", "error", "-", phase,
                ],
                input=script, check=True,
            )
    finally:
        subprocess.run(["docker", "volume", "rm", volume], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="Local Docker image reference (never pulled)")
    validate_image(parser.parse_args().image)
    print("Offline container checks passed: UID 1000, home 0700, persisted fixture 0600.")
