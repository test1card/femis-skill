# Changelog

## [1.6.0] - 2026-12-28

Triad 1.2 release — shared versioned quantity/unit catalog (`quantity_catalog.v1.2`), physical heat-channel completeness (`local_observation` vs `--expected-ports` aggregate balance), unambiguous sibling `.err` discovery & `input_files` SHA-256 manifest, validated `--temp-table-csv` support, 2-grid diagnostic GCI mode, and domain-neutral transient control-volume energy-balance checking (pure Python `stdlib`, zero external/Lean dependencies, `SKILL.md` unchanged at `213` lines):

- **Shared versioned quantity & unit catalog (`scripts/quantity_catalog.json`, `scripts/units_check.py`, `scripts/extract_solver.py`):**
  - Added byte-identical `scripts/quantity_catalog.json` (`triad.quantity_catalog.v1.2`, including ordered `semantic_dimension_rules`) shared across `FEMis`, `MechDfX`, and `EngCert`, extending canonical units with `mm2`, `m2`, `mm3`, `cm3`, `m3`, `mg`, `kN`, `uW`, `kW`, `mJ`, `J`, `kJ`, `deltaK`, `deltaC`, `K/W`, `m2*K/W`, `ms`, `s`, `min`, `h`, `kHz`, `mV`, `V`, `mA`, `A`, `mOhm`, `Ohm`, `kOhm`, `percent`, and `permille`.
  - Added `units_check.load_quantity_catalog()`, `unit_dimension()`, `units_for_dimension()`, `check_metric_unit()` (unified Addendum 1.2.1 §A1 suffix + `semantic_dimension_rules` check failing closed on internal metric conflicts like `contact_area_mm` and incompatible pairs like `heat_load`/`J`, `energy_total`/`W`, `contact_area_mm2`/`mm`, `temp_max_K`/`deltaK`, or `K/W`/`m2*K/W`), and exact-`Fraction` `convert_catalog_unit()`; wired `extract_solver.qualify_quantity()` to the catalog.
- **Physical channel completeness, `.err` discovery, `input_files` & `--temp-table-csv` (`scripts/extract_solver.py`):**
  - Separated `scope: "local_observation"` (e.g. a single unnamed MAPDL `FSUM` without `--expected-ports`, emitting `heat_flow_obs_<param>` with `balance_complete: false` and never closing global `heat_balance` as `PASS` even with `--expected-heat`) from `scope: "aggregate_balance"` (attested via exact order-insensitive `--expected-ports` matching, including legitimate single-port runs with `--expected-ports <PORT>`).
  - Hardened MAPDL sibling `.err` discovery (§A2): prefers `<stem>.err`, falls back to standard `file.err` only when both `file.err` is the sole `.err` and the primary `.out` is the sole `.out` in an isolated run directory (never grabs `file.err` in a shared multi-`.out` folder), and records every hashed input file in `evidence["input_files"]`.
  - Added `--temp-table-csv <path>` validating external 1-column (`*VWRITE`) and 2-column (`node_id,temp`) temperature tables against finiteness, node-index uniqueness, model node count, and explicit CSV header scales (rejecting temperature-difference headers like `temp_deltaK`/`dT` and scale mismatches like `temp_degC` under `--temp-unit K`), and separated `reason_code: "temp_not_in_stdout"` (`INCONCLUSIVE`, exit `1`) from `"temp_bounds_violated"` (`FAIL`, exit `2`).
- **2-grid diagnostic mode (`scripts/gci.py --two-grid-diagnostic`):**
  - Added `two_grid_diagnostic(h1, f1, h2, f2)` and `--two-grid-diagnostic` CLI accepting 4 positional numbers and emitting a valid `triad_envelope.v1` strictly with `status: "DIAGNOSTIC"` (exit `0`, never `PASS`/`QUALIFIED`), `r21`, `signed_delta`, `grid_span_abs`, `grid_span_pct`, and `skipped_checks: ["observed_order_p", "monotone_convergence_ratio", "gci_fine_bound"]` without weakening the 3-grid path.
- **Transient control-volume energy balance (`scripts/units_check.py: transient_energy_balance_check`):**
  - Added exact-`Fraction`, domain-neutral interval validator computing `R_i = e_in - e_out + e_gen - dU` (J), `eps_i = R_i / dt_i` (W), worst-window `max(|eps_i|)`, and cycle integral `sum(R_i)`, enforcing both `max_abs_power_W` and `max_rel_ratio` (so a small relative share of a large flux never hides an absolute power breach), flagging clock overlaps, missing windows, and cancelling opposite-sign peaks, and emitting `triad_envelope.v1`.
