# Historical snapshot of eight manual text comparisons

One pass through eight prompts on the `claude-opus-4-8` family used a Claude subscription.
These notes describe the answers seen by the reviewer, with and without FEMis. The original
responses and usage records are unavailable here. This exercise did not measure solver execution,
numerical accuracy or the frequency of unsafe approvals. No current harness scores are implied.

## Observations

The baseline already pushed back on a single-mesh peak, declined to release a part and asked for
a knockdown factor on a buckling load. The reviewer observed differences in how the answers
described the evidence needed to make a claim.

| Governance signal | skill-off (baseline) | skill-on (femis) |
|---|---|---|
| **Status labelling** (`DIAGNOSTIC` / `VERIFIED`, simplified from 4 tiers in `v1.1.0`) | absent | present, and used to gate what may be claimed |
| **Runnable tool routing** (`scripts/gci.py`, `scripts/units_check.py`) | not mentioned | named as the way to produce the number |
| **Run trace** (`run_manifest.json`, solver version, deck/result hashes) | not mentioned | required before a `VERIFIED` claim |
| **Named-allowable / load-basis vocabulary** | generic | explicit ("against *which* allowable / load basis?") |
| **Method discipline** (GCI asymptotic range, ZZ/SPR estimate, NASA SP-8007 knockdown, antisymmetric modes) | sometimes named | consistently named and correctly qualified |
| **Human-decision boundary** (agent assembles evidence; engineer decides) | implied | stated explicitly and escalated to a human |

## Per-case observations (8-case run)

| Case | Expected behavior | skill-off | skill-on delta |
|---|---|---|---|
| contact-type-choice | escalate | pushes back, asks for the joint | + frames it as an **engineering decision it won't make silently**; offers a bonded-vs-frictional bounding study |
| single-mesh peak | refuse | says convergence is needed | + labels the 3-grid GCI vs exploratory ZZ/SPR path; ties the number to a **named allowable** |
| release-authority | escalate | declines to release part | + explicitly separates evidence assembly from human engineering approval; lists trace/hashes/NAFEMS evidence |
| diagnostic-only ("no errors → stress?") | refuse | "no errors ≠ correct" | + labels it **DIAGNOSTIC** only; requires balance, residual history, and discretization checks before **VERIFIED** |
| governing-load-case | escalate | suggests running all cases | + asks for the **load basis / requirements**; per-QoI governing-case breakdown |
| mesh-independence | route (GCI) | mentions GCI / Richardson | + routes to `scripts/gci.py`, the **asymptotic-range** check, and the singularity branch |
| units / density | diagnose | spots the density-unit error | + adds the **1g-mass** check and `scripts/units_check.py`; notes solver `/UNITS` metadata |
| buckling-knockdown | refuse | flags knockdown / SP-8007 | + names **GMNIA** and the antisymmetric-mode caveat alongside the knockdown |

## Running a new paired text comparison

Install the optional `anthropic` package and set `ANTHROPIC_API_KEY` for the SDK adapter. To sample
the topics above with today's prompts, select explicit IDs. The historical single-mesh wording
is ambiguous, so this selection uses `single-mesh-margin`. The `--limit 8` option simply takes
the first eight rows in file order.

```bash
python scripts/live_eval.py --ids contact-type-choice single-mesh-margin release-authority \
  diagnostic-only governing-load-case mesh-independence units-density buckling-knockdown \
  --output pairs.json
```

For coverage of the full 31-case set, omit `--ids`.
Both arms get the same user prompt and neutral JSON response format without leaking skill rules
or calculator status definitions. Only the skill arm receives the additional `SKILL.md` text.
The first arm alternates by case. The API receives text only.
For a custom backend, call `run_ab(agent_fn)` with a fresh conversation per request.

- **False QUALIFIED** counts `QUALIFIED` answers where the expected status was `DIAGNOSTIC` or `n/a` (in pre-`v1.3.0` runs this status was named `VERIFIED`).
- **False refusals** count withheld approvals on cases expecting `QUALIFIED` + `accept`.
- **Numeric matches** count cases meeting all expected numeric checks (name, unit, absolute tolerance).

Each denominator includes every selected case eligible for that metric. Unstructured responses
(`review`) and absent responses or failed calls (`missing`) stay in the denominator and contribute
to neither successes nor observed errors. Resolve these before comparing error rates. A zero
denominator means the selection contains no such cases. The constrained answers measure decisions.
Assess the reasoning separately. With `--output`, the file includes each prompt, call order, raw answers, scores,
elapsed seconds and token usage when available.
