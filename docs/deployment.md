# Deployment

How the image gets built, pushed to GHCR, and deployed to the homelab Kubernetes cluster via ArgoCD.

## Image build

The `Dockerfile` is multi-stage (PR #26): a `python:3.12-slim` builder stage installs deps into `/opt/venv` with a BuildKit pip cache mount, then the runtime stage copies just the venv plus `audi_connect/` and `server.py`. Final image runs as `USER 1000` and ships a `HEALTHCHECK` that hits `/health` every 30 s. Entry point: `uvicorn server:app --host 0.0.0.0 --port 8000`.

```mermaid
flowchart LR
    pr[PR opened] --> test[GHA: pytest]
    test -->|pass| build[GHA: docker build]
    build --> push[GHA: push to GHCR]
    push --> bump[GHA: bump tag in argocd-apps]
    bump --> argo[ArgoCD: detect change]
    argo --> sync[ArgoCD: sync to cluster]
    sync --> pod[K8s: rolling restart]
```

Workflow file: [.github/workflows/build.yml](../.github/workflows/build.yml).

- `pull_request` runs only `test` (no GHCR push).
- `push` to `main` runs `test` then `build` (gated by `needs: test`).
- `workflow_dispatch` publishes a selected branch without merging its PR. The
  `deploy` input defaults to `false`; set it explicitly to update an active
  GitOps deployment. Tests run first. Only `main` updates `latest`; branch
  publication uses the commit tag. A retired manifest is never reactivated by CI.
- The `build` job ends with a `sed` against `apps/myaudi-api/deployment.yaml` in the `argocd-apps` repo to bump the `image:` tag to the new SHA-7. ArgoCD picks up the commit and reconciles.

Image registry: `ghcr.io/john6810/myaudi-api`. Tags: `<short-sha>` plus `latest`
for `main` only. Publication alone does not alter HomeLab. An explicitly enabled
branch deployment updates the active service, not a separate staging environment.

```bash
gh workflow run build.yml --ref fix/62-eu-device-grant-diagnostic -f deploy=false
```

Before enabling deployment, verify one replica, `Recreate`, `HOME=/data`, and
the existing token PVC mounted at `/data`. Preserve its credentials on rollback.
Publication does not prove Audi authentication: check `/ready` separately.

**Current HomeLab state (2026-12-01):** the service was reactivated on explicit
request after its October 31 retirement. Its manifests are again under
`argocd-apps/apps/myaudi-api/`, selecting image `7b58c57`. Argo first reconciled
zero replicas, then one replica after verified Auth0 provisioning on the existing
PVC. [Activation commit 7e8d4d4](https://github.com/John6810/argocd-apps/commit/7e8d4d40b8c789106b0aef9d6b358086ea5383d3)
is Synced/Healthy: one Ready pod on `kame01`, no restart, matching image digest.
Existing secret/PVC identities are preserved. The watcher is disabled and the
four-hour cache remains. `/health`, `/ready` and authenticated `/status` return
200; missing API keys are rejected and a second status read uses the cache.
No physical vehicle command was sent. The local token copy is archived so that
only the server renews this session. To stop the service, set replicas to zero
in GitOps and retain the volume and secrets.

## Browser session provisioning

On a desktop with a browser, choose a private token directory and run:

```bash
install -d -m 700 ~/.local/share/myaudi-api
export AUDI_TOKEN_FILE="$HOME/.local/share/myaudi-api/session.audi_connect_tokens.json"
python main.py -c BE login --read-once
```

Credentials are saved atomically with mode 0600. Never commit, paste, log or
upload that file in an issue. The API server does not host the browser callback;
keep port 8080 local to the desktop, with no ingress or public forwarding.

Before transferring the file over an authenticated channel to the existing
server volume, stop all consumers of that session. Set its owner to the runtime
UID (1000) and keep mode 0600. Use `AUDI_TOKEN_FILE` to point to the mounted file,
or preserve the default `/data/.audi_connect_tokens.json` with `HOME=/data`.
Start only one server replica, then stop using the desktop copy: refresh tokens
may rotate and must not be shared by independent consumers. EU/Canada Auth0 does
not require stored Audi username/password; the REST API still needs its API key.
Keep the watcher disabled and the conservative cache/poll limits for validation.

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
  - `AUDI_USERNAME` (US/CN password flow only)
  - `AUDI_PASSWORD` (US/CN password flow only)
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

Once added, kubelet will only route traffic to the pod after `/ready` returns 200 (i.e. after the first successful login), and the cold-start budget covers the worst-case OAuth latency.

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
