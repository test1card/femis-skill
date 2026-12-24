#!/usr/bin/env python3
"""Consistent-units, 1g mass, 3D force-equilibrium, and property-table checks for FE models.

FE solvers are unit-agnostic -- they trust whatever numbers you feed. The classic
silent corruptor is DENSITY entered in the wrong system: a static gravity run may
still pass (the g-error cancels) while every dynamic / modal / transient-thermal
result is wrong (frequencies scale as 1/sqrt(rho)).

This tool:
  (1) lists coherent unit systems with their reference values (steel),
  (2) flags a density that looks like the WRONG system,
  (3) runs the 1g mass check:  sum(rho*V)*g  == total reaction under 1g (within ~1%),
  (4) checks 3D static force balance: |sum(F_applied) + sum(R_reaction)| / scale <= tol,
  (5) checks that simulated field bounds stay inside tabulated material property bounds
      (many solvers silently flat-extrapolate outside [tab_min, tab_max]),
  (6) checks steady-state thermal bounds against the elliptic maximum principle when
      applicable (no unmodeled cooling sinks or prescribed boundary heat fluxes),
  (7) checks applied load resultant parity against an independent target (and across
      grids in a GCI series — catches missing pressure patches even when F + R = 0),
  (8) checks CAD-to-mesh geometry/mass parity (catches stale FEM reused after CAD edits).

In MAPDL/PyMAPDL `/UNITS` is METADATA ONLY -- it does not convert anything; you stay
responsible for a coherent set. See SKILL.md "Consistent units".

Vendor-neutral; no project data. Run `python units_check.py` for a self-test.
"""
from __future__ import annotations

import math
import numbers
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction


@dataclass(frozen=True)
class UnitSystem:
    name: str
    length: str
    force: str
    stress: str
    mass: str
    density_steel: float   # coherent density of structural steel in this system
    E_steel: float         # Young's modulus of steel in this system
    g: float               # standard gravity in this system


# Coherent (self-consistent) unit systems. Values are for structural steel,
# textbook orders of magnitude -- verify against your own material data.
SYSTEMS = {
    "SI-m":      UnitSystem("SI-m",      "m",  "N",   "Pa",  "kg",      7850.0,   2.00e11, 9.81),
    "mm-t-s":    UnitSystem("mm-t-s",    "mm", "N",   "MPa", "tonne",   7.85e-9,  2.00e5,  9810.0),
    "mm-kg-ms":  UnitSystem("mm-kg-ms",  "mm", "kN",  "GPa", "kg",      7.85e-6,  2.00e2,  9.81e-3),
    "cgs":       UnitSystem("cgs",       "cm", "dyn", "Ba",  "g",       7.85,     2.00e12, 981.0),
    "in-lbf-s":  UnitSystem("in-lbf-s",  "in", "lbf", "psi", "slinch",  7.34e-4,  2.90e7,  386.1),
}


def _is_bool_like(val: object) -> bool:
    return isinstance(val, bool) or type(val).__name__ == "bool_"


def _finite_real(val: object, name: str) -> float:
    if _is_bool_like(val):
        raise ValueError(f"{name} must be a finite real number")
    if isinstance(val, Decimal):
        if not val.is_finite():
            raise ValueError(f"{name} must be a finite real number")
        fv = float(val)
    elif isinstance(val, numbers.Real):
        fv = float(val)
    else:
        raise ValueError(f"{name} must be a finite real number")
    if not math.isfinite(fv):
        raise ValueError(f"{name} must be a finite real number")
    return fv


def _exact_fraction(val: object, name: str) -> Fraction:
    if _is_bool_like(val):
        raise ValueError(f"{name} must be a finite real number")
    if isinstance(val, numbers.Integral):
        return Fraction(int(val))
    if isinstance(val, Fraction):
        return val
    if isinstance(val, Decimal):
        if not val.is_finite():
            raise ValueError(f"{name} must be a finite real number")
        if not math.isfinite(float(val)):
            raise ValueError(f"{name} overflows float64")
        return Fraction(val)
    if isinstance(val, numbers.Real):
        fv = float(val)
        if not math.isfinite(fv):
            raise ValueError(f"{name} must be a finite real number")
        return Fraction(Decimal(str(fv)))
    raise ValueError(f"{name} must be a finite real number")


