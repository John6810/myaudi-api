# Project status and session handoff — 2026-12-20

Start with [agent rules](../AGENTS.md) and [local checks](codex.md). Recheck GitHub before relying on this snapshot. No live access is authorized by this page.

## Verified evidence

- Application main: `c1ed8d6` (PR #78). [GitHub validation](https://github.com/John6810/myaudi-api/actions/runs/50601703512): 942 tests passed, 93.17% coverage. This is evidence for that revision, not a deployment record.
- PR #69 restored explicit browser login. PR #76 added EU Auth0 guidance and classified legacy refusals. PR #77 persisted the one-shot startup guard across restarts; #78 added GitOps validation for a directory-only repair. See [session lifecycle](auth-lifecycle.md) and [deployment gates](deployment.md).
- PRs #70 and #71 merged the PyYAML and httpx2 development dependency updates. PRs #72–75 updated contributor guidance, offline isolation, Home Assistant triage and branch cleanup. Use Python 3.12 and the [offline launcher](codex.md).
- Keep desired GitOps state and dated runtime observations separate from application CI. Record site-specific details only in the private local note. Neither CI nor service readiness proves natural session renewal or fresh Home Assistant data.

## Next review

- **P0 before live work:** verify the exact operation, maximum traffic including retries, approval and rollback evidence. Stop on uncertain session rotation, 429 or missing storage guarantees. See [runbook](runbook.md).
- **P1:** compare 24–48 hours of existing, sanitized observations for natural refreshes, authentication failures, throttling and [Home Assistant](home-assistant.md) capture times. If no refresh was due or evidence is missing, record the result as unknown. Do not trigger an update to fill gaps.
- **P2:** distinguish a synthetic session restore from [image rollback](rollback.md) and storage recovery. Never replay an older rotated session. A passing simulation does not establish live recoverability.

For the next handoff record revision, PR repository, validation source, outstanding risks and unexecuted checks. Never carry forward an authorization.
