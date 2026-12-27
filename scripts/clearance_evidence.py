#!/usr/bin/env python3
"""Cross-disciplinary FEM working-clearance evidence builder (`working_clearance_fem.v1`).

Emits validated exact-integer (micrometer) thermal/mechanical gap closure and numerical
uncertainty evidence bound to CAD/solver SHA-256 digests, canonical part-pair bindings
(`group_a`, `group_b`), deterministic `analysis_kind`, and a `triad_envelope.v1` envelope.

Supports BOTH direct validated construction (`build_working_clearance_fem`) AND direct
artifact-first displacement extraction from raw CalculiX (`.dat`/`.inp`) and Ansys MAPDL
(`.out`) solver outputs (`extract_clearance_from_solver` / CLI `--from-solver`) using
exact rational (`Fraction` + `math.isqrt`) conservative ceilings in micrometers.

Zero external dependencies (Python stdlib only). Vendor-neutral; no project data.
Run `python scripts/clearance_evidence.py` for a self-test.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import tempfile
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import extract_solver  # noqa: E402
import gci as gci_calc  # noqa: E402
import units_check  # noqa: E402

SCHEMA_VERSION = "working_clearance_fem.v1"

ALLOWED_UNCERTAINTY_KINDS = (
    "gci_bound",
    "sensitivity_bound",
    "statistical_ci",
    "interval_bound",
)

ALLOWED_ANALYSIS_KINDS = extract_solver.CANONICAL_ANALYSIS_KINDS

ALLOWED_CLOSURE_MODES = (
    "directional",
    "radial_xy",
    "radial_xz",
    "radial_yz",
    "omnidirectional",
)

PROVENANCE_KEYS = ("dg_thermal_um", "dg_mech_um", "u_num_um")

# Exact 9 canonical checks required for QUALIFIED working_clearance_fem.v1 (Triad 1.1 §1.2).
REQUIRED_QUALIFIED_CHECKS = (
    "clearance_penalties_nonnegative",
    "uncertainty_kind_valid",
    "provenance_non_agent_assumption",
    "hash_binding",
    "load_drift_not_contaminated",
    "gci_positive_bound",
    "vv_qualification_declared",
    "analysis_kind_valid",
    "part_pair_declared",
)

REQUIRED_TOP_LEVEL_KEYS = frozenset({
    "schema",
    "clearance_id",
    "cad_sha256",
    "solver_sha256",
    "mode",
    "group_a",
    "group_b",
    "analysis_kind",
    "dg_thermal_um",
    "dg_mech_um",
    "u_num_um",
    "uncertainty_kind",
    "provenance",
    "status",
    "triad_envelope",
})

ALLOWED_TOP_LEVEL_KEYS = REQUIRED_TOP_LEVEL_KEYS | frozenset({"source_nsets", "unit_system"})

CANONICAL_UNIT_SYSTEMS = ("SI-m", "MM-N-tonne-s", "MM-N-kg-ms")

_UNIT_SYSTEM_ALIASES: dict[str, str] = {
    "SI-m": "SI-m",
    "SI_m_kg_s": "SI-m",
    "mm-t-s": "MM-N-tonne-s",
    "MM-N-tonne-s": "MM-N-tonne-s",
    "MM_N_tonne_s": "MM-N-tonne-s",
    "mm-kg-ms": "MM-N-kg-ms",
    "MM-N-kg-ms": "MM-N-kg-ms",
    "MM_N_kg_ms": "MM-N-kg-ms",
}

_LENGTH_TO_UM: dict[str, Fraction] = {
    "SI-m": Fraction(1_000_000),
    "SI_m_kg_s": Fraction(1_000_000),
    "mm-t-s": Fraction(1_000),
    "MM-N-tonne-s": Fraction(1_000),
    "MM_N_tonne_s": Fraction(1_000),
    "mm-kg-ms": Fraction(1_000),
    "MM-N-kg-ms": Fraction(1_000),
    "MM_N_kg_ms": Fraction(1_000),
}

_CCX_STEP_RE = re.compile(r"^\s*S\s+T\s+E\s+P\s+(\d+)\s*$")
_CCX_INC_RE = re.compile(r"^\s*INCREMENT\s+(\d+)\s*$")
_CCX_DISP_HDR_RE = re.compile(
    r"^\s*displacements\s*\(\s*vx\s*,\s*vy\s*,\s*vz\s*\)\s+for\s+set\s+(\S+)\s+and\s+time\s+(\S+)",
    re.IGNORECASE,
)
_CCX_ANY_OUTPUT_HDR_RE = re.compile(
    r"^\s*(?:displacements|stresses|strains|forces|total\s+force|total\s+heat\s+generation|"
    r"temperatures|heat\s+flux|internal\s+energy|contact|surface\s+traction|relative\s+contact|"
    r"mass\s+flow|section\s+forces|mean\s+rotation|moment)\b.*?\bfor\s+set\s+\S+\s+and\s+time\s+(\S+)",
    re.IGNORECASE,
)
_CCX_NON_NODAL_SECTION_RE = re.compile(
    r"^\s*(?:S\s+T\s+E\s+P\s+\d+|INCREMENT\s+\d+|"
    r"displacements\s*\(|stresses\s*\(|strains\s*\(|forces\s*\(|total\s+force\s*\(|"
    r"total\s+heat\s+generation\b|temperatures\s*\(|heat\s+flux\b|internal\s+energy\b|"
    r"contact\b|surface\s+traction\b|relative\s+contact\b|mass\s+flow\b|section\s+forces\b|"
    r"mean\s+rotation\b|moment\s*\(|E\s*I\s*G\s*E\s*N\s*V\s*A\s*L\s*U\s*E|"
    r"B\s*U\s*C\s*K\s*L\s*I\s*N\s*G|T\s*O\s*T\s*A\s*L\s+E\s*F\s*F\s*E\s*C\s*T\s*I\s*V\s*E|"
    r"P\s*A\s*R\s*T\s*I\s*C\s*I\s*P\s*A\s*T\s*I\s*O\s*N|E\s*F\s*F\s*E\s*C\s*T\s*I\s*V\s*E\s+M\s*O\s*D\s*A\s*L)",
    re.IGNORECASE,
)
_MAPDL_CMSEL_RE = re.compile(
    r"(?:^\s*CMSEL\s*,\s*S\s*,\s*([A-Za-z0-9_.-]+)|^\s*!\s*NSET\s*=\s*([A-Za-z0-9_.-]+)|\bCOMPONENT\s+([A-Za-z0-9_.-]+))",
    re.IGNORECASE,
)
_MAPDL_PRINT_U_RE = re.compile(r"(?:PRINT\s+U\s+NODAL\s+SOLUTION|\bPRNSOL\s*,\s*U\b)", re.IGNORECASE)
_MAPDL_NODE_HDR_RE = re.compile(r"^\s*NODE\s+UX\s+UY\s+UZ\b", re.IGNORECASE)


def _sha256_file(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"File not found for SHA-256 hashing: {path}")
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _require_nonneg_int(val: object, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} must be a non-negative integer (um), got {val!r}")
    if val < 0:
        raise ValueError(f"{name} must be non-negative (um), got {val}")
    return val


def _require_nonempty_str(val: object, name: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return val.strip()


def _validate_part_group(
    group: object,
    name: str,
    *,
    strict_canonical: bool,
) -> list[str]:
    if isinstance(group, (str, bytes)) or not isinstance(group, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of part/set names")
    if len(group) == 0:
        raise ValueError(f"{name} must be non-empty")
    out: list[str] = []
    seen: set[str] = set()
    for i, item in enumerate(group):
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{name}[{i}] must be a non-empty string")
        if strict_canonical and item != item.strip():
            raise ValueError(f"{name}[{i}] must not have leading/trailing whitespace: {item!r}")
        tok = item.strip()
        if "*" in tok or "?" in tok:
            raise ValueError(f"{name}[{i}] must not contain wildcard characters: {tok!r}")
        if tok in seen:
            if strict_canonical:
                raise ValueError(f"{name} must not contain duplicates: {tok!r}")
            continue
        seen.add(tok)
        out.append(tok)
    sorted_out = sorted(out)
    if strict_canonical and out != sorted_out:
        raise ValueError(f"{name} must be canonically sorted: expected {sorted_out}, got {out}")
    return sorted_out


def _validate_part_pair(
    group_a: object,
    group_b: object,
    *,
    strict_canonical: bool,
) -> tuple[list[str], list[str]]:
    ga = _validate_part_group(group_a, "group_a", strict_canonical=strict_canonical)
    gb = _validate_part_group(group_b, "group_b", strict_canonical=strict_canonical)
    overlap = sorted(set(ga) & set(gb))
    if overlap:
        raise ValueError(f"group_a and group_b must be strictly disjoint; overlap={overlap}")
    return ga, gb


def _canonicalize_unit_system(val: object, name: str, *, strict_canonical: bool = False) -> str:
    if not isinstance(val, str) or not val.strip():
        raise ValueError(f"{name} must be a non-empty string, got {val!r}")
    if val != val.strip():
        raise ValueError(f"{name} must not have leading/trailing whitespace: {val!r}")
    if strict_canonical:
        if val not in CANONICAL_UNIT_SYSTEMS:
            raise ValueError(f"{name} must be one of {CANONICAL_UNIT_SYSTEMS}, got {val!r}")
        return val
    canon = _UNIT_SYSTEM_ALIASES.get(val)
    if canon is None:
        raise ValueError(
            f"unsupported {name} {val!r}; expected one of {sorted(_UNIT_SYSTEM_ALIASES.keys())}"
        )
    return canon


_GCI_CANONICAL_CHECKS = frozenset({
    "refinement_ratio_r_ge_1_3",
    "monotone_convergence_ratio",
    "observed_order_p",
    "abs_tol_band",
    "relative_gci_band",
    "formal_order_corroboration",
    "four_grid_corroboration",
})
_GCI_BASE_REQUIRED_CHECKS = frozenset({
    "refinement_ratio_r_ge_1_3",
    "monotone_convergence_ratio",
    "observed_order_p",
})
_CANONICAL_AXIS_DIRECTIONS = frozenset({"+x", "-x", "+y", "-y", "+z", "-z"})
# Triad 1.1 §8.1 / R4-12: strict canonical vector component syntax & exact rational norm^2 bounds.
_CANONICAL_VECTOR_COMP_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$")
_UNIT_NORM_SQ_MIN = Fraction(999_998_000_001, 10**12)  # (1 - 1e-6)^2
_UNIT_NORM_SQ_MAX = Fraction(1_000_002_000_001, 10**12)  # (1 + 1e-6)^2


def _is_valid_ascii_nset(val: object) -> bool:
    """Triad 1.1 §8.2 / R4-11: non-empty ASCII non-whitespace token (0x21..0x7E; rejects U+00A0)."""
    return isinstance(val, str) and bool(val) and all(0x21 <= ord(ch) <= 0x7E for ch in val)


def _decimal_to_clean_str(d: Decimal) -> str:
    if d == 0:
        return "0"
    s = format(d.quantize(Decimal("0.000000000001")), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _validate_direction(raw: object) -> str:
    """Validate canonical directional closure orientation (§8.1: '+x'..'-z' or unit 'nx,ny,nz')."""
    if not isinstance(raw, str) or not raw.strip() or raw != raw.strip():
        raise ValueError(f"source_nsets.direction must be a non-empty trimmed string, got {raw!r}")
    if raw in _CANONICAL_AXIS_DIRECTIONS:
        return raw
    if any(ch.isspace() for ch in raw):
        raise ValueError(f"source_nsets.direction must not contain whitespace: {raw!r}")
    parts = raw.split(",")
    if len(parts) != 3:
        raise ValueError(
            f"source_nsets.direction must be one of {sorted(_CANONICAL_AXIS_DIRECTIONS)} "
            f"or a normalized unit vector 'nx,ny,nz', got {raw!r}"
        )
    comps: list[Fraction] = []
    for tok in parts:
        if not _CANONICAL_VECTOR_COMP_RE.fullmatch(tok):
            raise ValueError(
                f"source_nsets.direction component {tok!r} violates §8.1 canonical decimal syntax "
                f"(no scientific notation or leading '+'): {raw!r}"
            )
        try:
            d = Decimal(tok)
        except InvalidOperation as exc:
            raise ValueError(f"source_nsets.direction contains invalid decimal {tok!r}") from exc
        if not d.is_finite():
            raise ValueError(f"source_nsets.direction must be finite: {raw!r}")
        comps.append(Fraction(d))
    norm_sq = comps[0] * comps[0] + comps[1] * comps[1] + comps[2] * comps[2]
    if norm_sq <= 0:
        raise ValueError(f"source_nsets.direction vector must be non-zero: {raw!r}")
    if not (_UNIT_NORM_SQ_MIN <= norm_sq <= _UNIT_NORM_SQ_MAX):
        raise ValueError(
            f"source_nsets.direction vector must satisfy (1-1e-6)^2 <= |n|^2 <= (1+1e-6)^2 "
            f"(|n|^2={float(norm_sq):.12f}, got {raw!r})"
        )
    return raw


def _canonical_direction_token(
    axis: str | None,
    normal: tuple[Fraction, Fraction, Fraction] | None,
) -> str:
    if normal is not None and axis is not None:
        raise ValueError("specify either axis or normal for directional closure_mode, not both")
    if axis is not None:
        ax = axis.strip().lower()
        ax_map = {
            "x": "+x", "+x": "+x", "-x": "-x",
            "y": "+y", "+y": "+y", "-y": "-y",
            "z": "+z", "+z": "+z", "-z": "-z",
        }
        if ax not in ax_map:
            raise ValueError(f"axis must be x, y, or z (optional +/-); got {axis!r}")
        return ax_map[ax]
    if normal is not None:
        nx, ny, nz = normal
        norm_sq = nx * nx + ny * ny + nz * nz
        if norm_sq <= 0:
            raise ValueError("normal vector must be non-zero")
        with localcontext() as ctx:
            ctx.prec = 50
            dnx = Decimal(nx.numerator) / Decimal(nx.denominator)
            dny = Decimal(ny.numerator) / Decimal(ny.denominator)
            dnz = Decimal(nz.numerator) / Decimal(nz.denominator)
            dnorm = (dnx * dnx + dny * dny + dnz * dnz).sqrt()
            ux = _decimal_to_clean_str(dnx / dnorm)
            uy = _decimal_to_clean_str(dny / dnorm)
            uz = _decimal_to_clean_str(dnz / dnorm)
        return _validate_direction(f"{ux},{uy},{uz}")
    raise ValueError("directional closure_mode requires axis ('x'|'y'|'z') or normal (nx, ny, nz)")


def _validate_source_nsets(source_nsets: object) -> dict[str, str]:
    if not isinstance(source_nsets, Mapping):
        raise ValueError("source_nsets must be a mapping with keys {'nset_a', 'nset_b', 'method'} (and 'direction' for directional)")
    keys = set(source_nsets.keys())
    base_keys = {"nset_a", "nset_b", "method"}
    dir_keys = {"nset_a", "nset_b", "method", "direction"}
    if keys not in (base_keys, dir_keys):
        raise ValueError(
            f"source_nsets keys must be exactly {sorted(base_keys)} or {sorted(dir_keys)}, got {sorted(keys)}"
        )
    out: dict[str, str] = {}
    for k in sorted(keys):
        v = source_nsets[k]
        if not isinstance(v, str) or not v.strip() or v != v.strip():
            raise ValueError(f"source_nsets[{k!r}] must be a non-empty trimmed string, got {v!r}")
        out[k] = v
    if not _is_valid_ascii_nset(out["nset_a"]) or not _is_valid_ascii_nset(out["nset_b"]):
        raise ValueError(
            f"source_nsets nset_a/nset_b must be ASCII non-whitespace tokens (0x21..0x7E): "
            f"{out['nset_a']!r}, {out['nset_b']!r}"
        )
    if out["nset_a"].upper() == out["nset_b"].upper():
        raise ValueError(
            f"source_nsets.nset_a ({out['nset_a']!r}) and nset_b ({out['nset_b']!r}) must be distinct node sets"
        )
    if out["method"] not in ALLOWED_CLOSURE_MODES:
        raise ValueError(
            f"source_nsets.method must be one of {ALLOWED_CLOSURE_MODES}, got {out['method']!r}"
        )
    if out["method"] == "directional":
        if "direction" not in out:
            raise ValueError("source_nsets.direction is required when source_nsets.method == 'directional'")
        _validate_direction(out["direction"])
    elif "direction" in out:
        raise ValueError("source_nsets.direction is only valid when source_nsets.method == 'directional'")
    return out


def _validate_provenance(provenance: Mapping[str, str] | None, *, allow_none: bool) -> dict[str, str]:
    if provenance is None:
        if allow_none:
            return {k: "computed_solver" for k in PROVENANCE_KEYS}
        raise ValueError("provenance is required and must be a mapping")
    if not isinstance(provenance, Mapping):
        raise ValueError("provenance must be a mapping")
    keys = set(provenance.keys())
    expected = set(PROVENANCE_KEYS)
    if keys != expected:
        raise ValueError(
            f"provenance keys must be exactly {sorted(expected)}, got {sorted(keys)}"
        )
    out: dict[str, str] = {}
    for k in PROVENANCE_KEYS:
        v = provenance[k]
        if not isinstance(v, str) or v not in units_check.CANONICAL_PROVENANCE:
            raise ValueError(
                f"provenance[{k!r}]={v!r} invalid; expected one of {units_check.CANONICAL_PROVENANCE}"
            )
        out[k] = v
    return out


def _is_analysis_kind_admissible(analysis_kind: str, dg_thermal_um: int) -> tuple[bool, str | None]:
    if analysis_kind == "thermo_mechanical":
        return True, None
    if analysis_kind == "static":
        if dg_thermal_um == 0:
            return True, None
        return (
            False,
            f"analysis_kind='static' cannot support nonzero dg_thermal_um={dg_thermal_um} "
            "(requires 'thermo_mechanical')",
        )
    return (
        False,
        f"analysis_kind={analysis_kind!r} is inadmissible for working_clearance_fem "
        "(requires 'thermo_mechanical', or 'static' with dg_thermal_um == 0)",
    )


def build_working_clearance_fem(
    *,
    clearance_id: str,
    cad_sha256: str,
    solver_sha256: str,
    mode: str,
    group_a: Sequence[str],
    group_b: Sequence[str],
    analysis_kind: str,
    dg_thermal_um: int,
    dg_mech_um: int,
    u_num_um: int,
    uncertainty_kind: str = "gci_bound",
    provenance: Mapping[str, str] | None = None,
    revision: str | None = None,
    qualified: bool = False,
    load_drift_contaminated: bool = False,
    extra_limitations: Sequence[str] = (),
    source_nsets: Mapping[str, str] | None = None,
    unit_system: str | None = None,
) -> dict[str, Any]:
    """Build and validate a Triad 1.1 `working_clearance_fem.v1` JSON payload."""
    cid = _require_nonempty_str(clearance_id, "clearance_id")
    mode_s = _require_nonempty_str(mode, "mode")
    cad_hex = units_check.validate_sha256(cad_sha256, "cad_sha256", allow_none=False)
    solver_hex = units_check.validate_sha256(solver_sha256, "solver_sha256", allow_none=False)
    ga, gb = _validate_part_pair(group_a, group_b, strict_canonical=False)
    if not isinstance(analysis_kind, str) or analysis_kind not in ALLOWED_ANALYSIS_KINDS:
        raise ValueError(
            f"analysis_kind must be one of {ALLOWED_ANALYSIS_KINDS}; got {analysis_kind!r}"
        )
    dgt = _require_nonneg_int(dg_thermal_um, "dg_thermal_um")
    dgm = _require_nonneg_int(dg_mech_um, "dg_mech_um")
    unum = _require_nonneg_int(u_num_um, "u_num_um")

    if uncertainty_kind not in ALLOWED_UNCERTAINTY_KINDS:
        raise ValueError(
            f"uncertainty_kind must be one of {ALLOWED_UNCERTAINTY_KINDS}; got {uncertainty_kind!r}"
        )
    prov = _validate_provenance(provenance, allow_none=True)
    validated_nsets = _validate_source_nsets(source_nsets) if source_nsets is not None else None
    canon_unit_system = (
        _canonicalize_unit_system(unit_system, "unit_system", strict_canonical=False)
        if unit_system is not None
        else None
    )
    if not isinstance(qualified, bool):
        raise ValueError("qualified must be a bool")
    if not isinstance(load_drift_contaminated, bool):
        raise ValueError("load_drift_contaminated must be a bool")
    if isinstance(extra_limitations, (str, bytes)):
        raise ValueError("extra_limitations must be a sequence of strings, not a single string")
    extra_notes: list[str] = []
    for i, note in enumerate(extra_limitations):
        if not isinstance(note, str):
            raise ValueError(f"extra_limitations[{i}] must be a string")
        cleaned = note.strip()
        if cleaned:
            extra_notes.append(cleaned)

    blockers: list[str] = []
    agent_keys = [k for k in PROVENANCE_KEYS if prov[k] == "agent_assumption"]
    if agent_keys:
        blockers.append(
            f"agent_assumption provenance on {agent_keys} blocks QUALIFIED; require confirmed_engineer or computed_solver"
        )
    if load_drift_contaminated:
        blockers.append("load_drift_vs_gci contamination blocks QUALIFIED")
    gci_zero_blocker = uncertainty_kind == "gci_bound" and unum == 0
    if gci_zero_blocker:
        blockers.append("gci_bound requires u_num_um > 0 (conservative integer ceiling in um)")
    ak_ok, ak_reason = _is_analysis_kind_admissible(analysis_kind, dgt)
    if not ak_ok and ak_reason is not None:
        blockers.append(ak_reason)
    missing_revision = revision is None or (isinstance(revision, str) and not revision.strip())
    if missing_revision:
        blockers.append("revision not declared")
    # Triad 1.0 Addendum 1.0.1 (X1): ANY non-empty open_limitations / extra_limitations blocks QUALIFIED.
    blockers.extend(extra_notes)

    if qualified and not blockers:
        status = "QUALIFIED"
    else:
        status = "DIAGNOSTIC"

    checked_items = [
        "clearance_penalties_nonnegative",
        "uncertainty_kind_valid",
        "hash_binding",
        "part_pair_declared",
    ]
    skipped_checks: list[str] = []
    if not agent_keys:
        checked_items.append("provenance_non_agent_assumption")
    else:
        skipped_checks.append("provenance_non_agent_assumption")
    if not load_drift_contaminated:
        checked_items.append("load_drift_not_contaminated")
    else:
        skipped_checks.append("load_drift_not_contaminated")
    if not gci_zero_blocker:
        checked_items.append("gci_positive_bound")
    else:
        skipped_checks.append("gci_positive_bound")
    if ak_ok:
        checked_items.append("analysis_kind_valid")
    else:
        skipped_checks.append("analysis_kind_valid")
    if qualified and status == "QUALIFIED":
        checked_items.append("vv_qualification_declared")
    else:
        skipped_checks.append("vv_qualification_declared")

    limitations: list[str] = list(blockers)
    if not qualified:
        limitations.append("V&V qualification not declared; status kept DIAGNOSTIC")

    envelope = units_check.build_triad_envelope(
        check_type="working_clearance_fem",
        status=status,
        input_sha256=solver_hex,
        checked_items=checked_items,
        skipped_checks=skipped_checks,
        open_limitations=limitations,
        cad_sha256=cad_hex,
        revision=revision,
        modes_checked=[mode_s],
    )

    out: dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "clearance_id": cid,
        "cad_sha256": cad_hex,
        "solver_sha256": solver_hex,
        "mode": mode_s,
        "group_a": ga,
        "group_b": gb,
        "analysis_kind": analysis_kind,
        "dg_thermal_um": dgt,
        "dg_mech_um": dgm,
        "u_num_um": unum,
        "uncertainty_kind": uncertainty_kind,
        "provenance": prov,
        "status": status,
        "triad_envelope": envelope,
    }
    if validated_nsets is not None:
        out["source_nsets"] = validated_nsets
    if canon_unit_system is not None:
        out["unit_system"] = canon_unit_system
    return out


def _validate_str_list_field(obj: Mapping[str, Any], key: str, *, strict_trimmed: bool = False) -> list[str]:
    if key not in obj:
        raise ValueError(f"triad_envelope missing required field '{key}'")
    val = obj[key]
    if not isinstance(val, list):
        raise ValueError(f"triad_envelope.{key} must be a list of strings")
    out: list[str] = []
    for i, item in enumerate(val):
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"triad_envelope.{key}[{i}] must be a non-empty string")
        if strict_trimmed and item != item.strip():
            raise ValueError(f"triad_envelope.{key}[{i}] must not have leading/trailing whitespace: {item!r}")
        out.append(item)
    return out


def validate_working_clearance_fem(record: Mapping[str, Any]) -> None:
    """Validate an existing Triad 1.1 `working_clearance_fem.v1` record fail-closed."""
    if not isinstance(record, Mapping):
        raise ValueError("record must be a mapping")
    extra_top_keys = sorted(set(record.keys()) - ALLOWED_TOP_LEVEL_KEYS)
    if extra_top_keys:
        raise ValueError(
            f"unexpected or conflicting top-level fields on working_clearance_fem.v1: {extra_top_keys}"
        )
    missing_top_keys = sorted(REQUIRED_TOP_LEVEL_KEYS - set(record.keys()))
    if missing_top_keys:
        raise ValueError(f"missing required top-level fields on working_clearance_fem.v1: {missing_top_keys}")
    if record.get("schema") != SCHEMA_VERSION:
        raise ValueError(f"schema must be {SCHEMA_VERSION!r}, got {record.get('schema')!r}")
    _require_nonempty_str(record.get("clearance_id"), "clearance_id")
    mode_s = _require_nonempty_str(record.get("mode"), "mode")
    cad_hex = units_check.validate_sha256(record.get("cad_sha256"), "cad_sha256", allow_none=False)
    solver_hex = units_check.validate_sha256(record.get("solver_sha256"), "solver_sha256", allow_none=False)
    _validate_part_pair(record.get("group_a"), record.get("group_b"), strict_canonical=True)
    ak = record.get("analysis_kind")
    if not isinstance(ak, str) or ak not in ALLOWED_ANALYSIS_KINDS:
        raise ValueError(f"invalid analysis_kind: {ak!r}")
    dgt = _require_nonneg_int(record.get("dg_thermal_um"), "dg_thermal_um")
    _require_nonneg_int(record.get("dg_mech_um"), "dg_mech_um")
    unum = _require_nonneg_int(record.get("u_num_um"), "u_num_um")
    ukind = record.get("uncertainty_kind")
    if ukind not in ALLOWED_UNCERTAINTY_KINDS:
        raise ValueError(f"invalid uncertainty_kind: {ukind!r}")
    prov = _validate_provenance(record.get("provenance"), allow_none=False)
    if "source_nsets" in record:
        _validate_source_nsets(record["source_nsets"])
    if "unit_system" in record:
        _canonicalize_unit_system(record["unit_system"], "unit_system", strict_canonical=True)
    status = record.get("status")
    if status not in ("DIAGNOSTIC", "QUALIFIED"):
        raise ValueError(f"status must be 'DIAGNOSTIC' or 'QUALIFIED', got {status!r}")

    env = record.get("triad_envelope")
    if not isinstance(env, Mapping):
        raise ValueError("missing triad_envelope object")
    if env.get("schema") != units_check.TRIAD_ENVELOPE_SCHEMA:
        raise ValueError(f"invalid triad_envelope.schema: {env.get('schema')!r}")
    if env.get("tool") != units_check.TOOL_NAME:
        raise ValueError(f"invalid triad_envelope.tool: {env.get('tool')!r}")
    tv = env.get("tool_version")
    if not isinstance(tv, str) or not tv.strip() or tv != tv.strip() or tv != units_check.TOOL_VERSION:
        raise ValueError(f"invalid triad_envelope.tool_version: {tv!r}")
    if env.get("check_type") != "working_clearance_fem":
        raise ValueError(f"invalid triad_envelope.check_type: {env.get('check_type')!r}")
    if "revision" not in env:
        raise ValueError("triad_envelope missing required field 'revision'")
    rev = env["revision"]
    if rev is not None and (not isinstance(rev, str) or not rev.strip() or rev != rev.strip()):
        raise ValueError(f"invalid triad_envelope.revision: {rev!r}")
    if env.get("status") != status:
        raise ValueError("triad_envelope.status must match top-level status")
    if env.get("cad_sha256") != cad_hex:
        raise ValueError("triad_envelope.cad_sha256 must match record cad_sha256")
    if env.get("input_sha256") != solver_hex:
        raise ValueError("triad_envelope.input_sha256 must match record solver_sha256")

    modes_checked = _validate_str_list_field(env, "modes_checked", strict_trimmed=True)
    checked_items = _validate_str_list_field(env, "checked_items", strict_trimmed=True)
    skipped_checks = _validate_str_list_field(env, "skipped_checks", strict_trimmed=True)
    open_limitations = _validate_str_list_field(env, "open_limitations")
    if len(modes_checked) != len(set(modes_checked)):
        raise ValueError("triad_envelope.modes_checked must not contain duplicates")
    if mode_s not in modes_checked:
        raise ValueError("triad_envelope.modes_checked must include record mode")

    req_set = set(REQUIRED_QUALIFIED_CHECKS)
    if len(checked_items) != len(set(checked_items)):
        raise ValueError("triad_envelope.checked_items must not contain duplicates")
    if len(skipped_checks) != len(set(skipped_checks)):
        raise ValueError("triad_envelope.skipped_checks must not contain duplicates")
    checked_set = set(checked_items)
    skipped_set = set(skipped_checks)
    unknown_checked = sorted(checked_set - req_set)
    if unknown_checked:
        raise ValueError(f"triad_envelope.checked_items contains unknown check names: {unknown_checked}")
    unknown_skipped = sorted(skipped_set - req_set)
    if unknown_skipped:
        raise ValueError(f"triad_envelope.skipped_checks contains unknown check names: {unknown_skipped}")
    overlap = sorted(checked_set & skipped_set)
    if overlap:
        raise ValueError(f"triad_envelope check names cannot be both checked and skipped: {overlap}")

    if status == "QUALIFIED":
        if any(v == "agent_assumption" for v in prov.values()):
            raise ValueError("QUALIFIED record cannot contain agent_assumption provenance")
        if ukind == "gci_bound" and unum == 0:
            raise ValueError("QUALIFIED gci_bound record cannot have u_num_um == 0")
        ak_ok, ak_reason = _is_analysis_kind_admissible(ak, dgt)
        if not ak_ok:
            raise ValueError(f"QUALIFIED record fails analysis_kind gate: {ak_reason}")
        if rev is None:
            raise ValueError("QUALIFIED record requires a non-empty triad_envelope.revision")
        if len(checked_items) != len(REQUIRED_QUALIFIED_CHECKS) or checked_set != req_set:
            missing_checks = [c for c in REQUIRED_QUALIFIED_CHECKS if c not in checked_set]
            raise ValueError(
                f"QUALIFIED record must have exact {len(REQUIRED_QUALIFIED_CHECKS)} "
                f"REQUIRED_QUALIFIED_CHECKS; missing={missing_checks}"
            )
        if skipped_checks:
            raise ValueError(f"QUALIFIED record cannot skip any checks: {skipped_checks}")
        if open_limitations:
            raise ValueError(
                f"QUALIFIED record cannot carry any open_limitations (Addendum 1.0.1 X1): {open_limitations}"
            )


# --------------------------------------------------------------------------- #
# Exact rational conservative micrometer ceiling & solver displacement parsing
# --------------------------------------------------------------------------- #
def _ceil_fraction(q: Fraction) -> int:
    if q <= 0:
        return 0
    return (q.numerator + q.denominator - 1) // q.denominator


def _ceil_sqrt_fraction(q: Fraction) -> int:
    """Exact smallest integer k >= sqrt(q) for non-negative rational q."""
    if q < 0:
        raise ValueError(f"cannot take square root of negative rational {q}")
    if q == 0:
        return 0
    m = _ceil_fraction(q)
    r = math.isqrt(m)
    if r * r < m:
        r += 1
    return r


def _ceil_sum_of_sqrts(a: Fraction, b: Fraction) -> int:
    """Exact smallest integer k >= sqrt(a) + sqrt(b) for non-negative rationals a, b."""
    if a < 0 or b < 0:
        raise ValueError("squared norms must be non-negative")
    if a == 0 and b == 0:
        return 0
    k = _ceil_sqrt_fraction(a) + _ceil_sqrt_fraction(b)
    # Check whether k - 1 is already >= sqrt(a) + sqrt(b) using exact rational squaring.
    while k > 0:
        c = k - 1
        c2_minus_ab = Fraction(c * c) - a - b
        if c2_minus_ab >= 0 and c2_minus_ab * c2_minus_ab >= Fraction(4) * a * b:
            k = c
        else:
            break
    return k


def _parse_exact_decimal_fraction(tok: str) -> Fraction | None:
    s = tok.strip()
    if not extract_solver._FULL_FLOAT_RE.fullmatch(s):
        return None
    norm = s.replace("D", "E").replace("d", "e")
    try:
        dec = Decimal(norm)
    except InvalidOperation:
        return None
    if not dec.is_finite():
        return None
    fv = float(dec)
    if not math.isfinite(fv):
        return None
    return Fraction(dec)


_CCX_SIGNED_INT_RE = re.compile(r"^([+-]?)([0-9]+)$")


def _parse_ccx_positive_node_id(raw_tok: str, *, context_label: str) -> int | None:
    """Parse a CalculiX positive node ID (accepting optional leading '+', rejecting <=0 / '-' / bare '+').

    Returns `int` if the token is a signed/unsigned integer, or `None` if it is an NSET identifier.
    """
    compact = re.sub(r"[ \t]+", "", raw_tok)
    if compact in ("+", "-"):
        raise ValueError(f"Malformed signed token {raw_tok!r} in {context_label}")
    m = _CCX_SIGNED_INT_RE.fullmatch(compact)
    if m is None:
        return None
    sign, digits = m.group(1), m.group(2)
    val = int(digits)
    if sign == "-" or val <= 0:
        raise ValueError(f"Non-positive node/range ID {raw_tok!r} in {context_label}")
    return val


def _parse_ccx_inp_nsets(inp_path: Path) -> dict[str, set[int]]:
    """Extract all `*NSET` (including `GENERATE`, nested sets, and `*NODE, NSET=...`) from a CalculiX .inp tree.

    R4-01 / R5-01 (§8.4, §9.2):
    - Strips all spaces/tabs inside CalculiX keyword names, parameters, and unquoted `*INCLUDE INPUT=`.
    - Accepts optional leading `+` on positive node IDs (`+502 -> 502`, rejecting `<= 0` or `-`).
    - Strips internal whitespace inside NSET references (`TIP SET -> TIPSET`).
    - Fails closed (`FileNotFoundError` / `ValueError`) on missing `*INCLUDE` or unresolved NSET reference!
    """
    if not inp_path.is_file():
        return {}
    nsets: dict[str, set[int]] = {}
    pending_refs: list[tuple[str, str]] = []
    cur_mode: str | None = None
    cur_nset: str | None = None
    cur_generate = False

    for s in extract_solver._iter_ccx_inp_lines(inp_path, strict_includes=True):
        if s.startswith("*"):
            cur_mode = None
            cur_nset = None
            cur_generate = False
            parts = [p for p in s.split(",") if p.strip()]
            kw = re.sub(r"[ \t]+", "", parts[0]).upper() if parts else ""
            params = parts[1:]
            if kw == "*NSET":
                name: str | None = None
                gen = False
                for p in params:
                    if "=" in p:
                        pk_raw, pv_raw = p.split("=", 1)
                        pk = re.sub(r"[ \t]+", "", pk_raw).upper()
                        pv = re.sub(r"[ \t]+", "", pv_raw).upper()
                        if pk == "NSET" and pv:
                            name = pv
                    else:
                        pk = re.sub(r"[ \t]+", "", p).upper()
                        if pk == "GENERATE":
                            gen = True
                if name:
                    cur_mode = "NSET"
                    cur_nset = name
                    cur_generate = gen
                    nsets.setdefault(name, set())
            elif kw == "*NODE":
                name = None
                for p in params:
                    if "=" in p:
                        pk_raw, pv_raw = p.split("=", 1)
                        pk = re.sub(r"[ \t]+", "", pk_raw).upper()
                        pv = re.sub(r"[ \t]+", "", pv_raw).upper()
                        if pk == "NSET" and pv:
                            name = pv
                if name:
                    cur_mode = "NODE"
                    cur_nset = name
                    nsets.setdefault(name, set())
            continue

        if cur_mode == "NODE" and cur_nset is not None:
            first_tok = s.split(",", 1)[0].strip()
            nid = _parse_ccx_positive_node_id(first_tok, context_label=f"*NODE {cur_nset!r} in {inp_path.name}")
            if nid is not None:
                nsets[cur_nset].add(nid)
        elif cur_mode == "NSET" and cur_nset is not None:
            toks = [t.strip() for t in s.split(",") if t.strip()]
            if not toks:
                continue
            ctx_lbl = f"*NSET {cur_nset!r} in {inp_path.name}"
            if cur_generate:
                if len(toks) not in (2, 3):
                    raise ValueError(
                        f"Malformed *NSET, GENERATE line for {cur_nset!r} in {inp_path.name}: {s!r}"
                    )
                parsed_gen = [_parse_ccx_positive_node_id(t, context_label=ctx_lbl) for t in toks]
                if any(v is None for v in parsed_gen):
                    raise ValueError(
                        f"Non-integer *NSET, GENERATE line for {cur_nset!r} in {inp_path.name}: {s!r}"
                    )
                start_id = parsed_gen[0]
                end_id = parsed_gen[1]
                step_id = parsed_gen[2] if len(parsed_gen) == 3 else 1
                assert start_id is not None and end_id is not None and step_id is not None
                if end_id < start_id:
                    raise ValueError(
                        f"Invalid *NSET, GENERATE range ({start_id}, {end_id}, {step_id}) for {cur_nset!r}"
                    )
                nsets[cur_nset].update(range(start_id, end_id + 1, step_id))
            else:
                for tok in toks:
                    nid = _parse_ccx_positive_node_id(tok, context_label=ctx_lbl)
                    if nid is not None:
                        nsets[cur_nset].add(nid)
                    else:
                        pending_refs.append((cur_nset, re.sub(r"[ \t]+", "", tok).upper()))

    # Resolve nested NSET references iteratively and FAIL CLOSED on any unresolved reference (R5-01)!
    if pending_refs:
        unresolved = sorted({(dst, src) for dst, src in pending_refs if src not in nsets})
        if unresolved:
            raise ValueError(
                f"Unresolved *NSET reference(s) in {inp_path.name}: {unresolved[:5]}"
            )
        changed = True
        for _ in range(len(pending_refs) + 2):
            if not changed:
                break
            changed = False
            for dst, src in pending_refs:
                before = len(nsets[dst])
                nsets[dst].update(nsets[src])
                if len(nsets[dst]) != before:
                    changed = True
    return nsets


def _printed_token_interval(raw_tok: str) -> tuple[Fraction, Fraction]:
    """Return exact rounding interval `[val - 0.5*ulp, val + 0.5*ulp]` of a printed decimal token (R4-02 / §8.3)."""
    s = raw_tok.strip().replace("D", "E").replace("d", "e")
    d = Decimal(s)
    if not d.is_finite():
        raise ValueError(f"Non-finite time token {raw_tok!r}")
    val = Fraction(d)
    if "." not in s and "E" not in s and "e" not in s:
        return val, val
    exp = d.as_tuple().exponent
    if not isinstance(exp, int):
        raise ValueError(f"Non-finite time token {raw_tok!r}")
    half_ulp = Fraction(1, 2) * (Fraction(10) ** exp)
    return val - half_ulp, val + half_ulp


def _times_match_printed_tokens(dat_tok: str, sta_tok: str) -> bool:
    """Verify rounding intervals of printed .dat and .sta TOT TIME tokens intersect (zero fixed abs floor)."""
    lo1, hi1 = _printed_token_interval(dat_tok)
    lo2, hi2 = _printed_token_interval(sta_tok)
    return max(lo1, lo2) <= min(hi1, hi2)


def _parse_ccx_displacements_with_ids(
    dat_path: Path,
    *,
    inp_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Parse final-snapshot nodal displacements AND exact node IDs per set from a CalculiX .dat file.

    F1 / R3-01 / R3-02 hardening:
    - Never silently truncate a displacement block on a malformed/corrupted nodal line (e.g. Fortran '*****').
    - Reject duplicate or non-positive node IDs inside any displacement block.
    - Verify the final displacement snapshot matches the latest step/increment/time in .dat AND
      the final converged (step, increment, time) in the sibling .sta file (when present).
    - When sibling/explicit .inp defines an NSET present in the final displacement snapshot, verify
      exact node-ID set equality (`parsed_node_ids == expected_inp_nset_ids`).
    """
    step = 0
    inc = 0
    latest_step_inc: tuple[int, int] = (0, 0)
    latest_output_key: tuple[int, int, str] | None = None
    blocks: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    with dat_path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            s = raw.strip()
            m_st = _CCX_STEP_RE.match(raw)
            if m_st:
                step = int(m_st.group(1))
                inc = 0
                if (step, inc) > latest_step_inc:
                    latest_step_inc = (step, inc)
                cur = None
                continue
            m_in = _CCX_INC_RE.match(raw)
            if m_in:
                inc = int(m_in.group(1))
                if (step, inc) > latest_step_inc:
                    latest_step_inc = (step, inc)
                cur = None
                continue
            m_dh = _CCX_DISP_HDR_RE.match(raw)
            if m_dh:
                raw_t_tok = m_dh.group(2).strip()
                tm_pair = extract_solver._try_parse_exact_time(raw_t_tok)
                if tm_pair is None:
                    raise ValueError(
                        f"Malformed/non-finite timestamp in CalculiX displacement header at {dat_path.name}:{lineno}"
                    )
                t_dec = Decimal(raw_t_tok.replace("D", "E").replace("d", "e"))
                latest_output_key = (step, inc, tm_pair[1])
                cur = {
                    "step": step,
                    "increment": inc,
                    "time_key": tm_pair[1],
                    "time_dec": t_dec,
                    "time_tok": raw_t_tok,
                    "set": m_dh.group(1),
                    "nodes": [],
                    "node_ids": set(),
                    "line": lineno,
                }
                blocks.append(cur)
                continue

            m_any = _CCX_ANY_OUTPUT_HDR_RE.match(raw)
            if m_any:
                tm_pair_any = extract_solver._try_parse_exact_time(m_any.group(1))
                if tm_pair_any is not None:
                    latest_output_key = (step, inc, tm_pair_any[1])
                cur = None
                continue

            if _CCX_NON_NODAL_SECTION_RE.match(raw):
                cur = None
                continue

            if cur is None:
                continue
            if not s:
                continue
            parts = s.split()
            if len(parts) == 4 and parts[0].isdigit():
                nid = int(parts[0])
                if nid <= 0:
                    raise ValueError(
                        f"Non-positive node ID {nid} in CalculiX displacement row at {dat_path.name}:{lineno}"
                    )
                if nid in cur["node_ids"]:
                    raise ValueError(
                        f"Duplicate node ID {nid} in CalculiX displacement block for set {cur['set']!r} "
                        f"at {dat_path.name}:{lineno}"
                    )
                vx = _parse_exact_decimal_fraction(parts[1])
                vy = _parse_exact_decimal_fraction(parts[2])
                vz = _parse_exact_decimal_fraction(parts[3])
                if vx is None or vy is None or vz is None:
                    raise ValueError(
                        f"Malformed or non-finite displacement value at {dat_path.name}:{lineno}: {s!r}"
                    )
                cur["node_ids"].add(nid)
                cur["nodes"].append((vx, vy, vz))
            else:
                # F1: NEVER silently truncate a CalculiX displacement block on corrupted rows (e.g. '*****')!
                raise ValueError(
                    f"Malformed or truncated CalculiX displacement row in set {cur['set']!r} "
                    f"at {dat_path.name}:{lineno}: {s!r}"
                )

    if not blocks:
        raise ValueError(f"No displacement blocks found in CalculiX output: {dat_path}")

    final_key = (blocks[-1]["step"], blocks[-1]["increment"], blocks[-1]["time_key"])
    final_step_inc = (blocks[-1]["step"], blocks[-1]["increment"])
    final_time_tok: str = blocks[-1]["time_tok"]

    if latest_step_inc > final_step_inc:
        raise ValueError(
            f"Stale CalculiX displacement snapshot {final_step_inc}: later step/increment "
            f"{latest_step_inc} in {dat_path.name} has no displacement table"
        )
    if latest_output_key is not None and latest_output_key != final_key:
        raise ValueError(
            f"Stale CalculiX displacement snapshot {final_key}: later output header "
            f"{latest_output_key} in {dat_path.name} has no displacement table"
        )

    # R3-02 / R4-02 (§8.3): verify (step, increment), absence of trailing unconverged cutback,
    # and printed-token rounding-interval overlap strictly against sibling .sta TOT TIME!
    sta_path = dat_path.with_suffix(".sta")
    if sta_path.is_file():
        sta_info = extract_solver._parse_ccx_sta(sta_path)
        if sta_info.get("parse_errors", 0) > 0:
            raise ValueError(
                f"Corrupted/incomplete sibling .sta file {sta_path.name}: {sta_info.get('parse_diagnostics')}"
            )
        if sta_info.get("trailing_unconverged"):
            raise ValueError(
                f"Sibling .sta file {sta_path.name} ends with an unconverged cutback attempt (U)"
            )
        sta_incs = sta_info.get("increments") or []
        if not sta_incs:
            raise ValueError(
                f"Sibling .sta file {sta_path.name} has no converged increments to match displacement snapshot"
            )
        sta_last_rec = sta_incs[-1]
        sta_last = (int(sta_last_rec["step"]), int(sta_last_rec["increment"]))
        if final_step_inc != sta_last:
            raise ValueError(
                f"Stale CalculiX displacement snapshot {final_step_inc}: sibling .sta final "
                f"converged (step, increment) is {sta_last} without matching U output"
            )
        sta_tot_tok = str(sta_last_rec["total_time_str"])
        if not _times_match_printed_tokens(final_time_tok, sta_tot_tok):
            raise ValueError(
                f"CalculiX .dat displacement time ({final_time_tok}) mismatches sibling .sta final "
                f"TOT TIME ({sta_tot_tok}) by rounding-interval check"
            )

    eff_inp = inp_path if inp_path is not None else dat_path.with_suffix(".inp")
    inp_nsets = _parse_ccx_inp_nsets(eff_inp) if (eff_inp is not None and eff_inp.is_file()) else None

    scoped = [b for b in blocks if (b["step"], b["increment"], b["time_key"]) == final_key]
    by_set: dict[str, dict[str, Any]] = {}
    for b in scoped:
        sname = str(b["set"])
        if sname in by_set:
            raise ValueError(
                f"Duplicate displacement block for set {sname!r} in final snapshot {final_key} of {dat_path.name}"
            )
        if not b["nodes"]:
            raise ValueError(f"Empty displacement block for set {sname!r} in {dat_path.name}:{b['line']}")
        if inp_nsets is not None:
            exp_ids = inp_nsets.get(sname.strip().upper())
            if exp_ids is not None and b["node_ids"] != exp_ids:
                missing = sorted(exp_ids - b["node_ids"])[:10]
                foreign = sorted(b["node_ids"] - exp_ids)[:10]
                raise ValueError(
                    f"Incomplete/corrupted CalculiX NSET {sname!r} in {dat_path.name}: "
                    f"parsed {len(b['node_ids'])} nodes vs expected {len(exp_ids)} from {eff_inp.name} "
                    f"(missing={missing}, foreign={foreign})"
                )
        by_set[sname] = {
            "nodes": b["nodes"],
            "node_ids": b["node_ids"],
            "time_dec": b["time_dec"],
        }
    return by_set


