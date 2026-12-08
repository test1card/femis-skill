#!/usr/bin/env python3
"""
Grid Convergence Index (GCI) — Roache / ASME V&V 20 / Celik et al. 2008.

Quantifies discretization uncertainty from >=3 systematically refined meshes (or
time steps) tracking ONE scalar QoI. Use it as the mesh/time-step convergence
gate before reporting a final QoI: accept ONLY when refinement is monotonically
CONVERGING (Roache convergence ratio 0 < R < R_crit = ln(r21)/ln(r32)), observed
order p is sane (p > 0, corroborated against --formal-order or --grid4),
refinement ratios satisfy r >= 1.3, and the fine-grid GCI is small (~1-3%).

ASYMPTOTIC RATIO DEGENERACY WARNING:
  When p is solved from the same 3 grids (especially for equal refinement ratios
  r21 == r32, and in general for the exact 3-grid Celik observed order on
  monotone data), GCI_23 / (r21^p * GCI_12) algebraically reduces to |f1 / f2|.
  That ratio near 1.0 therefore does NOT prove asymptotic-range convergence!
  Without --formal-order or --grid4 corroboration, the verdict is capped at WARN
  (never PASS). To confirm asymptotic-range behavior genuinely, pass
  --formal-order P (comparing observed p against formal order and evaluating AR
  at p_formal) and/or supply a 4th grid (--grid4 h4 f4) to verify p_123 ~= p_234.

REJECTED / INCONCLUSIVE, never PASSED:
  * f1 == f2 == f3 -> INCONCLUSIVE (zero signal; p and GCI are undefined).
  * R <= 0         -> REJECT: oscillatory (QoI swings either side of the limit).
  * R >= R_crit    -> REJECT: DIVERGING or zero-order (no positive p exists).
A negative/non-finite/garbage uncertainty is never a PASS.

Exit codes:
  0 : PASS, WARN, or MARGINAL
  1 : INCONCLUSIVE (e.g., zero signal f1 == f2 == f3)
  2 : REJECT, FAIL, or invalid input arguments

Handles UNEQUAL refinement ratios via exact monotonic bracketed root-finding for
the Celik (2008) equation (reduces exactly to ln|e32/e21|/ln(r) when r21 == r32)
and uses math.expm1(p * math.log1p((h_coarse - h_fine) / h_fine)) to avoid
catastrophic cancellation as r -> 1.

Stdlib only. Usage:
    python gci.py h1 f1 h2 f2 h3 f3 [--formal-order P] [--fs FS] [--grid4 h4 f4]
where (h1,f1) is the FINEST grid. h = representative cell size (or time step);
f = the QoI on that grid. h1 < h2 < h3 (< h4) (need not be a constant ratio).

Example (peak temperature, K), r ~ 2 refinement:
    python gci.py  1.0 305.20  2.0 306.10  4.0 308.50
"""
from __future__ import annotations

import sys
from math import copysign, exp, expm1, isfinite, log, log1p

MIN_RECOMMENDED_RATIO = 1.3
EQUAL_RATIO_REL_TOL = 0.05
FORMAL_ORDER_REL_TOL = 0.25
FOUR_GRID_ORDER_REL_TOL = 0.25
ZERO_SIGNAL_EPS = 1e-12

EXIT_CODES = {
    "PASS": 0,
    "WARN": 0,
    "MARGINAL": 0,
    "INCONCLUSIVE": 1,
    "FAIL": 2,
    "REJECT": 2,
}


