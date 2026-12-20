"""Offline release gates: parse workflow data, never invoke publishing commands."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
BUILD = yaml.safe_load((ROOT / ".github/workflows/build.yml").read_text())["jobs"]["candidate"]


def test_dependabot_groups_only_routine_version_updates():
    config = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text())
    assert config["version"] == 2
    assert {u["package-ecosystem"] for u in config["updates"]} == {"pip", "github-actions"}
    for update in config["updates"]:
        group, = update["groups"].values()
        assert group["applies-to"] == "version-updates"
        assert group["patterns"] == ["*"]
        assert set(group["update-types"]) == {"patch", "minor"}
        assert "ignore" not in update


@pytest.mark.parametrize("filename", ["build.yml", "ci.yml", "image-check.yml", "p19-build-offline.yml", "promote-prod.yml"])
def test_actions_are_pinned_to_full_revisions(filename):
    pipeline = yaml.safe_load((ROOT / ".github/workflows" / filename).read_text())
    for job in pipeline["jobs"].values():
        if "uses" in job:
            assert filename == "build.yml" and job == {"uses": "./.github/workflows/ci.yml"}
            continue
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"])


def test_required_checks_match_read_only_jobs():
    policy = json.loads((ROOT / ".github/required-checks.json").read_text())
    assert policy["strict"] is True
    expected = {"python-offline", "locked-dependencies", "image"}
    assert {check["context"] for check in policy["checks"]} == expected
    assert all(check["app_id"] == 15368 for check in policy["checks"])
    names = []
    for filename in ("ci.yml", "image-check.yml"):
        source = (ROOT / ".github/workflows" / filename).read_text()
        workflow = yaml.load(source, Loader=yaml.BaseLoader)
        assert workflow["on"]["pull_request"] == {"branches": ["main"]}
        assert workflow["on"]["merge_group"] == {"types": ["checks_requested"]}
        assert workflow["permissions"] == {"contents": "read"}
        assert "secrets." not in source and "continue-on-error" not in source
        for key, job in workflow["jobs"].items():
            assert not {"environment", "permissions", "if"}.intersection(job)
            names.append(job.get("name", key))
    assert sorted(names) == sorted(expected)


def test_ci_checks_the_complete_lock_and_runs_pytest_offline():
    source = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "pip_audit --strict --disable-pip --require-hashes -r requirements.lock" in source
    assert "--ignore-vuln" not in source
    assert source.index("--network none") < source.index("python -m pytest")
    assert "--cov-fail-under=90" in source and "-W error" in source


def test_dev_reuses_isolated_ci_and_preserves_audited_versions():
    workflow = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    assert "workflow_call" in workflow["on"]
    build = workflow["jobs"]["tests"]["steps"][1]["run"]
    assert build.index("--require-hashes -r requirements.lock") < build.index("pip freeze")
    assert "pip freeze --all > /tmp/runtime.txt" in build
    assert "-c /tmp/runtime.txt -r requirements-dev.txt" in build


def test_p19_archive_is_manual_private_and_never_promotes():
    source = (ROOT / ".github/workflows/p19-build-offline.yml").read_text()
    workflow = yaml.load(source, Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    assert set(workflow["jobs"]) == {"archive"}
    job = workflow["jobs"]["archive"]
    assert job["if"] == "github.event.repository.private == true"
    assert "permissions" not in job and "environment" not in job
    checkout, build, upload = job["steps"]
    assert checkout["with"]["persist-credentials"] == "false"
    for forbidden in ("secrets.", "ghcr.io", "docker push", "--push", "docker login", "kubectl", "git push"):
        assert forbidden not in source.lower()
    script = build["run"]
    assert "--platform linux/amd64 --load" in script
    assert script.index("validate_image.py") < script.index("docker image save") < script.index("sha256sum --check")
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert upload["with"]["retention-days"] == "1"
    assert upload["with"]["path"].splitlines() == [
        "${{ runner.temp }}/p19-export/myaudi-p19.tar",
        "${{ runner.temp }}/p19-export/myaudi-p19.tar.sha256",
    ]


def test_dev_cannot_deploy():
    source = (ROOT / ".github/workflows/build.yml").read_text()
    workflow = yaml.load(source, Loader=yaml.BaseLoader)
    assert workflow["on"] == {"push": {"branches": ["main"]}}
    assert workflow["permissions"] == {"contents": "read"}
    assert set(workflow["jobs"]) == {"test", "candidate"}
    assert " ".join(BUILD["if"].split()) == (
        "github.repository == 'John6810/myaudi-api' && github.event_name == 'push' && "
        "github.ref == 'refs/heads/main' && vars.DEV_PUBLISH_ENABLED == 'true'"
    )
    assert BUILD["permissions"] == {"contents": "read", "packages": "write"}
    assert BUILD["environment"] == "development"
    assert BUILD["needs"] == "test"
    test = workflow["jobs"]["test"]
    assert test == {"uses": "./.github/workflows/ci.yml"}
    assert "pytest" not in source
    for forbidden in ("GITOPS_PAT", "git push", "kubectl", "argocd-apps", ":latest", "production"):
        assert forbidden not in source


def test_production_requires_review_of_exact_dev_image():
    source = (ROOT / ".github/workflows/promote-prod.yml").read_text()
    workflow = yaml.load(source, Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["on"]["workflow_dispatch"]["inputs"]["confirm"]["default"] == "false"
    assert workflow["on"]["workflow_dispatch"]["inputs"]["startup_probe"]["default"] == "false"
    assert 'python3 scripts/propose_image.py "$manifest" "$IMAGE" "$STARTUP_PROBE"' in source
    assert 'STARTUP_PROBE: ${{ inputs.startup_probe }}' in source
    assert workflow["permissions"] == {"contents": "read"}
    assert set(workflow["jobs"]) == {"verify", "propose"}
    verify, propose = workflow["jobs"]["verify"], workflow["jobs"]["propose"]
    assert "secrets." not in str(verify)
    assert " ".join(verify["if"].split()) == (
        "github.repository == 'John6810/myaudi-api' && github.event_name == 'workflow_dispatch' && "
        "github.ref == 'refs/heads/main' && inputs.confirm && vars.PROD_PROMOTION_ENABLED == 'true'"
    )
    assert propose["needs"] == "verify" and propose["environment"] == "production"
    assert source.index("scripts/propose_image.py") < source.index("scripts/check_deployment.py") < source.index("push origin")
    assert "needs.verify.result == 'success'" in propose["if"]
    for required in ('.path == ".github/workflows/build.yml"', '.conclusion == "success"', ".head_sha == $sha",
                     "dev-candidate-$attempt", "cmp -", "scripts/propose_image.py", "gh pr create", "HEAD:refs/heads/$branch"):
        assert required in source
    for forbidden in ("packages: write", "docker build", "docker push", "kubectl", "gh pr merge", "--force"):
        assert forbidden not in source


def test_runtime_has_private_home_and_non_root_user():
    runtime = (ROOT / "Dockerfile").read_text().split("FROM python:3.12-slim")[-1]
    assert "HOME=/data" in runtime
    assert "useradd" in runtime and "--uid 1000" in runtime
    assert "chmod 700" in runtime
    assert "USER 1000" in runtime
    cmd = json.loads(runtime.strip().splitlines()[-1].removeprefix("CMD "))
    assert cmd == ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]


def test_only_tested_dev_candidate_is_published():
    _, build, login, push, record = BUILD["steps"]
    assert "docker build" in build["run"] and "scripts/validate_image.py" in build["run"]
    assert "docker/login-action" in login["uses"]
    assert 'docker push "$CANDIDATE"' in push["run"]
    assert "sha256:" in push["run"] and "candidate.txt" in push["run"]
    assert record["with"]["name"] == "dev-candidate-${{ github.run_attempt }}"


@pytest.mark.parametrize("replicas,strategy,allowed", [
    (1, "Recreate", True), (2, "Recreate", False), (0, "Recreate", False),
    (True, "Recreate", False), (1, "RollingUpdate", False), (None, None, False),
])
def test_deployment_gate(tmp_path, replicas, strategy, allowed):
    manifest = tmp_path / "deployment.yaml"
    manifest.write_text(yaml.safe_dump({
        "kind": "Deployment", "metadata": {"name": "myaudi-api"},
        "spec": {"replicas": replicas, "strategy": {"type": strategy}},
    }))
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_deployment.py"), str(manifest)],
        capture_output=True, check=False,
    )
    assert result.returncode == (0 if allowed else 1)


@pytest.mark.parametrize("image,allowed", [("example/app:old", False), ("example/app:new", True)])
def test_gate_rejects_silent_tag_replacement_failure(tmp_path, image, allowed):
    manifest = tmp_path / "deployment.yaml"
    manifest.write_text(yaml.safe_dump(candidate(image)))
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_deployment.py"), str(manifest), "example/app:new"],
        capture_output=True, check=False,
    )
    assert result.returncode == (0 if allowed else 1)


def candidate(image):
    container = {
        "image": image,
        "env": [{"name": "HOME", "value": "/data"}],
        "volumeMounts": [{"name": "state", "mountPath": "/data"}],
    }
    pod = {
        "containers": [container],
        "volumes": [{"name": "state", "persistentVolumeClaim": {"claimName": "myaudi-api-tokens"}}],
    }
    return {"kind": "Deployment", "spec": {
        "replicas": 1, "strategy": {"type": "Recreate"}, "template": {"spec": pod},
    }}


@pytest.mark.parametrize("risk", [
    "root", "privileged", "duplicate", "readonly", "ephemeral", "no_mount", "wrong_home", "old_mount",
])
def test_candidate_rejects_unsafe_runtime(tmp_path, risk):
    from scripts.check_deployment import check_deployment

    image = "example/app:new"
    data = candidate(image)
    pod = data["spec"]["template"]["spec"]
    container = pod["containers"][0]
    if risk == "root":
        pod["securityContext"] = {"runAsUser": 0}
    elif risk == "privileged":
        container["securityContext"] = {"privileged": True}
    elif risk == "duplicate":
        pod["containers"].append({"image": "example/app:old"})
    elif risk == "readonly":
        container["volumeMounts"][0]["readOnly"] = True
    elif risk == "ephemeral":
        pod["volumes"] = [{"name": "state", "emptyDir": {}}]
    elif risk == "no_mount":
        del container["volumeMounts"]
    elif risk == "wrong_home":
        container["env"] = [{"name": "HOME", "value": "/tmp"}]
    elif risk == "old_mount":
        container["volumeMounts"][0]["mountPath"] = "/home/myaudi"
    path = tmp_path / "deployment.yaml"
    path.write_text(yaml.safe_dump(data))
    assert not check_deployment(path, image)


@pytest.mark.parametrize("risk", [None, "legacy", "watcher", "duplicate", "already-set", "subpath"])
def test_probe_proposal_is_atomic_and_requires_strict_storage(tmp_path, risk):
    from scripts.propose_image import REPO, propose

    data = candidate(REPO + "@sha256:" + "a" * 64)
    data["metadata"] = {"name": "myaudi-api", "namespace": "myaudi-api"}
    app = data["spec"]["template"]["spec"]["containers"][0]
    app["name"] = "api"
    app["env"].extend([
        {"name": "AUDI_AUTH0_ONLY", "value": "0" if risk == "legacy" else "1"},
        {"name": "AUDI_WATCH_INTERVAL", "value": "900" if risk == "watcher" else "0"},
    ])
    flag = {"name": "AUDI_STARTUP_PROBE_ONLY", "value": "1"}
    if risk == "duplicate":
        app["env"].append(dict(app["env"][1]))
    if risk == "already-set":
        app["env"].append(flag)
    if risk == "subpath":
        app["volumeMounts"][0]["subPathExpr"] = "$(POD_NAME)"
    path = tmp_path / "deployment.yaml"
    raw = yaml.safe_dump(data).replace("env:\n", "env:\n          # settings\n").replace("\n", "\r\n").encode()
    path.write_bytes(raw)
    image = REPO + "@sha256:" + "b" * 64
    if risk:
        with pytest.raises(ValueError):
            propose(path, image, startup_probe=True)
        if risk == "already-set":
            with pytest.raises(ValueError):
                propose(path, image)
        assert path.read_bytes() == raw
    else:
        propose(path, image, startup_probe=True)
        app["image"] = image
        app["env"].insert(1, flag)
        assert yaml.safe_load(path.read_bytes()) == data
        assert b"# settings\r\n" in path.read_bytes()


@pytest.mark.parametrize("layout", ["single", "gitops"])
@pytest.mark.parametrize("old", [":v1", "@sha256:" + "a" * 64])
def test_change_only_production_image(tmp_path, old, layout):
    from scripts.check_deployment import check_deployment
    from scripts.propose_image import REPO, propose

    path = tmp_path / "deployment.yaml"
    data = candidate(REPO + old)
    data["metadata"] = {"name": "myaudi-api", "namespace": "myaudi-api"}
    data["spec"]["template"]["spec"]["containers"][0]["name"] = "api"
    data["apiVersion"] = "apps/v1"
    text = yaml.safe_dump(data).replace(REPO + old, f'"{REPO}{old}"  # keep me')
    if layout == "gitops":
        text = ("apiVersion: v1\nkind: Namespace\nmetadata:\n  name: myaudi-api\n"
                "  annotations:\n    argocd.argoproj.io/sync-options: Prune=confirm,Delete=confirm\n"
                "---\n" + text)
    raw = text.replace("\n", "\r\n").encode()
    path.write_bytes(raw)
    new = REPO + "@sha256:" + "b" * 64
    propose(path, new)
    assert path.read_bytes() == raw.replace((REPO + old).encode(), new.encode())
    assert check_deployment(path, new)
    assert not check_deployment(path, REPO + old)


@pytest.mark.parametrize("risk", [
    "wrong_ns", "foreign", "reversed", "duplicate", "extra", "empty", "wrong_version",
    "wrong_target", "two_replicas", "ambiguous_image",
])
def test_reject_unsafe_gitops_stream_without_writing(tmp_path, risk):
    from scripts.check_deployment import check_deployment
    from scripts.propose_image import REPO, propose

    image = REPO + ":v1"
    ns = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "myaudi-api"}}
    deploy = candidate(image)
    deploy.update(apiVersion="apps/v1", metadata={"name": "myaudi-api", "namespace": "myaudi-api"})
    deploy["spec"]["template"]["spec"]["containers"][0]["name"] = "api"
    docs = [ns, deploy]
    if risk == "wrong_ns":
        ns["metadata"]["name"] = "other"
    elif risk == "foreign":
        ns["kind"] = "Service"
    elif risk == "reversed":
        docs.reverse()
    elif risk == "duplicate":
        docs[0] = deploy
    elif risk == "extra":
        docs.append(ns)
    elif risk == "empty":
        docs[0] = None
    elif risk == "wrong_version":
        deploy["apiVersion"] = "apps/v2"
    elif risk == "wrong_target":
        deploy["metadata"]["namespace"] = "other"
    elif risk == "two_replicas":
        deploy["spec"]["replicas"] = 2
    elif risk == "ambiguous_image":
        ns["metadata"]["annotations"] = {"image": image}
    path = tmp_path / "deployment.yaml"
    raw = yaml.safe_dump_all(docs).encode()
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        propose(path, REPO + "@sha256:" + "b" * 64)
    assert path.read_bytes() == raw
    if risk != "ambiguous_image":
        assert not check_deployment(path, image)


@pytest.mark.parametrize("risk", [
    "namespace", "container", "tag", "replicas", "repository", "duplicate",
    "pod_group", "container_group", "init_group", "pod_group_container_uid", "wrong_claim",
    "workers", "wrapper", "WEB_CONCURRENCY", "UVICORN_WORKERS", "dynamic_workers",
    "sidecar", "init", "native_sidecar", "alias", "readonly_sidecar", "device",
])
def test_unsafe_promotion_does_not_write(tmp_path, risk):
    from scripts.check_deployment import check_manifest
    from scripts.propose_image import REPO, propose

    path = tmp_path / "deployment.yaml"
    data = candidate(("other/app" if risk == "repository" else REPO) + ":v1")
    data["metadata"] = {"name": "myaudi-api", "namespace": "dev" if risk == "namespace" else "myaudi-api"}
    pod = data["spec"]["template"]["spec"]
    containers = pod["containers"]
    if risk in ("pod_group", "pod_group_container_uid"):
        pod["securityContext"] = {"runAsGroup": 1000}
    if risk == "pod_group_container_uid":
        containers[0]["securityContext"] = {"runAsUser": 1000}
    if risk == "container_group":
        containers[0]["securityContext"] = {"runAsGroup": 1000}
    if risk == "init_group":
        pod["initContainers"] = [{"name": "init", "image": "example/init:v1", "securityContext": {"runAsGroup": 1000}}]
    if risk == "wrong_claim":
        pod["volumes"][0]["persistentVolumeClaim"]["claimName"] = "other"
    if risk == "workers":
        containers[0]["args"] = ["uvicorn", "server:app", "--workers", "2"]
    if risk == "wrapper":
        containers[0]["command"] = ["sh", "-c", "uvicorn server:app --workers=2"]
    if risk in ("WEB_CONCURRENCY", "UVICORN_WORKERS"):
        containers[0]["env"].append({"name": risk, "value": "2"})
    if risk == "dynamic_workers":
        containers[0]["env"].append({"name": "WEB_CONCURRENCY", "valueFrom": {
            "configMapKeyRef": {"name": "config", "key": "count"},
        }})
    if risk in ("sidecar", "init", "native_sidecar", "alias", "readonly_sidecar", "device"):
        mount = {"name": "state", "mountPath": "/other"}
        helper = {"name": "helper", "image": "example/helper:v1", "volumeMounts": [mount]}
        if risk == "alias":
            pod["volumes"].append(dict(pod["volumes"][0], name="alias"))
            mount["name"] = "alias"
        if risk == "readonly_sidecar":
            mount["readOnly"] = True
        if risk == "device":
            del helper["volumeMounts"]
            helper["volumeDevices"] = [{"name": "state", "devicePath": "/dev/state"}]
        if risk == "native_sidecar":
            helper["restartPolicy"] = "Always"
        if risk in ("init", "native_sidecar"):
            pod["initContainers"] = [helper]
        else:
            containers.append(helper)
    containers[0]["name"] = "other" if risk == "container" else "api"
    if risk == "replicas":
        data["spec"]["replicas"] = 2
    if risk == "duplicate":
        containers.append(containers[0].copy())
    if risk not in ("namespace", "tag", "repository"):
        assert not check_manifest(data)
    path.write_text(yaml.safe_dump(data))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        propose(path, REPO + (":latest" if risk == "tag" else "@sha256:" + "b" * 64))
    assert path.read_bytes() == before


@pytest.mark.parametrize("restartable", [False, True])
@pytest.mark.parametrize("reference", [
    "ghcr.io/john6810/myaudi-api",
    "ghcr.io/john6810/myaudi-api:other",
    "ghcr.io/john6810/myaudi-api@sha256:" + "a" * 64,
    "ghcr.io/john6810/myaudi-api:other@sha256:" + "a" * 64,
    "mirror.example:5000/team/myaudi-api:other",
    "localhost/myaudi-p19:fixture",
])
def test_no_myaudi_init_even_without_token_mount(tmp_path, reference, restartable):
    from scripts.check_deployment import check_manifest
    from scripts.propose_image import REPO, propose

    data = candidate(REPO + ":v1")
    data["metadata"] = {"name": "myaudi-api", "namespace": "myaudi-api"}
    pod = data["spec"]["template"]["spec"]
    pod["containers"][0]["name"] = "api"
    extra = {"name": "extra", "image": reference}
    if restartable:
        extra["restartPolicy"] = "Always"
    pod["initContainers"] = [{"name": "setup", "image": "example/setup:v1"}, extra]
    assert not check_manifest(data)
    path = tmp_path / "deployment.yaml"
    before = yaml.safe_dump(data).encode()
    path.write_bytes(before)
    with pytest.raises(ValueError, match="unsafe deployment"):
        propose(path, REPO + "@sha256:" + "b" * 64)
    assert path.read_bytes() == before


def test_single_worker_allows_unrelated_volumes_and_imported_environment():
    from scripts.check_deployment import check_manifest

    data = candidate("example/app:new")
    pod = data["spec"]["template"]["spec"]
    app = pod["containers"][0]
    app["name"] = "api"
    app["envFrom"] = [{"secretRef": {"name": "fixture"}}]
    pod["initContainers"] = [{"name": "setup", "image": "mirror.example:5000/team/myaudi-api-tools:v1"}]
    app["env"].append({"name": "WEB_CONCURRENCY", "value": "1"})
    pod["volumes"].append({"name": "scratch", "emptyDir": {}})
    pod["containers"].append({"name": "helper", "image": "example/helper:v1",
                              "volumeMounts": [{"name": "scratch", "mountPath": "/tmp"}]})
    assert check_manifest(data, "example/app:new")
    assert check_manifest(data)


@pytest.mark.parametrize("scope", ["pod", "container", "inherited", "fsGroup"])
def test_compatible_group_settings(scope):
    from scripts.check_deployment import check_manifest

    data = candidate("example/app:new")
    pod = data["spec"]["template"]["spec"]
    app = pod["containers"][0]
    if scope == "fsGroup":
        pod["securityContext"] = {"runAsNonRoot": True, "fsGroup": 1000}
    elif scope == "inherited":
        pod["securityContext"] = {"runAsUser": 1000}
        app["securityContext"] = {"runAsGroup": 1000}
    else:
        target = pod if scope == "pod" else app
        target["securityContext"] = {"runAsUser": 1000, "runAsGroup": 1000}
    assert check_manifest(data, "example/app:new")