- **Tests & manifests (`tests/test_scripts.py`, `README.md`, `skills_index.json`, `SKILL.md`, `.claude-plugin/plugin.json`, `agents/openai.yaml`):**
  - Expanded `tests/test_scripts.py` to `133` test functions covering all Triad 1.2 & Addendum 1.2.1 primitives and verified read-only against a real 180k-node MAPDL thermal solver output.

## [1.5.0] - 2026-12-26

Triad 1.1 release — deterministic `analysis_kind` detection, canonical part-pair binding in `working_clearance_fem.v1`, and real CalculiX/MAPDL nodal displacement extraction (`--from-solver`) with exact conservative micrometer ceilings (pure Python `stdlib`, zero external/Lean dependencies, `SKILL.md` unchanged at `213` lines):

- **Deterministic `analysis_kind` detector (`scripts/extract_solver.py`):**
  - Added `detect_analysis_kind()` deriving canonical `analysis_kind` (`"static"`, `"thermal"`, `"thermo_mechanical"`, `"modal"`, `"buckling"`, `"unknown"`) and `analysis_kinds: list[str]` strictly from raw solver files (CalculiX `.dat` + sibling/explicit `.inp` including recursive `*INCLUDE` expansion and `**` comment stripping; Ansys MAPDL `.out` with `!` comment stripping) — never from user CLI overrides.
  - Emits `"analysis_kind"` and `"analysis_kinds"` in `extract_solver_evidence()` and CLI `--json`/`--out` payloads; conflicting modal+thermal / modal+buckling / buckling+thermal files fail closed to `"unknown"`.
- **Triad 1.1 `working_clearance_fem.v1` contract & real solver extraction (`scripts/clearance_evidence.py`):**
  - Added required canonical top-level `"group_a"`, `"group_b"` (non-empty, sorted, deduplicated, trimmed, disjoint, wildcard-free) and `"analysis_kind"` plus optional `"source_nsets"` (`nset_a`, `nset_b`, `method`), expanding `REQUIRED_QUALIFIED_CHECKS` to **9** canonical checks (`+analysis_kind_valid`, `+part_pair_declared`).
  - Fail-closed physics gating: blocks `QUALIFIED` (downgrades to `DIAGNOSTIC`, exit `2` on `--qualified`) if `analysis_kind` ∈ `("modal", "buckling", "thermal", "unknown")` or if `dg_thermal_um > 0` under pure `"static"` (requires `"thermo_mechanical"`).
  - Added `extract_clearance_from_solver()` and CLI `--from-solver` (plus `--inp`, `--solver-b`, `--thermal-solver`/`--mech-solver`, `--nset-a`/`--nset-b`, `--group-a`/`--group-b`, `--closure-mode directional|radial_xy|radial_xz|radial_yz|omnidirectional`, `--axis`/`--normal`, `--unit-system`, `--gci-report`, `--mesh-manifest`) parsing raw CalculiX `.dat` (`displacements (vx,vy,vz)`) and MAPDL `.out` (`PRINT U` / `PRNSOL,U`) using exact `Fraction` + `math.isqrt` conservative micrometer ceilings (`--analysis-kind` explicitly rejected alongside `--from-solver` to prevent spoofing).
- **Documentation & tests (`README.md`, `SKILL.md`, `skills_index.json`, `tests/test_scripts.py`):**
  - Added **"Triad End-to-End Demo (CAD -> FEM -> Lean 4)"** overview in `README.md` linking `FEMis v1.5.0`, `MechDfX v0.6.0`, and `EngCert v4.4.0`.
  - Expanded `tests/test_scripts.py` to `128` test functions covering `analysis_kind` detection, part-pair and modal-swap anti-spoofing gates, stale-step & printed-token `TOT TIME` STA/DAT rounding-interval verification, exact CalculiX space-normalized `*NSET` (`*INCLUDE`/`GENERATE`, `+` node IDs, inner-space refs, fail-closed missing includes/refs) nodal completeness & duplicate/foreign node rejection, dual-alias `unit_system`/`unitSystem` cross-checking, mandatory §8.1 directional `source_nsets.direction` exact rational norm^2 & ASCII NSET validation, authoritative `<k>_str` exact primary GCI parsing, full 3-grid `gci.gci(...)` recomputation + exact `Fraction` / symmetric 80-digit directed-rounding Celik residual GCI ceiling + fine QoI binding, strict GCI `triad_envelope.v1` structural validation, multi-solver `DIAGNOSTIC` capping, CalculiX/MAPDL `--from-solver` extraction, `--gci-report`, and `--mesh-manifest` verification.