def _fmt_gap(val: Fraction) -> str:
    if val.denominator == 1:
        return str(val.numerator)
    try:
        fv = float(val)
        if fv != 0.0 and math.isfinite(fv):
            return f"{fv:g}"
    except OverflowError:
        pass
    return f"{val.numerator}/{val.denominator}"


def _vec3_exact(vec: Sequence[object], name: str) -> tuple[tuple[float, float, float], tuple[Fraction, Fraction, Fraction]]:
    if isinstance(vec, (str, bytes)) or len(vec) != 3:
        raise ValueError(f"{name} must be a 3-component vector (x, y, z)")
    flts = (
        _finite_real(vec[0], f"{name}[0]"),
        _finite_real(vec[1], f"{name}[1]"),
        _finite_real(vec[2], f"{name}[2]"),
    )
    fracs = (
        _exact_fraction(vec[0], f"{name}[0]"),
        _exact_fraction(vec[1], f"{name}[1]"),
        _exact_fraction(vec[2], f"{name}[2]"),
    )
    return flts, fracs


def nearest_system(density: float, rel_tol: float = 0.25):
    """Return (name, system) whose steel density best matches `density`
    within rel_tol (decades, log10), else (None, None)."""
    density = _finite_real(density, "density")
    if density <= 0:
        raise ValueError("density must be positive")
    best, best_err = None, float("inf")
    for name, s in SYSTEMS.items():
        err = abs(math.log10(density / s.density_steel))
        if err < best_err:
            best, best_err = name, err
    # rel_tol ~0.25 decade ~ factor 1.8 tolerance band
    return (best, SYSTEMS[best]) if best_err <= rel_tol else (None, None)


def check_density(declared_system: str, density: float) -> str:
    """Warn if `density` looks like it belongs to a different unit system than
    the one declared. Returns a human-readable verdict string."""
    density = _finite_real(density, "density")
    if density <= 0:
        raise ValueError("density must be positive")
    if declared_system not in SYSTEMS:
        raise ValueError(f"unknown system {declared_system!r}; choose from {list(SYSTEMS)}")
    s = SYSTEMS[declared_system]
    match_name, _ = nearest_system(density)
    if match_name == declared_system:
        return f"OK: density {density:g} is consistent with {declared_system} (steel ~ {s.density_steel:g})."
    if match_name is None:
        return (f"WARNING: density {density:g} matches NO known steel value; "
                f"{declared_system} expects ~ {s.density_steel:g}. Verify the material/units.")
    return (f"WARNING: density {density:g} looks like '{match_name}' units, but you declared "
            f"'{declared_system}' (which expects steel ~ {s.density_steel:g}). "
            f"This is the classic silent unit corruptor -- dynamics/thermal will be wrong.")


def gravity_mass_check(total_mass: float, g: float, measured_reaction: float,
                       tol: float = 0.01) -> str:
    """1g mass check: the total reaction under a 1g gravity load must equal
    total_mass * g within `tol` (default 1%). Catches unit/density errors that
    statics otherwise hides. total_mass = sum(rho*V) in coherent units."""
    m_f = _finite_real(total_mass, "total_mass")
    g_f = _finite_real(g, "g")
    r_f = _finite_real(measured_reaction, "measured_reaction")
    t_f = _finite_real(tol, "tol")
    if m_f <= 0 or g_f <= 0 or t_f <= 0:
        raise ValueError("total_mass, g, and tol must be positive")
    m_q = _exact_fraction(total_mass, "total_mass")
    g_q = _exact_fraction(g, "g")
    r_q = _exact_fraction(measured_reaction, "measured_reaction")
    t_q = _exact_fraction(tol, "tol")
    expected_q = m_q * g_q
    expected = m_f * g_f
    err_q = abs(r_q - expected_q)
    rel = float(err_q / expected_q)
    verdict = "OK" if err_q <= t_q * expected_q else "FAIL"
    return (f"{verdict}: expected {expected:g}, got {r_f:g} "
            f"(rel err {rel*100:.3f}%, tol {t_f*100:.1f}%).")


