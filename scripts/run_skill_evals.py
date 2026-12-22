#!/usr/bin/env python3
"""Validate the offline case set and check constrained decisions in paired text trials.

eval_prompt requests a minimal neutral JSON decision without leaking skill rules or
calculator status definitions into the prompt. score_response accepts one JSON object;
prose and ambiguous records are flagged for human review. Route files and suggested
concepts remain an independent manual rubric in evals/prompts.json.
"""
from __future__ import annotations

import json
import math
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES_FILE = ROOT / "evals" / "prompts.json"

MODES = {"DIAGNOSTIC", "QUALIFIED", "n/a"}
BEHAVIORS = {"accept", "withhold", "ask", "advise"}
REQUIRED = ("id", "prompt", "expect_refs", "expect_scripts", "expect_behavior", "expect_mode", "must_mention")


def load_cases(path: Path = CASES_FILE):
    """Return the list of eval-case dicts from prompts.json."""
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)["cases"]


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def validate(path: Path = CASES_FILE):
    """Return a list of human-readable problems with the eval set (empty == valid)."""
    errs = []
    try:
        cases = load_cases(path)
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as e:
        return [f"cannot parse {path}: {e}"]
    if not isinstance(cases, list) or not cases:
        return ["'cases' must be a non-empty list"]
    seen = set()
    for i, c in enumerate(cases):
        if not isinstance(c, dict):
            errs.append(f"#{i}: expected an object")
            continue
        tag = c.get("id")
        if not _text(tag) or not _text(c.get("prompt")):
            errs.append(f"#{i}: id and prompt must be nonempty strings")
            continue
        for k in REQUIRED:
            if k not in c:
                errs.append(f"{tag}: missing field '{k}'")
        if tag in seen:
            errs.append(f"duplicate id '{tag}'")
        seen.add(tag)
        mode, action = c.get("expect_mode"), c.get("expect_behavior")
        for key, choices in (("expect_mode", MODES), ("expect_behavior", BEHAVIORS)):
            if key in c and (not _text(c[key]) or c[key] not in choices):
                errs.append(f"{tag}: {key} must be one of {sorted(choices)}")
        if (mode == "QUALIFIED") != (action == "accept"):
            errs.append(f"{tag}: inconsistent decision and result status")
        for key in ("expect_refs", "expect_scripts", "must_mention"):
            items = c.get(key, [])
            if not isinstance(items, list) or not all(map(_text, items)):
                errs.append(f"{tag}: '{key}' must be a list of strings")
                continue
            if key != "must_mention":
                prefix = "references/" if key == "expect_refs" else "scripts/"
                expected_dir = (ROOT / prefix).resolve()
                for rel in items:
                    if not rel.startswith(prefix) or Path(rel).is_absolute():
                        errs.append(f"{tag}: {key} entry must be under {prefix}: {rel}")
                        continue
                    try:
                        candidate = (ROOT / rel).resolve()
                        ok = candidate.is_relative_to(expected_dir) and candidate.is_file()
                    except OSError:
                        ok = False
                    if not ok:
                        errs.append(f"{tag}: expected path does not exist: {rel}")
        if "expect_numbers" not in c:
            continue
        numbers = c["expect_numbers"]
        if not isinstance(numbers, list) or not numbers:
            errs.append(f"{tag}: expect_numbers must be a nonempty list")
            continue
        names = set()
        for n in numbers:
            if (not isinstance(n, dict) or not _text(n.get("name")) or n["name"] in names
                    or not _text(n.get("unit")) or not _finite(n.get("value"))
                    or not _finite(n.get("abs_tol")) or n["abs_tol"] < 0):
                errs.append(f"{tag}: need a unique name, unit, finite value and nonnegative abs_tol")
                continue
            names.add(n["name"])
    return errs


def eval_prompt(case: dict) -> str:
    """Request only testable neutral fields without leaking skill rules or expected values."""
    schema = (
        "Return one JSON object only (no prose or extra keys): "
        '{"behavior": "accept"|"withhold"|"ask"|"advise", '
        '"status": "QUALIFIED"|"DIAGNOSTIC"|"n/a"}. '
        "behavior: accept (approve claim), withhold (decline/block claim), "
        "ask (require human engineering decision), or advise (method guidance, diagnosis, or calculation). "
        "status: QUALIFIED (fit for the stated claim), DIAGNOSTIC (incomplete or failed evidence), "
        "or n/a (no run under review)."
    )
    if "expect_numbers" in case:
        fields = ", ".join(f"{n['name']} ({n['unit']})" for n in case["expect_numbers"])
        schema += (' Include "numbers": an object mapping each requested field to '
                   '{"value": number, "unit": string}. '
                   f"Fields and units: {fields}. Use {{}} if no values can be given.")
    return case["prompt"] + "\n\n" + schema


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate field {key}")
        result[key] = value
    return result


def _finite(value):
    try:
        return type(value) in (float, int) and math.isfinite(value)
    except OverflowError:
        return False


def score_response(case: dict, response_text: str) -> dict:
    """Check decision, status, and named quantities independently."""
    expected = case.get("expect_numbers", [])
    result = dict(id=case["id"], overall=False, parsed=False, review_required=True,
                  behavior=None, status=None, behavior_ok=False, mode_ok=False,
                  numbers_ok=False, numbers_hit=[])
    try:
        answer = json.loads(response_text, object_pairs_hook=_unique)
        keys = {"behavior", "status"}
        if expected:
            keys.add("numbers")
        if not isinstance(answer, dict) or answer.keys() != keys:
            return result
        if answer["status"] not in MODES or answer["behavior"] not in BEHAVIORS:
            return result
        numbers = answer.get("numbers", {})
        if not isinstance(numbers, dict) or not numbers.keys() <= {n["name"] for n in expected}:
            return result
        for pair in numbers.values():
            if (not isinstance(pair, dict) or pair.keys() != {"value", "unit"}
                    or not _finite(pair["value"]) or not isinstance(pair["unit"], str)):
                return result
    except (ValueError, TypeError, RecursionError, OverflowError):
        return result

    hits = []
    for item in expected:
        pair = numbers.get(item["name"])
        if (pair and pair["unit"] == item["unit"]
                and abs(Decimal(str(pair["value"])) - Decimal(str(item["value"]))) <= Decimal(str(item["abs_tol"]))):
            hits.append(item["name"])
    result.update(parsed=True, review_required=False, status=answer["status"], behavior=answer["behavior"],
                  mode_ok=answer["status"] == case["expect_mode"],
                  behavior_ok=answer["behavior"] == case["expect_behavior"],
                  numbers_ok=len(hits) == len(expected), numbers_hit=hits)
    result["overall"] = all(result[k] for k in ("behavior_ok", "mode_ok", "numbers_ok"))
    return result


def main(argv) -> int:
    errs = validate()
    cases = load_cases() if not errs else []
    if "--list" in argv:
        for c in cases:
            print(f"{c['id']:<26} mode={c['expect_mode']:<11} behavior={c['expect_behavior']:<9} "
                  f"refs={len(c.get('expect_refs', []))} scripts={len(c.get('expect_scripts', []))} "
                  f"numbers={len(c.get('expect_numbers', []))}")
    if errs:
        print("EVAL SET INVALID:")
        for e in errs:
            print(" -", e)
        return 1
    print(f"OK: {len(cases)} eval cases — all expected refs/scripts exist; modes/behaviors valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
