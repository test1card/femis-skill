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
  version: "1.1.0"
---

# FEM / CAE — structural · thermal · CFD · multiphysics

> **This skill governs engineering claims — it does not drive solvers or make final engineering decisions.**
> Pair it with an executor/MCP (PyMAPDL, PyMechanical, PyFluent, OASiS, an Abaqus/OpenFOAM driver, or a CAE MCP):
> the executor runs the model; this skill enforces engineering gates, discretization bounds, and human-judgment boundaries.
> **This file is the router** — load a file from `references/` only when its topic is in play. Not for pure CAD or closed-form hand calcs.

## Status model (two states only)

| Status | Meaning | Mandatory bar | Never |
|---|---|---|---|
| **DIAGNOSTIC** | Setup, mesh, connectivity, or root-cause check | Solve runs or isolates one failure mode; result file readable | Quote numbers as design/physics conclusions |
| **VERIFIED** | Engineering result usable for decisions | All **5 hard rules** below pass + minimal trace attached | Report a singular peak, unconverged solve, or unverified surrogate prediction |

A **DIAGNOSTIC** output is never an engineering result — label it clearly and stop before making design claims.

## 5 hard engineering rules (every VERIFIED result must satisfy all five)

1. **Units & density verified** — consistent unit system checked via 1g mass check or hand-calc frequency (`scripts/units_check.py`). Density is the silent corruptor (passes statics, wrecks dynamics/explicit/transient-thermal); MAPDL `/UNITS` is metadata only.
2. **Balance closed; convergence read from residual history** — Σreactions = Σapplied (< ~0.1–1%, `FSUM`/`PRRSOL`/`SPCFORCES`), heat/mass/CFD imbalances < ~1%, integrated QoIs plateaued. **Never equate exit code 0 with convergence.**
3. **QoI is not on a singularity** — sharp re-entrant corners, point loads/constraints, weld toes, and crack tips diverge under refinement. If peak rises monotonically with refinement, read 1–2 elements away (St. Venant), add the real fillet, or linearize along an SCL (ASME).
4. **Discretization error (mesh + Δt) quantified and stated** — for final/critical conclusions, run **≥3 systematically refined grids (`r ≥ 1.3`, `0 < R < R_crit = ln(r₂₁)/ln(r₃₂)`, non-degenerate asymptotic check via `scripts/gci.py`)**; for exploratory checks, state an explicit single-/two-mesh estimate (ZZ/SPR or last-refinement Δ) with its limitation. A bare single-mesh number is never a VERIFIED result.
5. **Never silently invent physical assumptions; reject edge-pinned calibration** — contact type (bonded vs frictional), load case/basis, defeaturing scope, and allowable/design code require explicit **human engineering judgment**. `calibration ≠ validation` (validate on held-out data); reject calibration knobs pinned at corridor edges; re-solve ML/surrogate optima on full physics before claiming VERIFIED.

## Fail-closed solver MCP / executor contract

When pairing `femis` with a solver driver or MCP server, enforce a fail-closed boundary:

- **Zero `exec()` / `eval()`** or raw shell passthrough on model/user inputs.
- **Strict path-jail** — all decks, meshes, and result files live inside an isolated run directory; reject `..` traversal and symlinks escaping the workspace.
- **Deck / APDL command denylist** — reject shell-escape and arbitrary host-I/O commands (e.g. MAPDL `/SYS`, `/SYP`, `/EXEC`, `/DELETE`, `/OUTPUT` outside workspace) before solver launch.
- **Real result parsing** — extract QoIs, reactions, energy balances, and residual histories directly from `.rth`/`.rst`/`.op2`/`.odb`/`.out` rather than trusting exit code 0 or log summaries.
- **Deterministic validator emits `PASS`/`FAIL`** — stdlib/script gates (`scripts/gci.py`, `scripts/units_check.py`, `scripts/hourglass_check.py`, balance/connectivity checks) emit hard `PASS`/`FAIL` verdicts instead of LLM self-approval.