def _parse_ccx_displacements(
    dat_path: Path,
    *,
    inp_path: Path | None = None,
) -> dict[str, list[tuple[Fraction, Fraction, Fraction]]]:
    """Parse final-snapshot nodal displacements per set from a CalculiX .dat file."""
    detailed = _parse_ccx_displacements_with_ids(dat_path, inp_path=inp_path)
    return {k: v["nodes"] for k, v in detailed.items()}


def _parse_mapdl_displacements(out_path: Path) -> dict[str, list[tuple[Fraction, Fraction, Fraction]]]:
    """Parse final-snapshot nodal displacements (`PRINT U` / `PRNSOL,U`) from a MAPDL .out file.

    F1 hardening:
    - Never silently truncate on Fortran overflow / corrupted nodal lines inside a displacement table.
    - Verify the final load step/substep/time in .out actually has displacement tables (reject stale U).
    """
    cur_step: int | None = None
    cur_substep: int | None = None
    cur_time_key: str | None = None
    cur_tag = "ALL"
    in_u_block = False
    in_table = False
    blocks: list[dict[str, Any]] = []
    cur_blk: dict[str, Any] | None = None

    with out_path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            s = raw.strip()
            m_cm = _MAPDL_CMSEL_RE.search(raw)
            if m_cm:
                tag = m_cm.group(1) or m_cm.group(2) or m_cm.group(3)
                if tag:
                    cur_tag = tag.strip()
                in_table = False
                cur_blk = None

            m_step = extract_solver._MAPDL_STEP_SUBSTEP_RE.search(raw)
            m_sub_only = extract_solver._MAPDL_SUBSTEP_ONLY_RE.search(raw) if not m_step else None
            m_time = (
                extract_solver._MAPDL_INLINE_TIME_RE.search(raw)
                if (m_step or m_sub_only)
                else extract_solver._MAPDL_SOL_TIME_RE.search(raw)
            )
            if m_time and extract_solver._MAPDL_WALLCLOCK_TOK_RE.fullmatch(m_time.group(1)):
                m_time = None
            if m_step:
                cur_step = int(m_step.group(1))
                cur_substep = int(m_step.group(2)) if m_step.group(2) is not None else None
                cur_time_key = None
                if m_time:
                    tp = extract_solver._try_parse_exact_time(m_time.group(1))
                    if tp is None:
                        raise ValueError(f"Malformed MAPDL TIME at {out_path.name}:{lineno}")
                    cur_time_key = tp[1]
                in_table = False
                cur_blk = None
            elif m_sub_only:
                cur_substep = int(m_sub_only.group(1))
                if m_time:
                    tp = extract_solver._try_parse_exact_time(m_time.group(1))
                    if tp is None:
                        raise ValueError(f"Malformed MAPDL TIME at {out_path.name}:{lineno}")
                    cur_time_key = tp[1]
                in_table = False
                cur_blk = None
            elif m_time:
                tp = extract_solver._try_parse_exact_time(m_time.group(1))
                if tp is None:
                    raise ValueError(f"Malformed MAPDL TIME at {out_path.name}:{lineno}")
                cur_time_key = tp[1]

            if _MAPDL_PRINT_U_RE.search(raw):
                in_u_block = True
                in_table = False
                cur_blk = None
                continue

            if in_u_block and _MAPDL_NODE_HDR_RE.match(raw):
                in_table = True
                cur_blk = {
                    "step": cur_step,
                    "increment": cur_substep,
                    "time_key": cur_time_key,
                    "set": cur_tag,
                    "nodes": [],
                    "node_ids": set(),
                    "line": lineno,
                }
                blocks.append(cur_blk)
                continue

            if in_table and cur_blk is not None:
                if not s:
                    continue
                up = s.upper()
                parts = s.split()
                if len(parts) >= 4 and parts[0].isdigit():
                    nid = int(parts[0])
                    if nid <= 0 or nid in cur_blk["node_ids"]:
                        raise ValueError(
                            f"Invalid/duplicate MAPDL node ID {nid} in set {cur_blk['set']!r} "
                            f"at {out_path.name}:{lineno}"
                        )
                    vx = _parse_exact_decimal_fraction(parts[1])
                    vy = _parse_exact_decimal_fraction(parts[2])
                    vz = _parse_exact_decimal_fraction(parts[3])
                    if vx is None or vy is None or vz is None:
                        raise ValueError(
                            f"Malformed or non-finite MAPDL displacement at {out_path.name}:{lineno}: {s!r}"
                        )
                    cur_blk["node_ids"].add(nid)
                    cur_blk["nodes"].append((vx, vy, vz))
                elif parts and set(parts[0]) == {"*"} and len(parts) >= 4 and any(
                    _parse_exact_decimal_fraction(tok) is not None for tok in parts[1:4]
                ):
                    raise ValueError(
                        f"Corrupted/overflowed MAPDL displacement row at {out_path.name}:{lineno}: {s!r}"
                    )
                elif up.startswith((
                    "MAXIMUM", "MINIMUM", "VALUE", "PRINT ", "PRNSOL", "CMSEL",
                    "RUN COMPLETED", "FINISH", "/EXIT", "NUMBER OF ", "*****",
                )):
                    in_table = False
                    cur_blk = None
                    continue
                else:
                    raise ValueError(
                        f"Malformed MAPDL displacement row in set {cur_blk['set']!r} "
                        f"at {out_path.name}:{lineno}: {s!r}"
                    )

    if not blocks:
        raise ValueError(f"No MAPDL displacement blocks (`PRINT U` / `PRNSOL,U`) found in: {out_path}")

    final_key = (blocks[-1]["step"], blocks[-1]["increment"], blocks[-1]["time_key"])
    latest_epoch = (cur_step, cur_substep, cur_time_key)
    if latest_epoch != final_key:
        raise ValueError(
            f"Stale MAPDL displacement snapshot {final_key}: final load step/substep/time "
            f"{latest_epoch} in {out_path.name} has no displacement table"
        )

    scoped = [b for b in blocks if (b["step"], b["increment"], b["time_key"]) == final_key]
    by_set: dict[str, list[tuple[Fraction, Fraction, Fraction]]] = {}
    for b in scoped:
        sname = str(b["set"])
        if not b["nodes"]:
            raise ValueError(f"Empty MAPDL displacement block for set {sname!r} in {out_path.name}:{b['line']}")
        if sname in by_set:
            raise ValueError(
                f"Duplicate MAPDL displacement block for set {sname!r} in final snapshot {final_key}"
            )
        by_set[sname] = b["nodes"]
    return by_set


