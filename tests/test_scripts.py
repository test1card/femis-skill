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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
