# Dependency audit for PR #64

The audited [PR revision](https://github.com/John6810/myaudi-api/commit/acc166a86259bf07132d8abf155838c39afa570c) locked aiohttp 3.13.5. Its requirements.txt excluded all 3.14 releases. The 17 open alerts on main (11 high, 5 medium, 1 low) therefore also match the PR's runtime dependency. The proposed local change permits 3.14.5 through 3.14.x and locks 3.14.5. It does not dismiss any GitHub alert.

| Alert | Advisory | Severity | First fixed | 3.13.5 | 3.14.5 |
|---|---|---|---|---|---|
| [#1](https://github.com/John6810/myaudi-api/security/dependabot/1) | [CVE-2026-123817](https://github.com/advisories/GHSA-2g87-pp6c-29x5) | high | 3.14.4 | Affected | Fixed |
| [#2](https://github.com/John6810/myaudi-api/security/dependabot/2) | [CVE-2026-111063](https://github.com/advisories/GHSA-494j-54xm-rwp3) | medium | 3.14.4 | Affected | Fixed |
| [#3](https://github.com/John6810/myaudi-api/security/dependabot/3) | [CVE-2026-111064](https://github.com/advisories/GHSA-5wr8-gcqf-gqf3) | high | 3.14.4 | Affected | Fixed |
| [#4](https://github.com/John6810/myaudi-api/security/dependabot/4) | [CVE-2026-111065](https://github.com/advisories/GHSA-6cjc-53gc-5rqm) | medium | 3.14.4 | Affected | Fixed |
| [#5](https://github.com/John6810/myaudi-api/security/dependabot/5) | [CVE-2026-111750](https://github.com/advisories/GHSA-pqxq-w44r-73xw) | medium | 3.14.4 | Affected | Fixed |
| [#6](https://github.com/John6810/myaudi-api/security/dependabot/6) | [CVE-2026-111748](https://github.com/advisories/GHSA-f9xw-jh8m-3mwq) | medium | 3.14.4 | Affected | Fixed |
| [#7](https://github.com/John6810/myaudi-api/security/dependabot/7) | [CVE-2026-111749](https://github.com/advisories/GHSA-gx76-c99x-2c96) | low | 3.14.4 | Affected | Fixed |
| [#8](https://github.com/John6810/myaudi-api/security/dependabot/8) | [CVE-2026-111066](https://github.com/advisories/GHSA-9xw5-w5jj-pvcg) | high | 3.14.4 | Affected | Fixed |
| [#9](https://github.com/John6810/myaudi-api/security/dependabot/9) | [CVE-2026-128131](https://github.com/advisories/GHSA-h4cc-hm5h-fmm9) | high | 3.14.4 | Affected | Fixed |
| [#10](https://github.com/John6810/myaudi-api/security/dependabot/10) | [CVE-2026-128132](https://github.com/advisories/GHSA-5rmc-48h2-hvcm) | high | 3.14.4 | Affected | Fixed |
| [#11](https://github.com/John6810/myaudi-api/security/dependabot/11) | [CVE-2026-128126](https://github.com/advisories/GHSA-xgw8-8ccx-rmqh) | high | 3.14.4 | Affected | Fixed |
| [#12](https://github.com/John6810/myaudi-api/security/dependabot/12) | [CVE-2026-128125](https://github.com/advisories/GHSA-5pv8-vvhc-h7jv) | medium | 3.14.4 | Affected | Fixed |
| [#13](https://github.com/John6810/myaudi-api/security/dependabot/13) | [CVE-2026-128128](https://github.com/advisories/GHSA-3rp8-rxj8-mvjw) | high | 3.14.4 | Affected | Fixed |
| [#14](https://github.com/John6810/myaudi-api/security/dependabot/14) | [CVE-2026-128124](https://github.com/advisories/GHSA-jm3w-gw2p-xjfj) | high | 3.14.4 | Affected | Fixed |
| [#15](https://github.com/John6810/myaudi-api/security/dependabot/15) | [CVE-2026-128129](https://github.com/advisories/GHSA-pw86-h8fm-j323) | high | 3.14.4 | Affected | Fixed |
| [#16](https://github.com/John6810/myaudi-api/security/dependabot/16) | [CVE-2026-128130](https://github.com/advisories/GHSA-28qf-cpwq-vmc2) | high | 3.14.4 | Affected | Fixed |
| [#17](https://github.com/John6810/myaudi-api/security/dependabot/17) | [CVE-2026-128127](https://github.com/advisories/GHSA-24c4-3p7v-29cm) | high | 3.14.4 | Affected | Fixed |

## Scope and evidence

The client uses aiohttp sessions in audi_connect/connection.py and server.py. Client response processing and cookies warrant particular attention. The REST service uses FastAPI and Uvicorn. No direct aiohttp web server or WebSocket usage was identified. A version match alone does not demonstrate that every affected code path executes.

The GitHub advisory query for aiohttp 3.13.5 returned 31 matches including all 17 alerts. Separately, pip-audit 2.10.1 reported 45 entries on the original lock, all for aiohttp, including the same 17 CVEs. The counts come from different sources and overlap. On the updated lock pip-audit reported no known vulnerabilities across the 34 production pins. This does not cover the Docker base image, OS packages or unlocked test tools.

The former version cap worked around aioresponses 0.7.9 failing to supply stream_writer. Only the two test modules using that mock opt into the compatibility fixture. Revisit the fixture when aioresponses adds native support.

## Required checks to activate after the first successful PR run

[Policy payload](../.github/required-checks.json) is a proposal for the required status checks on myaudi-api/main. GitHub does not apply this file automatically. Preserve all existing branch protections. Confirm the head SHA, exact check names and GitHub Actions app ID on a real run before setting strict checks. Do not select a disabled publishing job.

- `locked-dependencies` audits the whole hashed production lock, even if an existing vulnerability predates the PR.
- `python-offline` checks installed dependencies, critical Ruff diagnostics, pytest warnings as errors and 90% coverage in a container with networking disabled.
- `image` builds locally on the runner and tests the disposable volume without networking or publication.

No deployment, registry credentials or Audi account is needed for these checks. Re-run the isolated P1.9 validation on the new image before considering a rollout.
