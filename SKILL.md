---
name: femis
description: >-
  Practical finite element analysis (FEA / FEM) and CAE playbook for engineers
  and AI coding agents: material/BC alignment, defeaturing, solver field notes,
  mesh convergence (GCI), V&V/UQ, visual checkpoints, and small tested Python
  calculators across Ansys, Abaqus, Nastran, LS-DYNA, COMSOL, OpenFOAM,
  Simcenter, CalculiX, Elmer, and Thermal Desktop.
license: Apache-2.0
metadata:
  version: "1.6.0"
---

# FEM / CAE — practical playbook (structural · thermal · CFD · multiphysics)

> **Practical playbook + field notes + tested calculators for engineers working with AI coding agents.**
> Your existing CLI, API, or MCP server (Ansys MAPDL/Mechanical/Fluent MCP, FreeCAD MCP, PyAnsys, Abaqus,
> OpenFOAM, CalculiX, Elmer, Nastran, COMSOL) runs the solver; you choose the physical assumptions and
> make the engineering decision. **This file is the router** — load a file from `references/` only when
> its topic is in play. Not for pure CAD or closed-form hand calcs.

## Start here (pick the situation)

First identify the **engineering decision, quantity of interest (QoI), and acceptance tolerance**.
Show what you know about the model, where it came from, and which unresolved choices could change the
answer — ask the engineer about those choices together.

| Situation | First action |
|---|---|
| **New STEP assembly / new model** | Complete the **Before the first solve** tables (materials, BCs, defeaturing) and get sign-off on unresolved physical choices before meshing or solving. |
| **Modifying an existing model** | State only **what changed** since the last run and which prior checks are invalidated; never carry results across a CAD geometry/thickness revision, rationalize stale mesh mass drift as "margin", or mix CAD revisions inside one GCI series. |
| **Reviewing existing results** | Check actual model setup (materials, BCs, areas, units) against the requirement and run the **Five checks** below before relying on any number. |

## Before the first solve

Build two compact tables before meshing or launching (group identical parts/BCs, call out exceptions;
order open questions by QoI impact — no arbitrary question cap):

1. **Part & material table** — keep *what the part is made of* separate from *where the property curve comes from*:

   | STEP / model part | Spec / engineer source (alloy & condition) | Property table & T-range | Actually assigned in model |
   |---|---|---|---|
   | e.g., bracket / thermal shield | Confirm alloy grade & temper with engineer | `E(T)`, `k(T)`, `cp(T)` source & valid range | Read back from deck + check spot value (`E` or `k(T)` with units) |

   Before solving, read material assignments from element/body properties down to the property table, print
   a spot check (e.g. `E` or `k(T)` with units), and share a body-by-material render. Never silently
   substitute a different alloy when the spec is missing — you may prepare geometry while waiting for the answer.

2. **BC, contact & defeaturing table** (`BC / contact / assumption ↔ spec source ↔ open question`):
   - Add a defeaturing row whenever simplifying geometry changes a load path, thermal path, contact area,
     inertia/tip mass, or radiation view (note overlaps/interferences may be intentional).
   - **Load & area parity:** before launch, verify actual tagged faces, side/normal, axis, sign, units,
     material orientation, and physically active discrete source/load locations (never assume symmetric
     activation) against an independent resultant (`∫ p (n·e) dA` up to the actual seal/support line vs
     `∫ dA` wetted exchange area; `load_parity_check`).
   - **Contact, revision & clearance fidelity:** confirm actual contact proximity (`distance ≤ tol` — zero
     interference does not prove support), keep contact/bearing area consistent between CAD and companion
     pressure/`h_c(P)` calcs (no hidden unmodeled `A_eff`), verify mesh-to-CAD revision parity
     (`model_parity_check`), and measure critical local mesh clearances against the agreed idealization. If
     the actual model conflicts with the spec, show both and pause before launching an expensive solve.

## Working with a solver or MCP

- **Step 0 — discover the environment:** detect solver install, release version, required license, and
  physical core count (`lscpu` / `nproc` on Linux; `C:\Program Files\ANSYS Inc` / `Win32_Processor` on
  Windows). Confirm solver flags/APIs against the installed release's `-help`/docs.