def _lookup_nset(
    by_set: Mapping[str, list[tuple[Fraction, Fraction, Fraction]]],
    requested: str,
    path_name: str,
) -> tuple[str, list[tuple[Fraction, Fraction, Fraction]]]:
    if requested in by_set:
        return requested, by_set[requested]
    low = requested.strip().lower()
    matches = [k for k in by_set if k.strip().lower() == low]
    if len(matches) == 1:
        return matches[0], by_set[matches[0]]
    if len(matches) > 1:
        raise ValueError(f"Ambiguous case-insensitive match for nset {requested!r} in {path_name}: {matches}")
    raise ValueError(
        f"Requested node set {requested!r} not found in final displacement snapshot of {path_name}; "
        f"available={sorted(by_set.keys())}"
    )


def _compute_closure_detail(
    nodes_a: Sequence[tuple[Fraction, Fraction, Fraction]],
    nodes_b: Sequence[tuple[Fraction, Fraction, Fraction]],
    *,
    length_to_um: Fraction,
    closure_mode: str,
    axis: str | None = None,
    normal: tuple[Fraction, Fraction, Fraction] | None = None,
) -> tuple[int, Decimal]:
    """Compute `(conservative_closure_um, raw_closure_in_solver_length_units)`."""
    if not nodes_a or not nodes_b:
        raise ValueError("Nodal displacement sets A and B must both be non-empty")
    if closure_mode not in ALLOWED_CLOSURE_MODES:
        raise ValueError(
            f"closure_mode must be one of {ALLOWED_CLOSURE_MODES}; got {closure_mode!r}"
        )

    if closure_mode == "directional":
        if normal is not None and axis is not None:
            raise ValueError("specify either axis or normal for directional closure_mode, not both")
        if normal is not None:
            nx, ny, nz = normal
        elif axis is not None:
            ax = axis.strip().lower()
            axis_map = {
                "x": (Fraction(1), Fraction(0), Fraction(0)),
                "+x": (Fraction(1), Fraction(0), Fraction(0)),
                "-x": (Fraction(-1), Fraction(0), Fraction(0)),
                "y": (Fraction(0), Fraction(1), Fraction(0)),
                "+y": (Fraction(0), Fraction(1), Fraction(0)),
                "-y": (Fraction(0), Fraction(-1), Fraction(0)),
                "z": (Fraction(0), Fraction(0), Fraction(1)),
                "+z": (Fraction(0), Fraction(0), Fraction(1)),
                "-z": (Fraction(0), Fraction(0), Fraction(-1)),
            }
            if ax not in axis_map:
                raise ValueError(f"axis must be x, y, or z (optional +/-); got {axis!r}")
            nx, ny, nz = axis_map[ax]
        else:
            raise ValueError("directional closure_mode requires axis ('x'|'y'|'z') or normal (nx, ny, nz)")

        norm_sq = nx * nx + ny * ny + nz * nz
        if norm_sq <= 0:
            raise ValueError("normal vector must be non-zero")
        max_a_len = max(ux * nx + uy * ny + uz * nz for ux, uy, uz in nodes_a)
        min_b_len = min(ux * nx + uy * ny + uz * nz for ux, uy, uz in nodes_b)
        raw_len = max_a_len - min_b_len
        if raw_len <= 0:
            return 0, Decimal(0)
        with localcontext() as ctx:
            ctx.prec = 50
            d_raw = Decimal(raw_len.numerator) / Decimal(raw_len.denominator)
            if norm_sq == 1:
                return _ceil_fraction(raw_len * length_to_um), d_raw
            d_norm = (Decimal(norm_sq.numerator) / Decimal(norm_sq.denominator)).sqrt()
            scaled = raw_len * length_to_um
            return _ceil_sqrt_fraction((scaled * scaled) / norm_sq), d_raw / d_norm

    if axis is not None or normal is not None:
        raise ValueError(f"axis/normal are only valid for closure_mode='directional', not {closure_mode!r}")

    scale_sq = length_to_um * length_to_um
    if closure_mode == "radial_xy":
        a_sq_len = max(ux * ux + uy * uy for ux, uy, _ in nodes_a)
        b_sq_len = max(ux * ux + uy * uy for ux, uy, _ in nodes_b)
    elif closure_mode == "radial_xz":
        a_sq_len = max(ux * ux + uz * uz for ux, _, uz in nodes_a)
        b_sq_len = max(ux * ux + uz * uz for ux, _, uz in nodes_b)
    elif closure_mode == "radial_yz":
        a_sq_len = max(uy * uy + uz * uz for _, uy, uz in nodes_a)
        b_sq_len = max(uy * uy + uz * uz for _, uy, uz in nodes_b)
    else:
        # omnidirectional: strict triangle-inequality upper bound max||u_A|| + max||u_B||
        a_sq_len = max(ux * ux + uy * uy + uz * uz for ux, uy, uz in nodes_a)
        b_sq_len = max(ux * ux + uy * uy + uz * uz for ux, uy, uz in nodes_b)

    with localcontext() as ctx:
        ctx.prec = 50
        da = (Decimal(a_sq_len.numerator) / Decimal(a_sq_len.denominator)).sqrt() if a_sq_len > 0 else Decimal(0)
        db = (Decimal(b_sq_len.numerator) / Decimal(b_sq_len.denominator)).sqrt() if b_sq_len > 0 else Decimal(0)
        raw_dec = da + db
    return _ceil_sum_of_sqrts(a_sq_len * scale_sq, b_sq_len * scale_sq), raw_dec


