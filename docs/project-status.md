# Project status and session handoff — 2026-12-20

Start with [agent rules](../AGENTS.md) and [local checks](codex.md). Recheck GitHub before relying on this snapshot. No live access is authorized by this page.

## Verified evidence

- Application main: `db783cb` (PR #69). PRs #64–69 merged: Codex migration and command hardening, DEV verification and Docker actions, multi-document GitOps validation, Auth0 session recovery and warning lights, then explicit browser login and dependency alignment. PRs #57–61 and #63 closed without merge.
- PR #69 GitHub validation: 860 passed, 92.50% coverage, pip check and critical Ruff checks passed (run 50523447759). The three required checks are python-offline, locked-dependencies and image. DEV and the PROD proposal succeeded for this revision. Both publication flags were enabled and production had a reviewer rule. This is not permission to publish.
- Separate private GitOps repository: the reviewed manifest uses a digest, one replica and Recreate. No live cluster, storage, Home Assistant or account state was checked. Keep site-specific details in the private local note.
- Python 3.12. [Runtime ranges](../requirements.txt) and [hashed pins](../requirements.lock) agree. [Development tools](../requirements-dev.txt) have separate constraints. Open application PRs #70 (PyYAML) and #71 (httpx2) had three green checks each; neither change is on main.

## Next review

- **P0 before live work:** verify the exact operation, maximum traffic including retries, approval and rollback evidence. Stop on uncertain session rotation, 429 or missing storage guarantees. See [runbook](runbook.md).
- **P1:** review the two dependency proposals against the current lock and test matrix. Reconcile divergent local branches only after preserving local work and reviewing patch equivalence. Plan a separate isolated restore rehearsal with synthetic data; actual recovery remains unverified.
- **P2:** check documentation links and agent configuration automatically; revisit historical migration notes when updating guides. Do not start unrelated infrastructure work.

For the next handoff record revision, PR repository, validation source, outstanding risks and unexecuted checks. Never carry forward an authorization.