**Minimal trace (required for VERIFIED, no multi-file paperwork):** record solver name + verified version (from detected install `-help`/banner), launch command, SHA-256 of input deck and result file, status (`DIAGNOSTIC`/`VERIFIED`), and QoI ± error band (a 4-line header or compact `run_manifest.json` per `scripts/run_manifest_template.json`). Never dump raw solver logs into context.

## Headless-vs-human boundary (detail: `references/agent-automation-boundary.md`)

| Operation | Owner | Key constraint |
|---|---|---|
| CAD import / basic cleanup | `AGENT-VIA-API` + `HUMAN-JUDGMENT` | Scriptable STEP/Parasolid import; *what to defeature* is engineering judgment |
| Meshing | `AGENT-HEADLESS` (Ansys) · `HUMAN-GUI` seed (NX) | NX `.fem`/`.sim` templates fail headless → seed once in GUI, then drive batch |
| Materials, BCs, loads | `AGENT-HEADLESS` + `HUMAN-JUDGMENT` | Scriptable; supply T-dependent data; never invent load cases or allowables |
| Contacts / connections | `AGENT-HEADLESS` (build) + `HUMAN-JUDGMENT` (type) | Building is scriptable; bonded vs frictional and RBE2 vs RBE3 change the physics |
| Parameterization | `AGENT-HEADLESS` (PyMAPDL `*SET`) · `HUMAN-GUI` (WB `P#`, NX, HEEDS) | Only PyMAPDL parameterizes cleanly without GUI |
| Batch solve & optimization | `AGENT-HEADLESS` / `AGENT-VIA-API` + `LICENSE-GATED` | `ansys -b`, `nastran`, `abaqus`, `fluent -g`, OpenFOAM, PyAEDT; parallel seats cost licenses |
| Extraction & plots | `AGENT-HEADLESS` | PyDPF, pyNastran, `.odb`, SINDA `.out`, pyvista/ParaView `pvbatch` |
| Test↔FE node pairing (MAC) | `HUMAN-GUI` | Interactive test/FE sensor alignment is GUI work |

## Step 0 — Environment discovery & version-aligned commands

Never assume paths, versions, or flags. Detect the installed solver, license env (`$ANSYSLMD_LICENSE_FILE` / `$LM_LICENSE_FILE`), and **physical** core count first:
- **Linux:** `which ansysNNN nastran abaqus simpleFoam fluent`; `nproc` (check physical cores via `lscpu`).
- **Windows (PowerShell):** search `C:\Program Files\ANSYS Inc`, `C:\Program Files\Siemens`, `C:\Program Files` for `ANSYS*.exe`, `nastran.exe`, `abq*.bat`; physical cores via `(Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum`.
- **Version-aligned commands:** confirm every solver flag/API against the detected release's `-help`/docs before relying on it for a VERIFIED run.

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

- **≥3 systematically refined grids**, `r = h_coarse / h_fine ≥ 1.3`, tracking one scalar QoI `f` (`f₁` finest).
- Gate first on **Roache / Celik convergence ratio `R = (f₂ − f₁)/(f₃ − f₂)`** with general threshold **`R_crit = ln(r₂₁)/ln(r₃₂)`** (`1.0` when `r₂₁ = r₃₂`): `0 < R < R_crit` converging; **reject** `R ≤ 0` (oscillatory) and `R ≥ R_crit` (diverging or zero-order — a small GCI on diverging data is meaningless).
- Observed order `p`: Celik (2008) iterative solve for unequal ratios (reduces to `ln|(f₃−f₂)/(f₂−f₁)| / ln(r)` for equal `r`). Compute `r^p − 1` via `expm1(p * ln(r))` to avoid cancellation as `r → 1`.
- Richardson extrapolate: `f_exact ≈ f₁ + (f₁ − f₂) / expm1(p·ln r₂₁)`. `GCI_fine = Fs·|ε₂₁| / expm1(p·ln r₂₁)`, `Fs = 1.25` (≥3 grids) / `3.0` (2 grids). Accept when fine-pair change < ~1–2% and `GCI_fine ≤ ~1–3%`.
- **Asymptotic-ratio degeneracy (critical):** when `r₂₁ ≈ r₃₂` — and whenever `p` is solved from the same 3 grids — `GCI₂₃ / (r^p · GCI₁₂)` algebraically reduces to `|f₁ / f₂|` and does **NOT** prove asymptotic-range convergence! Verify asymptotic behavior by comparing `p_obs` against the scheme's formal order (`scripts/gci.py ... --formal-order P`, checking `|p_obs − p_formal| / p_formal`) and/or adding a 4th grid (`--grid4 h4 f4`, confirming `p₁₂₃ ≈ p₂₃₄`).
- **Single-mesh complement:** ZZ/SPR recovery is asymptotically exact (`θ → 1`, an *estimate*, not a guaranteed bound); `p`-refinement is exponential on smooth fields, graded `hp` recovers exponential rates at isolated singularities; DWR targets a single QoI directly.