def _compute_closure_um(
    nodes_a: Sequence[tuple[Fraction, Fraction, Fraction]],
    nodes_b: Sequence[tuple[Fraction, Fraction, Fraction]],
    *,
    length_to_um: Fraction,
    closure_mode: str,
    axis: str | None = None,
    normal: tuple[Fraction, Fraction, Fraction] | None = None,
) -> int:
    """Compute exact conservative integer micrometer gap closure between nodal sets A and B."""
    closure_um, _ = _compute_closure_detail(
        nodes_a,
        nodes_b,
        length_to_um=length_to_um,
        closure_mode=closure_mode,
        axis=axis,
        normal=normal,
    )
    return closure_um


def _parse_normal_vec(raw: str | Sequence[object]) -> tuple[Fraction, Fraction, Fraction]:
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",")]
        if len(parts) != 3:
            raise ValueError(f"normal must have 3 comma-separated numbers 'nx,ny,nz', got {raw!r}")
        vals = [_parse_exact_decimal_fraction(p) for p in parts]
        if any(v is None for v in vals):
            raise ValueError(f"normal contains non-finite/malformed number: {raw!r}")
        return vals[0], vals[1], vals[2]  # type: ignore[return-value]
    if isinstance(raw, Sequence) and len(raw) == 3:
        return (
            units_check._exact_fraction(raw[0], "normal[0]"),
            units_check._exact_fraction(raw[1], "normal[1]"),
            units_check._exact_fraction(raw[2], "normal[2]"),
        )
    raise ValueError("normal must be a 3-component vector or 'nx,ny,nz' string")