def _validate_finite(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number.")
    val = float(value)
    if not isfinite(val):
        raise ValueError(f"{name} must be finite (got {value!r}).")
    return val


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


def gci(h1, f1, h2, f2, h3, f3, Fs=1.25, formal_order=None, h4=None, f4=None):
    """Return a dict with the Roache convergence ratio R, R_crit = ln(r21)/ln(r32),
    observed order p, Richardson extrapolate, the two GCIs, asymptotic-range ratio,
    degeneracy and refinement-ratio diagnostics, optional formal-order / 4-grid checks,
    machine-readable status, and validity flags. Grids ordered fine->coarse.

    Key flags the verdict honours:
      convergence_ratio_R         : e21/e32. 0<R<R_crit converging; R<=0 oscillatory; R>=R_crit diverging.
      r_crit                      : ln(r21)/ln(r32), exact monotonic convergence upper bound on R.
      converging                  : 0 < R < r_crit.
      order_converged             : the p solver converged.
      equal_refinement_ratio      : |r21 - r32| / max(r21, r32) <= 0.05.
      asymptotic_ratio_degenerate : True when 3-grid AR algebraically collapses to |f1/f2|.
      small_refinement_ratio      : True when r21 < 1.3 or r32 < 1.3.
      warnings                    : list of diagnostic warning strings.
      valid                       : converging AND p>0 AND GCIs finite & positive.
      status                      : PASS | WARN | MARGINAL | INCONCLUSIVE | FAIL | REJECT.
    """
    h1 = _validate_finite("h1", h1)
    f1 = _validate_finite("f1", f1)
    h2 = _validate_finite("h2", h2)
    f2 = _validate_finite("f2", f2)
    h3 = _validate_finite("h3", h3)
    f3 = _validate_finite("f3", f3)
    Fs = _validate_finite("Fs", Fs)
    if Fs <= 0.0:
        raise ValueError("Safety factor Fs must be positive.")
    if formal_order is not None:
        formal_order = _validate_finite("formal_order", formal_order)
        if formal_order <= 0.0:
            raise ValueError("formal_order must be positive.")
    if (h4 is None) != (f4 is None):
        raise ValueError("Both h4 and f4 must be supplied together for a 4-grid check.")
    if h4 is not None:
        h4 = _validate_finite("h4", h4)
        f4 = _validate_finite("f4", f4)

    if not (h1 > 0.0 and h2 > 0.0 and h3 > 0.0):
        raise ValueError("Grid representative spacings must be positive (h > 0).")
    if not (h1 < h2 < h3):
        raise ValueError("Need h1 < h2 < h3 (finest first).")
    if h4 is not None and not (h3 < h4):
        raise ValueError("Need h3 < h4 (grids ordered finest to coarsest).")

    r21 = h2 / h1
    r32 = h3 / h2
    lnr21 = log1p((h2 - h1) / h1)
    lnr32 = log1p((h3 - h2) / h2)
    r_crit = lnr21 / lnr32
    e21 = f2 - f1
    e32 = f3 - f2

    equal_refinement_ratio = abs(r21 - r32) / max(r21, r32) <= EQUAL_RATIO_REL_TOL
    small_refinement_ratio = (r21 < MIN_RECOMMENDED_RATIO) or (r32 < MIN_RECOMMENDED_RATIO)

    # Scale-aware zero signal check: unit-invariant so small-unit QoIs (e.g. 1e-12 m)
    # retain genuine refinement signals while exact/roundoff ties return INCONCLUSIVE.
    scale = max(abs(f1), abs(f2), abs(f3))
    zero_tol = ZERO_SIGNAL_EPS * scale
    if abs(e21) <= zero_tol and abs(e32) <= zero_tol:
        res_zero = {
            "regime": "zero_signal",
            "convergence_ratio_R": float("nan"),
            "r_crit": r_crit,
            "converging": False,
            "observed_order_p": float("nan"),
            "order_converged": False,
            "richardson_f_exact": float("nan"),
            "gci_fine_pct": float("nan"),
            "gci_coarse_pct": float("nan"),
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
            "qoi_change_21_pct": 0.0,
            "r21": r21,
            "r32": r32,
        }
        res_zero["status"] = _status_from_verdict(_verdict(res_zero))
        return res_zero

    if e21 == 0.0:
        raise ValueError("f1 == f2: QoI already mesh-independent (or duplicate grids).")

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

    # Cancellation-safe Richardson extrapolation: (r^p*f1 - f2)/(r^p - 1) == f1 + (f1 - f2)/(r^p - 1)
    f_exact = (f1 + (f1 - f2) / denom_21) if (isfinite(denom_21) and denom_21 != 0.0) else float("nan")
    eps21 = abs(e21 / f1) if f1 != 0.0 else float("inf")
    eps32 = abs(e32 / f2) if f2 != 0.0 else float("inf")
    gci_fine = (Fs * eps21 / denom_21) if (isfinite(denom_21) and denom_21 > 0.0) else float("nan")
    gci_coarse = (Fs * eps32 / denom_32) if (isfinite(denom_32) and denom_32 > 0.0) else float("nan")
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
    if small_refinement_ratio:
        warnings.append(
            f"refinement ratio below Roache's recommended {MIN_RECOMMENDED_RATIO:.1f} "
            f"(r21={r21:.3f}, r32={r32:.3f}); discretization error may be hard to separate from noise."
        )
    if equal_refinement_ratio and converging:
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
            and (order_relative_error <= FORMAL_ORDER_REL_TOL)
        )
        try:
            d21_f = expm1(formal_order * lnr21)
            d32_f = expm1(formal_order * lnr32)
            rp_f = 1.0 + d21_f
            gci_f_fine = Fs * eps21 / d21_f if d21_f > 0.0 else float("nan")
            gci_f_coarse = Fs * eps32 / d32_f if d32_f > 0.0 else float("nan")
            den_f = rp_f * gci_f_fine
            asymptotic_ratio_formal = (
                gci_f_coarse / den_f if (den_f != 0.0 and isfinite(den_f) and isfinite(gci_f_coarse)) else float("nan")
            )
        except OverflowError:
            asymptotic_ratio_formal = float("nan")
        if converging and isfinite(order_relative_error) and order_relative_error > FORMAL_ORDER_REL_TOL:
            warnings.append(
                f"observed order p={p:.3f} deviates {100.0 * order_relative_error:.1f}% from "
                f"formal order {formal_order:.3f} (threshold {100.0 * FORMAL_ORDER_REL_TOL:.0f}%)."
            )

    four_grid = None
    if h4 is not None:
        if f3 == f2:
            four_grid = {
                "p_234": float("nan"),
                "converging_234": False,
                "order_rel_diff": float("nan"),
                "consistent": False,
            }
            warnings.append("4-grid check: f2 == f3 on coarse triplet; cannot compare observed orders.")
        else:
            coarse_res = gci(h2, f2, h3, f3, h4, f4, Fs=Fs)
            p_234 = coarse_res["observed_order_p"]
            denom_p = max(abs(p), abs(p_234)) if (isfinite(p) and isfinite(p_234)) else 0.0
            rel_diff = (abs(p - p_234) / denom_p) if denom_p > 0.0 else float("nan")
            consistent = (
                converging
                and coarse_res["converging"]
                and order_converged
                and coarse_res["order_converged"]
                and isfinite(rel_diff)
                and rel_diff <= FOUR_GRID_ORDER_REL_TOL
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
        and isfinite(gci_fine)
        and gci_fine > 0.0
        and isfinite(gci_coarse)
        and gci_coarse > 0.0
    )
    res = {
        "regime": regime,
        "convergence_ratio_R": R,
        "r_crit": r_crit,
        "converging": converging,
        "observed_order_p": p,
        "order_converged": order_converged,
        "richardson_f_exact": f_exact,
        "gci_fine_pct": 100.0 * gci_fine,
        "gci_coarse_pct": 100.0 * gci_coarse,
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
        "qoi_change_21_pct": 100.0 * eps21,
        "r21": r21,
        "r32": r32,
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
    R = res["convergence_ratio_R"]
    r_crit = res.get("r_crit", 1.0)
    # Reject non-converging data FIRST — a small/positive GCI is meaningless there.
    if R <= 0.0:
        return ("REJECT - non-monotone (oscillatory) refinement (R<=0); the QoI swings either side of the "
                "limit. GCI invalid; add a finer grid / fix the model.")
    if R >= r_crit:
        return (
            f"REJECT - DIVERGING or zero-order under refinement "
            f"(convergence ratio R={R:.3f} >= R_crit={r_crit:.3f}): no positive observed order p exists. "
            "Do NOT report a GCI; fix the model / add grids."
        )
    if not res["valid"] or not isfinite(res["observed_order_p"]) or res["observed_order_p"] <= 0.0:
        return (f"REJECT - not in the asymptotic range (p={res['observed_order_p']:.3f}); GCI not meaningful.")
    if not res["order_converged"]:
        return "MARGINAL - order-of-accuracy iteration did not converge; treat p (and the GCI) with caution."

    ok_band = res["gci_fine_pct"] <= 3.0 and res["qoi_change_21_pct"] <= 2.0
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
        return (
            f"MARGINAL - small GCI, but 4-grid observed orders disagree "
            f"(p_123={res['observed_order_p']:.3f} vs p_234={four_grid['p_234']:.3f}); refine further."
        )

    ok_asym = 0.9 <= res["asymptotic_ratio"] <= 1.1
    if not ok_asym:
        return "MARGINAL - small GCI but asymptotic ratio off 1.0; add a grid to confirm."

    corroborated = (
        res.get("formal_order_consistent") is True
        or (four_grid is not None and four_grid["consistent"])
    )
    if corroborated:
        return "PASS - converging (0<R<R_crit), fine-grid GCI small, and observed order corroborated."
    if res.get("asymptotic_ratio_degenerate"):
        return (
            "WARN - converging (0<R<R_crit), p>0, fine-grid GCI small, "
            "but 3-grid AR is algebraically |f1/f2|; confirm asymptotic range with --formal-order or --grid4."
        )
    return "PASS - converging (0<R<R_crit), p>0, fine-grid GCI small, and in the asymptotic range."


def _parse_cli(argv):
    """Parse 6 positional floats plus optional flags without breaking on negative QoIs."""
    positionals = []
    formal_order = None
    Fs = 1.25
    h4 = None
    f4 = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("-h", "--help"):
            return None
        if tok == "--formal-order":
            if i + 1 >= len(argv):
                raise ValueError("--formal-order requires a numeric value.")
            formal_order = float(argv[i + 1])
            i += 2
        elif tok == "--fs":
            if i + 1 >= len(argv):
                raise ValueError("--fs requires a numeric value.")
            Fs = float(argv[i + 1])
            i += 2
        elif tok == "--grid4":
            if i + 2 >= len(argv):
                raise ValueError("--grid4 requires two numeric values: h4 f4.")
            h4 = float(argv[i + 1])
            f4 = float(argv[i + 2])
            i += 3
        elif tok.startswith("--"):
            raise ValueError(f"Unknown option: {tok}")
        else:
            positionals.append(float(tok))
            i += 1
    if len(positionals) != 6:
        raise ValueError("Expected 6 positional numbers: h1 f1 h2 f2 h3 f3.")
    return positionals, Fs, formal_order, h4, f4


def main(argv):
    if not argv or any(tok in ("-h", "--help") for tok in argv):
        print(__doc__)
        return 0 if argv else 2
    try:
        parsed = _parse_cli(argv)
        if parsed is None:
            print(__doc__)
            return 0
        positionals, Fs, formal_order, h4, f4 = parsed
        h1, f1, h2, f2, h3, f3 = positionals
        res = gci(
            h1, f1, h2, f2, h3, f3,
            Fs=Fs, formal_order=formal_order, h4=h4, f4=f4,
        )
    except ValueError as e:
        print(f"error: {e}")
        return 2
    print(f"refinement ratios     = r21 {res['r21']:.3f}, r32 {res['r32']:.3f}")
    print(f"convergence ratio R   = {res['convergence_ratio_R']:.3f}  (0<R<R_crit={res['r_crit']:.3f} converging)")
    print(f"observed order p      = {res['observed_order_p']:.3f}"
          f"{'' if res['order_converged'] else '  (iteration NOT converged)'}")
    print(f"Richardson f_exact    = {res['richardson_f_exact']:.5g}")
    print(f"GCI_fine              = {res['gci_fine_pct']:.3f} %")
    print(f"GCI_coarse            = {res['gci_coarse_pct']:.3f} %")
    ar_note = (
        "(DEGENERATE: = |f1/f2| with 3-grid p; use --formal-order or --grid4)"
        if res["asymptotic_ratio_degenerate"]
        else "(want ~1.0)"
    )
    print(f"asymptotic ratio      = {res['asymptotic_ratio']:.4f}  {ar_note}")
    print(f"QoI change (fine pair)= {res['qoi_change_21_pct']:.3f} %")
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
    verdict = _verdict(res)
    status = _status_from_verdict(verdict)
    print(f"verdict               = {verdict}")
    return EXIT_CODES[status]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
