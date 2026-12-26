#!/usr/bin/env python3
"""Cross-disciplinary FEM working-clearance evidence builder (`working_clearance_fem.v1`).

Emits validated exact-integer (micrometer) thermal/mechanical gap closure and numerical
uncertainty evidence bound to CAD and solver SHA-256 digests with a `triad_envelope.v1`
envelope. Enforces fail-closed qualification gates:
  - exact non-negative integers in micrometers (`dg_thermal_um`, `dg_mech_um`, `u_num_um`),
  - strict `uncertainty_kind` enum (`gci_bound`, `sensitivity_bound`, `statistical_ci`,
    `interval_bound`),
  - `agent_assumption` provenance NEVER passes as `QUALIFIED`,
  - `gci_bound` requires `u_num_um > 0` for `QUALIFIED`.

Zero external dependencies (Python stdlib only). Vendor-neutral; no project data.
Run `python scripts/clearance_evidence.py` for a self-test.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import units_check  # noqa: E402

SCHEMA_VERSION = "working_clearance_fem.v1"

ALLOWED_UNCERTAINTY_KINDS = (
    "gci_bound",
    "sensitivity_bound",
    "statistical_ci",
    "interval_bound",
)

PROVENANCE_KEYS = ("dg_thermal_um", "dg_mech_um", "u_num_um")

REQUIRED_QUALIFIED_CHECKS = (
    "clearance_penalties_nonnegative",
    "uncertainty_kind_valid",
    "provenance_non_agent_assumption",
    "hash_binding",
    "load_drift_not_contaminated",
    "gci_positive_bound",
    "vv_qualification_declared",
)

ALLOWED_TOP_LEVEL_KEYS = frozenset({
    "schema",
    "clearance_id",
    "cad_sha256",
    "solver_sha256",
    "mode",
    "dg_thermal_um",
    "dg_mech_um",
    "u_num_um",
    "uncertainty_kind",
    "provenance",
    "status",
    "triad_envelope",
})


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


def build_working_clearance_fem(
    *,
    clearance_id: str,
    cad_sha256: str,
    solver_sha256: str,
    mode: str,
    dg_thermal_um: int,
    dg_mech_um: int,
    u_num_um: int,
    uncertainty_kind: str = "gci_bound",
    provenance: Mapping[str, str] | None = None,
    revision: str | None = None,
    qualified: bool = False,
    load_drift_contaminated: bool = False,
    extra_limitations: Sequence[str] = (),
) -> dict[str, Any]:
    """Build and validate a `working_clearance_fem.v1` JSON payload."""
    cid = _require_nonempty_str(clearance_id, "clearance_id")
    mode_s = _require_nonempty_str(mode, "mode")
    cad_hex = units_check.validate_sha256(cad_sha256, "cad_sha256", allow_none=False)
    solver_hex = units_check.validate_sha256(solver_sha256, "solver_sha256", allow_none=False)
    dgt = _require_nonneg_int(dg_thermal_um, "dg_thermal_um")
    dgm = _require_nonneg_int(dg_mech_um, "dg_mech_um")
    unum = _require_nonneg_int(u_num_um, "u_num_um")

    if uncertainty_kind not in ALLOWED_UNCERTAINTY_KINDS:
        raise ValueError(
            f"uncertainty_kind must be one of {ALLOWED_UNCERTAINTY_KINDS}; got {uncertainty_kind!r}"
        )
    prov = _validate_provenance(provenance, allow_none=True)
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

    return {
        "schema": SCHEMA_VERSION,
        "clearance_id": cid,
        "cad_sha256": cad_hex,
        "solver_sha256": solver_hex,
        "mode": mode_s,
        "dg_thermal_um": dgt,
        "dg_mech_um": dgm,
        "u_num_um": unum,
        "uncertainty_kind": uncertainty_kind,
        "provenance": prov,
        "status": status,
        "triad_envelope": envelope,
    }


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
    """Validate an existing `working_clearance_fem.v1` record fail-closed."""
    if not isinstance(record, Mapping):
        raise ValueError("record must be a mapping")
    extra_top_keys = sorted(set(record.keys()) - ALLOWED_TOP_LEVEL_KEYS)
    if extra_top_keys:
        raise ValueError(
            f"unexpected or conflicting top-level fields on working_clearance_fem.v1: {extra_top_keys}"
        )
    if record.get("schema") != SCHEMA_VERSION:
        raise ValueError(f"schema must be {SCHEMA_VERSION!r}, got {record.get('schema')!r}")
    _require_nonempty_str(record.get("clearance_id"), "clearance_id")
    mode_s = _require_nonempty_str(record.get("mode"), "mode")
    cad_hex = units_check.validate_sha256(record.get("cad_sha256"), "cad_sha256", allow_none=False)
    solver_hex = units_check.validate_sha256(record.get("solver_sha256"), "solver_sha256", allow_none=False)
    _require_nonneg_int(record.get("dg_thermal_um"), "dg_thermal_um")
    _require_nonneg_int(record.get("dg_mech_um"), "dg_mech_um")
    unum = _require_nonneg_int(record.get("u_num_um"), "u_num_um")
    ukind = record.get("uncertainty_kind")
    if ukind not in ALLOWED_UNCERTAINTY_KINDS:
        raise ValueError(f"invalid uncertainty_kind: {ukind!r}")
    prov = _validate_provenance(record.get("provenance"), allow_none=False)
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
        if rev is None:
            raise ValueError("QUALIFIED record requires a non-empty triad_envelope.revision")
        if len(checked_items) != len(REQUIRED_QUALIFIED_CHECKS) or checked_set != req_set:
            missing_checks = [c for c in REQUIRED_QUALIFIED_CHECKS if c not in checked_set]
            raise ValueError(
                f"QUALIFIED record must have exact 7 REQUIRED_QUALIFIED_CHECKS; missing={missing_checks}"
            )
        if skipped_checks:
            raise ValueError(f"QUALIFIED record cannot skip any checks: {skipped_checks}")
        if open_limitations:
            raise ValueError(
                f"QUALIFIED record cannot carry any open_limitations (Addendum 1.0.1 X1): {open_limitations}"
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


def _selftest() -> None:
    cad = "a" * 64
    sol = "b" * 64
    rec_q = build_working_clearance_fem(
        clearance_id="shield_s1_to_vessel_radial",
        cad_sha256=cad,
        solver_sha256=sol,
        mode="cryo_4K_70K",
        dg_thermal_um=650,
        dg_mech_um=150,
        u_num_um=100,
        uncertainty_kind="gci_bound",
        revision="Rev B",
        qualified=True,
    )
    assert rec_q["status"] == "QUALIFIED"
    assert rec_q["triad_envelope"]["status"] == "QUALIFIED"
    validate_working_clearance_fem(rec_q)

    rec_blocked = build_working_clearance_fem(
        clearance_id="shield_s1_to_vessel_radial",
        cad_sha256=cad,
        solver_sha256=sol,
        mode="cryo_4K_70K",
        dg_thermal_um=650,
        dg_mech_um=150,
        u_num_um=100,
        uncertainty_kind="gci_bound",
        provenance={
            "dg_thermal_um": "computed_solver",
            "dg_mech_um": "agent_assumption",
            "u_num_um": "computed_solver",
        },
        qualified=True,
    )
    assert rec_blocked["status"] == "DIAGNOSTIC"
    assert rec_blocked["triad_envelope"]["status"] == "DIAGNOSTIC"
    validate_working_clearance_fem(rec_blocked)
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
        description="Build a validated working_clearance_fem.v1 JSON evidence artifact."
    )
    parser.add_argument("--clearance-id", action=_SingleOptionAction, required=True, help="Clearance identifier (e.g. shield_s1_to_vessel_radial).")
    parser.add_argument("--mode", action=_SingleOptionAction, required=True, help="Operating mode identifier (e.g. cryo_4K_70K).")
    parser.add_argument("--cad-sha256", action=_SingleOptionAction, default=None, help="64-hex SHA-256 of the source CAD STEP file.")
    parser.add_argument("--cad-file", action=_SingleOptionAction, default=None, help="Path to CAD file to hash directly.")
    parser.add_argument("--solver-sha256", action=_SingleOptionAction, default=None, help="64-hex SHA-256 of the primary solver output/bundle.")
    parser.add_argument("--solver-file", action=_SingleOptionAction, default=None, help="Path to solver output file to hash directly.")
    parser.add_argument("--dg-thermal-um", action=_SingleOptionAction, type=int, required=True, help="Non-negative thermal gap closure (um).")
    parser.add_argument("--dg-mech-um", action=_SingleOptionAction, type=int, required=True, help="Non-negative mechanical gap closure (um).")
    parser.add_argument("--u-num-um", action=_SingleOptionAction, type=int, required=True, help="Non-negative numerical uncertainty half-width (um).")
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
        cad_hex = _resolve_hash(args.cad_sha256, args.cad_file, "cad")
        solver_hex = _resolve_hash(args.solver_sha256, args.solver_file, "solver")
        payload = build_working_clearance_fem(
            clearance_id=args.clearance_id,
            cad_sha256=cad_hex,
            solver_sha256=solver_hex,
            mode=args.mode,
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
