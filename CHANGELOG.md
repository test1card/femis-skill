# Changelog

## [1.2.0] - 2026-12-22

Pre-solve requirement alignment, independent read-only review pattern, scale-invariant GCI (`--abs-tol`, `--json`, fail-closed exit codes), and cleaner onboarding.

- Align the requirement with the actual geometry/deck before launch, using a compact BC &
  assumption table ordered by QoI impact (including defeaturing when it changes load/heat
  paths, contact, or visibility) and pre-solve checks of actual faces, areas, and load
  integrals against independent targets. Tighten `VERIFIED` to the stated quantity and
  purpose, restore default numerical balance/residual thresholds, and move SHA-256 digests to
  the optional automated executor contract.
- Replace the rigid `Headless-vs-human boundary` table (and `agent-automation-boundary.md`)
  with `Human checkpoints & visual review` (verify headless support per solver version,
  license, and session; share labeled renders/plots in chat where visual checks matter;
  retain human ownership of engineering decisions and baseline overwrites), folding reusable
  Abaqus, PyAnsys, and HPC CLI notes into `references/platform-commands.md`.
- Add a minimal smoke-test and solver-echo verification step in `Step 0` for new or modified
  decks/APIs/extractors, plus refined defeaturing, geometry-fidelity, radiation-closure, and
  GCI convergence guidance in `references/`.
- Add an independent read-only reviewer pattern (with an information barrier) before promoting
  critical or non-trivial results to `VERIFIED`, with an honest fallback when subagents are
  unavailable.
- Harden `scripts/gci.py`:
  - Output absolute discretization band `gci_fine_abs` in QoI units and add `--abs-tol TOL`
    (scale-invariant across K vs °C, inclusive boundary roundoff-safe, and well-defined at `f1 = 0` or `f2 = 0`).
  - Reject `Fs < 1.0`, cap `Fs < 1.25` at `WARN`, and record `Fs` in `--json` output.
  - Keep GCI at `WARN` when a 4th grid is too close to the 3rd (`r43 < 1.3`) or when 3-grid
    observed order lacks independent corroboration (`--formal-order` and `--grid4` may also be
    combined: consistent formal order with weak 4th grid passes, disagreeing 4th grid yields `MARGINAL`).
  - Treat tied fine pairs (`f1 == f2 != f3`) and `f1 == 0` without `--abs-tol` as structured
    `INCONCLUSIVE` (exit 1), guard Richardson overflow, remove dead `ok_asym`, reject duplicate
    CLI flags, and add strict RFC 8259 `--json` output.
  - Enforce fail-closed exit codes: `0` for `PASS` only, `3` for `WARN`/`MARGINAL`, `1` for
    `INCONCLUSIVE`, and `2` for `REJECT`/`FAIL`/invalid arguments.
- Simplify the frozen offline eval scorer (`scripts/run_skill_evals.py`, `scripts/live_eval.py`)
  to four neutral actions (`accept | withhold | ask | advise`) with unit/tolerance checks,
  without leaking GCI threshold rules or expected values into the prompt.
- Document a solver-free first run and project-local installation for Codex and Claude Code.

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
