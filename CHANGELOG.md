# Changelog

## [1.1.0] - 2026-12-08

Streamlined governance model, hardened GCI verification math, and leaner router.

- Replaced the 4-tier execution-mode bureaucracy with a two-state status model (`DIAGNOSTIC` / `VERIFIED`),
  5 hard engineering rules, and a minimal run trace (solver version + input/result SHA-256).
- Removed redundant phrasing/template boilerplate (`claim-templates.md`,
  `escalation-examples.md`, and multi-file per-run paperwork) while preserving human engineering judgment on
  physical assumptions (contact type, load case, defeaturing, allowable).
- Slimmed `SKILL.md` by >2× (~41.9 KB → ~19.8 KB) with a scannable Domain Router Table and a practical Fail-Closed
  Solver MCP Contract (zero `exec()`/`eval()`, strict path-jail, APDL `/SYS` denylist, real binary result parsing,
  deterministic `PASS`/`FAIL` validators), retaining all core solver pitfalls and sanity gates.
- Hardened `scripts/gci.py` and updated `references/vv-uq.md`, `references/meshing-convergence.md`, and
  `references/claims-validation.md`:
  - Flagged equal-`r` / 3-grid observed-`p` Asymptotic Ratio degeneracy (`GCI_23 / (r^p * GCI_12) == |f1 / f2|`).
  - Switched `r^p - 1` to `math.expm1(p * math.log1p((h_coarse - h_fine) / h_fine))` to avoid cancellation as `r -> 1`.
  - Added `math.isfinite()` validation on all inputs, `r < 1.3` warnings, optional `--formal-order` and `--grid4`
    checks, and expanded `tests/test_scripts.py` (66 calculator test functions, 83 pytest items total).
- Added a verified-depth map in `EVIDENCE.md` and relabeled router claim verdicts to `SOURCE-BACKED`.
- Updated release metadata to `1.1.0` across `SKILL.md`, `.claude-plugin/plugin.json`, `skills_index.json`,
  `references_index.json`, and `agents/openai.yaml`.

## v1.0.2 - 2026-06-29

Community and release polish after `v1.0.1`.

- Added `SECURITY.md` with private-reporting guidance and vulnerability scope for an agent-skill repository.
- Added `CODE_OF_CONDUCT.md` focused on respectful, evidence-based engineering discussion.
- Added a fallback `.github/ISSUE_TEMPLATE.md` alongside the guided bug/feature issue templates.
- Updated release metadata to `1.0.2` across all machine-readable manifests.

## v1.0.1 - 2026-06-29

Release polish and evidence hardening after the initial public tag.

- Fixed `SKILL.md` YAML frontmatter so the skill entrypoint parses cleanly.
- Quoted the GitHub Actions `"on"` trigger key for YAML 1.1-compatible tooling.
- Updated open-source FEM executor guidance from archived Open FEM Agent to OASiS.
- Added `EVIDENCE.md` to state what is verified, sourced, and not yet proven.
- Added generated provenance coverage in `references/provenance-coverage.md`.
- Added checked examples for GCI known values, unit-density corruption, and single-mesh claim refusal.
- Added numeric ground-truth scoring support to `scripts/run_skill_evals.py`.
- Clarified that `references/claims-validation.md` is a sourcing map, not an audit certificate.

Verification for this release:

- `pytest tests/ -q`
- `python scripts/run_skill_evals.py`
- `python scripts/provenance_coverage.py --check`
- script self-tests for GCI, y+, units, rainflow, MAC/COMAC, and hourglass checks
- `actionlint` for `.github/workflows/ci.yml`
- `claude plugin validate .claude-plugin/plugin.json`

## v1.0.0 - 2026-06-29

Initial public release of `femis` as a governance/decision Agent Skill for FEM/CAE:

- `SKILL.md` router with execution modes, pre-claim self-check, and headless-vs-human contract.
- 33 reference files covering FEM/CAE workflow, failure disciplines, automation boundaries, and V&V/UQ.
- Dependency-free helper scripts for GCI, y+, units, rainflow/Miner, MAC/COMAC, and hourglass checks.
- Structural eval set and live A/B results documenting the governance effect.
