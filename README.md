# FEMis — an Agent Skill for FEM/CAE (structural · thermal · CFD · EM · multiphysics, across many solvers)

<p align="center">
  <img src="assets/brand/femis-readme-hero.png" alt="FEMis — FEM claim governance" width="100%">
</p>

> **FEMis** is the verification and claim-governance layer for agentic FEM/CAE. Pair it with a solver
> MCP server or scriptable executor (**Ansys MAPDL/Mechanical/Fluent MCP**, **Siemens NX/Simcenter MCP**,
> **FreeCAD MCP**, **openPASO**, PyAnsys, Abaqus, OpenFOAM, CalculiX, COMSOL) — hand your agent a STEP
> model or deck, align BCs and defeaturing before meshing, inspect renders in chat, and verify balances
> and discretization uncertainty before any number is called **VERIFIED**. A separate executor runs the
> solver; a qualified engineer owns design release.

## Try it in a minute

From the repository root, use Python 3.10+ and the standard library. The six arguments are three
pairs of grid spacing and temperature in kelvin, finest grid first.

```bash
python scripts/gci.py 1 305.20 2 306.10 4 308.50
```

Expect **WARN** (fail-closed exit code **3**), observed order **1.415**, Richardson extrapolation
**304.66 K**, and fine-grid GCI **±0.675 K** (**0.221%**). The three points fit a convergence curve,
but 3-grid AR is algebraically degenerate (`|f₁/f₂|`). Supply an independently justified `--formal-order P`
or a well-spaced `--grid4 h4 f4` (`r₄₃ ≥ 1.3`) to corroborate the order; use `--abs-tol TOL` in QoI
units for temperature scales (K vs °C) or near-zero QoIs, and `--json` for tool/MCP integration:

```bash
python scripts/gci.py 1 100.1 2 100.4 4 101.6 --formal-order 2 --abs-tol 0.2 --json
```

