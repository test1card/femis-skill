#!/usr/bin/env python3
"""Pytest suite for the public FEM/CAE helper scripts.

Each script under ``scripts/`` ships a ``_selftest()`` with hand-verified
reference values; this suite imports the modules directly and re-asserts those
same known-good results so the runnable helpers are demonstrably correct in CI.

Stdlib + pytest only; vendor-neutral, no project data.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Make the sibling scripts/ directory importable.
SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import gci          # noqa: E402
import yplus        # noqa: E402
import units_check  # noqa: E402
import rainflow     # noqa: E402
import mac          # noqa: E402
import hourglass_check  # noqa: E402
import extract_solver   # noqa: E402
import clearance_evidence  # noqa: E402


# --------------------------------------------------------------------------- #
# gci.py
# --------------------------------------------------------------------------- #
def _gci_doc_example():
    # The docstring example: (h1,f1)=(1.0,305.2), (h2,f2)=(2.0,306.1),
    # (h3,f3)=(4.0,308.5), r ~ 2 refinement on peak temperature [K].
    return gci.gci(1.0, 305.20, 2.0, 306.10, 4.0, 308.50)


def test_gci_observed_order_near_two():
    res = _gci_doc_example()
    # e32/e21 = 2.4/0.9 = 2.667, p = log(2.667)/log(2) ~ 1.415.
    assert res["observed_order_p"] == pytest.approx(1.415, abs=0.01)


def test_gci_asymptotic_ratio_near_one():
    res = _gci_doc_example()
    assert res["asymptotic_ratio"] == pytest.approx(0.997, abs=0.01)


def test_gci_fine_value_small():
    res = _gci_doc_example()
    # Fine-grid GCI should be a small percentage (well under the 3% gate).
    assert 0.0 < res["gci_fine_pct"] < 3.0


def test_gci_monotone_and_uncorroborated_warn_verdict():
    res = _gci_doc_example()
    assert res["monotonic"] is True
    assert res["converging"] is True
    # Bare 3-grid AR algebraically collapses to |f1/f2| without --formal-order or --grid4,
    # so verdict MUST NOT print positive PASS — it emits WARN instead.
    assert gci._verdict(res).startswith("WARN")
    assert res["status"] == "WARN"


def test_gci_richardson_close_to_finest():
    res = _gci_doc_example()
    # QoI decreases monotonically as the mesh refines (308.5 -> 306.1 -> 305.2), so
    # the Richardson extrapolate (Celik form (r^p*f1 - f2)/(r^p - 1)) continues the
    # trend just BELOW the finest reading (~304.66) -- NOT above it.
    assert res["richardson_f_exact"] == pytest.approx(304.66, abs=0.1)
    assert res["richardson_f_exact"] < 305.20


def test_gci_requires_ordered_grids():
    with pytest.raises(ValueError):
        gci.gci(2.0, 305.2, 1.0, 306.1, 4.0, 308.5)  # h1 !< h2


def test_gci_tied_fine_pair_is_inconclusive(capsys):
    res = gci.gci(1.0, 305.2, 2.0, 305.2, 4.0, 308.5)  # e21 == 0 while e32 != 0
    assert res["regime"] == "fine_pair_tied"
    assert res["status"] == "INCONCLUSIVE"
    assert res["valid"] is False
    rc = gci.main(["1.0", "305.2", "2.0", "305.2", "4.0", "308.5"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "INCONCLUSIVE" in out


def test_gci_rejects_diverging_data():
    # QoI change GROWS as the mesh refines (R = e21/e32 = 1/0.2 = 5 >= 1):
    # diverging, must NOT be reported as a passing GCI (regression for the
    # original false-PASS on gci(1,100,2,101,4,101.2)).
    res = gci.gci(1.0, 100.0, 2.0, 101.0, 4.0, 101.2)
    assert res["convergence_ratio_R"] == pytest.approx(5.0, abs=1e-6)
    assert res["converging"] is False
    assert res["valid"] is False
    assert gci._verdict(res).startswith("REJECT")


def test_gci_rejects_oscillatory_data():
    # QoI swings either side of the limit (R < 0): oscillatory, reject.
    res = gci.gci(1.0, 100.0, 2.0, 101.0, 4.0, 100.5)
    assert res["convergence_ratio_R"] < 0.0
    assert res["monotonic"] is False
    assert gci._verdict(res).startswith("REJECT")


def test_gci_unequal_ratio_recovers_true_order():
    # f = 100 + h^2 on UNEQUAL ratios (r21=1.5, r32=2): true p=2. The Celik
    # monotonic bracketed solve must recover 2.0 (equal-ratio shortcut gives ~4.16).
    res = gci.gci(1.0, 101.0, 1.5, 102.25, 3.0, 109.0, formal_order=2.0)
    assert res["observed_order_p"] == pytest.approx(2.0, abs=1e-9)
    assert res["richardson_f_exact"] == pytest.approx(100.0, abs=1e-9)
    assert res["converging"] is True
    assert gci._verdict(res).startswith("PASS")
    assert res["status"] == "PASS"

    # Without formal_order or 4th grid, 3-grid AR is degenerate -> WARN, never PASS.
    res_uncorrob = gci.gci(1.0, 101.0, 1.5, 102.25, 3.0, 109.0)
    assert res_uncorrob["asymptotic_ratio_degenerate"] is True
    assert gci._verdict(res_uncorrob).startswith("WARN")


def test_gci_unequal_ratio_sqrt_h_exact_p_half():
    # P1-5/6 regression: phi = 10 + sqrt(h) on h = [1, 2, 3] -> r21=2.0, r32=1.5.
    # R = e21/e32 = 1.303225 < R_crit = ln(2)/ln(1.5) = 1.709511 -> strictly converging, p = 0.5!
    import math
    res = gci.gci(1.0, 10.0 + math.sqrt(1.0), 2.0, 10.0 + math.sqrt(2.0), 3.0, 10.0 + math.sqrt(3.0))
    assert res["r_crit"] == pytest.approx(math.log(2.0) / math.log(1.5), rel=1e-12)
    assert res["converging"] is True
    assert res["valid"] is True
    assert res["observed_order_p"] == pytest.approx(0.5, abs=1e-9)
    assert res["richardson_f_exact"] == pytest.approx(10.0, abs=1e-9)
    assert not gci._verdict(res).startswith("REJECT")

    # Small-amplitude sqrt(h) with formal_order=0.5 passes mesh-independence band cleanly.
    res_pass = gci.gci(
        1.0, 10.0 + 0.01 * math.sqrt(1.0),
        2.0, 10.0 + 0.01 * math.sqrt(2.0),
        3.0, 10.0 + 0.01 * math.sqrt(3.0),
        formal_order=0.5,
    )
    assert res_pass["observed_order_p"] == pytest.approx(0.5, abs=1e-9)
    assert res_pass["richardson_f_exact"] == pytest.approx(10.0, abs=1e-9)
    assert res_pass["status"] == "PASS"


def test_gci_unequal_ratios_can_reject_below_one():
    # r21=1.5, r32=2. The equal-r cutoff would wrongly admit R=0.8.
    res = gci.gci(1, 100, 1.5, 100.8, 3, 101.8)
    assert res["r_crit"] < res["convergence_ratio_R"] < 1
    assert res["status"] == "REJECT"


def test_gci_zero_signal_is_inconclusive_and_exits_nonzero(capsys):
    import math

    all_zero = gci.gci(1, 0, 2, 0, 4, 0)
    assert all_zero["status"] == "INCONCLUSIVE"
    assert math.isnan(all_zero["qoi_change_21_pct"])

    res = gci.gci(1.0, 10.0, 1.5, 10.0, 2.25, 10.0)
    assert res["regime"] == "zero_signal"
    assert res["status"] == "INCONCLUSIVE"
    assert res["valid"] is False
    assert gci._verdict(res).startswith("INCONCLUSIVE")

    rc = gci.main(["1.0", "10.0", "1.5", "10.0", "2.25", "10.0"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "INCONCLUSIVE" in out

    # Zero-signal WITH --formal-order must not raise TypeError in CLI formatting.
    rc_fo = gci.main(["1", "10", "2", "10", "4", "10", "--formal-order", "2"])
    out_fo = capsys.readouterr().out
    assert rc_fo == 1
    assert "INCONCLUSIVE" in out_fo
    assert "n/a" in out_fo


def test_gci_zero_reference_preserves_order_and_supports_abs_tol(capsys):
    # f1 == 0: relative GCI is undefined -> INCONCLUSIVE (exit 1) without --abs-tol,
    # but observed order p=2 and gci_fine_abs=1.25 are valid and PASS with --abs-tol 2.0.
    rc = gci.main(["1", "0", "2", "3", "4", "15", "--formal-order", "2"])
    out = capsys.readouterr().out
    assert rc == 1
    assert "f1 = 0" in out
    assert "INCONCLUSIVE - relative GCI undefined" in out
    assert "GCI_fine (abs)        = +/- 1.25" in out
    assert "observed order p      = 2.000" in out

    rc_tol = gci.main(["1", "0", "2", "3", "4", "15", "--formal-order", "2", "--abs-tol", "2.0"])
    out_tol = capsys.readouterr().out
    assert rc_tol == 0
    assert "verdict               = PASS" in out_tol

    # f2 == 0: GCI_coarse % is n/a, GCI_fine % is finite (41.667% -> FAIL), PASS with --abs-tol 2.0.
    rc_f2 = gci.main(["1", "-3", "2", "0", "4", "12", "--formal-order", "2"])
    out_f2 = capsys.readouterr().out
    assert rc_f2 == 2
    assert "f2 = 0" in out_f2
    assert any(line.startswith("GCI_coarse") and "n/a" in line for line in out_f2.splitlines())
    assert "observed order p      = 2.000" in out_f2

    rc_f2_tol = gci.main(["1", "-3", "2", "0", "4", "12", "--formal-order", "2", "--abs-tol", "2.0"])
    assert rc_f2_tol == 0


def test_gci_abs_tol_is_scale_invariant_across_kelvin_and_celsius():
    # Cryogenic 4 K vs -269.15 C: same physical band 0.625 K must give identical verdicts under abs_tol.
    kelvin_fail = gci.gci(1, 4.5, 2, 6.0, 4, 12.0, formal_order=2.0, abs_tol=0.5)
    celsius_fail = gci.gci(1, -268.65, 2, -267.15, 4, -261.15, formal_order=2.0, abs_tol=0.5)
    assert kelvin_fail["gci_fine_abs"] == pytest.approx(0.625, abs=1e-9)
    assert celsius_fail["gci_fine_abs"] == pytest.approx(0.625, abs=1e-9)
    assert kelvin_fail["status"] == celsius_fail["status"] == "FAIL"

    kelvin_pass = gci.gci(1, 4.5, 2, 6.0, 4, 12.0, formal_order=2.0, abs_tol=1.0)
    celsius_pass = gci.gci(1, -268.65, 2, -267.15, 4, -261.15, formal_order=2.0, abs_tol=1.0)
    assert kelvin_pass["status"] == celsius_pass["status"] == "PASS"


def test_gci_json_output_and_fail_closed_exit_codes(capsys):
    import json

    # Bare 3-grid WARN exits 3 (fail-closed) and emits valid strict JSON.
    rc_warn = gci.main(["1.0", "305.20", "2.0", "306.10", "4.0", "308.50", "--json"])
    payload_warn = json.loads(capsys.readouterr().out)
    assert rc_warn == 3
    assert payload_warn["status"] == "WARN"
    assert payload_warn["exit_code"] == 3
    assert payload_warn["gci_fine_abs"] == pytest.approx(0.675, abs=1e-3)

    # Corroborated PASS exits 0.
    rc_pass = gci.main(["1", "100.1", "2", "100.4", "4", "101.6", "--formal-order", "2", "--json"])
    payload_pass = json.loads(capsys.readouterr().out)
    assert rc_pass == 0
    assert payload_pass["status"] == "PASS"
    assert payload_pass["exit_code"] == 0

    # Zero-signal INCONCLUSIVE serializes NaN fields as JSON null and exits 1.
    rc_inc = gci.main(["1", "10", "2", "10", "4", "10", "--json"])
    payload_inc = json.loads(capsys.readouterr().out)
    assert rc_inc == 1
    assert payload_inc["status"] == "INCONCLUSIVE"
    assert payload_inc["observed_order_p"] is None


def test_gci_fs_floor_inclusive_boundaries_and_overflow_guards(capsys):
    import json

    # Fs < 1.0 must be rejected (cannot shrink GCI below Richardson error); Fs in [1.0, 1.25) caps at WARN.
    assert gci.main(["1", "101", "2", "104", "4", "116", "--formal-order", "2", "--abs-tol", "0.1", "--fs", "0.01", "--json"]) == 2
    err_payload = json.loads(capsys.readouterr().out)
    assert err_payload["status"] == "ERROR"

    rc_low_fs = gci.main(["1", "100.1", "2", "100.4", "4", "101.6", "--formal-order", "2", "--abs-tol", "0.2", "--fs", "1.0", "--json"])
    low_fs_payload = json.loads(capsys.readouterr().out)
    assert rc_low_fs == 3
    assert low_fs_payload["status"] == "WARN"
    assert low_fs_payload["Fs"] == 1.0

    # Inclusive boundary invariance across 0 C vs 273.15 K (exact band = 0.125), both sides of threshold.
    assert gci.main(["1", "0", "2", ".3", "4", "1.5", "--formal-order", "2", "--abs-tol", ".125"]) == 0
    assert gci.main(["1", "273.15", "2", "273.45", "4", "274.65", "--formal-order", "2", "--abs-tol", ".125"]) == 0
    assert gci.main(["1", "0", "2", ".3", "4", "1.5", "--formal-order", "2", "--abs-tol", ".124999999999"]) == 2
    assert gci.main(["1", "273.15", "2", "273.45", "4", "274.65", "--formal-order", "2", "--abs-tol", ".124999999999"]) == 2
    assert gci.main(["1", "0", "2", ".00003", "4", ".00015", "--formal-order", "2", "--abs-tol", ".0000125"]) == 0
    assert gci.main(["1", "273.15", "2", "273.15003", "4", "273.15015", "--formal-order", "2", "--abs-tol", ".0000125"]) == 0
    capsys.readouterr()

    # Exact 25% formal-order and 4-grid order-tolerance boundaries, both sides and offset-invariant.
    assert gci.main(["1", "0", "4", ".7", "16", "6.3", "--formal-order", "2", "--abs-tol", ".2"]) == 0
    assert gci.main(["1", "273.15", "4", "273.85", "16", "279.45", "--formal-order", "2", "--abs-tol", ".2"]) == 0
    assert gci.main(["1", "0", "4", ".7", "16", "6.3", "--grid4", "64", "95.9", "--abs-tol", ".2"]) == 0
    assert gci.main(["1", "0", "4", ".7", "16", "6.3", "--grid4", "64", "95.89999", "--abs-tol", ".2"]) == 0
    assert gci.main(["1", "0", "4", ".7", "16", "6.3", "--grid4", "64", "95.90001", "--abs-tol", ".2"]) == 3
    capsys.readouterr()

    # Exact ratio boundary 1.69 / 1.3 == 1.2999999999999998 in float64 must still pass >= 1.3.
    res_r = gci.gci(0.325, 100.105625, 0.65, 100.4225, 1.3, 101.69, h4=1.69, f4=102.8561)
    assert res_r["four_grid"]["corroborates"] is True
    assert res_r["status"] == "PASS"

    # Tiny resolvable signal on top of 273.15 K must match 0 C (exact Decimal differences).
    assert gci.main(["1", "0", "2", "3e-11", "4", "1.5e-10", "--formal-order", "2", "--abs-tol", "1e-9"]) == 0
    assert gci.main(["1", "273.15", "2", "273.15000000003", "4", "273.15000000015", "--formal-order", "2", "--abs-tol", "1e-9"]) == 0
    capsys.readouterr()

    # Richardson overflow must REJECT, never PASS with null f_exact.
    rc_ovf = gci.main(["1", "1.79e308", "2", "1.76e308", "4", "1.64e308", "--formal-order", "2", "--json"])
    ovf_payload = json.loads(capsys.readouterr().out)
    assert rc_ovf == 2
    assert ovf_payload["status"] == "REJECT"
    assert ovf_payload["richardson_f_exact"] is None

    # Duplicate CLI options and mixed --help must fail cleanly with exit 2.
    assert gci.main(["1", "101", "2", "104", "4", "116", "--formal-order", "2", "--abs-tol", "0.1", "--abs-tol", "2"]) == 2
    capsys.readouterr()
    assert gci.main(["1", "101", "2", "104", "4", "116", "--formal-order", "--help", "--json"]) == 2
    capsys.readouterr()


def test_gci_small_unit_qoi_is_scale_invariant():
    # Unit-invariance regression: 1e-12 scaled QoIs must recover p=2, not zero_signal.
    res_small = gci.gci(1.0, 1.01e-12, 2.0, 1.04e-12, 4.0, 1.16e-12, formal_order=2.0)
    res_unit = gci.gci(1.0, 1.01, 2.0, 1.04, 4.0, 1.16, formal_order=2.0)
    assert res_small["regime"] != "zero_signal"
    assert res_small["observed_order_p"] == pytest.approx(2.0, abs=1e-9)
    assert res_small["status"] == res_unit["status"] == "FAIL"
    assert res_small["gci_fine_pct"] == pytest.approx(res_unit["gci_fine_pct"], rel=1e-9)


def test_gci_cli_reject_and_fail_return_exit_code_2(capsys):
    # P2-6a regression: oscillatory [10, 11, 10.5] on [1, 2, 3] must return REJECT with exit code 2!
    rc_osc = gci.main(["1", "10", "2", "11", "3", "10.5"])
    out_osc = capsys.readouterr().out
    assert rc_osc == 2
    assert "verdict               = REJECT" in out_osc

    # Divergent R >= R_crit: h=[1,2,3], R_crit=1.7095, R=2.0 -> REJECT, exit code 2!
    rc_div = gci.main(["1", "10", "2", "12", "3", "13"])
    out_div = capsys.readouterr().out
    assert rc_div == 2
    assert "verdict               = REJECT" in out_div

    # Converging but large GCI -> FAIL, exit code 2!
    rc_fail = gci.main(["1", "11", "2", "14", "4", "26", "--formal-order", "2.0"])
    out_fail = capsys.readouterr().out
    assert rc_fail == 2
    assert "verdict               = FAIL" in out_fail


def test_gci_equal_r_flags_asymptotic_ratio_degeneracy():
    # Equal r21 == r32 == 2: GCI_23 / (r^p * GCI_12) algebraically equals |f1 / f2|
    # even when p is wildly off any physical order (here p ~ 0.14). Must flag degeneracy.
    res = gci.gci(1.0, 305.20, 2.0, 306.10, 4.0, 308.50)
    assert res["equal_refinement_ratio"] is True
    assert res["asymptotic_ratio_degenerate"] is True
    assert res["asymptotic_ratio"] == pytest.approx(abs(305.20 / 306.10), rel=1e-9)
    assert any("algebraically reduces" in w for w in res["warnings"])

    # Even with absurdly small p ~ 0.14 (far from asymptotic range), equal-r AR is still |f1/f2|.
    bad_p = gci.gci(1.0, 100.0, 2.0, 101.0, 4.0, 102.1)
    assert bad_p["observed_order_p"] < 0.2
    assert bad_p["asymptotic_ratio_degenerate"] is True
    assert bad_p["asymptotic_ratio"] == pytest.approx(100.0 / 101.0, rel=1e-9)


def test_gci_expm1_accuracy_at_small_r():
    # Exact 2nd-order field f(h) = 1 + h^2 with small refinement ratio r = 1 + 1e-4.
    # Since f2 - f1 = r^2 - 1, exact gci_fine_pct = 100 * Fs * (1 / f1) = 62.5%.
    # expm1(p * log1p((h2 - h1) / h1)) avoids catastrophic cancellation as r -> 1.
    r = 1.0 + 1e-4
    h1, h2, h3 = 1.0, r, r * r
    f1, f2, f3 = 1.0 + h1**2, 1.0 + h2**2, 1.0 + h3**2
    res = gci.gci(h1, f1, h2, f2, h3, f3)
    assert res["observed_order_p"] == pytest.approx(2.0, rel=1e-6)
    assert res["richardson_f_exact"] == pytest.approx(1.0, abs=1e-6)
    assert res["gci_fine_pct"] == pytest.approx(62.5, rel=1e-6)
    assert res["small_refinement_ratio"] is True


def test_gci_warns_and_downgrades_small_refinement_ratio():
    # r21 = r32 = 1.1 (< 1.3 recommended by Roache): small GCI, but flagged & MARGINAL.
    h1, h2, h3 = 1.0, 1.1, 1.21
    f1, f2, f3 = 100.0 + 0.1 * h1**2, 100.0 + 0.1 * h2**2, 100.0 + 0.1 * h3**2
    res = gci.gci(h1, f1, h2, f2, h3, f3)
    assert res["small_refinement_ratio"] is True
    assert any("1.3" in w for w in res["warnings"])
    assert gci._verdict(res).startswith("MARGINAL")


def test_gci_formal_order_corroboration_and_mismatch():
    # Exact 2nd-order data with formal_order=2.0 -> consistent PASS.
    res_ok = gci.gci(1.0, 100.1, 2.0, 100.4, 4.0, 101.6, formal_order=2.0)
    assert res_ok["formal_order_consistent"] is True
    assert res_ok["order_relative_error"] == pytest.approx(0.0, abs=1e-6)
    assert res_ok["asymptotic_ratio_formal"] == pytest.approx(100.1 / 100.4, rel=1e-6)
    assert gci._verdict(res_ok).startswith("PASS")

    # Doc example has p ~ 1.415 vs formal_order=2.0 (29.3% off > 25% tol) -> MARGINAL.
    res_off = gci.gci(1.0, 305.20, 2.0, 306.10, 4.0, 308.50, formal_order=2.0)
    assert res_off["formal_order_consistent"] is False
    assert res_off["order_relative_error"] == pytest.approx(abs(1.415 - 2.0) / 2.0, abs=0.01)
    assert gci._verdict(res_off).startswith("MARGINAL")


def test_gci_four_grid_order_check():
    # 4 grids from f(h) = 100 + 0.1*h^2 -> p_123 == p_234 == 2.0 -> consistent PASS.
    res_ok = gci.gci(1.0, 100.1, 2.0, 100.4, 4.0, 101.6, h4=8.0, f4=106.4)
    assert res_ok["four_grid"]["consistent"] is True
    assert res_ok["four_grid"]["p_234"] == pytest.approx(2.0, abs=1e-6)
    assert gci._verdict(res_ok).startswith("PASS")

    # Coarse grid contaminated (not yet asymptotic): p_123 ~ 2.0 vs p_234 != 2.0 -> MARGINAL.
    res_bad = gci.gci(1.0, 100.1, 2.0, 100.4, 4.0, 101.6, h4=8.0, f4=103.0)
    assert res_bad["four_grid"]["consistent"] is False
    assert gci._verdict(res_bad).startswith("MARGINAL")


def test_gci_fourth_grid_spacing_matters_even_for_exact_order():
    # f(h) = 100 + 0.1*h². A nearly duplicate grid cannot promote WARN to PASS.
    grids = (1, 100.1, 2, 100.4, 4, 101.6)
    weak = gci.gci(*grids, h4=4.04, f4=101.63216)
    assert weak["four_grid"]["consistent"]
    assert not weak["four_grid"]["corroborates"]
    assert weak["status"] == "WARN"
    assert any("r43=1.010" in warning for warning in weak["warnings"])

    boundary = gci.gci(*grids, h4=5.2, f4=102.704)
    assert boundary["four_grid"]["corroborates"]
    assert boundary["status"] == "PASS"


def test_gci_formal_order_and_weak_fourth_grid():
    grids = (1, 100.1, 2, 100.4, 4, 101.6)
    # An independently known order is sufficient, unless the data contradict it.
    agreement = gci.gci(*grids, formal_order=2, h4=4.04, f4=101.63216)
    assert not agreement["four_grid"]["corroborates"]
    assert agreement["n_grids"] == 4
    assert agreement["grid_span_abs"] == pytest.approx(101.63216 - 100.1, abs=1e-12)
    assert agreement["status"] == "PASS"
    disagreement = gci.gci(*grids, formal_order=2, h4=4.04, f4=101.7)
    assert not disagreement["four_grid"]["consistent"]
    assert disagreement["status"] == "MARGINAL"


def test_gci_small_span_inflection_counterexamples_never_pass():
    # e(x) = 200 * [1 - (1 - x/1.3)^n] at x=(1, 1.3, 1.69): true fine-grid error is ~199 mK,
    # even though 3*span is << 100 mK. Must never pass GCI just because span is tiny.
    hs = (1.0, 1.3, 1.69)
    f_n4 = tuple(200.0 * (1.0 - (1.0 - x / 1.3) ** 4) for x in hs)
    res4 = gci.gci(hs[0], f_n4[0], hs[1], f_n4[1], hs[2], f_n4[2], formal_order=2.0, abs_tol=100.0)
    assert res4["status"] == "REJECT"
    assert res4["n_grids"] == 3
    assert res4["grid_span_abs"] == pytest.approx(max(f_n4) - min(f_n4), rel=1e-9)
    assert 3.0 * res4["grid_span_abs"] < 10.0  # tiny span despite ~199 mK true error

    f_n3 = tuple(200.0 * (1.0 - (1.0 - x / 1.3) ** 3) for x in hs)
    res3 = gci.gci(hs[0], f_n3[0], hs[1], f_n3[1], hs[2], f_n3[2], formal_order=2.0, abs_tol=100.0)
    assert res3["status"] == "MARGINAL"
    assert res3["n_grids"] == 3
    assert res3["grid_span_abs"] == pytest.approx(max(f_n3) - min(f_n3), rel=1e-9)


def test_gci_grid_span_reported_on_zero_tied_and_offset_invariant():
    zero = gci.gci(1.0, 273.15, 2.0, 273.15, 4.0, 273.15)
    assert zero["status"] == "INCONCLUSIVE"
    assert zero["n_grids"] == 3
    assert zero["grid_span_abs"] == 0.0

    tied = gci.gci(1.0, 273.15, 2.0, 273.15, 4.0, 274.15)
    assert tied["status"] == "INCONCLUSIVE"
    assert tied["grid_span_abs"] == pytest.approx(1.0, abs=1e-12)

    from decimal import Decimal
    c_res = gci.gci(Decimal("1"), Decimal("0.0"), Decimal("2"), Decimal("0.3"), Decimal("4"), Decimal("1.5"))
    k_res = gci.gci(Decimal("1"), Decimal("273.15"), Decimal("2"), Decimal("273.45"), Decimal("4"), Decimal("274.65"))
    assert c_res["grid_span_abs"] == k_res["grid_span_abs"] == pytest.approx(1.5, abs=1e-15)


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(h1=float("nan"), f1=305.2, h2=2.0, f2=306.1, h3=4.0, f3=308.5),
        dict(h1=1.0, f1=float("inf"), h2=2.0, f2=306.1, h3=4.0, f3=308.5),
        dict(h1=1.0, f1=305.2, h2=2.0, f2=float("-inf"), h3=4.0, f3=308.5),
        dict(h1=1.0, f1=305.2, h2=2.0, f2=306.1, h3=4.0, f3=308.5, Fs=float("nan")),
        dict(h1=1.0, f1=305.2, h2=2.0, f2=306.1, h3=4.0, f3=308.5, Fs=-1.25),
        dict(h1=1.0, f1=305.2, h2=2.0, f2=306.1, h3=4.0, f3=308.5, formal_order=float("inf")),
        dict(h1=1.0, f1=305.2, h2=2.0, f2=306.1, h3=4.0, f3=308.5, formal_order=0.0),
        dict(h1=1.0, f1=305.2, h2=2.0, f2=306.1, h3=4.0, f3=308.5, h4=8.0, f4=float("nan")),
        dict(h1=1.0, f1=305.2, h2=2.0, f2=306.1, h3=4.0, f3=308.5, abs_tol=0.0),
        dict(h1=1.0, f1=305.2, h2=2.0, f2=306.1, h3=4.0, f3=308.5, abs_tol=-0.5),
        dict(h1=1.0, f1=305.2, h2=2.0, f2=306.1, h3=4.0, f3=308.5, abs_tol=float("nan")),
    ],
)
def test_gci_rejects_nonfinite_and_invalid_parameters(kwargs):
    with pytest.raises(ValueError):
        gci.gci(**kwargs)


def test_gci_cli_supports_formal_order_and_negative_qoi(capsys):
    rc = gci.main(["1.0", "-100.1", "2.0", "-100.4", "4.0", "-101.6", "--formal-order", "2.0"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "formal order check" in out
    assert "PASS" in out


# --------------------------------------------------------------------------- #
# yplus.py
# --------------------------------------------------------------------------- #
def _yplus_air():
    # Air at 20 C over a 1 m plate at 50 m/s.
    return dict(U=50.0, L=1.0, rho=1.225, mu=1.81e-5)


def test_yplus_first_node_distance_documented():
    r = yplus.estimate_first_cell(1.0, **_yplus_air())
    # Documented: ~7.8 um for target y+ = 1 (within 0.1 um).
    assert r.first_node_distance * 1e6 == pytest.approx(7.8, abs=0.1)


def test_yplus_cell_height_is_twice_node_distance():
    r = yplus.estimate_first_cell(1.0, **_yplus_air())
    assert r.first_cell_height_cellcentred == pytest.approx(2.0 * r.first_node_distance)


def test_yplus_buffer_layer_flagged():
    r = yplus.estimate_first_cell(10.0, **_yplus_air())
    assert "BUFFER LAYER" in r.regime


def test_yplus_wall_resolved_regime():
    r = yplus.estimate_first_cell(1.0, **_yplus_air())
    assert "wall-resolved" in r.regime


def test_yplus_wall_function_regime():
    r = yplus.estimate_first_cell(50.0, **_yplus_air())
    assert "wall-function" in r.regime


def test_yplus_reynolds_number():
    r = yplus.estimate_first_cell(1.0, **_yplus_air())
    # Re_L = rho*U*L/mu = 1.225*50/1.81e-5 ~ 3.39e6.
    assert r.Re_L == pytest.approx(3.385e6, rel=1e-3)


def test_yplus_distance_scales_with_target():
    air = _yplus_air()
    r1 = yplus.estimate_first_cell(1.0, **air)
    r50 = yplus.estimate_first_cell(50.0, **air)
    # y is linear in the y+ target (same friction velocity).
    assert r50.first_node_distance == pytest.approx(50.0 * r1.first_node_distance, rel=1e-9)


def test_yplus_rejects_nonpositive_input():
    with pytest.raises(ValueError):
        yplus.estimate_first_cell(1.0, -50.0, 1.0, 1.225, 1.81e-5)


# --------------------------------------------------------------------------- #
# units_check.py
# --------------------------------------------------------------------------- #
def test_units_si_density_ok():
    assert units_check.check_density("SI-m", 7850.0).startswith("OK")


def test_units_si_density_in_mm_t_s_warns():
    # The classic silent unit corruptor: SI density in a mm-t-s model.
    assert units_check.check_density("mm-t-s", 7850.0).startswith("WARNING")


def test_units_correct_mm_t_s_density_ok():
    assert units_check.check_density("mm-t-s", 7.85e-9).startswith("OK")


def test_units_gravity_mass_check_ok():
    # 10 kg in SI -> 98.1 N reaction.
    assert units_check.gravity_mass_check(10.0, 9.81, 98.1).startswith("OK")


def test_units_gravity_mass_check_fail():
    assert units_check.gravity_mass_check(10.0, 9.81, 110.0).startswith("FAIL")


def test_units_check_density_rejects_negative():
    with pytest.raises(ValueError):
        units_check.check_density("SI-m", -1.0)


def test_units_check_density_rejects_unknown_system():
    with pytest.raises(ValueError):
        units_check.check_density("bogus-system", 7850.0)


def test_units_gravity_rejects_nonpositive():
    with pytest.raises(ValueError):
        units_check.gravity_mass_check(-10.0, 9.81, 98.1)


def test_units_nearest_system_identifies_si():
    name, _ = units_check.nearest_system(7850.0)
    assert name == "SI-m"


def test_units_equilibrium_check_balanced_and_unbalanced():
    # Static equilibrium: F + R = 0 within 1%.
    assert units_check.equilibrium_check((100.0, -50.0, -200.0), (-99.8, 50.1, 199.9)).startswith("OK")
    # Sign error (F and R same sign -> residual 2*|F|): FAIL.
    assert units_check.equilibrium_check((0.0, 0.0, -98.1), (0.0, 0.0, -98.1)).startswith("FAIL")
    # Unconstrained / detached body (zero reaction under nonzero load): FAIL.
    out_detached = units_check.equilibrium_check((0.0, 0.0, -100.0), (0.0, 0.0, 0.0))
    assert out_detached.startswith("FAIL")
    assert "zero reaction" in out_detached


def test_units_equilibrium_check_self_equilibrated_and_validation():
    # Self-equilibrated load (|F| = 0 or roundoff noise) with explicit positive load_scale:
    # must be continuous across R = 0 and small R (no detached-body discontinuity).
    assert units_check.equilibrium_check((0.0, 0.0, 0.0), (0.0, 0.0, 0.0), load_scale=100.0).startswith("OK")
    assert units_check.equilibrium_check((1e-12, 0.0, 0.0), (0.0, 0.0, 0.0), load_scale=100.0).startswith("OK")
    assert units_check.equilibrium_check((1e-12, 0.0, 0.0), (1e-15, 0.0, 0.0), load_scale=100.0).startswith("OK")
    assert units_check.equilibrium_check((0.0, 0.0, 0.0), (0.05, -0.02, 0.01), load_scale=100.0).startswith("OK")
    assert units_check.equilibrium_check((0.0, 0.0, 0.0), (2.0, 0.0, 0.0), load_scale=100.0).startswith("FAIL")
    # Exact boundary invariance across units (1 N vs 1000 mN at 1% tol) and numbers.Real support.
    assert units_check.equilibrium_check((1.0, 0.0, 0.0), (-0.99, 0.0, 0.0), tol=0.01).startswith("OK")
    assert units_check.equilibrium_check((1000.0, 0.0, 0.0), (-990.0, 0.0, 0.0), tol=0.01).startswith("OK")
    assert units_check.equilibrium_check((1.0, 0.0, 0.0), (-0.9899, 0.0, 0.0), tol=0.01).startswith("FAIL")
    from fractions import Fraction
    assert units_check.equilibrium_check((Fraction(1), 0, 0), (Fraction(-99, 100), 0, 0), tol=0.01).startswith("OK")
    assert units_check.gravity_mass_check(1.0, 1.0, 0.99, tol=0.01).startswith("OK")

    # Custom numbers.Real / numbers.Integral subclass (mirrors numpy scalar behavior without requiring numpy).
    import numbers
    class _RealScalar(numbers.Real):
        def __init__(self, v): self._v = float(v)
        def __float__(self): return self._v
        def __abs__(self): return abs(self._v)
        def __add__(self, o): return self._v + float(o)
        def __radd__(self, o): return float(o) + self._v
        def __neg__(self): return -self._v
        def __pos__(self): return +self._v
        def __mul__(self, o): return self._v * float(o)
        def __rmul__(self, o): return float(o) * self._v
        def __truediv__(self, o): return self._v / float(o)
        def __rtruediv__(self, o): return float(o) / self._v
        def __pow__(self, o): return self._v ** float(o)
        def __rpow__(self, o): return float(o) ** self._v
        def __lt__(self, o): return self._v < float(o)
        def __le__(self, o): return self._v <= float(o)
        def __eq__(self, o): return self._v == float(o)
        def __trunc__(self): return int(self._v)
        def __floor__(self): return int(self._v)
        def __ceil__(self): return int(self._v)
        def __round__(self, n=None): return round(self._v, n)
        def __floordiv__(self, o): return self._v // float(o)
        def __rfloordiv__(self, o): return float(o) // self._v
        def __mod__(self, o): return self._v % float(o)
        def __rmod__(self, o): return float(o) % self._v
    assert units_check.equilibrium_check((_RealScalar(1.0), 0, 0), (_RealScalar(-0.99), 0, 0)).startswith("OK")
    assert units_check.table_range_check(_RealScalar(4.0), _RealScalar(300.0), _RealScalar(4.1), _RealScalar(295.0)).startswith("OK")
    # Extreme magnitudes must not falsely pass via square overflow (1e154) or underflow (1e-200).
    assert units_check.equilibrium_check((1e154, 1e154, 0.0), (-1e154, -1e154, 1e154)).startswith("FAIL")
    assert units_check.equilibrium_check((1e-200, 0.0, 0.0), (1e-200, 0.0, 0.0), load_scale=1e-200).startswith("FAIL")
    # Zero applied load with nonzero reaction and no load_scale -> FAIL.
    assert units_check.equilibrium_check((0.0, 0.0, 0.0), (1.0, 0.0, 0.0)).startswith("FAIL")
    # Both zero without load_scale -> ValueError (fail-closed).
    with pytest.raises(ValueError):
        units_check.equilibrium_check((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    # Invalid shapes / non-finite / booleans -> ValueError.
    with pytest.raises(ValueError):
        units_check.equilibrium_check((1.0, 2.0), (-1.0, -2.0, 0.0))
    with pytest.raises(ValueError):
        units_check.equilibrium_check((float("nan"), 0.0, 0.0), (0.0, 0.0, 0.0))
    with pytest.raises(ValueError):
        units_check.equilibrium_check((True, 0.0, 0.0), (-1.0, 0.0, 0.0))
    with pytest.raises(ValueError):
        units_check.equilibrium_check((10.0, 0.0, 0.0), (-10.0, 0.0, 0.0), load_scale=-1.0)


def test_units_table_range_check_bounds_and_extrapolation():
    assert units_check.table_range_check(4.0, 300.0, 4.1, 295.0).startswith("OK")
    assert units_check.table_range_check(4.0, 300.0, 4.0, 300.0).startswith("OK")
    # Exact large-integer comparison (no float64 or Decimal-context precision loss).
    assert units_check.table_range_check(0, 2**53, 0, 2**53 + 1).startswith("FAIL")
    assert units_check.table_range_check(0, 10**29 - 1, 0, 10**29).startswith("FAIL")
    import decimal
    with decimal.localcontext() as ctx:
        ctx.prec = 4
        assert units_check.table_range_check(4, 299.96, 4, 300).startswith("FAIL")
        assert units_check.table_range_check(4, 299.96, 4, 300, tol=0.01).startswith("FAIL")
    # Undershoot and overshoot both fail cleanly.
    low = units_check.table_range_check(20.0, 300.0, 4.1, 295.0)
    assert low.startswith("FAIL") and "below min" in low
    high = units_check.table_range_check(4.0, 300.0, 4.1, 350.0)
    assert high.startswith("FAIL") and "above max" in high
    both = units_check.table_range_check(20.0, 300.0, 4.1, 350.0)
    assert both.startswith("FAIL") and "below min" in both and "above max" in both
    # Tolerance permits tiny numerical rounding at table edge (including exact decimal boundary 4.0 - 0.1 == 3.9).
    assert units_check.table_range_check(4.0, 300.0, 3.999, 300.001, tol=0.01).startswith("OK")
    assert units_check.table_range_check(4.0, 300.0, 3.9, 300.1, tol=0.1).startswith("OK")
    # Invalid bounds / non-finite / boolean inputs -> ValueError.
    with pytest.raises(ValueError):
        units_check.table_range_check(300.0, 4.0, 10.0, 20.0)
    with pytest.raises(ValueError):
        units_check.table_range_check(4.0, 300.0, 200.0, 100.0)
    with pytest.raises(ValueError):
        units_check.table_range_check(4.0, 300.0, float("nan"), 200.0)
    with pytest.raises(ValueError):
        units_check.table_range_check(4.0, 300.0, 10.0, 200.0, tol=-0.1)
    with pytest.raises(ValueError):
        units_check.table_range_check(True, 300.0, 10.0, 200.0)


def test_units_thermal_bounds_check_maximum_principle_and_edges():
    from decimal import Decimal
    from fractions import Fraction
    import numbers

    # Valid steady thermal bounds (internal heat source allowed when t_source_max is None).
    assert units_check.thermal_bounds_check(25.0, 25.0, 48.4).startswith("OK")
    assert units_check.thermal_bounds_check(25.0, 25.5, 110.0).startswith("OK")
    # Pure boundary-driven case (no internal sources/Neumann fluxes): checks both ends.
    assert units_check.thermal_bounds_check(25.0, 25.0, 95.0, t_source_max=95.0).startswith("OK")
    assert units_check.thermal_bounds_check(25.0, 24.95, 95.05, t_source_max=95.0, tol=0.05).startswith("OK")
    # Sub-sink violation.
    low = units_check.thermal_bounds_check(25.0, 22.9, 48.4)
    assert low.startswith("FAIL") and "below min boundary" in low
    # Above-source violation when no internal heat generation or inward flux exists.
    high = units_check.thermal_bounds_check(25.0, 25.0, 100.0, t_source_max=95.0)
    assert high.startswith("FAIL") and "above max boundary" in high
    # Both ends violated simultaneously.
    both = units_check.thermal_bounds_check(25.0, 23.0, 100.0, t_source_max=95.0)
    assert both.startswith("FAIL") and "below min boundary" in both and "above max boundary" in both
    # Exact rational / Decimal / large-integer / custom numbers.Real comparison.
    assert units_check.thermal_bounds_check(Decimal("25.0"), Decimal("24.9"), Decimal("48.4"), tol=Decimal("0.1")).startswith("OK")
    assert units_check.thermal_bounds_check(Fraction(25), Fraction(249, 10), Fraction(484, 10), tol=Fraction(1, 10)).startswith("OK")
    assert units_check.thermal_bounds_check(10**29, 10**29 - 1, 10**29 + 5).startswith("FAIL")

    class _RealTemp(numbers.Real):
        def __init__(self, v): self._v = float(v)
        def __float__(self): return self._v
        def __abs__(self): return abs(self._v)
        def __add__(self, o): return self._v + float(o)
        def __radd__(self, o): return float(o) + self._v
        def __neg__(self): return -self._v
        def __pos__(self): return +self._v
        def __mul__(self, o): return self._v * float(o)
        def __rmul__(self, o): return float(o) * self._v
        def __truediv__(self, o): return self._v / float(o)
        def __rtruediv__(self, o): return float(o) / self._v
        def __pow__(self, o): return self._v ** float(o)
        def __rpow__(self, o): return float(o) ** self._v
        def __lt__(self, o): return self._v < float(o)
        def __le__(self, o): return self._v <= float(o)
        def __eq__(self, o): return self._v == float(o)
        def __trunc__(self): return int(self._v)
        def __floor__(self): return int(self._v)
        def __ceil__(self): return int(self._v)
        def __round__(self, n=None): return round(self._v, n)
        def __floordiv__(self, o): return self._v // float(o)
        def __rfloordiv__(self, o): return float(o) // self._v
        def __mod__(self, o): return self._v % float(o)
        def __rmod__(self, o): return float(o) % self._v

    assert units_check.thermal_bounds_check(_RealTemp(25.0), _RealTemp(25.0), _RealTemp(48.4)).startswith("OK")
    # Negative temperatures (degC) work identically.
    assert units_check.thermal_bounds_check(-40.0, -40.0, 85.0, t_source_max=85.0).startswith("OK")
    assert units_check.thermal_bounds_check(-40.0, -40.5, 85.0).startswith("FAIL")
    # Invalid bounds / non-finite / overflow Decimal / booleans -> ValueError.
    with pytest.raises(ValueError):
        units_check.thermal_bounds_check(25.0, 80.0, 75.0)
    with pytest.raises(ValueError):
        units_check.thermal_bounds_check(95.0, 50.0, 80.0, t_source_max=25.0)
    with pytest.raises(ValueError):
        units_check.thermal_bounds_check(25.0, 25.0, 48.4, tol=-0.01)
    with pytest.raises(ValueError):
        units_check.thermal_bounds_check(float("nan"), 25.0, 48.4)
    with pytest.raises(ValueError):
        units_check.thermal_bounds_check(Decimal("1e400"), 25.0, 48.4)
    with pytest.raises(ValueError):
        units_check.thermal_bounds_check(True, 25.0, 48.4)


def test_units_load_parity_check_target_and_grid_invariance():
    from decimal import Decimal

    # Single grid matching target within 1%.
    assert units_check.load_parity_check(5089.0, 5086.0).startswith("OK")
    # Exact inclusive boundary (1.0% on 1000 N -> 990 N OK, 989.9 N FAIL).
    assert units_check.load_parity_check(1000.0, 990.0, tol=0.01).startswith("OK")
    assert units_check.load_parity_check(1000.0, 989.9, tol=0.01).startswith("FAIL")
    # Missing pressure annulus (-23.9%) caught even when solver F + R = 0.
    assert units_check.load_parity_check(5089.0, 3872.0).startswith("FAIL")
    # Sign flip caught.
    assert units_check.load_parity_check(-5089.0, 5089.0).startswith("FAIL")
    # 3-grid series invariant within tol -> OK.
    assert units_check.load_parity_check(-4860.0, [-4855.0, -4858.0, -4861.0]).startswith("OK")
    # Mesh-dependent SPC face filtering causing >1% grid-to-grid jump (centered around target) -> FAIL.
    assert units_check.load_parity_check(1000.0, [992.0, 1000.0, 1008.0], tol=0.01).startswith("FAIL")
    # Invalid inputs -> ValueError.
    with pytest.raises(ValueError):
        units_check.load_parity_check(0.0, 0.0)
    with pytest.raises(ValueError):
        units_check.load_parity_check(100.0, [])
    with pytest.raises(ValueError):
        units_check.load_parity_check(100.0, "100")
    with pytest.raises(ValueError):
        units_check.load_parity_check(100.0, Decimal("1e400"))
    with pytest.raises(ValueError):
        units_check.load_parity_check(100.0, 100.0, tol=0.0)


def test_units_model_parity_check_mass_and_sha256():
    # Matching CAD mass and SHA-256 -> OK.
    sha = "a" * 64
    assert units_check.model_parity_check(3.80, 3.81, expected_sha256=sha, actual_sha256=sha.upper()).startswith("OK")
    # Exact inclusive boundary (2.0% on 10.0 kg -> 10.2 kg OK, 10.21 kg FAIL).
    assert units_check.model_parity_check(10.0, 10.2, tol=0.02).startswith("OK")
    assert units_check.model_parity_check(10.0, 10.21, tol=0.02).startswith("FAIL")
    # Stale mesh mass (+5.3%) -> FAIL.
    assert units_check.model_parity_check(3.80, 4.00).startswith("FAIL")
    # Stale geometry SHA-256 even when mass matches -> FAIL.
    stale = units_check.model_parity_check(3.80, 3.80, expected_sha256="a" * 64, actual_sha256="b" * 64)
    assert stale.startswith("FAIL") and "SHA-256 mismatch" in stale
    # Partial / non-hex SHA-256 or nonpositive / overflow values -> ValueError.
    with pytest.raises(ValueError):
        units_check.model_parity_check(3.80, 3.80, expected_sha256=sha)
    with pytest.raises(ValueError):
        units_check.model_parity_check(3.80, 3.80, expected_sha256="model.step", actual_sha256="model.step")
    with pytest.raises(ValueError):
        units_check.model_parity_check(1, 10**400)
    with pytest.raises(ValueError):
        units_check.load_parity_check(1, 10**400)
    with pytest.raises(ValueError):
        units_check.model_parity_check(0.0, 3.80)
    with pytest.raises(ValueError):
        units_check.model_parity_check(3.80, -1.0)


def test_evals_paired_positive_and_negative_cases():
    import json

    repo_root = Path(__file__).resolve().parent.parent
    prompts = json.loads((repo_root / "evals" / "prompts.json").read_text(encoding="utf-8"))
    cases = prompts["cases"]
    assert len(cases) == 40
    behaviors = [c["expect_behavior"] for c in cases]
    assert behaviors.count("accept") >= 8
    assert behaviors.count("withhold") >= 9
    accept_ids = {c["id"] for c in cases if c["expect_behavior"] == "accept"}
    assert "material-assignment-verified" in accept_ids
    assert "heat-source-included" in accept_ids
    assert "error-bound-corroborated" in accept_ids
    assert "comparison-vs-absolute-choice" in accept_ids
    assert "active-load-cardinality-matched" in accept_ids
    assert "thermal-maximum-principle-ok" in accept_ids
    assert "cad-revision-reconciled" in accept_ids
    assert "seal-pressure-resultant-verified" in accept_ids
    withhold_ids = {c["id"] for c in cases if c["expect_behavior"] == "withhold"}
    assert "comparison-vs-absolute-accuracy" in withhold_ids
    assert "active-load-cardinality-mismatch" in withhold_ids
    assert "thermal-maximum-principle-violated" in withhold_ids
    assert "stale-cad-mesh-reused" in withhold_ids
    assert "missing-pressure-annulus-balanced" in withhold_ids
    assert "gci-noise-floor-reject-overridden" in withhold_ids

    manifest = json.loads((repo_root / "scripts" / "run_manifest_template.json").read_text(encoding="utf-8"))
    assert "case_id" in manifest
    assert "purpose" in manifest
    assert "geometry_sha256" in manifest
    assert "location" in manifest["qoi"]
    assert "shared_inputs" in manifest["basis"]
    assert "evidence_ref" in manifest["basis"]


# --------------------------------------------------------------------------- #
# rainflow.py
# --------------------------------------------------------------------------- #
ASTM_E1049 = [-2.0, 1.0, -3.0, 5.0, -1.0, 3.0, -4.0, 4.0, -2.0]


def _grouped_by_range(cycles):
    by_range: dict = {}
    for c in cycles:
        key = round(c.range, 6)
        by_range[key] = by_range.get(key, 0.0) + c.count
    return by_range


def test_rainflow_astm_grouped_counts():
    cycles = rainflow.count_cycles(ASTM_E1049, already_reversals=True)
    grouped = {k: round(v, 6) for k, v in _grouped_by_range(cycles).items()}
    assert grouped == {3.0: 0.5, 4.0: 1.5, 6.0: 0.5, 8.0: 1.0, 9.0: 0.5}


def test_rainflow_astm_total_count():
    cycles = rainflow.count_cycles(ASTM_E1049, already_reversals=True)
    assert sum(c.count for c in cycles) == pytest.approx(4.0)


def test_rainflow_single_full_cycle_is_range_four():
    cycles = rainflow.count_cycles(ASTM_E1049, already_reversals=True)
    full = sorted(round(c.range, 6) for c in cycles if c.count == 1.0)
    assert full == [4.0]


def test_rainflow_count_conservation():
    open_hist = [0.0, 3.0, 1.0, 4.0, 2.0, 5.0]
    cycles = rainflow.count_cycles(open_hist, already_reversals=True)
    assert sum(c.count for c in cycles) == pytest.approx((len(open_hist) - 1) / 2.0)


def test_rainflow_turning_points_strips_ramp_and_plateau():
    raw = [0.0, 1.0, 2.0, 3.0, 2.0, 2.0, 1.0, 2.0, 0.0]
    assert rainflow.turning_points(raw) == [0.0, 3.0, 1.0, 2.0, 0.0]


def test_rainflow_miner_one_full_cycle_is_inverse_N():
    A, m = 1.0e12, 3.0
    N = rainflow.basquin_life(100.0, A=A, m=m)
    one = [rainflow.Cycle(100.0, 0.0, 1.0)]
    D1 = rainflow.miner_damage(one, A=A, m=m)
    assert D1 == pytest.approx(1.0 / N, rel=1e-12)


def test_rainflow_miner_is_additive():
    A, m = 1.0e12, 3.0
    one = [rainflow.Cycle(100.0, 0.0, 1.0)]
    D1 = rainflow.miner_damage(one, A=A, m=m)
    D2 = rainflow.miner_damage(one * 2, A=A, m=m)
    assert D2 == pytest.approx(2.0 * D1, rel=1e-12)


def test_rainflow_miner_callable_matches_basquin():
    A, m = 1.0e12, 3.0
    one = [rainflow.Cycle(100.0, 0.0, 1.0)]
    D_basquin = rainflow.miner_damage(one, A=A, m=m)
    D_callable = rainflow.miner_damage(one, sn_curve=lambda s: A * s ** -m)
    assert D_callable == pytest.approx(D_basquin, rel=1e-12)


def test_rainflow_miner_requires_curve_or_coefficients():
    with pytest.raises(ValueError):
        rainflow.miner_damage([rainflow.Cycle(100.0, 0.0, 1.0)])


# --------------------------------------------------------------------------- #
# mac.py
# --------------------------------------------------------------------------- #
def test_mac_identical_is_one():
    v = [0.2, -0.5, 0.7, 0.1]
    assert mac.mac(v, v) == pytest.approx(1.0, abs=1e-12)


def test_mac_orthogonal_is_zero():
    assert mac.mac([1.0, 0.0], [0.0, 3.0]) == pytest.approx(0.0, abs=1e-12)


def test_mac_sign_scale_invariant():
    a = [0.2, -0.5, 0.7, 0.1]
    b = [-2.0 * x for x in a]
    assert mac.mac(a, b) == pytest.approx(1.0, abs=1e-12)


def test_mac_complex_scaled_is_one():
    ca = [1 + 1j, 0.5 - 0.2j, -0.3 + 0.4j]
    cb = [(2 - 1j) * x for x in ca]
    assert mac.mac(ca, cb) == pytest.approx(1.0, abs=1e-12)


def test_mac_complex_orthogonal_is_zero():
    assert mac.mac([1 + 0j, 0 + 0j], [0 + 0j, 1 + 2j]) == pytest.approx(0.0, abs=1e-12)


def test_mac_degenerate_zero_vector_is_zero():
    assert mac.mac([0.0, 0.0], [1.0, 2.0]) == 0.0


def test_mac_near_aligned_high_but_below_one():
    aligned = mac.mac([1.0, 1.0, 1.0], [1.0, 1.0, 0.95])
    assert 0.99 < aligned < 1.0


def test_mac_matrix_automac_diagonal():
    modes = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [1.0, 1.0, 1.0, 1.0],
    ]
    M = mac.mac_matrix(modes, modes)
    for i in range(len(modes)):
        assert M[i][i] == pytest.approx(1.0, abs=1e-12)
    assert M[0][1] == pytest.approx(0.0, abs=1e-12)


def test_mac_matrix_rectangular_pairs_on_diagonal():
    test = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]
    analysis = [[0.99, 0.05, 0.0], [0.0, 1.0, 0.02], [0.0, 0.0, 1.0]]
    X = mac.mac_matrix(test, analysis)
    assert len(X) == 2 and len(X[0]) == 3
    assert X[0][0] > 0.99 and X[1][1] > 0.99
    assert X[0][0] > X[0][2] and X[1][1] > X[1][0]


def test_comac_identical_all_one():
    A = [[1.0, 1.0, 1.0], [1.0, 1.0, 1.0]]
    assert all(c == pytest.approx(1.0, abs=1e-12) for c in mac.comac(A, A))


def test_comac_flags_inconsistent_dof():
    A = [[1.0, 1.0, 1.0], [1.0, 1.0, 1.0]]
    B = [[1.0, 1.0, 1.0], [1.0, 1.0, 0.0]]
    c = mac.comac(A, B)
    assert c[0] == pytest.approx(1.0, abs=1e-12)
    assert c[1] == pytest.approx(1.0, abs=1e-12)
    assert c[2] < 0.99  # the low-amplitude DOF is flagged


def test_comac_signed_detects_inconsistent_sign_flip():
    # DOF 1 is flipped in mode 2 only: signed COMAC cancels (~0); the classic
    # amplitude COMAC is blind (1.0). This is the reviewer's sign/phase regression.
    A = [[1.0, 1.0], [1.0, 1.0]]
    B = [[1.0, 1.0], [1.0, -1.0]]
    assert mac.comac(A, B)[1] < 1e-9
    assert mac.amplitude_comac(A, B)[1] == pytest.approx(1.0, abs=1e-12)
    assert mac.comac(A, B)[0] == pytest.approx(1.0, abs=1e-12)


def test_coordinate_sign_flips_catches_reversed_dof():
    # DOF 1 consistently reversed across every mode: squared COMAC is blind (1.0),
    # the sign-flip helper catches it.
    A = [[1.0, 1.0], [1.0, 1.0]]
    B = [[1.0, -1.0], [1.0, -1.0]]
    assert mac.comac(A, B)[1] == pytest.approx(1.0, abs=1e-12)
    assert mac.coordinate_sign_flips(A, B) == [1]
    assert mac.coordinate_sign_flips(A, A) == []


def test_amplitude_comac_identical_all_one():
    A = [[1.0, 2.0, 3.0], [0.5, 1.0, 1.5]]
    assert all(c == pytest.approx(1.0, abs=1e-12) for c in mac.amplitude_comac(A, A))


def test_mac_length_mismatch_raises():
    with pytest.raises(ValueError):
        mac.mac([1.0, 2.0], [1.0, 2.0, 3.0])


def test_comac_empty_set_raises():
    with pytest.raises(ValueError):
        mac.comac([], [[1.0, 2.0]])


# --------------------------------------------------------------------------- #
# hourglass_check.py
# --------------------------------------------------------------------------- #
def test_hourglass_clean_case_passes():
    ie = [0.0, 10.0, 50.0, 100.0, 100.0]
    hg = [0.0, 0.2, 1.0, 2.0, 2.0]            # ~2% of IE
    te = [100.0, 100.5, 101.0, 100.8, 99.5]   # drift 1.5%
    ke = [0.0, 0.2, 1.0, 2.0, 1.0]            # peak KE/IE 2%
    res = hourglass_check.energy_quality(
        ie, hg, total_energy=te, kinetic_energy=ke, quasi_static=True)
    assert res["verdict"] == "PASS"
    assert res["max_hourglass_internal_pct"] < 5.0


def test_hourglass_15pct_case_fails():
    ie_bad = [0.0, 10.0, 50.0, 100.0]
    hg_bad = [0.0, 1.5, 7.5, 15.0]            # 15% of IE
    res = hourglass_check.energy_quality(ie_bad, hg_bad)
    assert res["verdict"] == "FAIL"
    assert res["max_hourglass_internal_pct"] > 10.0


def test_hourglass_marginal_case_warns():
    ie = [0.0, 100.0, 100.0]
    hg = [0.0, 7.0, 7.0]                       # 7% -> 5-10% acceptable band
    res = hourglass_check.energy_quality(ie, hg)
    assert res["verdict"] == "WARN"
    assert 5.0 <= res["max_hourglass_internal_pct"] <= 10.0


def test_hourglass_energy_drift_fail():
    ie = [10.0, 50.0, 100.0]
    hg = [0.1, 0.5, 1.0]                       # 1% hourglass, fine
    te = [100.0, 105.0, 110.0]                # drift 10% -> FAIL
    res = hourglass_check.energy_quality(ie, hg, total_energy=te)
    assert res["verdict"] == "FAIL"
    assert res["energy_drift_pct"] == pytest.approx(10.0, abs=1e-6)


def test_hourglass_quasi_static_high_ke_fails():
    ie = [10.0, 100.0]
    hg = [0.1, 1.0]
    ke = [5.0, 50.0]                           # KE/IE 50% -> not quasi-static
    res = hourglass_check.energy_quality(ie, hg, kinetic_energy=ke, quasi_static=True)
    assert res["verdict"] == "FAIL"


def test_hourglass_rejects_negative_energy():
    with pytest.raises(ValueError):
        hourglass_check.energy_quality([10.0, -1.0], [0.1, 0.2])


def test_hourglass_rejects_length_mismatch():
    with pytest.raises(ValueError):
        hourglass_check.energy_quality([10.0, 20.0], [0.1])


def test_hourglass_rejects_non_finite_energy():
    with pytest.raises(ValueError):
        hourglass_check.energy_quality([float("inf")], [1000.0])
    with pytest.raises(ValueError):
        hourglass_check.energy_quality([100.0], [float("inf")])


def test_hourglass_zero_internal_energy_never_passes():
    nonzero_hg = hourglass_check.energy_quality([0.0], [1.0])
    assert nonzero_hg["verdict"] == "FAIL"
    assert nonzero_hg["max_hourglass_internal_pct"] is None

    all_zero = hourglass_check.energy_quality([0.0, 0.0], [0.0, 0.0])
    assert all_zero["verdict"] == "INCONCLUSIVE"
    assert all_zero["max_hourglass_internal_pct"] is None


def test_hourglass_quasi_static_requires_kinetic_energy():
    with pytest.raises(ValueError):
        hourglass_check.energy_quality([100.0], [1.0], quasi_static=True)


# --------------------------------------------------------------------------- #
# extract_solver.py
# --------------------------------------------------------------------------- #
def test_extract_ccx_static_and_load_parity(tmp_path):
    dat = tmp_path / "case.dat"
    sta = tmp_path / "case.sta"
    dat.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total force (fx,fy,fz) for set N_FIX and time  0.1000000E+01\n"
        "       -1.000000E-02  2.000000E-02  1.000000E+03\n",
        encoding="utf-8",
    )
    sta.write_text(
        "SUMMARY OF JOB INFORMATION\n"
        "  STEP      INC     ATT  ITRS     TOT TIME     STEP TIME      INC TIME\n"
        "     1          1     1     1  0.100000E+01  0.100000E+01  0.100000E+01\n",
        encoding="utf-8",
    )
    ev = extract_solver.extract_solver_evidence(dat)
    assert ev["solver"] == "CalculiX"
    assert len(ev["primary_artifact"]["sha256"]) == 64
    assert ev["results"]["reactions"][0]["fz"] == pytest.approx(1000.0)
    assert ev["results"]["reactions"][0]["line"] == 4
    assert extract_solver.audit_evidence(ev, expected_load=1000.0)["overall"] == "PASS"
    assert extract_solver.audit_evidence(ev, expected_load=1500.0)["overall"] == "FAIL"


def test_extract_ccx_modal_with_header_only_sta_and_log(tmp_path):
    dat = tmp_path / "modal.dat"
    sta = tmp_path / "modal.sta"
    log = tmp_path / "modal.log"
    dat.write_text(
        "     E I G E N V A L U E   O U T P U T\n"
        "      1   0.3947842E+06   0.6283185E+03   0.1000000E+03   0.0000000E+00\n"
        "     T O T A L   E F F E C T I V E   M A S S\n"
        "          0.2750000E+01   0.2750000E+01   0.2750000E+01   0.10E+00   0.10E+00   0.10E+00\n",
        encoding="utf-8",
    )
    sta.write_text("SUMMARY OF JOB INFORMATION\n  STEP INC ATT ITRS TOT STEP INC\n", encoding="utf-8")
    log.write_text(" Job finished\n", encoding="utf-8")

    ev = extract_solver.extract_solver_evidence(dat)
    assert ev["diagnostics"]["run_completed"] is True
    assert ev["model"]["total_mass"] == pytest.approx(2.75)
    assert ev["results"]["modes_hz"][0]["freq_hz"] == pytest.approx(100.0)
    aud = extract_solver.audit_evidence(ev, cad_mass=2.76, min_freq_hz=80.0)
    assert aud["overall"] == "PASS"


def test_extract_ccx_log_error_fails_closed(tmp_path):
    dat = tmp_path / "bad.dat"
    log = tmp_path / "bad.log"
    dat.write_text(
        " total heat generation for set N_SINK and time  0.1000000E+01\n"
        "       -1.700000E+01\n",
        encoding="utf-8",
    )
    log.write_text(" *ERROR in solve: nonpositive jacobian\n", encoding="utf-8")
    ev = extract_solver.extract_solver_evidence(dat)
    assert ev["diagnostics"]["errors"] == 1
    assert ev["diagnostics"]["run_completed"] is False
    aud = extract_solver.audit_evidence(ev, expected_heat=17.0)
    assert aud["overall"] == "FAIL"


def test_extract_mapdl_separates_multistep_fsum_and_parses_summary(tmp_path):
    out = tmp_path / "solve.out"
    out.write_text(
        " |  Ansys MAPDL 2026 R1  Build 26.1  LINUX x64  |\n"
        "   TOTAL MASS =  10.050\n"
        " SUMMATION POINT= 0.0 0.0 0.0\n"
        " *GET  RFX       FROM  FSUM  ITEM=ITEM FX    VALUE=  100.0\n"
        " SUMMATION POINT= 0.0 0.0 0.0\n"
        " *GET  RFZ       FROM  FSUM  ITEM=ITEM FZ    VALUE= -250.0\n"
        "--- M O D E L   S U M M A R Y --------------------------------------------------\n"
        "Title: Multistep_Test\n"
        "Elements       5000  (all)\n"
        "   Nodes      10000\n"
        "    DOFs      30000\n"
        "Element\n"
        "    Type      Number\n"
        "     187       5000\n"
        " NUMBER OF WARNING MESSAGES ENCOUNTERED=          2\n"
        " NUMBER OF ERROR   MESSAGES ENCOUNTERED=          0\n"
        " |                               RUN COMPLETED                                 |\n",
        encoding="utf-8",
    )
    ev = extract_solver.extract_solver_evidence(out)
    assert ev["solver"] == "Ansys MAPDL"
    assert len(ev["results"]["reactions"]) == 2
    assert ev["results"]["reactions"][0]["fx"] == pytest.approx(100.0)
    assert ev["results"]["reactions"][0]["fz"] == pytest.approx(0.0)
    assert ev["results"]["reactions"][1]["fz"] == pytest.approx(-250.0)
    assert ev["results"]["reactions"][1]["fx"] == pytest.approx(0.0)
    aud = extract_solver.audit_evidence(ev, expected_load=250.0, cad_mass=10.0)
    assert aud["overall"] == "PASS"


def test_extract_mapdl_buckling_and_shape_warnings(tmp_path):
    out = tmp_path / "buckle.out"
    out.write_text(
        " ANTYPE,BUCKLE\n"
        " Element 42 violates shape warning limits.\n"
        " *GET  BF        FROM  ACTI  ITEM=SET  FREQ  VALUE=  6.2500\n"
        " NUMBER OF WARNING MESSAGES ENCOUNTERED=          1\n"
        " NUMBER OF ERROR   MESSAGES ENCOUNTERED=          0\n"
        " |                               RUN COMPLETED                                 |\n",
        encoding="utf-8",
    )
    ev = extract_solver.extract_solver_evidence(out)
    assert ev["diagnostics"]["shape_warnings"] == 1
    assert ev["results"]["buckling_factors"][0]["buckling_factor"] == pytest.approx(6.25)
    assert extract_solver.audit_evidence(ev, min_buckling_sf=5.0)["overall"] == "PASS"
    assert extract_solver.audit_evidence(ev, min_buckling_sf=8.0)["overall"] == "FAIL"


def test_extract_solver_cli_exit_codes_and_json_out(tmp_path):
    dat = tmp_path / "cli.dat"
    log = tmp_path / "cli.log"
    out_json = tmp_path / "ev.json"
    dat.write_text(
        " total force (fx,fy,fz) for set N_FIX and time  0.1000000E+01\n"
        "        0.000000E+00  0.000000E+00  8.000000E+02\n",
        encoding="utf-8",
    )
    log.write_text(" Job finished\n", encoding="utf-8")
    rc_pass = extract_solver.main([str(dat), "--expected-load", "800.0", "--load-component", "fz", "--out", str(out_json)])
    assert rc_pass == 0
    assert out_json.is_file()
    rc_fail = extract_solver.main([str(dat), "--expected-load", "1200.0", "--load-component", "fz"])
    assert rc_fail == 2


def test_extract_mapdl_err_journal_conflict_fails_closed(tmp_path):
    out = tmp_path / "conflict.out"
    err = tmp_path / "conflict.err"
    out.write_text(
        " NUMBER OF WARNING MESSAGES ENCOUNTERED=          1\n"
        " NUMBER OF ERROR   MESSAGES ENCOUNTERED=          0\n"
        " |                               RUN COMPLETED                                 |\n",
        encoding="utf-8",
    )
    err.write_text(" *** ERROR *** fatal failure\n", encoding="utf-8")
    ev = extract_solver.extract_solver_evidence(out)
    assert ev["diagnostics"]["errors"] == 1
    assert ev["diagnostics"]["journal_conflict"] is True
    aud = extract_solver.audit_evidence(ev)
    assert aud["overall"] == "FAIL"


def test_extract_ccx_bare_dat_without_log_or_sta_fails_closed(tmp_path):
    dat = tmp_path / "truncated.dat"
    dat.write_text(
        " total force (fx,fy,fz) for set N_FIX and time  0.1000000E+01\n"
        "        0.000000E+00  0.000000E+00  5.000000E+02\n",
        encoding="utf-8",
    )
    ev = extract_solver.extract_solver_evidence(dat)
    assert ev["diagnostics"]["run_completed"] is False
    assert ev["diagnostics"]["completion_evidence"] == "unverified_missing_log_and_sta"
    assert extract_solver.audit_evidence(ev, expected_load=500.0)["overall"] == "FAIL"


def test_extract_ccx_signed_load_parity_catches_sign_flip(tmp_path):
    dat = tmp_path / "signed.dat"
    log = tmp_path / "signed.log"
    dat.write_text(
        " total force (fx,fy,fz) for set N_FIX and time  0.1000000E+01\n"
        "        0.000000E+00  0.000000E+00 -5.000000E+02\n",
        encoding="utf-8",
    )
    log.write_text(" Job finished\n", encoding="utf-8")
    ev = extract_solver.extract_solver_evidence(dat)
    assert extract_solver.audit_evidence(ev, expected_load=500.0, load_component="fz")["overall"] == "FAIL"
    assert extract_solver.audit_evidence(ev, expected_load=-500.0, load_component="fz")["overall"] == "PASS"
    assert extract_solver.audit_evidence(ev, expected_load=-500.0, load_component="mag")["overall"] == "FAIL"


def test_extract_ccx_heat_balance_sums_multiport_and_checks_sign(tmp_path):
    dat = tmp_path / "thermal.dat"
    log = tmp_path / "thermal.log"
    dat.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N_PORT1 and time  0.1000000E+01\n"
        "        9.000000E+01\n"
        " total heat generation for set N_PORT2 and time  0.1000000E+01\n"
        "       -1.000000E+01\n",
        encoding="utf-8",
    )
    log.write_text(" Job finished\n", encoding="utf-8")
    ev = extract_solver.extract_solver_evidence(dat)
    # Net reaction across both ports is +80 W, which contradicts expected_heat=+10 W (needs -10 W)
    assert extract_solver.audit_evidence(ev, expected_heat=10.0)["overall"] == "FAIL"
    # Targeting N_PORT2 explicitly (-10 W) matches +10 W input, while wrong sign fails
    assert extract_solver.audit_evidence(ev, expected_heat=10.0, heat_set="N_PORT2")["overall"] == "PASS"
    assert extract_solver.audit_evidence(ev, expected_heat=-10.0, heat_set="N_PORT2")["overall"] == "FAIL"


def test_extract_ccx_anisotropic_effective_mass_not_treated_as_total_mass(tmp_path):
    dat = tmp_path / "aniso.dat"
    log = tmp_path / "aniso.log"
    dat.write_text(
        "     T O T A L   E F F E C T I V E   M A S S\n"
        "          0.2000000E+01   0.5000000E+01   0.5000000E+01   0.10E+00   0.10E+00   0.10E+00\n",
        encoding="utf-8",
    )
    log.write_text(" Job finished\n", encoding="utf-8")
    ev = extract_solver.extract_solver_evidence(dat)
    assert ev["model"]["total_mass"] is None
    assert ev["model"]["mass_kind"] == "anisotropic_effective_modal_mass"
    assert extract_solver.audit_evidence(ev, cad_mass=5.0)["overall"] == "FAIL"


def test_mac_tiny_and_huge_amplitudes_do_not_underflow_or_overflow():
    assert mac.mac([1e-100], [1e-100]) == pytest.approx(1.0)
    assert mac.mac([1e160, -2e160], [1e160, -2e160]) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        mac.mac([float("nan"), 1.0], [1.0, 1.0])


def test_rainflow_miner_rejects_negative_and_nonfinite_counts():
    with pytest.raises(ValueError):
        rainflow.miner_damage([rainflow.Cycle(100.0, 0.0, -1.0)], A=1e12, m=3.0)
    with pytest.raises(ValueError):
        rainflow.miner_damage([rainflow.Cycle(100.0, 0.0, float("nan"))], A=1e12, m=3.0)


def test_yplus_rejects_nan_and_inf():
    with pytest.raises(ValueError):
        yplus.estimate_first_cell(float("nan"), 50.0, 1.0, 1.225, 1.81e-5)
    with pytest.raises(ValueError):
        yplus.estimate_first_cell(1.0, float("inf"), 1.0, 1.225, 1.81e-5)


# --------------------------------------------------------------------------- #
# Triad 1.0 contract: triad_envelope.v1, femis.quantity.v1, multi-step heat,
# load_drift_vs_gci_check, gci envelope, and working_clearance_fem.v1
# --------------------------------------------------------------------------- #
def test_triad_envelope_builder_and_version_sync():
    import json

    repo_root = Path(__file__).resolve().parent.parent
    sidx = json.loads((repo_root / "skills_index.json").read_text(encoding="utf-8"))
    assert units_check.TOOL_VERSION == sidx["version"]

    sha_in = "a" * 64
    sha_cad = "B" * 64
    env = units_check.build_triad_envelope(
        check_type="solver_evidence",
        status="PASS",
        input_sha256=sha_in,
        cad_sha256=sha_cad,
        revision="Rev B",
        modes_checked=["cryo_4K_70K", "cryo_4K_70K"],
        checked_items=["solver_health", "load_parity"],
        skipped_checks=["buckling_margin"],
        open_limitations=[],
    )
    assert env["schema"] == "triad_envelope.v1"
    assert env["tool"] == "femis"
    assert env["tool_version"] == sidx["version"]
    assert env["check_type"] == "solver_evidence"
    assert env["cad_sha256"] == "b" * 64
    assert env["modes_checked"] == ["cryo_4K_70K"]
    assert env["status"] == "PASS"

    with pytest.raises(ValueError):
        units_check.build_triad_envelope(
            check_type="ssot_bom", status="PASS", input_sha256=sha_in, checked_items=["x"]
        )
    with pytest.raises(ValueError):
        units_check.build_triad_envelope(
            check_type="solver_evidence", status="APPROVED", input_sha256=sha_in, checked_items=["x"]
        )
    with pytest.raises(ValueError):
        units_check.build_triad_envelope(
            check_type="solver_evidence", status="PASS", input_sha256="not-a-sha", checked_items=["x"]
        )
    with pytest.raises(ValueError):
        units_check.build_triad_envelope(
            check_type="solver_evidence", status="PASS", input_sha256=sha_in, checked_items="solver_health"
        )


def test_extract_solver_triad_envelope_and_top_level_status(tmp_path, capsys):
    import json

    dat = tmp_path / "case.dat"
    log = tmp_path / "case.log"
    out_json = tmp_path / "report.json"
    cad_sha = "c" * 64
    dat.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total force (fx,fy,fz) for set N_FIX and time  0.1000000E+01\n"
        "        0.000000E+00  0.000000E+00  1.285829E+03\n",
        encoding="utf-8",
    )
    log.write_text(" Job finished\n", encoding="utf-8")

    rc = extract_solver.main([
        str(dat),
        "--expected-load", "1285.829",
        "--load-component", "fz",
        "--mode", "vacuum_1bar",
        "--revision", "Rev 3",
        "--cad-sha256", cad_sha,
        "--purpose", "absolute_accuracy",
        "--unit-system", "SI-m",
        "--out", str(out_json),
        "--json",
    ])
    assert rc == 0
    stdout_payload = json.loads(capsys.readouterr().out)
    file_payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert stdout_payload == file_payload
    assert stdout_payload["status"] == "PASS"
    assert stdout_payload["audit"]["overall"] == "PASS"

    env = stdout_payload["triad_envelope"]
    assert env["schema"] == "triad_envelope.v1"
    assert env["tool"] == "femis"
    assert env["check_type"] == "solver_evidence"
    assert env["status"] == "PASS"
    assert env["revision"] == "Rev 3"
    assert env["cad_sha256"] == cad_sha
    assert env["input_sha256"] == stdout_payload["evidence"]["primary_artifact"]["sha256"]
    assert env["modes_checked"] == ["vacuum_1bar"]
    assert "solver_health" in env["checked_items"]
    assert "load_parity" in env["checked_items"]
    assert "heat_balance" in env["skipped_checks"]

    # Failing audit emits top-level FAIL and matching envelope FAIL.
    rc_fail = extract_solver.main([str(dat), "--expected-load", "5000.0", "--json"])
    fail_payload = json.loads(capsys.readouterr().out)
    assert rc_fail == 2
    assert fail_payload["status"] == "FAIL"
    assert fail_payload["triad_envelope"]["status"] == "FAIL"

    # Bad --cad-sha256 fails closed with USAGE_ERROR.
    rc_bad = extract_solver.main([str(dat), "--cad-sha256", "xyz", "--json"])
    bad_payload = json.loads(capsys.readouterr().out)
    assert rc_bad == 2
    assert bad_payload["status"] == "USAGE_ERROR"


def test_extract_solver_quantities_v1_schema_and_qualification(tmp_path):
    dat = tmp_path / "full.dat"
    inp = tmp_path / "full.inp"
    log = tmp_path / "full.log"
    cad_sha = "d" * 64
    inp.write_text("*NODE\n1, 0, 0, 0\n*ELEMENT, TYPE=C3D10\n1, 1,1,1,1,1,1,1,1,1,1\n", encoding="utf-8")
    dat.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total force (fx,fy,fz) for set N_FIX and time  0.1000000E+01\n"
        "        1.000000E+01 -2.000000E+01  1.285829E+03\n"
        " total heat generation for set N_SINK and time  0.1000000E+01\n"
        "       -1.700000E+01\n"
        " temperatures for set N_ALL and time  0.1000000E+01\n"
        "      1  4.200000E+00\n"
        "      2  6.850000E+01\n"
        "     E I G E N V A L U E   O U T P U T\n"
        "      1   0.3947842E+06   0.6283185E+03   0.1000000E+03   0.0000000E+00\n"
        "     B U C K L I N G   F A C T O R   O U T P U T\n"
        "      1   4.250000E+00\n"
        "     T O T A L   E F F E C T I V E   M A S S\n"
        "          0.5000000E+01   0.5000000E+01   0.5000000E+01   0.1E+00   0.1E+00   0.1E+00\n",
        encoding="utf-8",
    )
    log.write_text(" Job finished\n", encoding="utf-8")

    ev = extract_solver.extract_solver_evidence(
        dat, mode="cryo_4K_70K", cad_sha256=cad_sha, purpose="absolute_accuracy", unit_system="SI-m"
    )
    qmap = {q["quantity_id"]: q for q in ev["quantities"]}
    expected_ids = {
        "reaction_fx_N_FIX", "reaction_fy_N_FIX", "reaction_fz_N_FIX", "reaction_mag_N_FIX",
        "heat_flow_net", "mode_1_hz", "buckling_factor_1", "total_mass", "temp_min", "temp_max",
    }
    assert expected_ids.issubset(qmap.keys())
    required_keys = {
        "schema", "quantity_id", "physical_meaning", "value", "unit", "location",
        "mode", "step", "increment", "time", "method", "purpose", "uncertainty",
        "load_drift_rel", "sensitivity_margin_note", "source_ref", "source_sha256",
        "cad_sha256", "mesh_sha256", "provenance", "status",
    }
    for q in ev["quantities"]:
        assert required_keys.issubset(q.keys())
        assert q["schema"] == "femis.quantity.v1"
        assert q["provenance"] == "computed_solver"
        assert q["status"] == "DIAGNOSTIC"
        assert q["cad_sha256"] == cad_sha
        assert q["mesh_sha256"] == ev["siblings"]["inp"]["sha256"]
        assert q["source_sha256"] == ev["primary_artifact"]["sha256"]
        assert set(q["uncertainty"].keys()) == {"kind", "half_width", "unit", "coverage_factor"}

    assert qmap["reaction_fz_N_FIX"]["unit"] == "N"
    assert qmap["reaction_fz_N_FIX"]["source_ref"] == "full.dat:4"
    assert qmap["heat_flow_net"]["unit"] == "W"
    assert qmap["mode_1_hz"]["unit"] == "Hz"
    assert qmap["buckling_factor_1"]["unit"] == "dimensionless"
    assert qmap["total_mass"]["unit"] == "kg"
    assert qmap["temp_min"]["value"] == pytest.approx(4.2) and qmap["temp_min"]["unit"] == "K"
    assert qmap["temp_max"]["value"] == pytest.approx(68.5) and qmap["temp_max"]["unit"] == "K"

    # Qualification promotes ONLY when all gates pass; agent_assumption always blocks.
    q_ok = extract_solver.qualify_quantity(
        qmap["temp_max"],
        solver_health_passed=True,
        balance_passed=True,
        load_drift_passed=True,
        fixed_location_verified=True,
        physical_basis_verified=True,
        gci_passed=True,
        uncertainty_half_width=0.5,
        coverage_factor=1.25,
        load_drift_rel=0.0002,
    )
    assert q_ok["status"] == "QUALIFIED"
    assert q_ok["uncertainty"]["half_width"] == pytest.approx(0.5)

    q_agent = dict(qmap["temp_max"], provenance="agent_assumption")
    q_blocked = extract_solver.qualify_quantity(
        q_agent,
        solver_health_passed=True,
        balance_passed=True,
        load_drift_passed=True,
        fixed_location_verified=True,
        physical_basis_verified=True,
        gci_passed=True,
        uncertainty_half_width=0.5,
    )
    assert q_blocked["status"] == "DIAGNOSTIC"

    # Without unit_system declared, units stay solver_native and cannot qualify.
    ev_nounit = extract_solver.extract_solver_evidence(dat, cad_sha256=cad_sha)
    t_raw = [q for q in ev_nounit["quantities"] if q["quantity_id"] == "temp_max"][0]
    assert t_raw["unit"] == "solver_native"
    t_no_q = extract_solver.qualify_quantity(
        t_raw,
        solver_health_passed=True,
        balance_passed=True,
        load_drift_passed=True,
        fixed_location_verified=True,
        physical_basis_verified=True,
        gci_passed=True,
        uncertainty_half_width=0.5,
    )
    assert t_no_q["status"] == "DIAGNOSTIC"


def test_extract_solver_multistep_heat_balance_never_sums_across_steps_or_times(tmp_path):
    # Case A: clean 2-step transient where both ports appear in both steps.
    dat_ok = tmp_path / "transient_ok.dat"
    log_ok = tmp_path / "transient_ok.log"
    dat_ok.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N_HOT and time  0.5000000E+00\n"
        "        5.000000E+00\n"
        " total heat generation for set N_COLD and time  0.5000000E+00\n"
        "       -1.200000E+01\n"
        "                        S T E P       2\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N_HOT and time  0.1000000E+01\n"
        "        3.000000E+00\n"
        " total heat generation for set N_COLD and time  0.1000000E+01\n"
        "       -2.000000E+01\n",
        encoding="utf-8",
    )
    log_ok.write_text(" Job finished\n", encoding="utf-8")
    ev_ok = extract_solver.extract_solver_evidence(dat_ok, unit_system="SI-m")
    by_step = ev_ok["results"]["heat_balance_by_step"]
    assert len(by_step) == 2
    assert by_step[0]["step"] == 1 and by_step[0]["time"] == pytest.approx(0.5)
    assert by_step[0]["net_heat_flow"] == pytest.approx(-7.0)
    assert by_step[1]["step"] == 2 and by_step[1]["time"] == pytest.approx(1.0)
    assert by_step[1]["net_heat_flow"] == pytest.approx(-17.0)
    assert ev_ok["diagnostics"]["heat_time_mismatch"] is False
    # Audit evaluates ONLY final (step=2, inc=1, time=1.0) -> -17 W matches +17 W input.
    assert extract_solver.audit_evidence(ev_ok, expected_heat=17.0)["overall"] == "PASS"
    assert extract_solver.audit_evidence(ev_ok, expected_heat=24.0)["overall"] == "FAIL"

    # Case B: mismatched timestamps inside the same (step, increment) with split ports -> FAIL closed!
    dat_bad = tmp_path / "mismatch_time.dat"
    log_bad = tmp_path / "mismatch_time.log"
    dat_bad.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N_HOT and time  0.5000000E+00\n"
        "        3.000000E+00\n"
        " total heat generation for set N_COLD and time  0.1000000E+01\n"
        "       -2.000000E+01\n",
        encoding="utf-8",
    )
    log_bad.write_text(" Job finished\n", encoding="utf-8")
    ev_bad = extract_solver.extract_solver_evidence(dat_bad, unit_system="SI-m")
    assert len(ev_bad["results"]["heat_balance_by_step"]) == 2
    assert ev_bad["diagnostics"]["heat_time_mismatch"] is True
    assert len(ev_bad["diagnostics"]["heat_time_diagnostics"]) >= 1
    aud_bad = extract_solver.audit_evidence(ev_bad, expected_heat=17.0)
    assert aud_bad["overall"] == "FAIL"
    assert any("mismatched steps/times" in c["detail"] for c in aud_bad["checks"])

    # Case C: MAPDL multi-load-step heat flows separated strictly by (LOAD STEP, SUBSTEP, TIME).
    out_m = tmp_path / "thermal_mapdl.out"
    out_m.write_text(
        " SET COMMAND GOT LOAD STEP=     1  SUBSTEP=     1  CUMULATIVE ITERATION=     1\n"
        "   TIME/FREQUENCY=  0.50000\n"
        " *GET  Q1        FROM  FSUM  ITEM=ITEM HEAT  VALUE=  -8.0000\n"
        " SET COMMAND GOT LOAD STEP=     2  SUBSTEP=     1  CUMULATIVE ITERATION=     2\n"
        "   TIME/FREQUENCY=  1.0000\n"
        " *GET  Q2        FROM  FSUM  ITEM=ITEM HEAT  VALUE=  -17.0000\n"
        " NUMBER OF ERROR   MESSAGES ENCOUNTERED=          0\n"
        " |                               RUN COMPLETED                                 |\n",
        encoding="utf-8",
    )
    ev_m = extract_solver.extract_solver_evidence(out_m, unit_system="SI-m")
    assert len(ev_m["results"]["heat_balance_by_step"]) == 2
    assert ev_m["results"]["heat_balance_by_step"][-1]["net_heat_flow"] == pytest.approx(-17.0)
    # Without --expected-ports, single unnamed MAPDL FSUM is local_observation and cannot close global heat_balance (F1).
    assert extract_solver.audit_evidence(ev_m, expected_heat=17.0)["overall"] == "INCONCLUSIVE"
    assert extract_solver.audit_evidence(ev_m, expected_heat=17.0, expected_ports=["Q2"])["overall"] == "PASS"


def test_units_load_drift_vs_gci_check_fake_convergence_and_margin():
    from decimal import Decimal

    # Clean case: tiny load drift (0.05%), GCI 1.0%, fine change 0.8%, margin OK.
    ok = units_check.load_drift_vs_gci_check(
        0.0005, 1.0, qoi_change_21_pct=0.8, qoi_value=65.0, limit=70.0, op="<=", mode="cryo_4K_70K"
    )
    assert ok["status"] == "PASS"
    assert ok["drift_contaminated"] is False
    assert ok["margin_passed"] is True
    assert ok["blocks_qualification"] is False
    assert ok["claim_status"] == "DIAGNOSTIC"  # single gate never auto-promotes to QUALIFIED
    assert ok["triad_envelope"]["check_type"] == "units_parity"
    assert ok["triad_envelope"]["status"] == "PASS"

    # Fake convergence: 0.8% load drift vs 0.8% fine-pair QoI change -> FAIL / DIAGNOSTIC.
    fake = units_check.load_drift_vs_gci_check(0.008, 1.0, qoi_change_21_pct=0.8)
    assert fake["status"] == "FAIL"
    assert fake["claim_status"] == "DIAGNOSTIC"
    assert fake["drift_contaminated"] is True
    assert fake["blocks_qualification"] is True
    assert fake["triad_envelope"]["status"] == "FAIL"

    # Nonlinear sensitivity amplification (S=3): 0.1% load drift -> 0.3% QoI drift >= 20% of 1.0% GCI.
    sens_fail = units_check.load_drift_vs_gci_check(0.001, 1.0, load_sensitivity=3.0)
    assert sens_fail["status"] == "FAIL"
    assert sens_fail["drift_contaminated"] is True

    # Nominal passes (69 <= 70), but value + uncertainty (69 + 1.38 + ...) > 70 -> FAIL / DIAGNOSTIC.
    margin_fail = units_check.load_drift_vs_gci_check(
        0.0005, 2.0, qoi_value=69.0, limit=70.0, op="<="
    )
    assert margin_fail["drift_contaminated"] is False
    assert margin_fail["margin_passed"] is False
    assert margin_fail["status"] == "FAIL"
    assert margin_fail["claim_status"] == "DIAGNOSTIC"

    # Exact Fraction boundary: 68 + 1.36 + 0.068 + 0.572 == 70.0 <= 70.0 -> PASS; limit 69.9999 -> FAIL.
    b_ok = units_check.load_drift_vs_gci_check(
        Decimal("0.001"), Decimal("2.0"),
        qoi_value=Decimal("68.0"), limit=Decimal("70.0"),
        u_other_abs=Decimal("0.572"),
    )
    assert b_ok["status"] == "PASS" and b_ok["margin_abs"] == pytest.approx(0.0)
    b_fail = units_check.load_drift_vs_gci_check(
        Decimal("0.001"), Decimal("2.0"),
        qoi_value=Decimal("68.0"), limit=Decimal("69.999999"),
        u_other_abs=Decimal("0.572"),
    )
    assert b_fail["status"] == "FAIL" and b_fail["margin_passed"] is False

    # Lower-bound check (op=">="), e.g. minimum clearance / buckling factor.
    lb_ok = units_check.load_drift_vs_gci_check(0.0005, 1.0, qoi_value=5.0, limit=4.5, op=">=")
    assert lb_ok["status"] == "PASS"
    lb_fail = units_check.load_drift_vs_gci_check(0.0005, 2.0, qoi_value=4.55, limit=4.5, op=">=")
    assert lb_fail["status"] == "FAIL"

    # Zero QoI requires explicit gci_fine_abs (and u_load_abs when drift > 0).
    z_ok = units_check.load_drift_vs_gci_check(
        0.0, 1.0, qoi_value=0.0, limit=1.0, gci_fine_abs=0.5
    )
    assert z_ok["status"] == "PASS"
    with pytest.raises(ValueError):
        units_check.load_drift_vs_gci_check(0.0, 1.0, qoi_value=0.0, limit=1.0)
    with pytest.raises(ValueError):
        units_check.load_drift_vs_gci_check(-0.01, 1.0)
    with pytest.raises(ValueError):
        units_check.load_drift_vs_gci_check(0.001, 0.0)
    with pytest.raises(ValueError):
        units_check.load_drift_vs_gci_check(0.001, 1.0, qoi_value=10.0, limit=20.0, op="<")


def test_gci_json_emits_triad_envelope_v1(capsys):
    import json

    cad_sha = "e" * 64
    rc = gci.main([
        "1", "100.1", "2", "100.4", "4", "101.6",
        "--formal-order", "2",
        "--mode", "cryo_4K_70K",
        "--revision", "Rev B",
        "--cad-sha256", cad_sha,
        "--json",
    ])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["status"] == "PASS"
    env = payload["triad_envelope"]
    assert env["schema"] == "triad_envelope.v1"
    assert env["tool"] == "femis"
    assert env["check_type"] == "gci_convergence"
    assert env["status"] == payload["status"] == "PASS"
    assert env["cad_sha256"] == cad_sha
    assert env["revision"] == "Rev B"
    assert env["modes_checked"] == ["cryo_4K_70K"]
    assert len(env["input_sha256"]) == 64
    assert "formal_order_corroboration" in env["checked_items"]
    assert "four_grid_corroboration" in env["skipped_checks"]

    # Reject bad --cad-sha256 cleanly.
    rc_bad = gci.main(["1", "100.1", "2", "100.4", "4", "101.6", "--cad-sha256", "bad", "--json"])
    bad_p = json.loads(capsys.readouterr().out)
    assert rc_bad == 2 and bad_p["status"] == "ERROR"


def test_clearance_evidence_working_clearance_fem_v1_and_agent_assumption_block(tmp_path, capsys):
    import json

    cad_sha = "1" * 64
    sol_sha = "2" * 64

    # All 4 allowed uncertainty_kind values accepted.
    for ukind in ("gci_bound", "sensitivity_bound", "statistical_ci", "interval_bound"):
        rec = clearance_evidence.build_working_clearance_fem(
            clearance_id="shield_s1_to_vessel_radial",
            cad_sha256=cad_sha,
            solver_sha256=sol_sha,
            mode="cryo_4K_70K",
            group_a=["Shield_S1"],
            group_b=["Vacuum_Vessel"],
            analysis_kind="thermo_mechanical",
            dg_thermal_um=650,
            dg_mech_um=150,
            u_num_um=100,
            uncertainty_kind=ukind,
            revision="Rev B",
            qualified=True,
        )
        assert rec["schema"] == "working_clearance_fem.v1"
        assert rec["status"] == "QUALIFIED"
        assert rec["group_a"] == ["Shield_S1"]
        assert rec["group_b"] == ["Vacuum_Vessel"]
        assert rec["analysis_kind"] == "thermo_mechanical"
        assert rec["triad_envelope"]["check_type"] == "working_clearance_fem"
        assert rec["triad_envelope"]["status"] == "QUALIFIED"
        clearance_evidence.validate_working_clearance_fem(rec)

    # agent_assumption on ANY parameter MUST block QUALIFIED -> DIAGNOSTIC!
    for bad_key in ("dg_thermal_um", "dg_mech_um", "u_num_um"):
        prov = {
            "dg_thermal_um": "computed_solver",
            "dg_mech_um": "computed_solver",
            "u_num_um": "computed_solver",
        }
        prov[bad_key] = "agent_assumption"
        blocked = clearance_evidence.build_working_clearance_fem(
            clearance_id="shield_s1_to_vessel_radial",
            cad_sha256=cad_sha,
            solver_sha256=sol_sha,
            mode="cryo_4K_70K",
            group_a=["Shield_S1"],
            group_b=["Vacuum_Vessel"],
            analysis_kind="thermo_mechanical",
            dg_thermal_um=650,
            dg_mech_um=150,
            u_num_um=100,
            uncertainty_kind="gci_bound",
            provenance=prov,
            revision="Rev B",
            qualified=True,
        )
        assert blocked["status"] == "DIAGNOSTIC"
        assert blocked["triad_envelope"]["status"] == "DIAGNOSTIC"
        assert any("agent_assumption" in x for x in blocked["triad_envelope"]["open_limitations"])
        clearance_evidence.validate_working_clearance_fem(blocked)

        # Forging status="QUALIFIED" on an agent_assumption record fails validator!
        forged = json.loads(json.dumps(blocked))
        forged["status"] = "QUALIFIED"
        forged["triad_envelope"]["status"] = "QUALIFIED"
        with pytest.raises(ValueError):
            clearance_evidence.validate_working_clearance_fem(forged)

    # gci_bound with u_num_um == 0 blocks QUALIFIED; load_drift_contaminated blocks QUALIFIED.
    zero_u = clearance_evidence.build_working_clearance_fem(
        clearance_id="gap1", cad_sha256=cad_sha, solver_sha256=sol_sha,
        mode="cryo", group_a=["A"], group_b=["B"], analysis_kind="thermo_mechanical",
        dg_thermal_um=100, dg_mech_um=50, u_num_um=0,
        uncertainty_kind="gci_bound", revision="Rev B", qualified=True,
    )
    assert zero_u["status"] == "DIAGNOSTIC"
    drift_blk = clearance_evidence.build_working_clearance_fem(
        clearance_id="gap1", cad_sha256=cad_sha, solver_sha256=sol_sha,
        mode="cryo", group_a=["A"], group_b=["B"], analysis_kind="thermo_mechanical",
        dg_thermal_um=100, dg_mech_um=50, u_num_um=10,
        uncertainty_kind="gci_bound", revision="Rev B", qualified=True, load_drift_contaminated=True,
    )
    assert drift_blk["status"] == "DIAGNOSTIC"

    # Reject non-int, bool, negative, invalid uncertainty_kind, invalid hash.
    with pytest.raises(ValueError):
        clearance_evidence.build_working_clearance_fem(
            clearance_id="gap1", cad_sha256=cad_sha, solver_sha256=sol_sha,
            mode="cryo", group_a=["A"], group_b=["B"], analysis_kind="thermo_mechanical",
            dg_thermal_um=-1, dg_mech_um=0, u_num_um=10,
        )
    with pytest.raises(ValueError):
        clearance_evidence.build_working_clearance_fem(
            clearance_id="gap1", cad_sha256=cad_sha, solver_sha256=sol_sha,
            mode="cryo", group_a=["A"], group_b=["B"], analysis_kind="thermo_mechanical",
            dg_thermal_um=10.5, dg_mech_um=0, u_num_um=10,  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        clearance_evidence.build_working_clearance_fem(
            clearance_id="gap1", cad_sha256=cad_sha, solver_sha256=sol_sha,
            mode="cryo", group_a=["A"], group_b=["B"], analysis_kind="thermo_mechanical",
            dg_thermal_um=True, dg_mech_um=0, u_num_um=10,  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        clearance_evidence.build_working_clearance_fem(
            clearance_id="gap1", cad_sha256=cad_sha, solver_sha256=sol_sha,
            mode="cryo", group_a=["A"], group_b=["B"], analysis_kind="thermo_mechanical",
            dg_thermal_um=10, dg_mech_um=0, u_num_um=10,
            uncertainty_kind="empirical_spread",
        )

    # CLI hashing from files + fail-closed exit 2 when --qualified is downgraded.
    cad_f = tmp_path / "model.step"
    sol_f = tmp_path / "solve.dat"
    out_f = tmp_path / "clearance.json"
    cad_f.write_text("ISO-10303-21;\n", encoding="utf-8")
    sol_f.write_text("STEP 1\n", encoding="utf-8")

    rc_ok = clearance_evidence.main([
        "--clearance-id", "shield_s1_to_vessel_radial",
        "--mode", "cryo_4K_70K",
        "--group-a", "Shield_S1",
        "--group-b", "Vacuum_Vessel",
        "--analysis-kind", "thermo_mechanical",
        "--cad-file", str(cad_f),
        "--solver-file", str(sol_f),
        "--dg-thermal-um", "650",
        "--dg-mech-um", "150",
        "--u-num-um", "100",
        "--uncertainty-kind", "gci_bound",
        "--revision", "Rev B",
        "--qualified",
        "--out", str(out_f),
        "--json",
    ])
    cli_ok = json.loads(capsys.readouterr().out)
    assert rc_ok == 0
    assert cli_ok["status"] == "QUALIFIED"
    assert out_f.is_file()

    rc_block = clearance_evidence.main([
        "--clearance-id", "shield_s1_to_vessel_radial",
        "--mode", "cryo_4K_70K",
        "--group-a", "Shield_S1",
        "--group-b", "Vacuum_Vessel",
        "--analysis-kind", "thermo_mechanical",
        "--cad-file", str(cad_f),
        "--solver-file", str(sol_f),
        "--dg-thermal-um", "650",
        "--dg-mech-um", "150",
        "--u-num-um", "100",
        "--prov-mech", "agent_assumption",
        "--revision", "Rev B",
        "--qualified",
        "--json",
    ])
    cli_block = json.loads(capsys.readouterr().out)
    assert rc_block == 2
    assert cli_block["status"] == "DIAGNOSTIC"


# --------------------------------------------------------------------------- #
# Adversarial regressions (GPT-6.3-Astra P0/P1 audit findings)
# --------------------------------------------------------------------------- #
def test_astra_p0_1_canonical_envelope_statuses_and_usage_error_envelopes(tmp_path, capsys):
    import json

    # Strict §3 status enum excludes REJECT and MARGINAL.
    sha = "a" * 64
    for bad_st in ("REJECT", "MARGINAL", "ERROR"):
        with pytest.raises(ValueError):
            units_check.build_triad_envelope(
                check_type="gci_convergence", status=bad_st, input_sha256=sha, checked_items=["x"]
            )

    # GCI REJECT -> envelope status FAIL (legacy top-level preserved; --canonical-status normalizes both).
    rc_rej = gci.main(["1", "100", "2", "101", "4", "100", "--json"])
    p_rej = json.loads(capsys.readouterr().out)
    assert rc_rej == 2 and p_rej["status"] == "REJECT"
    assert p_rej["canonical_status"] == "FAIL" and p_rej["triad_envelope"]["status"] == "FAIL"

    rc_can = gci.main(["1", "100", "2", "101", "4", "100", "--canonical-status", "--json"])
    p_can = json.loads(capsys.readouterr().out)
    assert rc_can == 2 and p_can["status"] == "FAIL" and p_can["triad_envelope"]["status"] == "FAIL"

    # GCI MARGINAL -> envelope status WARN.
    rc_mar = gci.main(["1", "100.1", "2", "100.4", "4", "101.6", "--formal-order", "1", "--json"])
    p_mar = json.loads(capsys.readouterr().out)
    assert rc_mar == 3 and p_mar["status"] == "MARGINAL" and p_mar["triad_envelope"]["status"] == "WARN"

    # GCI zero-signal INCONCLUSIVE does not claim observed_order_p or formal_order_corroboration checked.
    rc_inc = gci.main(["1", "1", "2", "1", "4", "1", "--formal-order", "2", "--json"])
    p_inc = json.loads(capsys.readouterr().out)
    assert rc_inc == 1 and p_inc["triad_envelope"]["status"] == "INCONCLUSIVE"
    assert "observed_order_p" in p_inc["triad_envelope"]["skipped_checks"]
    assert "formal_order_corroboration" in p_inc["triad_envelope"]["skipped_checks"]

    # GCI CLI error emits valid triad_envelope with USAGE_ERROR, and rejects option-as-value.
    for bad_argv in (
        ["1", "1", "2", "2", "4", "6", "--json", "--json"],
        ["1", "100.1", "2", "100.4", "4", "101.6", "--mode", "--json"],
        ["1", "100.1", "2", "100.4", "4", "101.6", "--mode", "--mode", "--json"],
    ):
        rc_e = gci.main(bad_argv)
        pe = json.loads(capsys.readouterr().out)
        assert rc_e == 2
        assert pe["triad_envelope"]["schema"] == "triad_envelope.v1"
        assert pe["triad_envelope"]["status"] == "USAGE_ERROR"

    # extract_solver.py and clearance_evidence.py emit triad_envelope on USAGE_ERROR.
    dat = tmp_path / "ok.dat"
    dat.write_text("S T E P 1\n", encoding="utf-8")
    assert extract_solver.main([str(dat), "--cad-sha256", "bad", "--json"]) == 2
    es_err = json.loads(capsys.readouterr().out)
    assert es_err["status"] == "USAGE_ERROR" and es_err["triad_envelope"]["status"] == "USAGE_ERROR"

    assert clearance_evidence.main([
        "--clearance-id", "c1", "--mode", "m1",
        "--group-a", "A", "--group-b", "B", "--analysis-kind", "thermo_mechanical",
        "--cad-sha256", "bad", "--solver-sha256", sha,
        "--dg-thermal-um", "10", "--dg-mech-um", "5", "--u-num-um", "2", "--json",
    ]) == 2
    cl_err = json.loads(capsys.readouterr().out)
    assert cl_err["status"] == "USAGE_ERROR" and cl_err["triad_envelope"]["status"] == "USAGE_ERROR"


def test_astra_p0_2_and_p0_8_mapdl_inline_time_reset_and_fsum_grouping(tmp_path):
    # Inline TIME= on LOAD STEP line separates snapshots cleanly (never sums -8 + -9 = -17!).
    out = tmp_path / "inline_time.out"
    out.write_text(
        " LOAD STEP=1 SUBSTEP=1 TIME=1\n"
        " *GET Q FROM FSUM ITEM=ITEM HEAT VALUE= -8\n"
        " *GET RFX FROM FSUM ITEM=ITEM FX VALUE= 100\n"
        " LOAD STEP=1 SUBSTEP=1 TIME=2\n"
        " *GET Q FROM FSUM ITEM=ITEM HEAT VALUE= -9\n"
        " *GET RFX FROM FSUM ITEM=ITEM FX VALUE= 200\n"
        " NUMBER OF ERROR MESSAGES ENCOUNTERED= 0\n"
        " | RUN COMPLETED |\n",
        encoding="utf-8",
    )
    ev = extract_solver.extract_solver_evidence(out, unit_system="SI-m")
    assert len(ev["results"]["heat_balance_by_step"]) == 2
    assert extract_solver.audit_evidence(ev, expected_heat=17.0, expected_ports=["Q"])["overall"] == "FAIL"
    assert extract_solver.audit_evidence(ev, expected_heat=9.0, expected_ports=["Q"])["overall"] == "PASS"
    assert extract_solver.audit_evidence(ev, expected_heat=9.0)["overall"] == "INCONCLUSIVE"
    assert extract_solver.audit_evidence(ev, expected_load=300.0, load_component="fx")["overall"] == "FAIL"
    assert extract_solver.audit_evidence(ev, expected_load=200.0, load_component="fx")["overall"] == "PASS"

    # Malformed TIME=NaN fails closed (never silently inherits previous timestamp).
    out_nan = tmp_path / "nan_time.out"
    out_nan.write_text(
        " LOAD STEP=1 SUBSTEP=1 TIME=1\n"
        " *GET Q FROM FSUM ITEM=ITEM HEAT VALUE= -8\n"
        " LOAD STEP=1 SUBSTEP=1 TIME=NaN\n"
        " *GET Q FROM FSUM ITEM=ITEM HEAT VALUE= -9\n"
        " NUMBER OF ERROR MESSAGES ENCOUNTERED= 0\n"
        " | RUN COMPLETED |\n",
        encoding="utf-8",
    )
    ev_nan = extract_solver.extract_solver_evidence(out_nan, unit_system="SI-m")
    assert ev_nan["diagnostics"]["parse_errors"] >= 1
    assert ev_nan["diagnostics"]["run_completed"] is False
    assert extract_solver.audit_evidence(ev_nan, expected_heat=9.0)["overall"] == "FAIL"

    # P0-8 compatibility: repeated identical TIME=1 between FX=3 and FY=4 keeps ONE coherent reaction (mag=5).
    out_grp = tmp_path / "same_time.out"
    out_grp.write_text(
        " LOAD STEP=1 SUBSTEP=1 TIME=1\n"
        " *GET RFX FROM FSUM ITEM=ITEM FX VALUE= 3.0\n"
        " TIME= 1.0\n"
        " *GET RFY FROM FSUM ITEM=ITEM FY VALUE= 4.0\n"
        " NUMBER OF ERROR MESSAGES ENCOUNTERED= 0\n"
        " | RUN COMPLETED |\n",
        encoding="utf-8",
    )
    ev_grp = extract_solver.extract_solver_evidence(out_grp, unit_system="SI-m")
    assert len(ev_grp["results"]["reactions"]) == 1
    assert ev_grp["results"]["reactions"][0]["magnitude"] == pytest.approx(5.0)
    assert extract_solver.audit_evidence(ev_grp, expected_load=5.0)["overall"] == "PASS"


def test_astra_p0_3_duplicate_ports_nan_records_and_interleaved_snapshots(tmp_path):
    # 1. Duplicate port in same snapshot -> FAIL closed (never double-count -8.5 + -8.5 = -17).
    dat_dup = tmp_path / "dup.dat"
    log_dup = tmp_path / "dup.log"
    dat_dup.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N_SINK and time  0.1000000E+01\n"
        "       -8.500000E+00\n"
        " total heat generation for set N_SINK and time  0.1000000E+01\n"
        "       -8.500000E+00\n",
        encoding="utf-8",
    )
    log_dup.write_text(" Job finished\n", encoding="utf-8")
    ev_dup = extract_solver.extract_solver_evidence(dat_dup, unit_system="SI-m")
    assert ev_dup["diagnostics"]["heat_time_mismatch"] is True
    assert extract_solver.audit_evidence(ev_dup, expected_heat=17.0)["overall"] == "FAIL"
    assert extract_solver.audit_evidence(ev_dup, expected_heat=17.0, heat_set="N_SINK")["overall"] == "FAIL"

    # 2. NaN heat value followed by another header with time 2.0 -> never steals +2.0!
    dat_nan = tmp_path / "nan.dat"
    log_nan = tmp_path / "nan.log"
    dat_nan.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N_BAD and time  0.1000000E+01\n"
        "        NaN\n"
        " total heat generation for set N_OK and time  0.2000000E+01\n"
        "       -1.000000E+01\n",
        encoding="utf-8",
    )
    log_nan.write_text(" Job finished\n", encoding="utf-8")
    ev_nan = extract_solver.extract_solver_evidence(dat_nan, unit_system="SI-m")
    assert ev_nan["diagnostics"]["parse_errors"] >= 1
    assert ev_nan["diagnostics"]["run_completed"] is False
    assert len(ev_nan["results"]["heat_flows"]) == 1
    assert ev_nan["results"]["heat_flows"][0]["set"] == "N_OK"

    # 3. Overflowing timestamps 1e999 / 2e999 fail closed (never collapse to inf and sum).
    dat_inf = tmp_path / "inft.dat"
    log_inf = tmp_path / "inft.log"
    dat_inf.write_text(
        " total heat generation for set N1 and time  1e999\n"
        "       -5.0\n"
        " total heat generation for set N2 and time  2e999\n"
        "       -5.0\n",
        encoding="utf-8",
    )
    log_inf.write_text(" Job finished\n", encoding="utf-8")
    ev_inf = extract_solver.extract_solver_evidence(dat_inf, unit_system="SI-m")
    assert ev_inf["diagnostics"]["parse_errors"] >= 2
    assert ev_inf["results"]["heat_flows"] == []

    # 4. Interleaved snapshots A -> B -> A: audit fails closed AND quantities matches authoritative final snapshot A.
    dat_aba = tmp_path / "aba.dat"
    log_aba = tmp_path / "aba.log"
    dat_aba.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N1 and time  0.1000000E+01\n"
        "       -4.000000E+00\n"
        "                        S T E P       2\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N1 and time  0.2000000E+01\n"
        "       -1.500000E+01\n"
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N2 and time  0.1000000E+01\n"
        "       -6.000000E+00\n",
        encoding="utf-8",
    )
    log_aba.write_text(" Job finished\n", encoding="utf-8")
    ev_aba = extract_solver.extract_solver_evidence(dat_aba, unit_system="SI-m")
    assert ev_aba["diagnostics"]["heat_time_mismatch"] is True
    q_net = [q for q in ev_aba["quantities"] if q["quantity_id"] == "heat_flow_net"][0]
    assert q_net["value"] == pytest.approx(-10.0)
    assert extract_solver.audit_evidence(ev_aba, expected_heat=10.0)["overall"] == "FAIL"


def test_astra_p0_4_qualify_quantity_blocks_all_adversarial_bypasses():
    base = {
        "schema": "femis.quantity.v1",
        "quantity_id": "temp_max",
        "physical_meaning": "Peak temperature",
        "value": 65.0,
        "unit": "K",
        "location": "set:N_FLANGE",
        "mode": "cryo_4K_70K",
        "step": 1,
        "increment": 1,
        "time": 1.0,
        "method": "ccx_node_print_nt",
        "purpose": "absolute_accuracy",
        "uncertainty": {"kind": "gci_bound", "half_width": 0.5, "unit": "K", "coverage_factor": 1.25},
        "load_drift_rel": 0.0002,
        "sensitivity_margin_note": None,
        "source_ref": "a.dat:10",
        "source_sha256": "a" * 64,
        "cad_sha256": "b" * 64,
        "mesh_sha256": "c" * 64,
        "provenance": "computed_solver",
        "status": "DIAGNOSTIC",
    }
    gates = dict(
        solver_health_passed=True,
        balance_passed=True,
        load_drift_passed=True,
        fixed_location_verified=True,
        physical_basis_verified=True,
        gci_passed=True,
    )
    assert extract_solver.qualify_quantity(base, **gates)["status"] == "QUALIFIED"

    # Every adversarial mutation must stay DIAGNOSTIC.
    bad_mutations = [
        {"provenance": "agent_assumption "},
        {"provenance": "unknown_source"},
        {"unit": None},
        {"unit": "kHz"},
        {"cad_sha256": ""},
        {"source_sha256": "short"},
        {"value": float("nan")},
        {"uncertainty": {"kind": "gci_bound", "half_width": -1.0, "unit": "K", "coverage_factor": 1.25}},
        {"uncertainty": {"kind": "gci_bound", "half_width": 0.5, "unit": "degC", "coverage_factor": 1.25}},
        {"location": ""},
    ]
    for mut in bad_mutations:
        q = dict(base, **mut)
        res = extract_solver.qualify_quantity(q, **gates)
        assert res["status"] == "DIAGNOSTIC", f"Mutation unexpectedly qualified: {mut}"

    # Unverified fixed location across grids keeps DIAGNOSTIC.
    assert extract_solver.qualify_quantity(base, **{**gates, "fixed_location_verified": False})["status"] == "DIAGNOSTIC"

    # Non-boolean truthy gate string must raise ValueError, never pass.
    with pytest.raises(ValueError):
        extract_solver.qualify_quantity(base, **{**gates, "gci_passed": "FAIL"})  # type: ignore[arg-type]


def test_astra_p0_5_clearance_forging_and_duplicate_cli_flags(capsys):
    import json

    cad = "1" * 64
    sol = "2" * 64
    good = clearance_evidence.build_working_clearance_fem(
        clearance_id="c1", cad_sha256=cad, solver_sha256=sol, mode="cryo",
        group_a=["Shield_S1"], group_b=["Vacuum_Vessel"], analysis_kind="thermo_mechanical",
        dg_thermal_um=500, dg_mech_um=100, u_num_um=50, revision="Rev B", qualified=True,
    )
    clearance_evidence.validate_working_clearance_fem(good)

    # 1. Deleting provenance from qualified record must fail validation.
    no_prov = json.loads(json.dumps(good))
    del no_prov["provenance"]
    with pytest.raises(ValueError):
        clearance_evidence.validate_working_clearance_fem(no_prov)

    # 2. Forging statuses on unqualified or load-drift-contaminated DIAGNOSTIC record must fail validation.
    for diag_rec in (
        clearance_evidence.build_working_clearance_fem(
            clearance_id="c1", cad_sha256=cad, solver_sha256=sol, mode="cryo",
            group_a=["Shield_S1"], group_b=["Vacuum_Vessel"], analysis_kind="thermo_mechanical",
            dg_thermal_um=500, dg_mech_um=100, u_num_um=50, qualified=False,
        ),
        clearance_evidence.build_working_clearance_fem(
            clearance_id="c1", cad_sha256=cad, solver_sha256=sol, mode="cryo",
            group_a=["Shield_S1"], group_b=["Vacuum_Vessel"], analysis_kind="thermo_mechanical",
            dg_thermal_um=500, dg_mech_um=100, u_num_um=50, revision="Rev B", qualified=True,
            load_drift_contaminated=True,
        ),
    ):
        forged = json.loads(json.dumps(diag_rec))
        forged["status"] = "QUALIFIED"
        forged["triad_envelope"]["status"] = "QUALIFIED"
        with pytest.raises(ValueError):
            clearance_evidence.validate_working_clearance_fem(forged)

    # 3. Missing checked_items / bad tool_version / string modes_checked must fail validation.
    bad_env = json.loads(json.dumps(good))
    bad_env["triad_envelope"]["modes_checked"] = "cryo"
    with pytest.raises(ValueError):
        clearance_evidence.validate_working_clearance_fem(bad_env)

    # 4. Duplicate --prov-mech CLI option fails closed with USAGE_ERROR + triad_envelope.
    rc = clearance_evidence.main([
        "--clearance-id", "c1", "--mode", "cryo",
        "--group-a", "Shield_S1", "--group-b", "Vacuum_Vessel", "--analysis-kind", "thermo_mechanical",
        "--cad-sha256", cad, "--solver-sha256", sol,
        "--dg-thermal-um", "500", "--dg-mech-um", "100", "--u-num-um", "50",
        "--prov-mech", "agent_assumption", "--prov-mech", "computed_solver",
        "--revision", "Rev B", "--qualified", "--json",
    ])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 2 and payload["status"] == "USAGE_ERROR"
    assert payload["triad_envelope"]["status"] == "USAGE_ERROR"


def test_astra_p0_6_load_drift_overrides_fingerprint_and_raw_drift():
    # Contradictory shrinking overrides must fail closed with ValueError.
    with pytest.raises(ValueError):
        units_check.load_drift_vs_gci_check(0.0, 2.0, qoi_value=69.0, limit=70.0, gci_fine_abs=0.01)
    with pytest.raises(ValueError):
        units_check.load_drift_vs_gci_check(0.001, 1.0, qoi_value=100.0, limit=101.0, u_load_abs=0.0)

    # Conservative larger override MUST change input_sha256.
    r1 = units_check.load_drift_vs_gci_check(0.0, 1.0, qoi_value=60.0, limit=70.0)
    r2 = units_check.load_drift_vs_gci_check(0.0, 1.0, qoi_value=60.0, limit=70.0, gci_fine_abs=2.0)
    assert r1["triad_envelope"]["input_sha256"] != r2["triad_envelope"]["input_sha256"]

    # Low load_sensitivity=0.1 cannot mask raw load_drift_rel == qoi_change_21_pct.
    raw_mask = units_check.load_drift_vs_gci_check(
        0.008, 1.0, qoi_change_21_pct=0.8, load_sensitivity=0.1
    )
    assert raw_mask["status"] == "FAIL" and raw_mask["drift_contaminated"] is True

    # Overflowing drift and invalid unused overrides raise ValueError cleanly.
    with pytest.raises(ValueError):
        units_check.load_drift_vs_gci_check(1e308, 1.0)
    with pytest.raises(ValueError):
        units_check.load_drift_vs_gci_check(0.0, 1.0, gci_fine_abs=float("nan"))
    with pytest.raises(ValueError):
        units_check.load_drift_vs_gci_check(0.0, 1.0, u_load_abs=True)  # type: ignore[arg-type]


def test_astra_p0_7_and_p1_canonical_units_min_freq_mode_index_and_scope_separation(tmp_path, capsys):
    import json

    # mm-kg-ms raw 0.1 cycles/ms == 100 Hz; raw 2.0 kN == 2000 N; raw 0.01 kW == 10 W.
    dat = tmp_path / "ms_units.dat"
    log = tmp_path / "ms_units.log"
    dat.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total force (fx,fy,fz) for set net and time  0.1000000E+01\n"
        "        0.000000E+00  0.000000E+00  2.000000E+00\n"
        " total heat generation for set N_P1 and time  0.1000000E+01\n"
        "       -1.000000E-02\n"
        "     E I G E N V A L U E   O U T P U T\n"
        "      1   0.3947842E+00   0.6283185E+00   0.1000000E+00   0.0000000E+00\n",
        encoding="utf-8",
    )
    log.write_text(" Job finished\n", encoding="utf-8")
    ev = extract_solver.extract_solver_evidence(dat, unit_system="mm-kg-ms")
    qmap = {q["quantity_id"]: q for q in ev["quantities"]}
    assert len(qmap) == len(ev["quantities"])  # strict uniqueness
    assert all(q["unit"] in units_check.CANONICAL_PHYSICAL_UNITS for q in ev["quantities"])
    assert qmap["reaction_fz_net"]["value"] == pytest.approx(2000.0) and qmap["reaction_fz_net"]["unit"] == "N"
    assert qmap["heat_flow_net"]["value"] == pytest.approx(-10.0) and qmap["heat_flow_net"]["unit"] == "W"
    assert qmap["mode_1_hz"]["value"] == pytest.approx(100.0) and qmap["mode_1_hz"]["unit"] == "Hz"
    # --min-freq-hz 50 must PASS for 0.1 kHz (= 100 Hz).
    assert extract_solver.audit_evidence(ev, min_freq_hz=50.0)["overall"] == "PASS"

    # Missing mode 1 (output starts at mode 2): labeled mode_2_hz, fails modal_min_freq.
    dat_m2 = tmp_path / "mode2.dat"
    log_m2 = tmp_path / "mode2.log"
    dat_m2.write_text(
        "     E I G E N V A L U E   O U T P U T\n"
        "      2   0.1579137E+07   0.1256637E+04   0.2000000E+03   0.0000000E+00\n",
        encoding="utf-8",
    )
    log_m2.write_text(" Job finished\n", encoding="utf-8")
    ev_m2 = extract_solver.extract_solver_evidence(dat_m2, unit_system="SI-m")
    qids_m2 = {q["quantity_id"] for q in ev_m2["quantities"]}
    assert "mode_2_hz" in qids_m2 and "mode_1_hz" not in qids_m2
    assert extract_solver.audit_evidence(ev_m2, min_freq_hz=50.0)["overall"] == "FAIL"

    # Single-port heat_set & single-set load_set never spoof global heat_balance / load_parity in envelope.
    aud_port = extract_solver.audit_evidence(ev, expected_heat=0.01, heat_set="N_P1", expected_load=2.0, load_set="net")
    env_port = extract_solver.build_solver_triad_envelope(ev, aud_port)
    assert "heat_port_parity" in env_port["checked_items"]
    assert "heat_balance" in env_port["skipped_checks"]
    assert "load_set_parity" in env_port["checked_items"]
    assert "load_parity" in env_port["skipped_checks"]

    # CLI argument guards: --t-source-max without --t-sink-min, --expected-heat 0, whitespace --mode -> USAGE_ERROR.
    for bad_args in (
        [str(dat), "--t-source-max", "70", "--json"],
        [str(dat), "--expected-heat", "0", "--json"],
        [str(dat), "--mode", "   ", "--json"],
    ):
        rc_b = extract_solver.main(bad_args)
        pb = json.loads(capsys.readouterr().out)
        assert rc_b == 2 and pb["status"] == "USAGE_ERROR"
        assert pb["triad_envelope"]["status"] == "USAGE_ERROR"


def test_astra_pass2_counterexamples_all_closed(tmp_path, capsys):
    import json
    from decimal import Decimal

    # 1. Exact margin counterexample in load_drift_vs_gci_check:
    #    override within 1e-9 tolerance must NEVER flip FAIL -> PASS.
    r_base = units_check.load_drift_vs_gci_check(0, 1, qoi_value=100, limit=Decimal("100.9999999995"))
    r_ovr = units_check.load_drift_vs_gci_check(
        0, 1, qoi_value=100, limit=Decimal("100.9999999995"), gci_fine_abs=Decimal("0.999999999")
    )
    assert r_base["status"] == "FAIL"
    assert r_ovr["status"] == "FAIL"

    # 2. MAPDL HEAT VALUE= NaN / Inf triggers parse_errors (never silently falls back to -8 W PASS).
    out_nan = tmp_path / "mapdl_nan.out"
    out_nan.write_text(
        " LOAD STEP=1 SUBSTEP=1 TIME=1\n"
        " *GET Q FROM FSUM ITEM=ITEM HEAT VALUE= -8\n"
        " LOAD STEP=1 SUBSTEP=1 TIME=2\n"
        " *GET Q FROM FSUM ITEM=ITEM HEAT VALUE= NaN\n"
        " NUMBER OF ERROR MESSAGES ENCOUNTERED= 0\n"
        " | RUN COMPLETED |\n",
        encoding="utf-8",
    )
    ev_mnan = extract_solver.extract_solver_evidence(out_nan, unit_system="SI-m")
    assert ev_mnan["diagnostics"]["parse_errors"] >= 1
    assert ev_mnan["diagnostics"]["run_completed"] is False
    assert extract_solver.audit_evidence(ev_mnan, expected_heat=8.0)["overall"] == "FAIL"

    # 3. CCX truncated exponent "-8E+" and precision-colliding / underflowing timestamps fail closed.
    dat_tr = tmp_path / "trunc_exp.dat"
    log_tr = tmp_path / "trunc_exp.log"
    dat_tr.write_text(
        " total heat generation for set N1 and time 1.0\n"
        "   -8E+\n",
        encoding="utf-8",
    )
    log_tr.write_text(" Job finished\n", encoding="utf-8")
    ev_tr = extract_solver.extract_solver_evidence(dat_tr, unit_system="SI-m")
    assert ev_tr["diagnostics"]["parse_errors"] >= 1 and ev_tr["results"]["heat_flows"] == []

    dat_prec = tmp_path / "prec_time.dat"
    log_prec = tmp_path / "prec_time.log"
    dat_prec.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N1 and time 1.00000000000000001\n"
        "   -8.0\n"
        " total heat generation for set N2 and time 1\n"
        "   -9.0\n",
        encoding="utf-8",
    )
    log_prec.write_text(" Job finished\n", encoding="utf-8")
    ev_prec = extract_solver.extract_solver_evidence(dat_prec, unit_system="SI-m")
    assert len(ev_prec["results"]["heat_balance_by_step"]) == 2
    assert ev_prec["diagnostics"]["heat_time_mismatch"] is True
    assert extract_solver.audit_evidence(ev_prec, expected_heat=17.0)["overall"] == "FAIL"

    dat_uf = tmp_path / "underflow.dat"
    log_uf = tmp_path / "underflow.log"
    dat_uf.write_text(
        " total heat generation for set N1 and time 1e-999\n   -8.0\n"
        " total heat generation for set N2 and time 2e-999\n   -9.0\n",
        encoding="utf-8",
    )
    log_uf.write_text(" Job finished\n", encoding="utf-8")
    ev_uf = extract_solver.extract_solver_evidence(dat_uf, unit_system="SI-m")
    assert ev_uf["diagnostics"]["parse_errors"] >= 2 and ev_uf["results"]["heat_flows"] == []

    # 4. MAPDL wall-clock banners ("CP = ... TIME= 10:11:12", standalone "TIME = 03:52:36",
    #    "DATE = ... TIME = 03:52:36") and profiling timers ("ELAPSED TIME = 42.1", "CPU TIME = 5.0")
    #    do NOT break solver health or overwrite solution timestamps; empty "TIME=" DOES fail closed.
    out_clk = tmp_path / "clock.out"
    out_clk.write_text(
        " DATE = 12/26/2026   TIME = 03:52:36\n"
        "     TIME = 03:52:36\n"
        " *** WARNING *** CP = 12.34 TIME= 10:11:12\n"
        " LOAD STEP=1 SUBSTEP=1 TIME=1\n"
        " *GET Q FROM FSUM ITEM=ITEM HEAT VALUE= -10\n"
        "   ELAPSED TIME = 42.10\n"
        "   TOTAL CPU TIME = 5.00\n"
        " NUMBER OF ERROR MESSAGES ENCOUNTERED= 0\n"
        " | RUN COMPLETED |\n",
        encoding="utf-8",
    )
    ev_clk = extract_solver.extract_solver_evidence(out_clk, unit_system="SI-m")
    assert ev_clk["diagnostics"]["parse_errors"] == 0
    assert ev_clk["results"]["heat_flows"][0]["time"] == pytest.approx(1.0)
    assert extract_solver.audit_evidence(ev_clk, expected_heat=10.0)["overall"] == "INCONCLUSIVE"
    assert extract_solver.audit_evidence(ev_clk, expected_heat=10.0, expected_ports=["Q"])["overall"] == "PASS"

    out_empty_t = tmp_path / "empty_t.out"
    out_empty_t.write_text(
        " LOAD STEP=1 SUBSTEP=1 TIME=\n"
        " *GET Q FROM FSUM ITEM=ITEM HEAT VALUE= -10\n"
        " NUMBER OF ERROR MESSAGES ENCOUNTERED= 0\n"
        " | RUN COMPLETED |\n",
        encoding="utf-8",
    )
    ev_et = extract_solver.extract_solver_evidence(out_empty_t, unit_system="SI-m")
    assert ev_et["diagnostics"]["parse_errors"] >= 1

    # 5. MAPDL buckling SUBSTEP=2 only -> labeled buckling_factor_2, fails min_buckling_sf=5 (mode 1 missing).
    out_bk = tmp_path / "buckle_s2.out"
    out_bk.write_text(
        " ANTYPE,BUCKLE\n"
        " SET COMMAND GOT LOAD STEP= 1 SUBSTEP= 2\n"
        " *GET BF FROM ACTI ITEM=SET FREQ VALUE= 6.0\n"
        " NUMBER OF ERROR MESSAGES ENCOUNTERED= 0\n"
        " | RUN COMPLETED |\n",
        encoding="utf-8",
    )
    ev_bk = extract_solver.extract_solver_evidence(out_bk, unit_system="SI-m")
    qids_bk = {q["quantity_id"] for q in ev_bk["quantities"]}
    assert "buckling_factor_2" in qids_bk and "buckling_factor_1" not in qids_bk
    assert extract_solver.audit_evidence(ev_bk, min_buckling_sf=5.0)["overall"] == "FAIL"

    # 6. qualify_quantity blocks missing source_ref/mode, bad mesh_sha256, time=NaN, status="FAIL", wrong physical unit.
    base_q = {
        "schema": "femis.quantity.v1",
        "quantity_id": "temp_max",
        "physical_meaning": "Peak temperature",
        "value": 65.0,
        "unit": "K",
        "location": "set:N_FLANGE",
        "mode": "cryo_4K_70K",
        "step": 1,
        "increment": 1,
        "time": 1.0,
        "method": "ccx_node_print_nt",
        "purpose": "absolute_accuracy",
        "uncertainty": {"kind": "gci_bound", "half_width": 0.5, "unit": "K", "coverage_factor": 1.25},
        "load_drift_rel": 0.0002,
        "sensitivity_margin_note": None,
        "source_ref": "a.dat:10",
        "source_sha256": "a" * 64,
        "cad_sha256": "b" * 64,
        "mesh_sha256": "c" * 64,
        "provenance": "computed_solver",
        "status": "DIAGNOSTIC",
    }
    gates = dict(
        solver_health_passed=True, balance_passed=True, load_drift_passed=True,
        fixed_location_verified=True, physical_basis_verified=True, gci_passed=True,
    )
    for mut in (
        {"source_ref": None},
        {"mode": None},
        {"mesh_sha256": "bad"},
        {"time": float("nan")},
        {"status": "FAIL"},
        {"unit": "W", "uncertainty": {"kind": "gci_bound", "half_width": 0.5, "unit": "W", "coverage_factor": 1.25}},
    ):
        q_m = dict(base_q, **mut)
        assert extract_solver.qualify_quantity(q_m, **gates)["status"] == "DIAGNOSTIC"

    # 7. CLI argparse errors emit JSON USAGE_ERROR + triad_envelope + audit.overall + --out; -inf threshold rejected.
    err_out = tmp_path / "err_out.json"
    rc_arg = extract_solver.main([str(out_clk), "--solver", "bogus", "--out", str(err_out), "--json"])
    p_arg = json.loads(capsys.readouterr().out)
    assert rc_arg == 2 and p_arg["status"] == "USAGE_ERROR"
    assert p_arg["audit"]["overall"] == "USAGE_ERROR"
    assert p_arg["triad_envelope"]["status"] == "USAGE_ERROR"
    assert err_out.is_file()

    rc_inf = extract_solver.main([str(out_clk), "--min-buckling-sf=-inf", "--json"])
    p_inf = json.loads(capsys.readouterr().out)
    assert rc_inf == 2 and p_inf["status"] == "USAGE_ERROR"

    # 8. Aggregate 1e308 heat overflow fails closed cleanly without JSON serialization crash.
    dat_ovf = tmp_path / "ovf_heat.dat"
    log_ovf = tmp_path / "ovf_heat.log"
    dat_ovf.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set N1 and time 1.0\n   1e308\n"
        " total heat generation for set N2 and time 1.0\n   1e308\n",
        encoding="utf-8",
    )
    log_ovf.write_text(" Job finished\n", encoding="utf-8")
    rc_ovf = extract_solver.main([str(dat_ovf), "--expected-heat", "10", "--json"])
    p_ovf = json.loads(capsys.readouterr().out)
    assert rc_ovf == 2 and p_ovf["status"] == "FAIL"

    # 9. Clearance validator rejects missing revision key & whitespace-padded skipped_checks; CLI invalid choice emits JSON envelope.
    cad, sol = "1" * 64, "2" * 64
    cl = clearance_evidence.build_working_clearance_fem(
        clearance_id="c1", cad_sha256=cad, solver_sha256=sol, mode="cryo",
        group_a=["A"], group_b=["B"], analysis_kind="thermo_mechanical",
        dg_thermal_um=100, dg_mech_um=50, u_num_um=20, revision="Rev B", qualified=True,
    )
    no_rev = json.loads(json.dumps(cl))
    del no_rev["triad_envelope"]["revision"]
    with pytest.raises(ValueError):
        clearance_evidence.validate_working_clearance_fem(no_rev)

    ws_skip = json.loads(json.dumps(cl))
    ws_skip["triad_envelope"]["skipped_checks"] = [" vv_qualification_declared "]
    with pytest.raises(ValueError):
        clearance_evidence.validate_working_clearance_fem(ws_skip)

    rc_cl_arg = clearance_evidence.main([
        "--clearance-id", "c1", "--mode", "cryo", "--group-a", "A", "--group-b", "B",
        "--analysis-kind", "thermo_mechanical", "--cad-sha256", cad, "--solver-sha256", sol,
        "--dg-thermal-um", "10", "--dg-mech-um", "5", "--u-num-um", "2",
        "--uncertainty-kind", "bogus", "--json",
    ])
    p_cl_arg = json.loads(capsys.readouterr().out)
    assert rc_cl_arg == 2 and p_cl_arg["status"] == "USAGE_ERROR"
    assert p_cl_arg["triad_envelope"]["status"] == "USAGE_ERROR"


def test_astra_final_signoff_f1_f2_x1_closed(tmp_path):
    import json

    # F1: 1 + 1e-28 (29 significant digits) and 1 must NEVER merge via Decimal.normalize().
    dat_f1 = tmp_path / "f1_decimal29.dat"
    log_f1 = tmp_path / "f1_decimal29.log"
    dat_f1.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set A and time 1.0000000000000000000000000001\n"
        "       -8.0\n"
        " total heat generation for set B and time 1\n"
        "       -9.0\n",
        encoding="utf-8",
    )
    log_f1.write_text(" Job finished\n", encoding="utf-8")
    ev_f1 = extract_solver.extract_solver_evidence(dat_f1, unit_system="SI-m")
    assert len(ev_f1["results"]["heat_balance_by_step"]) == 2
    assert ev_f1["diagnostics"]["heat_time_mismatch"] is True
    assert extract_solver.audit_evidence(ev_f1, expected_heat=17.0)["overall"] == "FAIL"

    # Equivalent spellings (1, 1.0, 0.1E+01) MUST still group together cleanly.
    dat_eq = tmp_path / "f1_equiv.dat"
    log_eq = tmp_path / "f1_equiv.log"
    dat_eq.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set A and time 0.1000000E+01\n"
        "       -8.0\n"
        " total heat generation for set B and time 1.0\n"
        "       -9.0\n",
        encoding="utf-8",
    )
    log_eq.write_text(" Job finished\n", encoding="utf-8")
    ev_eq = extract_solver.extract_solver_evidence(dat_eq, unit_system="SI-m")
    assert len(ev_eq["results"]["heat_balance_by_step"]) == 1
    assert ev_eq["diagnostics"]["heat_time_mismatch"] is False
    assert extract_solver.audit_evidence(ev_eq, expected_heat=17.0)["overall"] == "PASS"

    # F2: max_temp_K, TEMP_MAX, temp_max_K, mode_1_Hz with unit="N" and unknown dimensions stay DIAGNOSTIC.
    base_q = {
        "schema": "femis.quantity.v1",
        "quantity_id": "temp_max",
        "physical_meaning": "Peak temperature",
        "value": 65.0,
        "unit": "K",
        "location": "set:N_FLANGE",
        "mode": "cryo_4K_70K",
        "step": 1,
        "increment": 1,
        "time": 1.0,
        "method": "ccx_node_print_nt",
        "purpose": "absolute_accuracy",
        "uncertainty": {"kind": "gci_bound", "half_width": 0.5, "unit": "K", "coverage_factor": 1.25},
        "load_drift_rel": 0.0002,
        "sensitivity_margin_note": None,
        "source_ref": "a.dat:10",
        "source_sha256": "a" * 64,
        "cad_sha256": "b" * 64,
        "mesh_sha256": "c" * 64,
        "provenance": "computed_solver",
        "status": "DIAGNOSTIC",
    }
    gates = dict(
        solver_health_passed=True, balance_passed=True, load_drift_passed=True,
        fixed_location_verified=True, physical_basis_verified=True, gci_passed=True,
    )
    for bad_name in ("temp_max", "temp_max_K", "max_temp_K", "TEMP_MAX", "mode_1_Hz", "mystery_qoi"):
        q_bad = dict(
            base_q,
            quantity_id=bad_name,
            unit="N",
            uncertainty=dict(base_q["uncertainty"], unit="N"),
        )
        res_bad = extract_solver.qualify_quantity(q_bad, **gates)
        assert res_bad["status"] == "DIAGNOSTIC", f"Expected DIAGNOSTIC for {bad_name} in N"

    # Normalized valid counterparts with matching physical units DO qualify.
    for ok_name, ok_unit in (("max_temp_K", "K"), ("TEMP_MAX", "degC"), ("mode_1_Hz", "Hz")):
        q_ok = dict(
            base_q,
            quantity_id=ok_name,
            unit=ok_unit,
            uncertainty=dict(base_q["uncertainty"], unit=ok_unit),
        )
        assert extract_solver.qualify_quantity(q_ok, **gates)["status"] == "QUALIFIED"

    # X1 (Addendum 1.0.1): ANY non-empty extra_limitations / open_limitations or missing revision blocks QUALIFIED.
    cad, sol = "1" * 64, "2" * 64
    blk = clearance_evidence.build_working_clearance_fem(
        clearance_id="shield_s1_to_vessel_radial",
        cad_sha256=cad,
        solver_sha256=sol,
        mode="cryo_4K_70K",
        group_a=["Shield_S1"],
        group_b=["Vacuum_Vessel"],
        analysis_kind="thermo_mechanical",
        dg_thermal_um=650,
        dg_mech_um=150,
        u_num_um=100,
        revision="Rev 1",
        qualified=True,
        extra_limitations=["load_drift_vs_gci contamination blocks QUALIFIED"],
    )
    assert blk["status"] == "DIAGNOSTIC"
    assert blk["triad_envelope"]["status"] == "DIAGNOSTIC"
    assert "vv_qualification_declared" in blk["triad_envelope"]["skipped_checks"]
    clearance_evidence.validate_working_clearance_fem(blk)

    # Even a generic non-empty limitation blocks QUALIFIED in both builder and validator.
    blk_any = clearance_evidence.build_working_clearance_fem(
        clearance_id="shield_s1_to_vessel_radial",
        cad_sha256=cad,
        solver_sha256=sol,
        mode="cryo_4K_70K",
        group_a=["Shield_S1"],
        group_b=["Vacuum_Vessel"],
        analysis_kind="thermo_mechanical",
        dg_thermal_um=650,
        dg_mech_um=150,
        u_num_um=100,
        revision="Rev 1",
        qualified=True,
        extra_limitations=["unverified contact conductance"],
    )
    assert blk_any["status"] == "DIAGNOSTIC"
    forged_lim = json.loads(json.dumps(blk_any))
    forged_lim["status"] = "QUALIFIED"
    forged_lim["triad_envelope"]["status"] = "QUALIFIED"
    forged_lim["triad_envelope"]["checked_items"].append("vv_qualification_declared")
    forged_lim["triad_envelope"]["skipped_checks"] = []
    with pytest.raises(ValueError):
        clearance_evidence.validate_working_clearance_fem(forged_lim)

    # Missing revision blocks QUALIFIED in both builder and validator; null tool_version fails validator.
    no_rev = clearance_evidence.build_working_clearance_fem(
        clearance_id="c1", cad_sha256=cad, solver_sha256=sol, mode="cryo",
        group_a=["A"], group_b=["B"], analysis_kind="thermo_mechanical",
        dg_thermal_um=100, dg_mech_um=50, u_num_um=10, qualified=True,
    )
    assert no_rev["status"] == "DIAGNOSTIC"
    good_q = clearance_evidence.build_working_clearance_fem(
        clearance_id="c1", cad_sha256=cad, solver_sha256=sol, mode="cryo",
        group_a=["A"], group_b=["B"], analysis_kind="thermo_mechanical",
        dg_thermal_um=100, dg_mech_um=50, u_num_um=10, revision="Rev 1", qualified=True,
    )
    assert good_q["status"] == "QUALIFIED" and good_q["triad_envelope"]["open_limitations"] == []
    bad_tv = json.loads(json.dumps(good_q))
    bad_tv["triad_envelope"]["tool_version"] = None
    with pytest.raises(ValueError):
        clearance_evidence.validate_working_clearance_fem(bad_tv)


def test_astra_reaudit_n8_and_n9_closed(tmp_path):
    import json

    cad, sol = "1" * 64, "2" * 64
    good = clearance_evidence.build_working_clearance_fem(
        clearance_id="shield_s1_to_vessel_radial",
        cad_sha256=cad,
        solver_sha256=sol,
        mode="cryo_4K_70K",
        group_a=["Shield_S1"],
        group_b=["Vacuum_Vessel"],
        analysis_kind="thermo_mechanical",
        dg_thermal_um=650,
        dg_mech_um=150,
        u_num_um=100,
        revision="Rev 1",
        qualified=True,
    )
    clearance_evidence.validate_working_clearance_fem(good)
    items = list(good["triad_envelope"]["checked_items"])
    assert len(items) == 9

    # N8: Reject extra 8th item, duplicate item, padded revision/tool_version, null cad/rev,
    #     and conflicting top-level open_limitations / load_drift_contaminated.
    bad_variants = []
    for key, val in (
        ("checked_items", items + ["other"]),
        ("checked_items", items + items[:1]),
        ("checked_items", [" " + x + " " for x in items]),
        ("cad_sha256", None),
        ("revision", None),
        ("revision", " Rev 1 "),
        ("tool_version", " 1.3.0 "),
        ("open_limitations", ["load drift"]),
    ):
        v = json.loads(json.dumps(good))
        v["triad_envelope"][key] = val
        bad_variants.append((f"env.{key}", v))

    v_top_lim = json.loads(json.dumps(good))
    v_top_lim["open_limitations"] = ["load drift"]
    bad_variants.append(("top.open_limitations", v_top_lim))

    v_top_flag = json.loads(json.dumps(good))
    v_top_flag["load_drift_contaminated"] = True
    bad_variants.append(("top.load_drift_contaminated", v_top_flag))

    for label, variant in bad_variants:
        with pytest.raises(ValueError, match="."):
            clearance_evidence.validate_working_clearance_fem(variant)

    # N9: Arbitrary node-set names (N, TEMP, COLD_MASS, SINK) on heat_flow_<SET> and reaction_fz_<SET>
    #     MUST qualify cleanly when unit matches physical family, while wrong unit still fails!
    for port in ("SINK", "N", "TEMP", "COLD_MASS"):
        dat = tmp_path / f"port_{port}.dat"
        log = tmp_path / f"port_{port}.log"
        dat.write_text(
            f" total heat generation for set {port} and time 1\n"
            f"  -9.0\n"
            f" total heat generation for set B and time 1\n"
            f"  -8.0\n"
            f" total force (fx,fy,fz) for set {port} and time 1\n"
            f"  0.0  0.0  100.0\n",
            encoding="utf-8",
        )
        log.write_text(" Job finished\n", encoding="utf-8")
        ev = extract_solver.extract_solver_evidence(dat, unit_system="SI-m", mode="cryo_4K_70K", cad_sha256=cad)
        assert extract_solver.audit_evidence(ev, expected_heat=17.0)["overall"] == "PASS"

        q_heat = next(z for z in ev["quantities"] if z["quantity_id"] == f"heat_flow_{port}")
        qt_heat = extract_solver.qualify_quantity(
            q_heat,
            solver_health_passed=True,
            balance_passed=True,
            load_drift_passed=True,
            fixed_location_verified=True,
            physical_basis_verified=True,
            gci_passed=True,
            uncertainty_kind="gci_bound",
            uncertainty_half_width=0.1,
        )
        assert qt_heat["status"] == "QUALIFIED", f"N9 heat_flow_{port} failed: {qt_heat}"

        q_rx = next(z for z in ev["quantities"] if z["quantity_id"] == f"reaction_fz_{port}")
        qt_rx = extract_solver.qualify_quantity(
            q_rx,
            solver_health_passed=True,
            balance_passed=True,
            load_drift_passed=True,
            fixed_location_verified=True,
            physical_basis_verified=True,
            gci_passed=True,
            uncertainty_kind="gci_bound",
            uncertainty_half_width=0.5,
        )
        assert qt_rx["status"] == "QUALIFIED", f"N9 reaction_fz_{port} failed: {qt_rx}"

        # Wrong unit ("N") on heat_flow_N MUST still be blocked (preserves F2!).
        q_bad_u = dict(q_heat, unit="N", uncertainty=dict(q_heat["uncertainty"], unit="N"))
        qt_bad = extract_solver.qualify_quantity(
            q_bad_u,
            solver_health_passed=True,
            balance_passed=True,
            load_drift_passed=True,
            fixed_location_verified=True,
            physical_basis_verified=True,
            gci_passed=True,
            uncertainty_kind="gci_bound",
            uncertainty_half_width=0.1,
        )
        assert qt_bad["status"] == "DIAGNOSTIC"


# --------------------------------------------------------------------------- #
# Triad 1.1 (v1.5.0) — analysis_kind detector, part-pair binding, --from-solver
# --------------------------------------------------------------------------- #
def test_extract_solver_analysis_kind_detector_ccx_and_mapdl(tmp_path, capsys):
    import json

    # 1. CalculiX: *STATIC, *STATIC + *TEMPERATURE (via *INCLUDE), *COUPLED, *HEAT TRANSFER,
    #    *FREQUENCY, *BUCKLE, comment stripping, and modal+thermal conflict -> unknown.
    ccx_cases = [
        (
            "static_only",
            "** *FREQUENCY (comment must be ignored)\n*STEP\n*STATIC\n*CLOAD\n1, 3, -100\n*END STEP\n",
            " total force (fx,fy,fz) for set FIX and time 1\n  0.0 0.0 100.0\n",
            "static",
        ),
        (
            "coupled_tm",
            "*STEP\n*COUPLED TEMPERATURE-DISPLACEMENT, STEADY STATE\n*END STEP\n",
            " displacements (vx,vy,vz) for set S1 and time 1\n  1 1e-4 0 0\n",
            "thermo_mechanical",
        ),
        (
            "thermal_only",
            "*STEP\n*HEAT TRANSFER, STEADY STATE\n*END STEP\n",
            " total heat generation for set SINK and time 1\n  -10.0\n",
            "thermal",
        ),
        (
            "modal_only",
            "*STEP\n*FREQUENCY\n6\n*END STEP\n",
            "     E I G E N V A L U E   O U T P U T\n  1  1.0  1.0  42.5  267.0\n",
            "modal",
        ),
        (
            "buckle_only",
            "*STEP\n*BUCKLE\n3\n*END STEP\n",
            "     B U C K L I N G   F A C T O R   O U T P U T\n  1  4.25\n",
            "buckling",
        ),
        (
            "conflict_modal_thermal",
            "*STEP\n*HEAT TRANSFER\n*END STEP\n*STEP\n*FREQUENCY\n4\n*END STEP\n",
            "     E I G E N V A L U E   O U T P U T\n  1  1.0  1.0  42.5  267.0\n",
            "unknown",
        ),
    ]
    for stem, inp_txt, dat_txt, expected_kind in ccx_cases:
        inp_p = tmp_path / f"{stem}.inp"
        dat_p = tmp_path / f"{stem}.dat"
        log_p = tmp_path / f"{stem}.log"
        inp_p.write_text(inp_txt, encoding="utf-8")
        dat_p.write_text(dat_txt, encoding="utf-8")
        log_p.write_text(" Job finished\n", encoding="utf-8")
        ev = extract_solver.extract_solver_evidence(dat_p, unit_system="SI-m")
        assert ev["analysis_kind"] == expected_kind, f"{stem}: got {ev['analysis_kind']} ({ev['analysis_kinds']})"
        ak_dir, _ = extract_solver.detect_analysis_kind(dat_p)
        assert ak_dir == expected_kind

    # *INCLUDE recursion + cycle guard for *TEMPERATURE -> thermo_mechanical
    inc_a = tmp_path / "inc_temp.inp"
    inc_b = tmp_path / "inc_main.inp"
    inc_dat = tmp_path / "inc_main.dat"
    inc_log = tmp_path / "inc_main.log"
    inc_a.write_text("*INCLUDE, INPUT=inc_main.inp\n*TEMPERATURE\nNALL, 70.0\n", encoding="utf-8")
    inc_b.write_text("*STEP\n*STATIC\n*INCLUDE, INPUT=inc_temp.inp\n*END STEP\n", encoding="utf-8")
    inc_dat.write_text(" displacements (vx,vy,vz) for set A and time 1\n  1 1e-4 0 0\n", encoding="utf-8")
    inc_log.write_text(" Job finished\n", encoding="utf-8")
    ev_inc = extract_solver.extract_solver_evidence(inc_dat, unit_system="SI-m")
    assert ev_inc["analysis_kind"] == "thermo_mechanical"

    # CLI --json exposes top-level analysis_kind & analysis_kinds
    rc_cli = extract_solver.main([str(inc_dat), "--unit-system", "SI-m", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc_cli == 0
    assert payload["analysis_kind"] == "thermo_mechanical"
    assert "thermo_mechanical" in payload["analysis_kinds"]

    # 2. MAPDL: static, thermo_mechanical (ANTYPE,STATIC + TUNIF), modal, buckling, thermal,
    #    comment '! ANTYPE,MODAL' ignored, and blank/unknown.
    mapdl_cases = [
        (
            "m_static",
            "! ANTYPE,MODAL (comment must be ignored)\nANTYPE,STATIC\n*GET RFZ FROM FSUM ITEM=ITEM FZ VALUE= 100\nRUN COMPLETED\n",
            "static",
        ),
        (
            "m_tm",
            "ANTYPE,STATIC\nTUNIF,70\nTREF,293\nPRINT U NODAL SOLUTION\nNODE UX UY UZ\n1 1e-4 0 0\nRUN COMPLETED\n",
            "thermo_mechanical",
        ),
        (
            "m_modal",
            "ANTYPE,MODAL\n***** INDEX OF DATA SETS ON RESULTS FILE *****\n  1   0.0000     1   1   45.0\nRUN COMPLETED\n",
            "modal",
        ),
        (
            "m_buckle",
            "ANTYPE,STATIC\nANTYPE,BUCKLE\n*GET BF1 FROM ACTI ITEM=SET FREQ VALUE= 6.5\nRUN COMPLETED\n",
            "buckling",
        ),
        (
            "m_thermal",
            "ANTYPE,STATIC\nD,ALL,TEMP,70\n*GET Q FROM FSUM ITEM=ITEM HEAT VALUE= -12.0\nRUN COMPLETED\n",
            "thermal",
        ),
        (
            "m_unknown",
            "PRINTOUT HEADER ONLY\nRUN COMPLETED\n",
            "unknown",
        ),
    ]
    for stem, txt, expected_kind in mapdl_cases:
        out_p = tmp_path / f"{stem}.out"
        out_p.write_text(txt, encoding="utf-8")
        ev_m = extract_solver.extract_solver_evidence(out_p, solver="mapdl", unit_system="SI-m")
        assert ev_m["analysis_kind"] == expected_kind, f"{stem}: got {ev_m['analysis_kind']} ({ev_m['analysis_kinds']})"


def test_clearance_evidence_triad11_part_pair_and_analysis_kind_gates(tmp_path, capsys):
    import json

    cad, sol = "a" * 64, "b" * 64

    # Canonical sorting & deduplication in builder; validator enforces strict canonical order & 9 checks.
    rec = clearance_evidence.build_working_clearance_fem(
        clearance_id="shield_s1_to_vessel_radial",
        cad_sha256=cad,
        solver_sha256=sol,
        mode="cryo_4K_70K",
        group_a=["Shield_B", "Shield_A", "Shield_A"],
        group_b=["Vessel_Wall"],
        analysis_kind="thermo_mechanical",
        dg_thermal_um=400,
        dg_mech_um=100,
        u_num_um=50,
        revision="Rev B",
        qualified=True,
    )
    assert rec["status"] == "QUALIFIED"
    assert rec["group_a"] == ["Shield_A", "Shield_B"]
    assert rec["group_b"] == ["Vessel_Wall"]
    assert len(rec["triad_envelope"]["checked_items"]) == 9
    assert set(rec["triad_envelope"]["checked_items"]) == set(clearance_evidence.REQUIRED_QUALIFIED_CHECKS)
    clearance_evidence.validate_working_clearance_fem(rec)

    # Part-pair rejection: empty, overlapping, wildcard, whitespace-padded (in validator), unsorted (in validator).
    for ga, gb in (
        ([], ["Vessel"]),
        (["Shield"], []),
        (["Shield_S1"], ["Shield_S1"]),
        (["Shield*"], ["Vessel"]),
        (["Shield?"], ["Vessel"]),
    ):
        with pytest.raises(ValueError):
            clearance_evidence.build_working_clearance_fem(
                clearance_id="c1", cad_sha256=cad, solver_sha256=sol, mode="cryo",
                group_a=ga, group_b=gb, analysis_kind="thermo_mechanical",
                dg_thermal_um=10, dg_mech_um=5, u_num_um=2,
            )

    unsorted_v = json.loads(json.dumps(rec))
    unsorted_v["group_a"] = ["Shield_B", "Shield_A"]
    with pytest.raises(ValueError):
        clearance_evidence.validate_working_clearance_fem(unsorted_v)

    padded_v = json.loads(json.dumps(rec))
    padded_v["group_b"] = [" Vessel_Wall "]
    with pytest.raises(ValueError):
        clearance_evidence.validate_working_clearance_fem(padded_v)

    # Inadmissible analysis_kind (modal, buckling, thermal, unknown) & static with dg_thermal_um > 0 MUST block QUALIFIED!
    for bad_ak, dgt in (
        ("modal", 0),
        ("buckling", 0),
        ("thermal", 100),
        ("unknown", 0),
        ("static", 1),
    ):
        blk = clearance_evidence.build_working_clearance_fem(
            clearance_id="c1", cad_sha256=cad, solver_sha256=sol, mode="cryo",
            group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            analysis_kind=bad_ak, dg_thermal_um=dgt, dg_mech_um=50, u_num_um=20,
            revision="Rev B", qualified=True,
        )
        assert blk["status"] == "DIAGNOSTIC"
        assert "analysis_kind_valid" in blk["triad_envelope"]["skipped_checks"]
        clearance_evidence.validate_working_clearance_fem(blk)

        # Forging status="QUALIFIED" + all 9 checks MUST be rejected by validator!
        forged = json.loads(json.dumps(blk))
        forged["status"] = "QUALIFIED"
        forged["triad_envelope"]["status"] = "QUALIFIED"
        forged["triad_envelope"]["checked_items"] = list(clearance_evidence.REQUIRED_QUALIFIED_CHECKS)
        forged["triad_envelope"]["skipped_checks"] = []
        forged["triad_envelope"]["open_limitations"] = []
        with pytest.raises(ValueError):
            clearance_evidence.validate_working_clearance_fem(forged)

    # Pure static with dg_thermal_um == 0 IS admissible for QUALIFIED.
    static_ok = clearance_evidence.build_working_clearance_fem(
        clearance_id="c1", cad_sha256=cad, solver_sha256=sol, mode="mech_1bar",
        group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        analysis_kind="static", dg_thermal_um=0, dg_mech_um=120, u_num_um=15,
        revision="Rev B", qualified=True,
    )
    assert static_ok["status"] == "QUALIFIED"
    clearance_evidence.validate_working_clearance_fem(static_ok)

    # Anti-spoofing CLI: passing --analysis-kind alongside --from-solver MUST fail closed with USAGE_ERROR!
    dat_p = tmp_path / "dummy.dat"
    dat_p.write_text("S T E P 1\n", encoding="utf-8")
    rc_spoof = clearance_evidence.main([
        "--clearance-id", "c1", "--mode", "cryo",
        "--group-a", "Shield_S1", "--group-b", "Vacuum_Vessel",
        "--cad-sha256", cad, "--from-solver", str(dat_p),
        "--nset-a", "A", "--nset-b", "B",
        "--analysis-kind", "thermo_mechanical",
        "--json",
    ])
    p_spoof = json.loads(capsys.readouterr().out)
    assert rc_spoof == 2 and p_spoof["status"] == "USAGE_ERROR"


def test_clearance_evidence_from_solver_ccx_mapdl_ceilings_and_gci(tmp_path, capsys):
    import json
    from fractions import Fraction

    cad = "c" * 64

    # 1. Exact conservative ceiling arithmetic (never underestimates!)
    #    10.0001 um -> 11 um; sqrt(2) + sqrt(2) = 2.8284... -> 3 um; exact integers stay exact.
    assert clearance_evidence._ceil_fraction(Fraction(100001, 10000)) == 11
    assert clearance_evidence._ceil_fraction(Fraction(10, 1)) == 10
    assert clearance_evidence._ceil_sum_of_sqrts(Fraction(2), Fraction(2)) == 3
    assert clearance_evidence._ceil_sum_of_sqrts(Fraction(9), Fraction(16)) == 7  # 3 + 4 exact
    assert clearance_evidence._ceil_sum_of_sqrts(Fraction(9) + Fraction(1, 10**9), Fraction(16)) == 8

    # Directional closure with non-unit normal (1,1,0): u_A=(10e-6, 0, 0), u_B=(0, 0, 0) -> 10/sqrt(2) = 7.071 -> 8 um
    c_dir = clearance_evidence._compute_closure_um(
        [(Fraction(10, 1_000_000), Fraction(0), Fraction(0))],
        [(Fraction(0), Fraction(0), Fraction(0))],
        length_to_um=Fraction(1_000_000),
        closure_mode="directional",
        normal=(Fraction(1), Fraction(1), Fraction(0)),
    )
    assert c_dir == 8

    # Radial XY: A has (3,4,99) um -> r_xy=5 um (z ignored!), B has (0,0.001,0) um -> r_xy=0.001 -> ceil(5.001)=6 um
    c_rad = clearance_evidence._compute_closure_um(
        [(Fraction(3, 1_000_000), Fraction(4, 1_000_000), Fraction(99, 1_000_000))],
        [(Fraction(0), Fraction(1, 1_000_000_000), Fraction(0))],
        length_to_um=Fraction(1_000_000),
        closure_mode="radial_xy",
    )
    assert c_rad == 6

    # 2. CalculiX thermo-mechanical .dat + .inp + .log + GCI report (PASS) + mesh_manifest -> QUALIFIED
    tm_inp = tmp_path / "shield_tm.inp"
    tm_dat = tmp_path / "shield_tm.dat"
    tm_log = tmp_path / "shield_tm.log"
    tm_inp.write_text(
        "*NSET, NSET=SHIELD_OUTER\n1\n*NSET, NSET=VESSEL_INNER\n2\n"
        "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n*NODE PRINT, NSET=SHIELD_OUTER\nU\n*END STEP\n",
        encoding="utf-8",
    )
    tm_dat.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.1000000E+01\n"
        "      1  3.000000E-04  4.000000E-04  0.000000E+00\n"
        " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.1000000E+01\n"
        "      2 -1.000000E-04  1.000000E-08  0.000000E+00\n",
        encoding="utf-8",
    )
    tm_log.write_text(" Job finished\n", encoding="utf-8")

    # Generate real PASS GCI report bound to mode/revision/CAD and matching fine closure 0.000600 m
    rc_gci = gci.main([
        "1.0", "0.000600", "2.0", "0.000620", "4.0", "0.000700",
        "--formal-order", "2.0", "--abs-tol", "0.0002",
        "--mode", "cryo_4K_70K", "--revision", "Rev B", "--cad-sha256", cad, "--json",
    ])
    gci_json_txt = capsys.readouterr().out
    assert rc_gci == 0
    gci_path = tmp_path / "gci_pass.json"
    gci_path.write_text(gci_json_txt, encoding="utf-8")

    manifest_path = tmp_path / "mesh_manifest.json"
    manifest_path.write_text(json.dumps({
        "step_sha256": cad,
        "dat_sha256": clearance_evidence._sha256_file(tm_dat),
        "inp_sha256": clearance_evidence._sha256_file(tm_inp),
    }), encoding="utf-8")

    rc_tm = clearance_evidence.main([
        "--clearance-id", "shield_s1_to_vessel_radial",
        "--mode", "cryo_4K_70K",
        "--group-a", "Shield_S1",
        "--group-b", "Vacuum_Vessel",
        "--from-solver", str(tm_dat),
        "--nset-a", "SHIELD_OUTER",
        "--nset-b", "VESSEL_INNER",
        "--closure-mode", "radial_xy",
        "--unit-system", "SI-m",
        "--gci-report", str(gci_path),
        "--mesh-manifest", str(manifest_path),
        "--revision", "Rev B",
        "--qualified",
        "--json",
    ])
    out_tm = json.loads(capsys.readouterr().out)
    assert rc_tm == 0
    assert out_tm["status"] == "QUALIFIED"
    assert out_tm["analysis_kind"] == "thermo_mechanical"
    assert out_tm["dg_thermal_um"] == 601  # 500 + sqrt(100^2 + 0.01^2) -> ceil = 601 um!
    assert out_tm["dg_mech_um"] == 0
    assert out_tm["u_num_um"] > 0
    assert out_tm["solver_sha256"] == clearance_evidence._sha256_file(tm_dat)
    assert out_tm["source_nsets"] == {
        "nset_a": "SHIELD_OUTER",
        "nset_b": "VESSEL_INNER",
        "method": "radial_xy",
    }
    clearance_evidence.validate_working_clearance_fem(out_tm)

    # Without --unit-system -> capped at DIAGNOSTIC (exit 2 on --qualified)
    rc_nounit = clearance_evidence.main([
        "--clearance-id", "shield_s1_to_vessel_radial",
        "--mode", "cryo_4K_70K",
        "--group-a", "Shield_S1",
        "--group-b", "Vacuum_Vessel",
        "--cad-sha256", cad,
        "--from-solver", str(tm_dat),
        "--nset-a", "SHIELD_OUTER",
        "--nset-b", "VESSEL_INNER",
        "--u-num-um", "20",
        "--revision", "Rev B",
        "--qualified",
        "--json",
    ])
    out_nounit = json.loads(capsys.readouterr().out)
    assert rc_nounit == 2 and out_nounit["status"] == "DIAGNOSTIC"

    # 3. Anti-modal-swap attack: modal beam .dat with --from-solver --qualified MUST downgrade to DIAGNOSTIC (exit 2)!
    mod_inp = tmp_path / "beam_modal.inp"
    mod_dat = tmp_path / "beam_modal.dat"
    mod_log = tmp_path / "beam_modal.log"
    mod_inp.write_text("*STEP\n*FREQUENCY\n4\n*END STEP\n", encoding="utf-8")
    mod_dat.write_text(
        "     E I G E N V A L U E   O U T P U T\n"
        "  1  1.0  1.0  42.5  267.0\n",
        encoding="utf-8",
    )
    mod_log.write_text(" Job finished\n", encoding="utf-8")
    rc_mod = clearance_evidence.main([
        "--clearance-id", "shield_s1_to_vessel_radial",
        "--mode", "cryo_4K_70K",
        "--group-a", "Shield_S1",
        "--group-b", "Vacuum_Vessel",
        "--cad-sha256", cad,
        "--from-solver", str(mod_dat),
        "--nset-a", "SHIELD_OUTER",
        "--nset-b", "VESSEL_INNER",
        "--unit-system", "SI-m",
        "--u-num-um", "20",
        "--revision", "Rev B",
        "--qualified",
        "--json",
    ])
    out_mod = json.loads(capsys.readouterr().out)
    assert rc_mod == 2
    assert out_mod["status"] == "DIAGNOSTIC"
    assert out_mod["analysis_kind"] == "modal"
    assert "analysis_kind_valid" in out_mod["triad_envelope"]["skipped_checks"]

    # 4. MAPDL PRNSOL,U extraction (single file with CMSEL,S,... tags, mm-t-s unit system)
    mapdl_out = tmp_path / "vessel_mech.out"
    mapdl_out.write_text(
        "ANTYPE,STATIC\n"
        " LOAD STEP=1 SUBSTEP=1 TIME=1.0\n"
        " CMSEL,S,SHIELD_OUTER\n"
        " PRINT U NODAL SOLUTION PER NODE\n"
        "    NODE       UX           UY           UZ\n"
        "       1  0.25000E+00  0.00000E+00  0.00000E+00\n"
        " MAXIMUM ABSOLUTE VALUES\n"
        " CMSEL,S,VESSEL_INNER\n"
        " PRINT U NODAL SOLUTION PER NODE\n"
        "    NODE       UX           UY           UZ\n"
        "       2 -0.05000E+00  0.00000E+00  0.00000E+00\n"
        " MAXIMUM ABSOLUTE VALUES\n"
        "RUN COMPLETED\n",
        encoding="utf-8",
    )
    rec_mapdl = clearance_evidence.extract_clearance_from_solver(
        clearance_id="shield_to_vessel_x",
        mode="mech_1bar",
        group_a=["Shield_S1"],
        group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER",
        nset_b="VESSEL_INNER",
        solver_path=mapdl_out,
        cad_sha256=cad,
        unit_system="mm-t-s",
        closure_mode="directional",
        axis="x",
        u_num_um=15,
        revision="Rev B",
        qualified=True,
    )
    assert rec_mapdl["status"] == "QUALIFIED"
    assert rec_mapdl["analysis_kind"] == "static"
    assert rec_mapdl["unit_system"] == "MM-N-tonne-s"
    assert rec_mapdl["source_nsets"] == {
        "nset_a": "SHIELD_OUTER",
        "nset_b": "VESSEL_INNER",
        "method": "directional",
        "direction": "+x",
    }
    assert rec_mapdl["dg_thermal_um"] == 0
    assert rec_mapdl["dg_mech_um"] == 300  # (0.25 - (-0.05)) mm = 0.30 mm = 300 um exact!
    clearance_evidence.validate_working_clearance_fem(rec_mapdl)

    # 5. Combined --thermal-solver + --mech-solver -> strictly capped at DIAGNOSTIC per Triad 1.1 §6.3 / F4!
    rec_both = clearance_evidence.extract_clearance_from_solver(
        clearance_id="shield_combined",
        mode="cryo_4K_70K",
        group_a=["Shield_S1"],
        group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER",
        nset_b="VESSEL_INNER",
        thermal_solver_path=tm_dat,
        mech_solver_path=mapdl_out,
        cad_sha256=cad,
        unit_system="SI-m",
        closure_mode="omnidirectional",
        u_num_um=25,
        revision="Rev B",
        qualified=True,
    )
    assert rec_both["status"] == "DIAGNOSTIC"
    assert "multi_solver_unattested_secondary_input" in rec_both["triad_envelope"]["open_limitations"]
    assert rec_both["analysis_kind"] == "thermo_mechanical"
    assert rec_both["dg_thermal_um"] == 601
    assert rec_both["dg_mech_um"] == 300_000  # 0.25 + 0.05 in SI-m = 300,000 um!
    clearance_evidence.validate_working_clearance_fem(rec_both)


def test_astra_triad11_signoff_f1_to_f6_and_x1_x2_closed(tmp_path, capsys):
    import json

    cad = "d" * 64

    base_inp = (
        "*NSET, NSET=SHIELD_OUTER\n1, 2\n*NSET, NSET=VESSEL_INNER\n10\n"
        "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n"
        "*NODE PRINT, NSET=SHIELD_OUTER\nU\n*END STEP\n"
    )
    base_dat = (
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.1000000E+01\n"
        "      1  3.000000E-04  0.000000E+00  0.000000E+00\n"
        "      2  4.000000E-04  0.000000E+00  0.000000E+00\n"
        " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.1000000E+01\n"
        "     10 -1.000000E-04  0.000000E+00  0.000000E+00\n"
    )

    def _mk_ccx(stem: str, inp_txt: str | None, dat_txt: str, sta_txt: str | None = None):
        dp = tmp_path / f"{stem}.dat"
        dp.write_text(dat_txt, encoding="utf-8")
        (tmp_path / f"{stem}.log").write_text(" Job finished\n", encoding="utf-8")
        if inp_txt is not None:
            (tmp_path / f"{stem}.inp").write_text(inp_txt, encoding="utf-8")
        if sta_txt is not None:
            (tmp_path / f"{stem}.sta").write_text(sta_txt, encoding="utf-8")
        return dp

    # --- F1: stale final step (.dat / .sta / MAPDL .out) & non-silent Fortran overflow truncation ---
    # 1a. ccxLate: step 2 prints only RF -> stale step 1 U MUST raise ValueError.
    late_dat = _mk_ccx(
        "f1_ccx_late",
        base_inp,
        base_dat
        + "                        S T E P       2\n"
        + "                                INCREMENT     1\n"
        + " total force (fx,fy,fz) for set VESSEL_BASE and time  0.2000000E+01\n"
        + "    3.0  0.0  0.0\n",
    )
    with pytest.raises(ValueError, match="Stale CalculiX"):
        clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=late_dat,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            u_num_um=5, revision="Rev B", qualified=True,
        )

    # 1b. finalMissing: .sta shows step 2 converged, .dat only printed U at step 1 -> ValueError.
    sta_2steps = (
        "SUMMARY OF JOB INFORMATION\n"
        "  STEP  INC  ATT  ITRS  TOT TIME  STEP TIME  INC TIME\n"
        "     1    1    1     1  1.000000   1.000000  1.000000\n"
        "     2    1    1     1  2.000000   1.000000  1.000000\n"
    )
    missing_dat = _mk_ccx("f1_final_missing", base_inp, base_dat, sta_txt=sta_2steps)
    with pytest.raises(ValueError, match="sibling .sta"):
        clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=missing_dat,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            u_num_um=5, revision="Rev B", qualified=True,
        )

    # 1c. finalFull: step 2 prints BOTH U sets matching .sta -> QUALIFIED using step 2 closure (1200 um)!
    full_dat = _mk_ccx(
        "f1_final_full",
        base_inp,
        base_dat
        + "                        S T E P       2\n"
        + "                                INCREMENT     1\n"
        + " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.2000000E+01\n"
        + "      1  1.000000E-03  0.000000E+00  0.000000E+00\n"
        + "      2  9.000000E-04  0.000000E+00  0.000000E+00\n"
        + " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.2000000E+01\n"
        + "     10 -2.000000E-04  0.000000E+00  0.000000E+00\n",
        sta_txt=sta_2steps,
    )
    rec_full = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=full_dat,
        cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
        u_num_um=5, revision="Rev B", qualified=True,
    )
    assert rec_full["status"] == "QUALIFIED" and rec_full["dg_thermal_um"] == 1200

    # 1d. ccxPartial: Fortran '*****' node overflow inside U block MUST raise ValueError (never silently truncate!).
    partial_dat = _mk_ccx(
        "f1_ccx_partial",
        base_inp,
        base_dat.replace("      2  4.000000E-04", "  *****  3.000000E-03"),
    )
    with pytest.raises(ValueError, match="Malformed or truncated"):
        clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=partial_dat,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            u_num_um=5, revision="Rev B", qualified=True,
        )

    # 1e. lateMAPDL: LOAD STEP=2 after step 1 PRINT U without new U tables -> ValueError.
    late_mapdl = tmp_path / "f1_late_mapdl.out"
    late_mapdl.write_text(
        "ANTYPE,STATIC\n"
        " LOAD STEP=1 SUBSTEP=1 TIME=1.0\n"
        " CMSEL,S,SHIELD_OUTER\n PRINT U NODAL SOLUTION\n NODE UX UY UZ\n 1 1e-4 0 0\n MAXIMUM ABSOLUTE VALUES\n"
        " CMSEL,S,VESSEL_INNER\n PRNSOL,U\n NODE UX UY UZ\n 2 -1e-4 0 0\n MAXIMUM ABSOLUTE VALUES\n"
        " LOAD STEP=2 SUBSTEP=1 TIME=2.0\nRUN COMPLETED\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Stale MAPDL"):
        clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="mech", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=late_mapdl,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            u_num_um=5, revision="Rev B", qualified=True,
        )

    # --- F2: forbid identical nset_a/nset_b (case-insensitive) & strict source_nsets schema ---
    good_dat = _mk_ccx("f2_good", base_inp, base_dat)
    for na, nb in (("VESSEL_INNER", "VESSEL_INNER"), ("vessel_inner", "VESSEL_INNER")):
        with pytest.raises(ValueError, match="distinct node sets"):
            clearance_evidence.extract_clearance_from_solver(
                clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
                nset_a=na, nset_b=nb, solver_path=good_dat,
                cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
                u_num_um=5, revision="Rev B", qualified=True,
            )

    for bad_sn in (
        {"nset_a": "A", "nset_b": "a", "method": "radial_xy"},
        {"nset_a": "A", "nset_b": "B", "method": "directional(x)"},
        {"nset_a": "A", "nset_b": "B", "method": "radial_xy", "direction": "+x"},
        {"nset_a": "A", "nset_b": "B", "method": "directional", "extra": "bad"},
    ):
        with pytest.raises(ValueError):
            clearance_evidence._validate_source_nsets(bad_sn)

    # --- F3: canonical unit_system + manifest & GCI cross-check ---
    man_si = tmp_path / "f3_manifest_si.json"
    man_si.write_text(json.dumps({
        "step_sha256": cad,
        "dat_sha256": clearance_evidence._sha256_file(good_dat),
        "inp_sha256": clearance_evidence._sha256_file(good_dat.with_suffix(".inp")),
        "unit_system": "SI-m",
    }), encoding="utf-8")
    # Alias SI_m_kg_s == SI-m passes and emits canonical "SI-m".
    rec_alias = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=good_dat,
        mesh_manifest_path=man_si, unit_system="SI_m_kg_s", closure_mode="directional", axis="x",
        u_num_um=5, revision="Rev B", qualified=True,
    )
    assert rec_alias["status"] == "QUALIFIED" and rec_alias["unit_system"] == "SI-m"
    # Mismatch MM-N-tonne-s vs manifest SI-m MUST raise ValueError!
    with pytest.raises(ValueError, match="unit_system mismatch"):
        clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=good_dat,
            mesh_manifest_path=man_si, unit_system="MM-N-tonne-s", closure_mode="directional", axis="x",
            u_num_um=5, revision="Rev B", qualified=True,
        )

    # --- F4: --solver-b multi-file path strictly capped at DIAGNOSTIC ---
    rec_sb = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=good_dat,
        solver_b_path=good_dat, cad_sha256=cad, unit_system="SI-m",
        closure_mode="directional", axis="x", u_num_um=5, revision="Rev B", qualified=True,
    )
    assert rec_sb["status"] == "DIAGNOSTIC"
    assert "multi_solver_unattested_secondary_input" in rec_sb["triad_envelope"]["open_limitations"]

    # --- F5 & F6: strict GCI report validation & lossless Decimal ceiling ---
    # Choose f1=0.000500 (matching good_dat directional closure 400 - (-100) = 500 um = 0.0005 m),
    # f2=0.0005072, f3=0.000536 -> exact p=2.0, gci_fine_abs = 1.25 * 7.2e-6 / 3 = 3.0e-6 m.
    rc_g = gci.main([
        "1.0", "0.000500", "2.0", "0.0005072", "4.0", "0.000536",
        "--formal-order", "2.0", "--abs-tol", "0.0002",
        "--mode", "cryo", "--revision", "Rev B", "--cad-sha256", cad, "--json",
    ])
    assert rc_g == 0
    gci_base = json.loads(capsys.readouterr().out)

    # F6: 0.000003000000000000000000001 m -> exact ceiling 4 um (NOT 3 um!), passes Q2 recomputation!
    gci_dec_p = tmp_path / "f6_decimal.json"
    gci_dec_txt = json.dumps(gci_base).replace(
        str(gci_base["gci_fine_abs"]), "0.000003000000000000000000001"
    )
    gci_dec_p.write_text(gci_dec_txt, encoding="utf-8")
    rec_f6 = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=good_dat,
        cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
        gci_report_path=gci_dec_p, revision="Rev B", qualified=True,
    )
    assert rec_f6["status"] == "QUALIFIED" and rec_f6["u_num_um"] == 4

    # F5: conflict (FAIL + valid=False with PASS envelope), bare (no envelope), wrong rev/mode -> DIAGNOSTIC!
    for tag, mod in (
        ("conflict", lambda d: d.update(status="FAIL", canonical_status="FAIL", valid=False)),
        ("bare", lambda d: (d.clear(), d.update(status="PASS", gci_fine_abs=1e-5))),
        ("wrong_rev", lambda d: d["triad_envelope"].update(revision="Rev A")),
        ("wrong_mode", lambda d: d["triad_envelope"].update(modes_checked=["other_mode"])),
    ):
        g_copy = json.loads(json.dumps(gci_base))
        mod(g_copy)
        gp = tmp_path / f"f5_{tag}.json"
        gp.write_text(json.dumps(g_copy), encoding="utf-8")
        rec_f5 = clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=good_dat,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            gci_report_path=gp, revision="Rev B", qualified=True,
        )
        assert rec_f5["status"] == "DIAGNOSTIC", f"F5 {tag} should be DIAGNOSTIC, got {rec_f5}"

    # F5: NaN in GCI JSON raises ValueError!
    gp_nan = tmp_path / "f5_nan.json"
    gp_nan.write_text('{"status":"PASS","gci_fine_abs":NaN}', encoding="utf-8")
    with pytest.raises(ValueError, match="Non-finite"):
        clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=good_dat,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            gci_report_path=gp_nan, revision="Rev B", qualified=True,
        )

    # --- X1: CalculiX non-spaced banners, no-inp bare U -> unknown, heatStatic & freqStatic -> unknown ---
    for stem, inp_txt, dat_txt in (
        ("x1_ccx_header", base_inp, " EIGENVALUE OUTPUT\n" + base_dat),
        ("x1_ccx_bucket", base_inp, " BUCKLING FACTOR OUTPUT\n" + base_dat),
        ("x1_ccx_nokind", None, base_dat),
        ("x1_ccx_comment_only", "** *STATIC\n", base_dat),
        ("x1_heat_static", "*STEP\n*HEAT TRANSFER\n*END STEP\n*STEP\n*STATIC\n*END STEP\n", base_dat),
        ("x1_freq_static", "*STEP\n*STATIC\n*END STEP\n*STEP\n*FREQUENCY\n5\n*END STEP\n", base_dat),
    ):
        dp = _mk_ccx(stem, inp_txt, dat_txt)
        ev = extract_solver.extract_solver_evidence(dp)
        assert ev["analysis_kind"] == "unknown", f"X1 {stem}: expected unknown, got {ev['analysis_kind']} ({ev['analysis_kinds']})"

    # --- X2: MAPDL comment stripping before ANTYPE, standalone MODAL ANALYSIS, numeric ANTYPE conflicts ---
    def _mk_mapdl(stem: str, hdr: str) -> Path:
        p = tmp_path / f"{stem}.out"
        p.write_text(
            f"{hdr}\n"
            " LOAD STEP=1 SUBSTEP=1 TIME=1.0\n"
            " CMSEL,S,SHIELD_OUTER\n PRINT U NODAL SOLUTION\n NODE UX UY UZ\n 1 3e-6 0 0\n MAXIMUM ABSOLUTE VALUES\n"
            " CMSEL,S,VESSEL_INNER\n PRNSOL,U\n NODE UX UY UZ\n 2 -1e-6 0 0\n MAXIMUM ABSOLUTE VALUES\n"
            "RUN COMPLETED\n",
            encoding="utf-8",
        )
        return p

    for stem, hdr, expected in (
        ("x2_comment_modal", "! ANTYPE,MODAL\nANTYPE,STATIC", "static"),
        ("x2_comment_buckle", "! ANTYPE,BUCKLE\nANTYPE,STATIC", "static"),
        ("x2_tunif_tm", "ANTYPE,STATIC\nTUNIF,70", "thermo_mechanical"),
        ("x2_bf_temp_tm", "ANTYPE,STATIC\nBF,ALL,TEMP,70", "thermo_mechanical"),
        ("x2_modal_banner_u", "MODAL ANALYSIS", "unknown"),
        ("x2_antype_static_modal", "ANTYPE,STATIC\nANTYPE,MODAL", "unknown"),
        ("x2_antype_2_static", "ANTYPE,2\nANTYPE,STATIC", "unknown"),
        ("x2_antype_static_2", "ANTYPE,STATIC\nANTYPE,2", "unknown"),
    ):
        mp = _mk_mapdl(stem, hdr)
        ev_m = extract_solver.extract_solver_evidence(mp, solver="mapdl")
        assert ev_m["analysis_kind"] == expected, f"X2 {stem}: expected {expected}, got {ev_m['analysis_kind']} ({ev_m['analysis_kinds']})"
        if expected == "unknown":
            rec_m = clearance_evidence.extract_clearance_from_solver(
                clearance_id="c1", mode="mech", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
                nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=mp,
                cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
                u_num_um=5, revision="Rev B", qualified=True,
            )
            assert rec_m["status"] == "DIAGNOSTIC" and rec_m["analysis_kind"] == "unknown"


def test_astra_triad11_round2_q1_q2_q11_q12_closed(tmp_path, capsys):
    import json

    cad = "e" * 64
    base_inp = (
        "*NSET, NSET=SHIELD_OUTER\n1\n*NSET, NSET=VESSEL_INNER\n10\n"
        "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n"
        "*NODE PRINT, NSET=SHIELD_OUTER\nU\n*END STEP\n"
    )
    base_dat = (
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.1000000E+01\n"
        "      1  3.000000E-04  4.000000E-04  0.000000E+00\n"
        " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.1000000E+01\n"
        "     10 -1.843912E-04  0.000000E+00  0.000000E+00\n"
    )
    dp = tmp_path / "r2_tm.dat"
    dp.write_text(base_dat, encoding="utf-8")
    (tmp_path / "r2_tm.inp").write_text(base_inp, encoding="utf-8")
    (tmp_path / "r2_tm.log").write_text(" Job finished\n", encoding="utf-8")

    # --- Q1: directional source_nsets MUST carry strict canonical direction (+x/-x/... or unit nx,ny,nz) ---
    # 1a. Missing or malformed direction when method=='directional' MUST fail validation!
    for bad_sn in (
        {"nset_a": "SHIELD_OUTER", "nset_b": "VESSEL_INNER", "method": "directional"},
        {"nset_a": "SHIELD_OUTER", "nset_b": "VESSEL_INNER", "method": "directional", "direction": "x"},
        {"nset_a": "SHIELD_OUTER", "nset_b": "VESSEL_INNER", "method": "directional", "direction": "3,4,0"},
        {"nset_a": "SHIELD_OUTER", "nset_b": "VESSEL_INNER", "method": "directional", "direction": "0,0,0"},
        {"nset_a": "SHIELD_OUTER", "nset_b": "VESSEL_INNER", "method": "directional", "direction": "1, 0, 0"},
        {"nset_a": "SHIELD_OUTER", "nset_b": "VESSEL_INNER", "method": "directional", "direction": "abc"},
    ):
        with pytest.raises(ValueError):
            clearance_evidence._validate_source_nsets(bad_sn)

    # 1b. Non-unit --normal '3,4,0' emits unit-normalized '0.6,0.8,0' and passes strict validator!
    rec_norm = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp,
        cad_sha256=cad, unit_system="SI-m", closure_mode="directional", normal="3,4,0",
        u_num_um=3, revision="Rev B", qualified=True,
    )
    assert rec_norm["status"] == "QUALIFIED"
    assert rec_norm["source_nsets"] == {
        "nset_a": "SHIELD_OUTER",
        "nset_b": "VESSEL_INNER",
        "method": "directional",
        "direction": "0.6,0.8,0",
    }
    clearance_evidence.validate_working_clearance_fem(rec_norm)

    # --- Q2: GCI QoI binding (B1 otherQoI) + independent gci_fine_abs recomputation (B1 edited, skipped) ---
    # Honest matching GCI for directional +x closure = 3e-4 - (-1.843912e-4) = 0.0004843912 m
    rc_ok = gci.main([
        "1.0", "0.0004843912", "2.0", "0.0004789755", "4.0", "0.0004552967",
        "--formal-order", "2.0", "--mode", "cryo", "--revision", "Rev B",
        "--cad-sha256", cad, "--canonical-status", "--json",
    ])
    assert rc_ok == 0
    gci_honest = json.loads(capsys.readouterr().out)
    assert abs(gci_honest["f1"] - 0.0004843912) < 1e-12
    gp_ok = tmp_path / "r2_gci_ok.json"
    gp_ok.write_text(json.dumps(gci_honest), encoding="utf-8")

    rec_ok = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp,
        cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
        gci_report_path=gp_ok, revision="Rev B", qualified=True,
    )
    assert rec_ok["status"] == "QUALIFIED" and rec_ok["dg_thermal_um"] == 485 and rec_ok["u_num_um"] == 3

    # 2a. B1 otherQoI: genuine PASS GCI on 10x smaller QoI -> DIAGNOSTIC!
    rc_other = gci.main([
        "1.0", "0.00004843912", "2.0", "0.00004789755", "4.0", "0.00004552967",
        "--formal-order", "2.0", "--mode", "cryo", "--revision", "Rev B",
        "--cad-sha256", cad, "--canonical-status", "--json",
    ])
    assert rc_other == 0
    gp_other = tmp_path / "r2_gci_other_qoi.json"
    gp_other.write_text(capsys.readouterr().out, encoding="utf-8")
    rec_other = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp,
        cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
        gci_report_path=gp_other, revision="Rev B", qualified=True,
    )
    assert rec_other["status"] == "DIAGNOSTIC"

    # 2b. B1 reversedSets / negX against honest GCI: closure=0 mismatches f1=0.0004843912 -> DIAGNOSTIC!
    for label, extra in (
        ("reversedSets", {"nset_a": "VESSEL_INNER", "nset_b": "SHIELD_OUTER", "axis": "x"}),
        ("negX", {"nset_a": "SHIELD_OUTER", "nset_b": "VESSEL_INNER", "axis": "-x"}),
    ):
        rec_flip = clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            solver_path=dp, cad_sha256=cad, unit_system="SI-m", closure_mode="directional",
            gci_report_path=gp_ok, revision="Rev B", qualified=True, **extra,
        )
        assert rec_flip["status"] == "DIAGNOSTIC", f"Q1/Q2 {label} must not qualify"

    # 2c. B1 edited (shrunk gci_fine_abs=1e-7) & skipped (non-canonical skipped_checks) -> DIAGNOSTIC & never shrinks u_num_um!
    g_edited = json.loads(json.dumps(gci_honest))
    g_edited["gci_fine_abs"] = 1e-7
    gp_edited = tmp_path / "r2_gci_edited.json"
    gp_edited.write_text(json.dumps(g_edited), encoding="utf-8")
    rec_edited = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp,
        cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
        gci_report_path=gp_edited, revision="Rev B", qualified=True,
    )
    assert rec_edited["status"] == "DIAGNOSTIC" and rec_edited["u_num_um"] == 3

    g_skip = json.loads(json.dumps(gci_honest))
    g_skip["triad_envelope"]["skipped_checks"] = ["solver_qualification"]
    gp_skip = tmp_path / "r2_gci_skipped.json"
    gp_skip.write_text(json.dumps(g_skip), encoding="utf-8")
    rec_skip = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp,
        cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
        gci_report_path=gp_skip, revision="Rev B", qualified=True,
    )
    assert rec_skip["status"] == "DIAGNOSTIC"

    # --- Q11: B7 GCI triad_envelope structural attacks (emptyModes/noMode/noRev/noCAD/otherChecks/invalidChecks/noChecks) ---
    for tag, mut in (
        ("emptyModes", lambda e: e.__setitem__("modes_checked", [])),
        ("noMode", lambda e: e.pop("modes_checked")),
        ("nullMode", lambda e: e.__setitem__("modes_checked", [None])),
        ("noRev", lambda e: e.pop("revision")),
        ("nullRev", lambda e: e.__setitem__("revision", None)),
        ("noCAD", lambda e: e.pop("cad_sha256")),
        ("nullCAD", lambda e: e.__setitem__("cad_sha256", None)),
        ("otherChecks", lambda e: e.__setitem__("checked_items", ["dummy"])),
        ("invalidChecks", lambda e: e.__setitem__("checked_items", [None])),
        ("noChecks", lambda e: e.__setitem__("checked_items", [])),
    ):
        g_bad = json.loads(json.dumps(gci_honest))
        mut(g_bad["triad_envelope"])
        gp_bad = tmp_path / f"r2_q11_{tag}.json"
        gp_bad.write_text(json.dumps(g_bad), encoding="utf-8")
        rec_q11 = clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            gci_report_path=gp_bad, revision="Rev B", qualified=True,
        )
        assert rec_q11["status"] == "DIAGNOSTIC", f"Q11 {tag} must be DIAGNOSTIC, got {rec_q11}"

    # --- Q12: MAPDL ANTYPE,BUCKLE + PRNSOL,U (without buckling factors) -> 'unknown' & DIAGNOSTIC ---
    for tag, hdr in (
        ("antype_buckle_u", "ANTYPE,BUCKLE"),
        ("antype_1_u", "ANTYPE,1"),
        ("banner_buckle_u", "BUCKLING ANALYSIS"),
    ):
        mp = tmp_path / f"r2_q12_{tag}.out"
        mp.write_text(
            f"{hdr}\n"
            " LOAD STEP=1 SUBSTEP=1 TIME=1.0\n"
            " CMSEL,S,SHIELD_OUTER\n PRINT U NODAL SOLUTION\n NODE UX UY UZ\n 1 3e-6 0 0\n MAXIMUM ABSOLUTE VALUES\n"
            " CMSEL,S,VESSEL_INNER\n PRNSOL,U\n NODE UX UY UZ\n 2 -1e-6 0 0\n MAXIMUM ABSOLUTE VALUES\n"
            "RUN COMPLETED\n",
            encoding="utf-8",
        )
        ev_q12 = extract_solver.extract_solver_evidence(mp, solver="mapdl")
        assert ev_q12["analysis_kind"] == "unknown", f"Q12 {tag}: expected unknown, got {ev_q12['analysis_kind']}"
        rec_q12 = clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="mech", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=mp,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            u_num_um=5, revision="Rev B", qualified=True,
        )
        assert rec_q12["status"] == "DIAGNOSTIC" and rec_q12["analysis_kind"] == "unknown"


def test_astra_triad11_round3_r3_01_r3_02_r3_03_closed(tmp_path, capsys):
    import json

    cad = "f" * 64

    # --- R3-01: NSET completeness & duplicate/foreign node ID rejection (*INCLUDE + *NSET, GENERATE) ---
    inc_nsets = tmp_path / "r3_nsets.inc"
    inc_nsets.write_text(
        "** comment line must be ignored\n"
        "*NSET, NSET=SHIELD_OUTER, GENERATE\n"
        "100, 102, 1\n"
        "*NSET, NSET=VESSEL_INNER\n"
        "262, 502, 507, 510\n",
        encoding="utf-8",
    )
    inp_txt = (
        "*INCLUDE, INPUT=r3_nsets.inc\n"
        "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n"
        "*NODE PRINT, NSET=SHIELD_OUTER\nU\n"
        "*NODE PRINT, NSET=VESSEL_INNER\nU\n"
        "*END STEP\n"
    )
    sta_ok = (
        "SUMMARY OF JOB INFORMATION\n"
        "  STEP      INC     ATT  ITRS     TOT TIME     STEP TIME      INC TIME\n"
        "     1          1     1     1  0.100000E+01  0.100000E+01  0.100000E+01\n"
    )
    dat_whole = (
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.1000000E+01\n"
        "     100  1.500000E-04  0.000000E+00  0.000000E+00\n"
        "     101  1.531230E-04  0.000000E+00  0.000000E+00\n"
        "     102  1.500000E-04  0.000000E+00  0.000000E+00\n"
        " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.1000000E+01\n"
        "     262  0.000000E+00  0.000000E+00  0.000000E+00\n"
        "     502 -3.258525E-04  0.000000E+00  0.000000E+00\n"
        "     507 -3.258525E-04  0.000000E+00  0.000000E+00\n"
        "     510 -3.258525E-04  0.000000E+00  0.000000E+00\n"
    )

    def _mk_r3(stem: str, dat_s: str, sta_s: str = sta_ok, inp_s: str = inp_txt):
        dp = tmp_path / f"{stem}.dat"
        dp.write_text(dat_s, encoding="utf-8")
        (tmp_path / f"{stem}.inp").write_text(inp_s, encoding="utf-8")
        (tmp_path / f"{stem}.sta").write_text(sta_s, encoding="utf-8")
        (tmp_path / f"{stem}.log").write_text(" Job finished\n", encoding="utf-8")
        return dp

    # Control (C8 real_whole): exact node set match via *INCLUDE + GENERATE -> QUALIFIED, 479 um!
    dp_whole = _mk_r3("r3_whole", dat_whole)
    rec_whole = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_whole,
        cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
        u_num_um=3, uncertainty_kind="interval_bound", revision="Rev B", qualified=True,
    )
    assert rec_whole["status"] == "QUALIFIED" and rec_whole["dg_thermal_um"] == 479

    # C8 real_cut, real_gap, real_dup & C1 dropNode, repeatNode, foreignNode -> ALL MUST RAISE ValueError!
    r3_01_mutations = {
        "real_cut": dat_whole[:dat_whole.index("     502 ")],
        "real_gap": dat_whole.replace("     502 -3.258525E-04  0.000000E+00  0.000000E+00\n", ""),
        "real_dup": dat_whole.replace(
            "     502 -3.258525E-04  0.000000E+00  0.000000E+00\n"
            "     507 -3.258525E-04  0.000000E+00  0.000000E+00\n"
            "     510 -3.258525E-04  0.000000E+00  0.000000E+00\n",
            "     262  0.000000E+00  0.000000E+00  0.000000E+00\n" * 3,
        ),
        "drop_gen_node": dat_whole.replace("     101  1.531230E-04  0.000000E+00  0.000000E+00\n", ""),
        "foreign_node": dat_whole.replace("     101 ", "  999999 "),
    }
    for tag, bad_dat in r3_01_mutations.items():
        dp_bad = _mk_r3(f"r3_01_{tag}", bad_dat)
        with pytest.raises(ValueError):
            clearance_evidence.extract_clearance_from_solver(
                clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
                nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_bad,
                cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
                u_num_um=3, uncertainty_kind="interval_bound", revision="Rev B", qualified=True,
            )

    # Missing NSET definition in .inp -> MUST RAISE ValueError!
    dp_no_nset = _mk_r3(
        "r3_01_no_nset",
        dat_whole,
        inp_s="*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n*END STEP\n",
    )
    with pytest.raises(ValueError, match="not defined"):
        clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_no_nset,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            u_num_um=3, uncertainty_kind="interval_bound", revision="Rev B", qualified=True,
        )

    # --- R3-02: STA vs DAT time verification (C1 datTime / staTime + corrupt STA) ---
    dp_dat_time = _mk_r3("r3_02_dat_time", dat_whole.replace("0.1000000E+01", "0.1000000E+00"))
    with pytest.raises(ValueError, match="mismatches sibling .sta"):
        clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_dat_time,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            u_num_um=3, uncertainty_kind="interval_bound", revision="Rev B", qualified=True,
        )

    dp_sta_time = _mk_r3("r3_02_sta_time", dat_whole, sta_s=sta_ok.replace("0.100000E+01", "0.200000E+01"))
    with pytest.raises(ValueError, match="mismatches sibling .sta"):
        clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_sta_time,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            u_num_um=3, uncertainty_kind="interval_bound", revision="Rev B", qualified=True,
        )

    dp_corrupt_sta = _mk_r3("r3_02_bad_sta", dat_whole, sta_s=sta_ok + "     1   1   1\n")
    with pytest.raises(ValueError, match="Corrupted/incomplete sibling .sta"):
        clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_corrupt_sta,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            u_num_um=3, uncertainty_kind="interval_bound", revision="Rev B", qualified=True,
        )

    # --- R3-03: Full 3-grid GCI recomputation (C6 changeP / badCoarse / missingF3 / noData / rMismatch / good) ---
    # Honest closure on dp_whole = 1.531230e-4 - (-3.258525e-4) = 0.0004789755 m
    rc_g3 = gci.main([
        "1.0", "0.0004789755", "2.0", "0.0004735000", "4.0", "0.0004500000",
        "--formal-order", "2.0", "--mode", "cryo", "--revision", "Rev B",
        "--cad-sha256", cad, "--canonical-status", "--json",
    ])
    assert rc_g3 == 0
    gci_good = json.loads(capsys.readouterr().out)
    gp_good = tmp_path / "r3_03_good.json"
    gp_good.write_text(json.dumps(gci_good), encoding="utf-8")

    rec_g3_ok = clearance_evidence.extract_clearance_from_solver(
        clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
        nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_whole,
        cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
        gci_report_path=gp_good, revision="Rev B", qualified=True,
    )
    assert rec_g3_ok["status"] == "QUALIFIED" and rec_g3_ok["u_num_um"] == 3

    for tag in ("changeP", "badCoarse", "missingF3", "noData", "rMismatch"):
        g_mod = json.loads(json.dumps(gci_good))
        if tag == "changeP":
            g_mod["observed_order_p"] = 4
            g_mod["gci_fine_abs"] = 1.25 * g_mod["qoi_change_21_abs"] / 15.0
            g_mod["gci_fine_pct"] = 100.0 * g_mod["gci_fine_abs"] / g_mod["f1"]
        elif tag == "badCoarse":
            g_mod["f3"] = 2.0 * g_mod["f1"]
        elif tag == "missingF3":
            g_mod.pop("f3")
        elif tag == "noData":
            for k in ("f1", "f2", "f3", "h1", "h2", "h3"):
                g_mod.pop(k, None)
        elif tag == "rMismatch":
            g_mod["r32"] = 0.2
        gp_mod = tmp_path / f"r3_03_{tag}.json"
        gp_mod.write_text(json.dumps(g_mod), encoding="utf-8")
        rec_mod = clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_whole,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            gci_report_path=gp_mod, revision="Rev B", qualified=True,
        )
        assert rec_mod["status"] == "DIAGNOSTIC", f"R3-03 {tag} must be DIAGNOSTIC, got {rec_mod}"
        if tag == "changeP":
            # Must NOT shrink u_num_um to 1 um when honest 3-grid recomputation gives 3 um!
            assert rec_mod["u_num_um"] == 3


def test_astra_triad11_round4_r4_01_to_r4_04_and_r4_12_closed(tmp_path, capsys):
    import json
    from decimal import Decimal
    from fractions import Fraction

    cad = "1" * 64

    # --- R4-01 (D1): CalculiX space-insensitive keyword & NSET parameter parsing ---
    for kind, hdr2 in (
        ("normal", "*NSET, NSET=VESSEL_INNER"),
        ("spaced", "*NSET, NSET = VESSEL_INNER"),
        ("skw", "*N SET, NSET=VESSEL_INNER"),
        ("spaced_gen", "*N SET, NSET = VESSEL_INNER, GEN ERATE"),
    ):
        inp_p = tmp_path / f"d1_{kind}.inp"
        body2 = "502, 504, 1\n" if kind == "spaced_gen" else "502, 503, 504\n"
        inp_p.write_text(
            "*NSET, NSET = SHIELD_OUTER\n100\n"
            "*NSET, NSET=VESSEL_INNER\n262\n"
            f"{hdr2}\n{body2}"
            "*ST EP\n*ST ATIC\n*TEMPER ATURE\nNALL, 70.0\n*END STEP\n",
            encoding="utf-8",
        )
        nsets = clearance_evidence._parse_ccx_inp_nsets(inp_p)
        assert nsets["SHIELD_OUTER"] == {100}, f"D1 {kind}: {nsets}"
        assert nsets["VESSEL_INNER"] == {262, 502, 503, 504}, f"D1 {kind}: {nsets}"

        # Truncated .dat with ONLY node 262 MUST be rejected (cannot give QUALIFIED 154 um!).
        dat_p = tmp_path / f"d1_{kind}.dat"
        dat_p.write_text(
            "                        S T E P       1\n"
            "                                INCREMENT     1\n"
            " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.1000000E+01\n"
            "     100  1.540000E-04  0.000000E+00  0.000000E+00\n"
            " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.1000000E+01\n"
            "     262  0.000000E+00  0.000000E+00  0.000000E+00\n",
            encoding="utf-8",
        )
        (tmp_path / f"d1_{kind}.log").write_text(" Job finished\n", encoding="utf-8")
        (tmp_path / f"d1_{kind}.sta").write_text(
            "SUMMARY OF JOB INFORMATION\n"
            "  STEP      INC     ATT  ITRS     TOT TIME     STEP TIME      INC TIME\n"
            "     1          1     1     1  0.100000E+01  0.100000E+01  0.100000E+01\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="Incomplete/corrupted|node set mismatch"):
            clearance_evidence.extract_clearance_from_solver(
                clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
                nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dat_p,
                cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
                u_num_um=3, uncertainty_kind="interval_bound", revision="Rev B", qualified=True,
            )

    # --- R4-02 (D2): strict TOT TIME printed-token rounding-interval overlap & trailing U ---
    assert clearance_evidence._times_match_printed_tokens("0.1000000E+01", "0.100000E+01") is True
    assert clearance_evidence._times_match_printed_tokens("0.3333333E+00", "0.333333E+00") is True
    assert clearance_evidence._times_match_printed_tokens("0.1000000E-07", "0.100000E-05") is False
    assert clearance_evidence._times_match_printed_tokens("0.1000000E+01", "0.200000E+01") is False

    base_inp_d2 = (
        "*NSET, NSET=SHIELD_OUTER\n1\n*NSET, NSET=VESSEL_INNER\n2\n"
        "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n*END STEP\n"
    )
    base_dat_d2 = (
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.1000000E+01\n"
        "       1  3.000000E-04  0.000000E+00  0.000000E+00\n"
        " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.1000000E+01\n"
        "       2 -1.843912E-04  0.000000E+00  0.000000E+00\n"
    )
    base_sta_d2 = (
        "SUMMARY OF JOB INFORMATION\n"
        "  STEP      INC     ATT  ITRS     TOT TIME     STEP TIME      INC TIME\n"
        "     1          1     1     1  0.100000E+01  0.100000E+01  0.100000E+01\n"
    )
    for tag, dat_s, sta_s in (
        ("short_time", base_dat_d2.replace("0.1000000E+01", "0.1000000E-07"), base_sta_d2.replace("0.100000E+01", "0.100000E-05")),
        ("onlytot", base_dat_d2, base_sta_d2.replace("0.100000E+01", "0.200000E+01", 1)),
        ("nonnumeric", base_dat_d2, base_sta_d2.replace("0.100000E+01", "NaN", 1)),
        ("lateunconverged", base_dat_d2, base_sta_d2 + "     1   2   1U    4   0.110000E+01  0.110000E+01  0.100000E+00\n"),
    ):
        dp = tmp_path / f"d2_{tag}.dat"
        dp.write_text(dat_s, encoding="utf-8")
        (tmp_path / f"d2_{tag}.inp").write_text(base_inp_d2, encoding="utf-8")
        (tmp_path / f"d2_{tag}.sta").write_text(sta_s, encoding="utf-8")
        (tmp_path / f"d2_{tag}.log").write_text(" Job finished\n", encoding="utf-8")
        with pytest.raises(ValueError):
            clearance_evidence.extract_clearance_from_solver(
                clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
                nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp,
                cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
                u_num_um=3, uncertainty_kind="interval_bound", revision="Rev B", qualified=True,
            )

    # --- R4-03 (D8): exact Fraction GCI ceiling (equal -> 2, barelyAbove -> 3, exact_f3_in_json -> 3) ---
    dp_ok = tmp_path / "d8_ok.dat"
    dp_ok.write_text(base_dat_d2, encoding="utf-8")
    (tmp_path / "d8_ok.inp").write_text(base_inp_d2, encoding="utf-8")
    (tmp_path / "d8_ok.sta").write_text(base_sta_d2, encoding="utf-8")
    (tmp_path / "d8_ok.log").write_text(" Job finished\n", encoding="utf-8")

    for key, f3_str, exp_u in (
        ("equal", "0.0004634912", 2),
        ("barelyAbove", "0.0004634912000000000001", 3),
        ("above", "0.00046349121", 3),
    ):
        rc_d8 = gci.main([
            "1", "0.0004843912", "2", "0.0004799912", "4", f3_str,
            "--formal-order", "2", "--json", "--canonical-status",
            "--mode", "cryo", "--revision", "Rev B", "--cad-sha256", cad,
        ])
        assert rc_d8 == 0
        raw_json = capsys.readouterr().out
        gp = tmp_path / f"d8_{key}.json"
        gp.write_text(raw_json, encoding="utf-8")
        rec_d8 = clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_ok,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            gci_report_path=gp, revision="Rev B", qualified=True,
        )
        assert rec_d8["status"] == "QUALIFIED" and rec_d8["u_num_um"] == exp_u, f"D8 {key}: {rec_d8}"

        if key == "barelyAbove":
            # Also verify exact_f3_in_json (even if f3_str is stripped and f3 carries the 22-digit token!)
            g_no_str = json.loads(raw_json)
            for sk in [k for k in list(g_no_str) if k.endswith("_str")]:
                g_no_str.pop(sk)
            txt_exact = json.dumps(g_no_str).replace('"f3": 0.0004634912,', f'"f3": {f3_str},')
            assert f3_str in txt_exact
            gp_ex = tmp_path / "d8_exact_f3_in_json.json"
            gp_ex.write_text(txt_exact, encoding="utf-8")
            rec_ex = clearance_evidence.extract_clearance_from_solver(
                clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
                nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_ok,
                cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
                gci_report_path=gp_ex, revision="Rev B", qualified=True,
            )
            assert rec_ex["status"] == "QUALIFIED" and rec_ex["u_num_um"] == 3

    # Non-uniform refinement ratio (h3=4.001): certified 80-digit upper bound yields 3 um (> 2.0092 um).
    u_nonunif, gci_upper = clearance_evidence._exact_or_certified_gci_abs_um_ceil(
        Decimal("1"), Decimal("0.0004843912"),
        Decimal("2"), Decimal("0.0004789755"),
        Decimal("4.001"), Decimal("0.0004552967"),
        Decimal("1.25"), Fraction(1_000_000),
    )
    assert u_nonunif == 3 and gci_upper > Decimal("0.000002009")

    # --- R4-04 (D9): check BOTH unit_system and unitSystem in mesh_manifest, gci_report & triad_envelope ---
    base_mm = {
        "step_sha256": cad,
        "dat_sha256": clearance_evidence._sha256_file(dp_ok),
        "inp_sha256": clearance_evidence._sha256_file(dp_ok.with_suffix(".inp")),
    }
    gp_d9_base = tmp_path / "d8_equal.json"
    for key in ("snake", "camel", "both"):
        mm_mod = dict(base_mm)
        if key == "snake":
            mm_mod["unit_system"] = "MM-N-tonne-s"
        elif key == "camel":
            mm_mod["unitSystem"] = "MM-N-tonne-s"
        else:
            mm_mod["unit_system"] = "SI-m"
            mm_mod["unitSystem"] = "MM-N-tonne-s"
        pm = tmp_path / f"d9_mm_{key}.json"
        pm.write_text(json.dumps(mm_mod), encoding="utf-8")
        with pytest.raises(ValueError):
            clearance_evidence.extract_clearance_from_solver(
                clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
                nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_ok,
                mesh_manifest_path=pm, unit_system="SI-m", closure_mode="directional", axis="x",
                gci_report_path=gp_d9_base, revision="Rev B", qualified=True,
            )

    for key in ("gSnake", "gCamel", "gBoth", "gEnvConflict"):
        g_mod = json.loads(gp_d9_base.read_text(encoding="utf-8"))
        if key == "gSnake":
            g_mod["unit_system"] = "MM-N-tonne-s"
        elif key == "gCamel":
            g_mod["unitSystem"] = "MM-N-tonne-s"
        elif key == "gBoth":
            g_mod["unit_system"] = "SI-m"
            g_mod["unitSystem"] = "MM-N-tonne-s"
        else:
            g_mod["unit_system"] = "SI-m"
            g_mod["triad_envelope"]["unitSystem"] = "MM-N-tonne-s"
        gm = tmp_path / f"d9_gci_{key}.json"
        gm.write_text(json.dumps(g_mod), encoding="utf-8")
        with pytest.raises(ValueError):
            clearance_evidence.extract_clearance_from_solver(
                clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
                nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_ok,
                cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
                gci_report_path=gm, revision="Rev B", qualified=True,
            )

    # --- R4-12 (D6) & R4-11 (§8.1-§8.2): exact vector syntax, Fraction norm^2 bounds & ASCII NSETs ---
    assert clearance_evidence._validate_direction("0.6,0.8,0") == "0.6,0.8,0"
    assert clearance_evidence._validate_direction("-0.6,-0.8,0") == "-0.6,-0.8,0"
    for bad_dir in ("1.0000014,0,0", "1.000002,0,0", "6e-1,8e-1,0", "+0.6,+0.8,0", "0.9999989,0,0"):
        with pytest.raises(ValueError):
            clearance_evidence._validate_direction(bad_dir)

    # Reject U+00A0 non-breaking space in NSET names (§8.2)
    with pytest.raises(ValueError):
        clearance_evidence._validate_source_nsets({
            "nset_a": "\u00a0SHIELD_OUTER",
            "nset_b": "VESSEL_INNER",
            "method": "directional",
            "direction": "+x",
        })


def test_astra_triad11_round5_r5_01_r5_02_r5_10_closed(tmp_path, capsys):
    import json

    cad = "2" * 64
    sta_ok = (
        "SUMMARY OF JOB INFORMATION\n"
        "  STEP      INC     ATT  ITRS     TOT TIME     STEP TIME      INC TIME\n"
        "     1          1     1     1  0.100000E+01  0.100000E+01  0.100000E+01\n"
    )

    # --- R5-01 (E2): CalculiX '+502', inner-space NSET refs ('TIP SET'), unquoted '*INCLUDE, INPUT=ti ps.inc' ---
    (tmp_path / "tips.inc").write_text(
        "*NSET, NSET=TIPSET\n+502, +507\n",
        encoding="utf-8",
    )
    e2_cases = {
        "sign": (
            "*NSET,NSET=SHIELD_OUTER\n+100\n"
            "*NSET,NSET=VESSEL_INNER\n262, +502,+507,+510,+515,+518\n"
            "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n*END STEP\n",
            {262, 502, 507, 510, 515, 518},
        ),
        "innerSpace": (
            "*NSET,NSET=SHIELD_OUTER\n100\n"
            "*NSET,NSET=TIPSET\n502, 507\n"
            "*NSET,NSET=VESSEL_INNER\n262, TIP SET\n"
            "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n*END STEP\n",
            {262, 502, 507},
        ),
        "incSpace": (
            "*NSET,NSET=SHIELD_OUTER\n100\n"
            "*INCLUDE,INPUT=ti ps.inc\n"
            "*NSET,NSET=VESSEL_INNER\n262, TIP SET\n"
            "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n*END STEP\n",
            {262, 502, 507},
        ),
        "signedGen": (
            "*NSET,NSET=SHIELD_OUTER\n+100\n"
            "*NSET,NSET=VESSEL_INNER,GENERATE\n+262, +264, +1\n"
            "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n*END STEP\n",
            {262, 263, 264},
        ),
    }
    for tag, (inp_s, exp_vessel) in e2_cases.items():
        inp_p = tmp_path / f"e2_{tag}.inp"
        inp_p.write_text(inp_s, encoding="utf-8")
        nsets = clearance_evidence._parse_ccx_inp_nsets(inp_p)
        assert nsets["SHIELD_OUTER"] == {100}, f"E2 {tag}: {nsets}"
        assert nsets["VESSEL_INNER"] == exp_vessel, f"E2 {tag}: {nsets}"

        # Complete .dat -> QUALIFIED 479 um
        v_lines = []
        for nid in sorted(exp_vessel):
            ux = "0.000000E+00" if nid == 262 else "-3.258525E-04"
            v_lines.append(f"  {nid:6d} {ux}  0.000000E+00  0.000000E+00\n")
        dat_full = (
            "                        S T E P       1\n"
            "                                INCREMENT     1\n"
            " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.1000000E+01\n"
            "     100  1.531230E-04  0.000000E+00  0.000000E+00\n"
            " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.1000000E+01\n"
            + "".join(v_lines)
        )
        dp_full = tmp_path / f"e2_{tag}.dat"
        dp_full.write_text(dat_full, encoding="utf-8")
        (tmp_path / f"e2_{tag}.sta").write_text(sta_ok, encoding="utf-8")
        (tmp_path / f"e2_{tag}.log").write_text(" Job finished\n", encoding="utf-8")
        rec_ok = clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_full,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            u_num_um=3, uncertainty_kind="interval_bound", revision="Rev B", qualified=True,
        )
        assert rec_ok["status"] == "QUALIFIED" and rec_ok["dg_thermal_um"] == 479, f"E2 {tag} full: {rec_ok}"

        # Cut .dat (only node 262) MUST FAIL CLOSED (never QUALIFIED 154 um!)
        dat_cut = (
            "                        S T E P       1\n"
            "                                INCREMENT     1\n"
            " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.1000000E+01\n"
            "     100  1.531230E-04  0.000000E+00  0.000000E+00\n"
            " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.1000000E+01\n"
            "     262  0.000000E+00  0.000000E+00  0.000000E+00\n"
        )
        dp_cut = tmp_path / f"e2_{tag}_cut.dat"
        dp_cut.write_text(dat_cut, encoding="utf-8")
        (tmp_path / f"e2_{tag}_cut.inp").write_text(inp_s, encoding="utf-8")
        (tmp_path / f"e2_{tag}_cut.sta").write_text(sta_ok, encoding="utf-8")
        (tmp_path / f"e2_{tag}_cut.log").write_text(" Job finished\n", encoding="utf-8")
        with pytest.raises(ValueError):
            clearance_evidence.extract_clearance_from_solver(
                clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
                nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_cut,
                cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
                u_num_um=3, uncertainty_kind="interval_bound", revision="Rev B", qualified=True,
            )

    # Missing *INCLUDE, unresolved NSET reference, and bad signed/non-positive IDs MUST fail closed!
    p_miss_inc = tmp_path / "e2_miss_inc.inp"
    p_miss_inc.write_text("*INCLUDE, INPUT=does_not_exist.inc\n*NSET,NSET=A\n1\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        clearance_evidence._parse_ccx_inp_nsets(p_miss_inc)

    for bad_tag, bad_body in (
        ("unresolved_ref", "*NSET,NSET=A\n1, NO_SUCH_SET\n"),
        ("zero_id", "*NSET,NSET=A\n0\n"),
        ("neg_id", "*NSET,NSET=A\n-5\n"),
        ("bare_plus", "*NSET,NSET=A\n+\n"),
    ):
        p_bad = tmp_path / f"e2_{bad_tag}.inp"
        p_bad.write_text(bad_body, encoding="utf-8")
        with pytest.raises(ValueError):
            clearance_evidence._parse_ccx_inp_nsets(p_bad)

    # Shared base fixture with exact closure = 0.0004843912 m for E6 and E1
    dp_base = tmp_path / "e6_e1_base.dat"
    dp_base.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.1000000E+01\n"
        "       1  3.000000E-04  0.000000E+00  0.000000E+00\n"
        " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.1000000E+01\n"
        "       2 -1.843912E-04  0.000000E+00  0.000000E+00\n",
        encoding="utf-8",
    )
    (tmp_path / "e6_e1_base.inp").write_text(
        "*NSET,NSET=SHIELD_OUTER\n1\n*NSET,NSET=VESSEL_INNER\n2\n"
        "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n*END STEP\n",
        encoding="utf-8",
    )
    (tmp_path / "e6_e1_base.sta").write_text(sta_ok, encoding="utf-8")
    (tmp_path / "e6_e1_base.log").write_text(" Job finished\n", encoding="utf-8")

    # --- R5-02 (E6): authoritative <k>_str vs numeric <k> (no mantissa-length downgrade!) ---
    rc_ba = gci.main([
        "1", "0.0004843912", "2", "0.0004799912", "4", "0.0004634912000000000001",
        "--formal-order", "2", "--json", "--canonical-status",
        "--mode", "cryo", "--revision", "Rev B", "--cad-sha256", cad,
    ])
    assert rc_ba == 0
    raw_ba = capsys.readouterr().out
    assert '"f3": 0.0004634912,' in raw_ba
    assert '"f3_str": "0.0004634912000000000001"' in raw_ba

    e6_variants = (
        ("e6_orig", raw_ba, "QUALIFIED", 3),
        (
            "e6_longerNumber",
            raw_ba.replace('"f3": 0.0004634912,', '"f3": 0.000463491200000000000000,'),
            "QUALIFIED",
            3,
        ),
        (
            "e6_restore",
            raw_ba.replace('"f3": 0.0004634912,', '"f3": 0.0004634912000000000001,'),
            "QUALIFIED",
            3,
        ),
        (
            "e6_shortString",
            raw_ba.replace('"f3": 0.0004634912,', '"f3": 0.0004634912000000000001,').replace(
                '"f3_str": "0.0004634912000000000001"',
                '"f3_str": "0.0004634912000000000000"',
            ),
            "DIAGNOSTIC",
            None,
        ),
    )
    for tag, txt, exp_status, exp_u in e6_variants:
        gp = tmp_path / f"{tag}.json"
        gp.write_text(txt, encoding="utf-8")
        rec = clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_base,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            gci_report_path=gp, revision="Rev B", qualified=True,
        )
        assert rec["status"] == exp_status, f"E6 {tag}: expected {exp_status}, got {rec}"
        if exp_u is not None:
            assert rec["u_num_um"] == exp_u, f"E6 {tag}: expected u_num_um={exp_u}, got {rec}"

    # --- R5-10 (E1): symmetric non-uniform Celik residual for both r32 < r21 (3.8) and r32 > r21 (4.2) ---
    for tag, h3_s, f2_s, f3_s, exp_u in (
        ("e1_less", "3.8", "0.0004789755", "0.0004552967", 2),
        ("e1_more", "4.2", "0.0004794712", "0.0004571016", 3),
    ):
        rc_e1 = gci.main([
            "1", "0.0004843912", "2", f2_s, h3_s, f3_s,
            "--formal-order", "2", "--json", "--canonical-status",
            "--mode", "cryo", "--revision", "Rev B", "--cad-sha256", cad,
        ])
        assert rc_e1 == 0, f"E1 {tag}: gci rc={rc_e1}"
        gp_e1 = tmp_path / f"{tag}.json"
        gp_e1.write_text(capsys.readouterr().out, encoding="utf-8")
        rec_e1 = clearance_evidence.extract_clearance_from_solver(
            clearance_id="c1", mode="cryo", group_a=["Shield_S1"], group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER", nset_b="VESSEL_INNER", solver_path=dp_base,
            cad_sha256=cad, unit_system="SI-m", closure_mode="directional", axis="x",
            gci_report_path=gp_e1, revision="Rev B", qualified=True,
        )
        assert rec_e1["status"] == "QUALIFIED" and rec_e1["u_num_um"] == exp_u, f"E1 {tag}: {rec_e1}"

    # --- R5-09 (§8.2 / §9.3): literal '*' and '?' remain allowed in CalculiX NSET names ---
    sn_wild = clearance_evidence._validate_source_nsets({
        "nset_a": "SHIELD*OUTER",
        "nset_b": "VESSEL?INNER",
        "method": "directional",
        "direction": "+x",
    })
    assert sn_wild == {
        "nset_a": "SHIELD*OUTER",
        "nset_b": "VESSEL?INNER",
        "method": "directional",
        "direction": "+x",
    }


# ---------------------------------------------------------------------------
# Triad 1.2 (v1.6.0) — quantity_catalog.v1.2, channel completeness, .err &
# --temp-table-csv, gci --two-grid-diagnostic, transient_energy_balance_check
# ---------------------------------------------------------------------------


def test_triad12_quantity_catalog_v1_2_dimensions_and_rejections():
    from fractions import Fraction

    cat = units_check.load_quantity_catalog()
    assert cat["schema"] == "triad.quantity_catalog.v1.2"
    for req_u in ("mm2", "m2", "J", "mJ", "uW", "s", "ms", "K/W", "m2*K/W", "V", "A", "Ohm", "deltaK", "deltaC"):
        assert req_u in units_check.CANONICAL_PHYSICAL_UNITS

    # Valid dimensional pairs
    for metric, unit, exp_dim in (
        ("contact_area_mm2", "mm2", "area"),
        ("pad_area_m2", "m2", "area"),
        ("pulse_energy_J", "J", "energy"),
        ("leak_heat_uW", "uW", "power"),
        ("cool_time_ms", "ms", "time"),
        ("joint_thermal_resistance_K_per_W", "K/W", "thermal_resistance"),
        ("interface_tcr_m2K_per_W", "m2*K/W", "thermal_contact_resistance"),
        ("bus_voltage_V", "V", "voltage"),
        ("coil_current_A", "A", "current"),
        ("shunt_resistance_Ohm", "Ohm", "resistance"),
        ("temp_rise_deltaK", "deltaK", "temperature_delta"),
        ("temp_drop_deltaC", "deltaC", "temperature_delta"),
        ("max_temp_K", "K", "temperature_abs"),
    ):
        assert units_check.check_metric_unit(metric, unit, require_known_metric=True) == (exp_dim, unit)

    # Exact rational conversions within the same dimension
    assert units_check.convert_catalog_unit(1, "mW", "uW") == Fraction(1000)
    assert units_check.convert_catalog_unit(1, "m2", "mm2") == Fraction(1_000_000)
    assert units_check.convert_catalog_unit(0, "degC", "K") == Fraction(27315, 100)
    assert units_check.convert_catalog_unit(5, "deltaC", "deltaK") == Fraction(5)
    assert units_check.convert_catalog_unit(1, "kPa", "Pa") == Fraction(1000)

    # Incompatible (metric, unit) pairs MUST raise ValueError (fail-closed!)
    for bad_metric, bad_unit in (
        ("contact_area_mm2", "mm"),
        ("contact_area", "mm"),
        ("pulse_energy_J", "W"),
        ("heat_load_uW", "J"),
        ("max_temp_K", "deltaK"),
        ("temp_rise_deltaK", "K"),
        ("joint_thermal_resistance_K_per_W", "m2*K/W"),
        ("interface_tcr_m2K_per_W", "K/W"),
        ("pressure_Pa", "mm"),
        ("contact_area_mm2", "bogus_unit"),
    ):
        with pytest.raises(ValueError):
            units_check.check_metric_unit(bad_metric, bad_unit, require_known_metric=True)

    # Cross-dimension conversions MUST raise ValueError (including K <-> deltaK and K/W <-> m2*K/W)
    for u_from, u_to in (("mm", "mm2"), ("J", "W"), ("K", "deltaK"), ("K/W", "m2*K/W"), ("Pa", "N")):
        with pytest.raises(ValueError):
            units_check.convert_catalog_unit(1, u_from, u_to)

    # qualify_quantity uses shared catalog and blocks mismatched pairs
    base_q = {
        "schema": "femis.quantity.v1",
        "quantity_id": "contact_area_mm2",
        "physical_meaning": "Contact patch area",
        "value": 120.0,
        "unit": "mm2",
        "location": "region:pad",
        "mode": "nominal",
        "step": 1,
        "increment": 1,
        "time": 1.0,
        "method": "mesh_surface_integral",
        "purpose": "absolute_accuracy",
        "uncertainty": {"kind": "gci_bound", "half_width": 0.5, "unit": "mm2", "coverage_factor": 1.25},
        "load_drift_rel": 0.0,
        "source_ref": "run.out:10",
        "source_sha256": "a" * 64,
        "cad_sha256": "b" * 64,
        "mesh_sha256": None,
        "provenance": "computed_solver",
        "status": "DIAGNOSTIC",
    }
    gates = dict(
        solver_health_passed=True,
        balance_passed=True,
        load_drift_passed=True,
        physical_basis_verified=True,
        fixed_location_verified=True,
        gci_passed=True,
    )
    assert extract_solver.qualify_quantity(base_q, **gates)["status"] == "QUALIFIED"
    bad_q = dict(base_q, unit="mm", uncertainty=dict(base_q["uncertainty"], unit="mm"))
    assert extract_solver.qualify_quantity(bad_q, **gates)["status"] == "DIAGNOSTIC"


def test_triad12_extract_solver_channel_completeness_err_and_temp_csv(tmp_path, capsys):
    import json

    # 1. Single unnamed MAPDL FSUM in isolated dir with standard Ansys file.err (no stem.err)
    iso_dir = tmp_path / "iso_run"
    iso_dir.mkdir()
    out_p = iso_dir / "solve.out"
    out_p.write_text(
        " |  Ansys MAPDL 2026 R1  Build 26.1  LINUX x64  |\n"
        "--- M O D E L   S U M M A R Y --------------------------------------------------\n"
        "Title: Single_FSUM_Demo\n"
        "Elements         100  (all)\n"
        "   Nodes           4\n"
        "    DOFs           4\n"
        "--- S O L U T I O N   S U M M A R Y --------------------------------------------\n"
        "Analysis Type: Static (Steady-State)\n"
        " LOAD STEP=1 SUBSTEP=1 TIME=1.0\n"
        " *GET  Q_PLUG_FSUM  FROM  FSUM  ITEM=ITEM HEAT  VALUE=  0.365866017\n"
        " NUMBER OF WARNING MESSAGES ENCOUNTERED=          1\n"
        " NUMBER OF ERROR   MESSAGES ENCOUNTERED=          0\n"
        " |                               RUN COMPLETED                                 |\n",
        encoding="utf-8",
    )
    (iso_dir / "file.err").write_text("*** WARNING *** minor mesh note\n", encoding="utf-8")

    # Without --expected-ports -> local_observation, balance_complete=False, NO heat_flow_net!
    ev_local = extract_solver.extract_solver_evidence(out_p, unit_system="SI-m")
    assert ev_local["diagnostics"]["heat_balance_scope"] == "local_observation"
    assert ev_local["diagnostics"]["heat_balance_complete"] is False
    assert ev_local["results"]["heat_balance_by_step"][-1]["scope"] == "local_observation"
    assert ev_local["results"]["heat_balance_by_step"][-1]["balance_complete"] is False
    qids_local = [q["quantity_id"] for q in ev_local["quantities"]]
    assert "heat_flow_net" not in qids_local
    assert "heat_flow_obs_Q_PLUG_FSUM" in qids_local
    assert ev_local["siblings"]["err"]["resolution"] == "mapdl_default_file_err"
    roles = {f["role"]: Path(f["path"]).name for f in ev_local["input_files"]}
    assert roles == {"primary_output": "solve.out", "err": "file.err"}

    # Missing stdout temperature bounds -> INCONCLUSIVE (temp_not_in_stdout), NOT temp_bounds_violated!
    rc_no_t = extract_solver.main([str(out_p), "--unit-system", "SI-m", "--t-sink-min", "4.5", "--json"])
    assert rc_no_t == 1
    p_no_t = json.loads(capsys.readouterr().out)
    assert p_no_t["status"] == "INCONCLUSIVE"
    tb_chk = [c for c in p_no_t["audit"]["checks"] if c["gate"] == "thermal_bounds"][0]
    assert tb_chk["status"] == "INCONCLUSIVE" and tb_chk["reason_code"] == "temp_not_in_stdout"

    # Legitimate single-port declaration (--expected-ports PLUG) -> aggregate_balance, balance_complete=True!
    ev_single = extract_solver.extract_solver_evidence(out_p, unit_system="SI-m", expected_ports=["PLUG"])
    assert ev_single["diagnostics"]["heat_balance_scope"] == "aggregate_balance"
    assert ev_single["diagnostics"]["heat_balance_complete"] is True
    q_net = [q for q in ev_single["quantities"] if q["quantity_id"] == "heat_flow_net"][0]
    assert q_net["location"] == "set:PLUG" and q_net["scope"] == "aggregate_balance" and q_net["balance_complete"] is True

    # Declaring 3 expected ports when only 1 FSUM exists -> incomplete, NO heat_flow_net, audit FAIL!
    ev_miss = extract_solver.extract_solver_evidence(out_p, unit_system="SI-m", expected_ports=["PLUG", "MOUNT_A", "MOUNT_B"])
    assert ev_miss["diagnostics"]["heat_balance_scope"] == "local_observation"
    assert ev_miss["diagnostics"]["heat_balance_complete"] is False
    assert all(q["quantity_id"] != "heat_flow_net" for q in ev_miss["quantities"])
    assert extract_solver.audit_evidence(ev_miss, expected_heat=-0.365866017)["overall"] == "FAIL"
    assert extract_solver.audit_evidence(ev_miss)["overall"] == "FAIL"

    # 2. Shared directory with multiple .err files or foreign .err -> MUST NOT pick arbitrary .err!
    shared_dir = tmp_path / "shared_dir"
    shared_dir.mkdir()
    out_sh = shared_dir / "solve.out"
    out_sh.write_text(out_p.read_text(encoding="utf-8"), encoding="utf-8")
    (shared_dir / "file.err").write_text("*** ERROR *** from run A\n", encoding="utf-8")
    (shared_dir / "other.err").write_text("*** ERROR *** from run B\n", encoding="utf-8")
    ev_sh = extract_solver.extract_solver_evidence(out_sh, unit_system="SI-m")
    assert "err" not in ev_sh["siblings"]
    assert ev_sh["diagnostics"]["err_file_ambiguous"] is True
    assert ev_sh["diagnostics"]["err_file_candidates"] == ["file.err", "other.err"]

    foreign_dir = tmp_path / "foreign_dir"
    foreign_dir.mkdir()
    out_fg = foreign_dir / "solve.out"
    out_fg.write_text(out_p.read_text(encoding="utf-8"), encoding="utf-8")
    (foreign_dir / "unrelated_job.err").write_text("*** ERROR *** unrelated\n", encoding="utf-8")
    ev_fg = extract_solver.extract_solver_evidence(out_fg, unit_system="SI-m")
    assert "err" not in ev_fg["siblings"]
    assert ev_fg["diagnostics"]["err_file_ambiguous"] is True

    # 3. Valid --temp-table-csv (1-col *VWRITE and 2-col node_id,temp) + bounds pass/violation + mesh mismatch!
    csv_1col = iso_dir / "temps_1col.csv"
    csv_1col.write_text("  0.2794E+02\n  0.2850E+02\n  0.2910E+02\n  0.2767E+02\n", encoding="utf-8")
    rc_ok = extract_solver.main([
        str(out_p), "--unit-system", "SI-m", "--temp-table-csv", str(csv_1col),
        "--t-sink-min", "27.0", "--t-source-max", "30.0", "--json",
    ])
    assert rc_ok == 0
    p_ok = json.loads(capsys.readouterr().out)
    assert p_ok["status"] == "PASS"
    assert any(f["role"] == "temp_table_csv" for f in p_ok["evidence"]["input_files"])
    assert p_ok["evidence"]["results"]["temperature_bounds"]["min"] == pytest.approx(27.67)
    assert p_ok["evidence"]["results"]["temperature_bounds"]["max"] == pytest.approx(29.10)

    # Bounds violation via CSV -> FAIL with reason_code == temp_bounds_violated (exit 2)
    rc_viol = extract_solver.main([
        str(out_p), "--unit-system", "SI-m", "--temp-table-csv", str(csv_1col),
        "--t-sink-min", "28.0", "--json",
    ])
    assert rc_viol == 2
    p_viol = json.loads(capsys.readouterr().out)
    tb_v = [c for c in p_viol["audit"]["checks"] if c["gate"] == "thermal_bounds"][0]
    assert tb_v["status"] == "FAIL" and tb_v["reason_code"] == "temp_bounds_violated"

    # 2-col CSV valid, plus bad CSVs (wrong mesh row count, NaN, duplicate node_id, blank cell) -> ValueError!
    csv_2col = iso_dir / "temps_2col.csv"
    csv_2col.write_text("node_id,temp\n1,27.5\n2,28.0\n3,28.5\n4,29.0\n", encoding="utf-8")
    ev_2c = extract_solver.extract_solver_evidence(out_p, unit_system="SI-m", temp_table_csv=csv_2col)
    assert ev_2c["results"]["temperature_bounds"]["min"] == pytest.approx(27.5)
    assert ev_2c["results"]["temperature_bounds"]["max"] == pytest.approx(29.0)

    for bad_name, bad_txt in (
        ("wrong_mesh.csv", "27.5\n28.0\n29.0\n"),
        ("nan_temp.csv", "27.5\nNaN\n28.5\n29.0\n"),
        ("blank_row.csv", "27.5\n\n28.5\n29.0\n"),
        ("dup_node.csv", "node_id,temp\n1,27.5\n1,28.0\n3,28.5\n4,29.0\n"),
        ("oob_node.csv", "node_id,temp\n1,27.5\n2,28.0\n3,28.5\n99,29.0\n"),
    ):
        bp = iso_dir / bad_name
        bp.write_text(bad_txt, encoding="utf-8")
        with pytest.raises(ValueError):
            extract_solver.extract_solver_evidence(out_p, unit_system="SI-m", temp_table_csv=bp)

    # 4. Multi-port permutation invariance + deleted port + duplicate total alongside children
    dat_mp = tmp_path / "ports.dat"
    dat_mp.write_text(
        "                        S T E P       1\n"
        "                                INCREMENT     1\n"
        " total heat generation for set PORT_A and time  0.1000000E+01\n"
        "      -3.000000E+00\n"
        " total heat generation for set PORT_B and time  0.1000000E+01\n"
        "      -7.000000E+00\n",
        encoding="utf-8",
    )
    (tmp_path / "ports.log").write_text(" Job finished\n", encoding="utf-8")
    ev_ab = extract_solver.extract_solver_evidence(dat_mp, unit_system="SI-m", expected_ports=["PORT_A", "PORT_B"])
    ev_ba = extract_solver.extract_solver_evidence(dat_mp, unit_system="SI-m", expected_ports=["PORT_B", "PORT_A"])
    assert ev_ab["diagnostics"]["heat_balance_complete"] is True
    assert ev_ba["diagnostics"]["heat_balance_complete"] is True
    assert extract_solver.audit_evidence(ev_ab, expected_heat=10.0)["overall"] == "PASS"
    assert extract_solver.audit_evidence(ev_ba, expected_heat=10.0)["overall"] == "PASS"
    # Deleted port (expect 3, got 2) -> FAIL
    ev_del = extract_solver.extract_solver_evidence(dat_mp, unit_system="SI-m", expected_ports=["PORT_A", "PORT_B", "PORT_C"])
    assert ev_del["diagnostics"]["heat_balance_complete"] is False
    assert extract_solver.audit_evidence(ev_del, expected_heat=10.0)["overall"] == "FAIL"
    # Extra total port alongside children (got PORT_A, PORT_B, PORT_TOT when expecting PORT_A, PORT_B) -> FAIL
    dat_dup_tot = tmp_path / "ports_dup_tot.dat"
    dat_dup_tot.write_text(
        dat_mp.read_text(encoding="utf-8")
        + " total heat generation for set PORT_TOT and time  0.1000000E+01\n"
        + "     -1.000000E+01\n",
        encoding="utf-8",
    )
    (tmp_path / "ports_dup_tot.log").write_text(" Job finished\n", encoding="utf-8")
    ev_dt = extract_solver.extract_solver_evidence(dat_dup_tot, unit_system="SI-m", expected_ports=["PORT_A", "PORT_B"])
    assert ev_dt["diagnostics"]["heat_balance_complete"] is False
    assert extract_solver.audit_evidence(ev_dt, expected_heat=10.0)["overall"] == "FAIL"


def test_triad12_gci_two_grid_diagnostic_mode(capsys):
    import json

    cad = "d" * 64
    rc = gci.main([
        "--two-grid-diagnostic", "1.0", "28.69", "2.0", "28.75",
        "--mode", "steady_thermal", "--revision", "Rev A", "--cad-sha256", cad, "--json",
    ])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "DIAGNOSTIC"
    assert out["canonical_status"] == "DIAGNOSTIC"
    assert out["valid"] is False
    assert out["n_grids"] == 2
    assert out["r21"] == pytest.approx(2.0)
    assert out["signed_delta"] == pytest.approx(-0.06)
    assert out["grid_span_abs"] == pytest.approx(0.06)
    assert out["grid_span_pct"] == pytest.approx(100.0 * 0.06 / 28.69)
    # Must NEVER fabricate observed order p or GCI bound on 2 grids
    for forbidden in ("observed_order_p", "gci_fine_pct", "gci_fine_abs", "richardson_f_exact"):
        assert forbidden not in out
    env = out["triad_envelope"]
    assert env["schema"] == "triad_envelope.v1"
    assert env["status"] == "DIAGNOSTIC"
    assert env["skipped_checks"] == ["observed_order_p", "monotone_convergence_ratio", "gci_fine_bound"]
    assert env["modes_checked"] == ["steady_thermal"]
    assert env["cad_sha256"] == cad

    # Disallow 3-grid flags or wrong arg count with --two-grid-diagnostic
    for bad_argv in (
        ["--two-grid-diagnostic", "1", "10", "2", "11", "--formal-order", "2", "--json"],
        ["--two-grid-diagnostic", "1", "10", "2", "11", "--abs-tol", "0.1", "--json"],
        ["--two-grid-diagnostic", "1", "10", "2", "11", "4", "12", "--json"],
        ["--two-grid-diagnostic", "2", "10", "1", "11", "--json"],
    ):
        rc_b = gci.main(bad_argv)
        assert rc_b == 2
        j_b = json.loads(capsys.readouterr().out)
        assert j_b["triad_envelope"]["status"] == "USAGE_ERROR"

    # 3-grid path WITHOUT --two-grid-diagnostic is NOT weakened (4 args still USAGE_ERROR exit 2)
    rc_3 = gci.main(["1", "10", "2", "11", "--json"])
    assert rc_3 == 2
    j_3 = json.loads(capsys.readouterr().out)
    assert j_3["triad_envelope"]["status"] == "USAGE_ERROR"


def test_triad12_transient_energy_balance_check():
    from decimal import Decimal

    # 1. Exact lumped-capacitance step across 2 contiguous intervals -> PASS, zero residual
    ok = units_check.transient_energy_balance_check(
        [
            (0.0, 10.0, 50.0, 20.0, 5.0, 35.0),
            {"t_start": 10.0, "t_end": 25.0, "e_in_J": 75.0, "e_out_J": 45.0, "e_gen_J": 0.0, "dU_J": 30.0},
        ],
        max_abs_power_W=1e-6,
        max_rel_ratio=1e-4,
        max_cycle_abs_energy_J=1e-5,
        mode="transient_step",
        revision="Rev A",
    )
    assert ok["status"] == "PASS"
    assert ok["claim_status"] == "DIAGNOSTIC"
    assert ok["blocks_qualification"] is False
    assert ok["cycle_residual_J"] == 0.0
    assert ok["worst_abs_power_W"] == 0.0
    assert ok["triad_envelope"]["schema"] == "triad_envelope.v1"
    assert ok["triad_envelope"]["status"] == "PASS"

    # 2. Dual-threshold gate: 0.99% of 5 W (= 49.5 mW) passes 1% rel ratio BUT fails 0.001 mW (1e-6 W) abs limit!
    hide_attempt = units_check.transient_energy_balance_check(
        [(0.0, 1.0, Decimal("5.0"), Decimal("4.9505"), Decimal("0.0"), Decimal("0.0"))],
        max_abs_power_W=Decimal("1e-6"),
        max_rel_ratio=Decimal("0.01"),
    )
    assert hide_attempt["status"] == "FAIL"
    assert hide_attempt["rel_ratio_passed"] is True
    assert hide_attempt["abs_power_passed"] is False
    assert hide_attempt["worst_abs_power_W"] == pytest.approx(0.0495)
    assert hide_attempt["triad_envelope"]["status"] == "FAIL"

    # 3. Opposite-sign peaks cancelling to cycle_residual_J == 0.0 -> caught by worst_abs_power_W + limitation note!
    cancel = units_check.transient_energy_balance_check(
        [
            (0.0, 1.0, 10.5, 10.0, 0.0, 0.0),   # +0.5 W
            (1.0, 2.0, 9.5, 10.0, 0.0, 0.0),    # -0.5 W
        ],
        max_abs_power_W=0.01,
        max_rel_ratio=0.1,
    )
    assert cancel["status"] == "FAIL"
    assert cancel["cycle_residual_J"] == pytest.approx(0.0)
    assert cancel["cycle_abs_residual_J"] == pytest.approx(1.0)
    assert cancel["worst_abs_power_W"] == pytest.approx(0.5)
    assert any("cancel in cycle integral" in lim for lim in cancel["triad_envelope"]["open_limitations"])

    # 4. Shifted/overlapping clocks and missing time window -> continuity_passed=False -> FAIL!
    overlap = units_check.transient_energy_balance_check(
        [(0.0, 10.0, 10.0, 10.0, 0.0, 0.0), (9.0, 20.0, 10.0, 10.0, 0.0, 0.0)],
        max_abs_power_W=1e-3,
    )
    assert overlap["status"] == "FAIL" and overlap["continuity_passed"] is False and len(overlap["clock_overlaps"]) == 1

    gap = units_check.transient_energy_balance_check(
        [(0.0, 10.0, 10.0, 10.0, 0.0, 0.0), (15.0, 25.0, 10.0, 10.0, 0.0, 0.0)],
        max_abs_power_W=1e-3,
    )
    assert gap["status"] == "FAIL" and gap["continuity_passed"] is False and len(gap["time_gaps"]) == 1

    # 5. Reconstruction uncertainty pushes borderline residual over abs power limit -> FAIL
    unc_fail = units_check.transient_energy_balance_check(
        [(0.0, 10.0, 10.005, 10.0, 0.0, 0.0)],  # eps = 5e-4 W
        max_abs_power_W=1e-3,
        u_reconstruction_W=6e-4,  # 5e-4 + 6e-4 = 1.1e-3 > 1e-3 -> FAIL
    )
    assert unc_fail["status"] == "FAIL" and unc_fail["abs_power_passed"] is False

    # 6. Invalid inputs rejected
    with pytest.raises(ValueError):
        units_check.transient_energy_balance_check([], max_abs_power_W=1e-3)
    with pytest.raises(ValueError):
        units_check.transient_energy_balance_check([(0.0, 1.0, 1.0, 1.0, 0.0, 0.0)])  # no threshold
    with pytest.raises(ValueError):
        units_check.transient_energy_balance_check([(5.0, 5.0, 1.0, 1.0, 0.0, 0.0)], max_abs_power_W=1e-3)


def test_astra_triad12_signoff_x1_f1_f2_f3_closed(tmp_path, capsys):
    import json

    # --- X1 (Addendum 1.2.1 §A1): shared semantic_dimension_rules + suffix conflict fail-closed ---
    cat = units_check.load_quantity_catalog()
    assert len(cat.get("semantic_dimension_rules", [])) >= 15

    # Exact §A1 positive pairs
    for metric, unit, exp_dim in (
        ("heat_load", "W", "power"),
        ("energy_total", "J", "energy"),
        ("contact_area_mm2", "mm2", "area"),
        ("temp_max_K", "K", "temperature_abs"),
        ("temp_rise_deltaK", "deltaK", "temperature_delta"),
        ("thermal_resistance", "K/W", "thermal_resistance"),
        ("thermal_contact_resistance", "m2*K/W", "thermal_contact_resistance"),
    ):
        assert units_check.check_metric_unit(metric, unit, require_known_metric=True) == (exp_dim, unit)

    # Exact §A1 + Astra fem.py negative pairs (including internal suffix-vs-semantic conflicts!)
    for bad_metric, bad_unit in (
        ("heat_load", "J"),
        ("heat_load_W", "J"),
        ("heat_flow_net", "J"),
        ("energy_total", "W"),
        ("energy_J", "W"),
        ("power_W", "J"),
        ("contact_area_mm", "mm"),
        ("contact_area_mm:partA", "mm"),
        ("contact_area_mm2", "mm"),
        ("temp_max_K", "deltaK"),
        ("temp_K", "deltaK"),
        ("temp_rise_deltaK", "K"),
        ("rise_deltaK", "K"),
        ("thermal_resistance", "m2*K/W"),
        ("r_K_per_W", "m2*K/W"),
        ("thermal_contact_resistance", "K/W"),
        ("r_m2K_per_W", "K/W"),
    ):
        with pytest.raises(ValueError, match="."):
            units_check.check_metric_unit(bad_metric, bad_unit)

    # qualify_quantity enforces the exact same §A1 rejection
    gates = dict(
        solver_health_passed=True,
        balance_passed=True,
        load_drift_passed=True,
        physical_basis_verified=True,
        fixed_location_verified=True,
        gci_passed=True,
    )
    for bad_metric, bad_unit in (
        ("heat_load", "J"),
        ("energy_total", "W"),
        ("contact_area_mm", "mm"),
        ("contact_area_mm2", "mm"),
        ("temp_max_K", "deltaK"),
        ("temp_rise_deltaK", "K"),
        ("thermal_resistance", "m2*K/W"),
        ("thermal_contact_resistance", "K/W"),
    ):
        q_bad = {
            "schema": "femis.quantity.v1",
            "quantity_id": bad_metric,
            "physical_meaning": "Test metric",
            "value": 1.0,
            "unit": bad_unit,
            "location": "global:model",
            "mode": "nominal",
            "step": 1,
            "increment": 1,
            "time": 1.0,
            "method": "solver",
            "purpose": "absolute_accuracy",
            "uncertainty": {"kind": "gci_bound", "half_width": 0.01, "unit": bad_unit, "coverage_factor": 1.25},
            "load_drift_rel": 0.0,
            "source_ref": "solve.out:1",
            "source_sha256": "a" * 64,
            "cad_sha256": "b" * 64,
            "mesh_sha256": None,
            "provenance": "computed_solver",
            "status": "DIAGNOSTIC",
        }
        assert extract_solver.qualify_quantity(q_bad, **gates)["status"] == "DIAGNOSTIC", (bad_metric, bad_unit)

    # --- F1: Local unnamed MAPDL FSUM WITHOUT --expected-ports NEVER closes global heat_balance ---
    d_f1 = tmp_path / "f1_mapdl"
    d_f1.mkdir()
    o_f1 = d_f1 / "solve.out"
    o_f1.write_text(
        " |  Ansys MAPDL 2026 R1  Build 26.1  LINUX x64  |\n"
        "--- M O D E L   S U M M A R Y --------------------------------------------------\n"
        "Title: Single_FSUM_Demo\n"
        "Elements         100  (all)\n"
        "   Nodes           4\n"
        "    DOFs           4\n"
        "--- S O L U T I O N   S U M M A R Y --------------------------------------------\n"
        "Analysis Type: Static (Steady-State)\n"
        " LOAD STEP=1 SUBSTEP=1 TIME=1.0\n"
        " *GET  Q_PLUG_FSUM  FROM  FSUM  ITEM=ITEM HEAT  VALUE=  -17.000\n"
        " NUMBER OF WARNING MESSAGES ENCOUNTERED=          0\n"
        " NUMBER OF ERROR   MESSAGES ENCOUNTERED=          0\n"
        " |                               RUN COMPLETED                                 |\n",
        encoding="utf-8",
    )

    rc_loc = extract_solver.main([str(o_f1), "--unit-system", "SI-m", "--expected-heat", "17", "--json"])
    assert rc_loc == 1  # MUST NOT be 0!
    p_loc = json.loads(capsys.readouterr().out)
    assert p_loc["status"] == "INCONCLUSIVE"
    assert p_loc["triad_envelope"]["status"] == "INCONCLUSIVE"
    assert "heat_balance" not in p_loc["triad_envelope"]["checked_items"]
    assert "heat_balance" in p_loc["triad_envelope"]["skipped_checks"]
    hb_chk = [c for c in p_loc["audit"]["checks"] if c["gate"] == "heat_balance"][0]
    assert hb_chk["status"] == "INCONCLUSIVE" and hb_chk["reason_code"] == "local_fsum_unattested"
    assert all(q["quantity_id"] != "heat_flow_net" for q in p_loc["evidence"]["quantities"])

    # Explicit single-port attestation (--expected-ports PLUG) -> PASS (rc 0)
    rc_plug = extract_solver.main([
        str(o_f1), "--unit-system", "SI-m", "--expected-ports", "PLUG", "--expected-heat", "17", "--json",
    ])
    assert rc_plug == 0
    p_plug = json.loads(capsys.readouterr().out)
    assert p_plug["status"] == "PASS" and "heat_balance" in p_plug["triad_envelope"]["checked_items"]

    # Multi-port list with only 1 FSUM -> FAIL (rc 2)
    rc_pm = extract_solver.main([
        str(o_f1), "--unit-system", "SI-m", "--expected-ports", "PLUG,MOUNT", "--expected-heat", "17", "--json",
    ])
    assert rc_pm == 2
    p_pm = json.loads(capsys.readouterr().out)
    assert p_pm["status"] == "FAIL"

    # --- F2 (Addendum 1.2.1 §A2): file.err fallback ONLY in isolated single-.out directory ---
    (d_f1 / "file.err").write_text("*** ERROR *** file job\n", encoding="utf-8")
    ev_iso = extract_solver.extract_solver_evidence(o_f1, unit_system="SI-m")
    assert ev_iso["siblings"]["err"]["resolution"] == "mapdl_default_file_err"
    assert ev_iso["diagnostics"]["errors"] == 1
    assert any(f["role"] == "err" and Path(f["path"]).name == "file.err" for f in ev_iso["input_files"])

    # Add second .out file in same folder -> shared folder MUST NOT read file.err!
    (d_f1 / "other.out").write_text(o_f1.read_text(encoding="utf-8"), encoding="utf-8")
    ev_shared = extract_solver.extract_solver_evidence(o_f1, unit_system="SI-m")
    assert "err" not in ev_shared["siblings"]
    assert ev_shared["diagnostics"]["err_file_ambiguous"] is True
    assert ev_shared["diagnostics"]["errors"] == 0
    assert [f["role"] for f in ev_shared["input_files"]] == ["primary_output"]
    env_shared = extract_solver.build_solver_triad_envelope(ev_shared, extract_solver.audit_evidence(ev_shared))
    assert any("ambiguous/unmatched sibling .err" in lim for lim in env_shared["open_limitations"])

    # Exact stem match (<primary_stem>.err) ALWAYS wins even in shared folder and is hashed in input_files!
    (d_f1 / "solve.err").write_text("*** WARNING *** stem matched\n", encoding="utf-8")
    ev_stem = extract_solver.extract_solver_evidence(o_f1, unit_system="SI-m")
    assert ev_stem["siblings"]["err"]["resolution"] == "stem_match"
    assert ev_stem["diagnostics"]["err_file_ambiguous"] is False
    assert any(f["role"] == "err" and Path(f["path"]).name == "solve.err" for f in ev_stem["input_files"])

    # --- F3: --temp-table-csv header scale, SI-prefix (mK/uK), non-SI (F/R) & delta-temperature rejection ---
    for tag, csv_body, cli_unit in (
        ("deltaK_2col", "node_id,temp_deltaK\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("deltaC_2col", "node_id,temp_deltaC\n1,28\n2,29\n3,28\n4,29\n", "degC"),
        ("dT_2col", "node_id,dT\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("deltaK_1col", "temp_deltaK\n28\n29\n28\n29\n", "K"),
        ("mK_suffix_2col", "node_id,temp_mK\n1,280\n2,290\n3,280\n4,290\n", "K"),
        ("mK_bracket_2col", "node_id,temperature [mK]\n1,280\n2,290\n3,280\n4,290\n", "K"),
        ("mK_1col", "temp_mK\n280\n290\n280\n290\n", "K"),
        ("uK_suffix", "node_id,temp_uK\n1,280\n2,290\n3,280\n4,290\n", "K"),
        ("F_bracket", "node_id,temp [F]\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("degF_suffix", "node_id,temp_degF\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("degC_vs_K", "node_id,temp_degC\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("C_vs_K", "node_id,temp_C\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("K_vs_degC", "node_id,temp_K\n1,28\n2,29\n3,28\n4,29\n", "degC"),
        ("non_temp_hdr", "node_id,heat_W\n1,28\n2,29\n3,28\n4,29\n", "K"),
    ):
        cp = d_f1 / f"f3_{tag}.csv"
        cp.write_text(csv_body, encoding="utf-8")
        with pytest.raises(ValueError):
            extract_solver.extract_solver_evidence(o_f1, unit_system="SI-m", temp_unit=cli_unit, temp_table_csv=cp)
        rc_bad_csv = extract_solver.main([
            str(o_f1), "--unit-system", "SI-m", "--temp-table-csv", str(cp),
            "--temp-unit", cli_unit, "--t-sink-min", "27", "--t-source-max", "300", "--json",
        ])
        assert rc_bad_csv == 2, f"F3 {tag} expected exit 2, got {rc_bad_csv}"
        j_bad_csv = json.loads(capsys.readouterr().out)
        assert j_bad_csv["status"] == "USAGE_ERROR"

    # Matching explicit scale headers, neutral headers, and headerless 1-col *VWRITE MUST PASS!
    for tag, csv_body, cli_unit in (
        ("ok_K", "node_id,temp_K\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("ok_bracket_K", "node_id,Temperature [K]\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("ok_degC", "node_id,temp_degC\n1,28\n2,29\n3,28\n4,29\n", "degC"),
        ("ok_bracket_degC", "node_id,temperature [degC]\n1,28\n2,29\n3,28\n4,29\n", "degC"),
        ("ok_neutral_temp", "node_id,temp\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("ok_neutral_temperature", "node_id,temperature\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("ok_neutral_T", "node_id,T\n1,28\n2,29\n3,28\n4,29\n", "K"),
        ("ok_vwrite", "  0.2800E+02\n  0.2900E+02\n  0.2800E+02\n  0.2900E+02\n", "K"),
    ):
        cp = d_f1 / f"f3_{tag}.csv"
        cp.write_text(csv_body, encoding="utf-8")
        rc_ok_csv = extract_solver.main([
            str(o_f1), "--unit-system", "SI-m", "--temp-table-csv", str(cp),
            "--temp-unit", cli_unit, "--t-sink-min", "27", "--t-source-max", "30", "--json",
        ])
        assert rc_ok_csv == 0, f"F3 {tag} expected exit 0"
        j_ok = json.loads(capsys.readouterr().out)
        assert j_ok["status"] == "PASS"
        q_tmax = next(q for q in j_ok["evidence"]["quantities"] if q["quantity_id"] == "temp_max")
        assert q_tmax["unit"] == cli_unit


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
