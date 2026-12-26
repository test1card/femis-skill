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
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import extract_solver  # noqa: E402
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

ALLOWED_TOP_LEVEL_KEYS = REQUIRED_TOP_LEVEL_KEYS | frozenset({"source_nsets"})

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


def _validate_source_nsets(source_nsets: object) -> dict[str, str]:
    if not isinstance(source_nsets, Mapping):
        raise ValueError("source_nsets must be a mapping with keys {'nset_a', 'nset_b', 'method'}")
    expected = {"nset_a", "nset_b", "method"}
    if set(source_nsets.keys()) != expected:
        raise ValueError(f"source_nsets keys must be exactly {sorted(expected)}, got {sorted(source_nsets.keys())}")
    out: dict[str, str] = {}
    for k in ("nset_a", "nset_b", "method"):
        v = source_nsets[k]
        if not isinstance(v, str) or not v.strip() or v != v.strip():
            raise ValueError(f"source_nsets[{k!r}] must be a non-empty trimmed string, got {v!r}")
        out[k] = v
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


def _parse_ccx_displacements(dat_path: Path) -> dict[str, list[tuple[Fraction, Fraction, Fraction]]]:
    """Parse final-snapshot nodal displacements per set from a CalculiX .dat file."""
    step = 0
    inc = 0
    blocks: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    with dat_path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            s = raw.strip()
            m_st = _CCX_STEP_RE.match(raw)
            if m_st:
                step = int(m_st.group(1))
                cur = None
                continue
            m_in = _CCX_INC_RE.match(raw)
            if m_in:
                inc = int(m_in.group(1))
                cur = None
                continue
            m_dh = _CCX_DISP_HDR_RE.match(raw)
            if m_dh:
                tm_pair = extract_solver._try_parse_exact_time(m_dh.group(2))
                if tm_pair is None:
                    raise ValueError(
                        f"Malformed/non-finite timestamp in CalculiX displacement header at {dat_path.name}:{lineno}"
                    )
                cur = {
                    "step": step,
                    "increment": inc,
                    "time_key": tm_pair[1],
                    "set": m_dh.group(1),
                    "nodes": [],
                    "line": lineno,
                }
                blocks.append(cur)
                continue
            if cur is None:
                continue
            if not s:
                continue
            parts = s.split()
            if len(parts) == 4 and parts[0].isdigit():
                vx = _parse_exact_decimal_fraction(parts[1])
                vy = _parse_exact_decimal_fraction(parts[2])
                vz = _parse_exact_decimal_fraction(parts[3])
                if vx is None or vy is None or vz is None:
                    raise ValueError(
                        f"Malformed or non-finite displacement value at {dat_path.name}:{lineno}: {s!r}"
                    )
                cur["nodes"].append((vx, vy, vz))
            else:
                # Non-nodal line ends the current displacement block (or catches NaN on a node line).
                if parts and parts[0].isdigit():
                    raise ValueError(
                        f"Malformed displacement row at {dat_path.name}:{lineno}: {s!r}"
                    )
                cur = None

    if not blocks:
        raise ValueError(f"No displacement blocks found in CalculiX output: {dat_path}")

    final_key = (blocks[-1]["step"], blocks[-1]["increment"], blocks[-1]["time_key"])
    scoped = [b for b in blocks if (b["step"], b["increment"], b["time_key"]) == final_key]
    by_set: dict[str, list[tuple[Fraction, Fraction, Fraction]]] = {}
    for b in scoped:
        sname = str(b["set"])
        if sname in by_set:
            raise ValueError(
                f"Duplicate displacement block for set {sname!r} in final snapshot {final_key} of {dat_path.name}"
            )
        if not b["nodes"]:
            raise ValueError(f"Empty displacement block for set {sname!r} in {dat_path.name}:{b['line']}")
        by_set[sname] = b["nodes"]
    return by_set