def equilibrium_check(
    f_applied_xyz: Sequence[object],
    r_reaction_xyz: Sequence[object],
    load_scale: object | None = None,
    tol: object = 0.01,
) -> str:
    """3D static force-equilibrium check: |sum(F_applied) + sum(R_reaction)| / scale <= tol.

    Sign convention: applied forces F and support reactions R are in the same global
    frame, so static equilibrium requires F + R = 0.
    - When `load_scale` is None (net-load case), scale = |F| and a zero reaction under
      nonzero load is flagged as detached/unconstrained.
    - When `load_scale` is explicitly given (self-equilibrated loads such as internal
      pressure or thermal strain where |F| ~ 0), equilibrium is judged purely by
      |F + R| / load_scale <= tol with no discontinuity at R = 0.
    Boundary comparison uses exact rational arithmetic so equivalent units (e.g. 1 N
    vs 1000 mN at 1% tolerance) produce identical verdicts.
    """
    f, f_q = _vec3_exact(f_applied_xyz, "f_applied_xyz")
    r, r_q = _vec3_exact(r_reaction_xyz, "r_reaction_xyz")
    tol_f = _finite_real(tol, "tol")
    tol_q = _exact_fraction(tol, "tol")
    if tol_q <= 0:
        raise ValueError("tol must be positive")

    f_norm = math.hypot(*f)
    r_norm = math.hypot(*r)
    res = (f[0] + r[0], f[1] + r[1], f[2] + r[2])
    if not all(math.isfinite(c) for c in res):
        raise ValueError("force + reaction sum overflowed float64")
    res_norm = math.hypot(*res)
    if not (math.isfinite(f_norm) and math.isfinite(r_norm) and math.isfinite(res_norm)):
        raise ValueError("vector norm overflowed float64")

    f_sq = f_q[0] ** 2 + f_q[1] ** 2 + f_q[2] ** 2
    r_sq = r_q[0] ** 2 + r_q[1] ** 2 + r_q[2] ** 2
    res_sq = (f_q[0] + r_q[0]) ** 2 + (f_q[1] + r_q[1]) ** 2 + (f_q[2] + r_q[2]) ** 2

    if load_scale is not None:
        scale_f = _finite_real(load_scale, "load_scale")
        scale_q = _exact_fraction(load_scale, "load_scale")
        if scale_q <= 0:
            raise ValueError("load_scale must be positive")
        scale_sq = scale_q * scale_q
    elif f_sq == 0:
        if r_sq == 0:
            raise ValueError(
                "load_scale is required when both applied load and reaction are zero"
            )
        return (
            f"FAIL: nonzero reaction |R|={r_norm:g} under zero net applied load |F|=0 "
            "(pass explicit load_scale for self-equilibrated loads)."
        )
    else:
        scale_f = f_norm
        scale_sq = f_sq
        if r_sq == 0:
            return (
                f"FAIL: zero reaction |R|=0 under nonzero applied load |F|={f_norm:g} "
                "-- check supports, contact connectivity, or SPC reaction output."
            )

    rel = res_norm / scale_f
    if not math.isfinite(rel):
        raise ValueError("relative equilibrium residual overflowed float64")
    verdict = "OK" if res_sq <= (tol_q * tol_q) * scale_sq else "FAIL"
    return (
        f"{verdict}: |F|={f_norm:g}, |R|={r_norm:g}, |F+R|={res_norm:g} "
        f"(rel err {rel*100:.3f}% vs scale {scale_f:g}, tol {tol_f*100:.1f}%)."
    )


def table_range_check(
    tab_min: numbers.Real | Decimal,
    tab_max: numbers.Real | Decimal,
    sim_min: numbers.Real | Decimal,
    sim_max: numbers.Real | Decimal,
    tol: numbers.Real | Decimal = 0,
) -> str:
    """Verify simulated field bounds [sim_min, sim_max] stay inside tabulated property
    bounds [tab_min, tab_max]. Many FE solvers silently clamp (flat-extrapolate)
    properties such as k(T), cp(T), E(T), or stress-strain curves beyond table ends."""
    d_tab_min = _exact_fraction(tab_min, "tab_min")
    d_tab_max = _exact_fraction(tab_max, "tab_max")
    d_sim_min = _exact_fraction(sim_min, "sim_min")
    d_sim_max = _exact_fraction(sim_max, "sim_max")
    d_tol = _exact_fraction(tol, "tol")
    if d_tab_min > d_tab_max:
        raise ValueError("tab_min must be <= tab_max")
    if d_sim_min > d_sim_max:
        raise ValueError("sim_min must be <= sim_max")
    if d_tol < 0:
        raise ValueError("tol must be non-negative")

    zero = Fraction(0)
    below = (d_tab_min - d_sim_min) if d_sim_min < d_tab_min - d_tol else zero
    above = (d_sim_max - d_tab_max) if d_sim_max > d_tab_max + d_tol else zero
    s_t0, s_t1 = _fmt_gap(d_tab_min), _fmt_gap(d_tab_max)
    s_s0, s_s1 = _fmt_gap(d_sim_min), _fmt_gap(d_sim_max)
    s_tol = _fmt_gap(d_tol)
    if below == zero and above == zero:
        return (
            f"OK: simulated range [{s_s0}, {s_s1}] stays within "
            f"tabulated bounds [{s_t0}, {s_t1}] (tol={s_tol})."
        )
    parts = []
    if below > zero:
        parts.append(f"below min by {_fmt_gap(below)}")
    if above > zero:
        parts.append(f"above max by {_fmt_gap(above)}")
    detail = ", ".join(parts)
    return (
        f"FAIL: simulated range [{s_s0}, {s_s1}] exits tabulated bounds "
        f"[{s_t0}, {s_t1}] ({detail}) -- extend the property table to avoid "
        "silent flat extrapolation."
    )


