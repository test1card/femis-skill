#!/usr/bin/env python3
"""Artifact-first solver evidence extractor for CalculiX (.dat/.inp/.sta) and Ansys MAPDL (.out/.err).

Eliminates manual JSON transcription of FEA solver outputs. Streams raw solver files,
records exact file SHA-256 digests and 1-indexed line provenance for every extracted
quantity, and optionally runs FEMis pre-qualification gates (load parity, CAD-to-mesh
mass parity, heat balance, thermal bounds, modal/buckling thresholds, solver error check)
directly on the extracted evidence.

Zero external dependencies (Python stdlib only). Vendor-neutral; no project data.
Run `python scripts/extract_solver.py` for a self-test.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

# Allow running either as a script (`python scripts/extract_solver.py`) or imported.
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import units_check  # noqa: E402

SCHEMA_VERSION = "femis.solver_evidence.v1"
QUANTITY_SCHEMA_VERSION = "femis.quantity.v1"

CANONICAL_ANALYSIS_KINDS = (
    "static",
    "thermal",
    "thermo_mechanical",
    "modal",
    "buckling",
    "unknown",
)

_OPTIONAL_AUDIT_GATES = (
    "load_parity",
    "model_mass_parity",
    "heat_balance",
    "buckling_margin",
    "modal_min_freq",
    "thermal_bounds",
)

# Exact scale factors to Triad 1.0 §4 canonical physical units (mirrors EngCert/Core/Units.lean).
_UNIT_SYSTEM_CONVERSIONS: dict[str, dict[str, tuple[float, str]]] = {
    "SI-m": {
        "force": (1.0, "N"),
        "heat": (1.0, "W"),
        "mass": (1.0, "kg"),
        "freq": (1.0, "Hz"),
    },
    "mm-t-s": {
        "force": (1.0, "N"),
        "heat": (1.0, "mW"),
        "mass": (1000.0, "kg"),
        "freq": (1.0, "Hz"),
    },
    "mm-kg-ms": {
        "force": (1000.0, "N"),
        "heat": (1000.0, "W"),
        "mass": (1.0, "kg"),
        "freq": (1000.0, "Hz"),
    },
}

_FLOAT_RE = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"
_FULL_FLOAT_RE = re.compile(r"^" + _FLOAT_RE + r"$")
_NUM_RE = re.compile(_FLOAT_RE)
_NONFINITE_TOK_RE = re.compile(r"(?<![A-Za-z0-9_])[+-]?(?:nan|inf(?:inity)?)(?![A-Za-z0-9_])", re.IGNORECASE)

# CalculiX .dat patterns (capture raw trailing token so NaN/Inf/truncated exponents are caught!)
_CCX_STEP_RE = re.compile(r"^\s*S\s+T\s+E\s+P\s+(\d+)\s*$")
_CCX_INC_RE = re.compile(r"^\s*INCREMENT\s+(\d+)\s*$")
_CCX_FORCE_RE = re.compile(
    r"^\s*total\s+force\s*\(\s*fx\s*,\s*fy\s*,\s*fz\s*\)\s+for\s+set\s+(\S+)\s+and\s+time\s+(\S+)",
    re.IGNORECASE,
)
_CCX_HEAT_RE = re.compile(
    r"^\s*total\s+heat\s+generation\s+for\s+set\s+(\S+)\s+and\s+time\s+(\S+)",
    re.IGNORECASE,
)
_CCX_TEMP_HDR_RE = re.compile(
    r"^\s*temperatures\s+for\s+set\s+(\S+)\s+and\s+time\s+(\S+)",
    re.IGNORECASE,
)
_CCX_DISP_HDR_RE = re.compile(
    r"^\s*displacements\s*\(\s*vx\s*,\s*vy\s*,\s*vz\s*\)\s+for\s+set\s+(\S+)\s+and\s+time\s+(\S+)",
    re.IGNORECASE,
)
_CCX_STRESS_HDR_RE = re.compile(
    r"^\s*stresses\s*\(\s*elem\s*,.*?\)\s+for\s+set\s+(\S+)\s+and\s+time\s+(\S+)",
    re.IGNORECASE,
)

# MAPDL .out patterns (capture raw token so NaN/Inf/truncated exponents trigger parse_errors!)
_MAPDL_ANTYPE_RE = re.compile(r"\bANTYPE\s*,\s*([A-Z0-9]+)", re.IGNORECASE)
_MAPDL_THERMAL_LOAD_RE = re.compile(
    r"\b(?:TUNIF\s*,|BF\s*,[^!\n]*,\s*TEMP\b|BFE\s*,[^!\n]*,\s*TEMP\b|LDREAD\s*,\s*TEMP\b|TREF\s*,)",
    re.IGNORECASE,
)
_MAPDL_THERMAL_BC_RE = re.compile(
    r"\b(?:D\s*,[^!\n]*,\s*TEMP\b|SF\s*,[^!\n]*,\s*(?:CONV|HFLUX|RDSF)\b|PRNSOL\s*,\s*TEMP\b|PRINT\s+TEMP\s+NODAL\s+SOLUTION)",
    re.IGNORECASE,
)
_MAPDL_DISP_OUT_RE = re.compile(
    r"(?:PRINT\s+U\s+NODAL\s+SOLUTION|\bPRNSOL\s*,\s*U\b)",
    re.IGNORECASE,
)
_MAPDL_MASS_RE = re.compile(r"^\s*TOTAL\s+MASS\s*=\s*(\S+)", re.IGNORECASE)
_MAPDL_WARN_RE = re.compile(r"NUMBER\s+OF\s+WARNING\s+MESSAGES\s+ENCOUNTERED\s*=\s*(\d+)", re.IGNORECASE)
_MAPDL_ERR_RE = re.compile(r"NUMBER\s+OF\s+ERROR\s+MESSAGES\s+ENCOUNTERED\s*=\s*(\d+)", re.IGNORECASE)
_MAPDL_FSUM_GET_RE = re.compile(
    r"^\s*\*GET\s+(\S+)\s+FROM\s+FSUM\s+ITEM=ITEM\s+(FX|FY|FZ|HEAT)\s+VALUE=\s*(\S+)",
    re.IGNORECASE,
)
_MAPDL_FREQ_GET_RE = re.compile(
    r"^\s*\*GET\s+\S+\s+FROM\s+ACTI\s+ITEM=SET\s+FREQ\s+VALUE=\s*(\S+)",
    re.IGNORECASE,
)
_MAPDL_VERSION_RE = re.compile(r"\|\s*(Ansys\s+MAPDL[^|]+?)\s*\|")
_MAPDL_ANALYSIS_RE = re.compile(r"^\s*Analysis\s+Type:\s*(.+?)\s*$")
_MAPDL_TITLE_RE = re.compile(r"^\s*Title:\s*(.+?)\s*$")
_MAPDL_STEP_SUBSTEP_RE = re.compile(
    r"LOAD\s+STEP\s*=\s*(\d+)(?:.*?SUBSTEP\s*=\s*(\d+))?",
    re.IGNORECASE,
)
_MAPDL_SUBSTEP_ONLY_RE = re.compile(r"(?:^|[\s,])SUBSTEP\s*=\s*(\d+)", re.IGNORECASE)
_MAPDL_WALLCLOCK_TOK_RE = re.compile(r"^\d{1,2}:\d{2}:\d{2}$")
_MAPDL_INLINE_TIME_RE = re.compile(
    r"(?:^|[\s,])TIME(?:/FREQUENCY)?\s*=\s*([^\s,]*)",
    re.IGNORECASE,
)
_MAPDL_SOL_TIME_RE = re.compile(
    r"(?:^\s*TIME(?:/FREQUENCY)?|\bTIME/FREQUENCY)\s*=\s*([^\s,]*)",
    re.IGNORECASE,
)


def _norm_time(val: float | None) -> float | None:
    if val is None:
        return None
    fv = float(val)
    if not math.isfinite(fv):
        return None
    return 0.0 if fv == 0.0 else fv


def _try_parse_finite_float(tok: str) -> float | None:
    s = tok.strip()
    if not _FULL_FLOAT_RE.fullmatch(s):
        return None
    try:
        v = _parse_float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _exact_decimal_key(dec: Decimal) -> str:
    """Return a canonical lossless string key for a finite Decimal without context-precision rounding.

    Unlike `Decimal.normalize()`, this never truncates beyond 28 digits, so `1 + 1e-28`
    and `1` remain distinct forever while equivalent spellings (`1`, `1.0`, `0.1E+01`)
    map to the exact same canonical key (`1e0`).
    """
    if dec == 0:
        return "0"
    sign, digits, exp = dec.as_tuple()
    assert isinstance(exp, int)
    d_list = list(digits)
    while len(d_list) > 1 and d_list[-1] == 0:
        d_list.pop()
        exp += 1
    while len(d_list) > 1 and d_list[0] == 0:
        d_list.pop(0)
    prefix = "-" if sign else ""
    d_str = "".join(str(d) for d in d_list)
    adj = exp + len(d_str) - 1
    if len(d_str) == 1:
        return f"{prefix}{d_str}e{adj}"
    return f"{prefix}{d_str[0]}.{d_str[1:]}e{adj}"


def _try_parse_exact_time(tok: str) -> tuple[float, str] | None:
    """Parse a timestamp strictly into `(float_val, exact_decimal_key)`.

    Rejects non-finite, malformed, overflowing, AND underflowing-to-zero nonzero tokens
    so `1 + 1e-28` vs `1`, `1.00000000000000001` vs `1`, or `1e-999` vs `2e-999`
    never collide silently.
    """
    s = tok.strip()
    if not _FULL_FLOAT_RE.fullmatch(s):
        return None
    norm_s = s.replace("D", "E").replace("d", "e")
    try:
        dec = Decimal(norm_s)
    except InvalidOperation:
        return None
    if not dec.is_finite():
        return None
    fv = float(dec)
    if not math.isfinite(fv):
        return None
    if dec != 0 and fv == 0.0:
        return None  # underflow to float64 zero would collapse distinct timestamps
    return (0.0 if fv == 0.0 else fv), _exact_decimal_key(dec)


def _record_time_key(rec: dict[str, Any]) -> str | None:
    if rec.get("time_key") is not None:
        return str(rec["time_key"])
    tm = _norm_time(rec.get("time"))
    if tm is None:
        return None
    return _exact_decimal_key(Decimal(str(tm)))


def _analyze_heat_flows_by_step(
    heat_flows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool, list[str], int | None]:
    """Group heat flows strictly by (step, increment, time) — never sum across steps/times.

    Returns `(by_step, mismatch, diagnostics, final_group_idx)` where `final_group_idx`
    always identifies the authoritative snapshot matching `heat_flows[-1]`.
    """
    if not heat_flows:
        return [], False, [], None

    groups_order: list[tuple[int | None, int | None, str | None]] = []
    groups: dict[tuple[int | None, int | None, str | None], list[dict[str, Any]]] = {}
    times_by_step_inc: dict[tuple[int | None, int | None], list[str | None]] = {}

    diagnostics: list[str] = []
    mismatch = False
    prev_key: tuple[int | None, int | None, str | None] | None = None
    seen_closed_keys: set[tuple[int | None, int | None, str | None]] = set()
    has_meta_count = 0
    no_meta_count = 0

    for rec in heat_flows:
        st = rec.get("step")
        inc = rec.get("increment")
        tkey = _record_time_key(rec)
        key = (st, inc, tkey)
        if st is None and inc is None and tkey is None:
            no_meta_count += 1
        else:
            has_meta_count += 1

        if prev_key is not None and key != prev_key:
            seen_closed_keys.add(prev_key)
            if key in seen_closed_keys:
                mismatch = True
                diagnostics.append(
                    f"Non-contiguous/interleaved heat-flow snapshot {key} reappeared after another snapshot."
                )
        prev_key = key

        if key not in groups:
            groups_order.append(key)
            groups[key] = []
        groups[key].append(rec)
        si_key = (st, inc)
        t_list = times_by_step_inc.setdefault(si_key, [])
        if tkey not in t_list:
            t_list.append(tkey)

    if has_meta_count > 0 and no_meta_count > 0:
        mismatch = True
        diagnostics.append(
            "Mixed heat-flow records with and without (step, increment, time) metadata; refusing to merge."
        )

    # 1. Record informational diagnostic if multiple distinct times share one (step, increment)
    #    (strictly separated by (step, increment, time_key); becomes a hard mismatch below if port sets differ).
    for (st, inc), t_list in times_by_step_inc.items():
        if len(t_list) > 1:
            diagnostics.append(
                f"Multiple distinct heat-flow timestamps {t_list} inside (step={st}, increment={inc}); "
                "grouped strictly by (step, increment, time) without summing across times."
            )

    last_rec = heat_flows[-1]
    final_key = (last_rec.get("step"), last_rec.get("increment"), _record_time_key(last_rec))

    by_step: list[dict[str, Any]] = []
    all_named_sets: set[str] = set()
    final_group_idx: int | None = None
    for idx, key in enumerate(groups_order):
        st, inc, tkey = key
        recs = groups[key]
        tm_float = _norm_time(recs[0].get("time"))
        seen_sets: set[str] = set()
        dup_sets: list[str] = []
        ports: list[dict[str, Any]] = []
        for r in recs:
            sname = str(r.get("set", ""))
            param_name = r.get("param")
            # For MAPDL FSUM records with distinct *GET parameter names in the same step,
            # identify uniqueness by param; identical/unnamed FSUMs remain duplicate_sets!
            if sname == "FSUM" and isinstance(param_name, str) and param_name.strip():
                key_set = f"FSUM:{param_name.strip()}"
            else:
                key_set = sname or "<unnamed>"
            if key_set in seen_sets:
                if key_set not in dup_sets:
                    dup_sets.append(key_set)
            seen_sets.add(key_set)
            if sname and sname != "FSUM":
                all_named_sets.add(sname)
            port_rec: dict[str, Any] = {
                "set": sname,
                "heat_flow": float(r["heat_flow"]),
                "line": r.get("line"),
            }
            if isinstance(param_name, str) and param_name.strip():
                port_rec["param"] = param_name.strip()
            ports.append(port_rec)
        if dup_sets:
            mismatch = True
            diagnostics.append(
                f"Duplicate/ambiguous heat-flow port records {dup_sets} within "
                f"(step={st}, increment={inc}, time={tkey}); refusing to double-count."
            )
        net_q = sum(p["heat_flow"] for p in ports)
        if not math.isfinite(net_q):
            mismatch = True
            diagnostics.append(
                f"Non-finite aggregate net_heat_flow overflow within (step={st}, increment={inc}, time={tkey})."
            )
            net_q_val: float | None = None
        else:
            net_q_val = net_q
        by_step.append({
            "step": st,
            "increment": inc,
            "time": tm_float,
            "time_key": tkey,
            "net_heat_flow": net_q_val,
            "port_count": len(ports),
            "ports": ports,
            "duplicate_sets": dup_sets,
            "lines": [p["line"] for p in ports if p["line"] is not None],
        })
        if key == final_key:
            final_group_idx = idx

    # 2. Detect missing named ports at the authoritative final snapshot compared to earlier steps/times
    if len(by_step) > 1 and all_named_sets and final_group_idx is not None:
        f_entry = by_step[final_group_idx]
        final_sets = {p["set"] for p in f_entry["ports"] if p["set"] and p["set"] != "FSUM"}
        missing_at_final = sorted(all_named_sets - final_sets)
        if missing_at_final:
            mismatch = True
            diagnostics.append(
                f"Final heat-flow snapshot (step={f_entry['step']}, increment={f_entry['increment']}, "
                f"time={f_entry['time']}) is missing ports seen at other steps/times: {missing_at_final}."
            )

    return by_step, mismatch, diagnostics, final_group_idx


def _parse_float(tok: str) -> float:
    return float(tok.replace("D", "E").replace("d", "e"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def detect_solver(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in (".dat", ".sta", ".cvg", ".inp"):
        # Quick sniff in case someone passes a MAPDL .dat input deck
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            head = "".join(fh.readline() for _ in range(40))
        if "ANSYS" in head.upper() or "MAPDL" in head.upper():
            return "mapdl"
        return "ccx"
    if ext in (".out", ".err"):
        return "mapdl"
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        head = "".join(fh.readline() for _ in range(60))
    if "ANSYS" in head.upper() or "MAPDL" in head.upper():
        return "mapdl"
    return "ccx"


def _parse_ccx_sta(sta_path: Path) -> dict[str, Any]:
    increments: list[dict[str, Any]] = []
    max_attempts = 0
    parse_errors = 0
    parse_diagnostics: list[str] = []
    trailing_unconverged = False
    with sta_path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            s = line.strip()
            if not s:
                continue
            up = s.upper()
            if (
                up.startswith("SUMMARY OF JOB")
                or up.startswith("STEP")
                or up.startswith("THE ANALYSIS HAS")
                or set(s) <= {"-", "=", "*"}
            ):
                continue
            parts = s.split()
            if len(parts) != 7:
                parse_errors += 1
                parse_diagnostics.append(f"Malformed/incomplete .sta row at {sta_path.name}:{lineno}: {s!r}")
                continue
            # Unconverged cutback attempts carry a trailing 'U' on ATT (e.g. '1U').
            # Valid only if followed by a subsequent converged increment; a trailing U marks non-convergence.
            if parts[2].upper().endswith("U") and parts[2][:-1].isdigit():
                trailing_unconverged = True
                continue
            try:
                step = int(parts[0])
                inc = int(parts[1])
                att = int(parts[2])
                itrs = int(parts[3])
            except ValueError:
                parse_errors += 1
                parse_diagnostics.append(f"Non-integer step/inc/att/itrs in .sta at {sta_path.name}:{lineno}: {s!r}")
                continue
            if step < 1 or inc < 1 or att < 1 or itrs < 0:
                parse_errors += 1
                parse_diagnostics.append(f"Out-of-range step/inc/att/itrs in .sta at {sta_path.name}:{lineno}: {s!r}")
                continue
            t_tot = _try_parse_exact_time(parts[4])
            t_step = _try_parse_exact_time(parts[5])
            t_inc = _try_parse_exact_time(parts[6])
            if t_tot is None or t_step is None or t_inc is None:
                parse_errors += 1
                parse_diagnostics.append(f"Malformed/non-finite time token in .sta at {sta_path.name}:{lineno}: {s!r}")
                continue
            trailing_unconverged = False
            max_attempts = max(max_attempts, att)
            increments.append({
                "step": step,
                "increment": inc,
                "attempts": att,
                "iterations": itrs,
                "total_time": t_tot[0],
                "step_time": t_step[0],
                "inc_time": t_inc[0],
                "total_time_str": parts[4],
                "step_time_str": parts[5],
                "inc_time_str": parts[6],
                "line": lineno,
            })
    return {
        "path": str(sta_path),
        "sha256": sha256_file(sta_path),
        "converged_increments": len(increments),
        "max_attempts": max_attempts,
        "final_total_time": increments[-1]["total_time"] if increments else None,
        "final_step_time": increments[-1]["step_time"] if increments else None,
        "final_total_time_str": increments[-1]["total_time_str"] if increments else None,
        "final_step_time_str": increments[-1]["step_time_str"] if increments else None,
        "trailing_unconverged": trailing_unconverged,
        "parse_errors": parse_errors,
        "parse_diagnostics": parse_diagnostics,
        "increments": increments,
    }


def _parse_ccx_log(log_path: Path) -> dict[str, Any]:
    job_finished = False
    errors = 0
    warnings = 0
    with log_path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if "Job finished" in line:
                job_finished = True
            up = line.lstrip().upper()
            if up.startswith("*ERROR"):
                errors += 1
            elif up.startswith("*WARNING"):
                warnings += 1
    return {
        "path": str(log_path),
        "sha256": sha256_file(log_path),
        "job_finished": job_finished,
        "errors": errors,
        "warnings": warnings,
    }


def _resolve_primary_analysis_kind(kinds: list[str]) -> str:
    """Resolve an ordered list of detected analysis kinds to one canonical Triad 1.1 §2.1 kind."""
    dedup: list[str] = []
    for k in kinds:
        if k in CANONICAL_ANALYSIS_KINDS and k != "unknown" and k not in dedup:
            dedup.append(k)
    if not dedup:
        return "unknown"
    if len(dedup) == 1:
        return dedup[0]
    kset = set(dedup)
    if kset == {"static", "thermo_mechanical"}:
        return "thermo_mechanical"
    # Conflicting multi-physics/mixed steps (modal+static, buckling+static, thermal+static,
    # modal+thermal, modal+buckling, buckling+thermal, etc.) fail closed to 'unknown'.
    return "unknown"


def _iter_ccx_inp_lines(
    inp_path: Path,
    _seen: set[Path] | None = None,
    *,
    strict_includes: bool = False,
):
    """Stream CalculiX .inp lines expanding *INCLUDE safely (ignoring ** comments).

    R5-01 (§9.2): strips internal spaces/tabs on unquoted INPUT= filenames (matching ccx 1:1),
    and raises FileNotFoundError when strict_includes=True if any *INCLUDE target is missing.
    """
    resolved = inp_path.resolve()
    if _seen is None:
        _seen = set()
    if resolved in _seen or len(_seen) > 32:
        return
    _seen.add(resolved)
    try:
        with resolved.open("r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                s = raw.strip()
                if not s or s.startswith("**"):
                    continue
                if s.startswith("*"):
                    kw_compact = re.sub(r"[ \t]+", "", s.split(",", 1)[0]).upper()
                    if kw_compact == "*INCLUDE":
                        found_input = False
                        for p in s.split(",")[1:]:
                            if "=" in p:
                                pk, pv = p.split("=", 1)
                                if re.sub(r"[ \t]+", "", pk).upper() == "INPUT":
                                    found_input = True
                                    raw_v = pv.strip()
                                    if len(raw_v) >= 2 and raw_v[0] == raw_v[-1] and raw_v[0] in ('"', "'"):
                                        inc_name = raw_v[1:-1]
                                    else:
                                        inc_name = re.sub(r"[ \t]+", "", raw_v)
                                    if not inc_name:
                                        if strict_includes:
                                            raise ValueError(
                                                f"Empty *INCLUDE INPUT= filename in {resolved.name}: {s!r}"
                                            )
                                        break
                                    inc_path = (resolved.parent / inc_name).resolve()
                                    if inc_path.is_file():
                                        yield from _iter_ccx_inp_lines(
                                            inc_path, _seen, strict_includes=strict_includes
                                        )
                                    elif strict_includes:
                                        raise FileNotFoundError(
                                            f"CalculiX *INCLUDE target not found: {inc_name!r} "
                                            f"(referenced from {resolved.name})"
                                        )
                                    break
                        if strict_includes and not found_input:
                            raise ValueError(f"Malformed *INCLUDE without INPUT= in {resolved.name}: {s!r}")
                        continue
                yield s
    finally:
        _seen.discard(resolved)


def _detect_ccx_inp_analysis_kinds(inp_path: Path) -> list[str]:
    """Deterministically detect canonical analysis kinds from raw CalculiX .inp step cards."""
    if not inp_path.is_file():
        return []
    steps: list[dict[str, Any]] = []
    in_step = False
    cur_step: dict[str, Any] | None = None
    deck_has_temperature = False

    for s in _iter_ccx_inp_lines(inp_path):
        if not s.startswith("*"):
            continue
        kw = re.sub(r"[ \t]+", "", s.split(",", 1)[0]).upper()
        if kw == "*STEP":
            in_step = True
            cur_step = {"kind": None, "has_temperature": False}
            steps.append(cur_step)
        elif kw == "*ENDSTEP":
            in_step = False
            cur_step = None
        elif kw in ("*COUPLEDTEMPERATURE-DISPLACEMENT", "*UNCOUPLEDTEMPERATURE-DISPLACEMENT"):
            if cur_step is not None:
                cur_step["kind"] = "thermo_mechanical"
            else:
                steps.append({"kind": "thermo_mechanical", "has_temperature": True})
        elif kw == "*FREQUENCY":
            if cur_step is not None:
                cur_step["kind"] = "modal"
            else:
                steps.append({"kind": "modal", "has_temperature": False})
        elif kw == "*BUCKLE":
            if cur_step is not None:
                cur_step["kind"] = "buckling"
            else:
                steps.append({"kind": "buckling", "has_temperature": False})
        elif kw == "*HEATTRANSFER":
            if cur_step is not None:
                cur_step["kind"] = "thermal"
            else:
                steps.append({"kind": "thermal", "has_temperature": False})
        elif kw == "*STATIC":
            if cur_step is not None:
                cur_step["kind"] = "static"
            else:
                steps.append({"kind": "static", "has_temperature": False})
        elif kw == "*TEMPERATURE":
            deck_has_temperature = True
            if in_step and cur_step is not None:
                cur_step["has_temperature"] = True

    kinds: list[str] = []
    for st in steps:
        k = st["kind"]
        if k is None:
            continue
        if k == "static" and (st["has_temperature"] or deck_has_temperature):
            k = "thermo_mechanical"
        if k not in kinds:
            kinds.append(k)
    return kinds


def _parse_ccx_inp_summary(inp_path: Path) -> dict[str, Any]:
    node_count = 0
    element_counts: dict[str, int] = {}
    materials: list[str] = []
    densities: list[dict[str, Any]] = []
    load_cards: list[str] = []
    bc_cards = 0

    mode: str | None = None
    cur_elem_type: str | None = None
    cur_mat: str | None = None

    with inp_path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            s = raw.strip()
            if not s or s.startswith("**"):
                continue
            if s.startswith("*"):
                up = s.upper()
                mode = None
                cur_elem_type = None
                if up.startswith("*NODE") and not up.startswith("*NODE "):
                    mode = "NODE"
                elif up.startswith("*ELEMENT"):
                    m = re.search(r"TYPE\s*=\s*([A-Z0-9_]+)", up)
                    cur_elem_type = m.group(1) if m else "UNKNOWN"
                    element_counts.setdefault(cur_elem_type, 0)
                    mode = "ELEMENT"
                elif up.startswith("*MATERIAL"):
                    m = re.search(r"NAME\s*=\s*([^,\s]+)", s, re.IGNORECASE)
                    cur_mat = m.group(1) if m else f"MAT_{len(materials)+1}"
                    materials.append(cur_mat)
                elif up.startswith("*DENSITY"):
                    mode = "DENSITY"
                elif up.startswith(("*DLOAD", "*CLOAD", "*DSLOAD", "*DFLUX", "*CFLUX")):
                    card = up.split(",")[0]
                    if card not in load_cards:
                        load_cards.append(card)
                elif up.startswith("*BOUNDARY"):
                    bc_cards += 1
                continue

            if mode == "NODE":
                node_count += 1
            elif mode == "ELEMENT" and cur_elem_type is not None:
                # C3D10 / multi-line element cards continue on lines with fewer fields or trailing comma
                # Count only lines starting a new element (previous line didn't end with ',')
                # Simpler and exact: track continuation via comma.
                element_counts[cur_elem_type] += 1
                if s.endswith(","):
                    mode = "ELEMENT_CONT"
            elif mode == "ELEMENT_CONT":
                if not s.endswith(","):
                    mode = "ELEMENT"
            elif mode == "DENSITY":
                nums = _NUM_RE.findall(s)
                if nums:
                    densities.append({
                        "material": cur_mat,
                        "value": _parse_float(nums[0]),
                        "line": lineno,
                    })
                mode = None

    return {
        "path": str(inp_path),
        "sha256": sha256_file(inp_path),
        "nodes": node_count,
        "elements_total": sum(element_counts.values()),
        "element_types": element_counts,
        "materials": materials,
        "densities": densities,
        "load_cards": load_cards,
        "boundary_cards": bc_cards,
    }


def extract_ccx(
    dat_path: Path,
    *,
    include_siblings: bool = True,
    inp_path: Path | None = None,
) -> dict[str, Any]:
    dat_path = Path(dat_path)
    if not dat_path.is_file():
        raise FileNotFoundError(f"CalculiX output file not found: {dat_path}")

    dat_sha = sha256_file(dat_path)
    step = 0
    inc = 0

    reactions: list[dict[str, Any]] = []
    heat_flows: list[dict[str, Any]] = []
    modes: list[dict[str, Any]] = []
    buckling_factors: list[dict[str, Any]] = []
    total_effective_mass: dict[str, Any] | None = None
    temp_blocks: list[dict[str, Any]] = []
    has_disp_output = False
    has_stress_output = False
    has_eigen_banner = False
    has_buckle_banner = False

    pending: dict[str, Any] | None = None
    section: str | None = None
    cur_temp_block: dict[str, Any] | None = None
    parse_errors = 0
    parse_diagnostics: list[str] = []

    def _abandon_pending(reason: str) -> None:
        nonlocal pending, parse_errors
        if pending is not None:
            parse_errors += 1
            parse_diagnostics.append(reason)
            pending = None

    with dat_path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            s = raw.strip()

            # Check section/record headers FIRST so a malformed/NaN pending record
            # can NEVER steal numbers from a following header line.
            m_step = _CCX_STEP_RE.match(raw)
            if m_step:
                _abandon_pending(f"Incomplete pending record before STEP header at line {lineno}.")
                step = int(m_step.group(1))
                section = None
                cur_temp_block = None
                continue

            m_inc = _CCX_INC_RE.match(raw)
            if m_inc:
                _abandon_pending(f"Incomplete pending record before INCREMENT header at line {lineno}.")
                inc = int(m_inc.group(1))
                section = None
                cur_temp_block = None
                continue

            m_f = _CCX_FORCE_RE.match(raw)
            if m_f:
                _abandon_pending(f"Incomplete pending record before force header at line {lineno}.")
                tm_pair = _try_parse_exact_time(m_f.group(2))
                section = None
                cur_temp_block = None
                if tm_pair is None:
                    parse_errors += 1
                    parse_diagnostics.append(f"Malformed/non-finite timestamp in force header at line {lineno}: {m_f.group(2)!r}.")
                else:
                    tm_f, tm_k = tm_pair
                    pending = {
                        "kind": "force",
                        "step": step,
                        "increment": inc,
                        "set": m_f.group(1),
                        "time": tm_f,
                        "time_key": tm_k,
                    }
                continue

            m_q = _CCX_HEAT_RE.match(raw)
            if m_q:
                _abandon_pending(f"Incomplete pending record before heat header at line {lineno}.")
                tm_pair = _try_parse_exact_time(m_q.group(2))
                section = None
                cur_temp_block = None
                if tm_pair is None:
                    parse_errors += 1
                    parse_diagnostics.append(f"Malformed/non-finite timestamp in heat header at line {lineno}: {m_q.group(2)!r}.")
                else:
                    tm_f, tm_k = tm_pair
                    pending = {
                        "kind": "heat",
                        "step": step,
                        "increment": inc,
                        "set": m_q.group(1),
                        "time": tm_f,
                        "time_key": tm_k,
                    }
                continue

            m_t = _CCX_TEMP_HDR_RE.match(raw)
            if m_t:
                _abandon_pending(f"Incomplete pending record before temperature header at line {lineno}.")
                tm_pair = _try_parse_exact_time(m_t.group(2))
                if tm_pair is None:
                    parse_errors += 1
                    parse_diagnostics.append(f"Malformed/non-finite timestamp in temperature header at line {lineno}: {m_t.group(2)!r}.")
                    section = None
                    cur_temp_block = None
                else:
                    tm_f, tm_k = tm_pair
                    cur_temp_block = {
                        "step": step,
                        "increment": inc,
                        "set": m_t.group(1),
                        "time": tm_f,
                        "time_key": tm_k,
                        "min": None,
                        "max": None,
                        "count": 0,
                        "line": lineno,
                    }
                    temp_blocks.append(cur_temp_block)
                    section = "TEMPS"
                continue

            if _CCX_DISP_HDR_RE.match(raw):
                _abandon_pending(f"Incomplete pending record before displacement header at line {lineno}.")
                has_disp_output = True
                section = None
                cur_temp_block = None
                continue

            if _CCX_STRESS_HDR_RE.match(raw):
                _abandon_pending(f"Incomplete pending record before stress header at line {lineno}.")
                has_stress_output = True
                section = None
                cur_temp_block = None
                continue

            compact_hdr = re.sub(r"\s+", "", raw).upper()
            if "EIGENVALUEOUTPUT" in compact_hdr:
                _abandon_pending(f"Incomplete pending record before EIGENVALUE header at line {lineno}.")
                has_eigen_banner = True
                section = "EIGEN"
                cur_temp_block = None
                continue
            if "BUCKLINGFACTOROUTPUT" in compact_hdr:
                _abandon_pending(f"Incomplete pending record before BUCKLING header at line {lineno}.")
                has_buckle_banner = True
                section = "BUCKLE"
                cur_temp_block = None
                continue
            if "TOTALEFFECTIVEMASS" in compact_hdr:
                _abandon_pending(f"Incomplete pending record before TOTAL EFFECTIVE MASS header at line {lineno}.")
                section = None
                cur_temp_block = None
                pending = {"kind": "total_mass"}
                continue
            if "PARTICIPATIONFACTORS" in compact_hdr or "EFFECTIVEMODALMASS" in compact_hdr:
                _abandon_pending(f"Incomplete pending record before modal-mass header at line {lineno}.")
                section = None
                cur_temp_block = None
                continue

            if pending is not None:
                if not s:
                    continue
                kind = pending["kind"]
                if kind == "total_mass" and ("COMPONENT" in s.upper() or "ROTATION" in s.upper()):
                    continue
                toks = s.split()
                parsed_vals = [_try_parse_finite_float(t) for t in toks]
                if not toks or any(v is None for v in parsed_vals):
                    parse_errors += 1
                    parse_diagnostics.append(f"Malformed or non-finite numeric token in {kind} record at line {lineno}: {s!r}")
                    pending = None
                    continue
                nums = [v for v in parsed_vals if v is not None]
                if kind == "force":
                    if len(nums) == 3:
                        fx, fy, fz = nums[0], nums[1], nums[2]
                        mag = math.hypot(fx, fy, fz)
                        if not math.isfinite(mag):
                            parse_errors += 1
                            parse_diagnostics.append(f"Reaction magnitude overflow at line {lineno}.")
                        else:
                            reactions.append({
                                "step": pending["step"],
                                "increment": pending["increment"],
                                "set": pending["set"],
                                "time": pending["time"],
                                "time_key": pending["time_key"],
                                "fx": fx,
                                "fy": fy,
                                "fz": fz,
                                "magnitude": mag,
                                "line": lineno,
                            })
                        pending = None
                    else:
                        parse_errors += 1
                        parse_diagnostics.append(f"Malformed force data line at line {lineno}: {s!r}")
                        pending = None
                    continue
                if kind == "heat":
                    if len(nums) == 1:
                        heat_flows.append({
                            "step": pending["step"],
                            "increment": pending["increment"],
                            "set": pending["set"],
                            "time": pending["time"],
                            "time_key": pending["time_key"],
                            "heat_flow": nums[0],
                            "line": lineno,
                        })
                        pending = None
                    else:
                        parse_errors += 1
                        parse_diagnostics.append(f"Malformed heat-flow data line at line {lineno}: {s!r}")
                        pending = None
                    continue
                if kind == "total_mass":
                    if len(nums) == 6:
                        total_effective_mass = {
                            "mass_x": nums[0],
                            "mass_y": nums[1],
                            "mass_z": nums[2],
                            "rot_x": nums[3],
                            "rot_y": nums[4],
                            "rot_z": nums[5],
                            "line": lineno,
                        }
                        pending = None
                        continue
                    parse_errors += 1
                    parse_diagnostics.append(f"Malformed total_effective_mass line at line {lineno}: {s!r}")
                    pending = None
                    continue

            if section == "EIGEN" and s:
                parts = s.split()
                if len(parts) >= 5 and parts[0].isdigit():
                    vals = [_try_parse_finite_float(parts[j]) for j in (1, 2, 3, 4)]
                    if any(v is None for v in vals):
                        parse_errors += 1
                        parse_diagnostics.append(f"Non-finite eigenvalue entry at line {lineno}.")
                    else:
                        modes.append({
                            "mode": int(parts[0]),
                            "eigenvalue": vals[0],
                            "freq_rad": vals[1],
                            "freq_hz": vals[2],
                            "imag_rad": vals[3],
                            "line": lineno,
                        })
            elif section == "BUCKLE" and s:
                parts = s.split()
                if len(parts) >= 2 and parts[0].isdigit():
                    bf = _try_parse_finite_float(parts[1])
                    if bf is None:
                        parse_errors += 1
                        parse_diagnostics.append(f"Non-finite buckling factor at line {lineno}.")
                    else:
                        buckling_factors.append({
                            "mode": int(parts[0]),
                            "buckling_factor": bf,
                            "line": lineno,
                        })
            elif section == "TEMPS" and cur_temp_block is not None and s:
                parts = s.split()
                if len(parts) == 2 and parts[0].isdigit():
                    tv = _try_parse_finite_float(parts[1])
                    if tv is None:
                        parse_errors += 1
                        parse_diagnostics.append(f"Non-finite nodal temperature at line {lineno}.")
                        continue
                    cur_temp_block["count"] += 1
                    cur_temp_block["min"] = tv if cur_temp_block["min"] is None else min(cur_temp_block["min"], tv)
                    cur_temp_block["max"] = tv if cur_temp_block["max"] is None else max(cur_temp_block["max"], tv)

    _abandon_pending("Incomplete pending record at end of CalculiX .dat file.")

    siblings: dict[str, Any] = {}
    resolved_inp: Path | None = None
    if inp_path is not None:
        resolved_inp = Path(inp_path)
        if not resolved_inp.is_file():
            raise FileNotFoundError(f"CalculiX input deck not found: {resolved_inp}")
        siblings["inp"] = _parse_ccx_inp_summary(resolved_inp)
    if include_siblings:
        sta_path = dat_path.with_suffix(".sta")
        if sta_path.is_file():
            siblings["sta"] = _parse_ccx_sta(sta_path)
        log_path = dat_path.with_suffix(".log")
        if log_path.is_file():
            siblings["log"] = _parse_ccx_log(log_path)
        if resolved_inp is None:
            sib_inp = dat_path.with_suffix(".inp")
            if sib_inp.is_file():
                resolved_inp = sib_inp
                siblings["inp"] = _parse_ccx_inp_summary(sib_inp)

    # Deterministic analysis_kind detection from raw .inp + .dat (never from CLI overrides).
    # X1: check conflicts before priorities; never promote bare U/S/RF tables without .inp step to 'static'.
    inp_kinds = _detect_ccx_inp_analysis_kinds(resolved_inp) if resolved_inp is not None else []
    detected_kinds: list[str] = list(inp_kinds)
    has_struct_dat = bool(reactions or has_disp_output or has_stress_output)
    has_therm_dat = bool(heat_flows or temp_blocks)
    if has_eigen_banner or modes:
        if "modal" not in detected_kinds:
            detected_kinds.append("modal")
    if has_buckle_banner or buckling_factors:
        if "buckling" not in detected_kinds:
            detected_kinds.append("buckling")
    if not inp_kinds:
        # Without an explicit .inp step header, only unambiguous modal/buckling/thermal-only
        # banners classify directly; bare displacement/stress/force output remains 'unknown',
        # and modal/buckling mixed with structural or thermal output fails closed to 'unknown'.
        if has_eigen_banner or modes or has_buckle_banner or buckling_factors:
            if has_struct_dat and "static" not in detected_kinds:
                detected_kinds.append("static")
            if has_therm_dat and "thermal" not in detected_kinds:
                detected_kinds.append("thermal")
        elif has_therm_dat and not has_struct_dat:
            if "thermal" not in detected_kinds:
                detected_kinds.append("thermal")
    else:
        # Guard against .dat contradicting .inp (e.g. *HEAT TRANSFER .inp paired with structural .dat,
        # or *STATIC .inp paired with thermal-only .dat).
        if has_struct_dat and "thermal" in detected_kinds and "static" not in detected_kinds and "thermo_mechanical" not in detected_kinds:
            detected_kinds.append("static")
        if has_therm_dat and not has_struct_dat and "thermal" not in detected_kinds and "thermo_mechanical" not in detected_kinds:
            detected_kinds.append("thermal")
    analysis_kind = _resolve_primary_analysis_kind(detected_kinds)
    analysis_kinds = list(dict.fromkeys(detected_kinds))

    t_min = min((b["min"] for b in temp_blocks if b["min"] is not None), default=None)
    t_max = max((b["max"] for b in temp_blocks if b["max"] is not None), default=None)
    total_mass: float | None = None
    mass_kind: str | None = None
    if total_effective_mass is not None:
        mx = total_effective_mass["mass_x"]
        my = total_effective_mass["mass_y"]
        mz = total_effective_mass["mass_z"]
        m_hi = max(mx, my, mz)
        m_lo = min(mx, my, mz)
        if m_hi > 0.0 and (m_hi - m_lo) / m_hi <= 0.01:
            total_mass = mx
            mass_kind = "total_effective_modal_mass_xyz"
        else:
            mass_kind = "anisotropic_effective_modal_mass"

    log_info = siblings.get("log", {})
    ccx_errors = log_info.get("errors", 0) + parse_errors
    ccx_warnings = log_info.get("warnings", 0)
    sta_incs = siblings.get("sta", {}).get("converged_increments")
    if "log" in siblings:
        ccx_completed = bool(log_info["job_finished"] and ccx_errors == 0)
        completion_evidence = "log_job_finished" if ccx_completed else "log_incomplete_or_errors"
    elif sta_incs is not None and sta_incs > 0:
        ccx_completed = (parse_errors == 0)
        completion_evidence = "sta_converged" if ccx_completed else "parse_errors_in_dat"
    else:
        # Fail closed: a bare .dat without .log ("Job finished") or converged .sta
        # cannot prove normal solver completion (guards against truncated outputs).
        ccx_completed = False
        completion_evidence = "unverified_missing_log_and_sta"

    heat_by_step, heat_time_mismatch, heat_time_diags, final_heat_idx = _analyze_heat_flows_by_step(heat_flows)

    input_files: list[dict[str, str]] = [
        {"role": "primary_output", "path": str(dat_path), "sha256": dat_sha}
    ]
    for role in ("inp", "sta", "log"):
        sib = siblings.get(role)
        if isinstance(sib, dict) and sib.get("path") and sib.get("sha256"):
            input_files.append({"role": role, "path": str(sib["path"]), "sha256": str(sib["sha256"])})

    return {
        "schema": SCHEMA_VERSION,
        "solver": "CalculiX",
        "analysis_kind": analysis_kind,
        "analysis_kinds": analysis_kinds,
        "primary_artifact": {
            "path": str(dat_path),
            "sha256": dat_sha,
        },
        "input_files": input_files,
        "siblings": siblings,
        "model": {
            "nodes": siblings.get("inp", {}).get("nodes"),
            "elements": siblings.get("inp", {}).get("elements_total"),
            "element_types": siblings.get("inp", {}).get("element_types", {}),
            "total_mass": total_mass,
            "mass_kind": mass_kind,
            "total_effective_mass": total_effective_mass,
        },
        "diagnostics": {
            "errors": ccx_errors,
            "parse_errors": parse_errors,
            "parse_diagnostics": parse_diagnostics,
            "warnings": ccx_warnings,
            "shape_warnings": 0,
            "converged_increments": sta_incs,
            "run_completed": ccx_completed,
            "completion_evidence": completion_evidence,
            "journal_conflict": False,
            "heat_time_mismatch": heat_time_mismatch,
            "heat_time_diagnostics": heat_time_diags,
        },
        "results": {
            "reactions": reactions,
            "heat_flows": heat_flows,
            "heat_balance_by_step": heat_by_step,
            "final_heat_group_index": final_heat_idx,
            "modes_hz": modes,
            "buckling_factors": buckling_factors,
            "temperature_bounds": {"min": t_min, "max": t_max, "blocks": temp_blocks}
            if temp_blocks
            else None,
        },
    }


def extract_mapdl(out_path: Path, *, include_siblings: bool = True) -> dict[str, Any]:
    out_path = Path(out_path)
    if not out_path.is_file():
        raise FileNotFoundError(f"MAPDL output file not found: {out_path}")

    out_sha = sha256_file(out_path)

    version: str | None = None
    title: str | None = None
    analysis_types: list[str] = []
    run_completed = False

    nodes: int | None = None
    elements: int | None = None
    contact_elements: int | None = None
    dofs: int | None = None
    element_types: dict[str, int] = {}

    mass_records: list[dict[str, Any]] = []
    fsum_buf: dict[str, tuple[float, int, str]] = {}
    reactions: list[dict[str, Any]] = []
    heat_flows: list[dict[str, Any]] = []
    modes_by_num: dict[int, dict[str, Any]] = {}
    buckling_factors: list[dict[str, Any]] = []
    warnings_reported: int | None = None
    errors_reported: int | None = None
    shape_warnings = 0

    in_model_summary = False
    in_elem_type_table = False
    in_part_x = False
    in_lanczos_freq = False
    seen_buckling_context = False
    mapdl_has_static = False
    mapdl_has_modal = False
    mapdl_has_buckling = False
    mapdl_has_thermal_type = False
    mapdl_has_thermal_load = False
    mapdl_has_thermal_bc = False
    mapdl_has_disp_out = False
    last_antype: str | None = None
    cur_step: int | None = None
    cur_substep: int | None = None
    cur_time: float | None = None
    cur_time_key: str | None = None
    parse_errors = 0
    parse_diagnostics: list[str] = []

    def flush_fsum() -> None:
        nonlocal fsum_buf, parse_errors
        if not fsum_buf:
            return
        step_meta: dict[str, Any] = {}
        if cur_step is not None or cur_substep is not None or cur_time_key is not None:
            step_meta = {
                "step": cur_step,
                "increment": cur_substep,
                "time": _norm_time(cur_time),
                "time_key": cur_time_key,
            }
        if "HEAT" in fsum_buf:
            val, ln, pname = fsum_buf["HEAT"]
            rec: dict[str, Any] = {"set": "FSUM", "param": pname, "heat_flow": val, "line": ln}
            rec.update(step_meta)
            heat_flows.append(rec)
        if any(k in fsum_buf for k in ("FX", "FY", "FZ")):
            fx, lnx, _ = fsum_buf.get("FX", (0.0, 0, ""))
            fy, lny, _ = fsum_buf.get("FY", (0.0, 0, ""))
            fz, lnz, _ = fsum_buf.get("FZ", (0.0, 0, ""))
            ln = min(x for x in (lnx, lny, lnz) if x > 0)
            mag = math.hypot(fx, fy, fz)
            if not math.isfinite(mag):
                parse_errors += 1
                parse_diagnostics.append(f"MAPDL FSUM reaction magnitude overflow at line {ln}.")
            else:
                rec_r: dict[str, Any] = {
                    "set": "FSUM",
                    "fx": fx,
                    "fy": fy,
                    "fz": fz,
                    "magnitude": mag,
                    "line": ln,
                }
                rec_r.update(step_meta)
                reactions.append(rec_r)
        fsum_buf = {}

    with out_path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            if "RUN COMPLETED" in raw:
                run_completed = True
            if "violates shape warning limits" in raw or "shape warning limit" in raw.lower():
                shape_warnings += 1

            m_ver = _MAPDL_VERSION_RE.search(raw)
            if m_ver:
                version = " ".join(m_ver.group(1).split())

            m_mass = _MAPDL_MASS_RE.match(raw)
            if m_mass:
                mv = _try_parse_finite_float(m_mass.group(1))
                if mv is None:
                    parse_errors += 1
                    parse_diagnostics.append(f"Malformed/non-finite TOTAL MASS at line {lineno}: {m_mass.group(1)!r}.")
                else:
                    mass_records.append({"value": mv, "line": lineno})
                continue

            m_w = _MAPDL_WARN_RE.search(raw)
            if m_w:
                warnings_reported = int(m_w.group(1))
                continue

            m_e = _MAPDL_ERR_RE.search(raw)
            if m_e:
                errors_reported = int(m_e.group(1))
                continue

            if "SUMMATION POINT=" in raw:
                flush_fsum()
            elif "SOLUTION IS DONE" in raw:
                flush_fsum()
                cur_step = None
                cur_substep = None
                cur_time = None
                cur_time_key = None

            m_step = _MAPDL_STEP_SUBSTEP_RE.search(raw)
            m_sub_only = _MAPDL_SUBSTEP_ONLY_RE.search(raw) if not m_step else None
            # Only parse TIME= inline on LOAD STEP/SUBSTEP lines, or as leading TIME=/TIME/FREQUENCY=;
            # unconditionally ignore wall-clock HH:MM:SS banners (e.g. "TIME = 03:52:36", "CP = ... TIME= 10:11:12")
            # and non-solution profiling lines ("ELAPSED TIME =", "CPU TIME =").
            m_time = (
                _MAPDL_INLINE_TIME_RE.search(raw)
                if (m_step or m_sub_only)
                else _MAPDL_SOL_TIME_RE.search(raw)
            )
            if m_time and _MAPDL_WALLCLOCK_TOK_RE.fullmatch(m_time.group(1)):
                m_time = None

            if m_step:
                new_step = int(m_step.group(1))
                new_substep = int(m_step.group(2)) if m_step.group(2) is not None else None
                new_time: float | None = None
                new_time_key: str | None = None
                if m_time:
                    parsed_pair = _try_parse_exact_time(m_time.group(1))
                    if parsed_pair is None:
                        flush_fsum()
                        parse_errors += 1
                        parse_diagnostics.append(
                            f"Malformed/non-finite MAPDL TIME token {m_time.group(1)!r} at line {lineno}."
                        )
                    else:
                        new_time, new_time_key = parsed_pair
                if (new_step, new_substep, new_time_key) != (cur_step, cur_substep, cur_time_key):
                    flush_fsum()
                cur_step = new_step
                cur_substep = new_substep
                cur_time = new_time
                cur_time_key = new_time_key
            elif m_sub_only:
                new_substep = int(m_sub_only.group(1))
                new_time = None
                new_time_key = None
                if m_time:
                    parsed_pair = _try_parse_exact_time(m_time.group(1))
                    if parsed_pair is None:
                        flush_fsum()
                        parse_errors += 1
                        parse_diagnostics.append(
                            f"Malformed/non-finite MAPDL TIME token {m_time.group(1)!r} at line {lineno}."
                        )
                    else:
                        new_time, new_time_key = parsed_pair
                if (cur_step, new_substep, new_time_key) != (cur_step, cur_substep, cur_time_key):
                    flush_fsum()
                cur_substep = new_substep
                cur_time = new_time
                cur_time_key = new_time_key
            elif m_time:
                parsed_pair = _try_parse_exact_time(m_time.group(1))
                if parsed_pair is None:
                    flush_fsum()
                    parse_errors += 1
                    parse_diagnostics.append(
                        f"Malformed/non-finite MAPDL TIME token {m_time.group(1)!r} at line {lineno}."
                    )
                    cur_time = None
                    cur_time_key = None
                else:
                    nt, ntk = parsed_pair
                    if ntk != cur_time_key:
                        flush_fsum()
                        cur_time = nt
                        cur_time_key = ntk

            m_fsum = _MAPDL_FSUM_GET_RE.match(raw)
            if m_fsum:
                param_name = m_fsum.group(1)
                comp = m_fsum.group(2).upper()
                val = _try_parse_finite_float(m_fsum.group(3))
                if val is None:
                    parse_errors += 1
                    parse_diagnostics.append(
                        f"Malformed/non-finite MAPDL FSUM {comp} value at line {lineno}: {m_fsum.group(3)!r}."
                    )
                else:
                    if comp in fsum_buf:
                        flush_fsum()
                    fsum_buf[comp] = (val, lineno, param_name)
                continue

            # X2: strip inline APDL comments starting with '!' BEFORE scanning any command or banner.
            code_part = raw.split("!", 1)[0]
            code_up = code_part.upper()
            m_antype = _MAPDL_ANTYPE_RE.search(code_part)
            if m_antype:
                at_tok = m_antype.group(1).upper()
                if at_tok in ("STATIC", "0"):
                    mapdl_has_static = True
                    last_antype = "static"
                elif at_tok in ("BUCKLE", "1"):
                    seen_buckling_context = True
                    mapdl_has_buckling = True
                    last_antype = "buckling"
                elif at_tok in ("MODAL", "2"):
                    mapdl_has_modal = True
                    last_antype = "modal"
            if re.search(r"\bBUCKLING\s+ANALYSIS\b", code_up):
                seen_buckling_context = True
                mapdl_has_buckling = True
            if re.search(r"\bMODAL\s+ANALYSIS\b", code_up):
                mapdl_has_modal = True
            if re.search(r"\bTHERMAL\s+ANALYSIS\b", code_up):
                mapdl_has_thermal_type = True
            if _MAPDL_THERMAL_LOAD_RE.search(code_part):
                mapdl_has_thermal_load = True
            if _MAPDL_THERMAL_BC_RE.search(code_part):
                mapdl_has_thermal_bc = True
            if _MAPDL_DISP_OUT_RE.search(code_part):
                mapdl_has_disp_out = True

            m_bf = _MAPDL_FREQ_GET_RE.match(raw)
            if m_bf and seen_buckling_context:
                bf_v = _try_parse_finite_float(m_bf.group(1))
                if bf_v is None:
                    parse_errors += 1
                    parse_diagnostics.append(
                        f"Malformed/non-finite MAPDL buckling factor at line {lineno}: {m_bf.group(1)!r}."
                    )
                else:
                    # Bind buckling mode to explicit SUBSTEP when present (never mislabel mode 2 as mode 1).
                    b_mode = cur_substep if cur_substep is not None else (len(buckling_factors) + 1)
                    buckling_factors.append({
                        "mode": b_mode,
                        "buckling_factor": bf_v,
                        "line": lineno,
                    })
                continue

            if "--- M O D E L   S U M M A R Y ---" in raw:
                in_model_summary = True
                in_elem_type_table = False
                continue

            if in_model_summary:
                if raw.startswith("--- ") and "M O D E L   S U M M A R Y" not in raw:
                    in_model_summary = False
                    in_elem_type_table = False
                else:
                    m_t = _MAPDL_TITLE_RE.match(raw)
                    if m_t:
                        title = m_t.group(1)
                    parts = raw.split()
                    if len(parts) >= 2 and parts[0] == "Elements" and parts[1].isdigit():
                        if "(all)" in raw:
                            elements = int(parts[1])
                        elif "(contact" in raw:
                            contact_elements = int(parts[1])
                    elif len(parts) == 2 and parts[0] == "Nodes" and parts[1].isdigit():
                        nodes = int(parts[1])
                    elif len(parts) == 2 and parts[0] == "DOFs" and parts[1].isdigit():
                        dofs = int(parts[1])
                    elif len(parts) == 2 and parts[0] == "Type" and parts[1] == "Number":
                        in_elem_type_table = True
                    elif in_elem_type_table:
                        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                            element_types[f"TYPE_{parts[0]}"] = int(parts[1])
                        elif not raw.strip():
                            in_elem_type_table = False

            m_at = _MAPDL_ANALYSIS_RE.match(raw)
            if m_at:
                at = m_at.group(1)
                if at not in analysis_types:
                    analysis_types.append(at)
                at_up = at.upper()
                if "BUCKL" in at_up:
                    seen_buckling_context = True
                    mapdl_has_buckling = True
                elif "MODAL" in at_up:
                    mapdl_has_modal = True
                elif "THERM" in at_up:
                    mapdl_has_thermal_type = True
                elif "STATIC" in at_up:
                    mapdl_has_static = True

            if "PARTICIPATION FACTOR CALCULATION" in raw:
                mapdl_has_modal = True
                in_part_x = ("X  DIRECTION" in raw)
                in_lanczos_freq = False
                continue
            if "*** FREQUENCIES FROM BLOCK LANCZOS ITERATION ***" in raw:
                mapdl_has_modal = True
                in_lanczos_freq = True
                in_part_x = False
                continue

            if in_part_x:
                parts = raw.split()
                if len(parts) >= 8 and parts[0].isdigit():
                    m_idx = int(parts[0])
                    freq = _try_parse_finite_float(parts[1])
                    if freq is None:
                        parse_errors += 1
                        parse_diagnostics.append(f"Non-finite MAPDL modal frequency at line {lineno}.")
                    else:
                        modes_by_num[m_idx] = {"mode": m_idx, "freq_hz": freq, "line": lineno}
                elif "SUM OF EFFECTIVE MASSES" in raw:
                    in_part_x = False
            elif in_lanczos_freq:
                parts = raw.split()
                if len(parts) == 2 and parts[0].isdigit():
                    m_idx = int(parts[0])
                    freq = _try_parse_finite_float(parts[1])
                    if freq is None:
                        parse_errors += 1
                        parse_diagnostics.append(f"Non-finite MAPDL Lanczos frequency at line {lineno}.")
                    else:
                        modes_by_num.setdefault(m_idx, {"mode": m_idx, "freq_hz": freq, "line": lineno})
                elif "PARTICIPATION" in raw or "S O L U T I O N" in raw:
                    in_lanczos_freq = False

    flush_fsum()

    siblings: dict[str, Any] = {}
    err_file_ambiguous = False
    err_file_candidates: list[str] = []
    if include_siblings:
        stem_err = out_path.with_suffix(".err")
        err_path: Path | None = None
        err_resolution: str | None = None
        if stem_err.is_file():
            err_path = stem_err
            err_resolution = "stem_match"
        else:
            # Addendum 1.2.1 §A2 (F2): fallback to default `file.err` ONLY when BOTH:
            #   (a) there is exactly one `.err` file in the directory and its name is `file.err` (case-insensitive), AND
            #   (b) there is exactly one `.out` file in the directory (isolated single-run folder).
            dir_errs = sorted(
                p for p in out_path.parent.iterdir()
                if p.is_file() and p.suffix.lower() == ".err"
            )
            dir_outs = sorted(
                p for p in out_path.parent.iterdir()
                if p.is_file() and p.suffix.lower() == ".out"
            )
            if (
                len(dir_errs) == 1
                and dir_errs[0].name.lower() == "file.err"
                and len(dir_outs) == 1
            ):
                err_path = dir_errs[0]
                err_resolution = "mapdl_default_file_err"
            elif dir_errs:
                # Shared folder (>=2 .out files with file.err) or multiple/foreign .err files: NEVER guess!
                err_file_ambiguous = True
                err_file_candidates = [p.name for p in dir_errs]

        if err_path is not None:
            err_warns = 0
            err_errs = 0
            err_shape = 0
            with err_path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if "*** WARNING ***" in line:
                        err_warns += 1
                    elif "*** ERROR ***" in line:
                        err_errs += 1
                    if "violates shape warning limits" in line or "shape warning limit" in line.lower():
                        err_shape += 1
            siblings["err"] = {
                "path": str(err_path),
                "sha256": sha256_file(err_path),
                "resolution": err_resolution,
                "warnings": err_warns,
                "errors": err_errs,
                "shape_warnings": err_shape,
            }
            if shape_warnings == 0 and err_shape > 0:
                shape_warnings = err_shape

    modes_sorted = [modes_by_num[k] for k in sorted(modes_by_num)]
    total_mass = mass_records[-1]["value"] if mass_records else None
    err_file_errors = siblings["err"]["errors"] if "err" in siblings else None
    err_candidates = [v for v in (errors_reported, err_file_errors) if v is not None]
    err_count = (max(err_candidates) if err_candidates else 0) + parse_errors
    if parse_errors > 0:
        run_completed = False
    journal_conflict = (
        errors_reported is not None
        and err_file_errors is not None
        and errors_reported != err_file_errors
    )
    warn_candidates = [
        v for v in (warnings_reported, siblings["err"]["warnings"] if "err" in siblings else None)
        if v is not None
    ]
    warn_count = max(warn_candidates) if warn_candidates else 0

    heat_by_step, heat_time_mismatch, heat_time_diags, final_heat_idx = _analyze_heat_flows_by_step(heat_flows)

    # Deterministic MAPDL analysis_kind detection from raw .out markers.
    # Note: in MAPDL, steady-state thermal also uses ANTYPE,STATIC, so thermal BCs/heat output
    # without structural reactions/displacements classifies as 'thermal', not structural 'static'.
    mapdl_has_struct_out = bool(reactions or mapdl_has_disp_out)
    mapdl_has_therm_out = bool(heat_flows or mapdl_has_thermal_bc or mapdl_has_thermal_type)
    mapdl_kinds: list[str] = []
    if mapdl_has_struct_out and (mapdl_has_thermal_load or mapdl_has_therm_out):
        mapdl_kinds.append("thermo_mechanical")
    elif mapdl_has_therm_out and not mapdl_has_struct_out:
        mapdl_kinds.append("thermal")
    elif mapdl_has_static and mapdl_has_thermal_load:
        mapdl_kinds.append("thermo_mechanical")
    elif mapdl_has_static or mapdl_has_struct_out:
        mapdl_kinds.append("static")
    if mapdl_has_modal or modes_sorted:
        if "modal" not in mapdl_kinds:
            mapdl_kinds.append("modal")
    if mapdl_has_buckling or buckling_factors:
        if "buckling" not in mapdl_kinds:
            mapdl_kinds.append("buckling")

    # X2: conflicting mixed steps (e.g. MODAL ANALYSIS + PRNSOL,U or ANTYPE,2 + ANTYPE,STATIC)
    # fail closed to 'unknown'. Only genuine pre-stressed/1g-checked MAPDL buckling or modal runs
    # (final ANTYPE/Analysis Type = buckling/modal, actual extracted factors/modes, no PRNSOL,U)
    # resolve to 'buckling' or 'modal'.
    kset_m = set(mapdl_kinds)
    last_at_up = analysis_types[-1].upper() if analysis_types else ""
    if (
        kset_m == {"static", "buckling"}
        and bool(buckling_factors)
        and not mapdl_has_disp_out
        and (last_antype == "buckling" or "BUCKL" in last_at_up)
    ):
        analysis_kind = "buckling"
    elif (
        kset_m == {"static", "modal"}
        and bool(modes_sorted)
        and not mapdl_has_disp_out
        and (last_antype == "modal" or "MODAL" in last_at_up)
    ):
        analysis_kind = "modal"
    else:
        analysis_kind = _resolve_primary_analysis_kind(mapdl_kinds)

    input_files: list[dict[str, str]] = [
        {"role": "primary_output", "path": str(out_path), "sha256": out_sha}
    ]
    if "err" in siblings:
        input_files.append({
            "role": "err",
            "path": str(siblings["err"]["path"]),
            "sha256": str(siblings["err"]["sha256"]),
        })

    return {
        "schema": SCHEMA_VERSION,
        "solver": "Ansys MAPDL",
        "solver_version": version,
        "title": title,
        "analysis_types": analysis_types,
        "analysis_kind": analysis_kind,
        "analysis_kinds": mapdl_kinds,
        "primary_artifact": {
            "path": str(out_path),
            "sha256": out_sha,
        },
        "input_files": input_files,
        "siblings": siblings,
        "model": {
            "nodes": nodes,
            "elements": elements,
            "contact_elements": contact_elements,
            "dofs": dofs,
            "element_types": element_types,
            "total_mass": total_mass,
            "mass_kind": "total_structural_mass" if total_mass is not None else None,
            "mass_records": mass_records,
        },
        "diagnostics": {
            "errors": err_count,
            "parse_errors": parse_errors,
            "parse_diagnostics": parse_diagnostics,
            "out_errors": errors_reported,
            "err_file_errors": err_file_errors,
            "err_file_ambiguous": err_file_ambiguous,
            "err_file_candidates": err_file_candidates,
            "journal_conflict": journal_conflict,
            "warnings": warn_count,
            "shape_warnings": shape_warnings,
            "run_completed": run_completed,
            "completion_evidence": (
                "parse_errors_in_out"
                if parse_errors > 0
                else ("mapdl_run_completed" if run_completed else "missing_run_completed_banner")
            ),
            "heat_time_mismatch": heat_time_mismatch,
            "heat_time_diagnostics": heat_time_diags,
        },
        "results": {
            "reactions": reactions,
            "heat_flows": heat_flows,
            "heat_balance_by_step": heat_by_step,
            "final_heat_group_index": final_heat_idx,
            "modes_hz": modes_sorted,
            "buckling_factors": buckling_factors,
            "temperature_bounds": None,
        },
    }


def _convert_quantity(value: float, kind: str, unit_system: str | None, temp_unit: str = "K") -> tuple[float, str]:
    """Convert raw solver scalar into Triad 1.0 §4 canonical physical unit when unit_system is declared."""
    if kind == "dimensionless":
        return float(value), "dimensionless"
    if kind == "temp":
        return float(value), (temp_unit if unit_system is not None else "solver_native")
    if unit_system is None:
        return float(value), "solver_native"
    scale, unit = _UNIT_SYSTEM_CONVERSIONS[unit_system][kind]
    return float(value) * scale, unit


def _normalize_expected_ports(expected_ports: Sequence[str] | str | None) -> list[str] | None:
    """Validate and normalize an explicit expected heat-port list (order-insensitive matching)."""
    if expected_ports is None:
        return None
    if isinstance(expected_ports, str):
        raw_items = [p.strip() for p in expected_ports.split(",")]
    elif isinstance(expected_ports, Sequence) and not isinstance(expected_ports, (bytes, bytearray)):
        raw_items = []
        for item in expected_ports:
            if not isinstance(item, str):
                raise ValueError(f"expected_ports entries must be strings; got {item!r}")
            for piece in item.split(","):
                raw_items.append(piece.strip())
    else:
        raise ValueError("expected_ports must be a string, sequence of strings, or None")
    if not raw_items or any(not p for p in raw_items):
        raise ValueError(f"expected_ports must contain non-empty port names; got {expected_ports!r}")
    if len(set(raw_items)) != len(raw_items):
        raise ValueError(f"Duplicate port name(s) in expected_ports: {raw_items!r}")
    return raw_items


_TEMP_CSV_HDR_TOKEN_RE = re.compile(r"^[A-Za-zΔ][A-Za-z0-9_ ()\[\]/°Δμ-]*$")
_TEMP_CSV_DELTA_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:deltak|deltac|delta_?k|delta_?c|delta_?t|dt|dtemp|"
    r"temp_?(?:rise|drop|diff|delta)|temperature_?(?:rise|drop|diff|delta))(?:$|[^a-z0-9])|"
    r"_delta[kc](?:$|[^a-z0-9])|[Δ]\s*[tkc]",
    re.IGNORECASE,
)
_TEMP_CSV_BRACKET_RE = re.compile(r"[\(\[]\s*([^\)\]]+?)\s*[\)\]]")
_TEMP_CSV_UNSUPPORTED_SCALE_RE = re.compile(
    r"(?:^|[^A-Za-z0-9])(?:[munpkMcdμ]K|[munp]deg_?C|deg_?[FR]|°\s*[FR]|"
    r"milli_?kelvin|micro_?kelvin|fahrenheit|rankine)(?:$|[^A-Za-z0-9])|"
    r"(?:_[munpkMcdμ]K|_[FR]|_deg_?[FR])$",
)
_TEMP_CSV_UNSUPPORTED_SCALE_CI_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:deg_?[fr]|°\s*[fr]|milli_?kelvin|micro_?kelvin|fahrenheit|rankine)(?:$|[^a-z0-9])|"
    r"(?:_mk|_uk|_nk|_kk|_deg_?[fr])$",
    re.IGNORECASE,
)
_TEMP_CSV_DEGC_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:deg_?c|celsius|°\s*c)(?:$|[^a-z0-9])|_c$",
    re.IGNORECASE,
)
_TEMP_CSV_KELVIN_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:kelvin)(?:$|[^a-z0-9])|_k$",
    re.IGNORECASE,
)


def _validate_temp_csv_header(temp_hdr: str, *, temp_unit: str, label: str) -> str | None:
    """Validate explicit temperature scale/unit in a CSV column header against `--temp-unit` (F3).

    - Rejects temperature-difference headers (`temp_deltaK`, `temp_deltaC`, `dT`, `deltaT`,
      `temp_rise`, `temp_drop`, `ΔT`, etc.) for absolute temperature bounds (fail-closed!).
    - Rejects ANY explicit unit in brackets/parentheses (`[mK]`, `(uK)`, `[F]`, `[degR]`, etc.)
      or suffix (`temp_mK`, `temp_uK`, `temp_F`, `temp_degF`, etc.) that is not supported or
      does not match `--temp-unit` (NEVER reads `290 mK` as `290 K`!).
    - Rejects non-temperature dimensions/units in the header (e.g. `heat_W`, `disp_mm`).
    - Rejects explicit scale conflicts (e.g. `temp_degC` / `temp_C` with `--temp-unit K`,
      or `temp_K` with `--temp-unit degC`) without silent conversion.
    - Returns the matched header unit (`"K"` / `"degC"`) or `None` if header is scale-neutral
      (e.g. `temp`, `T`, `temperature`).
    """
    hdr = temp_hdr.strip()
    if _TEMP_CSV_DELTA_RE.search(hdr):
        raise ValueError(
            f"Temperature CSV header {hdr!r} in {label} declares a temperature difference (delta), "
            "which cannot be used as absolute temperature bounds"
        )

    # 1. Inspect any explicit bracketed/parenthesized unit annotation `[...]` / `(...)`:
    #    EVERY bracketed unit token must be an exact supported absolute temperature scale (K or degC)!
    bracket_units: list[str] = []
    for raw_b in _TEMP_CSV_BRACKET_RE.findall(hdr):
        b_norm = re.sub(r"\s+", "", raw_b).lower()
        if b_norm in ("k", "kelvin"):
            bracket_units.append("K")
        elif b_norm in ("c", "degc", "deg_c", "°c", "celsius"):
            bracket_units.append("degC")
        else:
            raise ValueError(
                f"Temperature CSV header {hdr!r} in {label} declares unsupported or non-matching "
                f"unit [{raw_b}] (expected {temp_unit!r})"
            )

    # Strip bracketed unit annotations before checking base identifier & suffix cues.
    base_hdr = _TEMP_CSV_BRACKET_RE.sub("", hdr).strip()

    # 2. Check catalog suffix & semantic dimension on identifier-style headers
    #    (e.g. temp_mK, temp_deltaK, temp_W, heat_W, disp_mm).
    ident_norm = re.sub(r"[\s\(\)\[\]]+", "_", base_hdr).strip("_")
    if ident_norm:
        # Reject any catalog suffix other than exact `_K` or `_degC` (catches `_mK`, `_deltaK`, `_W`, etc.!)
        matched_cat_suf: str | None = None
        for suf, _dim in units_check._SUFFIX_TO_DIMENSION:
            if ident_norm.endswith(suf) and len(ident_norm) > len(suf):
                matched_cat_suf = suf
                break
        if matched_cat_suf is None:
            ident_low = ident_norm.lower()
            for suf, _dim in units_check._SUFFIX_TO_DIMENSION:
                if ident_low.endswith(suf.lower()) and len(ident_low) > len(suf):
                    matched_cat_suf = suf
                    break
        if matched_cat_suf is not None and matched_cat_suf not in ("_K", "_degC"):
            raise ValueError(
                f"Temperature CSV header {hdr!r} in {label} declares unsupported suffix "
                f"{matched_cat_suf!r} for --temp-unit {temp_unit!r}"
            )

        inferred_dim, conflict = units_check.infer_metric_dimension(ident_norm)
        if conflict is not None:
            raise ValueError(f"Conflicting temperature CSV header {hdr!r} in {label}: {conflict}")
        if inferred_dim == "temperature_delta":
            raise ValueError(
                f"Temperature CSV header {hdr!r} in {label} implies temperature_delta, "
                "which cannot be used as absolute temperature bounds"
            )
        if inferred_dim is not None and inferred_dim != "temperature_abs":
            raise ValueError(
                f"Temperature CSV header {hdr!r} in {label} implies non-temperature dimension "
                f"{inferred_dim!r}; expected absolute temperature ({temp_unit})"
            )

    # 3. Reject unsupported temperature prefixes/scales outside brackets (temp_mK, temp_uK, temp_F, etc.)
    if _TEMP_CSV_UNSUPPORTED_SCALE_RE.search(base_hdr) or _TEMP_CSV_UNSUPPORTED_SCALE_CI_RE.search(base_hdr):
        raise ValueError(
            f"Temperature CSV header {hdr!r} in {label} declares an unsupported temperature scale/prefix "
            f"(expected {temp_unit!r})"
        )

    found_units: list[str] = list(bracket_units)
    if _TEMP_CSV_DEGC_RE.search(base_hdr):
        found_units.append("degC")
    if _TEMP_CSV_KELVIN_RE.search(base_hdr):
        found_units.append("K")

    unique_units = sorted(set(found_units))
    if len(unique_units) > 1:
        raise ValueError(f"Temperature CSV header {hdr!r} in {label} specifies conflicting scales {unique_units}")
    header_unit = unique_units[0] if unique_units else None
    if header_unit is not None and header_unit != temp_unit:
        raise ValueError(
            f"Temperature CSV header {hdr!r} in {label} declares scale {header_unit!r}, "
            f"conflicting with --temp-unit {temp_unit!r}; refusing silent scale mismatch without explicit conversion"
        )
    return header_unit


def _parse_temp_table_csv(
    csv_path: Path,
    *,
    expected_nodes: int | None = None,
    temp_unit: str = "K",
) -> dict[str, Any]:
    """Validate an external nodal temperature CSV (1-col raw MAPDL *VWRITE or 2-col node_id,temp).

    Fail-closed on missing/empty file, blank/NaN/Inf entries, non-positive/duplicate node IDs,
    delta-temperature or mismatched-scale CSV headers (F3), or node-count/index mismatch
    against the extracted solver model node count.
    """
    p = Path(csv_path)
    if not p.is_file():
        raise FileNotFoundError(f"Temperature table CSV not found: {p}")
    if temp_unit not in ("K", "degC"):
        raise ValueError(f"temp_unit must be 'K' or 'degC'; got {temp_unit!r}")

    t_min: float | None = None
    t_max: float | None = None
    row_count = 0
    fmt: str | None = None
    header_unit: str | None = None
    seen_node_ids: set[int] = set()
    max_node_id = 0
    min_node_id: int | None = None
    first_data_line = 0

    with p.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.reader(fh)
        for lineno, row in enumerate(reader, 1):
            if not row:
                raise ValueError(f"Empty blank row in temperature CSV {p.name}:{lineno}")
            cells = [c.strip() for c in row]
            if any(c == "" for c in cells):
                raise ValueError(f"Empty cell in temperature CSV {p.name}:{lineno}: {row!r}")
            if len(cells) not in (1, 2):
                raise ValueError(
                    f"Temperature CSV {p.name}:{lineno} must have 1 column (temp) or 2 columns (node_id,temp); "
                    f"got {len(cells)} columns: {row!r}"
                )
            # Optional header row on line 1 ONLY (strictly text header, never masking NaN/Inf!)
            if lineno == 1:
                if len(cells) == 1 and _try_parse_finite_float(cells[0]) is None and not _NONFINITE_TOK_RE.fullmatch(cells[0]):
                    if _TEMP_CSV_HDR_TOKEN_RE.fullmatch(cells[0]):
                        header_unit = _validate_temp_csv_header(
                            cells[0], temp_unit=temp_unit, label=f"{p.name}:{lineno}"
                        )
                        fmt = "single_col_vwrite"
                        continue
                elif len(cells) == 2 and not cells[0].isdigit() and _try_parse_finite_float(cells[1]) is None and not _NONFINITE_TOK_RE.fullmatch(cells[1]):
                    if _TEMP_CSV_HDR_TOKEN_RE.fullmatch(cells[0]) and _TEMP_CSV_HDR_TOKEN_RE.fullmatch(cells[1]):
                        header_unit = _validate_temp_csv_header(
                            cells[1], temp_unit=temp_unit, label=f"{p.name}:{lineno}"
                        )
                        fmt = "node_id_temp_csv"
                        continue

            cur_fmt = "single_col_vwrite" if len(cells) == 1 else "node_id_temp_csv"
            if fmt is None:
                fmt = cur_fmt
            elif fmt != cur_fmt:
                raise ValueError(
                    f"Inconsistent column count in temperature CSV {p.name}:{lineno} (expected {fmt}, got {len(cells)} cols)"
                )

            if cur_fmt == "single_col_vwrite":
                tv = _try_parse_finite_float(cells[0])
                if tv is None:
                    raise ValueError(
                        f"Malformed or non-finite temperature token in {p.name}:{lineno}: {cells[0]!r}"
                    )
                nid = row_count + 1
            else:
                if not re.fullmatch(r"\+?[0-9]+", cells[0]):
                    raise ValueError(f"Invalid node_id in {p.name}:{lineno}: {cells[0]!r}")
                nid = int(cells[0])
                if nid <= 0:
                    raise ValueError(f"Non-positive node_id {nid} in {p.name}:{lineno}")
                if nid in seen_node_ids:
                    raise ValueError(f"Duplicate node_id {nid} in {p.name}:{lineno}")
                seen_node_ids.add(nid)
                tv = _try_parse_finite_float(cells[1])
                if tv is None:
                    raise ValueError(
                        f"Malformed or non-finite temperature token in {p.name}:{lineno}: {cells[1]!r}"
                    )

            if first_data_line == 0:
                first_data_line = lineno
            row_count += 1
            if nid > max_node_id:
                max_node_id = nid
            if min_node_id is None or nid < min_node_id:
                min_node_id = nid
            t_min = tv if t_min is None else min(t_min, tv)
            t_max = tv if t_max is None else max(t_max, tv)

    if row_count == 0 or t_min is None or t_max is None:
        raise ValueError(f"Temperature CSV {p.name} contains no numeric data rows")

    if expected_nodes is not None:
        if row_count != expected_nodes:
            raise ValueError(
                f"Temperature CSV {p.name} row count ({row_count}) does not match solver model node count ({expected_nodes})"
            )
        if fmt == "node_id_temp_csv" and max_node_id > expected_nodes:
            raise ValueError(
                f"Temperature CSV {p.name} max node_id ({max_node_id}) exceeds solver model node count ({expected_nodes})"
            )

    return {
        "path": str(p),
        "sha256": sha256_file(p),
        "format": fmt,
        "rows": row_count,
        "min_node_id": min_node_id,
        "max_node_id": max_node_id,
        "min": t_min,
        "max": t_max,
        "unit": temp_unit,
        "header_unit": header_unit,
        "first_data_line": first_data_line,
    }


def _evaluate_heat_channel_completeness(
    evidence: dict[str, Any],
    expected_ports: list[str] | None,
) -> tuple[str | None, bool | None, list[str], list[str]]:
    """Determine `(scope, balance_complete, observed_ports, diagnostics)` for the final heat snapshot (§4.1).

    - Single/unnamed MAPDL `FSUM` without matching `expected_ports` -> `scope="local_observation"`,
      `balance_complete=False` (NEVER promoted to global `heat_flow_net` aggregate!).
    - Explicit `expected_ports` -> requires exact order-insensitive 1:1 match (including the
      legitimate single-port case `--expected-ports PLUG` for a single FSUM!).
    """
    res = evidence["results"]
    diag = evidence["diagnostics"]
    groups = res.get("heat_balance_by_step", [])
    final_idx = res.get("final_heat_group_index")
    if not groups:
        if expected_ports is not None:
            return (
                "local_observation",
                False,
                [],
                [f"Expected heat ports {expected_ports} but no heat-flow records were extracted."],
            )
        return None, None, [], []

    fg = groups[final_idx] if (final_idx is not None and 0 <= final_idx < len(groups)) else groups[-1]
    ports = fg.get("ports", [])
    is_fsum_only = bool(ports) and all(p.get("set") == "FSUM" for p in ports)
    raw_obs = [
        (str(p["param"]) if (p.get("set") == "FSUM" and p.get("param")) else str(p.get("set") or "<unnamed>"))
        for p in ports
    ]
    comp_diags: list[str] = []

    if diag.get("heat_time_mismatch"):
        comp_diags.append("heat_time_mismatch prevents a complete aggregate heat balance.")
        return "local_observation", False, raw_obs, comp_diags

    if fg.get("duplicate_sets"):
        comp_diags.append(f"Duplicate heat port(s) {fg['duplicate_sets']} in final snapshot.")
        return "local_observation", False, raw_obs, comp_diags

    if is_fsum_only:
        if len(raw_obs) != len(set(raw_obs)):
            comp_diags.append(f"Duplicate/ambiguous MAPDL FSUM observation(s) {raw_obs} in final snapshot.")
            return "local_observation", False, raw_obs, comp_diags
        if expected_ports is None:
            comp_diags.append(
                f"Unnamed MAPDL FSUM observation {raw_obs} without --expected-ports declaration: "
                "classified as local_observation (balance_complete=false)."
            )
            return "local_observation", False, raw_obs, comp_diags
        if len(expected_ports) == 1 and len(ports) == 1:
            # Legitimate single-port MAPDL case attested explicitly via --expected-ports <PORT>.
            return "aggregate_balance", True, list(expected_ports), []
        if len(ports) == len(expected_ports) and set(raw_obs) == set(expected_ports):
            return "aggregate_balance", True, raw_obs, []
        missing = sorted(set(expected_ports) - set(raw_obs))
        extra = sorted(set(raw_obs) - set(expected_ports))
        comp_diags.append(
            f"MAPDL FSUM channel mismatch: observed {raw_obs} vs expected_ports {expected_ports} "
            f"(missing={missing}, extra={extra})."
        )
        return "local_observation", False, raw_obs, comp_diags

    # Named sets (e.g. CalculiX RFL sets or mixed named ports)
    named_obs = [str(p.get("set") or "<unnamed>") for p in ports]
    if expected_ports is not None:
        if len(named_obs) == len(expected_ports) and set(named_obs) == set(expected_ports):
            return "aggregate_balance", True, named_obs, []
        missing = sorted(set(expected_ports) - set(named_obs))
        extra = sorted(set(named_obs) - set(expected_ports))
        comp_diags.append(
            f"Heat-port channel mismatch: observed {named_obs} vs expected_ports {expected_ports} "
            f"(missing={missing}, extra={extra})."
        )
        return "local_observation", False, named_obs, comp_diags

    return "aggregate_balance", True, named_obs, []


def _make_quantity(
    *,
    quantity_id: str,
    physical_meaning: str,
    value: float,
    unit: str,
    location: str,
    mode: str | None,
    step: int | None,
    increment: int | None,
    time: float | None,
    method: str,
    purpose: str,
    source_name: str,
    line: int | None,
    source_sha256: str,
    cad_sha256: str | None,
    mesh_sha256: str | None,
    sensitivity_margin_note: str | None = None,
    scope: str | None = None,
    balance_complete: bool | None = None,
    expected_ports: list[str] | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "schema": QUANTITY_SCHEMA_VERSION,
        "quantity_id": quantity_id,
        "physical_meaning": physical_meaning,
        "value": float(value),
        "unit": unit,
        "location": location,
        "mode": mode,
        "step": step,
        "increment": increment,
        "time": _norm_time(time),
        "method": method,
        "purpose": purpose,
        "uncertainty": {
            "kind": "gci_bound" if purpose == "absolute_accuracy" else "sensitivity_bound",
            "half_width": None,
            "unit": unit,
            "coverage_factor": None,
        },
        "load_drift_rel": None,
        "sensitivity_margin_note": sensitivity_margin_note,
        "source_ref": f"{source_name}:{line}" if line is not None else source_name,
        "source_sha256": source_sha256,
        "cad_sha256": cad_sha256,
        "mesh_sha256": mesh_sha256,
        "provenance": "computed_solver",
        "status": "DIAGNOSTIC",
    }
    if scope is not None:
        rec["scope"] = scope
    if balance_complete is not None:
        rec["balance_complete"] = balance_complete
    if expected_ports is not None:
        rec["expected_ports"] = list(expected_ports)
    return rec


def _unique_qid(base_id: str, used: set[str]) -> str:
    if base_id not in used:
        used.add(base_id)
        return base_id
    idx = 2
    while f"{base_id}_{idx}" in used:
        idx += 1
    cand = f"{base_id}_{idx}"
    used.add(cand)
    return cand


def build_quantities(
    evidence: dict[str, Any],
    *,
    mode: str | None = None,
    cad_sha256: str | None = None,
    purpose: str = "absolute_accuracy",
    unit_system: str | None = None,
    temp_unit: str = "K",
    expected_ports: Sequence[str] | str | None = None,
) -> list[dict[str, Any]]:
    """Build standardized `femis.quantity.v1` records directly from extracted solver evidence."""
    if purpose not in ("comparison", "absolute_accuracy"):
        raise ValueError(f"purpose must be 'comparison' or 'absolute_accuracy'; got {purpose!r}")
    if unit_system is not None and unit_system not in _UNIT_SYSTEM_CONVERSIONS:
        raise ValueError(
            f"unit_system must be one of {tuple(_UNIT_SYSTEM_CONVERSIONS)} or None; got {unit_system!r}"
        )
    if temp_unit not in ("K", "degC"):
        raise ValueError(f"temp_unit must be 'K' or 'degC'; got {temp_unit!r}")
    cad_hex = units_check.validate_sha256(cad_sha256, "cad_sha256", allow_none=True)
    exp_ports_norm = _normalize_expected_ports(expected_ports)
    if exp_ports_norm is None:
        ctx_ep = evidence.get("context", {}).get("expected_ports")
        if ctx_ep is not None:
            exp_ports_norm = _normalize_expected_ports(ctx_ep)

    solver = str(evidence["solver"])
    is_ccx = solver == "CalculiX"
    art = evidence["primary_artifact"]
    source_name = Path(art["path"]).name
    source_sha = str(art["sha256"])
    mesh_sha = evidence.get("siblings", {}).get("inp", {}).get("sha256")
    res = evidence["results"]
    model = evidence["model"]
    diag = evidence["diagnostics"]
    quantities: list[dict[str, Any]] = []
    used_qids: set[str] = set()

    # 1. Final-step reaction forces (fx, fy, fz, mag)
    rxns = _select_final_records(res.get("reactions", []))
    rx_method = "ccx_node_print_rf_totals" if is_ccx else "mapdl_fsum_get"
    set_counts: dict[str, int] = {}
    for rec in rxns:
        sn = str(rec.get("set") or "ALL")
        set_counts[sn] = set_counts.get(sn, 0) + 1
    set_seen: dict[str, int] = {}
    for rec in rxns:
        sname = str(rec.get("set") or "ALL")
        set_seen[sname] = set_seen.get(sname, 0) + 1
        suffix = f"{sname}_{set_seen[sname]}" if set_counts[sname] > 1 else sname
        loc = f"set:{sname}"
        st, inc, tm, ln = rec.get("step"), rec.get("increment"), rec.get("time"), rec.get("line")
        for comp, label in (
            ("fx", f"Total X reaction force on support set {sname}"),
            ("fy", f"Total Y reaction force on support set {sname}"),
            ("fz", f"Total Z reaction force on support set {sname}"),
            ("magnitude", f"Total reaction force magnitude on support set {sname}"),
        ):
            qid_comp = "mag" if comp == "magnitude" else comp
            val_c, u_c = _convert_quantity(rec[comp], "force", unit_system, temp_unit)
            quantities.append(_make_quantity(
                quantity_id=_unique_qid(f"reaction_{qid_comp}_{suffix}", used_qids),
                physical_meaning=label,
                value=val_c,
                unit=u_c,
                location=loc,
                mode=mode,
                step=st,
                increment=inc,
                time=tm,
                method=rx_method,
                purpose=purpose,
                source_name=source_name,
                line=ln,
                source_sha256=source_sha,
                cad_sha256=cad_hex,
                mesh_sha256=mesh_sha,
            ))
    # Only emit a multi-set aggregate when sets are distinct (never double-count duplicate sets).
    if len(rxns) > 1 and all(c == 1 for c in set_counts.values()):
        fx_sum = sum(r["fx"] for r in rxns)
        fy_sum = sum(r["fy"] for r in rxns)
        fz_sum = sum(r["fz"] for r in rxns)
        mag_sum = math.hypot(fx_sum, fy_sum, fz_sum)
        sets_str = "+".join(str(r.get("set") or "ALL") for r in rxns)
        last_r = rxns[-1]
        for qid_comp, raw_v, label in (
            ("fx", fx_sum, f"Net X reaction force across sets {sets_str}"),
            ("fy", fy_sum, f"Net Y reaction force across sets {sets_str}"),
            ("fz", fz_sum, f"Net Z reaction force across sets {sets_str}"),
            ("mag", mag_sum, f"Net reaction force magnitude across sets {sets_str}"),
        ):
            val_c, u_c = _convert_quantity(raw_v, "force", unit_system, temp_unit)
            quantities.append(_make_quantity(
                quantity_id=_unique_qid(f"reaction_{qid_comp}_total_net", used_qids),
                physical_meaning=label,
                value=val_c,
                unit=u_c,
                location=f"sets:{sets_str}",
                mode=mode,
                step=last_r.get("step"),
                increment=last_r.get("increment"),
                time=last_r.get("time"),
                method=rx_method,
                purpose=purpose,
                source_name=source_name,
                line=last_r.get("line"),
                source_sha256=source_sha,
                cad_sha256=cad_hex,
                mesh_sha256=mesh_sha,
            ))

    # 2. Final-step heat flow: strictly distinguish `local_observation` (e.g. single unnamed MAPDL FSUM
    #    without matching `--expected-ports`) from `aggregate_balance` (`heat_flow_net`).
    heat_groups = res.get("heat_balance_by_step", [])
    final_idx = res.get("final_heat_group_index")
    if heat_groups:
        fg = heat_groups[final_idx] if (final_idx is not None and 0 <= final_idx < len(heat_groups)) else heat_groups[-1]
        heat_method = "ccx_node_print_rfl_totals" if is_ccx else "mapdl_fsum_heat"
        h_scope, h_complete, _, h_comp_diags = _evaluate_heat_channel_completeness(evidence, exp_ports_norm)
        is_fsum_only = bool(fg["ports"]) and all(p.get("set") == "FSUM" for p in fg["ports"])
        all_notes = list(diag.get("heat_time_diagnostics", [])) + list(h_comp_diags)
        heat_note = "; ".join(all_notes) or None

        emit_aggregate_net = (
            h_scope == "aggregate_balance" and h_complete is True
        ) or (
            # Preserve backward compatibility for CalculiX named sets when expected_ports is not declared
            # (still tagged scope='local_observation', balance_complete=False on heat_time_mismatch!).
            (not is_fsum_only) and (exp_ports_norm is None)
        )

        if emit_aggregate_net and fg["net_heat_flow"] is not None:
            if is_fsum_only and exp_ports_norm is not None and len(exp_ports_norm) == 1:
                loc = f"set:{exp_ports_norm[0]}"
            elif is_fsum_only and exp_ports_norm is not None:
                loc = f"sets:{'+'.join(p.get('param') or 'FSUM' for p in fg['ports'])}"
            else:
                port_sets = [p["set"] for p in fg["ports"] if p["set"]]
                loc = (
                    f"set:{port_sets[0]}"
                    if len(port_sets) == 1
                    else (f"sets:{'+'.join(port_sets)}" if port_sets else "global:heat_ports")
                )
            val_q, u_q = _convert_quantity(fg["net_heat_flow"], "heat", unit_system, temp_unit)
            if math.isfinite(val_q):
                quantities.append(_make_quantity(
                    quantity_id=_unique_qid("heat_flow_net", used_qids),
                    physical_meaning="Net boundary reaction heat flow at final (step, increment, time)",
                    value=val_q,
                    unit=u_q,
                    location=loc,
                    mode=mode,
                    step=fg["step"],
                    increment=fg["increment"],
                    time=fg["time"],
                    method=heat_method,
                    purpose=purpose,
                    source_name=source_name,
                    line=fg["lines"][-1] if fg["lines"] else None,
                    source_sha256=source_sha,
                    cad_sha256=cad_hex,
                    mesh_sha256=mesh_sha,
                    sensitivity_margin_note=heat_note,
                    scope=h_scope,
                    balance_complete=h_complete,
                    expected_ports=exp_ports_norm,
                ))
        elif not emit_aggregate_net:
            # Local observation(s) ONLY — never emit a deceptive global `heat_flow_net`!
            for p in fg["ports"]:
                label_id = str(p.get("param") or p.get("set") or "FSUM")
                pv, pu = _convert_quantity(p["heat_flow"], "heat", unit_system, temp_unit)
                if math.isfinite(pv):
                    quantities.append(_make_quantity(
                        quantity_id=_unique_qid(f"heat_flow_obs_{label_id}", used_qids),
                        physical_meaning=f"Local heat-flow observation on {label_id} (boundary completeness not attested)",
                        value=pv,
                        unit=pu,
                        location=f"fsum:{label_id}" if p.get("set") == "FSUM" else f"set:{label_id}",
                        mode=mode,
                        step=fg["step"],
                        increment=fg["increment"],
                        time=fg["time"],
                        method=heat_method,
                        purpose=purpose,
                        source_name=source_name,
                        line=p["line"],
                        source_sha256=source_sha,
                        cad_sha256=cad_hex,
                        mesh_sha256=mesh_sha,
                        sensitivity_margin_note=heat_note,
                        scope="local_observation",
                        balance_complete=False,
                        expected_ports=exp_ports_norm,
                    ))

        if emit_aggregate_net and len(fg["ports"]) > 1:
            for p in fg["ports"]:
                port_label = (p.get("param") if p.get("set") == "FSUM" else p.get("set")) or ""
                if port_label and port_label != "FSUM":
                    pv, pu = _convert_quantity(p["heat_flow"], "heat", unit_system, temp_unit)
                    if math.isfinite(pv):
                        quantities.append(_make_quantity(
                            quantity_id=_unique_qid(f"heat_flow_{port_label}", used_qids),
                            physical_meaning=f"Boundary reaction heat flow on set {port_label}",
                            value=pv,
                            unit=pu,
                            location=f"set:{port_label}",
                            mode=mode,
                            step=fg["step"],
                            increment=fg["increment"],
                            time=fg["time"],
                            method=heat_method,
                            purpose=purpose,
                            source_name=source_name,
                            line=p["line"],
                            source_sha256=source_sha,
                            cad_sha256=cad_hex,
                            mesh_sha256=mesh_sha,
                            sensitivity_margin_note=heat_note,
                            scope="local_observation",
                            balance_complete=h_complete,
                        ))

    # 3. First natural modal frequency (strictly select mode index 1 when present; never mislabel mode 2 as mode_1_hz)
    modes_hz = res.get("modes_hz", [])
    if modes_hz:
        m1 = next((m for m in modes_hz if m.get("mode") == 1), None)
        chosen_m = m1 if m1 is not None else modes_hz[0]
        m_num = int(chosen_m["mode"])
        fv, fu = _convert_quantity(chosen_m["freq_hz"], "freq", unit_system, temp_unit)
        quantities.append(_make_quantity(
            quantity_id=_unique_qid(f"mode_{m_num}_hz", used_qids),
            physical_meaning=f"Natural modal frequency (mode {m_num})",
            value=fv,
            unit=fu,
            location=f"global:mode_{m_num}",
            mode=mode,
            step=None,
            increment=None,
            time=None,
            method="ccx_eigenvalue_output" if is_ccx else "mapdl_lanczos_modal",
            purpose=purpose,
            source_name=source_name,
            line=chosen_m.get("line"),
            source_sha256=source_sha,
            cad_sha256=cad_hex,
            mesh_sha256=mesh_sha,
        ))

    # 4. First linear buckling factor (strictly match mode index)
    bfs = res.get("buckling_factors", [])
    if bfs:
        b1 = next((b for b in bfs if b.get("mode") == 1), None)
        chosen_b = b1 if b1 is not None else bfs[0]
        b_num = int(chosen_b["mode"])
        quantities.append(_make_quantity(
            quantity_id=_unique_qid(f"buckling_factor_{b_num}", used_qids),
            physical_meaning=f"Linear buckling load factor (mode {b_num})",
            value=chosen_b["buckling_factor"],
            unit="dimensionless",
            location=f"global:buckling_mode_{b_num}",
            mode=mode,
            step=None,
            increment=None,
            time=None,
            method="ccx_buckling_output" if is_ccx else "mapdl_buckling_acti",
            purpose=purpose,
            source_name=source_name,
            line=chosen_b.get("line"),
            source_sha256=source_sha,
            cad_sha256=cad_hex,
            mesh_sha256=mesh_sha,
        ))

    # 5. Total isotropic model mass
    if model.get("total_mass") is not None:
        mass_line: int | None = None
        if model.get("total_effective_mass") and isinstance(model["total_effective_mass"], dict):
            mass_line = model["total_effective_mass"].get("line")
        elif model.get("mass_records"):
            mass_line = model["mass_records"][-1].get("line")
        mv, mu = _convert_quantity(model["total_mass"], "mass", unit_system, temp_unit)
        quantities.append(_make_quantity(
            quantity_id=_unique_qid("total_mass", used_qids),
            physical_meaning="Total isotropic model mass",
            value=mv,
            unit=mu,
            location="global:model",
            mode=mode,
            step=None,
            increment=None,
            time=None,
            method="ccx_effective_modal_mass_xyz" if is_ccx else "mapdl_total_mass",
            purpose=purpose,
            source_name=source_name,
            line=mass_line,
            source_sha256=source_sha,
            cad_sha256=cad_hex,
            mesh_sha256=mesh_sha,
        ))

    # 6. Temperature bounds (temp_min, temp_max — from solver stdout or validated --temp-table-csv)
    tb = res.get("temperature_bounds")
    if tb and tb.get("min") is not None and tb.get("max") is not None:
        blocks = tb.get("blocks", [])
        min_blk = min(
            (b for b in blocks if b.get("min") is not None),
            key=lambda b: b["min"],
            default=None,
        )
        max_blk = max(
            (b for b in blocks if b.get("max") is not None),
            key=lambda b: b["max"],
            default=None,
        )
        from_csv = tb.get("source") == "temp_table_csv"
        t_src_name = Path(tb["csv_path"]).name if (from_csv and tb.get("csv_path")) else source_name
        t_src_sha = str(tb["csv_sha256"]) if (from_csv and tb.get("csv_sha256")) else source_sha
        t_method = (
            "external_temp_table_csv"
            if from_csv
            else ("ccx_node_print_nt" if is_ccx else "mapdl_nodal_temp")
        )
        for qid, label, raw_t, blk in (
            ("temp_min", "Minimum nodal temperature", tb["min"], min_blk),
            ("temp_max", "Maximum nodal temperature", tb["max"], max_blk),
        ):
            tv, tu = _convert_quantity(raw_t, "temp", unit_system, temp_unit)
            bset = blk.get("set") if blk else None
            quantities.append(_make_quantity(
                quantity_id=_unique_qid(qid, used_qids),
                physical_meaning=label,
                value=tv,
                unit=tu,
                location=f"set:{bset}" if bset else "global:temperature",
                mode=mode,
                step=blk.get("step") if blk else None,
                increment=blk.get("increment") if blk else None,
                time=blk.get("time") if blk else None,
                method=t_method,
                purpose=purpose,
                source_name=t_src_name,
                line=blk.get("line") if blk else None,
                source_sha256=t_src_sha,
                cad_sha256=cad_hex,
                mesh_sha256=mesh_sha,
            ))

    return quantities


def _require_strict_bool(val: object, name: str) -> bool:
    if not isinstance(val, bool):
        raise ValueError(f"{name} must be a strict bool, got {val!r}")
    return val


def qualify_quantity(
    quantity: dict[str, Any],
    *,
    solver_health_passed: bool,
    balance_passed: bool,
    load_drift_passed: bool,
    physical_basis_verified: bool,
    fixed_location_verified: bool = False,
    gci_passed: bool = False,
    uncertainty_half_width: float | None = None,
    uncertainty_kind: str | None = None,
    coverage_factor: float | None = None,
    load_drift_rel: float | None = None,
    grid_sensitivity_verified: bool = False,
    decision_margin_verified: bool = False,
) -> dict[str, Any]:
    """Return a copy of a `femis.quantity.v1` record promoted to `QUALIFIED` iff all V&V gates close.

    Fail-closed: validates complete schema, canonical provenance/units, SHA-256 digests,
    finite values/uncertainties, unit consistency, and strict bool gates. Any violation
    keeps `status == "DIAGNOSTIC"`.
    """
    if not isinstance(quantity, dict):
        raise ValueError("quantity must be a dict")
    _require_strict_bool(solver_health_passed, "solver_health_passed")
    _require_strict_bool(balance_passed, "balance_passed")
    _require_strict_bool(load_drift_passed, "load_drift_passed")
    _require_strict_bool(physical_basis_verified, "physical_basis_verified")
    _require_strict_bool(fixed_location_verified, "fixed_location_verified")
    _require_strict_bool(gci_passed, "gci_passed")
    _require_strict_bool(grid_sensitivity_verified, "grid_sensitivity_verified")
    _require_strict_bool(decision_margin_verified, "decision_margin_verified")

    # Deep copy without crashing on NaN in input so we can reject cleanly.
    out = json.loads(json.dumps(quantity, allow_nan=True))
    if not isinstance(out.get("uncertainty"), dict):
        out["uncertainty"] = {}

    if uncertainty_kind is not None:
        if uncertainty_kind not in ("gci_bound", "sensitivity_bound", "statistical_ci", "interval_bound"):
            raise ValueError(f"invalid uncertainty_kind: {uncertainty_kind!r}")
        out["uncertainty"]["kind"] = uncertainty_kind
    if uncertainty_half_width is not None:
        if isinstance(uncertainty_half_width, bool) or not isinstance(uncertainty_half_width, (int, float)):
            raise ValueError("uncertainty_half_width must be a finite non-negative real number")
        hw = float(uncertainty_half_width)
        if not math.isfinite(hw) or hw < 0.0:
            raise ValueError("uncertainty_half_width must be finite and non-negative")
        out["uncertainty"]["half_width"] = hw
    if coverage_factor is not None:
        if isinstance(coverage_factor, bool) or not isinstance(coverage_factor, (int, float)):
            raise ValueError("coverage_factor must be a finite real number >= 1.0")
        cf = float(coverage_factor)
        if not math.isfinite(cf) or cf < 1.0:
            raise ValueError("coverage_factor must be finite and >= 1.0")
        out["uncertainty"]["coverage_factor"] = cf
    if load_drift_rel is not None:
        if isinstance(load_drift_rel, bool) or not isinstance(load_drift_rel, (int, float)):
            raise ValueError("load_drift_rel must be a finite non-negative real number")
        dr = float(load_drift_rel)
        if not math.isfinite(dr) or dr < 0.0:
            raise ValueError("load_drift_rel must be finite and non-negative")
        out["load_drift_rel"] = dr

    blockers: list[str] = []
    required_keys = (
        "schema", "quantity_id", "physical_meaning", "value", "unit", "location",
        "mode", "step", "increment", "time", "method", "purpose", "uncertainty",
        "load_drift_rel", "source_ref", "source_sha256", "cad_sha256", "mesh_sha256",
        "provenance", "status",
    )
    missing_keys = [k for k in required_keys if k not in out]
    if missing_keys:
        blockers.append(f"missing required quantity keys: {missing_keys}")
    if out.get("schema") != QUANTITY_SCHEMA_VERSION:
        blockers.append(f"invalid schema {out.get('schema')!r}")
    for req_str in ("quantity_id", "physical_meaning", "location", "mode", "method", "source_ref"):
        sv = out.get(req_str)
        if not isinstance(sv, str) or not sv.strip():
            blockers.append(f"missing or invalid {req_str}")

    in_status = out.get("status")
    if in_status not in ("DIAGNOSTIC", "QUALIFIED"):
        blockers.append(f"invalid input quantity status {in_status!r}")

    for int_field in ("step", "increment"):
        iv = out.get(int_field)
        if iv is not None and (isinstance(iv, bool) or not isinstance(iv, int)):
            blockers.append(f"invalid {int_field} {iv!r}")
    tm_v = out.get("time")
    if tm_v is not None:
        if isinstance(tm_v, bool) or not isinstance(tm_v, (int, float)) or not math.isfinite(float(tm_v)):
            blockers.append(f"invalid non-finite time {tm_v!r}")

    raw_val = out.get("value")
    if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
        blockers.append("value must be a finite real number")

    prov = out.get("provenance")
    if not isinstance(prov, str) or prov not in units_check.CANONICAL_PROVENANCE:
        blockers.append(f"invalid provenance {prov!r}")
    elif prov == "agent_assumption":
        blockers.append("agent_assumption provenance blocks QUALIFIED")

    unit = out.get("unit")
    if not isinstance(unit, str) or unit not in units_check.CANONICAL_PHYSICAL_UNITS:
        blockers.append(f"non-canonical or undeclared unit {unit!r}")
    else:
        qid_raw = str(out.get("quantity_id") or "")
        qid_norm = qid_raw.strip().lower()

        # Block qualifying an incomplete or local_observation heat_flow_net as a global balance (§4.1).
        if qid_norm == "heat_flow_net" and (
            out.get("scope") == "local_observation" or out.get("balance_complete") is False
        ):
            blockers.append("incomplete or local_observation heat_flow cannot qualify as global heat_flow_net")

        # Step 1: Match structured FEMis prefix families FIRST so arbitrary node-set names
        # (e.g. set:N, set:TEMP, set:COLD_MASS in heat_flow_<SET> or reaction_fz_<SET>)
        # are NEVER mistaken for unit suffixes or conflicting physical dimensions.
        structured_dim: tuple[str, tuple[str, ...]] | None = None
        if re.fullmatch(r"reaction_(?:fx|fy|fz|mag)_.+", qid_norm):
            structured_dim = ("force", units_check.units_for_dimension("force"))
        elif re.fullmatch(r"heat_flow_.+", qid_norm):
            structured_dim = ("power", units_check.units_for_dimension("power"))
        elif re.fullmatch(r"buckling_factor_\d+", qid_norm):
            structured_dim = ("dimensionless", units_check.units_for_dimension("dimensionless"))
        elif re.fullmatch(r"mode_\d+(?:_m?hz)?", qid_norm):
            structured_dim = ("frequency", units_check.units_for_dimension("frequency"))
        elif qid_norm == "total_mass":
            structured_dim = ("mass", units_check.units_for_dimension("mass"))
        elif qid_norm in ("temp_min", "temp_max"):
            structured_dim = ("temperature_abs", units_check.units_for_dimension("temperature_abs"))

        if structured_dim is not None:
            dim_name, allowed_u = structured_dim
            if unit not in allowed_u:
                blockers.append(
                    f"unit {unit!r} incompatible with {dim_name} quantity_id {qid_raw!r} (expected {allowed_u})"
                )
        else:
            # Step 2: General/consumer quantity_id validated via shared quantity_catalog.v1.2 (§2).
            # Strip trailing set name from location ("set:<SET>") if present so arbitrary set
            # suffixes cannot pollute dimension detection on custom prefixed IDs either.
            loc_raw = str(out.get("location") or "").strip()
            qid_for_dim = qid_raw.strip()
            if loc_raw.lower().startswith("set:"):
                set_suffix = "_" + loc_raw[4:].strip()
                if len(set_suffix) > 1 and qid_for_dim.lower().endswith(set_suffix.lower()) and len(qid_for_dim) > len(set_suffix):
                    qid_for_dim = qid_for_dim[: -len(set_suffix)]
            try:
                units_check.check_metric_unit(qid_for_dim, unit, require_known_metric=True)
            except ValueError as exc:
                blockers.append(str(exc))

    try:
        units_check.validate_sha256(out.get("source_sha256"), "source_sha256", allow_none=False)
    except ValueError:
        blockers.append("invalid or missing source_sha256")

    try:
        units_check.validate_sha256(out.get("cad_sha256"), "cad_sha256", allow_none=False)
    except ValueError:
        blockers.append("invalid or missing cad_sha256")

    try:
        units_check.validate_sha256(out.get("mesh_sha256"), "mesh_sha256", allow_none=True)
    except ValueError:
        blockers.append("invalid mesh_sha256")

    existing_dr = out.get("load_drift_rel")
    if existing_dr is not None:
        if isinstance(existing_dr, bool) or not isinstance(existing_dr, (int, float)) or not math.isfinite(float(existing_dr)) or float(existing_dr) < 0.0:
            blockers.append("invalid load_drift_rel")

    unc = out["uncertainty"]
    u_kind = unc.get("kind")
    hw_val = unc.get("half_width")
    u_unit = unc.get("unit")
    u_cf = unc.get("coverage_factor")
    if u_kind not in ("gci_bound", "sensitivity_bound", "statistical_ci", "interval_bound"):
        blockers.append(f"invalid uncertainty.kind {u_kind!r}")
    if u_unit != unit:
        blockers.append(f"uncertainty.unit ({u_unit!r}) does not match quantity unit ({unit!r})")
    if hw_val is not None:
        if isinstance(hw_val, bool) or not isinstance(hw_val, (int, float)) or not math.isfinite(float(hw_val)) or float(hw_val) < 0.0:
            blockers.append("invalid uncertainty.half_width")
    if u_cf is not None:
        if isinstance(u_cf, bool) or not isinstance(u_cf, (int, float)) or not math.isfinite(float(u_cf)) or float(u_cf) < 1.0:
            blockers.append("invalid uncertainty.coverage_factor")

    if solver_health_passed is not True:
        blockers.append("solver_health not passed")
    if balance_passed is not True:
        blockers.append("balance not passed")
    if load_drift_passed is not True:
        blockers.append("load_drift_vs_gci not passed")
    if fixed_location_verified is not True:
        blockers.append("fixed_location_verified across grids not confirmed")
    if physical_basis_verified is not True:
        blockers.append("physical_basis not verified")

    purpose = out.get("purpose")
    if purpose == "absolute_accuracy":
        if gci_passed is not True:
            blockers.append("gci_passed required for absolute_accuracy")
        if hw_val is None or u_kind not in ("gci_bound", "interval_bound"):
            blockers.append("discretization/reference uncertainty bound required for absolute_accuracy")
    elif purpose == "comparison":
        if not (grid_sensitivity_verified is True and decision_margin_verified is True):
            blockers.append("grid_sensitivity_verified and decision_margin_verified required for comparison")
    else:
        blockers.append(f"unknown purpose {purpose!r}")

    if blockers:
        out["status"] = "DIAGNOSTIC"
        prev = out.get("sensitivity_margin_note")
        note = "; ".join(blockers)
        out["sensitivity_margin_note"] = f"{prev}; {note}" if prev else note
    else:
        out["status"] = "QUALIFIED"
    return out


def extract_solver_evidence(
    path: Path | str,
    *,
    solver: str = "auto",
    include_siblings: bool = True,
    inp_path: Path | str | None = None,
    mode: str | None = None,
    revision: str | None = None,
    cad_sha256: str | None = None,
    purpose: str = "absolute_accuracy",
    unit_system: str | None = None,
    temp_unit: str = "K",
    expected_ports: Sequence[str] | str | None = None,
    temp_table_csv: Path | str | None = None,
) -> dict[str, Any]:
    if mode is not None:
        if not isinstance(mode, str) or not mode.strip():
            raise ValueError("mode must be a non-empty string or None")
        mode_norm: str | None = mode.strip()
    else:
        mode_norm = None
    if revision is not None:
        if not isinstance(revision, str) or not revision.strip():
            raise ValueError("revision must be a non-empty string or None")
        rev_norm: str | None = revision.strip()
    else:
        rev_norm = None
    cad_hex = units_check.validate_sha256(cad_sha256, "cad_sha256", allow_none=True)
    exp_ports_norm = _normalize_expected_ports(expected_ports)

    p = Path(path)
    chosen = detect_solver(p) if solver == "auto" else solver.lower()
    if chosen == "ccx":
        ev = extract_ccx(
            p,
            include_siblings=include_siblings,
            inp_path=Path(inp_path) if inp_path is not None else None,
        )
    elif chosen == "mapdl":
        ev = extract_mapdl(p, include_siblings=include_siblings)
    else:
        raise ValueError(f"Unsupported solver '{solver}' (expected 'auto', 'ccx', or 'mapdl')")

    # Optional external nodal temperature table validation (--temp-table-csv, §4.1).
    if temp_table_csv is not None:
        csv_info = _parse_temp_table_csv(
            Path(temp_table_csv),
            expected_nodes=ev["model"].get("nodes"),
            temp_unit=temp_unit,
        )
        existing_tb = ev["results"].get("temperature_bounds")
        if existing_tb and existing_tb.get("min") is not None and existing_tb.get("max") is not None:
            tol_min = 1e-6 * max(1.0, abs(float(existing_tb["min"])))
            tol_max = 1e-6 * max(1.0, abs(float(existing_tb["max"])))
            if (
                abs(csv_info["min"] - float(existing_tb["min"])) > tol_min
                or abs(csv_info["max"] - float(existing_tb["max"])) > tol_max
            ):
                raise ValueError(
                    f"External --temp-table-csv bounds [{csv_info['min']:g}, {csv_info['max']:g}] "
                    f"conflict with solver stdout temperature bounds [{existing_tb['min']:g}, {existing_tb['max']:g}]"
                )
        ev["siblings"]["temp_table_csv"] = csv_info
        ev["input_files"].append({
            "role": "temp_table_csv",
            "path": csv_info["path"],
            "sha256": csv_info["sha256"],
        })
        ev["results"]["temperature_bounds"] = {
            "source": "temp_table_csv",
            "csv_path": csv_info["path"],
            "csv_sha256": csv_info["sha256"],
            "rows": csv_info["rows"],
            "min": csv_info["min"],
            "max": csv_info["max"],
            "blocks": [{
                "set": "TEMP_TABLE_CSV",
                "min": csv_info["min"],
                "max": csv_info["max"],
                "count": csv_info["rows"],
                "line": csv_info["first_data_line"],
            }],
        }

    # Evaluate physical heat-channel completeness and stamp scope/balance_complete across results & diagnostics.
    h_scope, h_complete, obs_ports, h_comp_diags = _evaluate_heat_channel_completeness(ev, exp_ports_norm)
    ev["diagnostics"]["heat_balance_scope"] = h_scope
    ev["diagnostics"]["heat_balance_complete"] = h_complete
    ev["diagnostics"]["expected_ports"] = exp_ports_norm
    ev["diagnostics"]["observed_ports"] = obs_ports
    ev["diagnostics"]["heat_completeness_diagnostics"] = h_comp_diags
    h_groups = ev["results"].get("heat_balance_by_step", [])
    final_h_idx = ev["results"].get("final_heat_group_index")
    for idx, grp in enumerate(h_groups):
        if idx == final_h_idx:
            grp["scope"] = h_scope
            grp["balance_complete"] = h_complete
        else:
            is_fsum_g = bool(grp.get("ports")) and all(pp.get("set") == "FSUM" for pp in grp["ports"])
            grp["scope"] = "local_observation" if (is_fsum_g and exp_ports_norm is None) else "aggregate_balance"
            grp["balance_complete"] = (not is_fsum_g) if exp_ports_norm is None else None

    ev["context"] = {
        "mode": mode_norm,
        "revision": rev_norm,
        "cad_sha256": cad_hex,
        "purpose": purpose,
        "unit_system": unit_system,
        "expected_ports": exp_ports_norm,
        "temp_table_csv": str(temp_table_csv) if temp_table_csv is not None else None,
    }
    ev["quantities"] = build_quantities(
        ev,
        mode=mode_norm,
        cad_sha256=cad_hex,
        purpose=purpose,
        unit_system=unit_system,
        temp_unit=temp_unit,
        expected_ports=exp_ports_norm,
    )
    return ev


def detect_analysis_kind(
    path: Path | str,
    *,
    inp_path: Path | str | None = None,
    solver: str = "auto",
    include_siblings: bool = True,
) -> tuple[str, list[str]]:
    """Deterministically detect `(analysis_kind, analysis_kinds)` from raw solver files."""
    ev = extract_solver_evidence(
        path,
        solver=solver,
        include_siblings=include_siblings,
        inp_path=inp_path,
    )
    return str(ev["analysis_kind"]), list(ev["analysis_kinds"])


def _has_any_step_metadata(records: list[dict[str, Any]]) -> bool:
    return any(
        r.get("step") is not None or r.get("increment") is not None or _record_time_key(r) is not None
        for r in records
    )


def _select_final_records(
    records: list[dict[str, Any]],
    *,
    target_set: str | None = None,
) -> list[dict[str, Any]]:
    if not records:
        return []
    last = records[-1]
    if _has_any_step_metadata(records):
        final_key = (last.get("step"), last.get("increment"), _record_time_key(last))
        scoped = [
            r for r in records
            if (r.get("step"), r.get("increment"), _record_time_key(r)) == final_key
        ]
    else:
        scoped = [last] if target_set is None else records
    if target_set is not None:
        return [r for r in scoped if r.get("set") == target_set]
    return scoped


def audit_evidence(
    evidence: dict[str, Any],
    *,
    expected_load: float | None = None,
    load_component: str = "mag",
    load_set: str | None = None,
    tol_load: float = 0.01,
    cad_mass: float | None = None,
    tol_mass: float = 0.02,
    expected_heat: float | None = None,
    heat_set: str | None = None,
    tol_heat: float = 0.01,
    expected_ports: Sequence[str] | str | None = None,
    min_buckling_sf: float | None = None,
    min_freq_hz: float | None = None,
    t_sink_min: float | None = None,
    t_source_max: float | None = None,
    tol_temp: float = 0.0,
) -> dict[str, Any]:
    """Run fail-closed FEMis engineering checks directly on extracted solver evidence."""
    checks: list[dict[str, Any]] = []
    diag = evidence["diagnostics"]
    res = evidence["results"]
    model = evidence["model"]
    eff_expected_ports = _normalize_expected_ports(expected_ports)
    if eff_expected_ports is None:
        ctx_ep = evidence.get("context", {}).get("expected_ports")
        if ctx_ep is not None:
            eff_expected_ports = _normalize_expected_ports(ctx_ep)

    # 1. Solver health (always checked; fails closed on journal conflict or unverified completion)
    conflict = bool(diag.get("journal_conflict", False))
    if diag["errors"] == 0 and diag["run_completed"] and not conflict:
        checks.append({
            "gate": "solver_health",
            "status": "PASS",
            "detail": (
                f"{evidence['solver']} completed ({diag.get('completion_evidence', 'ok')}) "
                f"with 0 errors ({diag['warnings']} warnings, {diag['shape_warnings']} shape warnings)."
            ),
        })
    else:
        checks.append({
            "gate": "solver_health",
            "status": "FAIL",
            "detail": (
                f"run_completed={diag['run_completed']} ({diag.get('completion_evidence')}), "
                f"errors={diag['errors']}, journal_conflict={conflict}."
            ),
        })

    for p_name, p_val in (
        ("expected_load", expected_load),
        ("tol_load", tol_load),
        ("cad_mass", cad_mass),
        ("tol_mass", tol_mass),
        ("expected_heat", expected_heat),
        ("tol_heat", tol_heat),
        ("min_buckling_sf", min_buckling_sf),
        ("min_freq_hz", min_freq_hz),
        ("t_sink_min", t_sink_min),
        ("t_source_max", t_source_max),
        ("tol_temp", tol_temp),
    ):
        if p_val is not None:
            if isinstance(p_val, bool) or not isinstance(p_val, (int, float)) or not math.isfinite(float(p_val)):
                raise ValueError(f"{p_name} must be a finite real number, got {p_val!r}")
    if t_source_max is not None and t_sink_min is None:
        raise ValueError("t_source_max requires t_sink_min for thermal_bounds audit")

    # 2. Load resultant parity (sums all sets at final step/increment/time unless load_set is specified;
    #    signed check on fx/fy/fz, unsigned positive-only check on mag)
    if expected_load is not None:
        comp = load_component.lower()
        if comp not in ("fx", "fy", "fz", "mag"):
            raise ValueError(f"load_component must be one of fx, fy, fz, mag; got '{load_component}'")
        gate_name = "load_set_parity" if load_set is not None else "load_parity"
        rxns = _select_final_records(res["reactions"], target_set=load_set)
        raw_rxns = res["reactions"]
        rx_has_meta = sum(
            1 for r in raw_rxns
            if r.get("step") is not None or r.get("increment") is not None or r.get("time") is not None
        )
        rx_mixed_meta = 0 < rx_has_meta < len(raw_rxns)
        rx_sets = [str(r.get("set") or "<unnamed>") for r in rxns]
        dup_rx = len(rx_sets) != len(set(rx_sets))
        if not rxns:
            checks.append({
                "gate": gate_name,
                "status": "FAIL",
                "detail": f"No reaction force records extracted (load_set={load_set!r}).",
            })
        elif rx_mixed_meta:
            checks.append({
                "gate": gate_name,
                "status": "FAIL",
                "detail": "Mixed reaction records with and without (step, increment, time) metadata; refusing to evaluate.",
            })
        elif (load_set is None and dup_rx) or (load_set is not None and len(rxns) > 1):
            checks.append({
                "gate": gate_name,
                "status": "FAIL",
                "detail": f"Duplicate/ambiguous reaction sets {rx_sets} in final snapshot; refusing to sum.",
            })
        elif comp == "mag" and expected_load < 0:
            checks.append({
                "gate": gate_name,
                "status": "FAIL",
                "detail": "Negative expected_load cannot be checked with unsigned 'mag'; pass load_component='fx'|'fy'|'fz'.",
            })
        else:
            fx = sum(r["fx"] for r in rxns)
            fy = sum(r["fy"] for r in rxns)
            fz = sum(r["fz"] for r in rxns)
            mag = math.hypot(fx, fy, fz)
            comp_map = {"fx": fx, "fy": fy, "fz": fz, "mag": mag}
            measured = comp_map[comp]
            if not math.isfinite(measured):
                checks.append({
                    "gate": gate_name,
                    "status": "FAIL",
                    "detail": f"Aggregate reaction force overflowed float64 (comp={comp}).",
                })
            else:
                msg = units_check.load_parity_check(expected_load, measured, tol=tol_load)
                sets_used = [r.get("set") for r in rxns]
                lines_used = [r["line"] for r in rxns]
                checks.append({
                    "gate": gate_name,
                    "status": "PASS" if msg.startswith("OK") else "FAIL",
                    "detail": f"{msg} [lines={lines_used}, sets={sets_used}, comp={comp}]",
                    "extracted_value": measured,
                    "line": lines_used[-1],
                })

    # 3. CAD-to-mesh mass parity
    if cad_mass is not None:
        mesh_mass = model.get("total_mass")
        if mesh_mass is None:
            checks.append({
                "gate": "model_mass_parity",
                "status": "FAIL",
                "detail": f"No isotropic total mesh mass extracted (mass_kind={model.get('mass_kind')}).",
            })
        else:
            msg = units_check.model_parity_check(cad_mass, mesh_mass, tol=tol_mass)
            checks.append({
                "gate": "model_mass_parity",
                "status": "PASS" if msg.startswith("OK") else "FAIL",
                "detail": f"{msg} [mass_kind={model.get('mass_kind')}]",
                "extracted_value": mesh_mass,
            })

    # 4. Thermal heat-flow balance (signed conservation: Q_in + sum(Q_react) == 0 across all ports
    #    at the final (step, increment, time), or exact signed port reaction when heat_set is given)
    if eff_expected_ports is not None and expected_heat is None:
        h_scope, h_complete, obs_ports, h_comp_diags = _evaluate_heat_channel_completeness(evidence, eff_expected_ports)
        checks.append({
            "gate": "heat_channel_completeness",
            "status": "PASS" if h_complete else "FAIL",
            "detail": (
                f"All expected heat ports {eff_expected_ports} matched ({h_scope})."
                if h_complete
                else "; ".join(h_comp_diags)
            ),
            "observed_ports": obs_ports,
        })

    if expected_heat is not None:
        gate_heat = "heat_port_parity" if heat_set is not None else "heat_balance"
        raw_hfs = res["heat_flows"]
        hf_has_meta = sum(
            1 for r in raw_hfs
            if r.get("step") is not None or r.get("increment") is not None or _record_time_key(r) is not None
        )
        hf_mixed_meta = 0 < hf_has_meta < len(raw_hfs)
        if _has_any_step_metadata(raw_hfs):
            hfs = _select_final_records(raw_hfs, target_set=heat_set)
        else:
            hfs = [r for r in raw_hfs if heat_set is None or r.get("set") == heat_set]
        port_comp_ok = True
        port_comp_scope: str | None = None
        port_comp_diags: list[str] = []
        if heat_set is None:
            # F1: ALWAYS check heat-channel completeness for global heat_balance, even when
            # --expected-ports is omitted! An unattested single/unnamed MAPDL FSUM MUST NEVER
            # close global heat_balance as PASS (rc 0).
            port_comp_scope, h_comp, _, port_comp_diags = _evaluate_heat_channel_completeness(
                evidence, eff_expected_ports
            )
            port_comp_ok = bool(h_comp)
        if hf_mixed_meta:
            checks.append({
                "gate": gate_heat,
                "status": "FAIL",
                "detail": "Mixed heat-flow records with and without (step, increment, time) metadata; refusing to evaluate.",
            })
        elif heat_set is None and diag.get("heat_time_mismatch"):
            checks.append({
                "gate": gate_heat,
                "status": "FAIL",
                "detail": (
                    "Refusing to sum heat-flow ports across mismatched steps/times or duplicate ports: "
                    + "; ".join(diag.get("heat_time_diagnostics", []))
                ),
            })
        elif heat_set is None and not hfs:
            checks.append({
                "gate": gate_heat,
                "status": "FAIL",
                "detail": f"No heat-flow reaction records extracted (heat_set={heat_set!r}).",
            })
        elif heat_set is None and not port_comp_ok:
            if eff_expected_ports is None and port_comp_scope == "local_observation":
                checks.append({
                    "gate": gate_heat,
                    "status": "INCONCLUSIVE",
                    "reason_code": "local_fsum_unattested",
                    "detail": (
                        "local_fsum_unattested: single/unnamed local FSUM cannot close global heat_balance "
                        "without --expected-ports declaration: " + "; ".join(port_comp_diags)
                    ),
                })
            else:
                checks.append({
                    "gate": gate_heat,
                    "status": "FAIL",
                    "reason_code": "heat_ports_incomplete",
                    "detail": "Incomplete or mismatched heat ports: " + "; ".join(port_comp_diags),
                })
        elif not hfs:
            checks.append({
                "gate": gate_heat,
                "status": "FAIL",
                "detail": f"No heat-flow reaction records extracted (heat_set={heat_set!r}).",
            })
        elif heat_set is not None and len(hfs) > 1:
            checks.append({
                "gate": gate_heat,
                "status": "FAIL",
                "detail": f"Duplicate heat-flow records for heat_set={heat_set!r} in final snapshot; refusing to sum.",
            })
        else:
            net_q_react = sum(r["heat_flow"] for r in hfs)
            if not math.isfinite(net_q_react):
                checks.append({
                    "gate": gate_heat,
                    "status": "FAIL",
                    "detail": "Aggregate net heat-flow reaction overflowed float64.",
                })
            else:
                # Conservation check: net boundary reaction heat must equal -expected_heat (with sign!)
                msg = units_check.load_parity_check(-expected_heat, net_q_react, tol=tol_heat)
                sets_used = [r.get("set") for r in hfs]
                lines_used = [r["line"] for r in hfs]
                checks.append({
                    "gate": gate_heat,
                    "status": "PASS" if msg.startswith("OK") else "FAIL",
                    "detail": f"{msg} [lines={lines_used}, sets={sets_used}, net_Q_react={net_q_react:g}]",
                    "extracted_value": net_q_react,
                    "line": lines_used[-1],
                })

    # 5. Buckling load factor threshold (mode 1 explicitly)
    if min_buckling_sf is not None:
        bfs = res["buckling_factors"]
        first_bf = next((b for b in bfs if b.get("mode") == 1), None)
        if first_bf is None:
            checks.append({
                "gate": "buckling_margin",
                "status": "FAIL",
                "detail": "No mode-1 buckling factor extracted from solver output.",
            })
        else:
            ok = first_bf["buckling_factor"] >= min_buckling_sf
            checks.append({
                "gate": "buckling_margin",
                "status": "PASS" if ok else "FAIL",
                "detail": f"mode 1 buckling factor = {first_bf['buckling_factor']:g} vs min {min_buckling_sf:g} [line {first_bf['line']}].",
                "extracted_value": first_bf["buckling_factor"],
                "line": first_bf["line"],
            })

    # 6. First modal frequency threshold (mode 1 explicitly, converted to Hz when unit_system is mm-kg-ms)
    if min_freq_hz is not None:
        ms = res["modes_hz"]
        f1 = next((m for m in ms if m.get("mode") == 1), None)
        if f1 is None:
            checks.append({
                "gate": "modal_min_freq",
                "status": "FAIL",
                "detail": "No mode-1 modal frequency extracted from solver output.",
            })
        else:
            unit_sys = evidence.get("context", {}).get("unit_system")
            freq_scale = _UNIT_SYSTEM_CONVERSIONS[unit_sys]["freq"][0] if unit_sys in _UNIT_SYSTEM_CONVERSIONS else 1.0
            f1_hz = float(f1["freq_hz"]) * freq_scale
            ok = f1_hz >= min_freq_hz
            checks.append({
                "gate": "modal_min_freq",
                "status": "PASS" if ok else "FAIL",
                "detail": f"mode 1 frequency = {f1_hz:g} Hz vs min {min_freq_hz:g} Hz [line {f1['line']}].",
                "extracted_value": f1_hz,
                "line": f1["line"],
            })

    # 7. Thermal maximum-principle bounds (strictly separate temp_not_in_stdout from temp_bounds_violated!)
    if t_sink_min is not None:
        tb = res.get("temperature_bounds")
        if not tb or tb["min"] is None or tb["max"] is None:
            checks.append({
                "gate": "thermal_bounds",
                "status": "INCONCLUSIVE",
                "reason_code": "temp_not_in_stdout",
                "detail": (
                    "temp_not_in_stdout: no temperature field bounds extracted from solver stdout "
                    "(pass --temp-table-csv <path> to validate external nodal temperatures)."
                ),
            })
        else:
            msg = units_check.thermal_bounds_check(
                t_sink_min, tb["min"], tb["max"], t_source_max=t_source_max, tol=tol_temp
            )
            ok_tb = msg.startswith("OK")
            checks.append({
                "gate": "thermal_bounds",
                "status": "PASS" if ok_tb else "FAIL",
                "reason_code": "temp_bounds_ok" if ok_tb else "temp_bounds_violated",
                "detail": msg if ok_tb else f"temp_bounds_violated: {msg}",
                "extracted_value": [tb["min"], tb["max"]],
            })

    if any(c["status"] == "FAIL" for c in checks):
        overall = "FAIL"
    elif any(c["status"] == "INCONCLUSIVE" for c in checks):
        overall = "INCONCLUSIVE"
    else:
        overall = "PASS"
    return {
        "overall": overall,
        "passed": sum(1 for c in checks if c["status"] == "PASS"),
        "failed": sum(1 for c in checks if c["status"] == "FAIL"),
        "inconclusive": sum(1 for c in checks if c["status"] == "INCONCLUSIVE"),
        "checks": checks,
    }


def build_solver_triad_envelope(
    evidence: dict[str, Any],
    audit: dict[str, Any],
    *,
    mode: str | None = None,
    revision: str | None = None,
    cad_sha256: str | None = None,
    purpose: str = "absolute_accuracy",
    unit_system: str | None = None,
) -> dict[str, Any]:
    """Build a `triad_envelope.v1` report envelope for `extract_solver.py`."""
    ctx = evidence.get("context", {})
    eff_mode = mode if mode is not None else ctx.get("mode")
    eff_rev = revision if revision is not None else ctx.get("revision")
    eff_cad = cad_sha256 if cad_sha256 is not None else ctx.get("cad_sha256")
    eff_purpose = purpose or ctx.get("purpose") or "absolute_accuracy"
    eff_units = unit_system if unit_system is not None else ctx.get("unit_system")

    checked = [str(c["gate"]) for c in audit.get("checks", []) if c.get("status") != "INCONCLUSIVE"]
    skipped = [g for g in _OPTIONAL_AUDIT_GATES if g not in checked]
    limitations: list[str] = []
    if eff_cad is None:
        limitations.append("cad_sha256 not bound (unlinked to CAD revision)")
    if eff_rev is None:
        limitations.append("revision not declared")
    if not eff_mode:
        limitations.append("operating mode not declared")
    if eff_units is None:
        limitations.append("unit_system not declared (units reported as solver_native)")
    for hdiag in evidence.get("diagnostics", {}).get("heat_time_diagnostics", []):
        limitations.append(hdiag)
    for cdiag in evidence.get("diagnostics", {}).get("heat_completeness_diagnostics", []):
        limitations.append(cdiag)
    if evidence.get("diagnostics", {}).get("err_file_ambiguous"):
        cands = evidence.get("diagnostics", {}).get("err_file_candidates", [])
        limitations.append(
            f"ambiguous/unmatched sibling .err files in run directory ({cands}; multiple .out or non-isolated .err); refusing to pick an arbitrary .err file"
        )
    if eff_purpose == "absolute_accuracy":
        limitations.append(
            "discretization uncertainty (GCI) not attached in single-run extraction; quantities remain DIAGNOSTIC"
        )
    else:
        limitations.append(
            "comparison purpose: multi-grid sensitivity and decision margin not attached; quantities remain DIAGNOSTIC"
        )
    for chk in audit.get("checks", []):
        if chk.get("status") != "PASS":
            limitations.append(f"{chk['gate']} failed: {chk['detail']}")

    return units_check.build_triad_envelope(
        check_type="solver_evidence",
        status=str(audit["overall"]),
        input_sha256=str(evidence["primary_artifact"]["sha256"]),
        checked_items=checked,
        skipped_checks=skipped,
        open_limitations=limitations,
        cad_sha256=eff_cad,
        revision=eff_rev,
        modes_checked=[eff_mode] if eff_mode else (),
    )


def _format_human_summary(evidence: dict[str, Any], audit: dict[str, Any]) -> str:
    art = evidence["primary_artifact"]
    m = evidence["model"]
    r = evidence["results"]
    lines = [
        f"Solver   : {evidence['solver']}" + (f" ({evidence['solver_version']})" if evidence.get("solver_version") else ""),
        f"Artifact : {art['path']} (sha256: {art['sha256'][:12]}...)",
        f"Mesh     : nodes={m.get('nodes')}, elements={m.get('elements')}, total_mass={m.get('total_mass')}",
    ]
    if r["reactions"]:
        last = r["reactions"][-1]
        lines.append(
            f"Reaction : set={last.get('set')} F=({last['fx']:g}, {last['fy']:g}, {last['fz']:g}) |F|={last['magnitude']:g} [line {last['line']}]"
        )
    if r["heat_flows"]:
        last_q = r["heat_flows"][-1]
        lines.append(f"HeatFlow : set={last_q.get('set')} Q={last_q['heat_flow']:g} [line {last_q['line']}]")
    if r["modes_hz"]:
        f_list = ", ".join(f"f{x['mode']}={x['freq_hz']:g}" for x in r["modes_hz"][:6])
        lines.append(f"Modes Hz : {f_list}")
    if r["buckling_factors"]:
        b_list = ", ".join(f"m{x['mode']}={x['buckling_factor']:g}" for x in r["buckling_factors"][:4])
        lines.append(f"Buckling : {b_list}")
    lines.append(f"Audit    : {audit['overall']} ({audit['passed']}/{len(audit['checks'])} passed)")
    for c in audit["checks"]:
        lines.append(f"  [{c['status']}] {c['gate']}: {c['detail']}")
    return "\n".join(lines)


def _selftest() -> None:
    ccx_dat = """
                        S T E P       1

                                INCREMENT     1

 total force (fx,fy,fz) for set N_FIX and time  0.1000000E+01

       -1.000000E-02  2.000000E-02  1.000000E+03

     E I G E N V A L U E   O U T P U T

 MODE NO    EIGENVALUE                       FREQUENCY
      1   0.3947842E+06   0.6283185E+03   0.1000000E+03   0.0000000E+00
      2   0.1579137E+07   0.1256637E+04   0.2000000E+03   0.0000000E+00

     T O T A L   E F F E C T I V E   M A S S
           X-COMPONENT     Y-COMPONENT     Z-COMPONENT     X-ROTATION      Y-ROTATION      Z-ROTATION
          0.5000000E+01   0.5000000E+01   0.5000000E+01   0.1000000E+00   0.1000000E+00   0.1000000E+00
