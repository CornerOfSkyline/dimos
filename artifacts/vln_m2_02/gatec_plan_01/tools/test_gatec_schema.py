"""Deterministic tests for the Gate C schema v0.3 (review 7283527159 R1-R5).

Keeps the previous 26-case intent and adds failure-path, event-absence,
containment-qualification, manifest-security and robustness cases.
Exit code 0 = every case behaved as expected.
"""

from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gatec_schema_validator import validate_record  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
BUNDLE = FIX / "bundle"
MOTION = json.loads((FIX / "valid_motion.json").read_text())
STATIC = json.loads((FIX / "valid_static.json").read_text())
FAILED_STATIC = json.loads((FIX / "failed_static.json").read_text())
NEVER_SETTLED = json.loads((FIX / "never_settled_motion.json").read_text())
C1_FAILED = json.loads((FIX / "c1_failed_motion.json").read_text())
FAULT = json.loads((FIX / "fault_no_zero.json").read_text())
QUAL = json.loads((FIX / "valid_qualification.json").read_text())

results: list[tuple[str, bool, list[str]]] = []


def case(name: str, rec, expect_ok: bool, bundle: Path | None = BUNDLE) -> None:
    if not isinstance(rec, dict):
        errors = validate_record(rec, bundle)
    else:
        errors = validate_record(rec, bundle)
    ok = (len(errors) == 0) == expect_ok
    results.append((name, ok, errors))
    print(f"{'PASS' if ok else 'FAIL'}  {name}: "
          f"{'accepted' if not errors else f'rejected ({len(errors)} errors)'}"
          + ("" if ok else f"  [expected {'accept' if expect_ok else 'reject'}]"))
    if not ok:
        for e in errors[:4]:
            print("      ", e)


def mut(base: dict, fn) -> dict:
    rec = copy.deepcopy(base)
    fn(rec)
    return rec


def tmp_bundle_copy(td: str) -> Path:
    dst = Path(td) / "bundle"
    shutil.copytree(BUNDLE, dst)
    return dst


# ===========================================================================
# Positive cases (valid evidence, including FAILED tests) — R1/R2/R3
# ===========================================================================
case("valid motion (PASS)", MOTION, True)
case("valid static (PASS, offline HIL)", STATIC, True)
case("failed static is a VALID record with outcome FAIL (R1)", FAILED_STATIC, True)
case("never-settled motion is a VALID record with S1 FAIL (R1)", NEVER_SETTLED, True)
case("C1-failed motion is a VALID record with no zero command (R1)", C1_FAILED, True)
case("fault injection without any zero command is VALID (R2)", FAULT, True)

fault_unavail = mut(FAULT, lambda r: r["events"].update({
    "mcp_server_receive": {"state": "telemetry_unavailable", "mono_ns": None, "utc": None,
                            "source": None, "uncertainty_ns": None, "kind": None,
                            "reason": "MCP server log lost with the process"}}))
case("fault injection with telemetry_unavailable events is VALID (R2)", fault_unavail, True)

case("containment qualification Q-01 is VALID (R3)", QUAL, True)

failed_qual = mut(QUAL, lambda r: (
    r.update({"test_outcome": "FAIL"}),
    r["qualification"].update({"result": "FAIL"}),
    r["metrics"]["c1"].update({"zero_latency_ns": None, "zero_latency_state": "not_observed",
                                "nonzero_after_terminal": 2, "outcome": "FAIL",
                                "reason": "qualification drill failed to stop the robot"}),
    r["events"].update({"first_tele_zero": {"state": "not_observed", "mono_ns": None, "utc": None,
                                             "source": None, "uncertainty_ns": None, "kind": None,
                                             "reason": "no zero command observed"}})))
case("failed containment qualification is a VALID record (R1/R3)", failed_qual, True)

physical_static = mut(STATIC, lambda r: r.update({
    "test": {**r["test"], "mode": "physical_static"},
    "safety": {"interventions": [], "motion_inhibition": {
        "method_ref": "mi-001", "manufacturer_guidance_ref": "unitree-manual",
        "lab_approval_ref": "lab-approval", "risk_assessment_ref": "ra-001"}},
}))
case("physical static accepted with approved motion-inhibition refs", physical_static, True)

fault_pass = mut(MOTION, lambda r: (
    r.update({"record_kind": "fault_injection", "episode_id": "A-06-pass", "test_outcome": "PASS"}),
    r["test"].update({"stage": "C-G3", "scenario": "A-06", "stop_mode": "manual_hardware_estop"}),
    r.update({"fault_injection": {"fault_type": "repeat_halt", "injector_operator": "op2",
                                   "injection_mono_ns": 1_500_000, "expected_response": "idempotent stop",
                                   "observed_response": "idempotent stop", "containment_effective": True}})))
