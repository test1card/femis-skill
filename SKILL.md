---
name: femis
description: >-
  Finite element analysis (FEA / FEM) and CAE governance for AI coding agents:
  structural, thermal, CFD, electromagnetics, vibro-acoustics/NVH, multibody,
  coupled multiphysics, mesh convergence, GCI, V&V/UQ, fail-closed solver MCP
  contracts, and human engineering judgment across Ansys, Abaqus, Nastran,
  LS-DYNA, COMSOL, OpenFOAM, Simcenter, Thermal Desktop and related solvers.
license: Apache-2.0
metadata:
  version: "1.2.0"
---

# FEM / CAE — structural · thermal · CFD · multiphysics

> **This skill governs engineering claims — it does not drive solvers or make final engineering decisions.**
> Pair it with an executor/MCP (Ansys MAPDL/Mechanical/Fluent MCP, Siemens NX/Simcenter MCP, FreeCAD MCP, openPASO, PyAnsys, or an Abaqus/OpenFOAM/CalculiX driver):
> the executor runs the model; this skill enforces engineering gates, discretization bounds, and human-judgment boundaries.
> **This file is the router** — load a file from `references/` only when its topic is in play. Not for pure CAD or closed-form hand calcs.

## Status model (two states only)

| Status | Meaning | Mandatory bar | Never |
|---|---|---|---|
| **DIAGNOSTIC** | Setup check, conflict or incomplete evidence | State the open issue and next check | Use the number for a design decision |
| **VERIFIED** | Evidence for the stated quantity and purpose | All **5 rules** below pass for the applicable physics + minimal trace | Extend to other loads, locations, validation or release |

**Before solving**, align the requirement with the actual geometry/deck before meshing or launch.
For a new model, lay out a compact **BC & assumption table** (`BC / assumption ↔ spec source ↔ open question`,
ordered by QoI impact — no arbitrary cap on questions); add a defeaturing row whenever simplifying
geometry changes a load path, thermal path, contact area, or radiation view (remember overlaps/interferences
may be intentional). Before launch, check the actual tagged faces, side/normal, total area, load integral,
axis, sign, units, and material orientation against an independent target; if they conflict, show both and
stop before launch. Get the engineer's sign-off on missing physical choices instead of guessing. Apply the
same check to existing results.

## 5 hard engineering rules (every VERIFIED result must satisfy all five)

1. **Check units.** Where density matters, cross-check 1g mass or hand-calc frequency independently (`scripts/units_check.py`: `gravity_mass_check` / `check_density`). MAPDL `/UNITS` is metadata only.
2. **Close the relevant balance** (in one global frame: `ΣF_applied + ΣR ≈ 0` and moment balance `ΣM_applied + ΣM_R ≈ 0` about a common point, within ~0.1–1% of the load scale or a justified absolute tolerance when net applied load is zero, via `FSUM`/`PRRSOL`/`SPCFORCES`; heat/mass/CFD imbalances < ~1% by default unless the project sets tighter bounds) and inspect convergence evidence (residual history for iterative solves, equilibrium/algebraic residual for direct solves). **Exit code 0 alone proves neither.**
3. **Track the same quantity of interest (QoI)** at a **fixed physical coordinate, fixed physical offset (St. Venant), fixed region, or ASME SCL** across all grids — never "N elements away", which moves the sample point as the mesh refines. Exclude singular peaks (re-entrant corners, point loads/constraints, weld toes, crack tips): if refinement fails to plateau (monotonic rise alone does not prove a singularity), sample at a fixed physical offset, add the real fillet, or linearize along an SCL; after changing the QoI definition, re-extract across all grids.
4. **State discretization uncertainty beside each reported QoI**, with units and the relevant tolerance. For final/critical use require the GCI checks below for mesh and, where applicable, time step. For exploration label a ZZ/SPR estimate or last-refinement change and its limits.
5. **Check the physical basis.** Use an independent prediction of sign, scale, spatial trend or benchmark where applicable. Humans own load basis, idealization, contact type and allowables. Reject edge-pinned calibration, validate on held-out data and re-solve surrogate optima on full physics.

## Independent read-only reviewer (before VERIFIED on critical/non-trivial runs)