def _parse_mapdl_displacements(out_path: Path) -> dict[str, list[tuple[Fraction, Fraction, Fraction]]]:
    """Parse final-snapshot nodal displacements (`PRINT U` / `PRNSOL,U`) from a MAPDL .out file."""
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
            elif m_sub_only:
                cur_substep = int(m_sub_only.group(1))
                if m_time:
                    tp = extract_solver._try_parse_exact_time(m_time.group(1))
                    if tp is None:
                        raise ValueError(f"Malformed MAPDL TIME at {out_path.name}:{lineno}")
                    cur_time_key = tp[1]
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
                    "line": lineno,
                }
                blocks.append(cur_blk)
                continue

            if in_table and cur_blk is not None:
                if not s:
                    continue
                up = s.upper()
                if up.startswith(("MAXIMUM", "MINIMUM", "VALUE", "PRINT ", "*****")):
                    in_table = False
                    cur_blk = None
                    continue
                parts = s.split()
                if len(parts) >= 4 and parts[0].isdigit():
                    vx = _parse_exact_decimal_fraction(parts[1])
                    vy = _parse_exact_decimal_fraction(parts[2])
                    vz = _parse_exact_decimal_fraction(parts[3])
                    if vx is None or vy is None or vz is None:
                        raise ValueError(
                            f"Malformed or non-finite MAPDL displacement at {out_path.name}:{lineno}: {s!r}"
                        )
                    cur_blk["nodes"].append((vx, vy, vz))
                else:
                    if parts and parts[0].isdigit():
                        raise ValueError(f"Malformed MAPDL displacement row at {out_path.name}:{lineno}: {s!r}")
                    in_table = False
                    cur_blk = None

    if not blocks:
        raise ValueError(f"No MAPDL displacement blocks (`PRINT U` / `PRNSOL,U`) found in: {out_path}")

    final_key = (blocks[-1]["step"], blocks[-1]["increment"], blocks[-1]["time_key"])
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
        max_a = max((ux * nx + uy * ny + uz * nz) * length_to_um for ux, uy, uz in nodes_a)
        min_b = min((ux * nx + uy * ny + uz * nz) * length_to_um for ux, uy, uz in nodes_b)
        raw = max_a - min_b
        if raw <= 0:
            return 0
        if norm_sq == 1:
            return _ceil_fraction(raw)
        return _ceil_sqrt_fraction((raw * raw) / norm_sq)

    if axis is not None or normal is not None:
        raise ValueError(f"axis/normal are only valid for closure_mode='directional', not {closure_mode!r}")

    scale_sq = length_to_um * length_to_um
    if closure_mode == "radial_xy":
        a_sq = max((ux * ux + uy * uy) * scale_sq for ux, uy, _ in nodes_a)
        b_sq = max((ux * ux + uy * uy) * scale_sq for ux, uy, _ in nodes_b)
        return _ceil_sum_of_sqrts(a_sq, b_sq)
    if closure_mode == "radial_xz":
        a_sq = max((ux * ux + uz * uz) * scale_sq for ux, _, uz in nodes_a)
        b_sq = max((ux * ux + uz * uz) * scale_sq for ux, _, uz in nodes_b)
        return _ceil_sum_of_sqrts(a_sq, b_sq)
    if closure_mode == "radial_yz":
        a_sq = max((uy * uy + uz * uz) * scale_sq for _, uy, uz in nodes_a)
        b_sq = max((uy * uy + uz * uz) * scale_sq for _, uy, uz in nodes_b)
        return _ceil_sum_of_sqrts(a_sq, b_sq)

    # omnidirectional: strict triangle-inequality upper bound max||u_A|| + max||u_B||
    a_sq = max((ux * ux + uy * uy + uz * uz) * scale_sq for ux, uy, uz in nodes_a)
    b_sq = max((ux * ux + uy * uy + uz * uz) * scale_sq for ux, uy, uz in nodes_b)
    return _ceil_sum_of_sqrts(a_sq, b_sq)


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
) -> tuple[int, str, list[str], str, str, dict[str, Any]]:
    """Extract `(closure_um, analysis_kind, analysis_kinds, actual_a, actual_b, ev)` from raw solver file(s)."""
    chosen = extract_solver.detect_solver(solver_path)
    ev = extract_solver.extract_solver_evidence(
        solver_path,
        solver=chosen,
        include_siblings=True,
        inp_path=inp_path,
    )
    ak = str(ev["analysis_kind"])
    aks = list(ev["analysis_kinds"])

    if chosen == "ccx":
        by_set = _parse_ccx_displacements(solver_path)
        actual_a, nodes_a = _lookup_nset(by_set, nset_a, solver_path.name)
        if solver_b_path is not None:
            by_set_b = _parse_ccx_displacements(solver_b_path)
            actual_b, nodes_b = _lookup_nset(by_set_b, nset_b, solver_b_path.name)
        else:
            actual_b, nodes_b = _lookup_nset(by_set, nset_b, solver_path.name)
    elif chosen == "mapdl":
        by_set_a = _parse_mapdl_displacements(solver_path)
        actual_a, nodes_a = _lookup_nset(by_set_a, nset_a, solver_path.name)
        if solver_b_path is not None:
            by_set_b = _parse_mapdl_displacements(solver_b_path)
            actual_b, nodes_b = _lookup_nset(by_set_b, nset_b, solver_b_path.name)
        else:
            actual_b, nodes_b = _lookup_nset(by_set_a, nset_b, solver_path.name)
    else:
        raise ValueError(f"Unsupported solver kind {chosen!r} for {solver_path}")

    closure_um = _compute_closure_um(
        nodes_a,
        nodes_b,
        length_to_um=length_to_um,
        closure_mode=closure_mode,
        axis=axis,
        normal=normal,
    )
    return closure_um, ak, aks, actual_a, actual_b, ev