## [1.4.0] - 2026-12-26

Triad 1.0 release & multi-solver (`CalculiX` + `Ansys MAPDL` / `Mechanical MCP`) hardening pass (keeping `SKILL.md` lean at `213` lines, pure Python `stdlib`, zero external/Lean dependencies):

- **Playbook & pre-solve alignment (`SKILL.md`, `references/meshing-convergence.md`, `references/thermal-and-coupling.md`, `references/buckling-stability.md`, `references/mechanical-connections.md`, `references/dynamics-nvh-acoustics.md`):**
  - Tightened `SKILL.md` (trimmed wide-ΔT thermal prose from 15 to 6 lines, generalized examples across hot/cryo/structural domains, removed non-CAE `schematic/BOM` creep) while adding hard gates against reusing stale meshes across CAD revisions, mixing CAD revisions inside a GCI series, omitting load patches up to seal lines, assuming symmetric activation of discrete sources, or overriding `gci.py REJECT` at the solver noise floor.
  - Added curved-midside `TET10` (`SecondOrderLinear=1` prohibition on curved shells) + balanced in-plane sizing (`AR` control) for `≥2`-layer thin walls, B-Rep face splitting for load boundaries (never filtering faces touching SPC nodes), cross-solver shape-warning per-body localization, and 3D cut-section flux integration (`∫ q·n dA`).
  - Added elastic-regime check (`σ_cr,membrane < ~0.55·S_y`) and loading-mode verification before applying elastic `KDF × LBA` (vs inelastic `ASME VIII-2 §4.4.5` / `EN 1993-1-6` / `GMNIA`), finite-travel spring bottoming (`α_A·F_nom < F_flat` vs unbounded linear `k`), tip-mass preservation (`MASS21`/`CONM2` + `RBE3`) & effective-mass filtering of un-tensioned membrane modes, and diagnostic S2S radiation decoupling (`k → 10⁻⁹` with `ε > 0`).
- **`[AUTHOR-VERIFIED]` solver & MCP field notes (`references/platform-commands.md`, `references/pymechanical-headless.md`, `references/driving-live-sessions.md`, `references/thermal-and-coupling.md`):**
  - **Ansys MAPDL & Mechanical MCP (Linux):** `BUCOPT,LANB` `SIGSEGV` → `BUCOPT,SUBSP,<n>` (both single-job `PERTURB,BUCKLE` and concurrent runs); standalone Linux DMP abort → SMP fallback (`DistributeSolution = False`); `save_project()` onto real disk before perturbation restarts (`tmpfs` Fortran `unit = 3/16` I/O failure); blocked `.cdb` via `Model.AddModelImport()`; IronPython 2.7 scripting constraints; blank-line block break in `pymapdl-mcp` interactive `python -u -i` REPL; removed harness-specific polling prose.
  - **CalculiX:** `CCX_NPROC_EQUATION_SOLVER=1` on `SPOOLES` builds (parallelize independent cases across isolated directories), pass-1 view-factor `int32` limit (`OMP_NUM_THREADS * N_faces² < 1.9e9`), raw `.vwf` negative-entry / thin-wall ray-bleed inspection, and `*NODE PRINT, RF` fixed-node body-force convention vs MAPDL `PRRSOL`.
