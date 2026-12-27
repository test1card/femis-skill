#!/usr/bin/env python3
"""
Grid Convergence Index (GCI) — Roache / ASME V&V 20 / Celik et al. 2008.

Quantifies discretization uncertainty from >=3 systematically refined meshes (or
time steps) tracking ONE scalar QoI. Use it as the mesh/time-step convergence
gate before reporting a final QoI: accept ONLY when refinement is monotonically
CONVERGING (Roache convergence ratio 0 < R < R_crit = ln(r21)/ln(r32)), observed
order p is sane (p > 0, corroborated against --formal-order or --grid4),
refinement ratios satisfy r >= 1.3, and the fine-grid GCI is within tolerance
(either --abs-tol in QoI units or the default relative band <=3% / fine change <=2%).

ASYMPTOTIC RATIO DEGENERACY WARNING:
  When p is solved from the same 3 grids (for equal or unequal refinement ratios
  on monotone data), GCI_23 / (r21^p * GCI_12) algebraically reduces to |f1 / f2|.
  That ratio near 1.0 therefore does NOT prove asymptotic-range convergence!
  Without --formal-order or --grid4 corroboration, the verdict is capped at WARN
  (never PASS). To confirm asymptotic-range behavior genuinely, pass
  --formal-order P (comparing observed p against formal order and evaluating AR
  at p_formal) and/or supply a 4th grid (--grid4 h4 f4) to verify p_123 ~= p_234.
  If h4/h3 < 1.3, agreement alone cannot corroborate p. Disagreement still
  warrants investigation, even when the formal order matches.

REJECTED / INCONCLUSIVE, never PASSED:
  * f1 == f2 == f3  -> INCONCLUSIVE (zero signal; p and GCI are undefined).
  * f1 == f2 != f3  -> INCONCLUSIVE (fine pair tied; check output precision/spacing).
  * f1 == 0 w/o tol -> INCONCLUSIVE (relative GCI undefined; supply --abs-tol).
  * R <= 0          -> REJECT: non-monotone (difference changes sign across grids).
  * R >= R_crit     -> REJECT: DIVERGING or zero-order (no positive p exists).
A negative/non-finite/garbage uncertainty is never a PASS.

Exit codes (fail-closed):
  0 : PASS (corroborated and within tolerance)
  1 : INCONCLUSIVE (zero signal, tied fine pair, or f1 == 0 without --abs-tol)
  2 : REJECT, FAIL, or invalid input arguments
  3 : WARN or MARGINAL (converging or small band, but uncorroborated or weak spacing)

Handles UNEQUAL refinement ratios via exact monotonic bracketed root-finding for
the Celik (2008) equation (reduces exactly to ln|e32/e21|/ln(r) when r21 == r32)
and uses math.expm1(p * math.log1p((h_coarse - h_fine) / h_fine)) to avoid
catastrophic cancellation as r -> 1.

Stdlib only. Usage:
    python gci.py h1 f1 h2 f2 h3 f3 [--formal-order P] [--fs FS] [--grid4 h4 f4] [--abs-tol TOL] [--mode MODE] [--revision REV] [--cad-sha256 HEX] [--canonical-status] [--json]
    python gci.py --two-grid-diagnostic h1 f1 h2 f2 [--mode MODE] [--revision REV] [--cad-sha256 HEX] [--canonical-status] [--json]
where (h1,f1) is the FINEST grid. h = representative cell size (or time step);
f = the QoI on that grid. h1 < h2 < h3 (< h4) (need not be a constant ratio).
`--two-grid-diagnostic` emits a DIAGNOSTIC-only 2-grid span/ratio report (never PASS/QUALIFIED).

Example (peak temperature, K), r ~ 2 refinement:
    python gci.py  1.0 305.20  2.0 306.10  4.0 308.50
"""
from __future__ import annotations

import json
import sys
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from math import copysign, exp, expm1, isfinite, log, log1p
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import units_check  # noqa: E402

MIN_RECOMMENDED_RATIO = 1.3
EQUAL_RATIO_REL_TOL = 0.05
FORMAL_ORDER_REL_TOL = 0.25
FOUR_GRID_ORDER_REL_TOL = 0.25
STANDARD_FS = 1.25
BOUNDARY_REL_TOL = 1e-12

EXIT_CODES = {
    "PASS": 0,
    "INCONCLUSIVE": 1,
    "FAIL": 2,
    "REJECT": 2,
    "WARN": 3,
    "MARGINAL": 3,
}


def _validate_finite(name: str, value) -> tuple[float, Decimal]:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{name} must be a finite real number.")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"{name} must be finite (got {value!r}).")
        val = float(value)
        if not isfinite(val):
            raise ValueError(f"{name} must be finite (got {value!r}).")
        return val, value
    val = float(value)
    if not isfinite(val):
        raise ValueError(f"{name} must be finite (got {value!r}).")
    return val, Decimal(str(value))


def _parse_decimal_arg(tok: str) -> Decimal:
    try:
        dec = Decimal(tok)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid numeric argument: {tok!r}") from exc
    if not dec.is_finite() or not isfinite(float(dec)):
        raise ValueError(f"Numeric argument must be finite: {tok!r}")
    return dec


def _log_expm1(x: float) -> float:
    """Compute log(exp(x) - 1) accurately for all x > 0 without cancellation or overflow."""
    if x <= 0.0 or not isfinite(x):
        raise ValueError(f"_log_expm1 requires finite x > 0, got {x!r}")
    if x < 50.0:
        return log(expm1(x))
    return x + log1p(-exp(-x))


