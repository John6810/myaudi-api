"""Prepare a reviewed image and optional one-shot guard, without Git or Kubernetes."""

import copy
import re
import sys
from pathlib import Path

if __package__:
    from .check_deployment import check_manifest, deployment_documents
else:
    from check_deployment import check_manifest, deployment_documents

REPO = "ghcr.io/john6810/myaudi-api"


def _add_probe(text: str, app: dict) -> str:
    env = app.get("env", [])
    for key, value in (("HOME", "/data"), ("AUDI_AUTH0_ONLY", "1"), ("AUDI_WATCH_INTERVAL", "0")):
        if [item for item in env if item.get("name") == key] != [{"name": key, "value": value}]:
            raise ValueError("Probe requires explicit private HOME, strict Auth0 and watcher off")
    if any("subPath" in m or "subPathExpr" in m for m in app["volumeMounts"] if m["mountPath"] == "/data"):
        raise ValueError("Probe requires a stable volume root")
    flag = "AUDI_STARTUP_PROBE_ONLY"
    index = env.index({"name": "AUDI_AUTH0_ONLY", "value": "1"})
    env.insert(index, {"name": flag, "value": "1"})
    # Anchor to the reviewed strict-mode entry, preserving comments and CRLF.
    def insert(match):
        indent, newline = match.groups()
        return f'{indent}- name: {flag}{newline}{indent}  value: "1"{newline}' + match[0]

    updated, count = re.subn(r"(?m)^( *)- name: AUDI_AUTH0_ONLY(\r?\n)", insert, text)
    if count != 1:
        raise ValueError("Expected one unambiguous environment list")
    return updated


def propose(path: Path, image: str, *, startup_probe: bool = False) -> None:
    if not re.fullmatch(re.escape(REPO) + r"@sha256:[0-9a-f]{64}", image):
        raise ValueError("Expected the myaudi-api repository and an immutable SHA-256 digest")
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("Unexpected symlink in manifest path")
    text = path.read_bytes().decode("utf-8")
    docs = deployment_documents(text)
    original = docs[-1]
    meta = original.get("metadata", {})
    if meta.get("name") != "myaudi-api" or meta.get("namespace") != "myaudi-api":
        raise ValueError("Unexpected deployment name or namespace")
    expected = copy.deepcopy(original)
    containers = expected["spec"]["template"]["spec"]["containers"]
    app, = [c for c in containers if c.get("name") == "api"]
    if any(item.get("name") == "AUDI_STARTUP_PROBE_ONLY" for item in app.get("env", [])):
        raise ValueError("Existing probe setting requires a separate reviewed exit")
    current = app["image"]
    if current == image or not check_manifest(original, current):
        raise ValueError("Already promoted or unsafe deployment")
    if not re.fullmatch(re.escape(REPO) + r"(?::[\w.-]+)?(?:@sha256:[0-9a-f]{64})?", current):
        raise ValueError("Unexpected source image")
    app["image"] = image
    # Preserve comments, CRLF and quotes. Refuse ambiguous or templated manifests.
    pattern = r"""(?m)^([ \t]*(?:-\s+)?image:[ \t]*(['"]?))""" + re.escape(current) + r"""(?=\2[ \t]*(?:#.*)?\r?$)"""
    updated, count = re.subn(pattern, lambda m: m[1] + image, text)
    if count != 1 or deployment_documents(updated) != [*docs[:-1], expected]:
        raise ValueError("Expected exactly one image replacement")
    if startup_probe:
        updated = _add_probe(updated, app)
        if deployment_documents(updated) != [*docs[:-1], expected]:
            raise ValueError("Unexpected change outside probe flag")
    if not check_manifest(expected, image):
        raise ValueError("Invalid production candidate")
    path.write_bytes(updated.encode("utf-8"))


if __name__ == "__main__":
    if sys.argv[3:] not in ([], ["true"], ["false"]):
        raise SystemExit("Expected optional true/false probe mode")
    propose(Path(sys.argv[1]), sys.argv[2], startup_probe=sys.argv[3:] == ["true"])
