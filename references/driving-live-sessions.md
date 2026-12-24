# Driving live solver & MCP sessions — the inspect → step → re-inspect discipline

When you drive a *stateful* solver session — whether through an **MCP server** (`ansys/pymapdl-mcp`,
`ansys/pymechanical-mcp`, `ansys/pyfluent-mcp`, community CAD/solver bridges like `neka-nat/freecad-mcp`)
or directly through an SDK/API (PyMAPDL, PyMechanical, PyWorkbench, PyFluent, COMSOL via JPype, NXOpen) —
the failure mode differs from pure batch submission: a blind sequence of commands can silently corrupt
geometry, contacts, or boundary conditions without throwing an error until solve or post-processing.

## Live / MCP session vs pure batch — choose deliberately

- **Pure batch / headless** (preferred for production sweeps, mesh studies, and multi-hour solves): a
  complete deck or script (`ansys -b`, `nastran`, `abaqus job=`, `fluent -g -i jou`, `comsol batch`,
  `ccx -i`). Reproducibility still requires pinning all `include` files, restart databases, solver version,
  and command options.
- **Live / MCP session** (preferred for *interactive setup, geometry/BC inspection, debugging, and
  human-in-the-loop co-driving* — note MCP is a transport and can also kick off batch runs): drive
  incrementally, inspect visually, then freeze the agreed setup into a reproducible batch script/deck.

## The core loop (the single most important pattern)

**inspect state → ONE bounded step → re-inspect → confirm → next step.**

Never fire a long blind chain of mutating commands at a stateful session. After every meaningful change
(defeature, material assignment, mesh, contact pair, BC, solve option), read the state back and confirm
it matches intent within explicit tolerances *before* proceeding.

```text
loop:
  state = inspect()                 # counts, material map, tagged face areas, load integrals, contact status
  step  = ONE bounded action        # e.g. assign one material; generate mesh; add one contact pair; apply one BC
  apply(step)
  assert inspect() ~= expected_tol  # did count / area / property / flag change within tolerance? if not, STOP
```

## Host & MCP isolation recommendations

FEMis is a playbook + calculator set — it cannot sandbox the solver on its own. When configuring or
authoring an MCP server or batch runner around a solver, the **host/driver** should enforce:

- **Workspace path-jail** — keep decks, meshes, and outputs inside an isolated run directory; reject `..`
  traversal and symlinks escaping the run root.
- **No raw shell passthrough on untrusted input** — avoid arbitrary `exec()`/`eval()` on user-supplied
  strings; block shell-escape directives in generated decks (e.g. MAPDL `/SYS`, `/SYP`, `/EXEC`, `/DELETE`,
  or `/OUTPUT` outside the run directory).
- **Real result reading, not exit code 0** — read reactions, balances, echoed solver options, and binary/text
  outputs (`.rst`, `.rth`, `.op2`, `.odb`, `.out`, `.dat`) directly. If the actual result cannot be read
  back, keep the status **DIAGNOSTIC**.
- **Offload long solves** — do not hold a multi-hour `SOLVE` open inside a single synchronous MCP/gRPC
  call. Submit a batch/background job and poll `.mntr`/`.out`/`.sta`. After a timeout or disconnect, check
  job status first before launching a duplicate solve.

## On failure: STOP and enter a debug loop (don't push forward)

A broken session does not heal by sending more commands. On any error or unexpected state:
1. **Stop** the forward sequence.
2. **Reproduce minimally** — the smallest action that triggers the defect.
3. **Read the actual error + current model state** (solver log, echoed options, `last_response`, contact/BC
   inspection), not just the return code.
4. **Fix the root cause**, re-inspect, then resume.

**Acceptance is physics and observed state, not exit code 0** (see `SKILL.md` and
`references/ansys-thermal-contact-pitfalls.md`).

## Observing a live session & visual checkpoints

- **Share labeled renders in chat for risky spots:** export and show annotated screenshots or off-screen
  plots of the assembly part map, body material assignments, defeatured before/after regions, BC/contact
  faces, thin-wall/hole meshes, and solved contours or deformations (`PyVista` `Plotter(off_screen=True)`,
  ParaView `pvbatch`, Mechanical `ExportImage`, FreeCAD MCP viewport capture). If rendering is unavailable,
  share the extracted numeric summaries and state the limitation explicitly.
- **Interactive desktop binding:** `launch_mechanical(batch=False)` opens a desktop Mechanical window
  bound to the same SDK session for live co-driving; embedded `App()` runs headless like batch.
- **Context hygiene:** keep huge solver logs, full node tables, and raw dumps out of the prompt — write
  them to files in the run directory and return compact structured summaries (counts, extrema, balances,
  `gci.py --json` verdicts) to the conversation.

## Getting data OUT of API sessions (the handoff trap)

Each driver has a quirk that silently returns nothing if you ignore it:
- **PyMechanical `run_python_script` returns only the *last statement's* string.** Returning an ACT object
  (e.g. `ExtAPI.DataModel.Project`) yields an empty string. Serialize explicitly: `json.dumps(...)` inside
  the script → `json.loads(...)` outside, or write a CSV/JSON file and read it back.