def _solve_order(r21, r32, e21, e32, tol=1e-14, itmax=120, lnr21=None, lnr32=None):
    """Exact Celik (2008) observed order p > 0 via monotonic bracketed bisection.

    Solves F(p) = p*ln(r21) + ln(expm1(p*ln(r32))) - ln(expm1(p*ln(r21))) - ln(|e32/e21|) = 0.
    For monotonic convergence (e21 and e32 same sign, and 0 < e21/e32 < ln(r21)/ln(r32)),
    F(p) is strictly increasing on (0, +inf) with a unique positive root.
    For r21 == r32, reduces exactly to ln(|e32/e21|) / ln(r21).
    Returns (p, s, converged).
    """
    if e21 == 0.0 or e32 == 0.0:
        return float("nan"), 1.0, False
    ratio = e32 / e21
    s = copysign(1.0, ratio)  # +1 monotone, -1 oscillatory
    lnr21 = log(r21) if lnr21 is None else lnr21
    lnr32 = log(r32) if lnr32 is None else lnr32
    r_crit = lnr21 / lnr32
    R = e21 / e32

    if s <= 0.0 or not (0.0 < R < r_crit):
        return float("nan"), s, False

    target = log(abs(ratio))
    if abs(r21 - r32) <= 1e-12 * max(r21, r32):
        p = target / lnr21
        return p, s, (isfinite(p) and p > 0.0)

    def f_obj(p_val: float) -> float:
        return p_val * lnr21 + _log_expm1(p_val * lnr32) - _log_expm1(p_val * lnr21) - target

    lo = 1e-12
    while f_obj(lo) >= 0.0:
        lo *= 0.1
        if lo < 1e-300:
            return float("nan"), s, False

    hi = max(1.0, target / lnr32 + 1.0)
    while f_obj(hi) <= 0.0:
        hi *= 2.0
        if hi > 1e6:
            return float("nan"), s, False

    for _ in range(itmax):
        mid = 0.5 * (lo + hi)
        val = f_obj(mid)
        if not isfinite(val):
            return float("nan"), s, False
        if abs(val) <= tol or (hi - lo) <= tol * max(1.0, abs(mid)):
            return mid, s, True
        if val < 0.0:
            lo = mid
        else:
            hi = mid

    return 0.5 * (lo + hi), s, True