def _extract_single_solver_closure(
    solver_path: Path,
    *,
    nset_a: str,
    nset_b: str,
    length_to_um: Fraction,
    closure_mode: str,
    axis: str | None,
    normal: tuple[Fraction, Fraction, Fraction] | None,
    inp_path: Path | None = None,
    solver_b_path: Path | None = None,
) -> tuple[int, Decimal, str, list[str], str, str, dict[str, Any]]:
    """Extract `(closure_um, raw_closure_len, analysis_kind, analysis_kinds, actual_a, actual_b, ev)`."""
    chosen = extract_solver.detect_solver(solver_path)
    ev = extract_solver.extract_solver_evidence(
        solver_path,
        solver=chosen,
        include_siblings=True,
        inp_path=inp_path,
    )
    ak = str(ev["analysis_kind"])
    aks = list(ev["analysis_kinds"])

    if solver_b_path is None and nset_a.strip().upper() == nset_b.strip().upper():
        raise ValueError(
            f"nset_a ({nset_a!r}) and nset_b ({nset_b!r}) must refer to distinct node sets in single-file extraction"
        )

    if chosen == "ccx":
        eff_inp = inp_path if inp_path is not None else solver_path.with_suffix(".inp")
        if eff_inp is None or not eff_inp.is_file():
            raise ValueError(
                f"CalculiX .inp file missing for {solver_path.name}; cannot verify NSET completeness (R3-01)"
            )
        inp_nsets = _parse_ccx_inp_nsets(eff_inp)
        by_set_detail = _parse_ccx_displacements_with_ids(solver_path, inp_path=eff_inp)
        by_set = {k: v["nodes"] for k, v in by_set_detail.items()}
        actual_a, nodes_a = _lookup_nset(by_set, nset_a, solver_path.name)
        exp_a = inp_nsets.get(actual_a.strip().upper())
        if not exp_a:
            raise ValueError(
                f"NSET {actual_a!r} is not defined in {eff_inp.name}; cannot verify nodal completeness (R3-01)"
            )
        if by_set_detail[actual_a]["node_ids"] != exp_a:
            raise ValueError(
                f"CalculiX NSET {actual_a!r} node set mismatch vs {eff_inp.name}: "
                f"missing={sorted(exp_a - by_set_detail[actual_a]['node_ids'])[:10]}, "
                f"foreign={sorted(by_set_detail[actual_a]['node_ids'] - exp_a)[:10]}"
            )
        if solver_b_path is not None:
            eff_inp_b = solver_b_path.with_suffix(".inp")
            by_set_b_detail = _parse_ccx_displacements_with_ids(
                solver_b_path, inp_path=eff_inp_b if eff_inp_b.is_file() else None
            )
            by_set_b = {k: v["nodes"] for k, v in by_set_b_detail.items()}
            actual_b, nodes_b = _lookup_nset(by_set_b, nset_b, solver_b_path.name)
            if eff_inp_b.is_file():
                inp_nsets_b = _parse_ccx_inp_nsets(eff_inp_b)
                exp_b_2 = inp_nsets_b.get(actual_b.strip().upper())
                if not exp_b_2 or by_set_b_detail[actual_b]["node_ids"] != exp_b_2:
                    raise ValueError(f"CalculiX NSET {actual_b!r} incomplete vs {eff_inp_b.name} (R3-01)")
        else:
            actual_b, nodes_b = _lookup_nset(by_set, nset_b, solver_path.name)
            if actual_a.strip().upper() == actual_b.strip().upper():
                raise ValueError(
                    f"Resolved nset_a ({actual_a!r}) and nset_b ({actual_b!r}) refer to the same node set"
                )
            exp_b = inp_nsets.get(actual_b.strip().upper())
            if not exp_b:
                raise ValueError(
                    f"NSET {actual_b!r} is not defined in {eff_inp.name}; cannot verify nodal completeness (R3-01)"
                )
            if by_set_detail[actual_b]["node_ids"] != exp_b:
                raise ValueError(
                    f"CalculiX NSET {actual_b!r} node set mismatch vs {eff_inp.name}: "
                    f"missing={sorted(exp_b - by_set_detail[actual_b]['node_ids'])[:10]}, "
                    f"foreign={sorted(by_set_detail[actual_b]['node_ids'] - exp_b)[:10]}"
                )
    elif chosen == "mapdl":
        by_set_a = _parse_mapdl_displacements(solver_path)
        actual_a, nodes_a = _lookup_nset(by_set_a, nset_a, solver_path.name)
        if solver_b_path is not None:
            by_set_b = _parse_mapdl_displacements(solver_b_path)
            actual_b, nodes_b = _lookup_nset(by_set_b, nset_b, solver_b_path.name)
        else:
            actual_b, nodes_b = _lookup_nset(by_set_a, nset_b, solver_path.name)
            if actual_a.strip().upper() == actual_b.strip().upper():
                raise ValueError(
                    f"Resolved nset_a ({actual_a!r}) and nset_b ({actual_b!r}) refer to the same node set"
                )
    else:
        raise ValueError(f"Unsupported solver kind {chosen!r} for {solver_path}")

    closure_um, raw_closure_len = _compute_closure_detail(
        nodes_a,
        nodes_b,
        length_to_um=length_to_um,
        closure_mode=closure_mode,
        axis=axis,
        normal=normal,
    )
    return closure_um, raw_closure_len, ak, aks, actual_a, actual_b, ev


def _reject_nonfinite_json_constant(tok: str) -> Any:
    raise ValueError(f"Non-finite JSON constant {tok!r} in GCI report")


def _as_finite_decimal(val: object) -> Decimal | None:
    if val is None or isinstance(val, bool) or not isinstance(val, (int, Decimal)):
        return None
    d = Decimal(val) if isinstance(val, int) else val
    return d if d.is_finite() else None


def _extract_unit_system_strict(obj: Mapping[str, Any], label: str) -> str | None:
    """R4-04 / §8.5: check BOTH `unit_system` and `unitSystem`, canonicalize, and fail closed on conflict."""
    found: list[tuple[str, str]] = []
    for key in ("unit_system", "unitSystem"):
        if key in obj and obj[key] is not None:
            canon = _canonicalize_unit_system(obj[key], f"{label}.{key}")
            found.append((key, canon))
    if not found:
        return None
    first_key, first_val = found[0]
    for key, val in found[1:]:
        if val != first_val:
            raise ValueError(
                f"Conflicting unit system aliases in {label}: {first_key}={first_val!r} != {key}={val!r}"
            )
    return first_val


def _parse_gci_primary_decimal(
    data: Mapping[str, Any],
    key: str,
    blockers: list[str],
) -> Decimal | None:
    """Read primary numeric GCI field `key` alongside optional authoritative lossless `{key}_str` (R4-03 / R5-02 / §9.5).

    - Rejects missing numeric `key` even if `{key}_str` is present.
    - When `{key}_str` is present, it is ALWAYS authoritative (no mantissa-length heuristic!).
    - Numeric `{key}` MUST equal either exact `{key}_str` OR its float64 projection `Decimal(str(float(d_str)))`;
      any other divergence records a conflict blocker (DIAGNOSTIC).
    """
    str_key = f"{key}_str"
    has_num = key in data and data[key] is not None
    has_str = str_key in data and data[str_key] is not None
    if not has_num:
        if has_str:
            blockers.append(f"gci_report missing numeric {key!r} while {str_key!r} is present")
        return None
    d_num = _as_finite_decimal(data[key])
    if d_num is None:
        blockers.append(f"gci_report field {key!r} is non-finite or non-numeric: {data[key]!r}")
        return None
    if not has_str:
        return d_num
    raw_s = data[str_key]
    if not isinstance(raw_s, str) or not raw_s.strip():
        blockers.append(f"gci_report field {str_key!r} must be a non-empty decimal string")
        return d_num
    try:
        d_str = Decimal(raw_s.strip().replace("D", "E").replace("d", "e"))
    except InvalidOperation:
        blockers.append(f"gci_report field {str_key!r} is not a valid decimal: {raw_s!r}")
        return d_num
    if not d_str.is_finite():
        blockers.append(f"gci_report field {str_key!r} is non-finite: {raw_s!r}")
        return d_num
    f_str = float(d_str)
    if not math.isfinite(f_str):
        blockers.append(f"gci_report field {str_key!r} overflows float64: {raw_s!r}")
        return d_str
    proj_dec = Decimal(str(f_str))
    if d_num != d_str and d_num != proj_dec:
        blockers.append(
            f"gci_report {key}={d_num} conflicts with authoritative {str_key}={d_str} "
            f"(float64 projection={proj_dec})"
        )
    return d_str


def _exact_or_certified_gci_abs_um_ceil(
    h1: Decimal,
    f1: Decimal,
    h2: Decimal,
    f2: Decimal,
    h3: Decimal,
    f3: Decimal,
    fs: Decimal,
    length_to_um: Fraction,
) -> tuple[int, Decimal]:
    """Compute exact (uniform r21==r32) or certified 80-digit upper-bound (general r) GCI_fine_abs (R4-03 / R5-10 / §9.1).

    Returns `(u_num_um_ceil, gci_fine_abs_upper_decimal)`.
    """
    fh1, fh2, fh3 = Fraction(h1), Fraction(h2), Fraction(h3)
    ff1, ff2, ff3 = Fraction(f1), Fraction(f2), Fraction(f3)
    ffs = Fraction(fs)
    fe21 = ff2 - ff1
    fe32 = ff3 - ff2
    r21_q = fh2 / fh1
    r32_q = fh3 / fh2

    # Case 1: exact uniform refinement ratio r21 == r32 -> exact rational closed form!
    # GCI_fine_abs = Fs * (f2 - f1)^2 / (|f3 - f2| - |f2 - f1|)
    if r21_q == r32_q:
        denom_q = abs(fe32) - abs(fe21)
        if denom_q <= 0 or fe21 == 0 or (fe21 > 0) != (fe32 > 0):
            raise ValueError("Uniform-ratio GCI triplet is not monotonically convergent")
        gci_q = ffs * (fe21 * fe21) / denom_q
        u_um = _ceil_fraction(gci_q * length_to_um)
        with localcontext() as ctx:
            ctx.prec = 80
            ctx.rounding = ROUND_CEILING
            gci_dec = Decimal(gci_q.numerator) / Decimal(gci_q.denominator)
        return u_um, gci_dec

    # Case 2: general non-uniform ratio (BOTH r32 < r21 and r32 > r21) -> solve exact Celik/Roache
    # equation in 80-digit Decimal, certify a strict lower bound p_lo <= p* using the exact
    # strictly-increasing Celik residual F(p) = r21^p * (r32^p - 1)/(r21^p - 1) - |e32/e21| <= 0
    # with directed rounding, then evaluate GCI(p_lo) = Fs * |e21| / (r21^p_lo - 1) with ROUND_CEILING!
    with localcontext() as ctx:
        ctx.prec = 80
        de21 = abs(f2 - f1)
        de32 = abs(f3 - f2)
        if de21 <= 0 or de32 <= 0 or ((f2 - f1) > 0) != ((f3 - f2) > 0):
            raise ValueError("Non-uniform GCI triplet is not monotonically convergent")
        dr21 = h2 / h1
        dr32 = h3 / h2
        lnr21 = dr21.ln()
        lnr32 = dr32.ln()
        ratio_e = de32 / de21
        p = (ratio_e.ln()) / lnr21
        converged = False
        for _ in range(200):
            r21p = (p * lnr21).exp()
            r32p = (p * lnr32).exp()
            if r21p <= 1 or r32p <= 1:
                raise ValueError("Non-uniform GCI order iteration left p > 0 domain")
            q_val = ((r21p - Decimal(1)) / (r32p - Decimal(1))).ln()
            p_next = (ratio_e.ln() + q_val) / lnr21
            if abs(p_next - p) <= Decimal("1e-65") * max(Decimal(1), abs(p_next)):
                p = p_next
                converged = True
                break
            p = p_next
        if not converged or p <= 0:
            raise ValueError("Non-uniform GCI failed to converge to a positive order p")

        # Directed-rounding brackets for lnr21, lnr32, and ratio_e = |e32|/|e21|.
        with localcontext() as ctx_lo:
            ctx_lo.prec = 80
            ctx_lo.rounding = ROUND_FLOOR
            dr21_lo = h2 / h1
            lnr21_lo = dr21_lo.ln()
            ratio_e_lo = de32 / de21
        with localcontext() as ctx_hi:
            ctx_hi.prec = 80
            ctx_hi.rounding = ROUND_CEILING
            dr21_hi = h2 / h1
            dr32_hi = h3 / h2
            lnr21_hi = dr21_hi.ln()
            lnr32_hi = dr32_hi.ln()

        # F(p) = r21^p * (r32^p - 1)/(r21^p - 1) - |e32/e21| is STRICTLY INCREASING for ALL p > 0
        # whenever r21 > 1 and r32 > 1 (both r32 < r21 and r32 > r21!).
        # Certifying upper_bound(r21^p_lo * (r32^p_lo - 1)/(r21^p_lo - 1)) <= lower_bound(|e32/e21|)
        # guarantees F(p_lo) <= 0 => p_lo <= p* => GCI(p*) <= GCI(p_lo)!
        step_eps = Decimal("1e-50") * max(Decimal(1), p)
        p_lo = p - step_eps
        denom_lo = Decimal(0)
        for _ in range(25):
            if p_lo <= 0:
                raise ValueError("Could not certify positive lower bound p_lo on observed order")
            with localcontext() as ctx_lo:
                ctx_lo.prec = 80
                ctx_lo.rounding = ROUND_FLOOR
                r21p_lo = (p_lo * lnr21_lo).exp()
                denom_lo = r21p_lo - Decimal(1)
            if denom_lo <= 0:
                raise ValueError("Non-positive denominator in certified GCI bound")
            with localcontext() as ctx_hi:
                ctx_hi.prec = 80
                ctx_hi.rounding = ROUND_CEILING
                r21p_hi = (p_lo * lnr21_hi).exp()
                r32p_hi = (p_lo * lnr32_hi).exp()
                lhs_upper = (r21p_hi * (r32p_hi - Decimal(1))) / denom_lo
            if lhs_upper <= ratio_e_lo:
                break
            step_eps *= Decimal(10)
            p_lo = p - step_eps
        else:
            raise ValueError("Failed to certify lower bound p_lo on observed order")

        with localcontext() as ctx_hi:
            ctx_hi.prec = 80
            ctx_hi.rounding = ROUND_CEILING
            gci_upper = (fs * de21) / denom_lo
        u_um = _ceil_fraction(Fraction(gci_upper) * length_to_um)
        return u_um, gci_upper