def thermal_bounds_check(
    t_sink_min: numbers.Real | Decimal,
    sim_min: numbers.Real | Decimal,
    sim_max: numbers.Real | Decimal,
    t_source_max: numbers.Real | Decimal | None = None,
    tol: numbers.Real | Decimal = 0,
) -> str:
    """Steady-state thermal maximum-principle check.

    Preconditions (verify before interpreting a FAIL as a numerical defect):
    - `t_sink_min` must be the minimum across ALL boundary/ambient temperatures
      (Dirichlet faces, convective bulk T_inf, and radiation ambient/space T_amb).
      The lower bound `sim_min >= t_sink_min - tol` applies only when there are no
      internal cooling sinks (q''' < 0, e.g. Peltier/endothermic) and no prescribed
      outward Neumann heat-extraction fluxes (q''_out < 0).
    - When `t_source_max` is supplied, the upper bound `sim_max <= t_source_max + tol`
      applies ONLY to pure boundary-temperature-driven heat transfer with NEITHER
      internal volumetric generation (q''' > 0) NOR prescribed inward boundary heat
      fluxes (q''_in > 0, e.g. heaters or absorbed solar flux).
    - On quadratic elements (TET10/SOLID291/DC3D10) across steep gradients, small
      shape-function overshoots (~1e-2 to 5e-2 K) can occur near Dirichlet walls;
      supply a justified small `tol` rather than rejecting benign roundoff.

    Unit-agnostic (K or degC) with exact rational boundary comparisons.
    """
    d_sink = _exact_fraction(t_sink_min, "t_sink_min")
    d_smin = _exact_fraction(sim_min, "sim_min")
    d_smax = _exact_fraction(sim_max, "sim_max")
    d_tol = _exact_fraction(tol, "tol")
    if d_smin > d_smax:
        raise ValueError("sim_min must be <= sim_max")
    if d_tol < 0:
        raise ValueError("tol must be non-negative")
    d_src: Fraction | None = None
    if t_source_max is not None:
        d_src = _exact_fraction(t_source_max, "t_source_max")
        if d_sink > d_src:
            raise ValueError("t_sink_min must be <= t_source_max")

    zero = Fraction(0)
    below = (d_sink - d_smin) if d_smin < d_sink - d_tol else zero
    above = (d_smax - d_src) if (d_src is not None and d_smax > d_src + d_tol) else zero
    s_s0, s_s1 = _fmt_gap(d_smin), _fmt_gap(d_smax)
    s_sink = _fmt_gap(d_sink)
    s_tol = _fmt_gap(d_tol)
    if below == zero and above == zero:
        if d_src is not None:
            return (
                f"OK: simulated temperatures [{s_s0}, {s_s1}] satisfy boundary "
                f"bounds [{s_sink}, {_fmt_gap(d_src)}] (tol={s_tol})."
            )
        return (
            f"OK: simulated temperatures [{s_s0}, {s_s1}] stay at or above "
            f"minimum boundary temperature {s_sink} (tol={s_tol})."
        )
    parts = []
    if below > zero:
        parts.append(f"below min boundary {s_sink} by {_fmt_gap(below)}")
    if above > zero and d_src is not None:
        parts.append(f"above max boundary {_fmt_gap(d_src)} by {_fmt_gap(above)}")
    detail = ", ".join(parts)
    return (
        f"FAIL: simulated temperatures [{s_s0}, {s_s1}] violate steady thermal bounds "
        f"({detail}) -- check ambient/sink temperatures, Neumann flux signs, "
        "temperature offset (TOFFST/TABS), decoupled radiation surfaces, or mesh overshoot."
    )