- **Verify headless support & share visual checkpoints:** check which steps run headlessly for the
  installed version, license, template, and session (e.g. NX `.sim` authoring without a seed or AutoCAD
  Thermal Desktop still have platform caveats — see `references/platform-commands.md`). Do not pause for
  sign-off on routine diagnostic iterations; instead share **labeled screenshots or plots in chat** for
  risky spots (part/material map, defeatured before/after, BC/contact faces, thin-wall/hole meshes, solved
  contours). If rendering is unavailable, share extracted numeric summaries and state the limitation.
  **Never overwrite a baseline model or push/merge irreversible changes without explicit human approval.**
- **Minimal smoke test on new setups:** when authoring a new deck template or changing BC/load syntax,
  a solver API wrapper, or a result extractor (not on routine parameter tweaks), run a minimal 1-element /
  2-face analytical check and read back the solver's echoed options from the log (`references/platform-commands.md` §F).
- **Host/MCP isolation & real outputs:** enforce workspace path-jails, shell-escape blocks (`/SYS`, etc.),
  and timeout hygiene at the host/driver layer (`references/driving-live-sessions.md`). Always read actual
  solver outputs (`.rth`, `.rst`, `.op2`, `.odb`, `.out`, `.dat`) rather than trusting exit code 0; keep
  raw logs out of the prompt.
- **Compact run note** (keep beside the run, or use `scripts/run_manifest_template.json` for automation):
  ```text
  Run: <id / case_id> | Solver: <name & version> | Status: DIAGNOSTIC / QUALIFIED
  Objective & QoI: <quantity, stated purpose (absolute accuracy vs comparison), fixed location/region, tolerance & units>
  Materials & BCs: <part -> alloy + property source; key BCs/contacts & areas>
  Changes since last run: <delta only, or "initial setup">
  Checks: units=<...>, balance=<...>, QoI=<val +/- GCI or grid_span_abs & margin>, basis=<...>, shared_inputs=<...>
  Open items / next step: <what still blocks QUALIFIED, or reviewer model & what the check cannot expose>
  ```

## Five checks before relying on a result

Every **QUALIFIED** quantity must pass all five applicable checks for its stated purpose (otherwise keep it **DIAGNOSTIC**):

1. **Check units, geometry/load parity, property ranges & physical bounds.** Extract raw solver reactions, mass, heat balance (strictly grouped by `(step, increment, time)` with `local_observation` vs `--expected-ports` aggregate completeness), modes, buckling factors, deterministic `analysis_kind`, errors (with unambiguous sibling `.err` / `input_files` manifest and optional `--temp-table-csv`), `femis.quantity.v1`, and `triad_envelope.v1` directly from CalculiX `.dat`/`.inp` or MAPDL `.out` (`scripts/extract_solver.py`) rather than hand-transcribing numbers; cross-check 1g mass, CAD-to-mesh parity, applied load resultant, load-drift vs GCI, transient control-volume energy balance (`transient_energy_balance_check`), `scripts/quantity_catalog.json` dimensions, property-table ranges, steady thermal bounds (`scripts/units_check.py`), and solver-derived exact-integer working-clearance evidence bound to part pairs (`scripts/clearance_evidence.py --from-solver`). MAPDL `/UNITS` is metadata only.
2. **Close the relevant balance** — global (`ΣF_applied + ΣR ≈ 0` and `ΣM ≈ 0` about one point in one frame within ~0.1–1% of load scale or a justified absolute tolerance when net load is zero; heat/mass/CFD imbalance < ~1% unless tighter is set) plus one physically meaningful local path check (e.g. junction heat flow or thermal-resistance ΔT scale). Inspect convergence history (iterative residuals or direct algebraic/equilibrium residual). On a balance failure or unstable eigenmode, verify the solver's output definition (e.g. body-force terms in `RF`) and re-run on the unchanged model varying **one** numerical parameter at a time; compare input drift and numerical scatter against the grid delta and decision margin. **Exit code 0 alone proves neither.**
3. **Track the same QoI at a fixed physical location** — fixed coordinate, fixed physical offset (St. Venant), fixed region, or ASME SCL across all grids — never *"N elements away"*. Exclude singular peaks (re-entrant corners, point loads/constraints, weld toes, crack tips): if refinement fails to plateau (monotonic rise alone does not prove a singularity), sample at a fixed physical offset, add the real fillet, or linearize along an SCL; after changing the QoI definition, re-extract across all grids.
4. **State discretization uncertainty or grid sensitivity beside each reported QoI**, matching the stated purpose (units and tolerance included):
   - **Absolute-accuracy claim:** require `scripts/gci.py` `PASS` (`± GCI_fine`) or an independent reference solution with a justified error bound (`|f₁ − f_ref| + B_ref`).
   - **Comparison / design-selection claim (when observed order `p` is unresolved on unstructured 3D meshes):** after passing checks 1, 2, 3, and 5 on ≥ 3 systematically refined grids (`r ≥ 1.3`), report `grid_span_abs`, separately verified iteration/view-factor/fixed-mesh sensitivity, resolved local physics, a targeted refinement or independent re-mesh check on the key risk, and the decision margin. Leave discretization error to `h → 0` explicitly unquantified — never present `F_s · span` as a proven accuracy bound, and never bypass persistent growth (`R ≥ R_crit`) or a margin smaller than grid sensitivity.
   - **Exploration / debugging:** keep **DIAGNOSTIC** and label single-mesh limits, ZZ/SPR estimate, or last-refinement delta.