- **When:** before promoting a non-trivial or decision-critical result to **VERIFIED** (not on routine `DIAGNOSTIC` iterations).
- **Information barrier:** launch a fresh **read-only** subagent/thread that sees **only** the requirement / agreed BC table, actual input deck(s), raw solver logs/results, and deterministic gate outputs — **not** the executor's chat history or rationale.
- **Role:** try to refute `VERIFIED` (requirement↔deck mismatch, units, balance, singularity, GCI/tolerance). Cannot edit files; returns concrete blockers to the executor. **Any unresolved reviewer blocker keeps the affected claim `DIAGNOSTIC`.**
- **Fallback (no subagent support):** do **not** role-play "reviewer" in the same context; rely on deterministic scripts (`python scripts/gci.py --json`, `scripts/units_check.py`, `scripts/hourglass_check.py`) and explicitly note that independent review was not performed.

## Fail-closed solver MCP / executor contract

When pairing `femis` with a solver driver or MCP server, enforce a fail-closed boundary:

- **Zero `exec()` / `eval()`** or raw shell passthrough on model/user inputs.
- **Strict path-jail** — all decks, meshes, and result files live inside an isolated run directory; reject `..` traversal and symlinks escaping the workspace.
- **Deck / APDL command denylist** — reject shell-escape and arbitrary host-I/O commands (e.g. MAPDL `/SYS`, `/SYP`, `/EXEC`, `/DELETE`, `/OUTPUT` outside workspace) before solver launch.
- **Real result parsing** — extract QoIs, reactions, energy balances, and residual histories directly from `.rth`/`.rst`/`.op2`/`.odb`/`.out` rather than trusting exit code 0 or log summaries.
- **Automated file integrity (optional for batch/MCP runners)** — record SHA-256 of generated decks and key result artifacts in `run_manifest.json` when an automated runner manages files across runs.
- **Read each validator's actual verdict** (`python scripts/gci.py --json`, `units_check.gravity_mass_check`, `hourglass_check.energy_quality`). A GCI `PASS` (exit 0) covers discretization only; `WARN`/`MARGINAL` exit 3, `INCONCLUSIVE` exits 1, `REJECT`/`FAIL` exit 2.

**Minimal trace for VERIFIED:** record the requirement↔deck mapping, solver/version from banner,
command or model ID, status, and QoI ± uncertainty band with units and tolerance. Missing evidence
keeps the affected claim **DIAGNOSTIC**. Use a short header or `scripts/run_manifest_template.json`.
Keep raw logs out of context.

## Human checkpoints & visual review

Verify which steps run headlessly for the installed solver version, license, template, and session (some
workflows, such as NX `.fem`/`.sim` creation without a seed or AutoCAD-based authoring, still have platform
constraints — see `references/platform-commands.md`). Do not pause for sign-off on every routine diagnostic
iteration; instead, surface high-risk engineering decisions (Rule 5: load basis, idealization, contact type,
allowables, final acceptance) and **share labeled screenshots or plots in chat** for risky spots (BC/contact
faces, mesh near thin walls/holes/gradients, solved contours/deformations). If rendering is unavailable,
share the available raw data and state the limitation. **Never overwrite a baseline model or push/merge
irreversible changes without explicit human authorization.**

## Step 0 — Environment discovery & version-aligned commands

For solver runs, detect the installation, any required license and physical core count first:
- **Linux:** `which ansysNNN nastran abaqus simpleFoam fluent`; `nproc` (check physical cores via `lscpu`).
- **Windows (PowerShell):** search `C:\Program Files\ANSYS Inc`, `C:\Program Files\Siemens`, `C:\Program Files` for `ANSYS*.exe`, `nastran.exe`, `abq*.bat`; physical cores via `(Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum`.
- **Version-aligned commands & minimal smoke test:** confirm every solver flag/API against the detected release's `-help`/docs before relying on it for a VERIFIED run. When authoring a new deck template or changing BC/load syntax, a solver API wrapper, or a result extractor (not on routine parameter tweaks), run a minimal (e.g., 1-element / 2-face) smoke test with a known analytical answer to verify sign conventions, face numbering, and units, and read back the solver's echoed options from the log rather than relying on memory; repeat after changing solver version, export format, or extraction code (see `references/platform-commands.md` §F).

## Core engineering gates & solver teeth

### Consistent units (solvers are unit-free)

| System | Length | Force | Stress / E | Mass | Steel density ρ | Gravity g |
|---|---|---|---|---|---|---|
| **SI (m)** | m | N | Pa | kg | 7850 kg/m³ | 9.81 m/s² |
| **mm-t-s** | mm | N | MPa | tonne | **7.85e-9 t/mm³** | **9810 mm/s²** |

### Elements & mesh quality (`references/meshing-convergence.md`)