- **Triad 1.0 structured solver evidence & cross-disciplinary contracts (`scripts/extract_solver.py`, `scripts/units_check.py`, `scripts/gci.py`, `scripts/clearance_evidence.py`, `scripts/run_manifest_template.json`):**
  - Added shared `triad_envelope.v1` builder (`units_check.build_triad_envelope`) and top-level `"status"` + `"triad_envelope"` across `extract_solver.py` (`--json`/`--out`, plus `--mode`, `--revision`, `--cad-sha256`, `--purpose`, `--unit-system`, `--temp-unit`), `gci.py --json` (plus `--mode`, `--revision`, `--cad-sha256`), and `clearance_evidence.py`.
  - Standardized `evidence["quantities"]` (`femis.quantity.v1`) in `extract_solver.py` covering reactions (`fx/fy/fz/mag`), net heat flow, first modal frequency, first buckling factor, total mass, and temperature bounds with provenance, line refs, SHA-256 bindings, and fail-closed `qualify_quantity()` gating.
  - Fixed multi-step/multi-time thermal summation in `extract_solver.py`: heat flows are strictly grouped by `(step, increment, time)` into `results["heat_balance_by_step"]` with explicit `heat_time_mismatch` / `heat_time_diagnostics` fail-closed auditing (never summing ports from different steps or timestamps).
  - Added `units_check.load_drift_vs_gci_check()` (exact `Fraction` arithmetic) to catch grid-to-grid load drift mimicking convergence and check `value ± uncertainty` against allowable limits (`FAIL / DIAGNOSTIC`, never auto-`QUALIFIED`).
  - Added `scripts/clearance_evidence.py` emitting validated exact-integer micrometer `working_clearance_fem.v1` JSON artifacts with strict `uncertainty_kind` enum and fail-closed `agent_assumption` blocking (`120` test functions in `tests/test_scripts.py`).
- **Calculators, artifact-first solver extractor, run manifest & paired evals (`scripts/extract_solver.py`, `scripts/units_check.py`, `scripts/run_manifest_template.json`, `evals/prompts.json`, `tests/test_scripts.py`, `skills_index.json`, `references_index.json`):**
  - Added `scripts/extract_solver.py` (stdlib-only streaming extractor for raw CalculiX `.dat/.sta/.log/.inp` and Ansys MAPDL `.out/.err` outputs with SHA-256 digests, 1-indexed line provenance, fail-closed `.out`/`.err` conflict detection, completion verification requiring `.log`/`.sta`, signed multi-port heat/load balance, isotropic effective-mass check, and built-in audit gates).
  - Hardened numeric edge guards in `scripts/mac.py` (amplitude scaling to prevent `1e-100`/`1e160` underflow/overflow + finite check), `scripts/rainflow.py` (reject negative/non-finite cycle counts), and `scripts/yplus.py` (reject `NaN`/`Inf` inputs).
  - Added `thermal_bounds_check()` (with explicit Neumann-flux and quadratic-overshoot preconditions), `load_parity_check()` (applied resultant vs independent target + GCI grid-to-grid invariance), and `model_parity_check()` (CAD-to-mesh mass/volume + geometry SHA-256 parity) with exact `Fraction` boundary arithmetic and `float64`-overflow guards on `Decimal` (expanded from `103` to `120` test functions in `tests/test_scripts.py` with Triad 1.0 checks above).
  - Added `geometry_path`, `geometry_sha256`, `cad_mass_or_volume`, `mesh_mass_or_volume` to `scripts/run_manifest_template.json`.
  - Expanded `evals/prompts.json` from `31` to `40` leak-free cases (`8` matched `accept`/`withhold` A/B pairs across structural, pressure-vessel, modal, and industrial thermal domains, plus GCI noise-floor refusal); synchronized `skills_index.json`, `references_index.json`, and `references/provenance-coverage.md` (`14/30` files, `32` `[AUTHOR-VERIFIED]` tags).

## [1.3.0] - 2026-12-23

Practical CAE playbook framing, explicit `DIAGNOSTIC` / `QUALIFIED` claim boundaries, `[AUTHOR-VERIFIED]` multi-solver & MCP field notes, extended `units_check.py` validators, paired A/B evals, and an open 3D thermal-radiation visual showcase.

- **Breaking change (status vocabulary):** renamed the second status value from `VERIFIED` to `QUALIFIED` across `SKILL.md`, `references/vv-uq.md`, `scripts/run_manifest_template.json`, `evals/prompts.json`, and `scripts/run_skill_evals.py`. Downstream parsers, CI gates, or run-manifest validators expecting `"VERIFIED"` must update to `"QUALIFIED"`.

