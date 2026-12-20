# Deployment

How the image gets built, pushed to GHCR, and deployed to the homelab Kubernetes cluster via ArgoCD.

## Image build

The `Dockerfile` is multi-stage (PR #26): a `python:3.12-slim` builder stage installs hashed binary packages from requirements.lock into `/opt/venv` and runs pip check, then the runtime stage copies just the venv plus `audi_connect/`, `server.py` and `NOTICE.md`. Final image runs as `USER 1000` (myaudi, private `HOME=/data`, mode 0700) and ships a `HEALTHCHECK` that hits `/health` every 30 s. Uvicorn runs one worker on port 8000.

**Single writer:** Keep the image command unchanged. The explicit worker count takes precedence over worker defaults imported via `envFrom`. The promotion check rejects command or argument overrides and requires any explicit `WEB_CONCURRENCY` or `UVICORN_WORKERS` setting to be the literal string `1`. Only the API container may mount the token claim. Additional volume aliases and access by sidecars or init containers (even read-only) are rejected to keep refresh tokens private.

## Existing Auth0 session on a persistent volume

Set `AUDI_AUTH0_ONLY=1` for the server when the volume already holds a
provisioned Auth0 session. Keep `AUDI_WATCH_INTERVAL=0` for passive operation.
The server reads the existing file, renews it once if due, persists any
rotation before inventory, then requests inventory once. It never falls
back to password, device grant or browser login in this mode. A missing,
expired or rejected session leaves readiness unavailable. Authentication
failures in this mode require operator review before restarting.
Never replace a rotated session with an older backup to roll back the image.

## DEV and manual production promotion

```mermaid
flowchart LR
    pr[Pull request] --> ci[Tests and offline image checks]
    main[Push to main] --> test[Tests]
    test -->|DEV publishing enabled| build[Build and offline smoke test]
    build --> dev[GHCR dev tag and digest record]
    dev -->|Manual dispatch with run ID and digest| verify[Match DEV run to main]
    verify -->|Production approval| review[GitOps pull request]
    review -->|Explicit human merge| argo[Argo CD sync]
```

Both repository variables below default to disabled when absent. Check actual settings separately; do not change them during review.

1. [CI](../.github/workflows/ci.yml) runs the lock audit and network-isolated Python tests on PRs targeting main and merge groups. [DEV](../.github/workflows/build.yml) calls that same validation on pushes to main, without inheriting secrets. Test dependencies are constrained to the installed runtime versions. [Image checks](../.github/workflows/image-check.yml) run on PRs, merge groups and manual requests without publishing. See the [required check proposal](dependabot-pr64.md). For isolated P1.9 archives use the [lab procedure](homelab-p19.md).
2. Only a main push in the application repository with repository variable `DEV_PUBLISH_ENABLED=true` can publish a candidate after tests. The development job builds once for linux/amd64, verifies the image with networking and health checks disabled, then pushes a unique `dev-<commit>-<run>-<attempt>` tag. The summary and 14-day artifact record the registry digest. No cluster or GitOps credentials belong in DEV. DEV currently ends at candidate publication. Automatic cluster deployment remains disabled.
3. [PROD](../.github/workflows/promote-prod.yml) requires repository variable `PROD_PROMOTION_ENABLED=true`, manual dispatch on main, an explicit confirmation, the successful DEV run ID and its exact `sha256:…` digest. The verification job checks the source workflow, repository, push event, branch, commit and result, then compares the immutable reference with the artifact from that attempt. Missing, expired or mismatched evidence blocks promotion. If main moves, validate a new candidate.
4. After approval in the protected `production` environment, the proposal job updates only the `api` container in `apps/myaudi-api/deployment.yaml` on a new branch of the private GitOps repository. It checks the namespace, deployment name, one replica, Recreate, UID 1000 and a writable `myaudi-api-tokens` PVC at `/data`. On containerd 1.6, a Pod with `runAsGroup` needs a Pod-level `runAsUser`. Containers specifying a group need an explicit or inherited user. Review external environment imports and storage separately. Unexpected manifest structure blocks the PR. No rebuild or direct write to GitOps main occurs.
5. The final decision is the human merge of the GitOps PR. Argo CD watches main and may restart the application immediately. Require explicit authorization for live Audi traffic before merging. For rollback, revert the GitOps change via a reviewed PR to the last verified digest. Keep that image available.

### One-shot Auth0 restoration test (service outage)

The optional `startup_probe=true` promotion input proposes the tested image **and** `AUDI_STARTUP_PROBE_ONLY=1` in the same GitOps change. Never deploy the flag against an older image or merge an earlier unguarded proposal. Normal promotion leaves the flag absent. Neither workflow approval nor merging application code authorizes live traffic.

Before a human GitOps merge, confirm the maintenance window, separate traffic authorization, one worker, strict Auth0, watcher off, no independent consumers and continuity of the same private PVC. The Linux process requires UID 1000, `HOME=/data`, and a mounted directory owned by UID 1000 with mode 0700. Check actual ownership and permissions: group policies may change them. A mount alone does not establish persistence. Do not mount production storage in a test.

The server exclusively creates an empty `/data/.myaudi-startup-probe.used` marker and syncs it and the directory before opening a session. The marker is independent of the image and is never automatically removed. An existing marker, unsafe settings or storage failure blocks the attempt. A missing session, cancellation, timeout or failed exchange never rearms it. The isolated client allows only an optional Auth0 refresh followed by one inventory request, without redirects or retries. No browser, telemetry, commands or watcher. This does not test initial sign-in.

During the entire probe, liveness stays available, readiness and authorized business routes return 503, and Argo CD may report an unhealthy rollout. Use existing sanitized logs to distinguish completion, failure and refusal. Do not restart, clear the marker, roll back credentials or retry. Normal promotions refuse a manifest containing the flag. Leaving probe mode requires a separately reviewed GitOps change and new authorization for normal traffic, including any restart or rollback.

### Temporary directory ownership repair for the guarded probe

The existing CSI volume root was observed as UID 0, GID 1000, mode 2775. Removing `fsGroup` prevents further group permission changes but does not restore ownership. For this migration only, [the validator](../scripts/check_deployment.py) recognizes one exact non-restartable init container with the pinned probe image and the isolated [directory-only command](../scripts/volume_owner.py). No service account token, secret imports, application startup or network calls in that command. UID 0 retains only CHOWN and uses a read-only root filesystem. The API itself stays UID 1000.

The init command checks the mount, restricts the directory to 0700, then transfers it to 1000:1000 using the same descriptor. It never enumerates children or changes files. A partially completed chmod is recoverable; an already private directory is left alone. Unexpected ownership or permissions stop startup. Preserve the same PVC and do not restore group access. Remove the temporary init container on a separately authorized exit from probe mode, without reverting the directory permissions.

### Verify a DEV publication

Enabling DEV does not replay a previous push. After the next merge, open **DEV - tests and candidate** in GitHub Actions and select the push to `main` for the merged commit.

1. Confirm that the dependency audit, offline Python tests and `candidate` job all succeeded. A skipped candidate means the run did not publish an image.
2. Find the `dev-<commit>-<run>-<attempt>` tag in the push log. Compare the returned SHA-256 digest with the run summary and the full `ghcr.io/<owner>/myaudi-api@sha256:…` reference in `candidate.txt` from the `dev-candidate-<attempt>` artifact.
3. You can check the digest without starting the application or dispatching a promotion.

### GitHub settings required before activation

- Protect both main branches, require passing checks, review workflow changes and prohibit force pushes and bypasses. Disable automatic merging for production changes. Confirm that GitOps branch or PR automations cannot deploy a proposal.
- Restrict `development` and `production` to protected main. Configure required reviewers on `production` and verify the review actually blocks a deployment before enabling promotion. YAML alone cannot enforce the environment's reviewer policy. If reviewers are unavailable, leave promotion disabled. Choose a reviewer arrangement compatible with the team size.
- Keep `GITOPS_PAT` only in the production environment. Remove legacy repository-wide access before activation. Limit it to Contents and Pull requests read/write on the private GitOps repository without branch protection bypass. DEV uses the built-in token with package write permission only in the candidate job. Never supply Audi credentials to Actions.
- Before promotion, confirm the package visibility and permissions, and verify the live manifest path and image pull access. A successful CI run alone does not authorize an Audi connection.

**Persistence:** mount a private persistent volume at `/data` writable by UID 1000. The image alone does not preserve state across replacement. A mount hides the image directory permissions: provision ownership and mode on the volume itself. Check existing mounts and migrate any prior token storage securely before rollout, or one-time approval may be needed again. The repository does not contain the live cluster manifest.

Production references use `ghcr.io/<owner>/myaudi-api@sha256:<digest>`.

## Validate without publishing

Use [image-check](../.github/workflows/image-check.yml) on an isolated Linux runner. It runs on pull requests targeting main or by manual selection once the workflow is registered on the default branch. For a separate validation repository, include only this workflow, no publishing workflow, no deployment integrations or repository secrets, and a read-only token. Do not push to production main for validation. No source upload or run is required for the local alternative.

On an available Linux Docker engine with Python 3.12, from the validation worktree:

```sh
docker info --format '{{.OSType}}'  # must print linux
docker build -t myaudi-api:p19-local .
python scripts/validate_image.py myaudi-api:p19-local
```

The build may fetch base layers and hashed dependencies. The [validator](../scripts/validate_image.py) uses the already built image, two containers with no network, no additional capabilities, no health check and no host mounts. It creates and removes its own volume. Never provide an environment file or a real token volume. Retain the successful output alongside the source revision and image ID. A successful smoke test does not certify the permissions of a Kubernetes PVC.

## Production review

The proposal rechecks main after approval. [Image substitution](../scripts/propose_image.py) and [manifest validation](../scripts/check_deployment.py) support a Deployment alone or a Namespace followed by that Deployment. Reject unrelated changes. Verify GitOps CI, image pull access, group permissions, imported environment values and the [rollback plan](rollback.md) independently. Never use latest, RollingUpdate or direct cluster writes.

Require a private writable persistent home (0700, session 0600), one worker and no other session consumer. Check group access separately; do not introduce a group override without a compatible user. In strict mode the server does not require legacy login credentials. Protected routes still require an API key. Keep secrets out of manifests, shell arguments and logs.

Treat GitOps as desired state, not runtime evidence. Consult the [runbook](runbook.md) for passive validation. No restart, authentication or live smoke test is implied by approval of documentation or an image.