def gci(h1, f1, h2, f2, h3, f3, Fs=1.25, formal_order=None, h4=None, f4=None, abs_tol=None):
    """Return a dict with the Roache convergence ratio R, R_crit = ln(r21)/ln(r32),
    observed order p, Richardson extrapolate, absolute and relative GCIs,
    asymptotic-range ratio, degeneracy and refinement-ratio diagnostics, optional
    formal-order / 4-grid / absolute-tolerance checks, machine-readable status,
    and validity flags. Grids ordered fine->coarse.

    Key flags the verdict honours:
      convergence_ratio_R         : e21/e32. 0<R<R_crit converging; R<=0 oscillatory; R>=R_crit diverging.
      r_crit                      : ln(r21)/ln(r32), exact monotonic convergence upper bound on R.
      converging                  : 0 < R < r_crit.
      order_converged             : the p solver converged.
      gci_fine_abs                : fine-grid GCI band in QoI units (scale-invariant, valid at f1=0).
      gci_coarse_abs              : coarse-grid GCI band in QoI units.
      abs_tol                     : optional tolerance in QoI units; when set, gates on gci_fine_abs <= abs_tol.
      equal_refinement_ratio      : |r21 - r32| / max(r21, r32) <= 0.05.
      asymptotic_ratio_degenerate : True when 3-grid AR algebraically collapses to |f1/f2|.
      small_refinement_ratio      : True when r21 < 1.3 or r32 < 1.3.
      zero_reference              : f1 or f2 is zero, so a relative GCI is undefined for that pair.
      four_grid                   : optional order comparison. 'consistent' reports
                                    agreement, 'corroborates' also requires adequate spacing.
      warnings                    : list of diagnostic warning strings.
      valid                       : converging AND p>0 AND finite positive gci_fine_abs.
      status                      : PASS | WARN | MARGINAL | INCONCLUSIVE | FAIL | REJECT.
    """
    h1, dh1 = _validate_finite("h1", h1)
    f1, df1 = _validate_finite("f1", f1)
    h2, dh2 = _validate_finite("h2", h2)
    f2, df2 = _validate_finite("f2", f2)
    h3, dh3 = _validate_finite("h3", h3)
    f3, df3 = _validate_finite("f3", f3)
    Fs, dFs = _validate_finite("Fs", Fs)
    if Fs < 1.0:
        raise ValueError("Safety factor Fs must be >= 1.0 (Roache standard: 1.25 for >=3 grids, 3.0 for 2 grids).")
    if formal_order is not None:
        formal_order, _ = _validate_finite("formal_order", formal_order)
        if formal_order <= 0.0:
            raise ValueError("formal_order must be positive.")
    if abs_tol is not None:
        abs_tol, _ = _validate_finite("abs_tol", abs_tol)
        if abs_tol <= 0.0:
            raise ValueError("abs_tol must be positive.")
    if (h4 is None) != (f4 is None):
        raise ValueError("Both h4 and f4 must be supplied together for a 4-grid check.")
    dh4 = df4 = None
    if h4 is not None:
        h4, dh4 = _validate_finite("h4", h4)
        f4, df4 = _validate_finite("f4", f4)

    if not (dh1 > 0 and dh2 > 0 and dh3 > 0):
        raise ValueError("Grid representative spacings must be positive (h > 0).")
    if not (dh1 < dh2 < dh3):
        raise ValueError("Need h1 < h2 < h3 (finest first).")
    if dh4 is not None and not (dh3 < dh4):
        raise ValueError("Need h3 < h4 (grids ordered finest to coarsest).")

    r21 = float(dh2 / dh1)
    r32 = float(dh3 / dh2)
    lnr21 = log1p(float((dh2 - dh1) / dh1))
    lnr32 = log1p(float((dh3 - dh2) / dh2))
    r_crit = lnr21 / lnr32
    de21 = df2 - df1
    de32 = df3 - df2
    e21 = float(de21)
    e32 = float(de32)
    zero_reference = df1 == 0 or df2 == 0
    all_df = (df1, df2, df3, df4) if df4 is not None else (df1, df2, df3)
    n_grids = len(all_df)
    grid_span_abs = float(max(all_df) - min(all_df))

    equal_refinement_ratio = abs(r21 - r32) / max(r21, r32) <= EQUAL_RATIO_REL_TOL
    min_ratio_cut = MIN_RECOMMENDED_RATIO * (1.0 - BOUNDARY_REL_TOL)
    small_refinement_ratio = (r21 < min_ratio_cut) or (r32 < min_ratio_cut)

    # Exact Decimal differences keep signal detection invariant to arbitrary offsets (e.g. K vs C).
    if de21 == 0 and de32 == 0:
        res_zero = {
            "regime": "zero_signal",
            "convergence_ratio_R": float("nan"),
            "r_crit": r_crit,
            "converging": False,
            "observed_order_p": float("nan"),
            "order_converged": False,
            "richardson_f_exact": float("nan"),
            "gci_fine_abs": float("nan"),
            "gci_coarse_abs": float("nan"),
            "gci_fine_pct": float("nan"),
            "gci_coarse_pct": float("nan"),
            "Fs": Fs,
            "abs_tol": abs_tol,
            "asymptotic_ratio": float("nan"),
            "asymptotic_ratio_degenerate": True,
            "equal_refinement_ratio": equal_refinement_ratio,
            "small_refinement_ratio": small_refinement_ratio,
            "formal_order": formal_order,
            "order_relative_error": None,
            "asymptotic_ratio_formal": None,
            "formal_order_consistent": None,
            "four_grid": None,
            "warnings": [
                "All grid differences are within zero tolerance (f1 == f2 == f3); "
                "observed order p and GCI are undefined (INCONCLUSIVE)."
            ],
            "monotonic": False,
            "valid": False,
            "qoi_change_21_abs": abs(e21),
            "qoi_change_21_pct": 100.0 * abs(e21 / f1) if f1 else float("nan"),
            "grid_span_abs": grid_span_abs,
            "n_grids": n_grids,
            "r21": r21,
            "r32": r32,
            "zero_reference": zero_reference,
            "f1_zero": f1 == 0.0,
        }
        res_zero["status"] = _status_from_verdict(_verdict(res_zero))
        return res_zero

    if de21 == 0:
        res_tied = {
            "regime": "fine_pair_tied",
            "convergence_ratio_R": 0.0,
            "r_crit": r_crit,
            "converging": False,
            "observed_order_p": float("nan"),
            "order_converged": False,
            "richardson_f_exact": float("nan"),
            "gci_fine_abs": float("nan"),
            "gci_coarse_abs": float("nan"),
            "gci_fine_pct": float("nan"),
            "gci_coarse_pct": float("nan"),
            "Fs": Fs,
            "abs_tol": abs_tol,
            "asymptotic_ratio": float("nan"),
            "asymptotic_ratio_degenerate": True,
            "equal_refinement_ratio": equal_refinement_ratio,
            "small_refinement_ratio": small_refinement_ratio,
            "formal_order": formal_order,
            "order_relative_error": None,
            "asymptotic_ratio_formal": None,
            "formal_order_consistent": None,
            "four_grid": None,
            "warnings": [
                "Fine pair is tied (f1 == f2) while f3 differs; observed order p is undefined. "
                "Check solver output precision/digits or grid spacing (INCONCLUSIVE)."
            ],
            "monotonic": False,
            "valid": False,
            "qoi_change_21_abs": abs(e21),
            "qoi_change_21_pct": 100.0 * abs(e21 / f1) if f1 else float("nan"),
            "grid_span_abs": grid_span_abs,
            "n_grids": n_grids,
            "r21": r21,
            "r32": r32,
            "zero_reference": zero_reference,
            "f1_zero": f1 == 0.0,
        }
        res_tied["status"] = _status_from_verdict(_verdict(res_tied))
        return res_tied

    # Exact Roache / Celik monotonic convergence criterion for general (possibly unequal) r:
    # 0 < R < R_crit = ln(r21) / ln(r32).
    R = float("inf") if e32 == 0.0 else e21 / e32
    converging = 0.0 < R < r_crit
    p, _s, order_converged = _solve_order(
        r21, r32, e21, e32, lnr21=lnr21, lnr32=lnr32
    )

    if converging and order_converged and isfinite(p) and p > 0.0:
        try:
            denom_21 = expm1(p * lnr21)
            rp = 1.0 + denom_21
        except OverflowError:
            denom_21 = float("inf")
            rp = float("inf")

        try:
            denom_32 = expm1(p * lnr32)
        except OverflowError:
            denom_32 = float("inf")
    else:
        denom_21 = float("nan")
        denom_32 = float("nan")
        rp = float("nan")

    # Cancellation-safe Richardson extrapolation: (r^p*f1 - f2)/(r^p - 1) == f1 - e21/(r^p - 1)
    f_exact = (f1 - e21 / denom_21) if (isfinite(denom_21) and denom_21 != 0.0) else float("nan")
    gci_fine_abs = (Fs * abs(e21) / denom_21) if (isfinite(denom_21) and denom_21 > 0.0) else float("nan")
    gci_coarse_abs = (Fs * abs(e32) / denom_32) if (isfinite(denom_32) and denom_32 > 0.0) else float("nan")
    eps21 = abs(e21 / f1) if f1 != 0.0 else float("nan")
    eps32 = abs(e32 / f2) if f2 != 0.0 else float("nan")
    gci_fine = (Fs * eps21 / denom_21) if (isfinite(eps21) and isfinite(denom_21) and denom_21 > 0.0) else float("nan")
    gci_coarse = (Fs * eps32 / denom_32) if (isfinite(eps32) and isfinite(denom_32) and denom_32 > 0.0) else float("nan")
    denom_ar = rp * gci_fine
    asymptotic_ratio = (
        (gci_coarse / denom_ar)
        if (isfinite(denom_ar) and denom_ar != 0.0 and isfinite(gci_coarse))
        else float("nan")
    )

    f_ratio = abs(f1 / f2) if f2 != 0.0 else float("nan")
    ar_matches_f_ratio = (
        converging
        and order_converged
        and isfinite(asymptotic_ratio)
        and isfinite(f_ratio)
        and abs(asymptotic_ratio - f_ratio) <= 1e-3 * max(1.0, abs(f_ratio))
    )
    asymptotic_ratio_degenerate = bool(equal_refinement_ratio or ar_matches_f_ratio)

    warnings: list[str] = []
    if Fs < STANDARD_FS * (1.0 - BOUNDARY_REL_TOL):
        warnings.append(
            f"safety factor Fs={Fs:g} is below Roache's 3-grid standard {STANDARD_FS:g}; "
            "verdict capped at WARN."
        )
    if small_refinement_ratio:
        warnings.append(
            f"refinement ratio below Roache's recommended {MIN_RECOMMENDED_RATIO:.1f} "
            f"(r21={r21:.3f}, r32={r32:.3f}); discretization error may be hard to separate from noise."
        )
    if zero_reference:
        reference = "f1" if f1 == 0.0 else "f2"
        warnings.append(
            f"{reference} = 0 makes the relative GCI undefined for its pair. "
            "Assess gci_fine_abs against a justified --abs-tol in QoI units."
        )
    elif equal_refinement_ratio and converging:
        warnings.append(
            "equal-r (r21 ~= r32) 3-grid asymptotic ratio GCI_23/(r^p*GCI_12) algebraically reduces "
            "to |f1/f2| and does NOT prove asymptotic-range convergence; supply --formal-order or a 4th grid."
        )
    elif asymptotic_ratio_degenerate and converging:
        warnings.append(
            "3-grid asymptotic ratio computed with the same-triplet observed p algebraically reduces "
            "to |f1/f2| and does NOT prove asymptotic-range convergence; supply --formal-order or a 4th grid."
        )

    order_relative_error = None
    asymptotic_ratio_formal = None
    formal_order_consistent = None
    if formal_order is not None:
        order_relative_error = abs(p - formal_order) / formal_order if isfinite(p) else float("nan")
        formal_order_consistent = (
            converging
            and order_converged
            and isfinite(order_relative_error)
            and (order_relative_error <= FORMAL_ORDER_REL_TOL * (1.0 + BOUNDARY_REL_TOL))
        )
        try:
            d21_f = expm1(formal_order * lnr21)
            d32_f = expm1(formal_order * lnr32)
            rp_f = 1.0 + d21_f
            gci_f_fine = Fs * eps21 / d21_f if (isfinite(eps21) and d21_f > 0.0) else float("nan")
            gci_f_coarse = Fs * eps32 / d32_f if (isfinite(eps32) and d32_f > 0.0) else float("nan")
            den_f = rp_f * gci_f_fine
            asymptotic_ratio_formal = (
                gci_f_coarse / den_f if (den_f != 0.0 and isfinite(den_f) and isfinite(gci_f_coarse)) else float("nan")
            )
        except OverflowError:
            asymptotic_ratio_formal = float("nan")
        if converging and isfinite(order_relative_error) and not formal_order_consistent:
            warnings.append(
                f"observed order p={p:.3f} deviates {100.0 * order_relative_error:.1f}% from "
                f"formal order {formal_order:.3f} (threshold {100.0 * FORMAL_ORDER_REL_TOL:.0f}%)."
            )

    four_grid = None
    if dh4 is not None:
        if df3 == df2:
            four_grid = {
                "p_234": float("nan"),
                "converging_234": False,
                "order_rel_diff": float("nan"),
                "consistent": False,
            }
            warnings.append("4-grid check: f2 == f3 on coarse triplet; cannot compare observed orders.")
        else:
            coarse_res = gci(dh2, df2, dh3, df3, dh4, df4, Fs=Fs)
            p_234 = coarse_res["observed_order_p"]
            denom_p = max(abs(p), abs(p_234)) if (isfinite(p) and isfinite(p_234)) else 0.0
            rel_diff = (abs(p - p_234) / denom_p) if denom_p > 0.0 else float("nan")
            consistent = (
                converging
                and coarse_res["converging"]
                and order_converged
                and coarse_res["order_converged"]
                and isfinite(rel_diff)
                and rel_diff <= FOUR_GRID_ORDER_REL_TOL * (1.0 + BOUNDARY_REL_TOL)
            )
            four_grid = {
                "p_234": p_234,
                "converging_234": coarse_res["converging"],
                "order_rel_diff": rel_diff,
                "consistent": consistent,
            }
            if not consistent:
                warnings.append(
                    f"4-grid order check inconsistent: p_123={p:.3f} vs p_234={p_234:.3f} "
                    f"(converging_234={coarse_res['converging']})."
                )
        r43 = float(dh4 / dh3)
        four_grid["r43"] = r43
        r43_ok = r43 >= MIN_RECOMMENDED_RATIO * (1.0 - BOUNDARY_REL_TOL)
        four_grid["corroborates"] = (
            four_grid["consistent"] and not small_refinement_ratio and r43_ok
        )
        if not r43_ok:
            warnings.append(
                f"4-grid check: r43={r43:.3f} < {MIN_RECOMMENDED_RATIO:g}. "
                "The fourth grid is too close to the third to corroborate the observed order."
            )

    if R <= 0.0:
        regime = "oscillatory"
    elif R >= r_crit:
        regime = "divergent"
    else:
        regime = "monotonic_convergent"

    valid = (
        converging
        and isfinite(p)
        and p > 0.0
        and isfinite(f_exact)
        and isfinite(gci_fine_abs)
        and gci_fine_abs > 0.0
    )
    res = {
        "h1": float(dh1),
        "f1": float(df1),
        "h2": float(dh2),
        "f2": float(df2),
        "h3": float(dh3),
        "f3": float(df3),
        "h4": float(dh4) if dh4 is not None else None,
        "f4": float(df4) if df4 is not None else None,
        "h1_str": str(dh1),
        "f1_str": str(df1),
        "h2_str": str(dh2),
        "f2_str": str(df2),
        "h3_str": str(dh3),
        "f3_str": str(df3),
        "h4_str": str(dh4) if dh4 is not None else None,
        "f4_str": str(df4) if df4 is not None else None,
        "Fs_str": str(dFs),
        "regime": regime,
        "convergence_ratio_R": R,
        "r_crit": r_crit,
        "converging": converging,
        "observed_order_p": p,
        "order_converged": order_converged,
        "richardson_f_exact": f_exact,
        "gci_fine_abs": gci_fine_abs,
        "gci_coarse_abs": gci_coarse_abs,
        "gci_fine_pct": 100.0 * gci_fine if isfinite(gci_fine) else float("nan"),
        "gci_coarse_pct": 100.0 * gci_coarse if isfinite(gci_coarse) else float("nan"),
        "Fs": Fs,
        "abs_tol": abs_tol,
        "asymptotic_ratio": asymptotic_ratio,
        "asymptotic_ratio_degenerate": asymptotic_ratio_degenerate,
        "equal_refinement_ratio": equal_refinement_ratio,
        "small_refinement_ratio": small_refinement_ratio,
        "formal_order": formal_order,
        "order_relative_error": order_relative_error,
        "asymptotic_ratio_formal": asymptotic_ratio_formal,
        "formal_order_consistent": formal_order_consistent,
        "four_grid": four_grid,
        "warnings": warnings,
        "monotonic": R > 0.0,
        "valid": valid,
        "qoi_change_21_abs": abs(e21),
        "qoi_change_21_pct": 100.0 * eps21 if isfinite(eps21) else float("nan"),
        "grid_span_abs": grid_span_abs,
        "n_grids": n_grids,
        "r21": r21,
        "r32": r32,
        "zero_reference": zero_reference,
        "f1_zero": df1 == 0,
        "f2_zero": df2 == 0,
    }
    res["status"] = _status_from_verdict(_verdict(res))
    return res


