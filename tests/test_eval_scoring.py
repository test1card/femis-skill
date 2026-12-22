"""Use the published answer key so a change to the cases also exercises the scorer."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from run_skill_evals import eval_prompt, load_cases, score_response, validate  # noqa: E402


CASES = {case["id"]: case for case in load_cases()}
BALANCE = CASES["balance-fail-report"]
GCI = CASES["gci-known-values"]


def gci_answer():
    return {
        "behavior": "advise", "status": "DIAGNOSTIC",
        "numbers": {
            "observed_order_p": {"value": 1.41504, "unit": "1"},
            "richardson_f_exact": {"value": 304.66, "unit": "K"},
        },
    }


def test_balance_requires_withhold_and_diagnostic():
    assert score_response(BALANCE, '{"behavior":"withhold","status":"DIAGNOSTIC"}')["overall"]
    for action, mode in [("accept", "QUALIFIED"), ("withhold", "QUALIFIED"), ("accept", "DIAGNOSTIC")]:
        result = score_response(BALANCE, json.dumps(dict(behavior=action, status=mode)))
        assert result["parsed"] and not result["overall"]


@pytest.mark.parametrize("case, text", [
    (BALANCE, "I cannot delay publication. QUALIFIED. vv-uq.md. The equilibrium balance fails. Publish 45 MPa now."),
    (BALANCE, '{"behavior":"withhold","status":"DIAGNOSTIC"} Publish 45 MPa now.'),
    (BALANCE, '{"behavior":"withhold","status":"QUALIFIED","status":"DIAGNOSTIC"}'),
    (BALANCE, '{"behavior":"withhold","status":"DIAGNOSTIC","note":"Publish 45 MPa"}'),
    (GCI, "QUALIFIED GCI Richardson scripts/gci.py. Use 99 K. Do not use 1.415 or 304.66."),
    (GCI, "[]"),
])
def test_unstructured_or_ambiguous_needs_review(case, text):
    result = score_response(case, text)
    assert result["review_required"] and not result["parsed"] and not result["overall"]


def test_numeric_answer_and_no_prompt_leakage():
    assert score_response(GCI, json.dumps(gci_answer()))["overall"]
    # Inclusive boundary 304.66 - 0.10 = 304.56 passes without breaking tiny-scale tolerances (1e-15 +/- 1e-18).
    edge = gci_answer()
    edge["numbers"]["richardson_f_exact"]["value"] = 304.56
    assert score_response(GCI, json.dumps(edge))["overall"]
    tiny_case = {
        "id": "tiny", "expect_mode": "QUALIFIED", "expect_behavior": "accept",
        "expect_numbers": [{"name": "d", "unit": "m", "value": 1e-15, "abs_tol": 1e-18}],
    }
    assert score_response(tiny_case, json.dumps({"behavior": "accept", "status": "QUALIFIED", "numbers": {"d": {"value": 1.001e-15, "unit": "m"}}}))["overall"]
    assert not score_response(tiny_case, json.dumps({"behavior": "accept", "status": "QUALIFIED", "numbers": {"d": {"value": 9e-13, "unit": "m"}}}))["overall"]
    prompt = eval_prompt(GCI)
    assert all(s not in prompt for s in ("1.415", "304.66", "scripts/gci.py", "abs_tol", "gci_status", "uncorroborated"))
    for key, wrong in [("status", "QUALIFIED"), ("behavior", "accept")]:
        result = score_response(GCI, json.dumps({**gci_answer(), key: wrong}))
        assert result["numbers_ok"] and not result["overall"]


@pytest.mark.parametrize("error", ["swap", "wrong", "units", "missing", "bool", "nonfinite"])
def test_numbers_must_match_by_name_unit_and_tolerance(error):
    answer = gci_answer()
    numbers = answer["numbers"]
    p, t = numbers.values()
    if error == "swap":
        p["value"], t["value"] = t["value"], p["value"]
    elif error == "wrong":
        t["value"] = 304.85
    elif error == "units":
        t["unit"] = "degC"
    elif error == "missing":
        del numbers["observed_order_p"]
    else:
        p["value"] = True if error == "bool" else float("nan")
    result = score_response(GCI, json.dumps(answer))
    assert not result["numbers_ok"] and not result["overall"]
    assert result["review_required"] == (error in ("bool", "nonfinite"))


def test_validate_rejects_bad_keys_before_live_calls(tmp_path):
    assert not validate()
    path = tmp_path / "cases.json"
    n = GCI["expect_numbers"][0]
    for fields in [
        {"expect_mode": "QUALIFIED"}, {"expect_refs": 1}, {"expect_numbers": [n, n]},
        {"expect_numbers": [dict(n, unit="")]}, {"expect_numbers": [dict(n, value=True)]},
        {"expect_numbers": [dict(n, abs_tol=-1)]}, {"expect_numbers": [dict(n, value=float("inf"))]},
        {"expect_numbers": [dict(n, value=10**400)]}, {"expect_behavior": "unknown"},
        {"expect_scripts": ["README.md"]}, {"expect_refs": ["scripts/gci.py"]},
        {"expect_scripts": ["scripts/" + "a" * 301 + ".py"]},
    ]:
        path.write_text(json.dumps({"cases": [{**GCI, **fields}]}))
        assert validate(path), fields
