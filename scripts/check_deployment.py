"""Fail closed before promoting an image to a multi-writer deployment."""

import sys
from pathlib import Path

import yaml

TOKEN_CLAIM = "myaudi-api-tokens"
PROBE_IMAGE = "ghcr.io/john6810/myaudi-api@sha256:59be514eade1b25b5694302690f2b1b13b1f25754446cb22a0ca5331631dbd69"


def ownership_init() -> dict:
    """Exact, temporary exception for the reviewed probe image, not a second API."""
    code = Path(__file__).with_name("volume_owner.py").read_text(encoding="utf-8")
    return {
        "name": "private-volume-owner", "image": PROBE_IMAGE,
        "command": ["/usr/local/bin/python3", "-I", "-S", "-B", "-c", code],
        "securityContext": {
            "runAsUser": 0, "runAsGroup": 0, "allowPrivilegeEscalation": False,
            "readOnlyRootFilesystem": True, "seccompProfile": {"type": "RuntimeDefault"},
            "capabilities": {"drop": ["ALL"], "add": ["CHOWN"]},
        },
        "volumeMounts": [{"name": "tokens", "mountPath": "/data"}],
    }


def maintenance_only(pod: dict, app: dict) -> bool:
    required = {"AUDI_STARTUP_PROBE_ONLY": "1", "AUDI_AUTH0_ONLY": "1",
                "AUDI_WATCH_INTERVAL": "0", "HOME": "/data"}
    return (
        app.get("name") == "api" and app.get("image") == PROBE_IMAGE
        and len(pod["containers"]) == 1
        and pod.get("automountServiceAccountToken") is False
        and not pod.get("securityContext")
        and not app.get("securityContext")
        and "lifecycle" not in app
        and all(key not in app or (
            app[key].get("httpGet") == {"path": path, "port": 8000}
            and not {"exec", "grpc", "tcpSocket"}.intersection(app[key])
        ) for key, path in (("livenessProbe", "/health"), ("readinessProbe", "/ready"),
                            ("startupProbe", "/health")))
        and not any(pod.get(k) for k in ("hostNetwork", "hostPID", "hostIPC", "shareProcessNamespace"))
        and pod.get("initContainers") == [ownership_init()]
        and pod.get("volumes") == [{"name": "tokens", "persistentVolumeClaim": {"claimName": TOKEN_CLAIM}}]
        and app.get("volumeMounts") == [{"name": "tokens", "mountPath": "/data"}]
        and all([e for e in app.get("env", []) if e.get("name") == k] == [{"name": k, "value": v}]
                for k, v in required.items())
    )


def private_token_volume(pod: dict, app: dict) -> bool:
    # Resolve by claim, not just by volume name. Another alias may expose the same PVC.
    volumes = [
        volume for volume in pod.get("volumes", [])
        if volume.get("persistentVolumeClaim", {}).get("claimName") == TOKEN_CLAIM
    ]
    if len(volumes) != 1 or volumes[0]["persistentVolumeClaim"].get("readOnly", False) is not False:
        return False
    name = volumes[0]["name"]
    mounts = [m for m in app.get("volumeMounts", []) if m.get("mountPath") == "/data"]
    if len(mounts) != 1 or mounts[0]["name"] != name or mounts[0].get("readOnly", False) is not False:
        return False
    for container in pod.get("initContainers", []) + pod["containers"]:
        if container is app:
            continue
        # Even a read-only mount would disclose refresh tokens to another container.
        if any(m["name"] == name for m in container.get("volumeMounts", []) + container.get("volumeDevices", [])):
            return False
    return True


def image_name(reference: str) -> str:
    """Compare image names across mirrors, ignoring registry ports, tags and digests."""
    return reference.partition("@")[0].rsplit("/", 1)[-1].partition(":")[0].lower()


def check_runtime(pod: dict, expected_image: str) -> bool:
    # A second API can log in even without a token mount. This includes native sidecars.
    app_images = {image_name(expected_image), "myaudi-api", "myaudi-p19"}
    matches = [
        item for item in pod.get("containers", [])
        if image_name(item.get("image", "")) in app_images
    ]
    if len(matches) != 1 or matches[0]["image"] != expected_image:
        return False
    app = matches[0]
    if any(image_name(c.get("image", "")) in app_images for c in pod.get("initContainers", [])):
        if not maintenance_only(pod, app):
            return False
        # Only the exact non-restartable maintenance command can finish before
        # the sole writer starts. All regular runtime checks still apply.
        pod = {**pod, "initContainers": []}
    # Keep the image's explicit single-worker command. Arbitrary wrappers cannot be verified.
    if app.get("command") or app.get("args"):
        return False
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
    required = {"HOME": "/data", "WEB_CONCURRENCY": "1", "UVICORN_WORKERS": "1"}
    for entry in app.get("env", []):
        key = entry.get("name")
        if key in required and (entry.get("value") != required[key] or "valueFrom" in entry):
            return False
    return private_token_volume(pod, app)


def deployment_documents(text: str) -> list[dict]:
    """Accept a Deployment alone or the exact GitOps Namespace + Deployment layout."""
    docs = list(yaml.safe_load_all(text))
    if len(docs) not in (1, 2) or not all(isinstance(doc, dict) for doc in docs):
        raise ValueError("Unexpected document count or empty document")
    if docs[-1].get("kind") != "Deployment":
        raise ValueError("Expected a final Deployment")
    if len(docs) == 2:
        ns, deployment = docs
        meta = deployment.get("metadata")
        if not (
            ns.get("apiVersion") == "v1" and ns.get("kind") == "Namespace"
            and isinstance(ns.get("metadata"), dict) and ns["metadata"].get("name") == "myaudi-api"
            and deployment.get("apiVersion") == "apps/v1" and isinstance(meta, dict)
            and meta.get("name") == meta.get("namespace") == "myaudi-api"
        ):
            raise ValueError("Expected the myaudi-api Namespace and its Deployment")
    return docs


def check_deployment(path: Path, expected_image: str | None = None) -> bool:
    try:
        docs = deployment_documents(path.read_text(encoding="utf-8"))
    except (ValueError, yaml.YAMLError):
        return False
    return check_manifest(docs[-1], expected_image)


def check_manifest(deployment: dict, expected_image: str | None = None) -> bool:
    if not isinstance(deployment, dict) or deployment.get("kind") != "Deployment":
        return False
    spec = deployment.get("spec")
    if not isinstance(spec, dict):
        return False
    replicas = spec.get("replicas")
    strategy = spec.get("strategy")
    if expected_image is not None or "template" in spec:
        pod = spec.get("template", {}).get("spec", {})
        if any(c.get("name") == "private-volume-owner" for c in pod.get("initContainers", [])):
            meta = deployment.get("metadata", {})
            if meta.get("name") != "myaudi-api" or meta.get("namespace") != "myaudi-api":
                return False
            if pod["initContainers"] != [ownership_init()]:
                return False
        if expected_image is None:
            # Standalone checks still enforce the runtime constraints.
            images = [c.get("image") for c in pod.get("containers", []) if c.get("name") == "api"]
            if len(images) != 1 or not images[0]:
                return False
            expected_image = images[0]
        if not check_runtime(pod, expected_image):
            return False
    return (
        type(replicas) is int and replicas == 1
        and isinstance(strategy, dict) and strategy.get("type") == "Recreate"
    )


if __name__ == "__main__" and not check_deployment(Path(sys.argv[1]), *sys.argv[2:]):
    sys.exit(f"Expected one Recreate replica, single-worker image command, UID 1000, compatible groups and private writable {TOKEN_CLAIM} PVC.")
