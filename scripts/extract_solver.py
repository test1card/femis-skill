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
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

# Allow running either as a script (`python scripts/extract_solver.py`) or imported.
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import units_check  # noqa: E402

SCHEMA_VERSION = "femis.solver_evidence.v1"

_FLOAT_RE = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"
_NUM_RE = re.compile(_FLOAT_RE)

# CalculiX .dat patterns
_CCX_STEP_RE = re.compile(r"^\s*S\s+T\s+E\s+P\s+(\d+)\s*$")
_CCX_INC_RE = re.compile(r"^\s*INCREMENT\s+(\d+)\s*$")
_CCX_FORCE_RE = re.compile(
    r"^\s*total\s+force\s*\(\s*fx\s*,\s*fy\s*,\s*fz\s*\)\s+for\s+set\s+(\S+)\s+and\s+time\s+(" + _FLOAT_RE + r")",
    re.IGNORECASE,
)
_CCX_HEAT_RE = re.compile(
    r"^\s*total\s+heat\s+generation\s+for\s+set\s+(\S+)\s+and\s+time\s+(" + _FLOAT_RE + r")",
    re.IGNORECASE,
)
_CCX_TEMP_HDR_RE = re.compile(
    r"^\s*temperatures\s+for\s+set\s+(\S+)\s+and\s+time\s+(" + _FLOAT_RE + r")",
    re.IGNORECASE,
)

