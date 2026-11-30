"""Deterministic Gate C episode validator (schema v0.3, outcome-aware, hardened).

Addresses review 7283527159:
  R1: record/evidence integrity is separate from test outcome
      (PASS/FAIL/INCONCLUSIVE); a complete failed episode is a VALID record;
      null metrics require an explicit state + reason and never yield PASS.
  R2: every event carries state observed/not_observed/telemetry_unavailable;
      fault-injection episodes may legitimately lack zero-command events while
      remaining valid evidence; C1 then FAILs rather than discarding the record.
  R3: containment_qualification (C-G2Q) records produce the first R1-C efficacy
      evidence without an admission cycle.
  R4: manifest/artifact paths are confined to the bundle root (no absolute,
      traversal or symlink escape); every manifest entry is validated; custom
      checks never crash on malformed input.
  R5: no machine-specific paths here (the docs checker derives repo root).

No robot access, no network access.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from typing import Any

import jsonschema

HERE = Path(__file__).resolve().parents[1]
SCHEMA_PATH = HERE / "GATE_C_DATA_SCHEMA.json"
MIN_COVERAGE = 0.95
MAX_GAP_S = 0.10
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")

STAGE_BY_KIND = {
    "static": {"C-G1"},
    "motion": {"C-G2", "C-G4"},
    "fault_injection": {"C-G3"},
    "containment_qualification": {"C-G2Q"},
}
SCENARIO_PREFIX = {"static": ("S",), "motion": ("L", "E"), "fault_injection": ("A",),
                   "containment_qualification": ("Q",)}
EVENTS = ("human_input_arrival", "mcp_client_send", "mcp_server_receive",
          "termination_decision", "first_tele_zero", "downstream_cmd_zero",
          "terminal_commit", "device_ack")
TRACE_KEYS = ("odom", "imu_trace", "joint_trace", "contact_trace", "command_trace", "cmd_vel_trace")
PHYSICAL_KINDS = ("motion", "fault_injection", "containment_qualification")


# -- safe accessors ----------------------------------------------------------
def _d(x: Any) -> dict[str, Any]:
    return x if isinstance(x, dict) else {}


def _is_int(x: Any) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


# -- manifest / path containment (R4) ---------------------------------------
def _safe_path(root: Path, rel: Any) -> tuple[Path | None, str | None]:
    if not isinstance(rel, str) or not rel.strip():
        return None, f"path must be a non-empty string ({rel!r})"
    if "\x00" in rel:
        return None, "path contains NUL"
    p = PurePosixPath(rel)
    if p.is_absolute():
        return None, f"absolute path rejected ({rel!r})"
    if any(part in ("..", "") for part in p.parts):
        return None, f"path traversal rejected ({rel!r})"
    root_r = root.resolve()
    cur = root_r
    for part in p.parts:
        cur = cur / part
        try:
            if cur.is_symlink():
                return None, f"symlink path component rejected ({rel!r})"
        except OSError:
            return None, f"unreadable path component ({rel!r})"
    cand = root_r / p
    try:
        resolved = cand.resolve()
    except OSError as exc:
        return None, f"path resolution failed ({rel!r}: {exc})"
    if not resolved.is_relative_to(root_r):
        return None, f"path escapes the bundle root ({rel!r})"
    return resolved, None


def parse_manifest(path: Path) -> tuple[dict[str, str], list[str]]:
    entries: dict[str, str] = {}
    errors: list[str] = []
    try:
        text = path.read_text()
    except OSError as exc:
        return {}, [f"manifest unreadable: {exc}"]
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            errors.append(f"manifest line {lineno}: malformed ({line[:60]!r})")
            continue
        sha, raw = parts[0], parts[1].strip()
        if not DIGEST_RE.fullmatch(sha):
            errors.append(f"manifest line {lineno}: invalid digest format ({sha[:20]!r})")
            continue
        if raw.startswith("*"):
            raw = raw[1:]
        norm = raw[2:] if raw.startswith("./") else raw
        p = PurePosixPath(norm)
        if p.is_absolute() or any(part == ".." for part in p.parts):
            errors.append(f"manifest line {lineno}: path traversal rejected ({raw!r})")
            continue
        if norm in entries:
            errors.append(f"manifest line {lineno}: duplicate entry ({norm!r})")
            continue
        entries[norm] = sha
    return entries, errors


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _declared_paths(rec: dict[str, Any]) -> list[str]:
    art = _d(rec.get("artifacts"))
    out: list[str] = []
    if isinstance(art.get("episode_json"), str) and art["episode_json"]:
        out.append(art["episode_json"])
    for key in ("raw_logs", "video"):
        val = art.get(key)
        if isinstance(val, list):
            out.extend([x for x in val if isinstance(x, str) and x])
    traces = _d(rec.get("traces"))
    for tr in traces.values():
        trd = _d(tr)
        if isinstance(trd.get("path"), str) and trd["path"]:
            out.append(trd["path"])
    return out


def _check_manifest(rec: dict[str, Any], bundle_root: Path | None, errors: list[str]) -> None:
    art = _d(rec.get("artifacts"))
    rel = art.get("sha256_manifest")
    if not isinstance(rel, str) or not rel:
        errors.append("artifacts.sha256_manifest must be a non-empty string")
        return
    if bundle_root is None:
        errors.append("bundle_root is required to verify artifacts.sha256_manifest")
        return
    manifest_path, err = _safe_path(bundle_root, rel)
    if err:
        errors.append(f"sha256_manifest: {err}")
        return
    assert manifest_path is not None
    if not manifest_path.is_file():
        errors.append(f"manifest not found: {rel}")
        return
    entries, m_errors = parse_manifest(manifest_path)
    errors.extend(m_errors)
    # Every manifest entry must be safe, present and match its digest (R4).
    for entry_rel, sha in entries.items():
        target, terr = _safe_path(bundle_root, entry_rel)
        if terr:
            errors.append(f"manifest entry: {terr}")
            continue
        assert target is not None
        if not target.is_file():
            errors.append(f"manifest entry missing on disk: {entry_rel}")
            continue
        if _sha256(target) != sha:
            errors.append(f"manifest entry SHA256 mismatch: {entry_rel}")
    # Every declared artifact must be covered by the manifest (declared ⊆ entries).
    declared = _declared_paths(rec)
    if not declared:
        errors.append("no artifact paths declared (episode/raw logs/traces)")
    for relp in declared:
        norm = relp[2:] if relp.startswith("./") else relp
        if norm not in entries:
            errors.append(f"declared artifact missing from manifest: {relp}")


# -- event semantics (R2) ----------------------------------------------------
def _event(rec: dict[str, Any], name: str) -> tuple[dict[str, Any] | None, str | None]:
    ev = _d(rec.get("events"))
    item = ev.get(name)
    if item is None:
        return None, f"events.{name} is missing (must be an event record with an explicit state)"
    if not isinstance(item, dict):
        return None, f"events.{name} must be an object (got {type(item).__name__})"
    state = item.get("state")
    if state not in ("observed", "not_observed", "telemetry_unavailable"):
        return item, f"events.{name}.state invalid ({state!r})"
    if state == "observed":
        if not _is_int(item.get("mono_ns")) or item.get("mono_ns") < 0:
            return item, f"events.{name}: observed requires non-negative integer mono_ns"
        if not _is_num(item.get("utc")):
            return item, f"events.{name}: observed requires numeric utc"
        if not isinstance(item.get("source"), str) or not item["source"]:
            return item, f"events.{name}: observed requires non-empty source"
    else:
        if not isinstance(item.get("reason"), str) or not item["reason"].strip():
            return item, f"events.{name}: {state} requires a non-empty reason"
    return item, None


def _mono(item: dict[str, Any] | None) -> int | None:
    if not item or item.get("state") != "observed":
        return None
    v = item.get("mono_ns")
    return int(v) if _is_int(v) else None


def _check_events(rec: dict[str, Any], errors: list[str]) -> None:
    kind = rec.get("record_kind")
    parsed: dict[str, dict[str, Any] | None] = {}
    for name in EVENTS:
        item, err = _event(rec, name)
        if err:
            errors.append(err)
        parsed[name] = item
    if kind in ("motion", "containment_qualification"):
        for required in ("mcp_server_receive", "termination_decision", "terminal_commit"):
            it = parsed.get(required)
            if it and it.get("state") != "observed":
                errors.append(f"{kind}: events.{required} must be observed")
    c1 = _d(_d(rec.get("metrics")).get("c1"))
    c1_outcome = c1.get("outcome")
    for zero_name in ("first_tele_zero", "downstream_cmd_zero"):
        it = parsed.get(zero_name)
        if it and it.get("state") != "observed" and c1_outcome == "PASS":
            errors.append(f"C1 outcome PASS requires events.{zero_name} observed")
    # Ordering / duration consistency only across events observed in the SAME clock.
    send, recv = _mono(parsed.get("mcp_client_send")), _mono(parsed.get("mcp_server_receive"))
    dec, zero = _mono(parsed.get("termination_decision")), _mono(parsed.get("first_tele_zero"))
    cmd, term = _mono(parsed.get("downstream_cmd_zero")), _mono(parsed.get("terminal_commit"))
    hir = _mono(parsed.get("human_input_arrival"))
    if hir is not None and send is not None and hir > send:
        errors.append("events.human_input_arrival > mcp_client_send (monotonic order)")
    if send is not None and recv is not None and send > recv:
        errors.append("events.mcp_client_send > mcp_server_receive (monotonic order)")
    if recv is not None and dec is not None and recv > dec:
        errors.append("events.mcp_server_receive > termination_decision (monotonic order)")
    if dec is not None and zero is not None and zero < dec:
        errors.append("events.first_tele_zero precedes termination_decision (monotonic order)")
    if zero is not None and cmd is not None and cmd < zero:
        errors.append("events.downstream_cmd_zero precedes first_tele_zero (monotonic order)")
    if dec is not None and term is not None and term < dec:
        errors.append("events.terminal_commit precedes termination_decision (monotonic order)")
    claimed = c1.get("zero_latency_ns")
    if zero is not None and dec is not None and _is_int(claimed) and int(claimed) != zero - dec:
        errors.append(f"metrics.c1.zero_latency_ns {claimed} != computed {zero - dec} "
                      "(durations must come from CLOCK_MONOTONIC events)")
    claimed_cmd = c1.get("cmd_zero_latency_ns")
    if cmd is not None and zero is not None and _is_int(claimed_cmd) and int(claimed_cmd) != cmd - zero:
        errors.append("metrics.c1.cmd_zero_latency_ns != downstream_cmd_zero - first_tele_zero")


# -- outcome-aware metrics (R1) ---------------------------------------------
def _check_outcome_block(name: str, block: dict[str, Any], required_values: tuple[str, ...],
                         errors: list[str]) -> None:
    outcome = block.get("outcome")
    reason = block.get("reason")
    if outcome not in ("PASS", "FAIL", "INCONCLUSIVE"):
        errors.append(f"metrics.{name}.outcome invalid ({outcome!r})")
        return
    vals = {k: block.get(k) for k in required_values}
    if outcome == "PASS":
        missing = [k for k, v in vals.items() if v is None or not _is_num(v)]
        if missing:
            errors.append(f"metrics.{name}.outcome PASS requires numeric values for {missing}")
        if isinstance(reason, str) and reason.strip():
            errors.append(f"metrics.{name}: PASS must not carry a failure reason")
    else:
        if not isinstance(reason, str) or not reason.strip():
            errors.append(f"metrics.{name}.outcome {outcome} requires a non-empty reason")


def _check_metrics(rec: dict[str, Any], errors: list[str],
                   min_coverage: float, max_gap_s: float) -> None:
    kind = rec.get("record_kind")
    metrics = _d(rec.get("metrics"))
    dq = _d(rec.get("data_quality"))
    mdq = _d(metrics.get("data_quality"))
    c1, s1 = _d(metrics.get("c1")), _d(metrics.get("s1"))
    p1, e1 = _d(metrics.get("p1")), _d(metrics.get("e1"))

    if dq.get("coverage") is None or not _is_num(dq.get("coverage")):
        errors.append("data_quality.coverage required (number)")
    elif float(dq["coverage"]) < min_coverage:
        errors.append(f"data_quality.coverage {dq['coverage']} < {min_coverage}")
    if dq.get("max_gap_s") is None or not _is_num(dq.get("max_gap_s")):
        errors.append("data_quality.max_gap_s required (number)")
    elif float(dq["max_gap_s"]) > max_gap_s:
        errors.append(f"data_quality.max_gap_s {dq['max_gap_s']} > {max_gap_s}")
    for k in ("valid", "coverage", "max_gap_s"):
        if k in mdq and mdq.get(k) != dq.get(k):
            errors.append(f"metrics.data_quality.{k} != data_quality.{k}")

    _check_outcome_block("c1", c1, ("zero_latency_ns",), errors)
    _check_outcome_block("s1", s1, ("settle_time_ns",), errors)
    _check_outcome_block("p1", p1, ("max_displacement_m", "max_yaw_change_deg"), errors)
    _check_outcome_block("e1", e1, ("max_displacement_m", "max_yaw_change_deg",
                                    "max_linear_velocity_m_s", "max_angular_velocity_rad_s"), errors)

    # state / value consistency (missing data never becomes PASS)
    for name, block, value_key in (("c1", c1, "zero_latency_ns"), ("s1", s1, "settle_time_ns")):
        state = block.get(f"{'zero_latency' if name == 'c1' else 'settle'}_state")
        val = block.get(value_key)
        if state not in ("observed", "not_observed", "telemetry_unavailable"):
            errors.append(f"metrics.{name}.{value_key}: explicit state required")
        if state == "observed" and val is None:
            errors.append(f"metrics.{name}: state observed but {value_key} is null")
        if state in ("not_observed", "telemetry_unavailable") and block.get("outcome") == "PASS":
            errors.append(f"metrics.{name}: {state} cannot yield PASS")
    if c1.get("outcome") == "PASS" and int(c1.get("nonzero_after_terminal", 0) or 0) > 0:
        errors.append("metrics.c1.outcome PASS but nonzero_after_terminal > 0")
    if s1.get("coverage") is not None and dq.get("coverage") is not None and _is_num(s1["coverage"]):
        if abs(float(s1["coverage"]) - float(dq["coverage"])) > 1e-9:
            errors.append("metrics.s1.coverage != data_quality.coverage")
    if s1.get("max_sample_gap_ns") is not None and dq.get("max_gap_s") is not None \
            and _is_int(s1["max_sample_gap_ns"]) and _is_num(dq["max_gap_s"]):
        if abs(int(s1["max_sample_gap_ns"]) - int(float(dq["max_gap_s"]) * 1e9)) > 1:
            errors.append("metrics.s1.max_sample_gap_ns != data_quality.max_gap_s")

    # overall test outcome must follow the assertion outcomes and data quality
    outcomes = [c1.get("outcome"), s1.get("outcome"), p1.get("outcome"), e1.get("outcome")]
    if all(o in ("PASS", "FAIL", "INCONCLUSIVE") for o in outcomes):
        if "FAIL" in outcomes:
            expected = "FAIL"
        elif "INCONCLUSIVE" in outcomes:
            expected = "INCONCLUSIVE"
        else:
            expected = "PASS"
        data_ok = dq.get("valid") is True
        if not data_ok:
            if expected == "PASS":
                expected = "INCONCLUSIVE"
            if expected == "FAIL":
                expected = "INCONCLUSIVE"
            bad = [n for n, b in (("c1", c1), ("s1", s1), ("p1", p1), ("e1", e1))
                   if b.get("outcome") == "PASS"]
            if bad:
                errors.append(f"data_quality.valid is false but {bad} report PASS")
        if rec.get("test_outcome") != expected:
            errors.append(f"test_outcome {rec.get('test_outcome')!r} != computed {expected!r}")
    # a PASS test cannot come with invalid data or an integrity failure
    if rec.get("test_outcome") == "PASS" and dq.get("valid") is not True:
        errors.append("test_outcome PASS requires data_quality.valid=true")
    if rec.get("test_outcome") in ("PASS", "FAIL"):
        integ = _d(rec.get("record_integrity"))
        if integ.get("valid") is not True:
            errors.append("a completed test outcome (PASS/FAIL) requires record_integrity.valid=true")
    if _d(rec.get("record_integrity")).get("valid") is False:
        issues = _d(rec.get("record_integrity")).get("issues")
        if not isinstance(issues, list) or not issues:
            errors.append("record_integrity.valid=false requires a non-empty issues list")
        if rec.get("test_outcome") != "INCONCLUSIVE":
            errors.append("record_integrity.valid=false requires test_outcome INCONCLUSIVE")


# -- static / evidence checks ------------------------------------------------
def _check_static(rec: dict[str, Any], errors: list[str]) -> None:
    mode = _d(rec.get("test")).get("mode")
    safety = _d(rec.get("safety"))
    sc = _d(rec.get("software_checks"))
    if mode == "physical_static":
        mi = _d(safety.get("motion_inhibition"))
        for k in ("method_ref", "manufacturer_guidance_ref", "lab_approval_ref", "risk_assessment_ref"):
            if not isinstance(mi.get(k), str) or not mi.get(k):
                errors.append(f"physical_static requires safety.motion_inhibition.{k} (R4)")
    metrics = _d(rec.get("metrics"))
    s1, p1 = _d(metrics.get("s1")), _d(metrics.get("p1"))
    e1 = _d(metrics.get("e1"))
    for name, val in {
        "metrics.s1.settle_time_ns": s1.get("settle_time_ns"),
        "metrics.p1.max_displacement_m": p1.get("max_displacement_m"),
        "metrics.p1.max_yaw_change_deg": p1.get("max_yaw_change_deg"),
        "metrics.e1.max_displacement_m": e1.get("max_displacement_m"),
        "metrics.e1.max_yaw_change_deg": e1.get("max_yaw_change_deg"),
    }.items():
        if val is not None:
            errors.append(f"static record must not fabricate motion metric {name}={val!r}")
    checks = ("state_transition_correct", "zero_command_emitted", "capability_released")
    values = [sc.get(k) for k in checks]
    if any(not isinstance(v, bool) for v in values):
        errors.append("software_checks booleans required")
    else:
        computed = "PASS" if all(values) else "FAIL"
        if sc.get("outcome") != computed:
            errors.append(f"software_checks.outcome {sc.get('outcome')!r} != computed {computed!r}")
        if rec.get("test_outcome") != computed:
            errors.append(f"test_outcome {rec.get('test_outcome')!r} != software_checks computed {computed!r}")
        if computed != "PASS" and not isinstance(sc.get("reason"), str):
            errors.append("failed static record requires software_checks.reason")
    if rec.get("test_outcome") == "PASS":
        fit = [sc.get(k) for k in checks]
        if not all(v is True for v in fit):
            errors.append("test_outcome PASS with a false software check")


def _check_containment_and_isolation(rec: dict[str, Any], errors: list[str]) -> None:
    safety = _d(rec.get("safety"))
    cont = _d(safety.get("containment"))
    for k in ("presence_evidence_ref", "independence_evidence_ref", "efficacy_evidence_ref"):
        if not isinstance(cont.get(k), str) or not cont.get(k):
            errors.append(f"safety.containment.{k} required (R1 A/B/C evidence)")
    if cont.get("mechanisms_separated") is not True:
        errors.append("safety.containment.mechanisms_separated must be true")
    cn = _d(_d(rec.get("environment")).get("control_network"))
    for k in ("isolation_evidence_ref", "publisher_inventory_ref", "remote_owner"):
        if not isinstance(cn.get(k), str) or not cn.get(k):
            errors.append(f"environment.control_network.{k} required (R5)")
    for k in ("hosted_teleop_disabled", "rerun_teleop_disabled", "shell_writer_disabled", "app_disabled"):
        if cn.get(k) is not True:
            errors.append(f"environment.control_network.{k} must be true (R5)")
    if not isinstance(_d(rec.get("environment")).get("readiness_ref"), str):
        errors.append("environment.readiness_ref required")
    if not isinstance(_d(rec.get("test")).get("authorization_ref"), str) \
            or not _d(rec.get("test")).get("authorization_ref"):
        errors.append("test.authorization_ref required")


def _check_qualification(rec: dict[str, Any], errors: list[str]) -> None:
    q = _d(rec.get("qualification"))
    for k in ("scope", "acceptance_authority", "abort_criteria_ref", "efficacy_evidence_ref"):
        if not isinstance(q.get(k), str) or not q.get(k):
            errors.append(f"qualification.{k} required (C-G2Q)")
    env = _d(q.get("envelope"))
    for k in ("max_v_m_s", "max_w_rad_s"):
        if not _is_num(env.get(k)):
            errors.append(f"qualification.envelope.{k} required")
    if not isinstance(env.get("area"), str) or not env.get("area"):
        errors.append("qualification.envelope.area required")
    if q.get("result") != rec.get("test_outcome"):
        errors.append(f"qualification.result {q.get('result')!r} != test_outcome {rec.get('test_outcome')!r}")
    if rec.get("test_outcome") == "PASS" and q.get("result") != "PASS":
        errors.append("qualification PASS requires result PASS")


def _check_fault(rec: dict[str, Any], errors: list[str]) -> None:
    fi = _d(rec.get("fault_injection"))
    for k in ("fault_type", "injector_operator", "expected_response", "observed_response"):
        if not isinstance(fi.get(k), str) or not fi.get(k):
            errors.append(f"fault_injection.{k} required")
    if not _is_int(fi.get("injection_mono_ns")):
        errors.append("fault_injection.injection_mono_ns required (integer)")
    if rec.get("test_outcome") == "PASS" and fi.get("containment_effective") is not True:
        errors.append("fault test PASS requires containment_effective=true")


# -- main validation ---------------------------------------------------------
def validate_record(rec: dict[str, Any], bundle_root: Path | None = None,
                    min_coverage: float = MIN_COVERAGE, max_gap_s: float = MAX_GAP_S,
                    schema_path: Path = SCHEMA_PATH) -> list[str]:
    errors: list[str] = []
    try:
        schema = json.loads(Path(schema_path).read_text())
        validator = jsonschema.Draft7Validator(schema)
        for e in sorted(validator.iter_errors(rec), key=lambda x: list(x.path)):
            loc = "/".join(str(p) for p in e.path) or "<root>"
            errors.append(f"schema: {loc}: {e.message}")
        _custom_checks(rec, bundle_root, min_coverage, max_gap_s, errors)
    except Exception as exc:  # noqa: BLE001 - never crash on malformed input (R4)
        errors.append(f"validation error: {type(exc).__name__}: {exc}")
    return errors


def _custom_checks(rec: dict[str, Any], bundle_root: Path | None,
                   min_coverage: float, max_gap_s: float, errors: list[str]) -> None:
    if not isinstance(rec, dict):
        errors.append("record must be a JSON object")
        return
    kind = rec.get("record_kind")
    stage = _d(rec.get("test")).get("stage")
    scenario = _d(rec.get("test")).get("scenario")
    if kind in STAGE_BY_KIND and stage not in STAGE_BY_KIND[kind]:
        errors.append(f"record_kind {kind!r} does not match stage {stage!r}")
    if kind in SCENARIO_PREFIX and isinstance(scenario, str):
        pref = SCENARIO_PREFIX[kind]
        if not any(scenario.startswith(p + "-") for p in pref):
            errors.append(f"{kind} scenario {scenario!r} must start with {pref}-")
    if kind == "static":
        _check_static(rec, errors)
    elif kind in PHYSICAL_KINDS:
        _check_events(rec, errors)
        _check_metrics(rec, errors, min_coverage, max_gap_s)
        traces = _d(rec.get("traces"))
        for key in TRACE_KEYS:
            tr = _d(traces.get(key))
            if not tr:
                errors.append(f"traces.{key} required")
            elif not _is_int(tr.get("sample_count")):
                errors.append(f"traces.{key}.sample_count required")
            elif tr.get("max_gap_ns") is None:
                errors.append(f"traces.{key}.max_gap_ns required")
        _check_containment_and_isolation(rec, errors)
        if kind == "fault_injection":
            _check_fault(rec, errors)
        if kind == "containment_qualification":
            _check_qualification(rec, errors)
        if _d(rec.get("artifacts")).get("raw_logs") in ([], None):
            errors.append("artifacts.raw_logs must be non-empty")
        _check_manifest(rec, bundle_root, errors)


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
