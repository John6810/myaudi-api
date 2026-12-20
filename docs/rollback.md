# Image rollback through GitOps

Preparation is read-only. This procedure grants no publication, merge, cluster or Audi authorization.

1. Identify the last known good immutable digest from reviewed GitOps history, not a mutable tag. Check image availability, source revision, compatibility with the current Auth0 session format and the reason for rollback. Stop if evidence is missing.
2. Prepare an image-only change against current GitOps main. Preserve unrelated changes, one replica, Recreate, a single worker, user/group compatibility and the existing private persistent mount. Never restore an older token, delete or recreate storage, attach it to tests or start a second writer.
3. Only when publication is authorized, propose the change through a GitOps PR. Require manifest review and green GitOps CI. Reject changes to secrets, storage or unrelated workloads. Do not use direct apply or rollout undo.
4. Before merge, obtain explicit merge authorization and separate approval for bounded Audi traffic: Argo CD may immediately replace the pod, refresh credentials and fetch inventory. If the bound cannot be guaranteed, stop.
5. Under the approved scope compare the resulting revision and digest, sync and health, one ready instance, restart count, storage continuity and sanitized authentication/429 evidence. Record missing observations as unknown. On failure stop, preserve evidence and escalate; do not loop through restarts.

An image rollback is not disaster recovery. Storage restoration requires a separate plan and authorization. See [deployment gates](deployment.md) and [passive triage](runbook.md).

## Offline recovery rehearsal

The [session regression](../tests/test_auth0_session.py) simulates an expired
session, a successful rotation and an inventory failure (503). A new client
must use the newly persisted grant and request inventory once, without another
exchange. A stale grant, an interactive fallback or a second exchange fails the
rehearsal. This checks application recovery only, not a PVC restore.

For incident triage, distinguish a failed inventory from a failed save. If the
latest rotation cannot be established, stop. Do not inspect credentials, restore
an older backup or start another writer. Preserve storage and obtain a separate
recovery decision before any live operation.