def _status_from_verdict(verdict_text: str) -> str:
    """Extract canonical machine-readable status token from a verdict string."""
    token = verdict_text.split(" ", 1)[0].strip().upper()
    if token in EXIT_CODES:
        return token
    return "FAIL"


def _verdict(res):
    if res.get("regime") == "zero_signal":
        return (
            "INCONCLUSIVE - all grid differences are zero (f1 == f2 == f3); "
            "observed order p and GCI are undefined."
        )
    if res.get("regime") == "fine_pair_tied":
        return (
            "INCONCLUSIVE - fine pair is tied (f1 == f2) while f3 differs; "
            "observed order p is undefined (check output precision or grid spacing)."
        )
    R = res["convergence_ratio_R"]
    r_crit = res.get("r_crit", 1.0)
    # Reject non-converging data FIRST — a small/positive GCI is meaningless there.
    if R <= 0.0:
        return ("REJECT - non-monotone (sign-changing) refinement (R<=0); monotone power-law GCI is invalid "
                "(a sign change alone does not prove the limit was bracketed) — add a finer grid / fix the model.")
    if R >= r_crit:
        return (
            f"REJECT - no positive single-power fit on this triplet "
            f"(convergence ratio R={R:.3f} >= R_crit={r_crit:.3f}): no positive observed order p exists. "
            "Do NOT report a GCI; fix the model / add grids."
        )
    if not isfinite(res["richardson_f_exact"]):
        return "REJECT - Richardson extrapolation overflowed (non-finite f_exact); check input scaling."
    if not res["valid"] or not isfinite(res["observed_order_p"]) or res["observed_order_p"] <= 0.0:
        return (f"REJECT - not in the asymptotic range (p={res['observed_order_p']:.3f}); GCI not meaningful.")
    if not res["order_converged"]:
        return "MARGINAL - order-of-accuracy iteration did not converge; treat p (and the GCI) with caution."

    abs_tol = res.get("abs_tol")
    if abs_tol is not None:
        ok_band = isfinite(res["gci_fine_abs"]) and res["gci_fine_abs"] <= abs_tol * (1.0 + BOUNDARY_REL_TOL)
        if not ok_band:
            return (
                f"FAIL - fine-grid absolute GCI ({res['gci_fine_abs']:.5g}) exceeds "
                f"abs_tol ({abs_tol:.5g}); refine further."
            )
    else:
        if res.get("f1_zero") or not isfinite(res["gci_fine_pct"]):
            return (
                "INCONCLUSIVE - relative GCI undefined at f1 = 0; "
                "supply --abs-tol in QoI units to gate on gci_fine_abs."
            )
        ok_band = (
            res["gci_fine_pct"] <= 3.0 * (1.0 + BOUNDARY_REL_TOL)
            and res["qoi_change_21_pct"] <= 2.0 * (1.0 + BOUNDARY_REL_TOL)
        )
        if not ok_band:
            return "FAIL - refine further; QoI not yet mesh-independent."

    if res.get("small_refinement_ratio"):
        return (
            f"MARGINAL - small GCI, but refinement ratio r < {MIN_RECOMMENDED_RATIO:.1f} "
            f"(r21={res['r21']:.3f}, r32={res['r32']:.3f}); refine/coarsen so r >= {MIN_RECOMMENDED_RATIO:.1f}."
        )

    if res.get("formal_order") is not None and not res.get("formal_order_consistent"):
        rel_pct = 100.0 * res["order_relative_error"]
        return (
            f"MARGINAL - small GCI, but observed order p={res['observed_order_p']:.3f} deviates "
            f"{rel_pct:.1f}% from formal order {res['formal_order']:.3f}; add a finer grid."
        )

    four_grid = res.get("four_grid")
    if four_grid is not None and not four_grid["consistent"]:
        p234 = four_grid["p_234"]
        p234_s = f"{p234:.3f}" if isfinite(p234) else "n/a"
        return (
            f"MARGINAL - small GCI, but 4-grid observed orders disagree "
            f"(p_123={res['observed_order_p']:.3f} vs p_234={p234_s}); refine further."
        )

    if res.get("Fs", STANDARD_FS) < STANDARD_FS * (1.0 - BOUNDARY_REL_TOL):
        return (
            f"WARN - safety factor Fs={res['Fs']:g} < {STANDARD_FS:g} (Roache 3-grid standard); "
            "cannot certify PASS."
        )

    corroborated = (
        res.get("formal_order_consistent") is True
        or (four_grid is not None and four_grid["corroborates"])
    )
    if corroborated:
        return "PASS - converging (0<R<R_crit), fine-grid GCI within tolerance, and observed order corroborated."
    if four_grid is not None:
        return (
            f"WARN - orders agree but r43 < {MIN_RECOMMENDED_RATIO:g}. "
            "Use a more widely spaced fourth grid or an independently justified formal order."
        )
    if res.get("asymptotic_ratio_degenerate") and not res.get("f2_zero"):
        return (
            "WARN - converging (0<R<R_crit), p>0, fine-grid GCI small, "
            "but 3-grid AR is algebraically |f1/f2|; confirm asymptotic range with --formal-order or --grid4."
        )
    return "WARN - observed order lacks independent corroboration."


