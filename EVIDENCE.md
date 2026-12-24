# Evidence and limits

FEMis guides an agent reviewing a calculation. The evidence below covers specific scripts,
packaging checks, and an offline decision rubric. A qualified engineer owns design release.

## Offline checks

With Python 3.10+, pytest and PyYAML, run these commands from the repository root.

```bash
python -m pytest tests/ -q
python scripts/run_skill_evals.py
python scripts/provenance_coverage.py --check
```

| Area | What the tests check | Limit |
|---|---|---|
| Calculators | Known values, edge cases (`--abs-tol`, K/°C scale invariance, zero/tied inputs, `--json`, fail-closed exit codes, 3D force balance, property-table range bounds, steady thermal bounds, applied-load parity & grid invariance, CAD-to-mesh revision parity) for GCI, y+, units, rainflow, MAC/COMAC and hourglass energy. | GCI PASS covers discretization checks only. |
| Examples | Calculator outputs (`gci-known-values`, `units-density-corruption`), a single-mesh refusal template, and a 3D coupled thermal-radiation walkthrough (`open-cryostat-thermal-vv`) whose 5 three-grid QoIs are reproduced via `gci.py`. | CI checks calculator reproduction and assets, not re-running the 3D solver. |
| Skill packaging | YAML frontmatter, manifests, internal file paths and indexes. | Discovery and use depend on the host. |
| Evaluation | Case consistency, leak-free neutral prompt formatting, structured JSON decisions (including paired `accept`/`withhold` controls), numeric fields, units and tolerances. | CI uses a simulated agent; text-only trials cannot establish real tool-using solver accuracy. |
| Provenance | The generated [coverage table](references/provenance-coverage.md) matches the references. | Fourteen of 30 guidance files carry provenance tags (`32` `[AUTHOR-VERIFIED]` entries). |

The [claims map](references/claims-validation.md) links selected router claims to standards,
textbooks and vendor sources. Its qualifications matter. Recheck the underlying guidance for
the solver version, material, geometry and consequence level of the actual job.

## Agent behavior and open gaps

[Eight historical text comparisons](evals/RESULTS.md) describe the reviewer's observations
on one Claude-family model. The raw replies are unavailable. These observations cannot establish
a reduction in engineering errors.

The current [case set](evals/prompts.json) (40 cases, including 8 paired `accept`/`withhold` A/B
controls — spanning comparison-vs-absolute claims, active-load cardinality, steady thermal
bounds, CAD-revision parity, pressure-annulus load parity, and GCI noise-floor refusal) is frozen as a lightweight
offline sanity rubric: neutral JSON actions (`accept`, `withhold`, `ask`, `advise`), status
(`QUALIFIED`, `DIAGNOSTIC`, `n/a`), and named numeric checks with units and absolute tolerances.
Prompt templates avoid leaking skill rules or calculator status definitions into the baseline arm.

What is **not** yet proven in this repository:
- End-to-end uplift of `SKILL.md` prose over a strong frontier model with the same solver tools and
  deterministic scripts on realistic 3D CAD/solver trap suites.
- Independent live verification across multiple solver MCP hosts (Ansys, CalculiX, OpenFOAM, Abaqus).

Measuring real uplift requires tool-using solver traps with hidden setup/post-processing defects,
clean controls (~35–40% to detect over-rejection), and a three-arm comparison (`baseline harness`
vs `deterministic scripts + short reminder` vs `full FEMis`).