def _load_gci_uncertainty_um(
    gci_report_path: Path,
    length_to_um: Fraction,
    *,
    expected_cad_sha256: str | None = None,
    expected_mode: str | None = None,
    expected_revision: str | None = None,
    expected_unit_system: str | None = None,
    expected_qoi_value: Decimal | None = None,
) -> tuple[int, bool, str | None]:
    """Read `gci.py --json` report with lossless Decimal parsing and strict F5/F6/Q2/Q11/R3-03/R4-03/R4-04 checks.

    Returns `(u_num_um, gci_passed, blocker_reason)`.
    """
    if not gci_report_path.is_file():
        raise FileNotFoundError(f"GCI report file not found: {gci_report_path}")
    # F6: parse_float=Decimal prevents IEEE-754 rounding loss before exact Fraction ceiling!
    data = json.loads(
        gci_report_path.read_text(encoding="utf-8"),
        parse_float=Decimal,
        parse_constant=_reject_nonfinite_json_constant,
    )
    if not isinstance(data, Mapping):
        raise ValueError("GCI report JSON must be an object")

    dec_abs = _as_finite_decimal(data.get("gci_fine_abs"))
    if dec_abs is None or dec_abs < 0:
        return 0, False, f"gci_report missing valid finite non-negative gci_fine_abs (got {data.get('gci_fine_abs')!r})"
    u_frac = Fraction(dec_abs) * length_to_um
    u_um = _ceil_fraction(u_frac)

    # F3 / R4-04 (§8.5): check BOTH unit_system and unitSystem at top-level AND in triad_envelope!
    env = data.get("triad_envelope")
    top_us = _extract_unit_system_strict(data, "gci_report")
    env_us = _extract_unit_system_strict(env, "gci_report.triad_envelope") if isinstance(env, Mapping) else None
    if top_us is not None and env_us is not None and top_us != env_us:
        raise ValueError(
            f"GCI report top-level unit_system ({top_us!r}) conflicts with triad_envelope ({env_us!r})"
        )
    gci_us = top_us or env_us
    if gci_us is not None and expected_unit_system is not None and gci_us != expected_unit_system:
        raise ValueError(
            f"GCI report unit_system ({gci_us!r}) mismatches expected unit_system ({expected_unit_system!r})"
        )

    # F5 / Q11: QUALIFIED requires a complete, valid triad_envelope.v1 (bare JSON stays DIAGNOSTIC).
    if not isinstance(env, Mapping):
        return u_um, False, "gci_report missing required triad_envelope.v1 for QUALIFIED"
    if env.get("schema") != units_check.TRIAD_ENVELOPE_SCHEMA:
        return u_um, False, f"gci_report triad_envelope.schema invalid: {env.get('schema')!r}"
    if env.get("tool") != units_check.TOOL_NAME or env.get("check_type") != "gci_convergence":
        raise ValueError(
            f"GCI report triad_envelope has invalid tool/check_type: "
            f"{env.get('tool')!r}/{env.get('check_type')!r}"
        )
    env_tv = env.get("tool_version")
    if not isinstance(env_tv, str) or not env_tv.strip() or env_tv != env_tv.strip():
        return u_um, False, f"gci_report triad_envelope.tool_version invalid: {env_tv!r}"
    units_check.validate_sha256(env.get("input_sha256"), "gci_report.triad_envelope.input_sha256", allow_none=False)

    blockers: list[str] = []

    # Q11: strictly validate triad_envelope.cad_sha256, revision, modes_checked, checked_items, skipped_checks.
    if "cad_sha256" not in env:
        blockers.append("gci_report triad_envelope missing required field 'cad_sha256'")
    else:
        env_cad = env["cad_sha256"]
        if env_cad is None:
            if expected_cad_sha256 is not None:
                blockers.append("gci_report triad_envelope.cad_sha256 is null (unbound to CAD)")
        else:
            norm_env_cad = units_check.validate_sha256(str(env_cad), "gci_report.cad_sha256")
            if expected_cad_sha256 is not None and norm_env_cad != expected_cad_sha256:
                raise ValueError(
                    f"GCI report cad_sha256 ({norm_env_cad[:12]}...) mismatches expected cad_sha256 ({expected_cad_sha256[:12]}...)"
                )

    if "revision" not in env:
        blockers.append("gci_report triad_envelope missing required field 'revision'")
    else:
        env_rev = env["revision"]
        if env_rev is None:
            if expected_revision is not None:
                blockers.append("gci_report triad_envelope.revision is null (unbound to revision)")
        elif not isinstance(env_rev, str) or not env_rev.strip() or env_rev != env_rev.strip():
            blockers.append(f"gci_report triad_envelope.revision invalid: {env_rev!r}")
        elif expected_revision is not None and env_rev != expected_revision.strip():
            blockers.append(
                f"gci_report revision ({env_rev!r}) mismatches clearance revision ({expected_revision.strip()!r})"
            )

    if "modes_checked" not in env or not isinstance(env["modes_checked"], list) or not env["modes_checked"]:
        blockers.append("gci_report triad_envelope.modes_checked must be a non-empty list of mode names")
    else:
        raw_modes = env["modes_checked"]
        if any(not isinstance(m, str) or not m.strip() or m != m.strip() for m in raw_modes):
            blockers.append(f"gci_report triad_envelope.modes_checked contains invalid entries: {raw_modes!r}")
        elif len(raw_modes) != len(set(raw_modes)):
            blockers.append("gci_report triad_envelope.modes_checked contains duplicates")
        elif expected_mode is not None and expected_mode.strip() not in raw_modes:
            blockers.append(
                f"gci_report modes_checked ({raw_modes!r}) does not include mode ({expected_mode.strip()!r})"
            )

    env_checked = env.get("checked_items")
    checked_set: set[str] = set()
    if not isinstance(env_checked, list) or not env_checked:
        blockers.append("gci_report triad_envelope.checked_items must be a non-empty list")
    elif any(not isinstance(x, str) or not x.strip() or x != x.strip() for x in env_checked):
        blockers.append(f"gci_report triad_envelope.checked_items contains non-string/invalid items: {env_checked!r}")
    elif len(env_checked) != len(set(env_checked)):
        blockers.append("gci_report triad_envelope.checked_items contains duplicates")
    else:
        checked_set = set(env_checked)
        unknown_chk = sorted(checked_set - _GCI_CANONICAL_CHECKS)
        if unknown_chk:
            blockers.append(f"gci_report triad_envelope.checked_items has non-canonical items: {unknown_chk}")
        missing_base = sorted(_GCI_BASE_REQUIRED_CHECKS - checked_set)
        if missing_base:
            blockers.append(f"gci_report triad_envelope.checked_items missing required GCI checks: {missing_base}")
        if not (checked_set & {"abs_tol_band", "relative_gci_band"}):
            blockers.append("gci_report triad_envelope.checked_items missing band check (abs_tol_band/relative_gci_band)")
        if not (checked_set & {"formal_order_corroboration", "four_grid_corroboration"}):
            blockers.append("gci_report triad_envelope.checked_items missing order corroboration check")

    if "skipped_checks" in env:
        env_skipped = env["skipped_checks"]
        if not isinstance(env_skipped, list) or any(
            not isinstance(x, str) or not x.strip() or x != x.strip() for x in env_skipped
        ):
            blockers.append(f"gci_report triad_envelope.skipped_checks invalid: {env_skipped!r}")
        else:
            skipped_set = set(env_skipped)
            unknown_skip = sorted(skipped_set - _GCI_CANONICAL_CHECKS)
            if unknown_skip:
                blockers.append(f"gci_report triad_envelope.skipped_checks has non-canonical items: {unknown_skip}")
            overlap = sorted(checked_set & skipped_set)
            if overlap:
                blockers.append(f"gci_report triad_envelope checked/skipped overlap: {overlap}")

    if data.get("valid") is not True:
        blockers.append(f"gci_report valid={data.get('valid')!r} (must be True)")

    ok_statuses = {"PASS", "QUALIFIED"}
    env_status = env.get("status")
    top_status = data.get("status")
    if env_status not in ok_statuses:
        blockers.append(f"gci_report triad_envelope.status={env_status!r} (must be PASS)")
    if top_status not in ok_statuses:
        blockers.append(f"gci_report status={top_status!r} (must be PASS)")
    if "canonical_status" in data and data["canonical_status"] not in ok_statuses:
        blockers.append(f"gci_report canonical_status={data['canonical_status']!r} conflicts with PASS")
    if "gci_status" in data and data["gci_status"] not in ok_statuses:
        blockers.append(f"gci_report gci_status={data['gci_status']!r} conflicts with PASS")
    if "exit_code" in data and (isinstance(data["exit_code"], bool) or data["exit_code"] != 0):
        blockers.append(f"gci_report exit_code={data['exit_code']!r} (must be 0)")

    # Q2 / R3-03 / R4-03: independently recompute full 3-grid GCI via gci.gci(...) AND exact Fraction /
    #                     80-digit ROUND_CEILING upper bound from lossless primary decimals!
    d_fs = _parse_gci_primary_decimal(data, "Fs", blockers)
    d_r21 = _as_finite_decimal(data.get("r21"))
    d_r32 = _as_finite_decimal(data.get("r32"))
    d_p = _as_finite_decimal(data.get("observed_order_p"))
    d_e21 = _as_finite_decimal(data.get("qoi_change_21_abs"))
    d_h1 = _parse_gci_primary_decimal(data, "h1", blockers)
    d_h2 = _parse_gci_primary_decimal(data, "h2", blockers)
    d_h3 = _parse_gci_primary_decimal(data, "h3", blockers)
    d_f1 = (
        _parse_gci_primary_decimal(data, "f1", blockers)
        if ("f1" in data or "f1_str" in data)
        else _as_finite_decimal(data.get("f_fine"))
    )
    d_f2 = _parse_gci_primary_decimal(data, "f2", blockers)
    d_f3 = _parse_gci_primary_decimal(data, "f3", blockers)
    d_h4 = _parse_gci_primary_decimal(data, "h4", blockers) if (data.get("h4") is not None or data.get("h4_str") is not None) else None
    d_f4 = _parse_gci_primary_decimal(data, "f4", blockers) if (data.get("f4") is not None or data.get("f4_str") is not None) else None
    d_formal = _as_finite_decimal(data.get("formal_order")) if data.get("formal_order") is not None else None
    d_abs_tol = _as_finite_decimal(data.get("abs_tol")) if data.get("abs_tol") is not None else None
    recomputed_abs: Decimal | None = None

    raw_triplet_present = [k for k in ("h1", "f1", "h2", "f2", "h3", "f3") if k in data and data[k] is not None]
    if d_fs is None or d_r21 is None or d_r32 is None or d_p is None or d_e21 is None:
        blockers.append(
            "gci_report missing primary GCI fields (Fs, r21, r32, observed_order_p, qoi_change_21_abs) for recomputation"
        )
    elif d_fs < Decimal("1.25") or d_r21 < Decimal("1.3") or d_r32 < Decimal("1.3") or d_p <= 0 or d_e21 <= 0:
        blockers.append(
            f"gci_report primary parameters fail PASS bounds "
            f"(Fs={d_fs}, r21={d_r21}, r32={d_r32}, p={d_p}, qoi_change_21_abs={d_e21})"
        )
    elif d_f1 is None or d_f2 is None or d_f3 is None:
        blockers.append(
            f"gci_report missing raw 3-grid QoI values (f1, f2, f3) required for full R3-03 recomputation "
            f"(present={raw_triplet_present})"
        )
    else:
        h_present = [k for k in ("h1", "h2", "h3") if k in data and data[k] is not None]
        h_str_present = [k for k in ("h1_str", "h2_str", "h3_str") if k in data and data[k] is not None]
        if (h_present or h_str_present) and (d_h1 is None or d_h2 is None or d_h3 is None):
            blockers.append(f"gci_report has partial/missing mesh sizes (h1, h2, h3): present={h_present}")
            use_h = None
        elif d_h1 is not None and d_h2 is not None and d_h3 is not None:
            use_h = (d_h1, d_h2, d_h3)
        else:
            use_h = (Decimal(1), d_r21, d_r21 * d_r32)

        if use_h is not None:
            try:
                recomp = gci_calc.gci(
                    use_h[0], d_f1, use_h[1], d_f2, use_h[2], d_f3,
                    Fs=d_fs,
                    formal_order=d_formal,
                    h4=d_h4,
                    f4=d_f4,
                    abs_tol=d_abs_tol,
                )
            except ValueError as exc:
                blockers.append(f"gci_report raw 3-grid recomputation failed: {exc}")
                recomp = None

            if recomp is not None:
                if recomp.get("status") != "PASS" or recomp.get("valid") is not True:
                    blockers.append(
                        f"gci_report recomputed 3-grid status={recomp.get('status')!r}, "
                        f"regime={recomp.get('regime')!r}, valid={recomp.get('valid')!r} (must be PASS/True)"
                    )
                if "regime" in data and data["regime"] != recomp.get("regime"):
                    blockers.append(
                        f"gci_report regime={data['regime']!r} disagrees with recomputed {recomp.get('regime')!r}"
                    )
                with localcontext() as ctx:
                    ctx.prec = 80
                    r21_rec = Decimal(str(recomp["r21"]))
                    r32_rec = Decimal(str(recomp["r32"]))
                    if abs(d_r21 - r21_rec) > max(Decimal("1e-9"), Decimal("1e-5") * r21_rec):
                        blockers.append(f"gci_report r21={d_r21} disagrees with recomputed {r21_rec}")
                    if abs(d_r32 - r32_rec) > max(Decimal("1e-9"), Decimal("1e-5") * r32_rec):
                        blockers.append(f"gci_report r32={d_r32} disagrees with recomputed {r32_rec}")

                    p_rec_f = recomp.get("observed_order_p")
                    if p_rec_f is None or not math.isfinite(float(p_rec_f)) or float(p_rec_f) <= 0.0:
                        blockers.append(f"gci_report recomputed observed_order_p invalid: {p_rec_f!r}")
                    else:
                        p_rec = Decimal(str(p_rec_f))
                        if abs(d_p - p_rec) > max(Decimal("1e-6"), Decimal("1e-4") * p_rec):
                            blockers.append(
                                f"gci_report observed_order_p={d_p} disagrees with recomputed {p_rec}"
                            )

                    e21_rec = abs(d_f1 - d_f2)
                    if abs(d_e21 - e21_rec) > max(Decimal("1e-12"), Decimal("1e-4") * max(e21_rec, d_e21)):
                        blockers.append(
                            f"gci_report qoi_change_21_abs={d_e21} disagrees with |f1-f2|={e21_rec}"
                        )

                    gci_abs_f = recomp.get("gci_fine_abs")
                    if gci_abs_f is None or not math.isfinite(float(gci_abs_f)) or float(gci_abs_f) <= 0.0:
                        blockers.append(f"gci_report recomputed gci_fine_abs invalid: {gci_abs_f!r}")
                    else:
                        recomputed_abs = Decimal(str(gci_abs_f))
                        tol_abs = max(Decimal("1e-12"), Decimal("1e-4") * recomputed_abs)
                        if abs(dec_abs - recomputed_abs) > tol_abs:
                            blockers.append(
                                f"gci_report gci_fine_abs={dec_abs} disagrees with recomputed "
                                f"3-grid gci_fine_abs={recomputed_abs}"
                            )
                        # R4-03 (§8.6): exact Fraction ceiling (uniform r21==r32) or 80-digit certified upper bound!
                        try:
                            exact_u_um, exact_gci_upper = _exact_or_certified_gci_abs_um_ceil(
                                use_h[0], d_f1, use_h[1], d_f2, use_h[2], d_f3, d_fs, length_to_um
                            )
                            recomputed_abs = exact_gci_upper
                            u_um = max(_ceil_fraction(Fraction(dec_abs) * length_to_um), exact_u_um)
                        except ValueError as exc:
                            blockers.append(f"gci_report certified exact upper bound failed: {exc}")
                            eff_dec_abs = max(dec_abs, recomputed_abs)
                            u_um = _ceil_fraction(Fraction(eff_dec_abs) * length_to_um)

                    d_gci_pct = _as_finite_decimal(data.get("gci_fine_pct"))
                    gci_pct_f = recomp.get("gci_fine_pct")
                    if d_gci_pct is not None and gci_pct_f is not None and math.isfinite(float(gci_pct_f)):
                        gci_pct_rec = Decimal(str(gci_pct_f))
                        if abs(d_gci_pct - gci_pct_rec) > max(Decimal("1e-9"), Decimal("1e-4") * abs(gci_pct_rec)):
                            blockers.append(
                                f"gci_report gci_fine_pct={d_gci_pct} disagrees with recomputed {gci_pct_rec}"
                            )

    # Q2: verify GCI fine-grid QoI f1 matches the extracted fine clearance closure (within 1e-3 um = 1e-9 m / 1e-6 mm)!
    if expected_qoi_value is not None:
        with localcontext() as ctx:
            ctx.prec = 50
            tol_len = Decimal("1e-3") / (Decimal(length_to_um.numerator) / Decimal(length_to_um.denominator))
            f1_candidates: list[tuple[str, Decimal]] = []
            if d_f1 is not None:
                f1_candidates.append(("f1", d_f1))
            d_qoi_pct = _as_finite_decimal(data.get("qoi_change_21_pct"))
            if d_e21 is not None and d_qoi_pct is not None and d_qoi_pct > 0:
                f1_candidates.append(("qoi_change_21_abs/pct", (d_e21 * Decimal(100)) / d_qoi_pct))
            d_gci_pct = _as_finite_decimal(data.get("gci_fine_pct"))
            if recomputed_abs is not None and d_gci_pct is not None and d_gci_pct > 0:
                f1_candidates.append(("recomputed_gci/pct", (recomputed_abs * Decimal(100)) / d_gci_pct))

            if not f1_candidates:
                if data.get("f1_zero") is True:
                    if abs(expected_qoi_value) > tol_len:
                        blockers.append(
                            f"gci_report f1_zero=True mismatches extracted closure={expected_qoi_value}"
                        )
                else:
                    blockers.append("gci_report lacks fine-grid QoI f1 to verify against extracted closure")
            else:
                for label, cand in f1_candidates:
                    if label == "f1" and cand < 0 and expected_qoi_value > 0:
                        blockers.append(
                            f"gci_report {label}={cand} has opposite sign to extracted closure={expected_qoi_value}"
                        )
                    elif abs(abs(cand) - expected_qoi_value) > tol_len:
                        blockers.append(
                            f"gci_report fine QoI ({label}={cand}) mismatches extracted closure "
                            f"({expected_qoi_value}, tol={tol_len})"
                        )

    if blockers:
        return u_um, False, "; ".join(blockers)
    if u_um <= 0:
        return 0, False, "gci_report yielded u_num_um == 0 (gci_bound requires u_num_um > 0)"
    return u_um, True, None