_GCI_TO_CANONICAL_STATUS = {
    "PASS": "PASS",
    "FAIL": "FAIL",
    "REJECT": "FAIL",
    "WARN": "WARN",
    "MARGINAL": "WARN",
    "INCONCLUSIVE": "INCONCLUSIVE",
    "ERROR": "USAGE_ERROR",
    "USAGE_ERROR": "USAGE_ERROR",
}


def canonical_triad_status(gci_status: str) -> str:
    """Map native GCI status to canonical Triad 1.0 §3 status vocabulary."""
    key = str(gci_status).strip().upper()
    if key not in _GCI_TO_CANONICAL_STATUS:
        raise ValueError(f"Unknown GCI status: {gci_status!r}")
    return _GCI_TO_CANONICAL_STATUS[key]


def build_gci_triad_envelope(
    res: dict,
    *,
    mode: str | None = None,
    revision: str | None = None,
    cad_sha256: str | None = None,
    input_sha256: str | None = None,
    inputs: dict | None = None,
) -> dict:
    """Build a strict `triad_envelope.v1` envelope for a GCI convergence result."""
    if input_sha256 is None:
        fp_src = inputs if inputs is not None else {
            "r21": res.get("r21"),
            "r32": res.get("r32"),
            "n_grids": res.get("n_grids"),
            "Fs": res.get("Fs"),
            "formal_order": res.get("formal_order"),
            "abs_tol": res.get("abs_tol"),
            "qoi_change_21_abs": res.get("qoi_change_21_abs"),
            "grid_span_abs": res.get("grid_span_abs"),
        }
        in_sha = units_check.canonical_input_sha256(_json_safe(fp_src))
    else:
        in_sha = input_sha256

    native_status = str(res["status"])
    env_status = canonical_triad_status(native_status)
    regime = res.get("regime")
    has_signal = regime not in ("zero_signal", "fine_pair_tied")

    checked = ["refinement_ratio_r_ge_1_3"]
    skipped: list[str] = []

    if has_signal:
        checked.append("monotone_convergence_ratio")
    else:
        skipped.append("monotone_convergence_ratio")

    if has_signal and res.get("converging") and res.get("order_converged"):
        checked.append("observed_order_p")
    else:
        skipped.append("observed_order_p")

    if res.get("abs_tol") is not None:
        if has_signal and res.get("valid") and isfinite(res.get("gci_fine_abs", float("nan"))):
            checked.append("abs_tol_band")
        else:
            skipped.append("abs_tol_band")
    else:
        if has_signal and res.get("valid") and not res.get("f1_zero") and isfinite(res.get("gci_fine_pct", float("nan"))):
            checked.append("relative_gci_band")
        else:
            skipped.append("relative_gci_band")

    if res.get("formal_order") is not None and res.get("formal_order_consistent") is not None:
        checked.append("formal_order_corroboration")
    else:
        skipped.append("formal_order_corroboration")

    if res.get("four_grid") is not None:
        checked.append("four_grid_corroboration")
    else:
        skipped.append("four_grid_corroboration")

    limitations = list(res.get("warnings") or [])
    if env_status != native_status:
        limitations.append(
            f"native GCI status '{native_status}' normalized to canonical triad_envelope status '{env_status}'"
        )
    if cad_sha256 is None:
        limitations.append("cad_sha256 not bound")
    if revision is None:
        limitations.append("revision not declared")
    if not mode:
        limitations.append("operating mode not declared")

    return units_check.build_triad_envelope(
        check_type="gci_convergence",
        status=env_status,
        input_sha256=in_sha,
        checked_items=checked,
        skipped_checks=skipped,
        open_limitations=limitations,
        cad_sha256=cad_sha256,
        revision=revision,
        modes_checked=[mode.strip()] if (isinstance(mode, str) and mode.strip()) else (),
    )


