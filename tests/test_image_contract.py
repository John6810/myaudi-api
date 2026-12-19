"""Verify the pull-request build is isolated from registry credentials."""

import re
from pathlib import Path

import yaml
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]


def test_pr_image_cannot_publish():
    pipeline = yaml.load((ROOT / ".github/workflows/image-check.yml").read_text(), Loader=yaml.BaseLoader)
    assert set(pipeline["on"]) == {"pull_request"}
    assert pipeline["permissions"] == {"contents": "read"}
    assert set(pipeline["jobs"]) == {"image"}
    steps = pipeline["jobs"]["image"]["steps"]
    assert all("secrets." not in str(step) and "login-action" not in str(step) for step in steps)
    build, smoke = steps[-2:]
    assert build["uses"].startswith("docker/build-push-action@")
    assert build["with"]["push"] == "false" and build["with"]["load"] == "true"
    command = smoke["run"]
    assert build["with"]["tags"] in command
    assert all(flag in command for flag in (
        "--network none", "--no-healthcheck", "--pull never", "--entrypoint python", "import server",
    ))
    assert "docker push" not in command


def test_runtime_dependencies_are_pinned_hashed_and_compatible():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "--require-hashes" in dockerfile and "-r requirements.lock" in dockerfile
    lock = (ROOT / "requirements.lock").read_text().replace("\\\n", " ")
    versions = {}
    for line in lock.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        spec, _, hashes = line.partition("--hash=")
        requirement = Requirement(spec.strip())
        assert re.search(r"sha256:[0-9a-f]{64}", hashes)
        pin, = requirement.specifier
        assert pin.operator == "=="
        versions[requirement.name.lower()] = pin.version
    for line in (ROOT / "requirements.txt").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            direct = Requirement(line)
            assert versions[direct.name.lower()] in direct.specifier