def _load_gci_uncertainty_um(
    gci_report_path: Path,
    length_to_um: Fraction,
    *,
    expected_cad_sha256: str | None = None,
) -> tuple[int, bool, str | None]:
    """Read `gci.py --json` report and return `(u_num_um, gci_passed, blocker_reason)`."""
    if not gci_report_path.is_file():
        raise FileNotFoundError(f"GCI report file not found: {gci_report_path}")
    data = json.loads(gci_report_path.read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError("GCI report JSON must be an object")
    env = data.get("triad_envelope")
    if isinstance(env, Mapping):
        if env.get("tool") != units_check.TOOL_NAME or env.get("check_type") != "gci_convergence":
            raise ValueError(
                f"GCI report triad_envelope has invalid tool/check_type: "
                f"{env.get('tool')!r}/{env.get('check_type')!r}"
            )
        env_cad = env.get("cad_sha256")
        if env_cad is not None and expected_cad_sha256 is not None:
            norm_env_cad = units_check.validate_sha256(str(env_cad), "gci_report.cad_sha256")
            if norm_env_cad != expected_cad_sha256:
                raise ValueError(
                    f"GCI report cad_sha256 ({norm_env_cad[:12]}...) mismatches expected cad_sha256 ({expected_cad_sha256[:12]}...)"
                )
        gci_status = str(env.get("status", ""))
    else:
        gci_status = str(data.get("canonical_status") or data.get("status") or "")
    raw_abs = data.get("gci_fine_abs")
    if raw_abs is None or isinstance(raw_abs, bool) or not isinstance(raw_abs, (int, float)):
        return 0, False, f"gci_report missing finite numeric gci_fine_abs (status={gci_status!r})"
    if not math.isfinite(float(raw_abs)) or float(raw_abs) < 0.0:
        return 0, False, f"gci_report has invalid gci_fine_abs={raw_abs!r}"
    u_frac = Fraction(Decimal(str(raw_abs))) * length_to_um
    u_um = _ceil_fraction(u_frac)
    if gci_status != "PASS":
        return u_um, False, f"gci_report status is {gci_status!r} (must be 'PASS' for QUALIFIED)"
    if u_um <= 0:
        return 0, False, "gci_report yielded u_num_um == 0 (gci_bound requires u_num_um > 0)"
    return u_um, True, None


def _verify_mesh_manifest(
    manifest_path: Path,
    solver_path: Path,
    inp_path: Path | None,
    explicit_cad_sha256: str | None,
) -> str:
    """Verify live solver/inp digests against a mesh manifest and return verified cad_sha256."""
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
    return m_cad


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
    if unit_declared:
        if unit_system not in _LENGTH_TO_UM:
            raise ValueError(
                f"unsupported unit_system {unit_system!r}; expected one of {sorted(_LENGTH_TO_UM.keys())}"
            )
        length_to_um = _LENGTH_TO_UM[unit_system]
    else:
        # Fail-closed per Triad 1.1 §4.3: without explicit unit_system, never allow QUALIFIED.
        length_to_um = Fraction(1_000_000)
        extra_notes.append("unit_system not declared; displacement scaling unverified and status capped at DIAGNOSTIC")

    norm_vec = _parse_normal_vec(normal) if normal is not None else None

    dg_thermal_um = 0
    dg_mech_um = 0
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
            closure_um, analysis_kind, _aks, actual_a, actual_b, _ev = _extract_single_solver_closure(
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
                dg_thermal_um, _, _, actual_a, actual_b, _ = _extract_single_solver_closure(
                    th_p,
                    nset_a=nset_a,
                    nset_b=nset_b,
                    length_to_um=length_to_um,
                    closure_mode=closure_mode,
                    axis=axis,
                    normal=norm_vec,
                    inp_path=th_inp,
                )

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
                dg_mech_um, _, _, actual_a, actual_b, _ = _extract_single_solver_closure(
                    mc_p,
                    nset_a=nset_a,
                    nset_b=nset_b,
                    length_to_um=length_to_um,
                    closure_mode=closure_mode,
                    axis=axis,
                    normal=norm_vec,
                    inp_path=mc_inp,
                )
        analysis_kind = extract_solver._resolve_primary_analysis_kind(ak_list)

    if mesh_manifest_path is not None:
        eff_cad_sha = _verify_mesh_manifest(
            Path(mesh_manifest_path),
            primary_solver_path,
            primary_inp_path,
            cad_sha256,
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

    method_label = f"{closure_mode}"
    if closure_mode == "directional":
        method_label += f"({axis if axis is not None else normal})"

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
        source_nsets={
            "nset_a": actual_a,
            "nset_b": actual_b,
            "method": method_label,
        },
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