- **Quadratic** (mid-side nodes) default for stress/curved geometry; **avoid linear TET4 for stress** (constant-strain over-stiff, slow convergence). Linear for explicit/large deformation.
- **Locking & hourglassing:** fully-integrated linear bending **shear-locks** (~+34% stiff in benchmark); near-incompressible materials **volumetric-lock** (fix with B-bar / SRI / EAS / mixed u–P); reduced-integration linear elements **hourglass** (keep hourglass energy < 5–10% of internal energy).
- **Shells** when thickness/length ≲ 1/10–1/20 (verify offsets — they induce real moments). Quadratic solids resolve mild bending at ~1 elem through thickness (confirm by convergence; ≥2 quadratic for accuracy-critical bending).
- **Pre-solve quality:** negative Jacobian = **fatal**. Starting targets: Jacobian 1–10 · skewness ≤ 0.5 (reject > 0.95) · orthogonal quality > 0.2 (CFD critical) · aspect ratio < ~20 · growth ratio ≤ 1.2–1.5; never place size transitions inside steep gradients.

### Mesh & time-step independence — GCI (`scripts/gci.py`, `references/vv-uq.md`)

- Use ≥3 systematically refined grids with the same QoI, finest first. Require each ratio `r = h_coarse / h_fine ≥ 1.3` for corroboration.
- For a monotone power-law fit require `0 < R = (f₂ − f₁)/(f₃ − f₂) < R_crit = ln(r₂₁)/ln(r₃₂)`. Only equal ratios give a cutoff of 1. Zero signal leaves the order undefined.
- Run `python scripts/gci.py h1 f1 h2 f2 h3 f3 [--formal-order P] [--grid4 h4 f4] [--abs-tol TOL] [--json]`. The fitted three-grid asymptotic ratio reduces to `|f₁/f₂|`; supply an independently justified `--formal-order P` (record the justification in the trace) and/or `--grid4 h4 f4` (`r₄₃ ≥ 1.3`) and check order agreement.
- Require `PASS` (exit 0; `WARN`/`MARGINAL` exit 3, `INCONCLUSIVE` exits 1, `REJECT`/`FAIL` exit 2). Use `--abs-tol` in QoI units for temperature scales (K vs °C) and zero/near-zero QoIs where relative `%` is misleading or undefined.
- See `references/meshing-convergence.md` §5 for Richardson, safety factors, unequal ratios and single-mesh estimators.

### Solver, connections & thermal/cryo pitfalls

- **Parallelism & solvers:** `-np` = **physical** cores (DMP > SMP; >4 often needs HPC packs). Direct sparse in-core for ill-conditioned/nonlinear/modal (out-of-core ~10× slower); PCG for large well-conditioned 3D solids. Never loosen tolerance to force convergence.
- **Connections:** `RBE2` is rigid (**adds stiffness — common over-stiffening bug**); `RBE3` distributes load without added stiffness. Bolts: `Fi ≈ 0.7×proof`, `T = K·F·d` (`K ≈ 0.2`), VDI 2230, scatter ±3% (ultrasonic) to ±35% (dry torque), **CTE mismatch shifts preload at cryo**. Welds: hot-spot/structural stress (IIW), never raw toe peak.
- **Thermal & cryogenic traps:**
  - **Vacuum/cryo contact:** gas path vanishes (`h_g → 0`); `h_c` drops ~1 order from ~200 K to ~20 K and rises with contact pressure — never assume perfect contact.
  - **MAPDL `CONTA174 KEYOPT(1)=0`:** reusing structural contacts in a thermal solve is **thermally inert** (zero conduction, bodies stay at initial T) → author thermal contacts fresh or set `KEYOPT(1)=2` (`references/ansys-thermal-contact-pitfalls.md`).
  - **Cryo thermal strain:** use integrated **∫α(T)dT** (secant CTE with explicit `TREF`), never flat room-temperature extrapolation.
  - **Steep `cp(T)` / phase change:** use enthalpy + **`THOPT,FULL`** (not Quasi) nonlinear thermal formulation.
  - **Transient Δt lower oscillation limit:** beside the `Fo = αΔt/L²` accuracy bound, too-small `Δt` on a coarse mesh triggers spatial oscillation in Crank–Nicolson/θ-schemes → **refine the mesh, do not shrink Δt** (backward-Euler default).

### Sanity checks by physics (apply relevant rows)