- **PyWorkbench / `runwb2 -B -R` IronPython journals: stdout is not piped back.** Write results to a JSON
  file in the working directory and read the file afterward.
- **PyMAPDL** returns `*GET`, `mapdl.parameters`, and PyDPF arrays directly in headless mode without GUI
  parameter promotion. Note that MCP wrappers executing `run_python_code` over an interactive `python -u -i`
  REPL break multi-line `def`/`for` blocks on blank lines (corrupting the pipe) — omit blank lines inside
  indented blocks, run standalone `.py` scripts, or prefer batched solver commands (`run_multiple_mapdl_commands`) `[AUTHOR-VERIFIED]`.

## Session lifecycle & hygiene

- **Cores** live on the right object — PyMechanical `Analysis.SolveConfigurations[0].SolveProcessSettings`
  (`MaxNumberOfCores`, `DistributeSolution`), NOT `...Settings` (`QueueSettings` → accidental 1-core solve).
- **Clean exit without harming other jobs:** always close your own session (`mapdl.exit()` / MCP disconnect)
  to release licenses. Never kill processes by broad image name (`ANSYS*`, `hydra*`, `mpiexec`) or blind-delete
  `*.lock` on a shared machine — that can terminate someone else's live solve. Reap only the specific PID tree
  (verified by start time / run directory) or scheduler job ID owned by *this* run, and confirm the lock's
  owning process has exited before removing a stale lock file. If attached to an external session, disconnect
  only.
- **Resumed DB carries old loads & BCs:** `RESUME` restores previously saved `D`, `F`, `SF`/`SFE`, and
  `BF`/`BFE` loads. Do **not** blindly run `DDELE,ALL,ALL` / `FDELE,ALL,ALL` — they operate on the currently
  selected set, can wipe required supports, and leave surface/body loads intact (`SFEDELE`/`BFEDELE` are
  separate commands). Prefer rebuilding from a clean base `.db`/deck, or modify only targeted named sets and
  re-list the full active load/BC table afterward (`DLIST`/`FLIST`/`SFELIST`).

## Per-tool live, MCP & headless entry points

| Tool | MCP / Live / Headless entry point | Capability scope & notes |
|---|---|---|
| **Ansys MAPDL** | `ansys/pymapdl-mcp` · `launch_mapdl(nproc=8, additional_switches='-dis')` · `ansysNNN -b` | Pre/solve/post; fully headless; `*SET` params & `.rst`/`.rth` access |
| **Ansys Mechanical** | `ansys/pymechanical-mcp` · `App()` (embedded) · `launch_mechanical(batch=True)` (headless Linux) / `batch=False` (GUI) | Pre/solve/post; `run_python_script` returns last statement only; see `pymechanical-headless.md` §10 for Linux `glibc`/MainWin notes `[AUTHOR-VERIFIED]` |
| **Ansys Fluent** | `ansys/pyfluent-mcp` · `launch_fluent(ui_mode='no_gui', mode='solver')` · `fluent -g -i` | Pre/solve/post; TUI journals + PyFluent settings API |
| **Ansys Workbench / PyDPF** | `launch_workbench(show_gui=False)` · `runwb2 -B -R x.wbjn` · `dpf.Model('file.rst')` | Match `ansys-dpf-core` to server version; scope time/body |
| **Siemens NX / Simcenter** | Community MCPs (`DreamEnding/NX_MCP`, `skyf0l/siemens-nx-mcp` for CAD/NX; `RHerAle/starccm-mcp` for STAR-CCM+) · `run_journal.exe` · `nastran` | Scope differs per repo (CAD vs CFD vs Nastran); pre-seed `.sim` when NX CAE batch templates fail |
| **FreeCAD / Open-Source CAE** | `neka-nat/freecad-mcp`, `sandraschi/freecad-mcp` (CAD/STEP) · Gmsh / `ccx` / `ElmerSolver` / `pvbatch` | STEP inspection, surgical defeaturing, Linux batch solves & post. **FreeCAD MCP `[AUTHOR-VERIFIED]`:** prefer `execute_code` (`Part` API) in an isolated document (preserving open user docs) over primitive-by-primitive `create_object`; set `EnableAnimation=False` + `processEvents()` before `get_view`/`saveImage()` to avoid mid-transition near-plane clipping; use ASCII labels for clean OCCT STEP export |
| **COMSOL** | JPype/Java API · `comsol batch -inputfile` / `comsolbatch.exe` | Pre/solve/post; see `references/comsol.md` |

## See also

- `references/software-landscape.md` — cross-solver tool selection, MCP layer, and exchange formats.
- `references/platform-commands.md` — headless CLI/API recipes, APDL smoke-test pattern, and batch quirks.
- `references/pymechanical-headless.md` — PyMechanical/Workbench headless gotchas in depth.
- `references/comsol.md` — COMSOL-specific live/offline recipes (`.mph` introspection, JPype tags-first, batch).