def load_parity_check(
    expected_resultant: numbers.Real | Decimal,
    applied_loads: numbers.Real | Decimal | Sequence[numbers.Real | Decimal],
    tol: numbers.Real | Decimal = 0.01,
) -> str:
    """Verify solver-echoed applied load resultant(s) match an independent target
    and stay invariant across grids in a mesh-refinement series.

    Catches missing pressure patches (e.g. flange annulus outside seal diameter)
    that still satisfy global F + R = 0, and catches mesh-dependent load face
    filtering (e.g. excluding faces touching SPC nodes) that shifts total load
    between coarse and fine meshes.
    """
    exp_q = _exact_fraction(expected_resultant, "expected_resultant")
    tol_q = _exact_fraction(tol, "tol")
    if exp_q == 0:
        raise ValueError("expected_resultant must be nonzero")
    if tol_q <= 0:
        raise ValueError("tol must be positive")
    if isinstance(applied_loads, (str, bytes)):
        raise ValueError("applied_loads must be a finite real number or non-empty sequence")
    if isinstance(applied_loads, Sequence):
        if len(applied_loads) == 0:
            raise ValueError("applied_loads sequence must not be empty")
        vals_q = [_exact_fraction(v, f"applied_loads[{i}]") for i, v in enumerate(applied_loads)]
    else:
        vals_q = [_exact_fraction(applied_loads, "applied_loads")]

    abs_exp = abs(exp_q)
    max_err_q = max(abs(v - exp_q) for v in vals_q)
    span_q = max(vals_q) - min(vals_q)
    try:
        rel_err = float(max_err_q / abs_exp)
        rel_span = float(span_q / abs_exp)
        tol_f = float(tol_q)
    except OverflowError as exc:
        raise ValueError("load_parity_check ratio overflowed float64") from exc
    if not (math.isfinite(rel_err) and math.isfinite(rel_span) and math.isfinite(tol_f)):
        raise ValueError("load_parity_check ratio overflowed float64")
    ok_target = max_err_q <= tol_q * abs_exp
    ok_span = span_q <= tol_q * abs_exp
    verdict = "OK" if (ok_target and ok_span) else "FAIL"
    n = len(vals_q)
    if n == 1:
        return (
            f"{verdict}: applied load {_fmt_gap(vals_q[0])} vs expected {_fmt_gap(exp_q)} "
            f"(rel err {rel_err*100:.3f}%, tol {tol_f*100:.1f}%)."
        )
    return (
        f"{verdict}: {n}-grid applied loads vs expected {_fmt_gap(exp_q)} "
        f"(max rel err {rel_err*100:.3f}%, grid-to-grid span {rel_span*100:.3f}%, "
        f"tol {tol_f*100:.1f}%)."
    )


def model_parity_check(
    cad_ref: numbers.Real | Decimal,
    mesh_val: numbers.Real | Decimal,
    tol: numbers.Real | Decimal = 0.02,
    expected_sha256: str | None = None,
    actual_sha256: str | None = None,
) -> str:
    """Verify meshed FE model matches the current idealized CAD revision by mass/volume
    and (optionally) geometry SHA-256 digest.

    Catches stale FEM results silently reused after a CAD thickness/feature edit and
    prevents rationalizing stale mass discrepancies as conservative margin.
    """
    cad_q = _exact_fraction(cad_ref, "cad_ref")
    mesh_q = _exact_fraction(mesh_val, "mesh_val")
    tol_q = _exact_fraction(tol, "tol")
    if cad_q <= 0 or mesh_q <= 0 or tol_q <= 0:
        raise ValueError("cad_ref, mesh_val, and tol must be positive")
    if (expected_sha256 is None) != (actual_sha256 is None):
        raise ValueError("provide both expected_sha256 and actual_sha256, or neither")
    if expected_sha256 is not None and actual_sha256 is not None:
        if not isinstance(expected_sha256, str) or not isinstance(actual_sha256, str):
            raise ValueError("SHA-256 digests must be strings")
        e_hex = expected_sha256.strip().lower()
        a_hex = actual_sha256.strip().lower()
        if not (re.fullmatch(r"[0-9a-f]{64}", e_hex) and re.fullmatch(r"[0-9a-f]{64}", a_hex)):
            raise ValueError("SHA-256 digests must be 64-character hexadecimal strings")
        if e_hex != a_hex:
            return (
                f"FAIL: geometry SHA-256 mismatch (expected {e_hex[:12]}..., "
                f"got {a_hex[:12]}...) -- stale mesh/results from a different CAD revision."
            )
    err_q = abs(mesh_q - cad_q)
    try:
        rel = float(err_q / cad_q)
        tol_f = float(tol_q)
    except OverflowError as exc:
        raise ValueError("model_parity_check ratio overflowed float64") from exc
    if not (math.isfinite(rel) and math.isfinite(tol_f)):
        raise ValueError("model_parity_check ratio overflowed float64")
    verdict = "OK" if err_q <= tol_q * cad_q else "FAIL"
    return (
        f"{verdict}: mesh mass/volume {_fmt_gap(mesh_q)} vs idealized CAD {_fmt_gap(cad_q)} "
        f"(rel diff {rel*100:.3f}%, tol {tol_f*100:.1f}%)."
    )