| Gate | Pass criterion |
|---|---|
| **Equilibrium** | `ΣF_applied + ΣR ≈ 0` and `ΣM ≈ 0` per axis in one frame within ~0.1–1% of load scale (or abs tol if net load ≈ 0) (`FSUM`/`PRRSOL`/`SPCFORCES`) |
| **1g mass check** | 1g reaction = Σ(ρ·V)·g within ~1% (`scripts/units_check.py`) |
| **Free-free modal** | Dimensionality-correct RBM count ≈ 0 Hz (< ~1e-4 Hz; 6 for 3D solid) |
| **3-2-1 + uniform ΔT** | Single-material free expansion → thermal stress ≈ 0 (over-constraint detector) |
| **Thermal/flow connectivity** | All QoI bodies in one conducting component reaching a BC (stuck at initial T = isolated) |
| **Convergence** | Iterative solves: residuals down ≥3–4 orders (default unless project sets tighter) and corrections met; direct solves: equilibrium/algebraic residual checked; CFD imbalance < 1% + integral plateau |
| **Singularity check** | QoI plateaus under refinement; singular peaks excluded or ASME-linearized |
| **Benchmark / hand-calc** | Within a few % of Roark / Timoshenko / NAFEMS where applicable |
| **Visual field check** | Render deformed/contour/streamlines — smooth where expected, no checkerboard or BC hot-spots |
| **Margin vs allowable** | Report QoI as margin of safety against a **named** criterion/code — never a bare stress |

*BC symmetry rule:* a single symmetry model misses antisymmetric buckling/modal modes — model full geometry or combine symmetric + antisymmetric sets. Place BCs ≥1 characteristic dimension from QoIs.

## Domain router (load on demand)

| Domain | Top Pitfall / Gate | Reference & Scripts |
|---|---|---|
| **Meshing & convergence** | Avoid TET4 for stress; locking/hourglass; GCI (`r≥1.3`, non-degenerate AR); ZZ/SPR; p/hp; SCL linearization | `references/meshing-convergence.md`, `scripts/gci.py` |
| **Materials** | True vs engineering σ–ε in plasticity; multi-mode hyperelastic fit; T-dependent cryo `∫α(T)dT` | `references/material-modeling.md` |
| **Solver numerics** | Physical cores; DMP>SMP; read residual history; negative/zero pivots; Newmark/HHT-α vs explicit CFL `Δt≤L_min/c` | `references/solver-numerics.md` |
| **Mechanical connections** | RBE2 over-stiffens vs RBE3; contact chatter (`FKN`/damping); VDI 2230 bolts + cryo CTE; IIW weld hot-spot | `references/mechanical-connections.md` |
| **Thermal & coupling** | Lower `Δt` oscillation limit; `THOPT,FULL` for steep `cp(T)`; `TOFFST`/enclosure row-sum→1; MLI ε*~0.01–0.05; `.rth`→`LDREAD` + `TREF` | `references/thermal-and-coupling.md` |
| **Thermal contact (TCR/TCC)** | Vacuum deletes gas path; `h_c` drops ~1 order ~200→20 K; pressure dependence | `references/thermal-contact-resistance.md` |
| **Ansys thermal pitfalls** | `CONTA174 KEYOPT(1)=0` thermally inert; `-dis` stragglers; silently-skipped batch non-convergence `[AUTHOR-VERIFIED]` | `references/ansys-thermal-contact-pitfalls.md` |
| **Dynamics, NVH & rotordynamics** | Modal ≥80–90% effective mass + residual vectors; PSD 3σ/Miles; SRS Q=10; Campbell/gyroscopic ≠ zero-speed modal | `references/dynamics-nvh-acoustics.md`, `scripts/mac.py` |
| **Acoustics FEM** | ≥6 elem/λ is only a minimum floor (pollution error grows with `k`); interior FEM vs exterior BEM/PML/IE | `references/acoustics-fem.md` |
| **CFD** | k-ω SST default; avoid buffer `5<y+<30` for standard wall functions; monitor integrals + imbalances <1% | `references/cfd.md`, `scripts/yplus.py` |
| **Electromagnetics** | Eddy-current ≥2 elem in skin depth `δ=√(2/ωμσ)`; full-wave needs Nédélec edge elements; PyAEDT headless | `references/electromagnetics.md` |
| **Fracture mechanics** | Read `J` from domain integral (check contour path-independence), never singular tip stress; LEFM vs EPFM | `references/fracture-mechanics.md` |
| **Fatigue & durability** | Rainflow + Miner; Neuber/Glinka notch; Dirlik PSD vibration fatigue; never fatigue a singular peak | `references/fatigue-durability.md`, `scripts/rainflow.py` |
| **Composites** | Crack-band fracture-energy regularization for CDM mesh objectivity; CZM/VCCT delamination; draping/hot-wet | `references/composites-analysis.md` |
| **Plasticity & inelastic** | Bree shakedown/ratcheting; ASME VIII-2 stress linearization (`P_m/P_L/P_b/Q/F` vs `S_m`, `S_PS`) | `references/plasticity-inelastic-assessment.md` |
| **Buckling & stability** | LBA is an upper bound → GNIA/GMNIA + imperfections/NASA SP-8007 KDF; full/antisymmetric modes; arc-length | `references/buckling-stability.md` |
| **Explicit / crash / impact** | Mass scaling <~5%; hourglass energy <5–10% of IE; energy balance gate; Lagrangian/SPH/ALE/CEL | `references/explicit-dynamics-impact.md`, `scripts/hourglass_check.py` |
| **Coupled process sim** | Battery thermal runaway, AM inherent-strain/Goldak, welding, curing, molding, casting; field mapping | `references/coupled-process-simulation.md` |
| **Substructuring, MBD & ROM** | Craig-Bampton CMS, Guyan/modal ROM, FMI/FMU co-sim, inertia relief, submodeling | `references/advanced-methods.md`, `references/specialized-analyses.md` |
| **Topology optimization** | SIMP filter = min length scale; TO is a concept — reconstruct & re-solve verified geometry | `references/topology-optimization.md` |
| **Optimization & calibration** | Fit the QoI (not aggregate); reject edge-pinned knobs; re-solve surrogate optimum on full FE | `references/optimization-calibration.md` |
| **ML surrogates & data ROM** | Solve-vs-predict: valid only inside training envelope; re-solve optimum/critical points on full physics | `references/ml-surrogates-and-rom.md` |
| **V&V, UQ & governance** | Verification before validation; `u_val²=u_num²+u_input²+u_D²` (`|E|≤u_val` = resolution floor); NASA CAS / Sandia PCMM | `references/vv-uq.md` |
| **Software & cross-solver** | Tool selection, licensing, headless support, STEP/`.bdf`/`.inp`/`.cdb`/CGNS/VTK interoperability | `references/software-landscape.md` |
| **Automation & live sessions** | CLI/API/MCP batch recipes; inspect→step→re-inspect loop; PyMechanical/COMSOL/Abaqus/HPC notes | `references/platform-commands.md`, `references/driving-live-sessions.md`, `references/pymechanical-headless.md`, `references/comsol.md` |
| **Skill sourcing & evals** | Router claim sourcing map; tag coverage; structural + live A/B evals; manifest template | `references/claims-validation.md`, `references/provenance-coverage.md`, `scripts/provenance_coverage.py`, `scripts/run_skill_evals.py`, `scripts/live_eval.py`, `scripts/units_check.py`, `scripts/run_manifest_template.json` |

