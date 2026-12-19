# Deployment

How the image gets built, pushed to GHCR, and deployed to the homelab Kubernetes cluster via ArgoCD.

## Image build

The `Dockerfile` is multi-stage (PR #26): a `python:3.12-slim` builder stage installs deps into `/opt/venv` with a BuildKit pip cache mount, then the runtime stage copies just the venv plus `audi_connect/` and `server.py`. Final image runs as `USER 1000` (myaudi, private `HOME=/data`, mode 0700) and ships a `HEALTHCHECK` that hits `/health` every 30 s. Entry point: `uvicorn server:app --host 0.0.0.0 --port 8000 --workers 1`.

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

Both repository variables below default to disabled when absent. Keep both set to `false` or unset during migration. Keep the legacy Build & Push workflow disabled. Replacing the file does not establish that the DEV workflow is enabled.

1. [CI](../.github/workflows/ci.yml) runs the lock audit and network-isolated Python tests on PRs targeting main and merge groups. [DEV](../.github/workflows/build.yml) calls that same validation on pushes to main, without inheriting secrets. Test dependencies are constrained to the installed runtime versions. [Image checks](../.github/workflows/image-check.yml) run on PRs, merge groups and manual requests without publishing. See the [required check proposal](dependabot-pr64.md). For isolated P1.9 archives use the [lab procedure](homelab-p19.md).
2. Only a main push in John6810/myaudi-api with repository variable `DEV_PUBLISH_ENABLED=true` can publish a candidate after tests. The development job builds once, verifies the image with networking and health checks disabled, then pushes a unique `dev-<commit>-<run>-<attempt>` tag. The summary and 14-day artifact record the registry digest. No cluster or GitOps credentials belong in DEV. DEV currently ends at candidate publication. Automatic cluster deployment remains disabled.
3. [PROD](../.github/workflows/promote-prod.yml) requires repository variable `PROD_PROMOTION_ENABLED=true`, manual dispatch on main, an explicit confirmation, the successful DEV run ID and its exact `sha256:…` digest. The verification job checks the source workflow, repository, push event, branch, commit and result, then compares the immutable reference with the artifact from that attempt. Missing, expired or mismatched evidence blocks promotion. If main moves, validate a new candidate.
4. After approval in the protected `production` environment, the proposal job updates only the `api` container in `apps/myaudi-api/deployment.yaml` on a new branch of John6810/argocd-apps. It checks the namespace, deployment name, one replica, Recreate, UID 1000 and a writable `myaudi-api-tokens` PVC at `/data`. On containerd 1.6, a Pod with `runAsGroup` needs a Pod-level `runAsUser`. Containers specifying a group need an explicit or inherited user. Review external environment imports and storage separately. Unexpected manifest structure blocks the PR. No rebuild or direct write to GitOps main occurs.
5. The final decision is the human merge of the GitOps PR. Argo CD watches main and may restart the application immediately. Require explicit authorization for live Audi traffic before merging. For rollback, revert the GitOps change via a reviewed PR to the last verified digest. Keep that image available.

### Verify the first DEV publication

Enabling DEV does not replay a previous push. After the next merge, open **DEV - tests and candidate** in GitHub Actions and select the push to `main` for the merged commit.

1. Confirm that the dependency audit, offline Python tests and `candidate` job all succeeded. A skipped candidate means the run did not publish an image.
2. Find the `dev-<commit>-<run>-<attempt>` tag in the push log. Compare the returned SHA-256 digest with the run summary and the full `ghcr.io/john6810/myaudi-api@sha256:…` reference in `candidate.txt` from the `dev-candidate-<attempt>` artifact.
3. Keep `PROD_PROMOTION_ENABLED=false` during verification. You can check the digest without starting the application or dispatching a promotion.

### GitHub settings required before activation

- Protect both main branches, require passing checks, review workflow changes and prohibit force pushes and bypasses. Disable automatic merging for production changes. Confirm that GitOps branch or PR automations cannot deploy a proposal.
- Restrict `development` and `production` to protected main. Configure required reviewers on `production` and verify the review actually blocks a deployment before enabling promotion. YAML alone cannot enforce the environment's reviewer policy. If reviewers are unavailable, leave promotion disabled. Choose a reviewer arrangement compatible with the team size.
- Keep `GITOPS_PAT` only in the production environment. Remove legacy repository-wide access before activation. Limit it to Contents and Pull requests read/write on John6810/argocd-apps without branch protection bypass. DEV uses the built-in token with package write permission only in the candidate job. Never supply Audi credentials to Actions.
- Before first activation, validate P1.9 in isolation, confirm the package visibility and permissions, and verify the live manifest path and image pull access. A successful CI run alone does not authorize an Audi connection.

**Persistence:** mount a private persistent volume at `/data` writable by UID 1000. The image alone does not preserve state across replacement. A mount hides the image directory permissions: provision ownership and mode on the volume itself. Check existing mounts and migrate any prior token storage securely before rollout, or one-time approval may be needed again. The repository does not contain the live cluster manifest.

Production references use `ghcr.io/john6810/myaudi-api@sha256:<digest>`.

## Validate without publishing

Use [image-check](../.github/workflows/image-check.yml) on an isolated Linux runner. It runs on pull requests targeting main or by manual selection once the workflow is registered on the default branch. For a separate validation repository, include only this workflow, no publishing workflow, no deployment integrations or repository secrets, and a read-only token. Do not push to production main for validation. No source upload or run is required for the local alternative.

On an available Linux Docker engine with Python 3.12, from the validation worktree:

```sh
docker info --format '{{.OSType}}'  # must print linux
docker build -t myaudi-api:p19-local .
python scripts/validate_image.py myaudi-api:p19-local
```

The build may fetch base layers and hashed dependencies. The [validator](../scripts/validate_image.py) uses the already built image, two containers with no network, no additional capabilities, no health check and no host mounts. It creates and removes its own volume. Never provide an environment file or a real token volume. Retain the successful output alongside the source revision and image ID. A successful smoke test does not certify the permissions of a Kubernetes PVC.

## Kubernetes deployment

- Cluster: homelab two-node setup `kame01` (control-plane + worker) / `kame02` (worker), Ubuntu 24.04, K8s v1.32.
- GitOps: ArgoCD ApplicationSet auto-discovering `apps/*/` in the `argocd-apps` repo; `apps/myaudi-api/` holds the manifests for this service.
- Namespace: `myaudi-api`.
- Replicas: **1** by design (cf [architecture.md](architecture.md) — single-replica invariant). Strategy: `Recreate` (no rolling — there's only one pod and the in-process state can't be split).
- Resource requests typical for the API tier: `~50m CPU / 128Mi memory request`, `200m / 256Mi limit`. Adjust if metrics show pressure.

## Secrets

Sealed-secrets, NOT raw `kubectl create secret`. The plaintext never lands in any repo.

- Sealed-secret name: `audi-credentials` (namespace `myaudi-api`).
- Required keys:
  - `AUDI_USERNAME`
  - `AUDI_PASSWORD`
  - `AUDI_SPIN` (only if you want lock/unlock; otherwise omit and the server runs without those endpoints' write capability)
  - `AUDI_API_KEY` — strongly recommended; without it, all protected endpoints return 503
  - `AUDI_WEBHOOK_SECRET` — only if `AUDI_WEBHOOK_URL` is also set and you want signed webhooks
- Referenced in `deployment.yaml` via `envFrom: - secretRef: name: audi-credentials`.

To rotate `AUDI_API_KEY`:

```bash
NEW=$(python -c "import secrets; print(secrets.token_urlsafe(32))")
kubectl create secret generic audi-credentials -n myaudi-api \
  --from-literal=AUDI_API_KEY="$NEW" \
  --dry-run=client -o yaml | \
  kubeseal --controller-namespace kube-system -o yaml > sealed-patch.yaml
# merge into argocd-apps/apps/myaudi-api/sealed-secret.yaml, commit, push.
# ArgoCD reconciles, the new pod starts with the new key.
# Don't forget to propagate the new key to consumers (n8n, HA, etc.).
```

## Probes — status: PENDING

Not wired in `argocd-apps` yet. Tracked as a follow-up. Expected manifests:

```yaml
livenessProbe:
  httpGet: { path: /health, port: 8000 }
  periodSeconds: 30
  failureThreshold: 3
readinessProbe:
  httpGet: { path: /ready, port: 8000 }
  periodSeconds: 10
  failureThreshold: 3
startupProbe:
  httpGet: { path: /health, port: 8000 }
  periodSeconds: 10
  failureThreshold: 12  # 2 min budget for the OAuth 13-step on cold start
```

Once added, the readiness probe keeps the Pod out of service before authentication and during the 15-minute OAuth cooldown. After a temporary refresh failure, the probe allows requests again at the deadline so that the next request can retry. The probe itself never contacts Audi.

## ServiceMonitor — status: PENDING

Also a follow-up in `argocd-apps`. The Service must expose port 8000 with `name: http`. Expected ServiceMonitor:

```yaml
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: myaudi-api
  namespace: myaudi-api
  labels:
    release: kube-prometheus-stack   # confirm with: kubectl get prometheus -A -o jsonpath='{.items[*].spec.serviceMonitorSelector}'
spec:
  selector:
    matchLabels: { app: myaudi-api }
  endpoints:
    - port: http
      path: /metrics
      interval: 30s
```

Confirm the `release:` label matches the kube-prometheus-stack instance running on the cluster — the chart's default selector key, but it can be overridden.

## Consumers

Known clients calling this service in the homelab:

- **n8n** — workflows (meal-planner and others) hit `/brief` or specific `/{vin}/...` endpoints. Sends `X-API-Key`. If the webhook signing is enabled, the n8n webhook nodes that receive Audi state changes must verify the `X-Audi-Signature` header.
- **Home Assistant** — `command_line` sensor invoking `ha_sensor.py` (CLI path, not REST). Reads the same `.env`. No `X-API-Key` involved here.
- **Jordan-bot** — Discord bot, REST consumer. Sends `X-API-Key`.

When `AUDI_API_KEY` is rotated, all REST consumers above must be updated. The CLI consumer (Home Assistant via `ha_sensor.py`) is unaffected.
