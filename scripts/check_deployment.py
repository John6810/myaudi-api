"""Fail closed before promoting an image to a multi-writer deployment."""

import sys
from pathlib import Path

import yaml

TOKEN_CLAIM = "myaudi-api-tokens"


def check_runtime(pod: dict, expected_image: str) -> bool:
    # The tested image defaults to uid 1000 and HOME=/data.
    repository = expected_image.split("@")[0].rsplit(":", 1)[0]
    matches = [
        item for item in pod.get("containers", [])
        if item.get("image", "").split("@")[0].rsplit(":", 1)[0] == repository
    ]
    if len(matches) != 1 or matches[0]["image"] != expected_image:
        return False
    app = matches[0]
    security = app.get("securityContext", {})
    pod_security = pod.get("securityContext", {})
    pod_uid = pod_security.get("runAsUser")
    # containerd configures the sandbox before it sees container overrides.
    if "runAsGroup" in pod_security and pod_uid is None:
        return False
    for container in pod.get("initContainers", []) + pod["containers"]:
        context = container.get("securityContext", {})
        if "runAsGroup" in context and context.get("runAsUser", pod_uid) is None:
            return False
    uid = security.get("runAsUser", pod_security.get("runAsUser", 1000))
    if type(uid) is not int or uid != 1000 or security.get("privileged", False) is not False:
        return False
    for entry in app.get("env", []):
        if entry.get("name") == "HOME" and entry.get("value") != "/data":
            return False
    mounts = [m for m in app.get("volumeMounts", []) if m.get("mountPath") == "/data"]
    if len(mounts) != 1 or mounts[0].get("readOnly", False) is not False:
        return False
    volumes = [v for v in pod.get("volumes", []) if v.get("name") == mounts[0]["name"]]
    if len(volumes) != 1:
        return False
    claim = volumes[0].get("persistentVolumeClaim", {})
    return claim.get("claimName") == TOKEN_CLAIM and claim.get("readOnly", False) is False


def check_deployment(path: Path, expected_image: str | None = None) -> bool:
    deployment = yaml.safe_load(path.read_text(encoding="utf-8"))
    return check_manifest(deployment, expected_image)


def check_manifest(deployment: dict, expected_image: str | None = None) -> bool:
    if not isinstance(deployment, dict) or deployment.get("kind") != "Deployment":
        return False
    spec = deployment.get("spec")
    if not isinstance(spec, dict):
        return False
    replicas = spec.get("replicas")
    strategy = spec.get("strategy")
    if expected_image and not check_runtime(spec.get("template", {}).get("spec", {}), expected_image):
        return False
    return (
        type(replicas) is int and replicas == 1
        and isinstance(strategy, dict) and strategy.get("type") == "Recreate"
    )


if __name__ == "__main__" and not check_deployment(Path(sys.argv[1]), *sys.argv[2:]):
    sys.exit(f"Expected one Recreate replica, tested image, UID 1000, compatible groups and writable {TOKEN_CLAIM} PVC.")