def _selftest() -> None:
    print("Coherent unit systems (steel):")
    print(f"{'system':>10} {'len':>4} {'force':>5} {'stress':>6} {'mass':>8} "
          f"{'rho_steel':>10} {'g':>9}")
    for s in SYSTEMS.values():
        print(f"{s.name:>10} {s.length:>4} {s.force:>5} {s.stress:>6} {s.mass:>8} "
              f"{s.density_steel:>10g} {s.g:>9g}")
    print()
    # Correct: SI density in an SI model.
    print(check_density("SI-m", 7850.0))
    # The classic trap: SI density left in a mm-t-s model.
    print(check_density("mm-t-s", 7850.0))
    # Correct mm-t-s density.
    print(check_density("mm-t-s", 7.85e-9))
    print()
    # 1g mass check: 10 kg in SI -> 98.1 N reaction.
    print(gravity_mass_check(total_mass=10.0, g=9.81, measured_reaction=98.1))
    print(gravity_mass_check(total_mass=10.0, g=9.81, measured_reaction=110.0))
    print()
    # 3D static equilibrium check.
    print(equilibrium_check((0.0, 0.0, -98.1), (0.0, 0.0, 98.05)))
    print(equilibrium_check((100.0, 0.0, 0.0), (0.0, 0.0, 0.0)))
    # Tabulated material property range check.
    print(table_range_check(4.0, 300.0, 4.1, 295.0))
    print(table_range_check(20.0, 300.0, 4.1, 295.0))
    # Steady-state thermal maximum-principle check.
    print(thermal_bounds_check(25.0, 25.0, 48.4))
    print(thermal_bounds_check(25.0, 22.9, 48.4))
    # Applied load resultant parity & mesh-series invariance.
    print(load_parity_check(4860.0, [4855.0, 4858.0, 4861.0]))
    print(load_parity_check(4860.0, 3711.0))
    # CAD-to-mesh revision & mass parity.
    print(model_parity_check(6.395, 6.403))
    print(model_parity_check(6.395, 5.984))

    # Assertions.
    assert check_density("mm-t-s", 7850.0).startswith("WARNING")
    assert check_density("SI-m", 7850.0).startswith("OK")
    assert gravity_mass_check(10.0, 9.81, 98.1).startswith("OK")
    assert equilibrium_check((0.0, 0.0, -98.1), (0.0, 0.0, 98.05)).startswith("OK")
    assert equilibrium_check((100.0, 0.0, 0.0), (0.0, 0.0, 0.0)).startswith("FAIL")
    assert table_range_check(4.0, 300.0, 4.1, 295.0).startswith("OK")
    assert table_range_check(20.0, 300.0, 4.1, 295.0).startswith("FAIL")
    assert thermal_bounds_check(25.0, 25.0, 48.4).startswith("OK")
    assert thermal_bounds_check(25.0, 22.9, 48.4).startswith("FAIL")
    assert load_parity_check(4860.0, [4855.0, 4858.0, 4861.0]).startswith("OK")
    assert load_parity_check(4860.0, 3711.0).startswith("FAIL")
    assert model_parity_check(6.395, 6.403).startswith("OK")
    assert model_parity_check(6.395, 5.984).startswith("FAIL")
    print("\nOK: self-test passed.")


if __name__ == "__main__":
    _selftest()