Only a corroborated **PASS** exits **0** (`WARN`/`MARGINAL` exit **3**, `INCONCLUSIVE` exits **1**,
`REJECT`/`FAIL` exit **2**). [Install the skill](#install) to use the workflow with an agent.

**The name.** *FEMis* = **FEM** (finite-element method) + **Themis** (Greek Θέμις), the goddess of justice who holds
the scales. Fitting for a skill that weighs the numerical evidence before any engineering claim is called **VERIFIED**.

<!-- Machine-readable skill metadata for AI agents and search engines. Canonical manifest: skills_index.json -->
```yaml
name: femis
kind: Agent Skill — CAE/FEM governance & V&V layer (text-portable)
installation_paths: [.agents/skills/femis, .claude/skills/femis]
portable_to: [opencode, Gemini CLI, GLM/Z.ai, Kimi, any LLM agent that loads instructions]
entrypoint: SKILL.md
purpose: Turn an AI coding agent into a disciplined FEM/CAE analyst that governs engineering claims.
when_to_use:
  - finite-element (FEM / FEA) and CAE analysis; element / solver / unit selection
  - mesh-independence / Grid Convergence Index (GCI); verification & validation (V&V) and UQ
  - headless / batch solving; parsing .rst / .rth / .op2 / .f06 results
  - reviewing boundary conditions, defeaturing, visual contours, and engineering claims before sign-off
not_for: [driving solvers (pair with an executor), pure CAD modeling, closed-form hand calcs]
pair_with: [ansys/pymapdl-mcp, ansys/pymechanical-mcp, ansys/pyfluent-mcp, Siemens NX/Simcenter MCP, FreeCAD MCP, openPASO, PyAnsys, Abaqus, OpenFOAM, CalculiX, Elmer, Nastran, COMSOL]
physics: [structural, thermal, CFD, electromagnetics, vibro-acoustics/NVH, multibody, multiphysics, fracture, fatigue, composites, buckling, explicit-dynamics]
manifests: [skills_index.json, references_index.json, agents/openai.yaml]
license: Apache-2.0
repo: https://github.com/test1card/femis-skill
```

[EVIDENCE.md](EVIDENCE.md) describes the checks that run in CI and the current evidence boundaries.
The [examples](examples/) cover GCI arithmetic, density unit corruption, and a single-mesh stress refusal.

It covers **structural / mechanical, thermal, CFD/fluids, electromagnetics, vibro-acoustics/NVH, multibody,
coupled multiphysics, and the failure & durability disciplines** (fracture, fatigue, composites, buckling,
crash/explicit dynamics). The methodology is **solver-agnostic**; worked depth is in Ansys (Mechanical/MAPDL, Fluent,
CFX), Siemens Simcenter (3D, Nastran, STAR-CCM+, TMG) and Ansys Thermal Desktop (SINDA/FLUINT), with breadth +
a cross-solver map for **Abaqus, LS-DYNA, MSC Nastran, COMSOL, OpenFOAM, SU2, CalculiX, Code_Aster** and more.
It also includes the **optimization / calibration / model-updating** layer (optiSLang, DesignXplorer,
PyMAPDL+SciPy, HEEDS/SHERPA, Simcenter & TMG Correlation, Nastran SOL 200) incl. **transient T(t) curve
calibration**, a **V&V/UQ** layer (ASME V&V 10/20/40, NAFEMS), **human checkpoints & visual review**
(labeled renders/plots in chat plus explicit engineering ownership), and a **fail-closed executor contract**.

## Why it exists

A solver can converge with the heat sink on the wrong side. FEMis asks the agent to compare the
requirement and model before launch, stop on a conflict and ask about missing physical assumptions.
After a solve, the agent checks the same quantity and location across meshes, units, balance,
convergence, physical assumptions and the trace. An incomplete result stays **DIAGNOSTIC**.
**VERIFIED** applies only to the stated quantity and purpose.

The [five rules and executor contract](SKILL.md) describe what the agent should check.
The [paired text evaluation](evals/RESULTS.md) tests decisions on supplied evidence.
Agent compliance depends on the host, model and available tools.

## What's inside

```
SKILL.md                 # lean router: DIAGNOSTIC/VERIFIED model, BC intake, 5 hard rules, read-only review, visual checkpoints, fail-closed MCP contract, triage
EVIDENCE.md              # what is verified, sourced, and not yet proven
CHANGELOG.md             # release notes
SECURITY.md              # private reporting guidance for unsafe automation/security issues
CODE_OF_CONDUCT.md       # community conduct expectations
README_ASSETS.md         # brand asset inventory and GitHub social-preview guidance
assets/brand/            # README hero, logo, mark, and social-preview PNG assets
references/
  # — sourcing & coverage —
  claims-validation.md            # sourcing map for router claims (claim -> source -> source-backed/qualified verdict)
  provenance-coverage.md          # generated coverage table for confidence tags across references/*.md
  # — core workflow —
  meshing-convergence.md          # element tech, quality metrics, mesh independence (GCI/ZZ-SPR), p-/hp-refinement, DWR, singularities
  material-modeling.md            # constitutive models (plasticity/creep/hyperelastic/composite/damage), data sources, calibration
  solver-numerics.md              # equation/eigen solvers, nonlinear, time integration (implicit/explicit), parallelism, diagnostics
  mechanical-connections.md       # contact types/formulations, mortar/Nitsche, RBE2 vs RBE3, bolts (VDI 2230)/welds (hot-spot)/joints
  thermal-contact-resistance.md   # TCR/TCC physics, value tables, cryo, correlations
  thermal-and-coupling.md         # transient thermal, radiation, phase change, spacecraft/vacuum, ECSS correlation, coupling
  dynamics-nvh-acoustics.md       # modal/harmonic/random/shock, NVH, vibro-acoustics, rotordynamics, flutter
  cfd.md                          # turbulence (+UQ), y+/near-wall, CFD meshing, discretization, multiphase, compressible, CHT/FSI
  # — failure & durability disciplines —
  fracture-mechanics.md           # LEFM/EPFM, K/J extraction, crack-tip mesh, contour-integral vs VCCT/XFEM/CZM/SMART, FCG
  fatigue-durability.md           # S-N / ε-N, notch & mean-stress, rainflow/Miner, multiaxial critical-plane, spectral, TMF, FKM
  composites-analysis.md          # progressive damage (Hashin/Puck/LaRC), crack-band regularization, delamination, sandwich, draping
  plasticity-inelastic-assessment.md # shakedown/ratcheting/Bree, limit-load, ASME VIII-2 elastic-plastic, stress linearization, springback
  buckling-stability.md           # LBA vs GNA-GNIA vs GMNIA, knockdown factors, imperfection seeding, post-buckling, stiffened panels
  explicit-dynamics-impact.md     # when explicit, contact for explicit, erosion, hourglass, mass-scaling, Lagrangian/SPH/ALE/CEL, blast/drop/ballistic
  # — additional physics —
  electromagnetics.md             # CEM by frequency regime, FEM-vs-MoM/FDTD, edge elements, ports/radiation BCs, machines/antenna/RF
  acoustics-fem.md                # duct acoustics, mufflers, absorption, infinite elements vs PML, acoustics-FEM mistakes
  coupled-process-simulation.md   # battery/fuel-cell, additive manufacturing, welding, curing, molding, casting/forming process coupling
  ml-surrogates-and-rom.md        # data-driven ROM (POD/DMD/operator-inference), GP/PCE/neural-operator/PINN surrogates, digital twins
  # — overview, optimization, V&V —
  specialized-analyses.md         # overview/router to failure disciplines + submodeling, hyperelastic, cyclic symmetry, creep, DOE/topology
  advanced-methods.md             # substructuring/CMS/ROM, multibody, optimization/topology, loads & BC catalog
  optimization-calibration.md     # optimizer/calibration tool map (PyAEDT/OSS too); transient-T(t) calibration; objective gate
  topology-optimization.md        # SIMP/RAMP density methods, filtering & min-length-scale, manufacturing/AM constraints, level-set/lattice
  vv-uq.md                        # V&V/UQ, credibility scales, ASME V&V 10/20/40, ECSS, SPDM, Bayesian calibration, NAFEMS, governance
  software-landscape.md           # popular CAE tools (+Physics-AI): use/license/headless/formats + which-tool-for-which-job
  # — automation & platform —
  platform-commands.md            # MAPDL / Mechanical / Nastran / NX-Open / OpenTD / Abaqus / HPC cheat-sheet
  pymechanical-headless.md        # PyMechanical/Workbench headless gotchas
  ansys-thermal-contact-pitfalls.md # headless fix for thermally-inert structural contacts (CONTA174 KEYOPT(1))
  driving-live-sessions.md        # driving live solver sessions: inspect→step→re-inspect, debug-on-failure
  comsol.md                       # COMSOL automation: JPype/Java API, .mph offline introspection, batch
scripts/
  gci.py                          # Grid Convergence Index (mesh/time-step independence) calculator
  yplus.py                        # y+ first-cell-height estimator for wall-bounded CFD meshing
  units_check.py                  # consistent-units + 1g mass sanity check (catches wrong-system density)
  rainflow.py                     # ASTM E1049 rainflow cycle counting + Palmgren-Miner damage
  mac.py                          # Modal Assurance Criterion + COMAC (auto/cross-MAC, complex modes, mode pairing)
  hourglass_check.py              # explicit-dynamics energy-quality gate (hourglass % / energy balance / KE-IE)
  provenance_coverage.py          # generate/check references/provenance-coverage.md
  run_skill_evals.py              # validate cases and score structured decisions and quantities
  live_eval.py                    # optional paired text trials with raw responses, usage and timings
  run_manifest_template.json      # per-solve traceability manifest (NAFEMS R0033)
examples/
  gci-known-values/               # runnable GCI example with checked numeric output
  units-density-corruption/       # runnable density/unit-system warning example
  single-mesh-claim-refusal/      # governance example for refusing a single-mesh peak claim
evals/
  prompts.json                    # 23 offline decision/routing cases (frozen sanity rubric)
  RESULTS.md                      # historical observations and instructions for paired text trials
skills_index.json                 # master machine-readable manifest (router, references, scripts, evals)
references_index.json             # machine-readable index of references/ (file → title)
tests/
  test_examples.py                # keeps examples runnable and expected outputs synchronized
  test_scripts.py                 # 77 calculator test functions across the 6 helper scripts (known-good values + error paths)
  test_live_eval.py               # offline paired-runner tests with a simulated agent
  test_eval_scoring.py            # scorer regression tests, including numeric ground-truth matching
  test_provenance_coverage.py     # keeps provenance coverage table generated from references/*.md
  test_skill_metadata.py          # validates SKILL.md YAML frontmatter and required discovery metadata
.github/workflows/
  ci.yml                          # CI: pytest + script self-tests + eval-set validation + source-hygiene gate (placeholders/caches/links/banned-domains/TOCs), Python 3.10-3.13
```

The agent loads individual references as needed. CI runs pytest on Python 3.10–3.13.
Live model comparisons are opt-in.

## Pairing With CAE MCP Servers & Executors

`femis` is designed to sit at the top of a modern agentic CAE stack as the **governance layer** — the
MCP server or CLI driver executes the model; `femis` governs setup alignment, balances, mesh convergence,
and what may be claimed.

| Ecosystem | MCP servers & scriptable executors | Notes |
|---|---|---|
| **Ansys** | [`ansys/pymapdl-mcp`](https://github.com/ansys/pymapdl-mcp), [`ansys/pymechanical-mcp`](https://github.com/ansys/pymechanical-mcp), [`ansys/pyfluent-mcp`](https://github.com/ansys/pyfluent-mcp), PyMAPDL / PyMechanical / PyFluent / PyAEDT / PyDPF | Official Apache-2.0 PyAnsys MCP servers + headless batch (`ansys -b`, `fluent -g`) |
| **Siemens NX & Simcenter** | [`DreamEnding/NX_MCP`](https://github.com/DreamEnding/NX_MCP), [`skyf0l/siemens-nx-mcp`](https://github.com/skyf0l/siemens-nx-mcp), [`mingfeng6684/nxopen-mcp`](https://github.com/mingfeng6684/nxopen-mcp), [`RHerAle/starccm-mcp`](https://github.com/RHerAle/starccm-mcp), [`SometingGBBB/Simcenter-Amesim-MCP`](https://github.com/SometingGBBB/Simcenter-Amesim-MCP), Simcenter Nastran / NXOpen batch | Community MCP bridges + standalone Nastran (`nastran`) and NX journals |
| **CAD & Open-Source CAE** | [`neka-nat/freecad-mcp`](https://github.com/neka-nat/freecad-mcp), [`sandraschi/freecad-mcp`](https://github.com/sandraschi/freecad-mcp), [`open-PASO/openPASO`](https://github.com/open-PASO/openPASO) *(formerly OASiS)*, Gmsh, CalculiX, Elmer, OpenFOAM, FEniCSx, Code_Aster, ParaView | Open CAD/mesh/solver MCPs and Linux-native batch pipelines |
| **Other commercial solvers** | Abaqus (`abaqus cae noGUI=` / `odbAccess`), COMSOL (`comsol batch` / JPype), Thermal Desktop (`OpenTD`), LS-DYNA, MSC Nastran | Scriptable CLI/API executors paired with the fail-closed contract in `SKILL.md` |

*Listing an external MCP server is interoperability guidance, not a security or accuracy endorsement of
third-party code; enforce the fail-closed boundary in `SKILL.md`.*

## Recommended Agentic CAE Workflow

A typical live session ("here is the STEP assembly, Ansys/Simcenter/FreeCAD MCP is connected, `femis`
is loaded — let's discuss BCs and run") follows this sequence:

1. **Intake / BC & assumption table** — align the requirement with the actual geometry/deck before
   meshing or launch: define the objective, QoI, materials, constraints, load cases, acceptance tolerance,
   and open physical assumptions ordered by QoI impact (including defeaturing when simplifying geometry
   changes load/heat paths, contact area, or radiation sight lines). Verify actual tagged faces, areas,
   and load integrals against independent targets before launch.
   *Human-owned decisions:* load basis, allowables, design code, idealization, baseline overwrites, and final design acceptance.

2. **Governance / status discipline** — classify every run as **DIAGNOSTIC** (setup/debug check; never
   quoted as an engineering result) or **VERIFIED** (all 5 hard engineering rules satisfied).

3. **Geometry, meshing & visual checkpoints** — drive geometry and meshing via MCP or API (FreeCAD MCP,
   Gmsh, PyPrimeMesh, PyMechanical, NXOpen), verify headless support for the installed solver version and
   license, and drop labeled renders/plots into chat for risky spots (BC/contact faces, thin walls, holes,
   solved contours). When authoring a new deck template or changing BC/load syntax, API wrappers, or
   extractors, run a minimal analytical smoke test and read back the solver's echoed options first.

4. **Fail-closed solver execution** — run through an MCP server or batch executor with zero
   `exec()`/`eval()`, strict workspace path-jail, APDL `/SYS` denylist, and real binary/output result
   parsing (`.rth`, `.rst`, `.op2`, `.odb`, `.out`).

5. **Verification** — check applicable balances, residuals, units, singularities, and discretization.
   For a final mesh study, use at least three systematically refined grids (`r ≥ 1.3`) and corroborate the
   order with an independently justified formal order or a fourth grid (`scripts/gci.py --abs-tol --json`).

6. **Post-processing, trace & independent review** — record the requirement↔deck mapping, solver version,
   command or model ID, status, and each QoI with its uncertainty band, units, and tolerance (automated
   batch/MCP runners can also record SHA-256 digests in `run_manifest.json`). Keep full logs out of the
   prompt. For critical or non-trivial claims, run a fresh read-only reviewer with an information barrier
   (seeing only the requirement, deck, raw results, and deterministic gate outputs) before promoting to
   **VERIFIED**.

7. **V&V / human decision** — state validation evidence, uncertainty, applicability limits, and the weakest
   credibility factor; a qualified engineer owns final design acceptance.

## Install

Choose **one** project directory below. Copy this checkout there, keeping `SKILL.md`,
`scripts/`, `references/` and `examples/` together. For a published revision, run the
corresponding clone command from your project root.

| Host | Project directory | Explicit invocation |
|---|---|---|
| Codex | `.agents/skills/femis/` | `$femis` |
| Claude Code | `.claude/skills/femis/` | `/femis` |

```bash
# Codex
git clone https://github.com/test1card/femis-skill .agents/skills/femis
# Claude Code
git clone https://github.com/test1card/femis-skill .claude/skills/femis
```

For reproducibility, run `git -C <skill-dir> checkout <tag-or-sha>` and record
`git -C <skill-dir> rev-parse HEAD`. A personal Claude Code install uses
`~/.claude/skills/femis/` or `%USERPROFILE%\.claude\skills\femis\` on Windows.

Start a new session in that project. Prefix this request with the invocation for your host.

> Assess mesh independence for a finite element simulation with (h, peak K) of (1, 305.20),
> (2, 306.10), (4, 308.50). Run the bundled GCI calculator and explain the verdict.

Check that the agent reads the intended `SKILL.md` and runs the adjacent calculator.
Expect **WARN** and a **DIAGNOSTIC** result for final use. Automatic discovery can vary by host.

## Using with other agents

FEMis is text-portable to any agent that can read instructions and (optionally) run Python, but live behavior has
only been exercised on a small set of hosts. Treat untested hosts as compatible in principle, not certified:

- **`SKILL.md`** is the router / system prompt — plain Markdown. Prepend it to the system prompt or context of
  **OpenAI Codex, opencode, Gemini CLI, GLM / Z.ai, Kimi, Cursor, Continue,** etc.
- **`references/`** load on demand — have the agent open the file `SKILL.md` names for a topic; `references_index.json`
  lists every file + title for programmatic lookup.
- **`scripts/`** are dependency-free **Python 3.10+ stdlib** calculators (GCI, y+, units, rainflow, MAC/COMAC,
  hourglass) — call them from any tool, no SDK required.
- **`agents/openai.yaml`** mirrors the `SKILL.md` frontmatter for OpenAI Codex-style hosts; **`skills_index.json`**
  is the canonical machine-readable manifest for discovery.

The Claude Code plugin packaging (`.claude-plugin/plugin.json`, `/plugin` install) is just one convenience
wrapper — not a requirement.

## Scope

**Use for:** static / modal / buckling / nonlinear structural; steady & transient thermal & radiation; **CFD**
(RANS/LES, conjugate heat transfer); **vibro-acoustics / NVH**; **electromagnetics** (machines, antenna/RF);
**multibody**; coupled multiphysics (thermo-mechanical, FSI) and **coupled process simulation** (AM, welding,
curing, battery/fuel-cell); **failure & durability** (fracture, fatigue, composites, crash/explicit-dynamics);
contact & thermal contact resistance; bolted/welded/rigid connections; meshing & GCI; substructuring / ROM and
**ML-surrogates / data-driven ROM / digital twins**; headless/batch solving and result parsing; optimization,
calibration / inverse parameter ID & model updating; V&V/UQ; cryogenic / vacuum / spacecraft thermal.

**Not for:** pure CAD modeling, or problems better served by a closed-form hand calc.

## Provenance & honesty

Some headless/automation recipes are tagged by confidence: `[AUTHOR-VERIFIED]` (run on a real model), `[DOCS-ONLY]`
(from documentation, not executed here), `[VERIFIED-web]` / `[NEEDS-HW-TEST]` (vendor-documented; reproduce on
your licensed install before relying on it in a VERIFIED run). Coverage is not yet uniform across the
reference set; see `references/provenance-coverage.md`. Treat any non-`[AUTHOR-VERIFIED]` or untagged automation
recipe as a hypothesis and run a DIAGNOSTIC reproducer first.

The short version is:

| Layer | Current evidence |
|---|---|
| Helper scripts and small examples | Author-tested in CI with known values and error paths. |
| Router claims | Source-backed in `references/claims-validation.md`; not an independent audit certificate. |
| Reference corpus | Cited guidance with partial provenance tags; 7/30 guidance files currently tagged. |
| Agent behavior | Historical Claude text comparison and a frozen offline decision rubric. |
| Executor pairing | Documented contract and CLI gates (`--json`, fail-closed exit codes); full complex end-to-end solver trap suite not yet shipped. |

For the full boundary, see [`EVIDENCE.md`](EVIDENCE.md).

## License

Apache-2.0 — see [LICENSE](LICENSE). Engineering values quoted are textbook orders-of-magnitude; verify against
your own materials and standards.

## Contributing

Issues and PRs welcome — especially additional `[AUTHOR-VERIFIED]` headless recipes and platform gotchas. Keep
`SKILL.md` a lean router; put depth in `references/`. Follow the skill-authoring conventions in
Anthropic's [Agent Skills best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices).
