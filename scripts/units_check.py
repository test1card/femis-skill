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
  (8) checks CAD-to-mesh geometry/mass parity (catches stale FEM reused after CAD edits),
  (9) checks grid-to-grid load drift against GCI discretization uncertainty and allowable
      margin (catches load drift mimicking fake convergence), and builds `triad_envelope.v1`.

In MAPDL/PyMAPDL `/UNITS` is METADATA ONLY -- it does not convert anything; you stay
responsible for a coherent set. See SKILL.md "Consistent units".

Vendor-neutral; no project data. Run `python units_check.py` for a self-test.
"""
from __future__ import annotations

import hashlib
import json
import math
import numbers
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

TOOL_NAME = "femis"
TOOL_VERSION = "1.6.0"
TRIAD_ENVELOPE_SCHEMA = "triad_envelope.v1"
QUANTITY_CATALOG_SCHEMA = "triad.quantity_catalog.v1.2"
_QUANTITY_CATALOG_PATH = Path(__file__).resolve().parent / "quantity_catalog.json"

CANONICAL_CHECK_TYPES = (
    "solver_evidence",
    "gci_convergence",
    "units_parity",
    "working_clearance_fem",
)

CANONICAL_PROVENANCE = (
    "measured_cad",
    "extracted_drawing",
    "catalog_datasheet",
    "computed_solver",
    "confirmed_engineer",
    "agent_assumption",
)

CANONICAL_UNIT_SYSTEMS = ("SI-m", "mm-t-s", "mm-kg-ms")

CANONICAL_ENVELOPE_STATUSES = (
    "PASS",
    "FAIL",
    "WARN",
    "INCONCLUSIVE",
    "DIAGNOSTIC",
    "QUALIFIED",
    "USAGE_ERROR",
)

_QUANTITY_CATALOG_CACHE: dict[str, Any] | None = None


def load_quantity_catalog() -> dict[str, Any]:
    """Load the shared byte-identical `triad.quantity_catalog.v1.2` JSON from `scripts/quantity_catalog.json`."""
    global _QUANTITY_CATALOG_CACHE
    if _QUANTITY_CATALOG_CACHE is None:
        raw = json.loads(_QUANTITY_CATALOG_PATH.read_text(encoding="utf-8"))
        if raw.get("schema") != QUANTITY_CATALOG_SCHEMA:
            raise ValueError(
                f"Unexpected quantity catalog schema {raw.get('schema')!r}; expected {QUANTITY_CATALOG_SCHEMA!r}"
            )
        _QUANTITY_CATALOG_CACHE = raw
    return _QUANTITY_CATALOG_CACHE


def _build_catalog_indexes() -> tuple[
    tuple[str, ...],
    dict[str, str],
    dict[str, tuple[str, ...]],
    dict[str, tuple[Fraction, Fraction]],
    list[tuple[str, str]],
]:
    cat = load_quantity_catalog()
    dims = cat["dimensions"]
    all_units: list[str] = []
    u_to_dim: dict[str, str] = {}
    dim_to_units: dict[str, tuple[str, ...]] = {}
    u_to_affine: dict[str, tuple[Fraction, Fraction]] = {}
    for dim_name, dim_spec in dims.items():
        units_map = dim_spec["units"]
        dim_units: list[str] = []
        for u_name, u_spec in units_map.items():
            all_units.append(u_name)
            dim_units.append(u_name)
            u_to_dim[u_name] = dim_name
            scale_q = Fraction(Decimal(str(u_spec["scale_to_base"])))
            offset_q = Fraction(Decimal(str(u_spec.get("offset_to_base", "0"))))
            u_to_affine[u_name] = (scale_q, offset_q)
        dim_to_units[dim_name] = tuple(dim_units)
    suffixes = sorted(
        ((str(suf), str(dim)) for suf, dim in cat.get("metric_suffix_dimensions", {}).items()),
        key=lambda item: len(item[0]),
        reverse=True,
    )
    return tuple(all_units), u_to_dim, dim_to_units, u_to_affine, suffixes


(
    CANONICAL_PHYSICAL_UNITS,
    _UNIT_TO_DIMENSION,
    _DIMENSION_TO_UNITS,
    _UNIT_TO_AFFINE,
    _SUFFIX_TO_DIMENSION,
) = _build_catalog_indexes()


def unit_dimension(unit: str) -> str | None:
    """Return canonical catalog dimension for `unit`, or None if unregistered."""
    if not isinstance(unit, str):
        return None
    return _UNIT_TO_DIMENSION.get(unit)


def units_for_dimension(dimension: str) -> tuple[str, ...]:
    """Return all canonical catalog units registered for `dimension`."""
    if dimension not in _DIMENSION_TO_UNITS:
        raise ValueError(f"Unknown catalog dimension {dimension!r}")
    return _DIMENSION_TO_UNITS[dimension]


def infer_metric_dimension(metric: str) -> tuple[str | None, str | None]:
    """Infer `(dimension, conflict_reason)` from a metric identifier using `quantity_catalog.v1.2`.

    Checks exact-case suffix first, then case-insensitive suffix, plus explicit physical
    keyword families. Returns `(None, reason)` if contradictory cues conflict.
    """
    if not isinstance(metric, str) or not metric.strip():
        return None, "metric must be a non-empty string"
    m_raw = metric.strip()
    m_low = m_raw.lower()

    # 1. Suffix match from catalog (longest suffix wins; exact case first, then case-insensitive).
    suf_dim: str | None = None
    for suf, dim in _SUFFIX_TO_DIMENSION:
        if m_raw.endswith(suf) and len(m_raw) > len(suf):
            suf_dim = dim
            break
    if suf_dim is None:
        for suf, dim in _SUFFIX_TO_DIMENSION:
            if m_low.endswith(suf.lower()) and len(m_low) > len(suf):
                suf_dim = dim
                break

    # 2. Keyword/family cues (strictly separating area vs length, energy vs power,
    #    temperature_delta vs temperature_abs, thermal_contact_resistance vs thermal_resistance vs resistance).
    tokens = [t for t in re.split(r"[^a-z0-9]+", m_low) if t]
    tok_set = set(tokens)
    kw_dims: list[str] = []

    if ("thermal" in tok_set and "contact" in tok_set and "resistance" in tok_set) or ("tcr" in tok_set):
        kw_dims.append("thermal_contact_resistance")
    elif "thermal" in tok_set and "resistance" in tok_set:
        kw_dims.append("thermal_resistance")
    elif "resistance" in tok_set or "ohm" in tok_set:
        kw_dims.append("resistance")

    if (
        ("delta" in tok_set and bool(tok_set & {"t", "temp", "temperature"}))
        or "deltak" in tok_set
        or "deltac" in tok_set
        or "temp_rise" in m_low
        or "temperature_rise" in m_low
        or "temp_drop" in m_low
        or "temperature_drop" in m_low
    ):
        kw_dims.append("temperature_delta")
    elif tok_set & {"temp", "temperature"}:
        kw_dims.append("temperature_abs")

    if "area" in tok_set:
        kw_dims.append("area")
    elif tok_set & {"volume", "vol"}:
        kw_dims.append("volume")
    elif tok_set & {"disp", "displacement", "clearance", "gap", "deflection", "length", "thickness", "radius", "diameter"}:
        kw_dims.append("length")

    if tok_set & {"energy", "enthalpy", "joule"}:
        kw_dims.append("energy")
    elif tok_set & {"heat", "power"}:
        kw_dims.append("power")

    if tok_set & {"reaction", "force", "load"}:
        kw_dims.append("force")
    if "mass" in tok_set:
        kw_dims.append("mass")
    if tok_set & {"freq", "frequency", "hz", "mhz", "khz"}:
        kw_dims.append("frequency")
    if "buckling" in tok_set:
        kw_dims.append("dimensionless")
    if tok_set & {"stress", "mises", "pressure"}:
        kw_dims.append("pressure_stress")
    if tok_set & {"voltage", "volt"}:
        kw_dims.append("voltage")
    if tok_set & {"current", "ampere"}:
        kw_dims.append("current")
    if tok_set & {"time", "duration"}:
        kw_dims.append("time")

    kw_unique = list(dict.fromkeys(kw_dims))
    if len(kw_unique) > 1:
        # Allow an unambiguous catalog suffix to disambiguate compound names (e.g. "load_time_s" -> time)
        # ONLY if the suffix matches one of the keyword cues; otherwise fail closed as ambiguous.
        if suf_dim is not None and suf_dim in kw_unique:
            return suf_dim, None
        return None, f"ambiguous physical dimensions {kw_unique} for metric {metric!r}"

    kw_dim = kw_unique[0] if kw_unique else None
    if suf_dim is not None and kw_dim is not None and suf_dim != kw_dim:
        return None, (
            f"conflicting dimension cues in metric {metric!r}: "
            f"keyword implies {kw_dim!r} but suffix implies {suf_dim!r}"
        )
    return (suf_dim if suf_dim is not None else kw_dim), None


def check_metric_unit(metric: str, unit: str, *, require_known_metric: bool = False) -> tuple[str, str]:
    """Validate `(metric, unit)` against `triad.quantity_catalog.v1.2` (fail-closed on mismatch).

    Returns `(dimension, unit)`. Raises `ValueError` if `unit` is unregistered, if `metric`
    has conflicting cues, if `metric` implies a different dimension than `unit`, or (when
    `require_known_metric=True`) if `metric` has no recognizable physical dimension.
    """
    if not isinstance(metric, str) or not metric.strip():
        raise ValueError("metric must be a non-empty string")
    if not isinstance(unit, str) or unit not in _UNIT_TO_DIMENSION:
        raise ValueError(f"Unregistered unit {unit!r} (not in {QUANTITY_CATALOG_SCHEMA})")
    u_dim = _UNIT_TO_DIMENSION[unit]
    m_dim, conflict = infer_metric_dimension(metric)
    if conflict is not None:
        raise ValueError(conflict)
    if m_dim is None:
        if require_known_metric:
            raise ValueError(
                f"Unrecognized physical dimension for metric {metric!r} (unit={unit!r}); "
                "cannot qualify without a registered dimension"
            )
        return u_dim, unit
    if m_dim != u_dim:
        raise ValueError(
            f"Incompatible (metric, unit) pair ({metric!r}, {unit!r}): "
            f"metric implies dimension {m_dim!r} ({_DIMENSION_TO_UNITS[m_dim]}), "
            f"but unit {unit!r} belongs to dimension {u_dim!r}"
        )
    return u_dim, unit


def convert_catalog_unit(value: object, from_unit: str, to_unit: str) -> Fraction:
    """Exact rational conversion between two units of the SAME `quantity_catalog.v1.2` dimension."""
    if from_unit not in _UNIT_TO_DIMENSION:
        raise ValueError(f"Unregistered source unit {from_unit!r}")
    if to_unit not in _UNIT_TO_DIMENSION:
        raise ValueError(f"Unregistered target unit {to_unit!r}")
    d_from = _UNIT_TO_DIMENSION[from_unit]
    d_to = _UNIT_TO_DIMENSION[to_unit]
    if d_from != d_to:
        raise ValueError(
            f"Cannot convert across incompatible dimensions: {from_unit!r} ({d_from}) -> {to_unit!r} ({d_to})"
        )
    val_q = _exact_fraction(value, "value")
    if from_unit == to_unit:
        return val_q
    s_from, o_from = _UNIT_TO_AFFINE[from_unit]
    s_to, o_to = _UNIT_TO_AFFINE[to_unit]
    base_q = val_q * s_from + o_from
    return (base_q - o_to) / s_to

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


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


def validate_sha256(value: str | None, name: str, *, allow_none: bool = False) -> str | None:
    """Validate and normalize a 64-character lowercase hexadecimal SHA-256 digest."""
    if value is None:
        if allow_none:
            return None
        raise ValueError(f"{name} must be a 64-character hexadecimal SHA-256 string")
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    norm = value.strip().lower()
    if not _SHA256_RE.fullmatch(norm):
        raise ValueError(f"{name} must be a 64-character hexadecimal SHA-256 string")
    return norm


def _dedup_str_list(items: Sequence[str], name: str) -> list[str]:
    if isinstance(items, (str, bytes)):
        raise ValueError(f"{name} must be a sequence of strings, not a single string")
    out: list[str] = []
    seen: set[str] = set()
    for i, item in enumerate(items):
        if not isinstance(item, str):
            raise ValueError(f"{name}[{i}] must be a string")
        tok = item.strip()
        if not tok:
            raise ValueError(f"{name}[{i}] must be non-empty")
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
    return out


def canonical_input_sha256(payload: object) -> str:
    """Compute a deterministic SHA-256 digest over a JSON-serializable input payload."""
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def build_triad_envelope(
    *,
    check_type: str,
    status: str,
    input_sha256: str,
    checked_items: Sequence[str],
    skipped_checks: Sequence[str] = (),
    open_limitations: Sequence[str] = (),
    cad_sha256: str | None = None,
    revision: str | None = None,
    modes_checked: Sequence[str] = (),
) -> dict[str, Any]:
    """Build a contract-validated `triad_envelope.v1` object for FEMis tool reports."""
    if check_type not in CANONICAL_CHECK_TYPES:
        raise ValueError(
            f"invalid check_type {check_type!r}; expected one of {CANONICAL_CHECK_TYPES}"
        )
    if status not in CANONICAL_ENVELOPE_STATUSES:
        raise ValueError(
            f"invalid envelope status {status!r}; expected one of {CANONICAL_ENVELOPE_STATUSES}"
        )
    in_hex = validate_sha256(input_sha256, "input_sha256", allow_none=False)
    cad_hex = validate_sha256(cad_sha256, "cad_sha256", allow_none=True)
    if revision is not None:
        if not isinstance(revision, str):
            raise ValueError("revision must be a string or None")
        rev: str | None = revision.strip() or None
    else:
        rev = None
    return {
        "schema": TRIAD_ENVELOPE_SCHEMA,
        "tool": TOOL_NAME,
        "tool_version": TOOL_VERSION,
        "check_type": check_type,
        "revision": rev,
        "cad_sha256": cad_hex,
        "input_sha256": in_hex,
        "modes_checked": _dedup_str_list(modes_checked, "modes_checked"),
        "checked_items": _dedup_str_list(checked_items, "checked_items"),
        "skipped_checks": _dedup_str_list(skipped_checks, "skipped_checks"),
        "open_limitations": _dedup_str_list(open_limitations, "open_limitations"),
        "status": status,
    }


def load_drift_vs_gci_check(
    load_drift_rel: numbers.Real | Decimal,
    gci_fine_pct: numbers.Real | Decimal,
    *,
    qoi_change_21_pct: numbers.Real | Decimal | None = None,
    load_sensitivity: numbers.Real | Decimal = 1,
    contamination_ratio: numbers.Real | Decimal = Decimal("0.2"),
    qoi_value: numbers.Real | Decimal | None = None,
    limit: numbers.Real | Decimal | None = None,
    op: str = "<=",
    gci_fine_abs: numbers.Real | Decimal | None = None,
    u_load_abs: numbers.Real | Decimal | None = None,
    u_other_abs: numbers.Real | Decimal = 0,
    mode: str | None = None,
    revision: str | None = None,
    cad_sha256: str | None = None,
) -> dict[str, Any]:
    """Compare grid-to-grid applied-load drift against GCI / grid change and allowable margin.

    Catches boundary-condition / load-patch drift that mimics ideal mesh convergence
    and checks whether `qoi_value +/- (u_gci + u_load + u_other)` violates an acceptance
    limit. Uses exact `Fraction` arithmetic for all threshold and margin comparisons.
    Never promotes a calculation to `QUALIFIED` on its own; any failure explicitly sets
    `status="FAIL"`, `claim_status="DIAGNOSTIC"`, and `blocks_qualification=True`.
    """
    drift_q = _exact_fraction(load_drift_rel, "load_drift_rel")
    gci_pct_q = _exact_fraction(gci_fine_pct, "gci_fine_pct")
    sens_q = _exact_fraction(load_sensitivity, "load_sensitivity")
    contam_q = _exact_fraction(contamination_ratio, "contamination_ratio")
    other_q = _exact_fraction(u_other_abs, "u_other_abs")

    if drift_q < 0:
        raise ValueError("load_drift_rel must be non-negative")
    if gci_pct_q <= 0:
        raise ValueError("gci_fine_pct must be positive")
    if sens_q <= 0:
        raise ValueError("load_sensitivity must be positive")
    if contam_q <= 0 or contam_q > 1:
        raise ValueError("contamination_ratio must be in (0, 1]")
    if other_q < 0:
        raise ValueError("u_other_abs must be non-negative")

    qoi_chg_q: Fraction | None = None
    if qoi_change_21_pct is not None:
        qoi_chg_q = _exact_fraction(qoi_change_21_pct, "qoi_change_21_pct")
        if qoi_chg_q <= 0:
            raise ValueError("qoi_change_21_pct must be positive")

    # Validate optional absolute uncertainty overrides eagerly before any branching.
    gci_abs_override_q: Fraction | None = None
    if gci_fine_abs is not None:
        gci_abs_override_q = _exact_fraction(gci_fine_abs, "gci_fine_abs")
        if gci_abs_override_q <= 0:
            raise ValueError("gci_fine_abs must be positive")
    u_load_override_q: Fraction | None = None
    if u_load_abs is not None:
        u_load_override_q = _exact_fraction(u_load_abs, "u_load_abs")
        if u_load_override_q < 0:
            raise ValueError("u_load_abs must be non-negative")

    if (qoi_value is None) != (limit is None):
        raise ValueError("provide both qoi_value and limit to check allowable margin, or neither")
    if op not in ("<=", ">="):
        raise ValueError(f"op must be '<=' or '>='; got {op!r}")
    if mode is not None:
        if not isinstance(mode, str) or not mode.strip():
            raise ValueError("mode must be a non-empty string or None")
        mode = mode.strip()
    if revision is not None:
        if not isinstance(revision, str) or not revision.strip():
            raise ValueError("revision must be a non-empty string or None")
        revision = revision.strip()

    raw_load_drift_pct_q = drift_q * Fraction(100)
    qoi_load_drift_pct_q = raw_load_drift_pct_q * sens_q
    # Guard both sensitivity-adjusted drift AND raw load drift (load_sensitivity < 1 cannot mask raw drift).
    eff_load_drift_pct_q = max(raw_load_drift_pct_q, qoi_load_drift_pct_q)
    drift_to_gci_q = eff_load_drift_pct_q / gci_pct_q
    drift_to_chg_q = (eff_load_drift_pct_q / qoi_chg_q) if qoi_chg_q is not None else None

    try:
        drift_f = float(drift_q)
        sens_f = float(sens_q)
        raw_drift_pct_f = float(raw_load_drift_pct_q)
        qoi_drift_pct_f = float(qoi_load_drift_pct_q)
        eff_drift_pct_f = float(eff_load_drift_pct_q)
        gci_pct_f = float(gci_pct_q)
        qoi_chg_f = float(qoi_chg_q) if qoi_chg_q is not None else None
        r_gci_f = float(drift_to_gci_q)
        r_chg_f = float(drift_to_chg_q) if drift_to_chg_q is not None else None
        contam_f = float(contam_q)
        other_f = float(other_q)
    except OverflowError as exc:
        raise ValueError("load_drift_vs_gci_check ratio overflowed float64") from exc
    if not all(
        math.isfinite(x)
        for x in (
            drift_f, sens_f, raw_drift_pct_f, qoi_drift_pct_f, eff_drift_pct_f,
            gci_pct_f, r_gci_f, contam_f, other_f,
        )
    ):
        raise ValueError("load_drift_vs_gci_check value overflowed float64")
    if (qoi_chg_f is not None and not math.isfinite(qoi_chg_f)) or (
        r_chg_f is not None and not math.isfinite(r_chg_f)
    ):
        raise ValueError("load_drift_vs_gci_check value overflowed float64")

    reasons: list[str] = []
    drift_contam_gci = eff_load_drift_pct_q >= contam_q * gci_pct_q
    drift_contam_chg = (
        qoi_chg_q is not None and eff_load_drift_pct_q >= contam_q * qoi_chg_q
    )
    if drift_contam_gci:
        reasons.append(
            f"effective load drift ({eff_drift_pct_f:.4g}%; raw {raw_drift_pct_f:.4g}%, "
            f"sensitivity-scaled {qoi_drift_pct_f:.4g}%) is >= "
            f"{contam_f * 100:.3g}% of GCI_fine ({gci_pct_f:.4g}%) -- "
            "possible fake convergence or unbudgeted load error"
        )
    if drift_contam_chg and qoi_chg_f is not None:
        reasons.append(
            f"effective load drift ({eff_drift_pct_f:.4g}%; raw {raw_drift_pct_f:.4g}%, "
            f"sensitivity-scaled {qoi_drift_pct_f:.4g}%) is >= "
            f"{contam_f * 100:.3g}% of fine-pair QoI change ({qoi_chg_f:.4g}%) -- "
            "grid convergence signal is contaminated by load drift"
        )
    drift_contaminated = drift_contam_gci or drift_contam_chg

    margin_checked = False
    margin_passed: bool | None = None
    val_q_fp: Fraction | None = None
    lim_q_fp: Fraction | None = None
    val_f: float | None = None
    lim_f: float | None = None
    u_gci_f: float | None = None
    u_load_f: float | None = None
    u_total_f: float | None = None
    worst_f: float | None = None
    margin_f: float | None = None

    if qoi_value is not None and limit is not None:
        margin_checked = True
        val_q = _exact_fraction(qoi_value, "qoi_value")
        lim_q = _exact_fraction(limit, "limit")
        val_q_fp = val_q
        lim_q_fp = lim_q

        implied_gci_q = abs(val_q) * gci_pct_q / Fraction(100)
        if gci_abs_override_q is not None:
            # Fail closed if an absolute override attempts to shrink below implied relative GCI,
            # and conservatively take max(implied, override) even inside rounding tolerance.
            if val_q != 0 and gci_abs_override_q < implied_gci_q * Fraction(999999999, 1000000000):
                raise ValueError(
                    "gci_fine_abs cannot be smaller than |qoi_value| * gci_fine_pct / 100 "
                    "(contradictory uncertainty override)"
                )
            u_gci_q = max(implied_gci_q, gci_abs_override_q) if val_q != 0 else gci_abs_override_q
        else:
            if val_q == 0:
                raise ValueError("gci_fine_abs is required when qoi_value == 0")
            u_gci_q = implied_gci_q

        implied_load_q = abs(val_q) * drift_q * sens_q
        if u_load_override_q is not None:
            if val_q != 0 and u_load_override_q < implied_load_q * Fraction(999999999, 1000000000):
                raise ValueError(
                    "u_load_abs cannot be smaller than |qoi_value| * load_drift_rel * load_sensitivity "
                    "(contradictory uncertainty override)"
                )
            u_load_q = max(implied_load_q, u_load_override_q) if val_q != 0 else u_load_override_q
        else:
            if val_q == 0 and drift_q > 0:
                raise ValueError("u_load_abs is required when qoi_value == 0 and load_drift_rel > 0")
            u_load_q = implied_load_q

        u_total_q = u_gci_q + u_load_q + other_q
        if op == "<=":
            worst_q = val_q + u_total_q
            margin_q = lim_q - worst_q
            margin_passed = worst_q <= lim_q
        else:
            worst_q = val_q - u_total_q
            margin_q = worst_q - lim_q
            margin_passed = worst_q >= lim_q

        try:
            val_f = float(val_q)
            lim_f = float(lim_q)
            u_gci_f = float(u_gci_q)
            u_load_f = float(u_load_q)
            u_total_f = float(u_total_q)
            worst_f = float(worst_q)
            margin_f = float(margin_q)
        except OverflowError as exc:
            raise ValueError("load_drift_vs_gci_check margin overflowed float64") from exc
        if not all(math.isfinite(x) for x in (val_f, lim_f, u_gci_f, u_load_f, u_total_f, worst_f, margin_f)):
            raise ValueError("load_drift_vs_gci_check margin overflowed float64")

        if not margin_passed:
            reasons.append(
                f"worst-case bound {worst_f:g} (value {val_f:g} +/- u_total {u_total_f:g}) "
                f"violates acceptance criterion {op} {lim_f:g} (margin {margin_f:g})"
            )

    passed = (not drift_contaminated) and (margin_passed is not False)
    status = "PASS" if passed else "FAIL"
    checked_items = ["load_drift_vs_gci"]
    skipped_checks: list[str] = []
    if qoi_chg_q is not None:
        checked_items.append("load_drift_vs_grid_delta")
    else:
        skipped_checks.append("load_drift_vs_grid_delta")
    if margin_checked:
        checked_items.append("allowable_margin_with_uncertainty")
    else:
        skipped_checks.append("allowable_margin_with_uncertainty")

    open_limitations: list[str] = list(reasons)
    if cad_sha256 is None:
        open_limitations.append("cad_sha256 not bound")
    if mode is None:
        open_limitations.append("operating mode not declared")
    if passed:
        open_limitations.append(
            "single deterministic gate; QUALIFIED requires all 5 FEMis checks"
        )

    input_fingerprint = canonical_input_sha256({
        "load_drift_rel": str(drift_q),
        "gci_fine_pct": str(gci_pct_q),
        "qoi_change_21_pct": str(qoi_chg_q) if qoi_chg_q is not None else None,
        "load_sensitivity": str(sens_q),
        "contamination_ratio": str(contam_q),
        "qoi_value": str(val_q_fp) if val_q_fp is not None else None,
        "limit": str(lim_q_fp) if lim_q_fp is not None else None,
        "op": op if margin_checked else None,
        "gci_fine_abs": str(gci_abs_override_q) if gci_abs_override_q is not None else None,
        "u_load_abs": str(u_load_override_q) if u_load_override_q is not None else None,
        "u_other_abs": str(other_q),
    })

    envelope = build_triad_envelope(
        check_type="units_parity",
        status=status,
        input_sha256=input_fingerprint,
        checked_items=checked_items,
        skipped_checks=skipped_checks,
        open_limitations=open_limitations,
        cad_sha256=cad_sha256,
        revision=revision,
        modes_checked=[mode] if mode else (),
    )

    if passed:
        summary = (
            f"PASS: load-induced QoI drift {qoi_drift_pct_f:.4g}% is well below "
            f"GCI_fine {gci_pct_f:.4g}% (ratio {r_gci_f:.3f} < {contam_f:g})"
            + (
                f" and worst-case {worst_f:g} satisfies {op} {lim_f:g} (margin {margin_f:g})."
                if margin_checked
                else "."
            )
        )
    else:
        summary = f"FAIL (DIAGNOSTIC): {'; '.join(reasons)}."

    return {
        "status": status,
        "claim_status": "DIAGNOSTIC",
        "blocks_qualification": not passed,
        "load_drift_rel": drift_f,
        "load_sensitivity": sens_f,
        "qoi_load_drift_pct": qoi_drift_pct_f,
        "gci_fine_pct": gci_pct_f,
        "qoi_change_21_pct": qoi_chg_f,
        "drift_to_gci_ratio": r_gci_f,
        "drift_to_grid_change_ratio": r_chg_f,
        "contamination_ratio_limit": contam_f,
        "drift_contaminated": drift_contaminated,
        "margin_checked": margin_checked,
        "margin_passed": margin_passed,
        "qoi_value": val_f,
        "limit": lim_f,
        "op": op if margin_checked else None,
        "u_gci_abs": u_gci_f,
        "u_load_abs": u_load_f,
        "u_other_abs": other_f if margin_checked else None,
        "u_total_abs": u_total_f,
        "worst_case_value": worst_f,
        "margin_abs": margin_f,
        "reasons": reasons,
        "summary": summary,
        "triad_envelope": envelope,
    }


def transient_energy_balance_check(
    intervals: Sequence[Mapping[str, Any] | Sequence[Any]],
    *,
    max_abs_power_W: object | None = None,
    max_rel_ratio: object | None = None,
    max_cycle_abs_energy_J: object | None = None,
    u_reconstruction_W: object = 0,
    require_contiguous: bool = True,
    time_gap_tol_s: object = 0,
    cad_sha256: str | None = None,
    revision: str | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """Domain-neutral transient control-volume energy-balance validator over time intervals (§4.3).

    For each interval i = (t_start, t_end, e_in_J, e_out_J, e_gen_J, dU_J):
      - R_i   = e_in_J - e_out_J + e_gen_J - dU_J   [J]
      - eps_i = R_i / (t_end - t_start)             [W]
      - scale_i = max(|e_in_J|, |e_out_J|, |e_gen_J|, |dU_J|)  [J]
      - rel_i = |R_i| / scale_i  (0 when R_i == 0 == scale_i; fail-closed if scale_i == 0 and R_i != 0)

    Enforces BOTH `max_abs_power_W` (when set) AND `max_rel_ratio` (when set) on every window,
    so a small relative percentage of a large flux (e.g. 0.99% of 5 W = 49.5 mW) can NEVER hide
    a violation of an explicit absolute power threshold (e.g. 0.001 mW = 1e-6 W).
    Also flags clock overlaps, missing time windows (gaps), and opposite-sign peak cancellation.
    """
    if isinstance(intervals, (str, bytes)) or not isinstance(intervals, Sequence) or len(intervals) == 0:
        raise ValueError("intervals must be a non-empty sequence of interval records")
    if max_abs_power_W is None and max_rel_ratio is None and max_cycle_abs_energy_J is None:
        raise ValueError(
            "At least one explicit acceptance threshold must be provided "
            "(max_abs_power_W, max_rel_ratio, or max_cycle_abs_energy_J)"
        )
    if not isinstance(require_contiguous, bool):
        raise ValueError("require_contiguous must be a strict bool")

    abs_lim_q = _exact_fraction(max_abs_power_W, "max_abs_power_W") if max_abs_power_W is not None else None
    if abs_lim_q is not None and abs_lim_q < 0:
        raise ValueError("max_abs_power_W must be >= 0")
    rel_lim_q = _exact_fraction(max_rel_ratio, "max_rel_ratio") if max_rel_ratio is not None else None
    if rel_lim_q is not None and rel_lim_q < 0:
        raise ValueError("max_rel_ratio must be >= 0")
    cyc_lim_q = (
        _exact_fraction(max_cycle_abs_energy_J, "max_cycle_abs_energy_J")
        if max_cycle_abs_energy_J is not None
        else None
    )
    if cyc_lim_q is not None and cyc_lim_q < 0:
        raise ValueError("max_cycle_abs_energy_J must be >= 0")
    u_rec_q = _exact_fraction(u_reconstruction_W, "u_reconstruction_W")
    if u_rec_q < 0:
        raise ValueError("u_reconstruction_W must be >= 0")
    gap_tol_q = _exact_fraction(time_gap_tol_s, "time_gap_tol_s")
    if gap_tol_q < 0:
        raise ValueError("time_gap_tol_s must be >= 0")

    def _to_finite_f64(q: Fraction, label: str) -> float:
        try:
            fv = float(q)
        except OverflowError as exc:
            raise ValueError(f"transient_energy_balance_check {label} overflowed float64") from exc
        if not math.isfinite(fv):
            raise ValueError(f"transient_energy_balance_check {label} overflowed float64")
        return 0.0 if fv == 0.0 else fv

    parsed_rows: list[tuple[Fraction, Fraction, Fraction, Fraction, Fraction, Fraction]] = []
    for idx, item in enumerate(intervals):
        if isinstance(item, Mapping):
            req_cols = ("t_start", "t_end", "e_in_J", "e_out_J", "e_gen_J", "dU_J")
            missing = [k for k in req_cols if k not in item]
            if missing:
                raise ValueError(f"interval[{idx}] missing required keys: {missing}")
            vals = tuple(_exact_fraction(item[k], f"interval[{idx}].{k}") for k in req_cols)
        elif isinstance(item, Sequence) and not isinstance(item, (str, bytes)) and len(item) == 6:
            col_names = ("t_start", "t_end", "e_in_J", "e_out_J", "e_gen_J", "dU_J")
            vals = tuple(_exact_fraction(item[j], f"interval[{idx}].{col_names[j]}") for j in range(6))
        else:
            raise ValueError(
                f"interval[{idx}] must be a 6-tuple (t_start, t_end, e_in_J, e_out_J, e_gen_J, dU_J) "
                "or a mapping with those keys"
            )
        t0_q, t1_q, e_in_q, e_out_q, e_gen_q, du_q = vals
        if t1_q <= t0_q:
            raise ValueError(f"interval[{idx}] requires t_end > t_start (got {float(t0_q):g}..{float(t1_q):g})")
        parsed_rows.append((t0_q, t1_q, e_in_q, e_out_q, e_gen_q, du_q))

    windows_out: list[dict[str, Any]] = []
    reasons: list[str] = []
    time_gaps: list[dict[str, Any]] = []
    clock_overlaps: list[dict[str, Any]] = []

    total_dt_q = Fraction(0)
    cycle_r_q = Fraction(0)
    cycle_abs_r_q = Fraction(0)
    worst_idx = 0
    worst_abs_p_q = Fraction(-1)
    worst_signed_p_q = Fraction(0)
    worst_rel_q: Fraction | None = Fraction(0)
    rel_unbounded = False

    abs_power_passed: bool | None = True if abs_lim_q is not None else None
    rel_ratio_passed: bool | None = True if rel_lim_q is not None else None

    prev_t1_q: Fraction | None = None
    for idx, (t0_q, t1_q, e_in_q, e_out_q, e_gen_q, du_q) in enumerate(parsed_rows):
        if prev_t1_q is not None:
            delta_gap_q = t0_q - prev_t1_q
            if delta_gap_q < -gap_tol_q:
                clock_overlaps.append({
                    "after_window": idx - 1,
                    "before_window": idx,
                    "prev_t_end_s": _to_finite_f64(prev_t1_q, "prev_t_end_s"),
                    "next_t_start_s": _to_finite_f64(t0_q, "next_t_start_s"),
                    "overlap_s": _to_finite_f64(-delta_gap_q, "overlap_s"),
                })
            elif delta_gap_q > gap_tol_q:
                time_gaps.append({
                    "after_window": idx - 1,
                    "before_window": idx,
                    "prev_t_end_s": _to_finite_f64(prev_t1_q, "prev_t_end_s"),
                    "next_t_start_s": _to_finite_f64(t0_q, "next_t_start_s"),
                    "gap_s": _to_finite_f64(delta_gap_q, "gap_s"),
                })
        prev_t1_q = t1_q

        dt_q = t1_q - t0_q
        r_q = e_in_q - e_out_q + e_gen_q - du_q
        eps_q = r_q / dt_q
        abs_eps_q = abs(eps_q)
        eff_abs_eps_q = abs_eps_q + u_rec_q
        scale_q = max(abs(e_in_q), abs(e_out_q), abs(e_gen_q), abs(du_q))

        total_dt_q += dt_q
        cycle_r_q += r_q
        cycle_abs_r_q += abs(r_q)

        if abs_eps_q > worst_abs_p_q:
            worst_abs_p_q = abs_eps_q
            worst_signed_p_q = eps_q
            worst_idx = idx

        if scale_q == 0:
            if r_q == 0 and u_rec_q == 0:
                rel_q: Fraction | None = Fraction(0)
            else:
                rel_q = None
                rel_unbounded = True
        else:
            rel_q = (abs(r_q) + u_rec_q * dt_q) / scale_q
            if worst_rel_q is not None and rel_q > worst_rel_q:
                worst_rel_q = rel_q

        abs_ok: bool | None = None
        if abs_lim_q is not None:
            abs_ok = eff_abs_eps_q <= abs_lim_q
            if not abs_ok:
                abs_power_passed = False

        rel_ok: bool | None = None
        if rel_lim_q is not None:
            rel_ok = (rel_q is not None) and (rel_q <= rel_lim_q)
            if not rel_ok:
                rel_ratio_passed = False

        windows_out.append({
            "index": idx,
            "t_start": _to_finite_f64(t0_q, "t_start"),
            "t_end": _to_finite_f64(t1_q, "t_end"),
            "dt_s": _to_finite_f64(dt_q, "dt_s"),
            "residual_J": _to_finite_f64(r_q, "residual_J"),
            "residual_power_W": _to_finite_f64(eps_q, "residual_power_W"),
            "abs_power_with_u_W": _to_finite_f64(eff_abs_eps_q, "abs_power_with_u_W"),
            "rel_ratio": _to_finite_f64(rel_q, "rel_ratio") if rel_q is not None else None,
            "abs_power_ok": abs_ok,
            "rel_ratio_ok": rel_ok,
        })

    if rel_unbounded:
        worst_rel_q = None

    continuity_passed = (len(clock_overlaps) == 0) and (not require_contiguous or len(time_gaps) == 0)
    if clock_overlaps:
        reasons.append(f"overlapping/non-monotonic timestamps detected ({len(clock_overlaps)} overlap(s))")
    if require_contiguous and time_gaps:
        reasons.append(f"missing time window(s) detected ({len(time_gaps)} gap(s))")

    worst_abs_with_u_q = worst_abs_p_q + u_rec_q
    if abs_lim_q is not None and abs_power_passed is False:
        reasons.append(
            f"worst-window |eps| + u_rec = {_to_finite_f64(worst_abs_with_u_q, 'worst_abs_with_u_W'):g} W "
            f"(window {worst_idx}) exceeds max_abs_power_W={_to_finite_f64(abs_lim_q, 'max_abs_power_W'):g} W"
        )
    if rel_lim_q is not None and rel_ratio_passed is False:
        if worst_rel_q is None:
            reasons.append(
                f"unbounded relative energy residual on zero-flux window exceeds "
                f"max_rel_ratio={_to_finite_f64(rel_lim_q, 'max_rel_ratio'):g}"
            )
        else:
            reasons.append(
                f"worst-window rel_ratio={_to_finite_f64(worst_rel_q, 'worst_rel_ratio'):g} "
                f"exceeds max_rel_ratio={_to_finite_f64(rel_lim_q, 'max_rel_ratio'):g}"
            )

    cycle_energy_passed: bool | None = None
    if cyc_lim_q is not None:
        cycle_eff_j_q = abs(cycle_r_q) + u_rec_q * total_dt_q
        cycle_energy_passed = cycle_eff_j_q <= cyc_lim_q
        if not cycle_energy_passed:
            reasons.append(
                f"cycle |sum(R_i)| + u_rec*T = {_to_finite_f64(cycle_eff_j_q, 'cycle_eff_J'):g} J "
                f"exceeds max_cycle_abs_energy_J={_to_finite_f64(cyc_lim_q, 'max_cycle_abs_energy_J'):g} J"
            )

    passed = (
        continuity_passed
        and (abs_power_passed is not False)
        and (rel_ratio_passed is not False)
        and (cycle_energy_passed is not False)
    )
    status = "PASS" if passed else "FAIL"

    checked_items = ["transient_window_continuity"]
    skipped_checks: list[str] = []
    if abs_lim_q is not None:
        checked_items.append("transient_abs_power_limit")
    else:
        skipped_checks.append("transient_abs_power_limit")
    if rel_lim_q is not None:
        checked_items.append("transient_rel_ratio_limit")
    else:
        skipped_checks.append("transient_rel_ratio_limit")
    if cyc_lim_q is not None:
        checked_items.append("transient_cycle_energy_limit")
    else:
        skipped_checks.append("transient_cycle_energy_limit")

    open_limitations: list[str] = list(reasons)
    if cycle_abs_r_q > 0 and abs(cycle_r_q) * Fraction(10) < cycle_abs_r_q:
        open_limitations.append(
            f"opposite-sign window residuals cancel in cycle integral "
            f"(|sum(R_i)|={_to_finite_f64(abs(cycle_r_q), 'cycle_r'):g} J vs "
            f"sum(|R_i|)={_to_finite_f64(cycle_abs_r_q, 'cycle_abs_r'):g} J)"
        )
    if not require_contiguous and time_gaps:
        open_limitations.append(f"{len(time_gaps)} non-contiguous time gap(s) allowed by require_contiguous=False")
    if cad_sha256 is None:
        open_limitations.append("cad_sha256 not bound")
    if mode is None:
        open_limitations.append("operating mode not declared")
    if passed:
        open_limitations.append("single deterministic gate; QUALIFIED requires all 5 FEMis checks")

    input_fp = canonical_input_sha256({
        "intervals": [[str(c) for c in row] for row in parsed_rows],
        "max_abs_power_W": str(abs_lim_q) if abs_lim_q is not None else None,
        "max_rel_ratio": str(rel_lim_q) if rel_lim_q is not None else None,
        "max_cycle_abs_energy_J": str(cyc_lim_q) if cyc_lim_q is not None else None,
        "u_reconstruction_W": str(u_rec_q),
        "require_contiguous": require_contiguous,
        "time_gap_tol_s": str(gap_tol_q),
    })

    envelope = build_triad_envelope(
        check_type="units_parity",
        status=status,
        input_sha256=input_fp,
        checked_items=checked_items,
        skipped_checks=skipped_checks,
        open_limitations=open_limitations,
        cad_sha256=cad_sha256,
        revision=revision,
        modes_checked=[mode] if mode else (),
    )

    worst_abs_f = _to_finite_f64(worst_abs_p_q, "worst_abs_power_W")
    worst_signed_f = _to_finite_f64(worst_signed_p_q, "worst_signed_power_W")
    worst_rel_f = _to_finite_f64(worst_rel_q, "worst_rel_ratio") if worst_rel_q is not None else None
    cycle_r_f = _to_finite_f64(cycle_r_q, "cycle_residual_J")
    cycle_abs_r_f = _to_finite_f64(cycle_abs_r_q, "cycle_abs_residual_J")
    total_dt_f = _to_finite_f64(total_dt_q, "total_duration_s")
    u_rec_f = _to_finite_f64(u_rec_q, "u_reconstruction_W")

    if passed:
        summary = (
            f"PASS: transient control-volume energy balance closed across {len(parsed_rows)} window(s) "
            f"(T={total_dt_f:g} s, worst |eps|={worst_abs_f:g} W at window {worst_idx}, "
            f"cycle sum(R_i)={cycle_r_f:g} J)."
        )
    else:
        summary = f"FAIL (DIAGNOSTIC): {'; '.join(reasons)}."

    return {
        "status": status,
        "claim_status": "DIAGNOSTIC",
        "blocks_qualification": not passed,
        "window_count": len(parsed_rows),
        "total_duration_s": total_dt_f,
        "cycle_residual_J": cycle_r_f,
        "cycle_abs_residual_J": cycle_abs_r_f,
        "worst_window_index": worst_idx,
        "worst_abs_power_W": worst_abs_f,
        "worst_signed_power_W": worst_signed_f,
        "worst_rel_ratio": worst_rel_f,
        "u_reconstruction_W": u_rec_f,
        "max_abs_power_W": _to_finite_f64(abs_lim_q, "max_abs_power_W") if abs_lim_q is not None else None,
        "max_rel_ratio": _to_finite_f64(rel_lim_q, "max_rel_ratio") if rel_lim_q is not None else None,
        "max_cycle_abs_energy_J": _to_finite_f64(cyc_lim_q, "max_cycle_abs_energy_J") if cyc_lim_q is not None else None,
        "abs_power_passed": abs_power_passed,
        "rel_ratio_passed": rel_ratio_passed,
        "cycle_energy_passed": cycle_energy_passed,
        "continuity_passed": continuity_passed,
        "time_gaps": time_gaps,
        "clock_overlaps": clock_overlaps,
        "windows": windows_out,
        "reasons": reasons,
        "summary": summary,
        "triad_envelope": envelope,
    }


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
    ld_ok = load_drift_vs_gci_check(0.0005, 1.0, qoi_change_21_pct=0.8, qoi_value=65.0, limit=70.0)
    assert ld_ok["status"] == "PASS" and ld_ok["blocks_qualification"] is False
    ld_bad = load_drift_vs_gci_check(0.008, 1.0, qoi_change_21_pct=0.8)
    assert ld_bad["status"] == "FAIL" and ld_bad["claim_status"] == "DIAGNOSTIC"
    assert ld_bad["blocks_qualification"] is True
    assert check_metric_unit("contact_area_mm2", "mm2") == ("area", "mm2")
    assert convert_catalog_unit(1, "mW", "uW") == Fraction(1000)
    teb_ok = transient_energy_balance_check(
        [(0.0, 10.0, 50.0, 20.0, 0.0, 30.0)],
        max_abs_power_W=1e-6,
        max_rel_ratio=0.01,
    )
    assert teb_ok["status"] == "PASS" and teb_ok["cycle_residual_J"] == 0.0
    teb_bad = transient_energy_balance_check(
        [(0.0, 1.0, 5.0, 4.9505, 0.0, 0.0)],
        max_abs_power_W=1e-6,
        max_rel_ratio=0.01,
    )
    assert teb_bad["status"] == "FAIL" and teb_bad["rel_ratio_passed"] is True and teb_bad["abs_power_passed"] is False
    print("\nOK: self-test passed.")


if __name__ == "__main__":
    _selftest()