def two_grid_diagnostic(h1, f1, h2, f2) -> dict:
    """2-grid diagnostic sensitivity summary (§4.2): NEVER emits PASS, QUALIFIED, p, or GCI bound.

    Inputs must be finite reals with 0 < h1 < h2 (finest grid first). Computes exact
    refinement ratio `r21`, `signed_delta` (`f1 - f2`), `grid_span_abs`, and `grid_span_pct`.
    """
    _, dh1 = _validate_finite("h1", h1)
    _, df1 = _validate_finite("f1", f1)
    _, dh2 = _validate_finite("h2", h2)
    _, df2 = _validate_finite("f2", f2)
    raw_h1 = str(dh1)
    raw_f1 = str(df1)
    raw_h2 = str(dh2)
    raw_f2 = str(df2)

    q_h1 = Fraction(dh1)
    q_f1 = Fraction(df1)
    q_h2 = Fraction(dh2)
    q_f2 = Fraction(df2)

    if q_h1 <= 0 or q_h2 <= 0:
        raise ValueError("Grid sizes h1, h2 must be positive.")
    if q_h2 <= q_h1:
        raise ValueError(f"Expected strictly increasing grid sizes h1 < h2 (finest first); got h1={raw_h1}, h2={raw_h2}.")

    r21_q = q_h2 / q_h1
    signed_delta_q = q_f1 - q_f2
    span_abs_q = abs(signed_delta_q)
    f1_zero = (q_f1 == 0)

    def _f64(q: Fraction, name: str) -> float:
        try:
            fv = float(q)
        except OverflowError as exc:
            raise ValueError(f"two_grid_diagnostic {name} overflowed float64") from exc
        if not isfinite(fv):
            raise ValueError(f"two_grid_diagnostic {name} overflowed float64")
        return 0.0 if fv == 0.0 else fv

    r21 = _f64(r21_q, "r21")
    signed_delta = _f64(signed_delta_q, "signed_delta")
    grid_span_abs = _f64(span_abs_q, "grid_span_abs")
    grid_span_pct = float("nan") if f1_zero else _f64(Fraction(100) * span_abs_q / abs(q_f1), "grid_span_pct")

    warnings: list[str] = [
        "Two-grid diagnostic only: observed order p, monotone convergence ratio R, and GCI discretization bound require >=3 systematically refined grids; NEVER QUALIFIED."
    ]
    if r21_q < Fraction(13, 10):
        warnings.append(f"Refinement ratio r21={r21:.3f} < 1.3 (recommended minimum spacing).")
    if f1_zero:
        warnings.append("f1 == 0: relative grid_span_pct is undefined (use grid_span_abs in QoI units).")

    return {
        "mode_kind": "two_grid_diagnostic",
        "n_grids": 2,
        "h1": _f64(q_h1, "h1"),
        "f1": _f64(q_f1, "f1"),
        "h2": _f64(q_h2, "h2"),
        "f2": _f64(q_f2, "f2"),
        "h1_str": raw_h1,
        "f1_str": raw_f1,
        "h2_str": raw_h2,
        "f2_str": raw_f2,
        "r21": r21,
        "signed_delta": signed_delta,
        "grid_span_abs": grid_span_abs,
        "grid_span_pct": grid_span_pct,
        "f1_zero": f1_zero,
        "valid": False,
        "status": "DIAGNOSTIC",
        "gci_status": "DIAGNOSTIC",
        "canonical_status": "DIAGNOSTIC",
        "warnings": warnings,
    }


