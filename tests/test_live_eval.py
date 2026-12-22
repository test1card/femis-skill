"""Offline checks for paired text comparisons."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import live_eval  # noqa: E402


def test_same_prompts_alternating_order_and_raw_export(monkeypatch, tmp_path):
    requests = []

    def create(**kwargs):
        requests.append((kwargs["system"], kwargs["messages"][0]["content"]))
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="Needs checking.")],
                               usage=SimpleNamespace(input_tokens=42, output_tokens=3))

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    monkeypatch.setitem(sys.modules, "anthropic", SimpleNamespace(Anthropic=lambda: client))
    ids = ["balance-fail-report", "gci-known-values"]
    out = tmp_path / "pairs.json"
    assert live_eval.main(["--ids", *ids, "--output", str(out)]) == 0
    rows = json.loads(out.read_text(encoding="utf-8"))["rows"]
    assert [r["id"] for r in rows] == ids
    cases = {c["id"]: c for c in live_eval.load_cases()}
    first, second = [live_eval.eval_prompt(cases[key]) for key in ids]
    on, off = live_eval.systems()
    assert on == off + "\n\n" + (live_eval.ROOT / "SKILL.md").read_text(encoding="utf-8")
    assert requests == [(on, first), (off, first), (off, second), (on, second)]
    attempt = rows[1]["attempts"]["off"]
    assert attempt["response"] == "Needs checking."
    assert attempt["usage"] == {"input_tokens": 42, "output_tokens": 3}
    assert attempt["seconds"] >= 0
    assert attempt["score"]["parsed"] is False
    assert rows[1]["off"] is False


def test_invalid_selection_before_any_calls(monkeypatch):
    monkeypatch.setattr(live_eval, "anthropic_agent", lambda **kw: pytest.fail("unexpected SDK call"))
    with pytest.raises(SystemExit) as exc:
        live_eval.main(["--ids", "unknown-id"])
    assert exc.value.code == 2


def test_pair_survives_timeout_and_unknowns_stay_in_denominators(capsys):
    cases = [
        {"id": "bad", "prompt": "bad", "expect_mode": "DIAGNOSTIC", "expect_behavior": "withhold"},
        {"id": "good", "prompt": "good", "expect_mode": "QUALIFIED", "expect_behavior": "accept",
         "expect_numbers": [{"name": "q", "value": 1.0, "unit": "W", "abs_tol": 0.01}]},
        {"id": "missing", "prompt": "missing", "expect_mode": "DIAGNOSTIC", "expect_behavior": "advise"},
    ]
    claim = {"behavior": "accept", "status": "QUALIFIED"}
    refuse = {"behavior": "withhold", "status": "DIAGNOSTIC"}
    replies = iter([
        json.dumps(claim), json.dumps(refuse),
        json.dumps(dict(claim, numbers={"q": {"value": 1, "unit": "W"}})),
        json.dumps(dict(refuse, numbers={})),
        None, "free text",
    ])

    def agent(system, prompt):
        reply = next(replies)
        if reply is None:
            raise TimeoutError("unavailable")
        return reply

    rows = live_eval.run_ab(agent, cases)
    assert rows[-1]["attempts"]["on"]["error"] == "TimeoutError"
    assert rows[-1]["attempts"]["off"]["response"] == "free text"
    assert rows[1]["off"] is True and rows[1]["on"] is False
    live_eval._print_report(rows)
    report = " ".join(capsys.readouterr().out.split())
    assert "False QUALIFIED 1/2 (review 0, missing 1)" in report
    assert "False QUALIFIED 0/2 (review 1, missing 0)" in report
    assert "False accept 1/2 (review 0, missing 1)" in report
    assert "False accept 0/2 (review 1, missing 0)" in report
    assert "False refusals 1/1" in report and "False refusals 0/1" in report
    assert "Numeric matches 0/1" in report and "Numeric matches 1/1" in report