# MAPDL .out patterns
_MAPDL_MASS_RE = re.compile(r"^\s*TOTAL\s+MASS\s*=\s*(" + _FLOAT_RE + r")", re.IGNORECASE)
_MAPDL_WARN_RE = re.compile(r"NUMBER\s+OF\s+WARNING\s+MESSAGES\s+ENCOUNTERED\s*=\s*(\d+)", re.IGNORECASE)
_MAPDL_ERR_RE = re.compile(r"NUMBER\s+OF\s+ERROR\s+MESSAGES\s+ENCOUNTERED\s*=\s*(\d+)", re.IGNORECASE)
_MAPDL_FSUM_GET_RE = re.compile(
    r"^\s*\*GET\s+\S+\s+FROM\s+FSUM\s+ITEM=ITEM\s+(FX|FY|FZ|HEAT)\s+VALUE=\s*(" + _FLOAT_RE + r")",
    re.IGNORECASE,
)
_MAPDL_FREQ_GET_RE = re.compile(
    r"^\s*\*GET\s+\S+\s+FROM\s+ACTI\s+ITEM=SET\s+FREQ\s+VALUE=\s*(" + _FLOAT_RE + r")",
    re.IGNORECASE,
)
_MAPDL_VERSION_RE = re.compile(r"\|\s*(Ansys\s+MAPDL[^|]+?)\s*\|")
_MAPDL_ANALYSIS_RE = re.compile(r"^\s*Analysis\s+Type:\s*(.+?)\s*$")
_MAPDL_TITLE_RE = re.compile(r"^\s*Title:\s*(.+?)\s*$")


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
    with sta_path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, line in enumerate(fh, 1):
            parts = line.split()
            if len(parts) == 7:
                try:
                    step = int(parts[0])
                    inc = int(parts[1])
                    att = int(parts[2])
                    itrs = int(parts[3])
                    tot_t = _parse_float(parts[4])
                    step_t = _parse_float(parts[5])
                    inc_t = _parse_float(parts[6])
                except ValueError:
                    continue
                max_attempts = max(max_attempts, att)
                increments.append({
                    "step": step,
                    "increment": inc,
                    "attempts": att,
                    "iterations": itrs,
                    "total_time": tot_t,
                    "step_time": step_t,
                    "inc_time": inc_t,
                    "line": lineno,
                })
    return {
        "path": str(sta_path),
        "sha256": sha256_file(sta_path),
        "converged_increments": len(increments),
        "max_attempts": max_attempts,
        "final_total_time": increments[-1]["total_time"] if increments else None,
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


def extract_ccx(dat_path: Path, *, include_siblings: bool = True) -> dict[str, Any]:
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

    pending: dict[str, Any] | None = None
    section: str | None = None
    cur_temp_block: dict[str, Any] | None = None

    with dat_path.open("r", encoding="utf-8", errors="replace") as fh:
        for lineno, raw in enumerate(fh, 1):
            s = raw.strip()

            m_step = _CCX_STEP_RE.match(raw)
            if m_step:
                step = int(m_step.group(1))
                section = None
                cur_temp_block = None
                continue

            m_inc = _CCX_INC_RE.match(raw)
            if m_inc:
                inc = int(m_inc.group(1))
                section = None
                cur_temp_block = None
                continue

            if pending is not None:
                if not s:
                    continue
                nums = [_parse_float(x) for x in _NUM_RE.findall(s)]
                kind = pending["kind"]
                if kind == "force" and len(nums) >= 3:
                    fx, fy, fz = nums[0], nums[1], nums[2]
                    reactions.append({
                        "step": pending["step"],
                        "increment": pending["increment"],
                        "set": pending["set"],
                        "time": pending["time"],
                        "fx": fx,
                        "fy": fy,
                        "fz": fz,
                        "magnitude": math.sqrt(fx * fx + fy * fy + fz * fz),
                        "line": lineno,
                    })
                    pending = None
                    continue
                if kind == "heat" and len(nums) >= 1:
                    heat_flows.append({
                        "step": pending["step"],
                        "increment": pending["increment"],
                        "set": pending["set"],
                        "time": pending["time"],
                        "heat_flow": nums[0],
                        "line": lineno,
                    })
                    pending = None
                    continue
                if kind == "total_mass":
                    if len(nums) >= 6:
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
                    # Skip header line like "X-COMPONENT Y-COMPONENT ..."
                    continue

            m_f = _CCX_FORCE_RE.match(raw)
            if m_f:
                pending = {
                    "kind": "force",
                    "step": step,
                    "increment": inc,
                    "set": m_f.group(1),
                    "time": _parse_float(m_f.group(2)),
                }
                section = None
                cur_temp_block = None
                continue

            m_q = _CCX_HEAT_RE.match(raw)
            if m_q:
                pending = {
                    "kind": "heat",
                    "step": step,
                    "increment": inc,
                    "set": m_q.group(1),
                    "time": _parse_float(m_q.group(2)),
                }
                section = None
                cur_temp_block = None
                continue

            m_t = _CCX_TEMP_HDR_RE.match(raw)
            if m_t:
                cur_temp_block = {
                    "step": step,
                    "increment": inc,
                    "set": m_t.group(1),
                    "time": _parse_float(m_t.group(2)),
                    "min": None,
                    "max": None,
                    "count": 0,
                    "line": lineno,
                }
                temp_blocks.append(cur_temp_block)
                section = "TEMPS"
                continue

            if "E I G E N V A L U E   O U T P U T" in raw:
                section = "EIGEN"
                cur_temp_block = None
                continue
            if "B U C K L I N G   F A C T O R   O U T P U T" in raw:
                section = "BUCKLE"
                cur_temp_block = None
                continue
            if "T O T A L   E F F E C T I V E   M A S S" in raw:
                section = None
                cur_temp_block = None
                pending = {"kind": "total_mass"}
                continue
            if "P A R T I C I P A T I O N   F A C T O R S" in raw or "E F F E C T I V E   M O D A L   M A S S" in raw:
                section = None
                cur_temp_block = None
                continue

            if section == "EIGEN" and s:
                parts = s.split()
                if len(parts) >= 5 and parts[0].isdigit():
                    try:
                        modes.append({
                            "mode": int(parts[0]),
                            "eigenvalue": _parse_float(parts[1]),
                            "freq_rad": _parse_float(parts[2]),
                            "freq_hz": _parse_float(parts[3]),
                            "imag_rad": _parse_float(parts[4]),
                            "line": lineno,
                        })
                    except ValueError:
                        pass
            elif section == "BUCKLE" and s:
                parts = s.split()
                if len(parts) >= 2 and parts[0].isdigit():
                    try:
                        buckling_factors.append({
                            "mode": int(parts[0]),
                            "buckling_factor": _parse_float(parts[1]),
                            "line": lineno,
                        })
                    except ValueError:
                        pass
            elif section == "TEMPS" and cur_temp_block is not None and s:
                parts = s.split()
                if len(parts) == 2 and parts[0].isdigit():
                    try:
                        tv = _parse_float(parts[1])
                    except ValueError:
                        continue
                    cur_temp_block["count"] += 1
                    cur_temp_block["min"] = tv if cur_temp_block["min"] is None else min(cur_temp_block["min"], tv)
                    cur_temp_block["max"] = tv if cur_temp_block["max"] is None else max(cur_temp_block["max"], tv)

    siblings: dict[str, Any] = {}
    if include_siblings:
        sta_path = dat_path.with_suffix(".sta")
        if sta_path.is_file():
            siblings["sta"] = _parse_ccx_sta(sta_path)
        log_path = dat_path.with_suffix(".log")
        if log_path.is_file():
            siblings["log"] = _parse_ccx_log(log_path)
        inp_path = dat_path.with_suffix(".inp")
        if inp_path.is_file():
            siblings["inp"] = _parse_ccx_inp_summary(inp_path)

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
    ccx_errors = log_info.get("errors", 0)
    ccx_warnings = log_info.get("warnings", 0)
    sta_incs = siblings.get("sta", {}).get("converged_increments")
    if "log" in siblings:
        ccx_completed = bool(log_info["job_finished"] and ccx_errors == 0)
        completion_evidence = "log_job_finished" if ccx_completed else "log_incomplete_or_errors"
    elif sta_incs is not None and sta_incs > 0:
        ccx_completed = True
        completion_evidence = "sta_converged"
    else:
        # Fail closed: a bare .dat without .log ("Job finished") or converged .sta
        # cannot prove normal solver completion (guards against truncated outputs).
        ccx_completed = False
        completion_evidence = "unverified_missing_log_and_sta"

    return {
        "schema": SCHEMA_VERSION,
        "solver": "CalculiX",
        "primary_artifact": {
            "path": str(dat_path),
            "sha256": dat_sha,
        },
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
            "warnings": ccx_warnings,
            "shape_warnings": 0,
            "converged_increments": sta_incs,
            "run_completed": ccx_completed,
            "completion_evidence": completion_evidence,
            "journal_conflict": False,
        },
        "results": {
            "reactions": reactions,
            "heat_flows": heat_flows,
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
    fsum_buf: dict[str, tuple[float, int]] = {}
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

    def flush_fsum() -> None:
        nonlocal fsum_buf
        if not fsum_buf:
            return
        if "HEAT" in fsum_buf:
            val, ln = fsum_buf["HEAT"]
            heat_flows.append({"set": "FSUM", "heat_flow": val, "line": ln})
        if any(k in fsum_buf for k in ("FX", "FY", "FZ")):
            fx, lnx = fsum_buf.get("FX", (0.0, 0))
            fy, lny = fsum_buf.get("FY", (0.0, 0))
            fz, lnz = fsum_buf.get("FZ", (0.0, 0))
            ln = min(x for x in (lnx, lny, lnz) if x > 0)
            reactions.append({
                "set": "FSUM",
                "fx": fx,
                "fy": fy,
                "fz": fz,
                "magnitude": math.sqrt(fx * fx + fy * fy + fz * fz),
                "line": ln,
            })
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
                mass_records.append({"value": _parse_float(m_mass.group(1)), "line": lineno})
                continue

            m_w = _MAPDL_WARN_RE.search(raw)
            if m_w:
                warnings_reported = int(m_w.group(1))
                continue

            m_e = _MAPDL_ERR_RE.search(raw)
            if m_e:
                errors_reported = int(m_e.group(1))
                continue

            if "SUMMATION POINT=" in raw or "SET COMMAND GOT LOAD STEP=" in raw or "SOLUTION IS DONE" in raw:
                flush_fsum()

            m_fsum = _MAPDL_FSUM_GET_RE.match(raw)
            if m_fsum:
                comp = m_fsum.group(1).upper()
                val = _parse_float(m_fsum.group(2))
                if comp in fsum_buf:
                    flush_fsum()
                fsum_buf[comp] = (val, lineno)
                continue

            if "ANTYPE,BUCKLE" in raw.upper() or "BUCKLING ANALYSIS" in raw.upper():
                seen_buckling_context = True

            m_bf = _MAPDL_FREQ_GET_RE.match(raw)
            if m_bf and seen_buckling_context:
                buckling_factors.append({
                    "mode": len(buckling_factors) + 1,
                    "buckling_factor": _parse_float(m_bf.group(1)),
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
                if "BUCKL" in at.upper():
                    seen_buckling_context = True

            if "PARTICIPATION FACTOR CALCULATION" in raw:
                in_part_x = ("X  DIRECTION" in raw)
                in_lanczos_freq = False
                continue
            if "*** FREQUENCIES FROM BLOCK LANCZOS ITERATION ***" in raw:
                in_lanczos_freq = True
                in_part_x = False
                continue

            if in_part_x:
                parts = raw.split()
                if len(parts) >= 8 and parts[0].isdigit():
                    try:
                        m_idx = int(parts[0])
                        freq = _parse_float(parts[1])
                        modes_by_num[m_idx] = {"mode": m_idx, "freq_hz": freq, "line": lineno}
                    except ValueError:
                        pass
                elif "SUM OF EFFECTIVE MASSES" in raw:
                    in_part_x = False
            elif in_lanczos_freq:
                parts = raw.split()
                if len(parts) == 2 and parts[0].isdigit():
                    try:
                        m_idx = int(parts[0])
                        freq = _parse_float(parts[1])
                        modes_by_num.setdefault(m_idx, {"mode": m_idx, "freq_hz": freq, "line": lineno})
                    except ValueError:
                        pass
                elif "PARTICIPATION" in raw or "S O L U T I O N" in raw:
                    in_lanczos_freq = False

    flush_fsum()

    siblings: dict[str, Any] = {}
    if include_siblings:
        err_path = out_path.with_suffix(".err")
        if err_path.is_file():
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
    err_count = max(err_candidates) if err_candidates else 0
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

    return {
        "schema": SCHEMA_VERSION,
        "solver": "Ansys MAPDL",
        "solver_version": version,
        "title": title,
        "analysis_types": analysis_types,
        "primary_artifact": {
            "path": str(out_path),
            "sha256": out_sha,
        },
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
            "out_errors": errors_reported,
            "err_file_errors": err_file_errors,
            "journal_conflict": journal_conflict,
            "warnings": warn_count,
            "shape_warnings": shape_warnings,
            "run_completed": run_completed,
            "completion_evidence": "mapdl_run_completed" if run_completed else "missing_run_completed_banner",
        },
        "results": {
            "reactions": reactions,
            "heat_flows": heat_flows,
            "modes_hz": modes_sorted,
            "buckling_factors": buckling_factors,
            "temperature_bounds": None,
        },
    }


def extract_solver_evidence(
    path: Path | str,
    *,
    solver: str = "auto",
    include_siblings: bool = True,
) -> dict[str, Any]:
    p = Path(path)
    chosen = detect_solver(p) if solver == "auto" else solver.lower()
    if chosen == "ccx":
        return extract_ccx(p, include_siblings=include_siblings)
    if chosen == "mapdl":
        return extract_mapdl(p, include_siblings=include_siblings)
    raise ValueError(f"Unsupported solver '{solver}' (expected 'auto', 'ccx', or 'mapdl')")


def _select_final_records(
    records: list[dict[str, Any]],
    *,
    target_set: str | None = None,
) -> list[dict[str, Any]]:
    if not records:
        return []
    if "step" in records[-1]:
        final_key = (records[-1]["step"], records[-1].get("increment"))
        scoped = [r for r in records if (r.get("step"), r.get("increment")) == final_key]
    else:
        scoped = [records[-1]] if target_set is None else records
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

    # 2. Load resultant parity (sums all sets at final step/increment unless load_set is specified;
    #    signed check on fx/fy/fz, unsigned positive-only check on mag)
    if expected_load is not None:
        comp = load_component.lower()
        if comp not in ("fx", "fy", "fz", "mag"):
            raise ValueError(f"load_component must be one of fx, fy, fz, mag; got '{load_component}'")
        rxns = _select_final_records(res["reactions"], target_set=load_set)
        if not rxns:
            checks.append({
                "gate": "load_parity",
                "status": "FAIL",
                "detail": f"No reaction force records extracted (load_set={load_set!r}).",
            })
        elif comp == "mag" and expected_load < 0:
            checks.append({
                "gate": "load_parity",
                "status": "FAIL",
                "detail": "Negative expected_load cannot be checked with unsigned 'mag'; pass load_component='fx'|'fy'|'fz'.",
            })
        else:
            fx = sum(r["fx"] for r in rxns)
            fy = sum(r["fy"] for r in rxns)
            fz = sum(r["fz"] for r in rxns)
            mag = math.sqrt(fx * fx + fy * fy + fz * fz)
            comp_map = {"fx": fx, "fy": fy, "fz": fz, "mag": mag}
            measured = comp_map[comp]
            msg = units_check.load_parity_check(expected_load, measured, tol=tol_load)
            sets_used = [r.get("set") for r in rxns]
            lines_used = [r["line"] for r in rxns]
            checks.append({
                "gate": "load_parity",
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
    #    at the final step/increment, or exact signed port reaction when heat_set is given)
    if expected_heat is not None:
        if "step" in (res["heat_flows"][-1] if res["heat_flows"] else {}):
            hfs = _select_final_records(res["heat_flows"], target_set=heat_set)
        else:
            hfs = [r for r in res["heat_flows"] if heat_set is None or r.get("set") == heat_set]
        if not hfs:
            checks.append({
                "gate": "heat_balance",
                "status": "FAIL",
                "detail": f"No heat-flow reaction records extracted (heat_set={heat_set!r}).",
            })
        else:
            net_q_react = sum(r["heat_flow"] for r in hfs)
            # Conservation check: net boundary reaction heat must equal -expected_heat (with sign!)
            msg = units_check.load_parity_check(-expected_heat, net_q_react, tol=tol_heat)
            sets_used = [r.get("set") for r in hfs]
            lines_used = [r["line"] for r in hfs]
            checks.append({
                "gate": "heat_balance",
                "status": "PASS" if msg.startswith("OK") else "FAIL",
                "detail": f"{msg} [lines={lines_used}, sets={sets_used}, net_Q_react={net_q_react:g}]",
                "extracted_value": net_q_react,
                "line": lines_used[-1],
            })

    # 5. Buckling load factor threshold
    if min_buckling_sf is not None:
        bfs = res["buckling_factors"]
        if not bfs:
            checks.append({
                "gate": "buckling_margin",
                "status": "FAIL",
                "detail": "No buckling factors extracted from solver output.",
            })
        else:
            first_bf = bfs[0]
            ok = first_bf["buckling_factor"] >= min_buckling_sf
            checks.append({
                "gate": "buckling_margin",
                "status": "PASS" if ok else "FAIL",
                "detail": f"mode 1 buckling factor = {first_bf['buckling_factor']:g} vs min {min_buckling_sf:g} [line {first_bf['line']}].",
                "extracted_value": first_bf["buckling_factor"],
                "line": first_bf["line"],
            })

    # 6. First modal frequency threshold
    if min_freq_hz is not None:
        ms = res["modes_hz"]
        if not ms:
            checks.append({
                "gate": "modal_min_freq",
                "status": "FAIL",
                "detail": "No modal frequencies extracted from solver output.",
            })
        else:
            f1 = ms[0]
            ok = f1["freq_hz"] >= min_freq_hz
            checks.append({
                "gate": "modal_min_freq",
                "status": "PASS" if ok else "FAIL",
                "detail": f"mode 1 frequency = {f1['freq_hz']:g} Hz vs min {min_freq_hz:g} Hz [line {f1['line']}].",
                "extracted_value": f1["freq_hz"],
                "line": f1["line"],
            })

    # 7. Thermal maximum-principle bounds
    if t_sink_min is not None:
        tb = res.get("temperature_bounds")
        if not tb or tb["min"] is None or tb["max"] is None:
            checks.append({
                "gate": "thermal_bounds",
                "status": "FAIL",
                "detail": "No temperature field bounds extracted from solver output.",
            })
        else:
            msg = units_check.thermal_bounds_check(
                t_sink_min, tb["min"], tb["max"], t_source_max=t_source_max, tol=tol_temp
            )
            checks.append({
                "gate": "thermal_bounds",
                "status": "PASS" if msg.startswith("OK") else "FAIL",
                "detail": msg,
                "extracted_value": [tb["min"], tb["max"]],
            })

    overall = "PASS" if all(c["status"] == "PASS" for c in checks) else "FAIL"
    return {
        "overall": overall,
        "passed": sum(1 for c in checks if c["status"] == "PASS"),
        "failed": sum(1 for c in checks if c["status"] == "FAIL"),
        "checks": checks,
    }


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

        ev_ccx = extract_solver_evidence(p_dat)
        aud_ccx = audit_evidence(ev_ccx, expected_load=1000.0, cad_mass=5.0, min_freq_hz=80.0)
        assert aud_ccx["overall"] == "PASS", aud_ccx
        aud_ccx_fail = audit_evidence(ev_ccx, expected_load=1500.0)
        assert aud_ccx_fail["overall"] == "FAIL"

        ev_mapdl = extract_solver_evidence(p_out)
        aud_mapdl = audit_evidence(ev_mapdl, expected_load=1000.0, cad_mass=5.0)
        assert aud_mapdl["overall"] == "PASS", aud_mapdl
        assert ev_mapdl["model"]["elements"] == 10000

    print("OK: extract_solver.py self-test passed (CCX + MAPDL).")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract provenance-tagged evidence from CalculiX (.dat) or Ansys MAPDL (.out) files."
    )
    parser.add_argument("path", nargs="?", help="Path to solver output (.dat or .out). Omit to run self-test.")
    parser.add_argument("--solver", choices=["auto", "ccx", "mapdl"], default="auto")
    parser.add_argument("--no-siblings", action="store_true", help="Do not inspect sibling .sta/.inp/.err files.")
    parser.add_argument("--expected-load", type=float, default=None, help="Independent target load resultant.")
    parser.add_argument("--load-component", choices=["mag", "fx", "fy", "fz"], default="mag")
    parser.add_argument("--load-set", type=str, default=None, help="Restrict load_parity to this reaction node set.")
    parser.add_argument("--tol-load", type=float, default=0.01, help="Relative tolerance for load parity (default 0.01).")
    parser.add_argument("--cad-mass", type=float, default=None, help="Idealized CAD reference mass.")
    parser.add_argument("--tol-mass", type=float, default=0.02, help="Relative tolerance for CAD/mesh mass parity (default 0.02).")
    parser.add_argument("--expected-heat", type=float, default=None, help="Net applied heat input Q_in (verified signed against -sum(Q_react)).")
    parser.add_argument("--heat-set", type=str, default=None, help="Restrict heat_balance to this boundary node set.")
    parser.add_argument("--tol-heat", type=float, default=0.01)
    parser.add_argument("--min-buckling-sf", type=float, default=None, help="Minimum required first buckling factor.")
    parser.add_argument("--min-freq-hz", type=float, default=None, help="Minimum required first modal frequency (Hz).")
    parser.add_argument("--t-sink-min", type=float, default=None, help="Minimum boundary/sink temperature for thermal bounds check.")
    parser.add_argument("--t-source-max", type=float, default=None, help="Optional maximum boundary temperature.")
    parser.add_argument("--tol-temp", type=float, default=0.0)
    parser.add_argument("--out", type=str, default=None, help="Write full evidence+audit JSON to this file.")
    parser.add_argument("--json", action="store_true", help="Print full JSON to stdout instead of concise findings.")
    args = parser.parse_args(argv)

    if args.path is None:
        _selftest()
        return 0

    ev = extract_solver_evidence(args.path, solver=args.solver, include_siblings=not args.no_siblings)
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
        min_buckling_sf=args.min_buckling_sf,
        min_freq_hz=args.min_freq_hz,
        t_sink_min=args.t_sink_min,
        t_source_max=args.t_source_max,
        tol_temp=args.tol_temp,
    )
    payload = {"evidence": ev, "audit": aud}
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(_format_human_summary(ev, aud))
    return 0 if aud["overall"] == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