def build_two_grid_triad_envelope(
    res: dict,
    *,
    mode: str | None = None,
    revision: str | None = None,
    cad_sha256: str | None = None,
) -> dict:
    """Build a `triad_envelope.v1` for `--two-grid-diagnostic` (strictly `DIAGNOSTIC`, never `PASS`)."""
    in_sha = units_check.canonical_input_sha256({
        "mode_kind": "two_grid_diagnostic",
        "h1": res["h1_str"],
        "f1": res["f1_str"],
        "h2": res["h2_str"],
        "f2": res["f2_str"],
    })
    checked = ["refinement_ratio_r21", "two_grid_delta"]
    skipped = ["observed_order_p", "monotone_convergence_ratio", "gci_fine_bound"]
    limitations = list(res.get("warnings") or [])
    if cad_sha256 is None:
        limitations.append("cad_sha256 not bound")
    if revision is None:
        limitations.append("revision not declared")
    if not mode:
        limitations.append("operating mode not declared")
    return units_check.build_triad_envelope(
        check_type="gci_convergence",
        status="DIAGNOSTIC",
        input_sha256=in_sha,
        checked_items=checked,
        skipped_checks=skipped,
        open_limitations=limitations,
        cad_sha256=cad_sha256,
        revision=revision,
        modes_checked=[mode.strip()] if (isinstance(mode, str) and mode.strip()) else (),
    )


def _json_safe(obj):
    """Replace NaN/Inf floats with None for strict RFC 8259 JSON serialization."""
    if isinstance(obj, float):
        return obj if isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    return obj


