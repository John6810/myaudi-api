# Passive incident triage

Use only existing sanitized evidence. Record time, revision, response class, cache age and the last known successful event. Never collect raw payloads, callback links, headers, session files or location. Do not call the API, force Home Assistant updates, start a watcher or restart a pod to reproduce an incident.

| Observation | Interpretation and next review |
| --- | --- |
| Health OK, readiness 503 | Liveness is not authentication. Compare startup and refresh events with [session mode](auth-lifecycle.md). Strict failures can persist indefinitely; a legacy cooldown is not a restart instruction. |
| Protected endpoint 401 or 503 | Distinguish missing/invalid caller key (401), unset server key (503) and unavailable authentication (503). Vehicle reads also return 503 when all requested vehicles fail; partial failure can return 200 with an unavailable list. Check configuration presence, never values. |
| 429 | Distinguish inbound throttling from provider backoff. Stop requests; preserve Retry-After evidence. Do not bypass the delay by restarting or switching clients. |
| Stale telemetry or missing lights | Compare existing capture times and per-domain cache state. In warning_lights, available=false means unknown even when items is empty. Do not add a poll. |
| Command not confirmed | Check [result semantics](architecture.md#reads-and-commands). A timeout can follow transmission. Do not repeat the action. |
| Regression after promotion | Compare intended and previously verified digests, readiness history and storage invariants. Prepare [rollback](rollback.md), not a direct edit. |

If evidence is insufficient, report the gap. Before any live diagnostic, describe the purpose, providers, maximum requests including retries, risk and stopping condition; wait for explicit approval. If there is no defensible bound, do not proceed.
