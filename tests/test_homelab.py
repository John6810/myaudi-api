"""Verify the offline lab contract without Kubernetes or Docker."""

import pytest
import yaml

from scripts.prepare_homelab import ROOT, manifests


def test_image_tag_matches_windows_and_linux(tmp_path):
    from scripts.prepare_homelab import image_name

    (tmp_path / "audi_connect").mkdir()
    tags = []
    for ending in (b"\r\n", b"\n"):
        for name in (".dockerignore", "Dockerfile", "requirements.lock", "server.py", "audi_connect/example.py"):
            (tmp_path / name).write_bytes(b"fixture" + ending)
        tags.append(image_name(tmp_path))
    assert tags[0] == tags[1]
    (tmp_path / "server.py").write_bytes(b"different\n")
    assert image_name(tmp_path) != tags[0]


def test_isolated_lab():
    ns, policy, probe, job = yaml.safe_load_all(yaml.safe_dump_all(manifests()))
    assert [r["kind"] for r in (ns, policy, probe, job)] == ["Namespace", "NetworkPolicy", "ConfigMap", "Job"]
    assert ns["metadata"]["name"] == "myaudi-p19-lab"
    assert all(r["metadata"]["namespace"] == "myaudi-p19-lab" for r in (policy, probe, job))
    assert policy["spec"] == {"podSelector": {}, "policyTypes": ["Ingress", "Egress"], "ingress": [], "egress": []}
    assert probe["immutable"] is True
    assert probe["data"] == {
        "smoke.py": (ROOT / "tests/smoke_runtime.py").read_text(encoding="utf-8"),
        "gate.py": (ROOT / "scripts/lab_gate.py").read_text(encoding="utf-8"),
    }
    pod = job["spec"]["template"]["spec"]
    assert pod["nodeSelector"]["kubernetes.io/hostname"] == "kame02"
    assert not pod["automountServiceAccountToken"]
    assert "runAsUser" not in pod["securityContext"]  # Verify the image's actual UID.
    assert "runAsGroup" not in pod["securityContext"]
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert pod["securityContext"]["fsGroup"] == 1000
    assert pod["volumes"] == [
        {"name": "scratch", "emptyDir": {"medium": "Memory", "sizeLimit": "8Mi"}},
        {"name": "probe", "configMap": {"name": "offline-smoke"}},
        {"name": "gate", "downwardAPI": {"items": [
            {"path": "uid", "fieldRef": {"fieldPath": "metadata.uid"}},
            {"path": "approved", "fieldRef": {"fieldPath": "metadata.annotations['p19.local/approved-uid']"}},
        ]}},
    ]
    setup, save = pod["initContainers"]
    load, = pod["containers"]
    for c in (setup, save, load):
        assert c["image"] == setup["image"] and c["image"].startswith("localhost/myaudi-p19:")
        assert c["imagePullPolicy"] == "Never"
        assert c["command"][0] == "python" and "envFrom" not in c and "env" not in c
        assert c["securityContext"]["allowPrivilegeEscalation"] is False
    for c, phase in [(save, "save"), (load, "load")]:
        assert c["command"][-1] == phase
        assert c["volumeMounts"][0] == {"name": "scratch", "mountPath": "/data", "subPath": "private"}


def test_job_starts_only_the_inert_gate_before_approval():
    *_, job = manifests()
    pod = job["spec"]["template"]["spec"]
    assert pod["nodeSelector"] == {
        "kubernetes.io/hostname": "kame02", "kubernetes.io/arch": "amd64", "kubernetes.io/os": "linux",
    }
    assert "priorityClassName" not in pod and "preemptionPolicy" not in pod
    assert pod["dnsPolicy"] == "None" and pod["dnsConfig"] == {"nameservers": ["127.0.0.1"]}
    assert job["spec"]["backoffLimit"] == 0 and pod["restartPolicy"] == "Never"
    assert not any(pod.get(k) for k in ("hostNetwork", "hostPID", "hostIPC", "imagePullSecrets"))
    setup, save = pod["initContainers"]
    load, = pod["containers"]
    assert setup["command"] == ["python", "-I", "-S", "-W", "error", "/probe/gate.py"]
    assert {"name": "gate", "mountPath": "/gate", "readOnly": True} in setup["volumeMounts"]
    for c in (setup, save, load):
        assert c["securityContext"]["privileged"] is False
        assert c["securityContext"]["capabilities"]["drop"] == ["ALL"]
        assert "runAsUser" not in c["securityContext"] and "args" not in c
        assert "runAsGroup" not in c["securityContext"]
    for c, phase in ((save, "save"), (load, "load")):
        assert c["command"] == [
            "python", "-W", "error", "-c",
            "import runpy; runpy.run_path('/probe/smoke.py', run_name='__main__')", phase,
        ]


@pytest.mark.parametrize("uid,approval", [("", ""), ("current", "current"), ("current", "old")])
def test_gate_rejects_missing_uid_or_preapproval(tmp_path, uid, approval):
    from scripts.lab_gate import wait_for_approval

    (tmp_path / "uid").write_text(uid)
    (tmp_path / "approved").write_text(approval)
    with pytest.raises(ValueError):
        wait_for_approval(tmp_path, timeout=0)


@pytest.mark.parametrize("approval,elapsed", [("current", 2), ("current", 480), ("old", 2), ("", 2)])
def test_gate_requires_fresh_approval_before_deadline(tmp_path, monkeypatch, approval, elapsed):
    from types import SimpleNamespace

    from scripts import lab_gate

    (tmp_path / "uid").write_text("current")
    path = tmp_path / "approved"
    path.write_text("")
    clock = iter([0, 0, elapsed, 481])
    monkeypatch.setattr(lab_gate, "time", SimpleNamespace(
        monotonic=lambda: next(clock), sleep=lambda _: path.write_text(approval),
    ))
    if approval == "current" and elapsed < 480:
        lab_gate.wait_for_approval(tmp_path)
    else:
        with pytest.raises(TimeoutError):
            lab_gate.wait_for_approval(tmp_path)


def test_render_verification_rejects_modified_job(tmp_path):
    from scripts.prepare_homelab import cilium_deny, review_documents, verify_render

    path = tmp_path / "render.yaml"
    docs = review_documents()
    assert docs[2] == cilium_deny()
    path.write_text(yaml.safe_dump_all(docs, sort_keys=False), encoding="utf-8")
    verify_render(path)
    docs[-1]["spec"]["template"]["spec"]["containers"][0]["command"] = ["python", "-c", "pass", "load"]
    path.write_text(yaml.safe_dump_all(docs, sort_keys=False), encoding="utf-8")
    with pytest.raises(ValueError):
        verify_render(path)


def test_cilium_enforces_explicit_deny_in_both_directions():
    from scripts.prepare_homelab import cilium_deny

    policy = cilium_deny()
    assert policy["kind"] == "CiliumNetworkPolicy"
    assert policy["metadata"] == {"namespace": "myaudi-p19-lab", "name": "offline-smoke"}
    assert policy["spec"] == {
        "endpointSelector": {},
        "ingressDeny": [{"fromEntities": ["all"]}],
        "egressDeny": [{"toEntities": ["all"]}],
    }