def _parse_cli(argv):
    """Parse 6 positional floats (or 4 with --two-grid-diagnostic) plus optional flags."""
    if len(argv) == 1 and argv[0] in ("-h", "--help"):
        return None
    positionals = []
    formal_order = None
    Fs = STANDARD_FS
    h4 = None
    f4 = None
    abs_tol = None
    as_json = False
    canonical_status_flag = False
    two_grid = False
    mode = None
    revision = None
    cad_sha256 = None
    seen: set[str] = set()
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("-h", "--help"):
            raise ValueError("Pass -h/--help alone to display usage.")
        if tok in (
            "--json", "--canonical-status", "--two-grid-diagnostic", "--formal-order", "--fs",
            "--abs-tol", "--grid4", "--mode", "--revision", "--cad-sha256",
        ):
            if tok in seen:
                raise ValueError(f"Duplicate option: {tok}")
            seen.add(tok)
        if tok == "--json":
            as_json = True
            i += 1
        elif tok == "--canonical-status":
            canonical_status_flag = True
            i += 1
        elif tok == "--two-grid-diagnostic":
            two_grid = True
            i += 1
        elif tok == "--formal-order":
            if i + 1 >= len(argv):
                raise ValueError("--formal-order requires a numeric value.")
            formal_order = _parse_decimal_arg(argv[i + 1])
            i += 2
        elif tok == "--fs":
            if i + 1 >= len(argv):
                raise ValueError("--fs requires a numeric value.")
            Fs = _parse_decimal_arg(argv[i + 1])
            i += 2
        elif tok == "--abs-tol":
            if i + 1 >= len(argv):
                raise ValueError("--abs-tol requires a numeric value.")
            abs_tol = _parse_decimal_arg(argv[i + 1])
            i += 2
        elif tok == "--grid4":
            if i + 2 >= len(argv):
                raise ValueError("--grid4 requires two numeric values: h4 f4.")
            h4 = _parse_decimal_arg(argv[i + 1])
            f4 = _parse_decimal_arg(argv[i + 2])
            i += 3
        elif tok == "--mode":
            if i + 1 >= len(argv) or argv[i + 1].startswith("-"):
                raise ValueError("--mode requires a non-option value.")
            mode = argv[i + 1].strip()
            if not mode:
                raise ValueError("--mode must be non-empty.")
            i += 2
        elif tok == "--revision":
            if i + 1 >= len(argv) or argv[i + 1].startswith("-"):
                raise ValueError("--revision requires a non-option value.")
            revision = argv[i + 1].strip()
            if not revision:
                raise ValueError("--revision must be non-empty.")
            i += 2
        elif tok == "--cad-sha256":
            if i + 1 >= len(argv) or argv[i + 1].startswith("-"):
                raise ValueError("--cad-sha256 requires a 64-hex SHA-256 digest.")
            cad_sha256 = units_check.validate_sha256(argv[i + 1], "--cad-sha256", allow_none=False)
            i += 2
        elif tok.startswith("--"):
            raise ValueError(f"Unknown option: {tok}")
        else:
            positionals.append(_parse_decimal_arg(tok))
            i += 1
    if two_grid:
        disallowed = [opt for opt in ("--formal-order", "--fs", "--abs-tol", "--grid4") if opt in seen]
        if disallowed:
            raise ValueError(f"--two-grid-diagnostic cannot be combined with 3-grid GCI option(s): {disallowed}")
        if len(positionals) != 4:
            raise ValueError("--two-grid-diagnostic requires exactly 4 positional numbers: h1 f1 h2 f2.")
    else:
        if len(positionals) != 6:
            raise ValueError("Expected 6 positional numbers: h1 f1 h2 f2 h3 f3.")
    return (
        positionals, Fs, formal_order, h4, f4, abs_tol,
        as_json, canonical_status_flag, two_grid, mode, revision, cad_sha256,
    )


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    want_canonical = "--canonical-status" in argv
    try:
        parsed = _parse_cli(argv)
        if parsed is None:
            print(__doc__)
            return 0
        (
            positionals, Fs, formal_order, h4, f4, abs_tol,
            as_json, canonical_status_flag, two_grid, mode, revision, cad_sha256,
        ) = parsed
        if two_grid:
            h1, f1, h2, f2 = positionals
            res2 = two_grid_diagnostic(h1, f1, h2, f2)
        else:
            h1, f1, h2, f2, h3, f3 = positionals
            res = gci(
                h1, f1, h2, f2, h3, f3,
                Fs=Fs, formal_order=formal_order, h4=h4, f4=f4, abs_tol=abs_tol,
            )
    except ValueError as e:
        if "--json" in argv:
            err_env = units_check.build_triad_envelope(
                check_type="gci_convergence",
                status="USAGE_ERROR",
                input_sha256=units_check.canonical_input_sha256({"argv": list(argv)}),
                checked_items=[],
                skipped_checks=[
                    "refinement_ratio_r_ge_1_3",
                    "monotone_convergence_ratio",
                    "observed_order_p",
                    "relative_gci_band",
                    "formal_order_corroboration",
                    "four_grid_corroboration",
                ],
                open_limitations=[str(e)],
            )
            print(json.dumps({
                "status": "USAGE_ERROR" if want_canonical else "ERROR",
                "gci_status": "ERROR",
                "canonical_status": "USAGE_ERROR",
                "error": str(e),
                "exit_code": 2,
                "triad_envelope": err_env,
            }, indent=2, allow_nan=False))
        else:
            print(f"error: {e}")
        return 2

    if two_grid:
        envelope2 = build_two_grid_triad_envelope(
            res2,
            mode=mode,
            revision=revision,
            cad_sha256=cad_sha256,
        )
        verdict2 = "DIAGNOSTIC: 2-grid refinement delta only (observed order p and GCI bound require >=3 grids)."
        if as_json:
            payload2 = _json_safe({
                **res2,
                "verdict": verdict2,
                "exit_code": 0,
                "triad_envelope": envelope2,
            })
            print(json.dumps(payload2, indent=2, allow_nan=False))
            return 0
        pct_s = f"{res2['grid_span_pct']:.3f} %" if isfinite(res2["grid_span_pct"]) else "n/a"
        print(f"refinement ratio r21  = {res2['r21']:.3f}")
        print(f"signed delta (f1-f2)  = {res2['signed_delta']:.5g}  (QoI units)")
        print(f"grid span (2 grids)   = {res2['grid_span_abs']:.5g}  ({pct_s}; descriptive only, NOT a GCI bound)")
        print(f"verdict               = {verdict2}")
        return 0

    verdict = _verdict(res)
    status = _status_from_verdict(verdict)
    exit_code = EXIT_CODES[status]

    if as_json:
        envelope = build_gci_triad_envelope(
            res,
            mode=mode,
            revision=revision,
            cad_sha256=cad_sha256,
            inputs={
                "h1": str(h1), "f1": str(f1),
                "h2": str(h2), "f2": str(f2),
                "h3": str(h3), "f3": str(f3),
                "h4": str(h4) if h4 is not None else None,
                "f4": str(f4) if f4 is not None else None,
                "Fs": str(Fs),
                "formal_order": str(formal_order) if formal_order is not None else None,
                "abs_tol": str(abs_tol) if abs_tol is not None else None,
            },
        )
        payload = _json_safe({
            **res,
            "status": envelope["status"] if canonical_status_flag else res["status"],
            "gci_status": res["status"],
            "canonical_status": envelope["status"],
            "verdict": verdict,
            "exit_code": exit_code,
            "triad_envelope": envelope,
        })
        print(json.dumps(payload, indent=2, allow_nan=False))
        return exit_code

    def percentage(value):
        return f"{value:.3f} %" if isfinite(value) else "n/a"

    def qty(value):
        return f"{value:.5g}" if isfinite(value) else "n/a"

    print(f"refinement ratios     = r21 {res['r21']:.3f}, r32 {res['r32']:.3f}")
    print(f"convergence ratio R   = {res['convergence_ratio_R']:.3f}  (0<R<R_crit={res['r_crit']:.3f} converging)")
    print(f"observed order p      = {res['observed_order_p']:.3f}"
          f"{'' if res['order_converged'] else '  (iteration NOT converged)'}")
    print(f"Richardson f_exact    = {qty(res['richardson_f_exact'])}")
    print(f"GCI_fine (abs)        = +/- {qty(res['gci_fine_abs'])}  (QoI units)")
    print(f"GCI_fine              = {percentage(res['gci_fine_pct'])}")
    print(f"GCI_coarse            = {percentage(res['gci_coarse_pct'])}")
    if res["abs_tol"] is not None:
        print(f"abs tolerance         = {qty(res['abs_tol'])}  (QoI units)")
    ar_note = (
        "(DEGENERATE: = |f1/f2| with 3-grid p; use --formal-order or --grid4)"
        if res["asymptotic_ratio_degenerate"]
        else "(want ~1.0)"
    )
    ar = res["asymptotic_ratio"]
    print("asymptotic ratio      =", f"{ar:.4f}  {ar_note}" if isfinite(ar) else "n/a")
    print(f"QoI change (fine pair)= {percentage(res['qoi_change_21_pct'])}  (abs {qty(res['qoi_change_21_abs'])})")
    print(f"grid span ({res['n_grids']} grids)   = {qty(res['grid_span_abs'])}  (QoI units; descriptive, not an error bound)")
    if res["formal_order"] is not None:
        rel_err = res["order_relative_error"]
        ar_formal = res["asymptotic_ratio_formal"]
        rel_s = f"{100.0 * rel_err:.1f} %" if rel_err is not None and isfinite(rel_err) else "n/a"
        arf_s = f"{ar_formal:.4f}" if ar_formal is not None and isfinite(ar_formal) else "n/a"
        print(
            f"formal order check    = p_formal {res['formal_order']:.3f}, "
            f"|p-p_f|/p_f = {rel_s}, "
            f"AR(p_formal) = {arf_s}"
        )
    if res["four_grid"] is not None:
        fg = res["four_grid"]
        rel_s = f"{100.0 * fg['order_rel_diff']:.1f} %" if isfinite(fg["order_rel_diff"]) else "nan"
        print(
            f"4-grid order check    = p_123 {res['observed_order_p']:.3f} vs "
            f"p_234 {fg['p_234']:.3f} (rel diff {rel_s}, consistent={fg['consistent']})"
        )
    for w in res["warnings"]:
        print(f"warning               = {w}")
    print(f"verdict               = {verdict}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