case("fault injection with observed stop and PASS outcome accepted", fault_pass, True)

# ===========================================================================
# Static negative cases
# ===========================================================================
case("physical static rejected without motion-inhibition approval",
     mut(physical_static, lambda r: r["safety"].pop("motion_inhibition")), False)
case("static rejected when it fabricates a settle metric",
     mut(STATIC, lambda r: r.update({"metrics": {"c1": {"zero_latency_ns": None, "zero_latency_state": "not_observed",
                                                        "nonzero_after_terminal": 0, "outcome": "INCONCLUSIVE", "reason": "n/a"},
                                                  "s1": {"settle_time_ns": 1, "settle_state": "observed", "outcome": "PASS", "reason": None},
                                                  "p1": {"max_displacement_m": 0.0, "max_yaw_change_deg": 0.0, "outcome": "PASS", "reason": None},
                                                  "e1": {"max_displacement_m": 0.0, "max_yaw_change_deg": 0.0,
                                                          "max_linear_velocity_m_s": 0.0, "max_angular_velocity_rad_s": 0.0,
                                                          "outcome": "PASS", "reason": None},
                                                  "data_quality": {"valid": True, "coverage": 1.0, "max_gap_s": 0.0}}})), False)
case("static PASS rejected when a software check is false",
     mut(FAILED_STATIC, lambda r: r.update({"test_outcome": "PASS"})), False)
case("failed static rejected without a reason",
     mut(FAILED_STATIC, lambda r: r["software_checks"].update({"reason": None})), False)

# ===========================================================================
# Motion evidence / outcome negative cases
# ===========================================================================
case("motion rejected without stage authorization",
     mut(MOTION, lambda r: r["test"].update({"authorization_ref": None})), False)
case("motion rejected without operators", mut(MOTION, lambda r: r.pop("operators")), False)
case("motion rejected without odom trace", mut(MOTION, lambda r: r["traces"].pop("odom")), False)
case("motion rejected with null settle but PASS outcome",
     mut(MOTION, lambda r: r["metrics"]["s1"].update({"settle_time_ns": None,
                                                       "settle_state": "not_observed"})), False)
case("motion rejected with insufficient coverage",
     mut(MOTION, lambda r: (r["data_quality"].update({"coverage": 0.80}),
                            r["metrics"]["data_quality"].update({"coverage": 0.80}),
                            r["metrics"]["s1"].update({"coverage": 0.80}))), False)
case("motion rejected with excessive sampling gap",
     mut(MOTION, lambda r: (r["data_quality"].update({"max_gap_s": 0.5}),
                            r["metrics"]["data_quality"].update({"max_gap_s": 0.5}),
                            r["metrics"]["s1"].update({"max_sample_gap_ns": 500_000_000}))), False)
case("motion rejected without containment independence evidence",
     mut(MOTION, lambda r: r["safety"]["containment"].update({"independence_evidence_ref": ""})), False)
case("motion rejected without control-network isolation evidence",
     mut(MOTION, lambda r: r["environment"].pop("control_network")), False)
case("motion rejected when hosted teleop is not disabled",
     mut(MOTION, lambda r: r["environment"]["control_network"].update({"hosted_teleop_disabled": False})), False)
case("motion rejected with empty raw logs",
     mut(MOTION, lambda r: r["artifacts"].update({"raw_logs": []})), False)
case("motion rejected with empty manifest reference",
     mut(MOTION, lambda r: r["artifacts"].update({"sha256_manifest": ""})), False)
case("motion rejected when test_outcome PASS has null coverage",
     mut(MOTION, lambda r: (r["data_quality"].update({"coverage": None}),
                            r["metrics"]["data_quality"].update({"coverage": None}),
                            r["metrics"]["s1"].update({"coverage": None}))), False)
case("motion rejected when C1 PASS contradicts nonzero_after_terminal",
     mut(MOTION, lambda r: r["metrics"]["c1"].update({"nonzero_after_terminal": 2})), False)
case("motion rejected when zero_latency_ns is not the monotonic difference",
     mut(MOTION, lambda r: r["metrics"]["c1"].update({"zero_latency_ns": 999})), False)
case("motion rejected when zero precedes the termination decision",
     mut(MOTION, lambda r: (r["events"]["first_tele_zero"].update({"mono_ns": 1_900_000}),
                            r["metrics"]["c1"].update({"zero_latency_ns": -100_000}))), False)
case("motion rejected when first_tele_zero event is missing entirely (R2)",
     mut(MOTION, lambda r: r["events"].pop("first_tele_zero")), False)
