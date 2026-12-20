# myaudi-api — Technical Documentation

| [home-assistant.md](home-assistant.md) | Warning lights from existing command-line or REST data. |
This directory contains in-depth technical reference. For project overview and quickstart, see the [main README](../README.md).

Start with [project status and handoff](project-status.md), [passive triage](runbook.md) and [image rollback](rollback.md).

## Contents

| Document | What it covers |
|---|---|
| [architecture.md](architecture.md) | Layered module structure with a Mermaid flowchart and a per-module responsibility table. |
| [oauth-flow.md](oauth-flow.md) | Explicit browser PKCE and regional legacy grants. |
| [auth-lifecycle.md](auth-lifecycle.md) | Session persistence, strict Auth0 failures and legacy refresh decisions. |
| [api-reference.md](api-reference.md) | REST endpoints (server.py), CLI subcommands (main.py), Home Assistant `command_line` sensor (ha_sensor.py), and webhook payload format. |
| [observability.md](observability.md) | Prometheus metrics, `/health` and `/ready` semantics, request-id middleware, and log redaction. |
| [deployment.md](deployment.md) | DEV candidates, manual production gates and GitOps review. |
| [development.md](development.md) | Test layout, mocking patterns, and a mini-tutorial for adding a new endpoint. |

## Conventions

- **Diagrams**: Mermaid only. Rendered natively by GitHub (no external tooling needed).
- **Language**: English for technical references; French for Codex operator guidance.
- **Synchronization**: PRs that touch the code MUST update the relevant document. Drift between code and docs is a bug; see PR #28 for what catching up looks like.
- **No duplication**: this directory is for in-depth reference. The main `README.md` covers overview/quickstart. See [AGENTS.md](../AGENTS.md) for AI instructions and [Codex](codex.md) for setup and usage.
