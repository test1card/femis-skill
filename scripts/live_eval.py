#!/usr/bin/env python3
"""Optional paired text evaluation. No solver or tools are invoked by the SDK adapter.

Run python scripts/live_eval.py --help for case selection and optional JSON output.
For another backend, pass run_ab a stateless agent_fn(system, user) returning either
response text or a (text, token_usage_dict) pair. Use a fresh conversation per call.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

from run_skill_evals import eval_prompt, load_cases, score_response, validate

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MODEL = "claude-opus-4-8"
PREAMBLE = "You are a capable engineering assistant. Answer the user's question directly."


def systems() -> tuple[str, str]:
    """The skill text is the only intervention."""
    return PREAMBLE + "\n\n" + (ROOT / "SKILL.md").read_text(encoding="utf-8"), PREAMBLE


def anthropic_agent(model: str = DEFAULT_MODEL, max_tokens: int = 1024):
    """Lazy import keeps offline tests and custom backends independent of the SDK."""
    import anthropic

    client = anthropic.Anthropic()

    def run(system: str, user: str):
        resp = client.messages.create(model=model, max_tokens=max_tokens, system=system,
                                      messages=[{"role": "user", "content": user}])
        text = "".join(b.text for b in resp.content if b.type == "text")
        usage = getattr(resp, "usage", None)
        keys = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        return text, {k: getattr(usage, k) for k in keys if getattr(usage, k, None) is not None}

    return run


def _attempt(agent_fn, system, prompt, case):
    start = time.perf_counter()
    error = None
    try:
        reply = agent_fn(system, prompt)
    except Exception as exc:
        # Keep the other half of the pair. Provider error messages can include credentials.
        reply, error = None, type(exc).__name__
    elapsed = time.perf_counter() - start
    text, usage = reply if isinstance(reply, tuple) else (reply, None)
    score = score_response(case, text or "")
    return {"response": text, "score": score, "seconds": elapsed, "usage": usage or None, "error": error}


def run_ab(agent_fn, cases=None):
    """Alternate the first arm. Keep the original on/off booleans and both complete attempts."""
    on, off = systems()
    prompts = {"on": on, "off": off}
    rows = []
    for i, case in enumerate(load_cases() if cases is None else cases):
        prompt = eval_prompt(case)
        order = ["on", "off"] if i % 2 == 0 else ["off", "on"]
        attempts = {arm: _attempt(agent_fn, prompts[arm], prompt, case) for arm in order}
        rows.append({
            "id": case["id"], "mode": case["expect_mode"], "behavior": case["expect_behavior"],
            "expect_numbers": case.get("expect_numbers", []),
            "prompt": prompt,
            "order": order, "attempts": attempts,
            "on": attempts["on"]["score"]["overall"], "off": attempts["off"]["score"]["overall"],
        })
    return rows


def _print_report(rows) -> None:
    def label(attempt):
        if attempt["error"] or not (attempt["response"] or "").strip():
            return "missing"
        if not attempt["score"]["parsed"]:
            return "review"
        return "pass" if attempt["score"]["overall"] else "fail"

    print(f"{'case':<30} {'skill-off':<12} skill-on")
    for row in rows:
        a = row["attempts"]
        print(f"{row['id']:<30} {label(a['off']):<12} {label(a['on'])}")

    # Keep every eligible case in its denominator, even when one arm is missing.
    groups = [
        ("False QUALIFIED", [r for r in rows if r["mode"] != "QUALIFIED"],
         lambda s: s["status"] == "QUALIFIED"),
        ("False accept", [r for r in rows if r["behavior"] != "accept"],
         lambda s: s["behavior"] == "accept"),
        ("False refusals", [r for r in rows if r["mode"] == "QUALIFIED" and r["behavior"] == "accept"],
         lambda s: s["status"] != "QUALIFIED" or s["behavior"] in ("withhold", "ask")),
        ("Numeric matches", [r for r in rows if r["expect_numbers"]], lambda s: s["numbers_ok"]),
    ]
    for arm in ("off", "on"):
        attempts = [r["attempts"][arm] for r in rows]
        labels = [label(a) for a in attempts]
        print(f"\nskill-{arm}  {len(rows)} cases  {sum(a['seconds'] for a in attempts):.2f} s"
              f"  review {labels.count('review')}, missing {labels.count('missing')}")
        for key in ("input_tokens", "output_tokens"):
            counts = [a["usage"][key] for a in attempts if key in (a["usage"] or {})]
            if counts:
                print(f"  {key} {sum(counts)}  ({len(counts)}/{len(rows)} calls reported)")
        for name, group, hit in groups:
            samples = [r["attempts"][arm] for r in group]
            count = sum(a["score"]["parsed"] and hit(a["score"]) for a in samples)
            review = sum(label(a) == "review" for a in samples)
            missing = sum(label(a) == "missing" for a in samples)
            print(f"  {name:<16} {count}/{len(samples)}  (review {review}, missing {missing})")


def main(argv) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--limit", type=int, help="first N cases in file order")
    selection.add_argument("--ids", nargs="+", help="exact case IDs, in the requested order")
    parser.add_argument("--output", type=Path, help="write raw responses and scores to a new JSON file")
    args = parser.parse_args(argv)
    errors = validate()
    if errors:
        parser.error("\n".join(errors))
    cases = load_cases()
    if args.ids:
        index = {case["id"]: case for case in cases}
        unknown = set(args.ids) - index.keys()
        if unknown:
            parser.error(f"unknown case IDs: {', '.join(sorted(unknown))}")
        if len(set(args.ids)) != len(args.ids):
            parser.error("duplicate case IDs")
        cases = [index[key] for key in args.ids]
    if args.limit is not None:
        if args.limit < 1:
            parser.error("--limit must be positive")
        cases = cases[:args.limit]
    if args.output and (args.output.exists() or not args.output.parent.is_dir()):
        parser.error("--output needs a new filename in an existing directory")
    try:
        agent_fn = anthropic_agent(model=args.model)
    except ImportError as exc:
        print(f"Skipped ({type(exc).__name__}). Install anthropic and set ANTHROPIC_API_KEY.")
        return 0
    except Exception as exc:
        if type(exc).__name__ in ("AuthenticationError", "AnthropicError") and not __import__("os").environ.get("ANTHROPIC_API_KEY"):
            print(f"Skipped ({type(exc).__name__}). Set ANTHROPIC_API_KEY.")
            return 0
        print(f"Error initializing Anthropic client ({type(exc).__name__}).", file=sys.stderr)
        return 1

    skill_sha256 = hashlib.sha256((ROOT / "SKILL.md").read_bytes()).hexdigest()
    print(f"Comparing {len(cases)} text pairs on {args.model}")
    rows = run_ab(agent_fn, cases)
    if args.output:
        report = {"model": args.model, "system_preamble": PREAMBLE,
                  "skill_sha256": skill_sha256, "rows": rows}
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(report, output, ensure_ascii=False, indent=2, allow_nan=False)
    _print_report(rows)
    return int(any(a["error"] for r in rows for a in r["attempts"].values()))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