## Failure triage (symptom → cause → decisive test → fix)

| Symptom | Likely cause | Decisive test | Fix |
|---|---|---|---|
| Transient thermal bodies stay at initial T | Isolated body or contact lacks TEMP DOF | Single-anchor transient; check `KEYOPT(1)` | Author thermal contacts fresh / `KEYOPT(1)=2`; LINK33 network |
| Steady thermal singular, no `.rth` | Disconnected component / no BC path | `CNCHECK,DETAIL` + union-find on deck | Connect component / re-anchor at measured T |
| Contact edits don't change result | Mesh not rebuilt (contacts are mesh) | Element count before/after | `ClearGeneratedData()` then `GenerateMesh()` |
| Peak stress rises with refinement | Singularity | Refine ×2–3 → no plateau | Read away / add fillet / sub-model / ASME linearize |
| CFD residuals low, answer wrong | Integrated quantities still drifting | Monitor drag / `ṁ` / imbalance | Run to integral plateau + imbalance < 1% |
| Balance fails (`FSUM` ≠ applied) | Under/over-constraint, lost contact | Check SPC forces & contact status | Fix BC / contact before quoting any stress |
| PyDPF empty result on valid `.rst` | `ansys-dpf-core` ↔ server mismatch | Check mesh non-empty | Match versions; `/FCOMP,RST,0` |
| Negative/zero pivot | RBM / lost contact / bad props | `CNCHECK`; check constraints | Constrain DOF; seat/stabilize contact; fix props |
| Contact chatter (flips every iter) | Penalty too stiff / no damping | Watch contact-status history | Lower `FKN`, add stabilization damping, tune pinball |
| Negative volume (explicit) | Severe element distortion | Inspect deformation at fail step | Add erosion, refine, cut mass-scaling, hourglass ctrl |
| GCI `p` far from formal order / `R∉(0,R_crit)` | Coarse/noisy grids or singularity | Check grid ratios and QoI | Refine systematically (`r≥1.3`), investigate singularities |
| Radiation won't converge | Enclosure row-sum ≠ 1 / large step | Check enclosure closure & ε | Close enclosure; over-relax; cut load step |