- **Playbook & governance clarity (`SKILL.md`, `README.md`, `references/vv-uq.md`):**
  - Reframed `SKILL.md` around three entry situations (new assembly, modifying an existing model, reviewing existing results), separating *what a part is made of* from *property table & range*, with visual checkpoints and compact run notes.
  - Replaced `VERIFIED` with `QUALIFIED` (alongside `DIAGNOSTIC`), separating **absolute-accuracy** claims (`gci.py PASS` or validated reference bound) from **comparison** claims (with `grid_span_abs`, fixed-mesh sensitivity, and decision margin).
  - Clarified key verification boundaries: cross-solver agreement on an identical mesh/BC set is code-to-code verification (not discretization convergence or validation); calculation quality (`QUALIFIED`) does not imply passing design allowables or manufacturing/assembly release; prefer a heterogeneous/different-model read-only reviewer where available and list `shared_inputs`.
  - Added wetted (`∫ dA`) vs projected (`∫ (n·e) dA`) area checks, contact proximity (`distance ≤ tol`), wide-ΔT `∫ k(T) dT` & `I²R` checks, bounding checks on omitted physics, and `RF` definition checks before claiming equilibrium.
- **`[AUTHOR-VERIFIED]` solver & MCP field notes (`references/`):**
  - **CalculiX (`references/platform-commands.md`, `references/buckling-stability.md`):** scale `*BUCKLE` reference loads so expected `λ ~ O(1)` (avoiding ARPACK `σ = 1.0` spurious modes at `λ ≫ 10`), verify `SPOOLES` SMP reaction balance (`OMP_NUM_THREADS=1` or PaStiX/Pardiso) and `int32` facet limit near `N ≥ 16,384`, and check `C3D10` `RF` consistent body-force weights on constrained SPC nodes.
  - **Ansys MAPDL (`references/platform-commands.md`, `references/thermal-and-coupling.md`):** cavity radiation (`SF`/`SFE,...,RDSF`, `HEMIOPT`, `VFOPT`, raw `VFDI` row-sums + raw-matrix reciprocity before `VFSM`, `RADOPT`, `SPCTEMP`), specular light-pipe risk in polished low-ε cavities, and Linux GPU `LD_LIBRARY_PATH` for `libcublas.so.*`.
  - **Ansys Mechanical MCP Linux headless (`references/pymechanical-headless.md` §10, `references/driving-live-sessions.md`):** `batch=True`, `glibc ≥ 2.41` (`PT_GNU_STACK`) scoped `GLIBC_TUNABLES` + `MONO_PATH`, Linux STEP→CDB fallback, `LANB` → `Subspace` buckling fallback, `aisol/wbcleanup` + `/tmp` hygiene.
  - **FreeCAD MCP (`references/driving-live-sessions.md`):** isolated-document `execute_code`, `EnableAnimation=False` + `processEvents()` before viewport captures, ASCII STEP labels.
- **Calculators, manifests & paired evals (`scripts/`, `evals/`, `tests/`):**
  - Added `grid_span_abs` and `n_grids` to `scripts/gci.py` (with counterexample regression tests proving small span alone never triggers `PASS`).
  - Added `equilibrium_check()` (3D vector `|ΣF + ΣR| / scale ≤ tol` with exact rational boundary comparison — scale-invariant across `1 N` vs `1000 mN`, supports `numbers.Real` / NumPy scalars, fail-closed on detached zero reactions and unscaled self-equilibrated cases) and `table_range_check()` (exact rational bounds check catching silent flat extrapolation beyond material tables) to `scripts/units_check.py`.
  - Extended `scripts/run_manifest_template.json` with `case_id`, `purpose`, `location`, `shared_inputs`, and `evidence_ref`.
  - Expanded `evals/prompts.json` from `23` to `31` cases with 4 matched `accept` (`QUALIFIED`) vs `withhold` (`DIAGNOSTIC`) A/B pairs — including an identical-data pair testing comparison-only `QUALIFIED` vs absolute-accuracy `DIAGNOSTIC`; expanded `tests/test_scripts.py` to `86` test functions.
- **Open 3D visual walkthrough (`examples/open-cryostat-thermal-vv/`):**
  - Added an anonymized, NDA-free 3D optical vacuum cryostat thermal-radiation V&V case study with 4 visual stage figures (CAD & NIST `k(T)` → defeaturing audit → 3-mesh `DC3D10` & cavity radiation → paired Al vs Cu swap & fail-closed `0/5` `DIAGNOSTIC` GCI), runnable `gci_inputs.json`, CI reproduction tests, and a 4-panel visual overview in `README.md`.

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
