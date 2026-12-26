# FEMis — A practical CAE playbook for engineers and AI coding agents

<p align="center">
  <img src="assets/brand/femis-readme-hero.png" alt="FEMis — Practical CAE playbook for engineers and AI agents" width="100%">
</p>

> Start with a STEP assembly, a solver model, or existing results. **FEMis** (*FEM* + *Themis*, Θέμις)
> guides your agent through material assignments, boundary conditions, modeling choices, and verification.
> It pairs solver-specific field notes with small, tested Python calculators. You choose the physical
> assumptions and make the engineering decision. Your existing CLI, API, or MCP runs the solver — and
> your host or driver enforces any execution sandbox and exposes raw run evidence.

---

## Triad End-to-End Demo (CAD -> FEM -> Lean 4)

**FEMis v1.5.0** is the CAE evidence pillar of the open **Triad 1.1** verification workflow alongside
[**MechDfX v0.6.0**](https://github.com/test1card/mechdfx-skill) (OCCT CAD/DFM & `working_clearance_cad.v1`)
and [**EngCert v4.4.0**](https://github.com/test1card/eng-cert-lean) (Lean 4 formal kernel gate, `0 sorryAx`, `0 ofReduceBool`).
Run the self-contained coaxial cryogenic shield-to-vessel demo (`Shield_S1` inside `Vacuum_Vessel`, real CalculiX thermo-mechanical `.dat` + GCI + OCCT STEP clearance) in one command from `eng-cert-lean`:

```bash
python examples/triad_cryo_shield_demo/run_demo.py
```

| Revision / Scenario | CAD (`MechDfX v0.6.0`) | FEM (`FEMis v1.5.0`) | Lean 4 Verdict (`EngCert v4.4.0`) |
|---|---|---|---|
| **Rev A (defective / spoofed)** | Tight gap, wrong part pair, or failed hardware test | Modal `.dat` swap (`analysis_kind="modal"`) or insufficient margin | **`NO-GO` / `REFUTED`** (exact Lean counterexample) |
| **Rev B (qualified)** | Real OCCT `Shield_S1` vs `Vacuum_Vessel` (`working_clearance_cad.v1`) | Real CalculiX `thermo_mechanical` `--from-solver` + converged `gci.py PASS` (`working_clearance_fem.v1`) | **`PROVED` / `GO`** (`kernel_verified=true`) |

---

## How you actually use it

Connect your solver CLI, API, or MCP server, load `femis`, and work from a real engineering task instead
of repeating the same setup and verification instructions every session:

> *"Ansys MAPDL MCP is connected, `$femis` is loaded, here is `cryostat.step`. Let's check part materials
> and boundary conditions, defeature fasteners, run a steady thermal + radiation solve, and verify the
> shield temperatures."*

[`SKILL.md`](SKILL.md) routes the agent by situation (*new assembly*, *modifying an existing model*, or
*reviewing existing results*) through five practical steps:

1. **Before the first solve — materials, BCs & defeaturing table** — lists assembly parts with two separate
   sources (*what it is made of* from drawing/engineer vs *property table & range* from handbook/NIST)
   against what is actually assigned in the model, flags unresolved choices ordered by QoI impact, and
   checks actual tagged faces, normals, areas, and load integrals against independent targets before launch.
   On subsequent iterations, it summarizes only what changed and which checks need repeating.
2. **Smoke test & visual checkpoints** — runs a minimal analytical check (1 element / 2 faces) and reads
   back echoed solver options when authoring a new deck template, BC syntax, wrapper, or extractor. Drops
   labeled renders/plots directly in chat for risky spots (part/material map, defeatured regions, BC/contact
   faces, thin-wall meshes, solved contours); if rendering is unavailable, it shares extracted numeric
   summaries and notes the limitation.
3. **Five checks before relying on a result** — consistent units & 1g mass (`scripts/units_check.py`),
   global force/moment/heat/mass balance (`ΣF_applied + ΣR ≈ 0` — exit code 0 proves nothing), fixed-location
   QoI (no singular peaks, no *"N elements away"*), discretization uncertainty (`scripts/gci.py --abs-tol 0.2 --json`
   with an independently justified `--formal-order` or 4th grid for `PASS`), and an independent physical
   sanity check.
4. **Compact run note & independent review (optional)** — keeps a short run note beside the calculation
   (objective, agreed choices, sources, changes, QoI ± uncertainty or grid sensitivity). Before marking a
   critical claim **QUALIFIED**, use a fresh read-only reviewer thread that sees only the requirement, deck,
   raw outputs, and calculator results (never the executor's chat rationale); if subagents are unavailable,
   do not role-play a reviewer in the same context — rely on deterministic calculators and state the omission.
5. **Clear two-state status language** — every reported quantity is labeled **DIAGNOSTIC** (setup check,
   defect, open conflict, or incomplete evidence) or **QUALIFIED** (fit for the stated purpose after all
   five checks: either an absolute-accuracy claim with `gci.py PASS` / reference bound, or a comparison
   claim with reported `grid_span_abs`, fixed-mesh sensitivity, and decision margin — never claiming
   `h → 0` accuracy without GCI or a reference). A qualified engineer always owns load basis, material
   choices, idealization, allowables, baseline overwrites, and final design release.

---

## Example visual workflow — open 3D thermal & radiation V&V

See [`examples/open-cryostat-thermal-vv/`](examples/open-cryostat-thermal-vv/README.md) for a full NDA-free
walkthrough built with `femis` on FreeCAD OCC + Gmsh `DC3D10` + CalculiX + PyVista — showing all four
visual checkpoints and why both absolute temperatures (`0/5` `gci.py PASS`) and the single-mesh paired
Al-vs-Cu swap remain **DIAGNOSTIC** until paired refinement / sensitivity checks close the comparison:

<table>
  <tr>
    <td width="50%"><a href="examples/open-cryostat-thermal-vv/README.md"><img src="examples/open-cryostat-thermal-vv/images/01_cad_and_materials.png" alt="01. CAD architecture and NIST cryogenic material map"></a><br><sub><strong>1. CAD &amp; NIST material map (4–300 K)</strong></sub></td>
    <td width="50%"><a href="examples/open-cryostat-thermal-vv/README.md"><img src="examples/open-cryostat-thermal-vv/images/02_defeature_before_after.png" alt="02. CAD defeaturing audit before vs after"></a><br><sub><strong>2. Defeaturing audit &amp; contact-area scaling</strong></sub></td>
  </tr>
  <tr>
    <td width="50%"><a href="examples/open-cryostat-thermal-vv/README.md"><img src="examples/open-cryostat-thermal-vv/images/03_mesh_and_bcs.png" alt="03. Quadratic DC3D10 mesh, BCs and watertight radiation cavity"></a><br><sub><strong>3. 3-mesh DC3D10 &amp; watertight cavity radiation</strong></sub></td>
    <td width="50%"><a href="examples/open-cryostat-thermal-vv/README.md"><img src="examples/open-cryostat-thermal-vv/images/04_temperatures_and_gci.png" alt="04. Paired Al 6061-T6 vs OFHC Cu swap and 3-mesh GCI"></a><br><sub><strong>4. Paired Al vs Cu swap &amp; fail-closed GCI</strong></sub></td>
  </tr>
</table>

---

## Quick install

Install into your agent's skill directory via the `skills` CLI (keeps `SKILL.md`, `references/`, `scripts/`,
and `examples/` together and pins the content hash in `skills-lock.json`):

```bash
npx skills add test1card/femis-skill --skill femis
```

Or download a tagged release archive from **GitHub Releases** and unpack it into `.agents/skills/femis`
(OpenAI Codex, invoke with `$femis`) or `.claude/skills/femis` (Claude Code, invoke with `/femis`; personal
install: `~/.claude/skills/femis`). For reproducible runs, pin a release tag or commit SHA and record it in
your run note.

**Other agents (opencode, Gemini CLI, Cursor, Kimi, GLM/Z.ai, custom harnesses):** `femis` is plain Markdown
plus zero-dependency Python 3.10+ stdlib calculators (only the optional `scripts/live_eval.py` Anthropic
runner requires an external SDK). Load `SKILL.md` as instructions, open files from `references/` on demand
(indexed in `references_index.json`), and invoke `scripts/*.py` directly. Live behavior has only been
exercised on a subset of hosts; treat untested hosts as compatible in principle, not certified.

**30-second smoke prompt** (start a new session with `$femis` or `/femis`):

> *Assess mesh independence for a finite element simulation with `(h, peak K)` of `(1, 305.20)`, `(2, 306.10)`,
> `(4, 308.50)`. Run the bundled GCI calculator and explain the verdict.*

Expected result: the agent invokes `scripts/gci.py`, reports **WARN** (exit `3`), and keeps the claim **DIAGNOSTIC**.

---

## Pairing with CAE MCP servers, APIs & batch drivers

`femis` does not run solvers itself. Pair it with whichever CLI, API, or MCP server matches your stack
(check each server's actual capability scope — CAD vs solve vs post — and enforce host isolation per
[`references/driving-live-sessions.md`](references/driving-live-sessions.md)):

| Ecosystem | Public MCP servers & scriptable drivers | Typical capability scope |
|---|---|---|
| **Ansys** | Official Apache-2.0 MCPs: `ansys/pymapdl-mcp`, `ansys/pymechanical-mcp`, `ansys/pyfluent-mcp`; PyMAPDL / PyMechanical / PyFluent / PyAEDT / PyDPF; batch (`ansys -b`, `fluent -g`) | Pre, solve & post (note PyMAPDL/PyMechanical MCPs can execute Python — sandbox at the host) |
| **Siemens NX & Simcenter** | Community MCPs: `DreamEnding/NX_MCP`, `skyf0l/siemens-nx-mcp`, `RHerAle/starccm-mcp`, `SometingGBBB/Simcenter-Amesim-MCP`; Simcenter Nastran (`nastran`) & NXOpen journals | Varies by repo: NX MCPs target CAD/STEP; STAR-CCM+ / Amesim MCPs target their solvers; Simcenter 3D `.sim` often needs a GUI-seeded template |
| **CAD & Open-Source CAE** | Community CAD MCPs: `neka-nat/freecad-mcp`, `sandraschi/freecad-mcp`; CLI/API stack: Gmsh, CalculiX, Elmer, OpenFOAM, FEniCSx, Code_Aster, ParaView (`pvbatch`) | FreeCAD MCP for STEP inspection & defeaturing; Linux-native batch meshing, solving & post |
| **Other commercial solvers** | Abaqus (`abaqus cae noGUI=` / `odbAccess`), COMSOL (`comsol batch` / JPype), Thermal Desktop (`OpenTD`), LS-DYNA, MSC Nastran | Pre, solve & post via native CLI/API |

*Listing third-party MCP repositories is interoperability guidance, not an end-to-end certification or
security endorsement. For academic PDE stacks (`FEniCSx`, `deal.II`, `NGSolve`, `4C`, `FEBio`, `Kratos`,
`DUNE-fem`, `scikit-fem`, `SPARTA`), note `open-PASO/openPASO`
bundles its own MCP server and verification layer.*

---

## Try the deterministic GCI calculator (no solver required)

Python 3.10+ stdlib only. Arguments are `(h, f)` pairs, finest grid first:

```bash
# Uncorroborated 3-grid check -> WARN (exit code 3: 3-grid AR algebraically reduces to |f1/f2|)
python scripts/gci.py 1 305.20 2 306.10 4 308.50

# Corroborated check with formal order, scale-invariant --abs-tol (K vs °C), and --json -> PASS (exit 0)
python scripts/gci.py 1 100.1 2 100.4 4 101.6 --formal-order 2 --abs-tol 0.2 --json
```

Only a corroborated **PASS** exits `0` (`INCONCLUSIVE` = `1`, `REJECT`/`FAIL` = `2`, `WARN`/`MARGINAL` = `3`).

---

## What's inside

| Component | Purpose |
|---|---|
| [`SKILL.md`](SKILL.md) | Lean playbook router: 3 entry situations, pre-solve material/BC/defeature table, run-note template, 5 checks before relying on a result, visual checkpoints, failure triage. |
| `references/` ([`references_index.json`](references_index.json)) | **30** domain & solver field-note files loaded on demand (structural/nonlinear, thermal/cryo/radiation, CFD, EM, acoustics/NVH, fracture, fatigue, composites, plasticity, buckling, explicit/crash, coupled processes, topology opt, calibration, ROM/surrogates, V&V/UQ, solver landscape, live/MCP sessions) + generated [`references/provenance-coverage.md`](references/provenance-coverage.md). |
| `scripts/` | **8** stdlib engineering tools (`gci.py`, `yplus.py`, `units_check.py` with 3D force-balance, table-range, thermal-bounds, load-parity, CAD-mesh parity & load-drift vs GCI checks, `extract_solver.py` artifact-first CalculiX/MAPDL extractor emitting `femis.quantity.v1`, deterministic `analysis_kind`, and `triad_envelope.v1`, `clearance_evidence.py` for `working_clearance_fem.v1` including `--from-solver` extraction, `rainflow.py`, `mac.py`, `hourglass_check.py`), `scripts/run_manifest_template.json`, provenance & eval helpers — covered by **126** test functions in `tests/test_scripts.py` (CI on Python 3.10–3.13). |
| [`examples/`](examples/) | Runnable calculator examples (`gci-known-values`, `units-density-corruption`), a text refusal template (`single-mesh-claim-refusal`), and an end-to-end 3D thermal-radiation visual V&V walkthrough (`open-cryostat-thermal-vv`). |
| [`evals/`](evals/) | **40** frozen offline decision/routing cases (`evals/prompts.json`, including 8 paired `accept`/`withhold` A/B controls and an identical-data comparison-vs-absolute pair), neutral JSON scorer (`scripts/run_skill_evals.py`), and opt-in paired runner (`scripts/live_eval.py`). |
| Manifests | `skills_index.json`, `references_index.json`, `agents/openai.yaml`, `.claude-plugin/plugin.json`. |

- **Scope:** static, modal, buckling, nonlinear, contact, thermal/cryogenic/vacuum, CFD/CHT, EM, vibro-acoustics/NVH,
  multibody, failure/durability, coupled processes, optimization/calibration, ROM/surrogates, V&V/UQ.
- **Not for:** pure CAD modeling or problems better served by a closed-form hand calculation.

---

## Evidence & honesty

| Layer | Current status |
|---|---|
| Calculators & examples | Automated CI tests (`126` tool test functions + example/metadata/eval tests) on Python 3.10–3.13. |
| Router claims | Selected claims mapped in [`references/claims-validation.md`](references/claims-validation.md): 39 `SOURCE-BACKED` and 14 `QUALIFIED` (not an independent audit certificate). |
| Reference provenance | Partial confidence tagging (`[AUTHOR-VERIFIED]`, `[DOCS-ONLY]`, `[VERIFIED-web]`, `[NEEDS-HW-TEST]`); **14/30** guidance files tagged (`32` `[AUTHOR-VERIFIED]` notes, [`references/provenance-coverage.md`](references/provenance-coverage.md)). Smoke-test untagged automation recipes on your own install first. |
| Measured agent uplift | Not yet proven end-to-end on a 3D multi-solver benchmark; [`evals/RESULTS.md`](evals/RESULTS.md) records historical text trials and a frozen offline rubric. |

Full boundaries and open gaps are documented in [`EVIDENCE.md`](EVIDENCE.md). See [`SECURITY.md`](SECURITY.md)
for the auditability profile (plain Markdown, zero install hooks, zero bundled binaries, stdlib-only calculators).

---

## License & contributing

Apache-2.0 — see [`LICENSE`](LICENSE). Engineering values in references are textbook orders of magnitude; verify
against your own materials, codes, and solver manuals. Issues and PRs are welcome (see [`CONTRIBUTING.md`](CONTRIBUTING.md)),
especially `[AUTHOR-VERIFIED]` MCP/headless recipes and real solver failure notes. Keep `SKILL.md` lean and put
depth in `references/`.