def _verify_mesh_manifest(
    manifest_path: Path,
    solver_path: Path,
    inp_path: Path | None,
    explicit_cad_sha256: str | None,
    expected_unit_system: str | None = None,
) -> tuple[str, str | None]:
    """Verify live solver/inp digests & unit_system against a mesh manifest.

    Returns `(verified_cad_sha256, canonical_manifest_unit_system_or_None)`.
    """
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Mesh manifest not found: {manifest_path}")
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(m, Mapping):
        raise ValueError("Mesh manifest must be a JSON object")
    live_solver = _sha256_file(solver_path)
    exp_solver = m.get("dat_sha256") or m.get("solver_sha256")
    if not exp_solver or units_check.validate_sha256(str(exp_solver), "manifest.dat_sha256") != live_solver:
        raise ValueError("Mesh manifest dat_sha256/solver_sha256 mismatches live solver file")
    eff_inp = inp_path if inp_path is not None else solver_path.with_suffix(".inp")
    if m.get("inp_sha256"):
        if not eff_inp.is_file():
            raise FileNotFoundError(f"Mesh manifest requires live .inp file: {eff_inp}")
        if units_check.validate_sha256(str(m["inp_sha256"]), "manifest.inp_sha256") != _sha256_file(eff_inp):
            raise ValueError("Mesh manifest inp_sha256 mismatches live .inp file")
    m_cad = units_check.validate_sha256(
        str(m["step_sha256"]) if m.get("step_sha256") else None,
        "manifest.step_sha256",
        allow_none=False,
    )
    assert m_cad is not None
    if explicit_cad_sha256 is not None:
        exp_cad = units_check.validate_sha256(explicit_cad_sha256, "cad_sha256", allow_none=False)
        if exp_cad != m_cad:
            raise ValueError("Explicit cad_sha256 mismatches mesh manifest step_sha256")

    # F3 / R4-04 (§8.5): check BOTH unit_system and unitSystem aliases and cross-check with CLI!
    man_us = _extract_unit_system_strict(m, "manifest")
    if man_us is not None and expected_unit_system is not None and man_us != expected_unit_system:
        raise ValueError(
            f"unit_system mismatch: CLI ({expected_unit_system!r}) != mesh manifest ({man_us!r})"
        )
    return m_cad, man_us


def extract_clearance_from_solver(
    *,
    clearance_id: str,
    mode: str,
    group_a: Sequence[str],
    group_b: Sequence[str],
    nset_a: str,
    nset_b: str,
    solver_path: Path | str | None = None,
    solver_b_path: Path | str | None = None,
    inp_path: Path | str | None = None,
    thermal_solver_path: Path | str | None = None,
    thermal_inp_path: Path | str | None = None,
    mech_solver_path: Path | str | None = None,
    mech_inp_path: Path | str | None = None,
    cad_sha256: str | None = None,
    mesh_manifest_path: Path | str | None = None,
    unit_system: str | None = None,
    closure_mode: str = "omnidirectional",
    axis: str | None = None,
    normal: str | Sequence[object] | None = None,
    gci_report_path: Path | str | None = None,
    u_num_um: int | None = None,
    uncertainty_kind: str = "gci_bound",
    prov_u_num: str = "computed_solver",
    revision: str | None = None,
    qualified: bool = False,
    load_drift_contaminated: bool = False,
    extra_limitations: Sequence[str] = (),
) -> dict[str, Any]:
    """Extract `working_clearance_fem.v1` directly from raw CalculiX/MAPDL solver outputs.

    `analysis_kind` is ALWAYS derived deterministically from raw solver files (never user-supplied).
    Displacements are converted to conservative integer micrometers via exact `Fraction`/`isqrt`.
    """
    if solver_path is not None and (thermal_solver_path is not None or mech_solver_path is not None):
        raise ValueError("pass either solver_path OR thermal_solver_path/mech_solver_path, not both")
    if solver_path is None and thermal_solver_path is None and mech_solver_path is None:
        raise ValueError("provide solver_path (or thermal_solver_path / mech_solver_path)")

    extra_notes = list(extra_limitations) if not isinstance(extra_limitations, (str, bytes)) else None
    if extra_notes is None:
        raise ValueError("extra_limitations must be a sequence of strings")

    unit_declared = unit_system is not None
    canon_unit_system: str | None = None
    if unit_declared:
        canon_unit_system = _canonicalize_unit_system(unit_system, "unit_system")
        length_to_um = _LENGTH_TO_UM[canon_unit_system]
    else:
        # Fail-closed per Triad 1.1 §4.3: without explicit unit_system, never allow QUALIFIED.
        length_to_um = Fraction(1_000_000)
        extra_notes.append("unit_system not declared; displacement scaling unverified and status capped at DIAGNOSTIC")

    # F4 (§6.3): multi-file clearance extraction is strictly capped at DIAGNOSTIC until multi-run binding exists.
    is_multi_solver = (
        solver_b_path is not None
        or (thermal_solver_path is not None and mech_solver_path is not None)
    )
    if is_multi_solver:
        extra_notes.append("multi_solver_unattested_secondary_input")

    # F2 / R4-11 (§8.2): validate ASCII non-whitespace NSET tokens and forbid identical nset_a/nset_b.
    if not _is_valid_ascii_nset(nset_a) or not _is_valid_ascii_nset(nset_b):
        raise ValueError(
            f"nset_a ({nset_a!r}) and nset_b ({nset_b!r}) must be ASCII non-whitespace tokens (0x21..0x7E)"
        )
    if solver_b_path is None and nset_a.upper() == nset_b.upper():
        raise ValueError(
            f"nset_a ({nset_a!r}) and nset_b ({nset_b!r}) must refer to distinct node sets"
        )

    norm_vec = _parse_normal_vec(normal) if normal is not None else None
    dir_token: str | None = None
    if closure_mode == "directional":
        dir_token = _canonical_direction_token(axis, norm_vec)
    elif axis is not None or normal is not None:
        raise ValueError(f"axis/normal are only valid for closure_mode='directional', not {closure_mode!r}")

    dg_thermal_um = 0
    dg_mech_um = 0
    raw_closure_len: Decimal | None = None
    actual_a = nset_a
    actual_b = nset_b
    primary_solver_path: Path
    primary_inp_path: Path | None

    if solver_path is not None:
        primary_solver_path = Path(solver_path)
        primary_inp_path = Path(inp_path) if inp_path is not None else None
        ev_head = extract_solver.extract_solver_evidence(
            primary_solver_path,
            include_siblings=True,
            inp_path=primary_inp_path,
        )
        analysis_kind = str(ev_head["analysis_kind"])
        solver_sha = _sha256_file(primary_solver_path)

        if (
            not ev_head["diagnostics"].get("run_completed")
            or ev_head["diagnostics"].get("errors", 0) > 0
            or ev_head["diagnostics"].get("parse_errors", 0) > 0
        ):
            extra_notes.append(
                f"solver health failed on {primary_solver_path.name} "
                f"(run_completed={ev_head['diagnostics'].get('run_completed')}, "
                f"errors={ev_head['diagnostics'].get('errors')}, "
                f"parse_errors={ev_head['diagnostics'].get('parse_errors')})"
            )

        if solver_b_path is not None:
            sb_p = Path(solver_b_path)
            ev_b = extract_solver.extract_solver_evidence(sb_p, include_siblings=True)
            ak_b = str(ev_b["analysis_kind"])
            if (
                not ev_b["diagnostics"].get("run_completed")
                or ev_b["diagnostics"].get("errors", 0) > 0
                or ev_b["diagnostics"].get("parse_errors", 0) > 0
            ):
                extra_notes.append(
                    f"solver_b health failed on {sb_p.name} "
                    f"(run_completed={ev_b['diagnostics'].get('run_completed')}, "
                    f"errors={ev_b['diagnostics'].get('errors')}, "
                    f"parse_errors={ev_b['diagnostics'].get('parse_errors')})"
                )
            if ak_b != analysis_kind:
                analysis_kind = extract_solver._resolve_primary_analysis_kind([analysis_kind, ak_b])

        if analysis_kind in ("modal", "buckling", "thermal", "unknown"):
            # Fail closed without crashing on inadmissible analysis kinds (e.g. modal beam swap):
            # emit DIAGNOSTIC record carrying the detected inadmissible analysis_kind!
            dg_thermal_um = 0
            dg_mech_um = 0
        else:
            closure_um, raw_closure_len, analysis_kind, _aks, actual_a, actual_b, _ev = _extract_single_solver_closure(
                primary_solver_path,
                nset_a=nset_a,
                nset_b=nset_b,
                length_to_um=length_to_um,
                closure_mode=closure_mode,
                axis=axis,
                normal=norm_vec,
                inp_path=primary_inp_path,
                solver_b_path=Path(solver_b_path) if solver_b_path is not None else None,
            )
            if analysis_kind == "thermo_mechanical":
                dg_thermal_um = closure_um
                dg_mech_um = 0
            else:
                dg_thermal_um = 0
                dg_mech_um = closure_um
    else:
        # Separate thermal-deformation and mechanical-deformation solver files
        ak_list: list[str] = []
        primary_solver_path = Path(thermal_solver_path or mech_solver_path)  # type: ignore[arg-type]
        primary_inp_path = Path(thermal_inp_path) if thermal_inp_path is not None else (
            Path(mech_inp_path) if mech_inp_path is not None else None
        )
        solver_sha = _sha256_file(primary_solver_path)

        if thermal_solver_path is not None:
            th_p = Path(thermal_solver_path)
            th_inp = Path(thermal_inp_path) if thermal_inp_path is not None else None
            ev_th = extract_solver.extract_solver_evidence(th_p, include_siblings=True, inp_path=th_inp)
            th_ak = str(ev_th["analysis_kind"])
            ak_list.append(th_ak)
            if (
                not ev_th["diagnostics"].get("run_completed")
                or ev_th["diagnostics"].get("errors", 0) > 0
                or ev_th["diagnostics"].get("parse_errors", 0) > 0
            ):
                extra_notes.append(f"thermal solver health failed on {th_p.name}")
            if th_ak != "thermo_mechanical":
                extra_notes.append(
                    f"thermal_solver {th_p.name} detected analysis_kind={th_ak!r} (requires 'thermo_mechanical')"
                )
            else:
                dg_thermal_um, th_raw_len, _, _, actual_a, actual_b, _ = _extract_single_solver_closure(
                    th_p,
                    nset_a=nset_a,
                    nset_b=nset_b,
                    length_to_um=length_to_um,
                    closure_mode=closure_mode,
                    axis=axis,
                    normal=norm_vec,
                    inp_path=th_inp,
                )
                raw_closure_len = th_raw_len if raw_closure_len is None else raw_closure_len + th_raw_len

        if mech_solver_path is not None:
            mc_p = Path(mech_solver_path)
            mc_inp = Path(mech_inp_path) if mech_inp_path is not None else None
            ev_mc = extract_solver.extract_solver_evidence(mc_p, include_siblings=True, inp_path=mc_inp)
            mc_ak = str(ev_mc["analysis_kind"])
            ak_list.append(mc_ak)
            if (
                not ev_mc["diagnostics"].get("run_completed")
                or ev_mc["diagnostics"].get("errors", 0) > 0
                or ev_mc["diagnostics"].get("parse_errors", 0) > 0
            ):
                extra_notes.append(f"mech solver health failed on {mc_p.name}")
            if mc_ak not in ("static", "thermo_mechanical"):
                extra_notes.append(
                    f"mech_solver {mc_p.name} detected analysis_kind={mc_ak!r} (requires 'static' or 'thermo_mechanical')"
                )
            else:
                dg_mech_um, mc_raw_len, _, _, actual_a, actual_b, _ = _extract_single_solver_closure(
                    mc_p,
                    nset_a=nset_a,
                    nset_b=nset_b,
                    length_to_um=length_to_um,
                    closure_mode=closure_mode,
                    axis=axis,
                    normal=norm_vec,
                    inp_path=mc_inp,
                )
                raw_closure_len = mc_raw_len if raw_closure_len is None else raw_closure_len + mc_raw_len
        analysis_kind = extract_solver._resolve_primary_analysis_kind(ak_list)

    if mesh_manifest_path is not None:
        eff_cad_sha, _manifest_us = _verify_mesh_manifest(
            Path(mesh_manifest_path),
            primary_solver_path,
            primary_inp_path,
            cad_sha256,
            expected_unit_system=canon_unit_system,
        )
    else:
        eff_cad_sha = units_check.validate_sha256(cad_sha256, "cad_sha256", allow_none=False)
        assert eff_cad_sha is not None

    eff_u_kind = uncertainty_kind
    eff_u_um: int
    eff_prov_u = prov_u_num
    if gci_report_path is not None:
        if u_num_um is not None:
            raise ValueError("pass either gci_report_path or explicit u_num_um, not both")
        eff_u_um, gci_ok, gci_blocker = _load_gci_uncertainty_um(
            Path(gci_report_path),
            length_to_um,
            expected_cad_sha256=eff_cad_sha,
            expected_mode=mode,
            expected_revision=revision,
            expected_unit_system=canon_unit_system,
            expected_qoi_value=raw_closure_len,
        )
        eff_u_kind = "gci_bound"
        eff_prov_u = "computed_solver"
        if not gci_ok and gci_blocker is not None:
            extra_notes.append(gci_blocker)
    elif u_num_um is not None:
        eff_u_um = _require_nonneg_int(u_num_um, "u_num_um")
    else:
        eff_u_um = 0
        extra_notes.append("no numerical uncertainty (gci_report or u_num_um) supplied")

    source_nsets_payload: dict[str, str] = {
        "nset_a": actual_a.strip(),
        "nset_b": actual_b.strip(),
        "method": closure_mode,
    }
    if dir_token is not None:
        source_nsets_payload["direction"] = dir_token

    return build_working_clearance_fem(
        clearance_id=clearance_id,
        cad_sha256=eff_cad_sha,
        solver_sha256=solver_sha,
        mode=mode,
        group_a=group_a,
        group_b=group_b,
        analysis_kind=analysis_kind,
        dg_thermal_um=dg_thermal_um,
        dg_mech_um=dg_mech_um,
        u_num_um=eff_u_um,
        uncertainty_kind=eff_u_kind,
        provenance={
            "dg_thermal_um": "computed_solver",
            "dg_mech_um": "computed_solver",
            "u_num_um": eff_prov_u,
        },
        revision=revision,
        qualified=qualified,
        load_drift_contaminated=load_drift_contaminated,
        extra_limitations=extra_notes,
        source_nsets=source_nsets_payload,
        unit_system=canon_unit_system,
    )