5. **Check the physical basis.** Compare sign, scale, spatial trend, or thermal/structural resistance against an independent estimate or benchmark. For any omitted path, source, or idealization that could shift the QoI, run an independent bounding estimate at operating load (e.g. `∫k(T)dT`, `I²R`, contact drop); if the bound can change the decision, keep the result **DIAGNOSTIC**. Humans own load basis, material choice, idealization, contact type, and allowables. Reject edge-pinned calibration, validate on held-out data, and re-solve surrogate optima on full physics.

### Reporting status & optional independent review

| Status | Meaning | Mandatory bar | Never |
|---|---|---|---|
| **DIAGNOSTIC** | Setup check, defect, conflict, or incomplete evidence | State the open issue and next check | Use the number for a design decision |
| **QUALIFIED** | Fit for the **stated purpose** (absolute accuracy or comparison) | All **5 checks** pass + compact run note bound to case, location, load & purpose; state `± GCI` (if `PASS`), reference bound, or `grid_span_abs` + margin (if comparison-only) | Claim `h → 0` accuracy without GCI/reference, treat same-mesh cross-solver agreement as grid convergence or validation, conflate calculation quality with passing an allowable, or certify assembly kinematics, DFM, component ratings, or release |

- **Independent read-only review (for critical/non-trivial QUALIFIED claims):** launch a fresh read-only
  reviewer — preferring a different model family/provider when available to reduce correlated blind
  spots — that sees only the requirement / agreed tables, actual deck(s), raw solver logs/results, and
  calculator outputs (not the executor's chat rationale). Record the reviewer model, shared inputs, and
  which errors the check cannot expose in the run note. Any unresolved blocker keeps the claim
  **DIAGNOSTIC**. If subagents are unavailable, do **not** role-play a reviewer in the same context; rely
  on deterministic scripts and state that no independent review was performed.

## Core engineering gates & solver teeth

### Consistent units (solvers are unit-free)

| System | Length | Force | Stress / E | Mass | Steel density ρ | Gravity g |
|---|---|---|---|---|---|---|
| **SI (m)** | m | N | Pa | kg | 7850 kg/m³ | 9.81 m/s² |
| **mm-t-s** | mm | N | MPa | tonne | **7.85e-9 t/mm³** | **9810 mm/s²** |

### Elements & mesh quality (`references/meshing-convergence.md`)

- **Quadratic** (mid-side nodes) default for stress/curved geometry; **avoid linear TET4 for stress** (constant-strain over-stiff, slow convergence). Linear for explicit/large deformation.
- **Locking & hourglassing:** fully-integrated linear bending **shear-locks** (~+34% stiff in benchmark); near-incompressible materials **volumetric-lock** (fix with B-bar / SRI / EAS / mixed u–P); reduced-integration linear elements **hourglass** (keep hourglass energy < 5–10% of internal energy).
- **Shells** when thickness/length ≲ 1/10–1/20 (verify mid-surface offsets — they induce real moments). On load-bearing thin walls under buckling, pressure bending, or contact bearing, use shells or **≥2 curved-midside quadratic solids through thickness** with balanced in-plane sizing (splitting thickness without tangential refinement spawns high-AR pancake slivers).
- **Pre-solve quality:** negative Jacobian = **fatal**. Starting targets: Jacobian 1–10 · skewness ≤ 0.5 (reject > 0.95) · orthogonal quality > 0.2 (CFD critical) · aspect ratio < ~20 · growth ratio ≤ 1.2–1.5; never place size transitions inside steep gradients. Report both global warning share and **per-body localization** (one solver may run silently on slivers another flags at `>10%`).

### Mesh & time-step independence — GCI (`scripts/gci.py`, `references/vv-uq.md`)

- Before a grid series, fix the coordinate/region, extraction method, tolerance, and basis for formal order.
- Use ≥3 systematically refined grids with the same QoI, finest first. Require each ratio `r = h_coarse / h_fine ≥ 1.3` for corroboration.
- For a monotone power-law fit require `0 < R = (f₂ − f₁)/(f₃ − f₂) < R_crit = ln(r₂₁)/ln(r₃₂)`. Only equal ratios give a cutoff of 1. Zero signal leaves the order undefined.
- Run `python scripts/gci.py h1 f1 h2 f2 h3 f3 [--formal-order P] [--grid4 h4 f4] [--abs-tol TOL] [--json]` (or `--two-grid-diagnostic h1 f1 h2 f2 --json` for a strictly `DIAGNOSTIC` 2-grid span/ratio report without claiming `p` or GCI). The fitted three-grid asymptotic ratio reduces to `|f₁/f₂|`; supply an independently justified `--formal-order P` (record the justification in the run note) and/or `--grid4 h4 f4` (`r₄₃ ≥ 1.3`) and check order agreement.
- Require `PASS` (exit 0; `WARN`/`MARGINAL` exit 3, `INCONCLUSIVE` exits 1, `REJECT`/`FAIL` exit 2) for a GCI-based accuracy claim. If order is unresolved, report `grid_span_abs`, fixed-mesh sensitivity, and decision margin separately (see Check 4). Use `--abs-tol` in QoI units for temperature scales (K vs °C) and zero/near-zero QoIs where relative `%` is misleading or undefined.
- See `references/meshing-convergence.md` §5 for Richardson, safety factors, unequal ratios, and single-mesh estimators.

### Solver, connections & wide-ΔT thermal pitfalls

- **Parallelism & solvers:** `-np` = **physical** cores (DMP > SMP; >4 often needs HPC packs). Direct sparse in-core for ill-conditioned/nonlinear/modal (out-of-core ~10× slower); PCG for large well-conditioned 3D solids. Never loosen tolerance to force convergence.
- **Connections:** `RBE2` is rigid (**adds stiffness — common over-stiffening bug**); `RBE3` distributes load without added stiffness. Bolts: `Fi ≈ 0.7×proof`, `T = K·F·d` (`K ≈ 0.2`), VDI 2230, scatter ±3% (ultrasonic) to ±35% (dry torque), **CTE mismatch shifts preload across ΔT (hot or cryo)**, and finite-travel springs must stay below `F_flat`. Welds: hot-spot/structural stress (IIW), never raw toe peak.
- **Thermal & wide-ΔT traps:** (1) vacuum/pressed contact conductance `h_c(P,T)` has no gas path and drops sharply at low T — never assume perfect contact; (2) MAPDL `CONTA174 KEYOPT(1)=0` reused from statics is **thermally inert** → author thermal contacts fresh or set `KEYOPT(1)=2` (`references/ansys-thermal-contact-pitfalls.md`); (3) across wide ΔT integrate `∫α(T)dT` (with `TREF`) and `∫k(T)dT` + `I²R` Joule losses; (4) steep `cp(T)`/phase change needs enthalpy + `THOPT,FULL`; (5) Crank–Nicolson oscillates if `Δt` is too small on a coarse mesh → refine the mesh or use backward Euler (`references/thermal-and-coupling.md`).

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
| **Ansys thermal pitfalls** | `CONTA174 KEYOPT(1)=0` thermally inert; one-sided `FSUM`; silently-skipped batch non-convergence `[AUTHOR-VERIFIED]` | `references/ansys-thermal-contact-pitfalls.md` |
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
| **V&V, UQ & governance** | Verification before validation; `u_val²=u_num²+u_input²+u_D²` (`|E|≤u_val` = resolution floor); NASA CAS / Sandia PCMM; Triad `working_clearance_fem.v1` | `references/vv-uq.md`, `scripts/clearance_evidence.py` |
| **Software & cross-solver** | Tool selection, licensing, headless/MCP scope, STEP/`.bdf`/`.inp`/`.cdb`/CGNS/VTK interoperability | `references/software-landscape.md` |
| **Automation & live sessions** | CLI/API/MCP recipes; inspect→step→re-inspect loop; host isolation; PyMechanical/COMSOL/Abaqus/HPC notes | `references/platform-commands.md`, `references/driving-live-sessions.md`, `references/pymechanical-headless.md`, `references/comsol.md` |
| **Skill sourcing & evals** | Router claim sourcing map; tag coverage; structural + live A/B evals; manifest & solver/clearance extractors | `references/claims-validation.md`, `references/provenance-coverage.md`, `scripts/provenance_coverage.py`, `scripts/run_skill_evals.py`, `scripts/live_eval.py`, `scripts/units_check.py`, `scripts/extract_solver.py`, `scripts/clearance_evidence.py`, `scripts/run_manifest_template.json` |

## Failure triage (symptom → cause → decisive test → fix)

| Symptom | Likely cause | Decisive test | Fix |
|---|---|---|---|
| Transient thermal bodies stay at initial T | Isolated body or contact lacks TEMP DOF | Single-anchor transient; check `KEYOPT(1)` | Author thermal contacts fresh / `KEYOPT(1)=2`; LINK33 network |
| Steady thermal singular, no `.rth` | Disconnected component / no BC path | `CNCHECK,DETAIL` + union-find on deck | Connect component / re-anchor at measured T |
| Contact edits don't change result | Mesh not rebuilt (contacts are mesh) | Element count before/after | `ClearGeneratedData()` then `GenerateMesh()` |
| Peak stress rises with refinement | Singularity | Refine ×2–3 → no plateau | Read away / add fillet / sub-model / ASME linearize |
| CFD residuals low, answer wrong | Integrated quantities still drifting | Monitor drag / `ṁ` / imbalance | Run to integral plateau + imbalance < 1% |
| Balance fails or eigenmode unstable | Under/over-constraint, lost contact, `RF` definition, or solver numerics | Check `RF` definition, contacts, and repeat changing one solver setting | Fix BC/contact, verify `RF` body-force terms, scale load or switch solver |
| PyDPF empty result on valid `.rst` | `ansys-dpf-core` ↔ server mismatch | Check mesh non-empty | Match versions; `/FCOMP,RST,0` |
| Negative/zero pivot | RBM / lost contact / bad props | `CNCHECK`; check constraints | Constrain DOF; seat/stabilize contact; fix props |
| Contact chatter (flips every iter) | Penalty too stiff / no damping | Watch contact-status history | Lower `FKN`, add stabilization damping, tune pinball |
| Negative volume (explicit) | Severe element distortion | Inspect deformation at fail step | Add erosion, refine, cut mass-scaling, hourglass ctrl |
| GCI `p` far from formal order / `R∉(0,R_crit)` | Coarse/noisy grids, mixed CAD revs, or singularity | Check grid ratios, geometry SHA & solver tol | Refine systematically on same CAD (`r≥1.3`), tighten solver tol 10–100×; keep `DIAGNOSTIC` if still `REJECT` |
| Radiation won't converge | Enclosure row-sum ≠ 1 / large step | Check enclosure closure & ε | Close enclosure; over-relax; cut load step |
