"""Render a disposable offline Kubernetes check locally. Never contact the cluster."""

import argparse
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NS = "myaudi-p19-lab"


def image_name(root=ROOT):
    digest = hashlib.sha256()
    for path in [root / f for f in (".dockerignore", "Dockerfile", "requirements.lock", "server.py")] + sorted(
        (root / "audi_connect").glob("*.py")
    ):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        # Git may check these text sources out as CRLF on Windows and LF on Linux.
        digest.update(hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
    return "localhost/myaudi-p19:" + digest.hexdigest()[:16]


def manifests():
    image = image_name()
    yield {"apiVersion": "v1", "kind": "Namespace", "metadata": {
        "name": NS, "labels": {"pod-security.kubernetes.io/enforce": "restricted"},
    }}
    meta = {"name": "offline-smoke", "namespace": NS}
    yield {"apiVersion": "networking.k8s.io/v1", "kind": "NetworkPolicy", "metadata": meta,
           "spec": {"podSelector": {}, "policyTypes": ["Ingress", "Egress"], "ingress": [], "egress": []}}
    yield {"apiVersion": "v1", "kind": "ConfigMap", "metadata": meta, "immutable": True,
           "data": {"gate.py": (ROOT / "scripts/lab_gate.py").read_text(encoding="utf-8"),
                    "smoke.py": (ROOT / "tests/smoke_runtime.py").read_text(encoding="utf-8")}}

    def container(phase):
        setup = phase == "prepare"
        # A fresh emptyDir can be group writable. Only create a private child on it.
        command = ["python", "-W", "error", "-c"]
        if setup:
            command = ["python", "-I", "-S", "-W", "error", "/probe/gate.py"]
            mounts = [{"name": "scratch", "mountPath": "/scratch"},
                      {"name": "probe", "mountPath": "/probe", "readOnly": True},
                      {"name": "gate", "mountPath": "/gate", "readOnly": True}]
        else:
            command += ["import runpy; runpy.run_path('/probe/smoke.py', run_name='__main__')", phase]
            mounts = [{"name": "scratch", "mountPath": "/data", "subPath": "private"},
                      {"name": "probe", "mountPath": "/probe", "readOnly": True}]
        return {
            "name": phase, "image": image, "imagePullPolicy": "Never", "command": command,
            "volumeMounts": mounts,
            "securityContext": {"privileged": False, "readOnlyRootFilesystem": True, "allowPrivilegeEscalation": False,
                                "capabilities": {"drop": ["ALL"]}},
            "resources": {"requests": {"cpu": "50m", "memory": "64Mi"},
                          "limits": {"cpu": "500m", "memory": "256Mi"}},
        }

    pod = {
        "nodeSelector": {"kubernetes.io/hostname": "kame02", "kubernetes.io/arch": "amd64",
                         "kubernetes.io/os": "linux"},
        "dnsPolicy": "None", "dnsConfig": {"nameservers": ["127.0.0.1"]},
        "restartPolicy": "Never", "automountServiceAccountToken": False, "enableServiceLinks": False,
        # containerd 1.6 rejects runAsGroup without runAsUser. Keep the image UID
        # under test and use fsGroup only for access to the shared volume.
        "securityContext": {"runAsNonRoot": True, "fsGroup": 1000,
                            "seccompProfile": {"type": "RuntimeDefault"}},
        "volumes": [{"name": "scratch", "emptyDir": {"medium": "Memory", "sizeLimit": "8Mi"}},
                    {"name": "probe", "configMap": {"name": meta["name"]}},
                    {"name": "gate", "downwardAPI": {"items": [
                        {"path": "uid", "fieldRef": {"fieldPath": "metadata.uid"}},
                        {"path": "approved", "fieldRef": {
                            "fieldPath": "metadata.annotations['p19.local/approved-uid']",
                        }},
                    ]}}],
        "initContainers": [container("prepare"), container("save")], "containers": [container("load")],
    }
    yield {"apiVersion": "batch/v1", "kind": "Job", "metadata": meta, "spec": {
        "backoffLimit": 0, "activeDeadlineSeconds": 600, "ttlSecondsAfterFinished": 1800,
        "template": {"spec": pod},
    }}


def cilium_deny():
    """Add explicit denies in the lab only; never change cluster-wide settings."""
    return {
        "apiVersion": "cilium.io/v2", "kind": "CiliumNetworkPolicy",
        "metadata": {"namespace": NS, "name": "offline-smoke"},
        "spec": {
            "endpointSelector": {},
            "ingressDeny": [{"fromEntities": ["all"]}],
            "egressDeny": [{"toEntities": ["all"]}],
        },
    }


def review_documents():
    namespace, policy, probe, job = manifests()
    return [namespace, policy, cilium_deny(), probe, job]


def verify_render(target: Path, expected=None) -> None:
    if expected is None:
        import yaml

        expected = yaml.safe_dump_all(review_documents(), sort_keys=False)
    if target.read_text(encoding="utf-8") != expected:
        raise ValueError(f"{target.name} differs from current sources")


if __name__ == "__main__":
    import yaml

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify without rewriting")
    args = parser.parse_args()
    directory = ROOT / "build"
    documents = review_documents()
    # Full render for local review only. Never submit the combined manifest.
    for name, batch in {
        "homelab-p19": documents,
        "p19-namespace": documents[:1],
        "p19-isolation": documents[1:-1],
        "p19-job": documents[-1:],
    }.items():
        target = directory / f"{name}.yaml"
        expected = yaml.safe_dump_all(batch, sort_keys=False)
        if not args.check:
            directory.mkdir(exist_ok=True)
            target.write_text(expected, encoding="utf-8")
        verify_render(target, expected)
    print(image_name(), directory)
