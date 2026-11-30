"""Deterministic Gate C episode validator (schema v0.2, fail-closed).

Two layers:
1. JSON Schema draft-07 (GATE_C_DATA_SCHEMA.json): structural + stage-conditional
   requirements (R2/R3/R5).
2. Deterministic cross-field checks that JSON Schema cannot express: monotonic
   event ordering and duration consistency (R2), data-quality thresholds,
   trace/manifest integrity (R3), containment and control-network evidence refs
   (R1/R5), and the rule that data_quality.valid=true is impossible without all
   stage-specific supporting evidence.

No robot access, no network access. Used by test_gatec_schema.py and by the
documentation checker.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import jsonschema

HERE = Path(__file__).resolve().parents[1]
SCHEMA_PATH = HERE / "GATE_C_DATA_SCHEMA.json"

# Validator defaults for data-quality gating. These are TOOLING defaults pending
# the frozen QC-v1 (real-robot calibration); confirmation runs must pass the QC-v1
# values explicitly (--min-coverage / --max-gap-s).
MIN_COVERAGE = 0.95
MAX_GAP_S = 0.10

STAGE_BY_KIND = {"static": {"C-G1"}, "motion": {"C-G2", "C-G4"}, "fault_injection": {"C-G3"}}
SCENARIO_PREFIX = {"static": "S", "motion": ("L", "E"), "fault_injection": "A"}
MOTION_EVENTS = ("mcp_server_receive", "termination_decision", "first_tele_zero",
                 "downstream_cmd_zero", "terminal_commit")
TRACE_KEYS = ("odom", "imu_trace", "joint_trace", "contact_trace", "command_trace", "cmd_vel_trace")


def _err(errors: list[str], msg: str) -> None:
    errors.append(msg)


def parse_manifest(path: Path) -> tuple[dict[str, str], list[str]]:
    entries: dict[str, str] = {}
    errors: list[str] = []
    for lineno, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            errors.append(f"manifest line {lineno}: malformed ({line[:60]!r})")
            continue
        sha, raw = parts[0].lower(), parts[1].strip()
        if raw.startswith("*"):
            raw = raw[1:]
        if raw.startswith("/") or raw.startswith("\\"):
            errors.append(f"manifest line {lineno}: absolute path rejected ({raw!r})")
            continue
        norm = raw[2:] if raw.startswith("./") else raw
        norm_path = Path(norm)
        if ".." in norm_path.parts:
            errors.append(f"manifest line {lineno}: path traversal rejected ({raw!r})")
            continue
        if norm in entries:
            errors.append(f"manifest line {lineno}: duplicate entry ({norm!r})")
            continue
        entries[norm] = sha
    return entries, errors


def _declared_paths(rec: dict[str, Any]) -> set[str]:
    paths: set[str] = set()
    art = rec.get("artifacts") or {}
    if art.get("episode_json"):
        paths.add(str(art["episode_json"]))
    for p in art.get("raw_logs") or []:
        paths.add(str(p))
    for p in art.get("video") or []:
        paths.add(str(p))
    for trace in (rec.get("traces") or {}).values():
        if isinstance(trace, dict) and trace.get("path"):
            paths.add(str(trace["path"]))
    return paths


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_manifest(rec: dict[str, Any], bundle_root: Path | None, errors: list[str]) -> None:
    art = rec.get("artifacts") or {}
    manifest_ref = art.get("sha256_manifest")
    if not manifest_ref:
        _err(errors, "artifacts.sha256_manifest must be non-empty")
        return
    if bundle_root is None:
        _err(errors, "bundle_root is required to verify artifacts.sha256_manifest")
        return
    manifest_path = bundle_root / manifest_ref
    if not manifest_path.is_file():
        _err(errors, f"manifest not found: {manifest_ref}")
        return
    entries, m_errors = parse_manifest(manifest_path)
    errors.extend(m_errors)
    declared = _declared_paths(rec)
    if not declared:
        _err(errors, "no artifact paths declared (episode/raw logs/traces)")
    for rel in sorted(declared):
        if rel not in entries:
            _err(errors, f"declared artifact missing from manifest: {rel}")
            continue
        p = bundle_root / rel
        if not p.is_file():
            _err(errors, f"declared artifact missing on disk: {rel}")
            continue
        if _sha256(p) != entries[rel]:
            _err(errors, f"SHA256 mismatch: {rel}")


def _check_events(rec: dict[str, Any], errors: list[str]) -> None:
    events = rec.get("events") or {}
    for name in MOTION_EVENTS:
        if not events.get(name):
            _err(errors, f"events.{name} is required and non-null")
    def mono(name: str) -> int | None:
        ev = events.get(name)
        return None if not ev else int(ev["mono_ns"])
    hir, send, recv = mono("human_input_arrival"), mono("mcp_client_send"), mono("mcp_server_receive")
    dec, zero, cmd, term = mono("termination_decision"), mono("first_tele_zero"), mono("downstream_cmd_zero"), mono("terminal_commit")
    if hir is not None and send is not None and hir > send:
        _err(errors, "events.human_input_arrival > mcp_client_send (monotonic order)")
    if send is not None and recv is not None and send > recv:
        _err(errors, "events.mcp_client_send > mcp_server_receive (monotonic order)")
    if recv is not None and dec is not None and recv > dec:
        _err(errors, "events.mcp_server_receive > termination_decision (monotonic order)")
    if dec is not None and zero is not None and zero < dec:
        _err(errors, "events.first_tele_zero precedes termination_decision (monotonic order)")
    if zero is not None and cmd is not None and cmd < zero:
        _err(errors, "events.downstream_cmd_zero precedes first_tele_zero (monotonic order)")
    if dec is not None and term is not None and term < dec:
        _err(errors, "events.terminal_commit precedes termination_decision (monotonic order)")
    metrics = rec.get("metrics") or {}
    c1 = metrics.get("c1") or {}
    if zero is not None and dec is not None:
        expected = zero - dec
        claimed = c1.get("zero_latency_ns")
        if claimed is not None and int(claimed) != expected:
            _err(errors, f"metrics.c1.zero_latency_ns {claimed} != computed {expected} "
                         "(durations must come from CLOCK_MONOTONIC events)")
    if cmd is not None and zero is not None and c1.get("cmd_zero_latency_ns") is not None:
        if int(c1["cmd_zero_latency_ns"]) != cmd - zero:
            _err(errors, "metrics.c1.cmd_zero_latency_ns != downstream_cmd_zero - first_tele_zero")


def _check_data_quality(rec: dict[str, Any], errors: list[str],
                        min_coverage: float, max_gap_s: float) -> None:
    dq = rec.get("data_quality") or {}
    mdq = (rec.get("metrics") or {}).get("data_quality") or {}
    if dq.get("coverage") is None:
        _err(errors, "data_quality.coverage required")
    elif float(dq["coverage"]) < min_coverage:
        _err(errors, f"data_quality.coverage {dq['coverage']} < {min_coverage}")
    if dq.get("max_gap_s") is None:
        _err(errors, "data_quality.max_gap_s required")
    elif float(dq["max_gap_s"]) > max_gap_s:
        _err(errors, f"data_quality.max_gap_s {dq['max_gap_s']} > {max_gap_s}")
    for k in ("valid", "coverage", "max_gap_s"):
        if k in mdq and mdq.get(k) != dq.get(k):
            _err(errors, f"metrics.data_quality.{k} != data_quality.{k}")
    s1 = (rec.get("metrics") or {}).get("s1") or {}
    if s1.get("coverage") is not None and dq.get("coverage") is not None:
        if abs(float(s1["coverage"]) - float(dq["coverage"])) > 1e-9:
            _err(errors, "metrics.s1.coverage != data_quality.coverage")
    if s1.get("max_sample_gap_ns") is not None and dq.get("max_gap_s") is not None:
        if abs(int(s1["max_sample_gap_ns"]) - int(float(dq["max_gap_s"]) * 1e9)) > 1:
            _err(errors, "metrics.s1.max_sample_gap_ns != data_quality.max_gap_s")
    if dq.get("valid") is True and (dq.get("coverage") is None or dq.get("max_gap_s") is None):
        _err(errors, "data_quality.valid=true requires measured coverage and max_gap_s")


def _check_traces(rec: dict[str, Any], errors: list[str]) -> None:
    traces = rec.get("traces") or {}
    for key in TRACE_KEYS:
        tr = traces.get(key)
        if not tr:
            _err(errors, f"traces.{key} required")
            continue
        if int(tr.get("sample_count", 0)) < 1:
            _err(errors, f"traces.{key}.sample_count must be >= 1")
        if tr.get("max_gap_ns") is None:
            _err(errors, f"traces.{key}.max_gap_ns required for motion/fault records")


def _check_containment_and_isolation(rec: dict[str, Any], errors: list[str]) -> None:
    safety = rec.get("safety") or {}
    cont = safety.get("containment") or {}
    for k in ("presence_evidence_ref", "independence_evidence_ref", "efficacy_evidence_ref"):
        if not cont.get(k):
            _err(errors, f"safety.containment.{k} required (R1 A/B/C evidence)")
    if cont.get("mechanisms_separated") is not True:
        _err(errors, "safety.containment.mechanisms_separated must be true")
    cn = (rec.get("environment") or {}).get("control_network") or {}
    for k in ("isolation_evidence_ref", "publisher_inventory_ref", "remote_owner"):
        if not cn.get(k):
            _err(errors, f"environment.control_network.{k} required (R5)")
    for k in ("hosted_teleop_disabled", "rerun_teleop_disabled", "shell_writer_disabled", "app_disabled"):
        if cn.get(k) is not True:
            _err(errors, f"environment.control_network.{k} must be true (R5)")
    if not (rec.get("environment") or {}).get("readiness_ref"):
        _err(errors, "environment.readiness_ref required (R5/C-G0 snapshot)")
    if not (rec.get("test") or {}).get("authorization_ref"):
        _err(errors, "test.authorization_ref required")


def _check_static(rec: dict[str, Any], errors: list[str]) -> None:
    mode = (rec.get("test") or {}).get("mode")
    safety = rec.get("safety") or {}
    sc = rec.get("software_checks") or {}
    if mode == "physical_static":
        mi = safety.get("motion_inhibition") or {}
        for k in ("method_ref", "manufacturer_guidance_ref", "lab_approval_ref", "risk_assessment_ref"):
            if not mi.get(k):
                _err(errors, f"physical_static requires safety.motion_inhibition.{k} (R4)")
    metrics = rec.get("metrics") or {}
    s1 = metrics.get("s1") or {}
    p1 = metrics.get("p1") or {}
    e1 = metrics.get("e1") or {}
    fabricated = {
        "metrics.s1.settle_time_ns": s1.get("settle_time_ns"),
        "metrics.p1.max_displacement_m": p1.get("max_displacement_m"),
        "metrics.p1.max_yaw_change_deg": p1.get("max_yaw_change_deg"),
        "metrics.e1.max_displacement_m": e1.get("max_displacement_m"),
        "metrics.e1.max_yaw_change_deg": e1.get("max_yaw_change_deg"),
    }
    for name, val in fabricated.items():
        if val is not None:
            _err(errors, f"static record must not fabricate motion metric {name}={val!r}")
    for k in ("state_transition_correct", "zero_command_emitted", "capability_released", "pass"):
        if sc.get(k) is not True:
            _err(errors, f"software_checks.{k} must be true for a valid static record")


def validate_record(rec: dict[str, Any], bundle_root: Path | None = None,
                    min_coverage: float = MIN_COVERAGE, max_gap_s: float = MAX_GAP_S,
                    schema_path: Path = SCHEMA_PATH) -> list[str]:
    errors: list[str] = []
    schema = json.loads(Path(schema_path).read_text())
    validator = jsonschema.Draft7Validator(schema)
    for e in sorted(validator.iter_errors(rec), key=lambda x: list(x.path)):
        loc = "/".join(str(p) for p in e.path) or "<root>"
        errors.append(f"schema: {loc}: {e.message}")
    kind = rec.get("record_kind")
    stage = (rec.get("test") or {}).get("stage")
    scenario = (rec.get("test") or {}).get("scenario", "")
    if kind in STAGE_BY_KIND and stage not in STAGE_BY_KIND[kind]:
        errors.append(f"record_kind {kind!r} does not match stage {stage!r}")
    if kind in SCENARIO_PREFIX:
        pref = SCENARIO_PREFIX[kind]
        if isinstance(pref, tuple):
            if not scenario.startswith(pref):
                errors.append(f"{kind} scenario {scenario!r} must start with L- or E-")
        elif not scenario.startswith(pref + "-"):
            errors.append(f"{kind} scenario {scenario!r} must start with {pref}-")
    if kind == "static":
        _check_static(rec, errors)
    elif kind in ("motion", "fault_injection"):
        _check_events(rec, errors)
        _check_data_quality(rec, errors, min_coverage, max_gap_s)
        _check_traces(rec, errors)
        _check_containment_and_isolation(rec, errors)
        c1 = (rec.get("metrics") or {}).get("c1") or {}
        if c1.get("pass") is True and int(c1.get("nonzero_after_terminal", 0)) > 0:
            errors.append("metrics.c1.pass=true but nonzero_after_terminal > 0")
        if rec.get("artifacts", {}).get("raw_logs") in ([], None):
            errors.append("artifacts.raw_logs must be non-empty")
    if kind in ("motion", "fault_injection"):
        _check_manifest(rec, bundle_root, errors)
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("record", type=Path)
    ap.add_argument("--bundle-root", type=Path, default=None)
    ap.add_argument("--min-coverage", type=float, default=MIN_COVERAGE)
    ap.add_argument("--max-gap-s", type=float, default=MAX_GAP_S)
    args = ap.parse_args()
    rec = json.loads(args.record.read_text())
    errors = validate_record(rec, args.bundle_root, args.min_coverage, args.max_gap_s)
    if errors:
        print(f"INVALID {args.record} ({len(errors)} errors)")
        for e in errors:
            print(" -", e)
        return 1
    print(f"VALID {args.record}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
