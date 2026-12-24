# Security Policy

`femis` is an Agent Skill and documentation/tooling repository. It does not run a network service, but it does ship
instructions and small Python utilities that may be used around engineering models and solver output.

## Security & Auditability Profile

- **No install hooks or bundled dependencies:** plain Markdown and Python source only — no post-install scripts, no `node_modules`, and no compiled binaries.
- **Zero telemetry and zero network calls in core skill files:** `SKILL.md`, `references/`, and all six engineering calculators (`scripts/gci.py`, `scripts/yplus.py`, `scripts/units_check.py`, `scripts/rainflow.py`, `scripts/mac.py`, `scripts/hourglass_check.py`) use Python 3.10+ stdlib only, with no network I/O or subprocess execution. Only the opt-in `scripts/live_eval.py` harness imports `anthropic` if a user explicitly runs live A/B text evaluations.
- **Read-only engineering governance:** `femis` does not execute solvers on its own; process execution, workspace path-jails, and sandboxing remain under the user's host, CLI, or MCP driver.
- **Reproducible pinning:** install from a tagged release archive or lockfile-pinned commit (`skills-lock.json`) rather than an unpinned branch.

## Supported Versions

Security fixes are made on the default branch and released from the latest tag.

| Version | Supported |
|---|---|
| latest `main` / latest tag | yes |
| older tags | best effort |

## Reporting a Vulnerability

Do not open a public issue for a vulnerability that could expose credentials, proprietary model data, or unsafe
automation behavior.

Report privately through GitHub's private vulnerability reporting if it is available for this repository, or email
the repository owner listed on GitHub. Include:

- affected file or workflow
- how an agent or user could trigger the problem
- whether credentials, proprietary paths, solver output, or unsafe commands are involved
- a minimal reproduction that does not include proprietary geometry or data

## Scope

Relevant reports include:

- instructions that could cause an agent to run unsafe shell commands or destructive solver workflows
- accidental credential, host, license-server, or proprietary path leakage
- dependency or packaging issues in the helper scripts
- misleading guidance that could cause an agent to present unverified engineering results as QUALIFIED evidence

Engineering disagreements, missing coverage, and ordinary documentation corrections should be opened as normal issues.