def _resolve_hash(explicit_hex: str | None, file_path: str | None, label: str) -> str:
    if explicit_hex is None and file_path is None:
        raise ValueError(f"provide --{label}-sha256 or --{label}-file")
    norm_hex = units_check.validate_sha256(explicit_hex, f"--{label}-sha256", allow_none=True)
    if file_path is not None:
        file_hex = _sha256_file(Path(file_path))
        if norm_hex is not None and norm_hex != file_hex:
            raise ValueError(
                f"--{label}-sha256 ({norm_hex[:12]}...) mismatches --{label}-file ({file_hex[:12]}...)"
            )
        return file_hex
    assert norm_hex is not None
    return norm_hex


def _parse_group_arg(raw: str | None, name: str) -> list[str]:
    if raw is None or not raw.strip():
        raise ValueError(f"--{name} is required (comma-separated part names)")
    return [tok.strip() for tok in raw.split(",")]


def _selftest() -> None:
    cad = "a" * 64
    sol = "b" * 64
    rec_q = build_working_clearance_fem(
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
        uncertainty_kind="gci_bound",
        revision="Rev B",
        qualified=True,
    )
    assert rec_q["status"] == "QUALIFIED"
    assert rec_q["triad_envelope"]["status"] == "QUALIFIED"
    assert len(rec_q["triad_envelope"]["checked_items"]) == 9
    validate_working_clearance_fem(rec_q)

    # Modal analysis_kind MUST block QUALIFIED.
    rec_modal = build_working_clearance_fem(
        clearance_id="shield_s1_to_vessel_radial",
        cad_sha256=cad,
        solver_sha256=sol,
        mode="cryo_4K_70K",
        group_a=["Shield_S1"],
        group_b=["Vacuum_Vessel"],
        analysis_kind="modal",
        dg_thermal_um=0,
        dg_mech_um=100,
        u_num_um=50,
        revision="Rev B",
        qualified=True,
    )
    assert rec_modal["status"] == "DIAGNOSTIC"
    validate_working_clearance_fem(rec_modal)

    # End-to-end solver extraction self-test (CalculiX thermo-mechanical .dat + .inp + .log).
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / "demo.inp").write_text(
            "*NSET, NSET=SHIELD_OUTER\n1\n*NSET, NSET=VESSEL_INNER\n2\n"
            "*STEP\n*STATIC\n*TEMPERATURE\nNALL, 70.0\n*NODE PRINT, NSET=SHIELD_OUTER\nU\n*END STEP\n",
            encoding="utf-8",
        )
        (tdp / "demo.dat").write_text(
            "                        S T E P       1\n"
            "                                INCREMENT     1\n"
            " displacements (vx,vy,vz) for set SHIELD_OUTER and time  0.1000000E+01\n"
            "      1  3.000000E-04  4.000000E-04  0.000000E+00\n"
            " displacements (vx,vy,vz) for set VESSEL_INNER and time  0.1000000E+01\n"
            "      2 -1.000000E-04  0.000000E+00  0.000000E+00\n",
            encoding="utf-8",
        )
        (tdp / "demo.log").write_text(" Job finished\n", encoding="utf-8")
        rec_ext = extract_clearance_from_solver(
            clearance_id="shield_s1_to_vessel_radial",
            mode="cryo_4K_70K",
            group_a=["Shield_S1"],
            group_b=["Vacuum_Vessel"],
            nset_a="SHIELD_OUTER",
            nset_b="VESSEL_INNER",
            solver_path=tdp / "demo.dat",
            cad_sha256=cad,
            unit_system="SI-m",
            closure_mode="radial_xy",
            u_num_um=50,
            revision="Rev B",
            qualified=True,
        )
        assert rec_ext["status"] == "QUALIFIED"
        assert rec_ext["analysis_kind"] == "thermo_mechanical"
        assert rec_ext["dg_thermal_um"] == 600  # 500 um + 100 um exact
        assert rec_ext["dg_mech_um"] == 0
        validate_working_clearance_fem(rec_ext)

    print("OK: clearance_evidence.py self-test passed.")


class _RaisingArgumentParser(argparse.ArgumentParser):
    """Raise ValueError instead of SystemExit so --json always emits a triad_envelope."""

    def error(self, message: str):
        raise ValueError(message)


class _SingleOptionAction(argparse.Action):
    """Reject duplicate singleton CLI options (prevents overriding agent_assumption on CLI)."""

    def __call__(self, parser, namespace, values, option_string=None):
        seen = getattr(namespace, "_seen_opts", None)
        if seen is None:
            seen = set()
            setattr(namespace, "_seen_opts", seen)
        if self.dest in seen:
            raise ValueError(f"Duplicate CLI option: {option_string}")
        seen.add(self.dest)
        setattr(namespace, self.dest, values)


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    raw_argv = list(argv)
    if not raw_argv:
        _selftest()
        return 0

    parser = _RaisingArgumentParser(
        description="Build or extract a validated Triad 1.1 working_clearance_fem.v1 JSON evidence artifact."
    )
    parser.add_argument("--clearance-id", action=_SingleOptionAction, required=True, help="Clearance identifier.")
    parser.add_argument("--mode", action=_SingleOptionAction, required=True, help="Operating mode identifier.")
    parser.add_argument("--group-a", action=_SingleOptionAction, required=True, help="Comma-separated CAD part names on side A.")
    parser.add_argument("--group-b", action=_SingleOptionAction, required=True, help="Comma-separated CAD part names on side B.")
    parser.add_argument("--cad-sha256", action=_SingleOptionAction, default=None, help="64-hex SHA-256 of the source CAD STEP file.")
    parser.add_argument("--cad-file", action=_SingleOptionAction, default=None, help="Path to CAD file to hash directly.")

    # Direct mode options
    parser.add_argument("--solver-sha256", action=_SingleOptionAction, default=None, help="64-hex SHA-256 of solver output (direct mode).")
    parser.add_argument("--solver-file", action=_SingleOptionAction, default=None, help="Path to solver output to hash directly (direct mode).")
    parser.add_argument(
        "--analysis-kind",
        action=_SingleOptionAction,
        choices=list(ALLOWED_ANALYSIS_KINDS),
        default=None,
        help="Solver analysis kind (direct mode only; FORBIDDEN with --from-solver).",
    )
    parser.add_argument("--dg-thermal-um", action=_SingleOptionAction, type=int, default=None, help="Non-negative thermal gap closure (um, direct mode).")
    parser.add_argument("--dg-mech-um", action=_SingleOptionAction, type=int, default=None, help="Non-negative mechanical gap closure (um, direct mode).")
    parser.add_argument("--u-num-um", action=_SingleOptionAction, type=int, default=None, help="Non-negative numerical uncertainty half-width (um).")

    # Raw solver extraction mode options (§4)
    parser.add_argument("--from-solver", action=_SingleOptionAction, default=None, help="Extract displacements directly from raw CalculiX .dat or MAPDL .out.")
    parser.add_argument("--solver-b", action=_SingleOptionAction, default=None, help="Optional second solver file for side B (e.g. separate MAPDL PRNSOL).")
    parser.add_argument("--inp", action=_SingleOptionAction, default=None, help="Optional explicit CalculiX .inp deck for --from-solver.")
    parser.add_argument("--thermal-solver", action=_SingleOptionAction, default=None, help="Thermo-mechanical solver output for dg_thermal_um.")
    parser.add_argument("--thermal-inp", action=_SingleOptionAction, default=None, help="Optional explicit .inp for --thermal-solver.")
    parser.add_argument("--mech-solver", action=_SingleOptionAction, default=None, help="Mechanical static solver output for dg_mech_um.")
    parser.add_argument("--mech-inp", action=_SingleOptionAction, default=None, help="Optional explicit .inp for --mech-solver.")
    parser.add_argument("--nset-a", action=_SingleOptionAction, default=None, help="Solver node set / component name for side A.")
    parser.add_argument("--nset-b", action=_SingleOptionAction, default=None, help="Solver node set / component name for side B.")
    parser.add_argument(
        "--closure-mode",
        action=_SingleOptionAction,
        choices=list(ALLOWED_CLOSURE_MODES),
        default="omnidirectional",
    )
    parser.add_argument("--axis", action=_SingleOptionAction, default=None, help="Axis (x, y, z, optional +/-) for directional closure mode.")
    parser.add_argument("--normal", action=_SingleOptionAction, default=None, help="Normal vector 'nx,ny,nz' from A toward B for directional closure mode.")
    parser.add_argument(
        "--unit-system",
        action=_SingleOptionAction,
        choices=sorted(_LENGTH_TO_UM.keys()),
        default=None,
        help="Coherent solver unit system for displacement scaling to micrometers.",
    )
    parser.add_argument("--gci-report", action=_SingleOptionAction, default=None, help="Path to gci.py --json report for u_num_um.")
    parser.add_argument("--mesh-manifest", action=_SingleOptionAction, default=None, help="Path to mesh manifest JSON binding dat/inp/step SHA-256.")

    parser.add_argument(
        "--uncertainty-kind",
        action=_SingleOptionAction,
        choices=list(ALLOWED_UNCERTAINTY_KINDS),
        default="gci_bound",
    )
    parser.add_argument(
        "--prov-thermal",
        action=_SingleOptionAction,
        choices=list(units_check.CANONICAL_PROVENANCE),
        default="computed_solver",
    )
    parser.add_argument(
        "--prov-mech",
        action=_SingleOptionAction,
        choices=list(units_check.CANONICAL_PROVENANCE),
        default="computed_solver",
    )
    parser.add_argument(
        "--prov-u-num",
        action=_SingleOptionAction,
        choices=list(units_check.CANONICAL_PROVENANCE),
        default="computed_solver",
    )
    parser.add_argument("--revision", action=_SingleOptionAction, default=None, help="Design revision identifier (e.g. Rev B).")
    parser.add_argument(
        "--qualified",
        action="store_true",
        help="Request QUALIFIED status (blocked to DIAGNOSTIC and exits 2 if any gate fails).",
    )
    parser.add_argument(
        "--load-drift-contaminated",
        action="store_true",
        help="Flag that load-drift-vs-GCI failed (forces DIAGNOSTIC).",
    )
    parser.add_argument("--out", action=_SingleOptionAction, default=None, help="Write JSON payload to this file path.")
    parser.add_argument("--json", action="store_true", help="Print JSON payload to stdout.")

    def _emit_usage_error(msg: str, want_json: bool) -> int:
        if want_json:
            err_env = units_check.build_triad_envelope(
                check_type="working_clearance_fem",
                status="USAGE_ERROR",
                input_sha256=units_check.canonical_input_sha256({"argv": raw_argv}),
                checked_items=[],
                skipped_checks=list(REQUIRED_QUALIFIED_CHECKS),
                open_limitations=[msg],
            )
            print(json.dumps(
                {"status": "USAGE_ERROR", "error": msg, "triad_envelope": err_env},
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            ))
        else:
            print(f"error: {msg}", file=sys.stderr)
        return 2

    try:
        args = parser.parse_args(raw_argv)
    except ValueError as exc:
        return _emit_usage_error(str(exc), "--json" in raw_argv)

    try:
        ga = _parse_group_arg(args.group_a, "group-a")
        gb = _parse_group_arg(args.group_b, "group-b")
        from_solver_mode = bool(args.from_solver or args.thermal_solver or args.mech_solver)

        if from_solver_mode:
            # §2.1 anti-spoofing: analysis_kind MUST come strictly from raw solver files!
            if args.analysis_kind is not None:
                raise ValueError("--analysis-kind cannot be passed with --from-solver (derived deterministically from raw solver files)")
            if args.dg_thermal_um is not None or args.dg_mech_um is not None:
                raise ValueError("--dg-thermal-um/--dg-mech-um cannot be combined with --from-solver")
            if not args.nset_a or not args.nset_b:
                raise ValueError("--from-solver requires both --nset-a and --nset-b")
            cad_hex: str | None = None
            if args.cad_sha256 is not None or args.cad_file is not None:
                cad_hex = _resolve_hash(args.cad_sha256, args.cad_file, "cad")
            elif args.mesh_manifest is None:
                raise ValueError("provide --cad-sha256, --cad-file, or --mesh-manifest")
            payload = extract_clearance_from_solver(
                clearance_id=args.clearance_id,
                mode=args.mode,
                group_a=ga,
                group_b=gb,
                nset_a=args.nset_a,
                nset_b=args.nset_b,
                solver_path=args.from_solver,
                solver_b_path=args.solver_b,
                inp_path=args.inp,
                thermal_solver_path=args.thermal_solver,
                thermal_inp_path=args.thermal_inp,
                mech_solver_path=args.mech_solver,
                mech_inp_path=args.mech_inp,
                cad_sha256=cad_hex,
                mesh_manifest_path=args.mesh_manifest,
                unit_system=args.unit_system,
                closure_mode=args.closure_mode,
                axis=args.axis,
                normal=args.normal,
                gci_report_path=args.gci_report,
                u_num_um=args.u_num_um,
                uncertainty_kind=args.uncertainty_kind,
                prov_u_num=args.prov_u_num,
                revision=args.revision,
                qualified=args.qualified,
                load_drift_contaminated=args.load_drift_contaminated,
            )
        else:
            if args.dg_thermal_um is None or args.dg_mech_um is None or args.u_num_um is None:
                raise ValueError("direct mode requires --dg-thermal-um, --dg-mech-um, and --u-num-um (or pass --from-solver)")
            if args.analysis_kind is None:
                raise ValueError("direct mode requires --analysis-kind (or pass --from-solver to detect automatically)")
            cad_hex = _resolve_hash(args.cad_sha256, args.cad_file, "cad")
            solver_hex = _resolve_hash(args.solver_sha256, args.solver_file, "solver")
            payload = build_working_clearance_fem(
                clearance_id=args.clearance_id,
                cad_sha256=cad_hex,
                solver_sha256=solver_hex,
                mode=args.mode,
                group_a=ga,
                group_b=gb,
                analysis_kind=args.analysis_kind,
                dg_thermal_um=args.dg_thermal_um,
                dg_mech_um=args.dg_mech_um,
                u_num_um=args.u_num_um,
                uncertainty_kind=args.uncertainty_kind,
                provenance={
                    "dg_thermal_um": args.prov_thermal,
                    "dg_mech_um": args.prov_mech,
                    "u_num_um": args.prov_u_num,
                },
                revision=args.revision,
                qualified=args.qualified,
                load_drift_contaminated=args.load_drift_contaminated,
                unit_system=args.unit_system,
            )
        validate_working_clearance_fem(payload)
    except (ValueError, FileNotFoundError) as exc:
        return _emit_usage_error(str(exc), bool(args.json))

    serialized = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(serialized + "\n", encoding="utf-8")

    if args.json or not args.out:
        print(serialized)

    # Fail closed if caller explicitly requested QUALIFIED but gates downgraded to DIAGNOSTIC
    if args.qualified and payload["status"] != "QUALIFIED":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