### Solver, connections & thermal/cryo pitfalls

- **Parallelism & solvers:** `-np` = **physical** cores (DMP > SMP; >4 often needs HPC packs). Direct sparse in-core for ill-conditioned/nonlinear/modal (out-of-core ~10× slower); PCG for large well-conditioned 3D solids. Never loosen tolerance to force convergence.
- **Connections:** `RBE2` is rigid (**adds stiffness — common over-stiffening bug**); `RBE3` distributes load without added stiffness. Bolts: `Fi ≈ 0.7×proof`, `T = K·F·d` (`K ≈ 0.2`), VDI 2230, scatter ±3% (ultrasonic) to ±35% (dry torque), **CTE mismatch shifts preload at cryo**. Welds: hot-spot/structural stress (IIW), never raw toe peak.
- **Thermal & cryogenic traps:**
  - **Vacuum/cryo contact:** gas path vanishes (`h_g → 0`); `h_c` drops ~1 order from ~200 K to ~20 K and rises with contact pressure — never assume perfect contact.
  - **MAPDL `CONTA174 KEYOPT(1)=0`:** reusing structural contacts in a thermal solve is **thermally inert** (zero conduction, bodies stay at initial T) → author thermal contacts fresh or set `KEYOPT(1)=2` (`references/ansys-thermal-contact-pitfalls.md`).
  - **Cryo thermal strain:** use integrated **∫α(T)dT** (secant CTE with explicit `TREF`), never flat room-temperature extrapolation.
  - **Steep `cp(T)` / phase change:** use enthalpy + **`THOPT,FULL`** (not Quasi) nonlinear thermal formulation.
  - **Transient Δt lower oscillation limit:** beside the `Fo = αΔt/L²` accuracy bound, too-small `Δt` on a coarse mesh triggers spatial oscillation in Crank–Nicolson/θ-schemes → **refine the mesh, do not shrink Δt** (backward-Euler default).

### Mandatory sanity gates

| Gate | Pass criterion |
|---|---|
| **Equilibrium** | Σreactions = Σapplied per axis within ~0.1–1% (`FSUM`/`PRRSOL`/`SPCFORCES`) |
| **1g mass check** | 1g reaction = Σ(ρ·V)·g within ~1% (`scripts/units_check.py`) |
| **Free-free modal** | Dimensionality-correct RBM count ≈ 0 Hz (< ~1e-4 Hz; 6 for 3D solid) |
| **3-2-1 + uniform ΔT** | Single-material free expansion → thermal stress ≈ 0 (over-constraint detector) |
| **Thermal/flow connectivity** | All QoI bodies in one conducting component reaching a BC (stuck at initial T = isolated) |
| **Convergence** | Residual history down ≥3–4 orders, nonlinear force/disp tol met, CFD imbalances < 1% + integral plateau |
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
| **Automation & live sessions** | Headless-vs-GUI matrix; inspect→step→re-inspect loop; PyMechanical/COMSOL/CLI recipes | `references/agent-automation-boundary.md`, `references/driving-live-sessions.md`, `references/platform-commands.md`, `references/pymechanical-headless.md`, `references/comsol.md` |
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
| GCI `p` far from formal order / `R∉(0,1)` | Coarse/noisy grids or singularity | Run `--formal-order` or `--grid4` | Refine systematically (`r≥1.3`); pick non-singular QoI |
| Radiation won't converge | Enclosure row-sum ≠ 1 / large step | Check enclosure closure & ε | Close enclosure; over-relax; cut load step |