"""
    ccx_sta = """SUMMARY OF JOB INFORMATION
  STEP      INC     ATT  ITRS     TOT TIME     STEP TIME      INC TIME
     1          1     1     1  0.100000E+01  0.100000E+01  0.100000E+01
"""
    mapdl_out = """
 |  Ansys MAPDL 2026 R1  Build 26.1  LINUX x64  |
   TOTAL MASS =  5.0200
 *GET  RFX       FROM  FSUM  ITEM=ITEM FX    VALUE=  0.0000
 *GET  RFY       FROM  FSUM  ITEM=ITEM FY    VALUE=  0.0000
 *GET  RFZ       FROM  FSUM  ITEM=ITEM FZ    VALUE= -999.50
--- M O D E L   S U M M A R Y --------------------------------------------------
Title: Synthetic_Demo
Elements       10000  (all)
   Nodes       20000
    DOFs       60000
Element
    Type      Number
     187       10000
--- S O L U T I O N   S U M M A R Y --------------------------------------------
Analysis Type: Static
 NUMBER OF WARNING MESSAGES ENCOUNTERED=          1
 NUMBER OF ERROR   MESSAGES ENCOUNTERED=          0
 |                               RUN COMPLETED                                 |
"""
    with tempfile.TemporaryDirectory() as td:
        p_dat = Path(td) / "demo.dat"
        p_sta = Path(td) / "demo.sta"
        p_out = Path(td) / "demo.out"
        p_dat.write_text(ccx_dat, encoding="utf-8")
        p_sta.write_text(ccx_sta, encoding="utf-8")
        p_out.write_text(mapdl_out, encoding="utf-8")

        ev_ccx = extract_solver_evidence(p_dat, mode="static_1kN", unit_system="SI-m")
        aud_ccx = audit_evidence(ev_ccx, expected_load=1000.0, cad_mass=5.0, min_freq_hz=80.0)
        assert aud_ccx["overall"] == "PASS", aud_ccx
        assert any(q["quantity_id"] == "reaction_fz_N_FIX" and q["unit"] == "N" for q in ev_ccx["quantities"])
        assert all(q["status"] == "DIAGNOSTIC" for q in ev_ccx["quantities"])
        env_ccx = build_solver_triad_envelope(ev_ccx, aud_ccx)
        assert env_ccx["schema"] == "triad_envelope.v1" and env_ccx["status"] == "PASS"
        aud_ccx_fail = audit_evidence(ev_ccx, expected_load=1500.0)
        assert aud_ccx_fail["overall"] == "FAIL"

        ev_mapdl = extract_solver_evidence(p_out, mode="static_1kN", unit_system="SI-m")
        aud_mapdl = audit_evidence(ev_mapdl, expected_load=1000.0, cad_mass=5.0)
        assert aud_mapdl["overall"] == "PASS", aud_mapdl
        assert ev_mapdl["model"]["elements"] == 10000

    print("OK: extract_solver.py self-test passed (CCX + MAPDL).")


class _RaisingArgumentParser(argparse.ArgumentParser):
    """Raise ValueError instead of SystemExit so --json always emits a triad_envelope."""

    def error(self, message: str):
        raise ValueError(message)


class _SingleOptionAction(argparse.Action):
    """Reject duplicate singleton CLI options instead of silently taking the last value."""

    def __call__(self, parser, namespace, values, option_string=None):
        seen = getattr(namespace, "_seen_opts", None)
        if seen is None:
            seen = set()
            setattr(namespace, "_seen_opts", seen)
        if self.dest in seen:
            raise ValueError(f"Duplicate CLI option: {option_string}")
        seen.add(self.dest)
        setattr(namespace, self.dest, values)


def _extract_out_arg(raw_argv: list[str]) -> str | None:
    for i, tok in enumerate(raw_argv):
        if tok == "--out" and i + 1 < len(raw_argv) and not raw_argv[i + 1].startswith("-"):
            return raw_argv[i + 1]
        if tok.startswith("--out="):
            val = tok.split("=", 1)[1]
            return val or None
    return None


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = _RaisingArgumentParser(
        description="Extract provenance-tagged evidence from CalculiX (.dat) or Ansys MAPDL (.out) files."
    )
    parser.add_argument("path", nargs="?", help="Path to solver output (.dat or .out). Omit to run self-test.")
    parser.add_argument("--solver", action=_SingleOptionAction, choices=["auto", "ccx", "mapdl"], default="auto")
    parser.add_argument("--no-siblings", action="store_true", help="Do not inspect sibling .sta/.inp/.err files.")
    parser.add_argument("--mode", action=_SingleOptionAction, type=str, default=None, help="Operating/load mode identifier (e.g. cryo_4K_70K).")
    parser.add_argument("--revision", action=_SingleOptionAction, type=str, default=None, help="Design/CAD revision identifier (e.g. Rev B).")
    parser.add_argument("--cad-sha256", action=_SingleOptionAction, type=str, default=None, help="64-hex SHA-256 of the source CAD STEP file.")
    parser.add_argument(
        "--purpose",
        action=_SingleOptionAction,
        choices=["comparison", "absolute_accuracy"],
        default="absolute_accuracy",
        help="Intended use of extracted quantities (default: absolute_accuracy).",
    )
    parser.add_argument(
        "--unit-system",
        action=_SingleOptionAction,
        choices=list(units_check.CANONICAL_UNIT_SYSTEMS),
        default=None,
        help="Coherent solver unit system (SI-m, mm-t-s, mm-kg-ms).",
    )
    parser.add_argument("--temp-unit", action=_SingleOptionAction, choices=["K", "degC"], default="K", help="Temperature unit when --unit-system is set.")
    parser.add_argument("--expected-load", action=_SingleOptionAction, type=float, default=None, help="Independent target load resultant.")
    parser.add_argument("--load-component", action=_SingleOptionAction, choices=["mag", "fx", "fy", "fz"], default="mag")
    parser.add_argument("--load-set", action=_SingleOptionAction, type=str, default=None, help="Restrict load parity to this reaction node set.")
    parser.add_argument("--tol-load", action=_SingleOptionAction, type=float, default=0.01, help="Relative tolerance for load parity (default 0.01).")
    parser.add_argument("--cad-mass", action=_SingleOptionAction, type=float, default=None, help="Idealized CAD reference mass.")
    parser.add_argument("--tol-mass", action=_SingleOptionAction, type=float, default=0.02, help="Relative tolerance for CAD/mesh mass parity (default 0.02).")
    parser.add_argument("--expected-heat", action=_SingleOptionAction, type=float, default=None, help="Net applied heat input Q_in (verified signed against -sum(Q_react)).")
    parser.add_argument("--heat-set", action=_SingleOptionAction, type=str, default=None, help="Restrict heat parity to this boundary node set.")
    parser.add_argument("--expected-ports", action=_SingleOptionAction, type=str, default=None, help="Comma-separated list of expected heat-balance ports (required to attest completeness on MAPDL FSUM).")
    parser.add_argument("--tol-heat", action=_SingleOptionAction, type=float, default=0.01)
    parser.add_argument("--min-buckling-sf", action=_SingleOptionAction, type=float, default=None, help="Minimum required first buckling factor.")
    parser.add_argument("--min-freq-hz", action=_SingleOptionAction, type=float, default=None, help="Minimum required first modal frequency (Hz).")
    parser.add_argument("--temp-table-csv", action=_SingleOptionAction, type=str, default=None, help="Optional external nodal temperature table CSV (1-col *VWRITE or 2-col node_id,temp).")
    parser.add_argument("--t-sink-min", action=_SingleOptionAction, type=float, default=None, help="Minimum boundary/sink temperature for thermal bounds check.")
    parser.add_argument("--t-source-max", action=_SingleOptionAction, type=float, default=None, help="Optional maximum boundary temperature (requires --t-sink-min).")
    parser.add_argument("--tol-temp", action=_SingleOptionAction, type=float, default=0.0)
    parser.add_argument("--out", action=_SingleOptionAction, type=str, default=None, help="Write full evidence+audit JSON to this file.")
    parser.add_argument("--json", action="store_true", help="Print full JSON to stdout instead of concise findings.")

    def _emit_usage_error(msg: str, want_json: bool, out_path: str | None = None) -> int:
        err_env = units_check.build_triad_envelope(
            check_type="solver_evidence",
            status="USAGE_ERROR",
            input_sha256=units_check.canonical_input_sha256({"argv": raw_argv}),
            checked_items=[],
            skipped_checks=["solver_health", *_OPTIONAL_AUDIT_GATES],
            open_limitations=[msg],
        )
        err_payload = {
            "status": "USAGE_ERROR",
            "error": msg,
            "triad_envelope": err_env,
            "audit": {"overall": "USAGE_ERROR", "passed": 0, "failed": 0, "checks": []},
        }
        serialized_err = json.dumps(err_payload, indent=2, ensure_ascii=False, allow_nan=False)
        if out_path:
            out_p = Path(out_path)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(serialized_err + "\n", encoding="utf-8")
        if want_json:
            print(serialized_err)
        else:
            print(f"error: {msg}", file=sys.stderr)
        return 2

    try:
        args = parser.parse_args(raw_argv)
    except ValueError as exc:
        return _emit_usage_error(str(exc), "--json" in raw_argv, _extract_out_arg(raw_argv))

    if args.path is None:
        _selftest()
        return 0

    try:
        ev = extract_solver_evidence(
            args.path,
            solver=args.solver,
            include_siblings=not args.no_siblings,
            mode=args.mode,
            revision=args.revision,
            cad_sha256=args.cad_sha256,
            purpose=args.purpose,
            unit_system=args.unit_system,
            temp_unit=args.temp_unit,
            expected_ports=args.expected_ports,
            temp_table_csv=args.temp_table_csv,
        )
        aud = audit_evidence(
            ev,
            expected_load=args.expected_load,
            load_component=args.load_component,
            load_set=args.load_set,
            tol_load=args.tol_load,
            cad_mass=args.cad_mass,
            tol_mass=args.tol_mass,
            expected_heat=args.expected_heat,
            heat_set=args.heat_set,
            tol_heat=args.tol_heat,
            expected_ports=args.expected_ports,
            min_buckling_sf=args.min_buckling_sf,
            min_freq_hz=args.min_freq_hz,
            t_sink_min=args.t_sink_min,
            t_source_max=args.t_source_max,
            tol_temp=args.tol_temp,
        )
        envelope = build_solver_triad_envelope(
            ev,
            aud,
            mode=args.mode,
            revision=args.revision,
            cad_sha256=args.cad_sha256,
            purpose=args.purpose,
            unit_system=args.unit_system,
        )
    except (ValueError, FileNotFoundError) as exc:
        return _emit_usage_error(str(exc), bool(args.json), args.out)

    payload = {
        "status": aud["overall"],
        "analysis_kind": ev["analysis_kind"],
        "analysis_kinds": ev["analysis_kinds"],
        "triad_envelope": envelope,
        "evidence": ev,
        "audit": aud,
    }
    serialized = json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(serialized + "\n", encoding="utf-8")

    if args.json:
        print(serialized)
    else:
        print(_format_human_summary(ev, aud))
    if aud["overall"] == "PASS":
        return 0
    if aud["overall"] == "INCONCLUSIVE":
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
