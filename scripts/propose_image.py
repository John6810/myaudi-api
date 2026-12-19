"""Prepare one reviewed GitOps image change locally, without running Git or Kubernetes."""

import copy
import re
import sys
from pathlib import Path

if __package__:
    from .check_deployment import check_manifest, deployment_documents
else:
    from check_deployment import check_manifest, deployment_documents

REPO = "ghcr.io/john6810/myaudi-api"


def propose(path: Path, image: str) -> None:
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
    if not check_manifest(expected, image):
        raise ValueError("Invalid production candidate")
    path.write_bytes(updated.encode("utf-8"))


if __name__ == "__main__":
    propose(Path(sys.argv[1]), sys.argv[2])
