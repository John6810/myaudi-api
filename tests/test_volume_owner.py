"""Exercise the fixed maintenance command without opening a volume or changing ownership."""

import os
import stat
from types import SimpleNamespace
from unittest.mock import MagicMock, call, mock_open

import pytest

from scripts import volume_owner
from scripts.check_deployment import PROBE_IMAGE, check_manifest, ownership_init


def directory(uid, mode):
    return SimpleNamespace(st_uid=uid, st_gid=1000, st_mode=stat.S_IFDIR | mode, st_dev=2, st_ino=5)


@pytest.fixture
def storage(monkeypatch):
    system = MagicMock()
    system.geteuid.return_value = 0
    system.path.samestat = os.path.samestat
    system.O_DIRECTORY, system.O_NOFOLLOW, system.O_RDONLY = 1, 2, 4
    system.open.return_value = 8
    monkeypatch.setattr(volume_owner, "os", system)
    monkeypatch.setattr(volume_owner, "open", mock_open(read_data=b"1 2 3 / /data rw\n"), raising=False)
    return system


@pytest.mark.parametrize("mode", [0o2775, 0o700])
def test_repair_only_the_mount_root(storage, mode):
    before = directory(0, mode)
    storage.lstat.return_value = before
    storage.fstat.side_effect = [before, directory(1000, 0o700)]
    volume_owner.repair()
    assert storage.method_calls == [
        call.geteuid(), call.lstat("/data"), call.open("/data", 7), call.fstat(8),
        call.fchmod(8, 0o700), call.fchown(8, 1000, 1000), call.fsync(8), call.fstat(8), call.close(8),
    ]


def test_correct_owner_no_change(storage):
    storage.lstat.return_value = directory(1000, 0o700)
    volume_owner.repair()
    storage.open.assert_not_called()


@pytest.mark.parametrize("risk", ["unmounted", "owner", "mode", "replaced", "symlink", "not-root"])
def test_refuse_unexpected_storage(storage, monkeypatch, risk):
    info = directory(0, 0o2775)
    storage.lstat.return_value = info
    current = directory(0, 0o2775)
    storage.fstat.return_value = current
    if risk == "unmounted":
        monkeypatch.setattr(volume_owner, "open", mock_open(read_data=b"1 2 3 / / rw\n"))
    elif risk == "owner":
        current.st_uid = 17
    elif risk == "mode":
        current.st_mode = stat.S_IFDIR | 0o777
    elif risk == "replaced":
        current.st_ino += 1
    elif risk == "symlink":
        info.st_mode = stat.S_IFLNK
    else:
        storage.geteuid.return_value = 1000
    with pytest.raises(RuntimeError):
        volume_owner.repair()
    storage.fchmod.assert_not_called()
    storage.fchown.assert_not_called()


@pytest.mark.parametrize("risk", [
    "command", "args", "image", "capability", "credentials", "restart", "mount", "alias",
    "fsGroup", "service-account", "watcher", "other-api", "namespace", "extra-init", "host",
    "hook", "exec", "active-http",
])
def test_only_exact_probe_maintenance_is_accepted(risk):
    init = ownership_init()
    app = {"name": "api", "image": PROBE_IMAGE, "volumeMounts": [{"name": "tokens", "mountPath": "/data"}],
           "env": [{"name": "HOME", "value": "/data"}, {"name": "AUDI_AUTH0_ONLY", "value": "1"},
                   {"name": "AUDI_STARTUP_PROBE_ONLY", "value": "1"}, {"name": "AUDI_WATCH_INTERVAL", "value": "0"}]}
    app["livenessProbe"] = {"httpGet": {"path": "/health", "port": 8000}}
    app["readinessProbe"] = {"httpGet": {"path": "/ready", "port": 8000}}
    pod = {"automountServiceAccountToken": False, "initContainers": [init], "containers": [app],
           "volumes": [{"name": "tokens", "persistentVolumeClaim": {"claimName": "myaudi-api-tokens"}}]}
    data = {"kind": "Deployment", "metadata": {"name": "myaudi-api", "namespace": "myaudi-api"},
            "spec": {"replicas": 1, "strategy": {"type": "Recreate"}, "template": {"spec": pod}}}
    assert check_manifest(data, PROBE_IMAGE)
    if risk == "command":
        init["command"][-1] += "\npass"
    elif risk == "args":
        init["args"] = ["extra"]
    elif risk == "image":
        init["image"] = "example.invalid/tool:other"
    elif risk == "capability":
        init["securityContext"]["capabilities"]["add"].append("DAC_OVERRIDE")
    elif risk == "credentials":
        init["envFrom"] = [{"secretRef": {"name": "demo"}}]
    elif risk == "restart":
        init["restartPolicy"] = "Always"
    elif risk == "mount":
        init["volumeMounts"][0]["subPath"] = "other"
    elif risk == "alias":
        pod["volumes"].append(dict(pod["volumes"][0], name="other"))
    elif risk == "fsGroup":
        pod["securityContext"] = {"fsGroup": 1000}
    elif risk == "service-account":
        pod["automountServiceAccountToken"] = True
    elif risk == "watcher":
        app["env"][-1]["value"] = "900"
    elif risk == "other-api":
        app["image"] = "example.invalid/api:other"
    elif risk == "namespace":
        data["metadata"]["namespace"] = "other"
    elif risk == "extra-init":
        pod["initContainers"].append({"name": "other", "image": "example.invalid/init:v1"})
    elif risk == "hook":
        app["lifecycle"] = {"postStart": {"exec": {"command": ["other"]}}}
    elif risk == "exec":
        app["startupProbe"] = {"exec": {"command": ["other"]}}
    elif risk == "active-http":
        app["readinessProbe"]["httpGet"]["path"] = "/status"
    else:
        pod["hostNetwork"] = True
    assert not check_manifest(data, app["image"])
