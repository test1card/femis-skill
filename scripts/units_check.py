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
      (many solvers silently flat-extrapolate outside [tab_min, tab_max]).

In MAPDL/PyMAPDL `/UNITS` is METADATA ONLY -- it does not convert anything; you stay
responsible for a coherent set. See SKILL.md "Consistent units".

Vendor-neutral; no project data. Run `python units_check.py` for a self-test.
"""
from __future__ import annotations

import math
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


def _finite_real(val: float, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
        raise ValueError(f"{name} must be a finite real number")
    return float(val)


def _exact_fraction(val: int | float | Decimal, name: str) -> Fraction:
    if isinstance(val, bool):
        raise ValueError(f"{name} must be a finite real number")
    if isinstance(val, int):
        return Fraction(val)
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError(f"{name} must be a finite real number")
        return Fraction(Decimal(str(val)))
    if isinstance(val, Decimal):
        if not val.is_finite():
            raise ValueError(f"{name} must be a finite real number")
        return Fraction(val)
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


def _vec3(vec: Sequence[float], name: str) -> tuple[float, float, float]:
    if isinstance(vec, (str, bytes)) or len(vec) != 3:
        raise ValueError(f"{name} must be a 3-component vector (x, y, z)")
    return (
        _finite_real(vec[0], f"{name}[0]"),
        _finite_real(vec[1], f"{name}[1]"),
        _finite_real(vec[2], f"{name}[2]"),
    )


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
    total_mass = _finite_real(total_mass, "total_mass")
    g = _finite_real(g, "g")
    measured_reaction = _finite_real(measured_reaction, "measured_reaction")
    tol = _finite_real(tol, "tol")
    if total_mass <= 0 or g <= 0 or tol <= 0:
        raise ValueError("total_mass, g, and tol must be positive")
    expected = total_mass * g
    rel = abs(measured_reaction - expected) / abs(expected)
    verdict = "OK" if rel <= tol else "FAIL"
    return (f"{verdict}: expected {expected:g}, got {measured_reaction:g} "
            f"(rel err {rel*100:.3f}%, tol {tol*100:.1f}%).")


def equilibrium_check(
    f_applied_xyz: Sequence[float],
    r_reaction_xyz: Sequence[float],
    load_scale: float | None = None,
    tol: float = 0.01,
) -> str:
    """3D static force-equilibrium check: |sum(F_applied) + sum(R_reaction)| / scale <= tol.

    Sign convention: applied forces F and support reactions R are in the same global
    frame, so static equilibrium requires F + R = 0.
    - When `load_scale` is None (net-load case), scale = |F| and a zero reaction under
      nonzero load is flagged as detached/unconstrained.
    - When `load_scale` is explicitly given (self-equilibrated loads such as internal
      pressure or thermal strain where |F| ~ 0), equilibrium is judged purely by
      |F + R| / load_scale <= tol with no discontinuity at R = 0.
    """
    f = _vec3(f_applied_xyz, "f_applied_xyz")
    r = _vec3(r_reaction_xyz, "r_reaction_xyz")
    tol = _finite_real(tol, "tol")
    if tol <= 0:
        raise ValueError("tol must be positive")

    f_norm = math.hypot(*f)
    r_norm = math.hypot(*r)
    res = (f[0] + r[0], f[1] + r[1], f[2] + r[2])
    if not all(math.isfinite(c) for c in res):
        raise ValueError("force + reaction sum overflowed float64")
    res_norm = math.hypot(*res)
    if not (math.isfinite(f_norm) and math.isfinite(r_norm) and math.isfinite(res_norm)):
        raise ValueError("vector norm overflowed float64")

    if load_scale is not None:
        scale = _finite_real(load_scale, "load_scale")
        if scale <= 0:
            raise ValueError("load_scale must be positive")
    elif f_norm == 0.0:
        if r_norm == 0.0:
            raise ValueError(
                "load_scale is required when both applied load and reaction are zero"
            )
        return (
            f"FAIL: nonzero reaction |R|={r_norm:g} under zero net applied load |F|=0 "
            "(pass explicit load_scale for self-equilibrated loads)."
        )
    else:
        scale = f_norm
        if r_norm == 0.0:
            return (
                f"FAIL: zero reaction |R|=0 under nonzero applied load |F|={f_norm:g} "
                "-- check supports, contact connectivity, or SPC reaction output."
            )

    rel = res_norm / scale
    if not math.isfinite(rel):
        raise ValueError("relative equilibrium residual overflowed float64")
    verdict = "OK" if rel <= tol else "FAIL"
    return (
        f"{verdict}: |F|={f_norm:g}, |R|={r_norm:g}, |F+R|={res_norm:g} "
        f"(rel err {rel*100:.3f}% vs scale {scale:g}, tol {tol*100:.1f}%)."
    )


def table_range_check(
    tab_min: int | float | Decimal,
    tab_max: int | float | Decimal,
    sim_min: int | float | Decimal,
    sim_max: int | float | Decimal,
    tol: int | float | Decimal = 0,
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
    if below == zero and above == zero:
        return (
            f"OK: simulated range [{sim_min:g}, {sim_max:g}] stays within "
            f"tabulated bounds [{tab_min:g}, {tab_max:g}] (tol={tol:g})."
        )
    parts = []
    if below > zero:
        parts.append(f"below min by {_fmt_gap(below)}")
    if above > zero:
        parts.append(f"above max by {_fmt_gap(above)}")
    detail = ", ".join(parts)
    return (
        f"FAIL: simulated range [{sim_min:g}, {sim_max:g}] exits tabulated bounds "
        f"[{tab_min:g}, {tab_max:g}] ({detail}) -- extend the property table to avoid "
        "silent flat extrapolation."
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

    # Assertions.
    assert check_density("mm-t-s", 7850.0).startswith("WARNING")
    assert check_density("SI-m", 7850.0).startswith("OK")
    assert gravity_mass_check(10.0, 9.81, 98.1).startswith("OK")
    assert equilibrium_check((0.0, 0.0, -98.1), (0.0, 0.0, 98.05)).startswith("OK")
    assert equilibrium_check((100.0, 0.0, 0.0), (0.0, 0.0, 0.0)).startswith("FAIL")
    assert table_range_check(4.0, 300.0, 4.1, 295.0).startswith("OK")
    assert table_range_check(20.0, 300.0, 4.1, 295.0).startswith("FAIL")
    print("\nOK: self-test passed.")


if __name__ == "__main__":
    _selftest()