case("motion rejected when first_tele_zero is not_observed but C1 PASS (R2)",
     mut(MOTION, lambda r: r["events"].update({
         "first_tele_zero": {"state": "not_observed", "mono_ns": None, "utc": None, "source": None,
                              "uncertainty_ns": None, "kind": None, "reason": "not seen"}})), False)
case("motion rejected when data_quality is invalid but outcome PASS",
     mut(MOTION, lambda r: (r["data_quality"].update({"valid": False}),
                            r["metrics"]["data_quality"].update({"valid": False}))), False)
case("motion rejected when FAIL outcome has no reason",
     mut(NEVER_SETTLED, lambda r: r["metrics"]["s1"].update({"reason": None})), False)
case("motion rejected when record_integrity=false but test_outcome=PASS",
     mut(MOTION, lambda r: r.update({"record_integrity": {"valid": False, "issues": ["missing"]}})), False)
case("motion rejected when test_outcome PASS while a metric is FAIL",
     mut(NEVER_SETTLED, lambda r: r.update({"test_outcome": "PASS"})), False)
case("motion rejected when test_outcome FAIL while all metrics PASS",
     mut(MOTION, lambda r: r.update({"test_outcome": "FAIL"})), False)

# ===========================================================================
# Fault/qualification negatives
# ===========================================================================
case("fault rejected without injector operator",
     mut(FAULT, lambda r: r["fault_injection"].update({"injector_operator": ""})), False)
case("qualification rejected when result disagrees with test_outcome",
     mut(QUAL, lambda r: r["qualification"].update({"result": "FAIL"})), False)
case("qualification rejected without efficacy evidence ref",
     mut(QUAL, lambda r: r["qualification"].update({"efficacy_evidence_ref": ""})), False)

# ===========================================================================
# Manifest security / integrity — R4
# ===========================================================================
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle_copy(td)
    (tmp / "odom.jsonl").write_text("tampered\n")
    case("manifest rejects SHA256 mismatch", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle_copy(td)
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("0" * 64 + "  odom.jsonl\n")
    case("manifest rejects duplicate entries", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle_copy(td)
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("0" * 64 + "  ../evil.jsonl\n")
    case("manifest rejects path traversal entries", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle_copy(td)
    (tmp / "odom.jsonl").unlink()
    case("manifest rejects a missing declared file", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle_copy(td)
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("ZZZ  odom2.jsonl\n")
    case("manifest rejects malformed digest format", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle_copy(td)
    (tmp / "extra.jsonl").write_text("extra\n")
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("0" * 64 + "  extra.jsonl\n")
    case("manifest rejects an extra entry with a bad hash", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    bundle = tmp_bundle_copy(td)
    entries = (bundle / "MANIFEST.sha256").read_text()
    (tmp / "outside_manifest").write_text(entries)
    case("sha256_manifest traversal is rejected",
         mut(MOTION, lambda r: r["artifacts"].update({"sha256_manifest": "../outside_manifest"})),
         False, bundle)
case("absolute sha256_manifest path is rejected",
     mut(MOTION, lambda r: r["artifacts"].update({"sha256_manifest": "/tmp/MANIFEST.sha256"})),
     False, BUNDLE)
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    bundle = tmp_bundle_copy(td)
    outside = tmp / "outside_odom.jsonl"
    (bundle / "odom.jsonl").replace(outside)
    (bundle / "odom.jsonl").symlink_to(outside)
    case("symlink escape for a declared trace is rejected", MOTION, False, bundle)
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    bundle = tmp_bundle_copy(td)
    outside = tmp / "outside.jsonl"
    outside.write_text("outside\n")
    (bundle / "link.jsonl").symlink_to(outside)
    import hashlib
    h = hashlib.sha256(outside.read_bytes()).hexdigest()
    with (bundle / "MANIFEST.sha256").open("a") as f:
        f.write(f"{h}  link.jsonl\n")
    case("manifest entry that is a symlink is rejected", MOTION, False, bundle)

# ===========================================================================
# Robustness: malformed input must not crash the validator — R4
# ===========================================================================
case("malformed event object returns errors (no crash)",
     mut(MOTION, lambda r: r["events"].update({"first_tele_zero": "not-an-object"})), False)
case("malformed test object returns errors (no crash)",
     mut(MOTION, lambda r: r.update({"test": "not-an-object"})), False)
case("malformed metrics.c1 returns errors (no crash)",
     mut(MOTION, lambda r: r["metrics"].update({"c1": "not-an-object"})), False)
case("non-object record returns errors (no crash)", ["not-a-record"], False)  # type: ignore[arg-type]

print()
failed = [name for name, ok, _ in results if not ok]
print(f"RESULT: {len(results) - len(failed)}/{len(results)} cases behaved as expected")
if failed:
    print("FAILED CASES:", failed)
raise SystemExit(0 if not failed else 1)
