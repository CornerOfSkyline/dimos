"""Deterministic tests for Gate C schema v0.4 (review 7284231784 C1-C4).

Keeps the previous case intents and adds qualification-gating, evidence-binding,
outcome/quality, manifest-security and robustness cases. Exit 0 = all expected.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sys

sys.dont_write_bytecode = True
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gatec_schema_validator import validate_record  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
BUNDLE = FIX / "bundle"
MOTION = json.loads((FIX / "valid_motion.json").read_text())
STATIC = json.loads((FIX / "valid_static.json").read_text())
FAILED_STATIC = json.loads((FIX / "failed_static.json").read_text())
NEVER = json.loads((FIX / "never_settled_motion.json").read_text())
C1F = json.loads((FIX / "c1_failed_motion.json").read_text())
FAULT = json.loads((FIX / "fault_no_zero.json").read_text())
QUAL = json.loads((FIX / "valid_qualification.json").read_text())
QUAL_FAIL = json.loads((FIX / "failed_qualification.json").read_text())

results: list[tuple[str, bool]] = []


def case(name: str, rec, expect_ok: bool, bundle: Path | None = BUNDLE) -> None:
    errors = validate_record(rec, bundle)
    ok = (len(errors) == 0) == expect_ok
    results.append((name, ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}: "
          f"{'accepted' if not errors else f'rejected ({len(errors)})'}"
          + ("" if ok else f"  [expected {'accept' if expect_ok else 'reject'}]"))
    if not ok:
        for e in errors[:3]:
            print("      ", e)


def mut(base: dict, fn) -> dict:
    rec = copy.deepcopy(base)
    fn(rec)
    return rec


def tmp_bundle(td: str) -> Path:
    dst = Path(td) / "bundle"
    shutil.copytree(BUNDLE, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return dst


def local(ref: str) -> dict:
    return {"kind": "local", "ref": ref, "sha256": None}


# ===========================================================================
# Positive cases (valid evidence, including failed/low-quality records)
# ===========================================================================
case("valid motion (PASS)", MOTION, True)
case("valid static (offline HIL)", STATIC, True)
case("failed static is a VALID FAIL record (C3)", FAILED_STATIC, True)
case("never-settled motion is a VALID FAIL record (C3)", NEVER, True)
case("C1-failed motion is a VALID FAIL record (C3)", C1F, True)
case("fault without zero command is a VALID FAIL record (C3)", FAULT, True)
case("valid qualification Q-01 (hardware containment)", QUAL, True)
case("failed qualification is a VALID FAIL record", QUAL_FAIL, True)

fault_unavail = mut(FAULT, lambda r: r["events"].update({
    "mcp_server_receive": {"state": "telemetry_unavailable", "mono_ns": None, "utc": None,
                            "source": None, "uncertainty_ns": None, "kind": None,
                            "reason": "MCP log lost with the process"}}))
case("fault with telemetry_unavailable events is VALID", fault_unavail, True)

fault_unknown = mut(FAULT, lambda r: r["fault_injection"].update({
    "containment_effective": "unknown",
    "containment_effect_reason": "robot-side behaviour not observable in this run"}))
case("fault containment unknown with reason is VALID", fault_unknown, True)

fault_false = mut(FAULT, lambda r: r["fault_injection"].update({"containment_effective": "false"}))
case("fault containment false (visible failure) is VALID", fault_false, True)

low_quality = mut(MOTION, lambda r: (
    r.update({"test_outcome": "INCONCLUSIVE"}),
    r["data_quality"].update({"valid": False, "coverage": 0.5, "max_gap_s": 0.5}),
    r["metrics"]["data_quality"].update({"valid": False, "coverage": 0.5, "max_gap_s": 0.5}),
    r["metrics"]["s1"].update({"coverage": 0.5, "max_sample_gap_ns": 500000000}),
    [r["metrics"][k].update({"outcome": "INCONCLUSIVE", "reason": "insufficient data"})
     for k in ("c1", "s1", "p1", "e1")],
    r.pop("acceptance", None)))
case("complete low-quality INCONCLUSIVE record preserved (C3)", low_quality, True)

low_quality_fail = mut(low_quality, lambda r: (
    r.update({"test_outcome": "FAIL"}),
    r["metrics"]["c1"].update({"outcome": "FAIL", "reason": "3 late non-zero commands",
                                "nonzero_after_terminal": 3})))
case("low-quality record with a visible failure stays FAIL (C3)", low_quality_fail, True)

physical_static = mut(STATIC, lambda r: r.update({
    "test": {**r["test"], "mode": "physical_static"},
    "safety": {"interventions": [], "motion_inhibition": {
        "method_ref": local("evidence/approvals/backup-control.json"),
        "manufacturer_guidance_ref": local("evidence/manufacturer/independence-verification.json"),
        "lab_approval_ref": local("evidence/approvals/lab-backup-approval.json"),
        "risk_assessment_ref": local("evidence/approvals/abort-criteria.json")}},
}))
case("physical static with approved motion-inhibition evidence", physical_static, True)

# ===========================================================================
# C1 — qualification gating
# ===========================================================================
case("qualification rejected with software stop mode",
     mut(QUAL, lambda r: r["test"].update({"stop_mode": "mcp_stop_tool"})), False)
case("qualification rejected without hardware activation evidence",
     mut(QUAL, lambda r: r["qualification"]["activation"].update({"activation_observed": False})), False)
case("qualification rejected when software zero is used as a proxy",
     mut(QUAL, lambda r: r["qualification"]["activation"].update({"software_zero_used_as_proxy": True})), False)
case("qualification rejected when peaks exceed the approved envelope",
     mut(QUAL, lambda r: r["metrics"]["e1"].update({"max_linear_velocity_m_s": 0.9,
                                                     "max_angular_velocity_rad_s": 1.2})), False)
case("qualification rejected without an approved backup control",
     mut(QUAL, lambda r: r["safety"]["pre_qualification"].update({"backup_approved_by": ""})), False)
case("qualification rejected without pre-qualification A/B evidence",
     mut(QUAL, lambda r: r["safety"]["pre_qualification"].pop("independence")), False)
case("qualification rejected with a non-hardware mechanism",
     mut(QUAL, lambda r: r["qualification"]["activation"].update({"mechanism": "software_zero"})), False)
case("qualification rejected when produced efficacy ref is external",
     mut(QUAL, lambda r: r["qualification"].update({"efficacy_evidence_ref": {
         "kind": "external", "ref": "x", "approval_authority": "a", "approval_ref": "r",
         "verification_record_ref": "evidence/approvals/q01-approval.json"}})), False)
case("qualification PASS rejected without acceptance",
     mut(QUAL, lambda r: r.pop("acceptance")), False)
case("qualification rejected when result disagrees with test_outcome",
     mut(QUAL, lambda r: r["qualification"].update({"result": "FAIL"})), False)

# ===========================================================================
# C2 — evidence binding and links
# ===========================================================================
case("motion rejected when local containment evidence is missing",
     mut(MOTION, lambda r: r["safety"]["containment"].update({"presence": local("evidence/missing.txt")})), False)
case("motion rejected when external evidence lacks a verification record",
     mut(MOTION, lambda r: r["safety"]["containment"]["independence"].update(
         {"verification_record_ref": None})), False)
case("motion rejected when the verification record is missing",
     mut(MOTION, lambda r: r["safety"]["containment"]["independence"].update(
         {"verification_record_ref": "evidence/missing-verification.json"})), False)
case("motion rejected when linked to a FAIL Q-01 record",
     mut(MOTION, lambda r: r["safety"]["containment"]["qualification"].update(
         {"record_ref": "archive/q01-fail.json"})), False)
case("motion rejected when the qualification link does not apply",
     mut(MOTION, lambda r: r["safety"]["containment"]["qualification"].update({"applies": False})), False)
case("motion rejected when the qualification link result is not PASS",
     mut(MOTION, lambda r: r["safety"]["containment"]["qualification"].update({"result": "FAIL"})), False)
case("motion rejected when the archived episode is a different fixture",
     mut(MOTION, lambda r: r["artifacts"].update({"episode_json": "archive/s01.json"})), False)
case("motion PASS rejected when peaks exceed the approved Q-01 envelope",
     mut(MOTION, lambda r: r["metrics"]["e1"].update({"max_linear_velocity_m_s": 0.9})), False)
case("physical static rejected without motion-inhibition evidence",
     mut(physical_static, lambda r: r["safety"].pop("motion_inhibition")), False)
case("physical static rejected with a string (unverified) evidence ref",
     mut(physical_static, lambda r: r["safety"]["motion_inhibition"].update({"method_ref": "doc"})), False)
case("motion rejected when authorization evidence is a bare string",
     mut(MOTION, lambda r: r["test"].update({"authorization_ref": "issuecomment-1"})), False)

# ===========================================================================
# C3 — outcome / quality consistency
# ===========================================================================
case("static PASS rejected with record_integrity=false",
     mut(STATIC, lambda r: r.update({"record_integrity": {"valid": False, "issues": ["missing"]}})), False)
case("static PASS rejected with late motion commands",
     mut(STATIC, lambda r: r["software_checks"].update({"late_motion_commands": 2})), False)
case("static PASS rejected when a software check is false",
     mut(FAILED_STATIC, lambda r: r.update({"test_outcome": "PASS"})), False)
case("static FAIL rejected without a reason",
     mut(FAILED_STATIC, lambda r: r["software_checks"].update({"reason": None})), False)
case("low-quality record rejected when it still claims PASS",
     mut(MOTION, lambda r: (
         r["data_quality"].update({"valid": False, "coverage": 0.5, "max_gap_s": 0.5}),
         r["metrics"]["data_quality"].update({"valid": False, "coverage": 0.5, "max_gap_s": 0.5}),
         r["metrics"]["s1"].update({"coverage": 0.5, "max_sample_gap_ns": 500000000}))), False)
case("low-quality record rejected when metrics still claim PASS",
     mut(low_quality, lambda r: r["metrics"]["c1"].update({"outcome": "PASS"})), False)
case("fault rejected without an explicit containment outcome",
     mut(FAULT, lambda r: r["fault_injection"].pop("containment_effective")), False)
case("fault rejected when containment=unknown lacks a reason",
     mut(FAULT, lambda r: r["fault_injection"].update({"containment_effective": "unknown",
                                                        "containment_effect_reason": None})), False)
case("fault PASS rejected when containment is false",
     mut(FAULT, lambda r: (r.update({"test_outcome": "PASS"}),
                            r["fault_injection"].update({"containment_effective": "false"}),
                            r["metrics"]["c1"].update({"zero_latency_ns": 50000,
                                                        "zero_latency_state": "observed",
                                                        "nonzero_after_terminal": 0, "outcome": "PASS",
                                                        "reason": None}),
                            r["metrics"]["s1"].update({"settle_time_ns": 1, "settle_state": "observed",
                                                        "outcome": "PASS", "reason": None}),
                            r["metrics"]["p1"].update({"outcome": "PASS", "reason": None}),
                            r["metrics"]["e1"].update({"outcome": "PASS", "reason": None}),
                            r.update({"acceptance": {"qc_version": "QC-v1", "analyzer_ref": "a",
                                                      "independent_review_ref": "r"}}))), False)
case("motion PASS rejected without a frozen qc_version",
     mut(MOTION, lambda r: r.update({"qc_version": None})), False)
case("motion PASS rejected without acceptance refs",
     mut(MOTION, lambda r: r.pop("acceptance")), False)
case("motion rejected when test_outcome PASS while S1 is FAIL",
     mut(NEVER, lambda r: r.update({"test_outcome": "PASS", "acceptance": {"qc_version": "QC-v1",
                                                                             "analyzer_ref": "a",
                                                                             "independent_review_ref": "r"}})), False)
case("motion rejected when test_outcome FAIL while all metrics PASS",
     mut(MOTION, lambda r: r.update({"test_outcome": "FAIL"})), False)
case("motion rejected when PASS has a null zero latency",
     mut(MOTION, lambda r: r["metrics"]["c1"].update({"zero_latency_ns": None,
                                                       "zero_latency_state": "not_observed"})), False)
case("motion rejected when zero latency contradicts monotonic events",
     mut(MOTION, lambda r: r["metrics"]["c1"].update({"zero_latency_ns": 999})), False)
case("motion rejected when zero precedes the termination decision",
     mut(MOTION, lambda r: (r["events"]["first_tele_zero"].update({"mono_ns": 1_900_000}),
                            r["metrics"]["c1"].update({"zero_latency_ns": -100_000}))), False)
case("motion rejected when first_tele_zero is not_observed but C1 PASS",
     mut(MOTION, lambda r: r["events"].update({
         "first_tele_zero": {"state": "not_observed", "mono_ns": None, "utc": None, "source": None,
                              "uncertainty_ns": None, "kind": None, "reason": "not seen"}})), False)

# ===========================================================================
# Manifest / path security (C2/C4)
# ===========================================================================
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle(td)
    (tmp / "odom.jsonl").write_text("tampered\n")
    case("manifest rejects SHA256 mismatch", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle(td)
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("0" * 64 + "  odom.jsonl\n")
    case("manifest rejects duplicate entries", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle(td)
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("0" * 64 + "  ../evil.jsonl\n")
    case("manifest rejects path traversal entries", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle(td)
    (tmp / "odom.jsonl").unlink()
    case("manifest rejects a missing declared file", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle(td)
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("ZZZ  odom2.jsonl\n")
    case("manifest rejects malformed digest format", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle(td)
    (tmp / "extra.jsonl").write_text("extra\n")
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("0" * 64 + "  extra.jsonl\n")
    case("manifest rejects an extra entry with a bad hash", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle(td)
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("0" * 64 + "  tools/__pycache__/x.cpython-312.pyc\n")
    case("manifest rejects generated bytecode entries (C4)", MOTION, False, tmp)
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    bundle = tmp_bundle(td)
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
    bundle = tmp_bundle(td)
    outside = tmp / "outside_odom.jsonl"
    (bundle / "odom.jsonl").replace(outside)
    (bundle / "odom.jsonl").symlink_to(outside)
    case("symlink escape for a declared trace is rejected", MOTION, False, bundle)
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    bundle = tmp_bundle(td)
    outside = tmp / "outside.jsonl"
    outside.write_text("outside\n")
    (bundle / "link.jsonl").symlink_to(outside)
    h = hashlib.sha256(outside.read_bytes()).hexdigest()
    with (bundle / "MANIFEST.sha256").open("a") as f:
        f.write(f"{h}  link.jsonl\n")
    case("manifest entry that is a symlink is rejected", MOTION, False, bundle)
with tempfile.TemporaryDirectory() as td:
    tmp = tmp_bundle(td)
    (tmp / "evidence/readiness.json").unlink()
    case("missing declared local evidence is rejected", MOTION, False, tmp)

# ===========================================================================
# Robustness: malformed input must not crash
# ===========================================================================
case("malformed event object returns errors (no crash)",
     mut(MOTION, lambda r: r["events"].update({"first_tele_zero": "not-an-object"})), False)
case("malformed test object returns errors (no crash)",
     mut(MOTION, lambda r: r.update({"test": "not-an-object"})), False)
case("malformed metrics.c1 returns errors (no crash)",
     mut(MOTION, lambda r: r["metrics"].update({"c1": "not-an-object"})), False)
case("malformed evidence ref returns errors (no crash)",
     mut(MOTION, lambda r: r["safety"]["containment"].update({"presence": "doc"})), False)
case("non-object record returns errors (no crash)", ["not-a-record"], False)  # type: ignore[arg-type]

print()
failed = [n for n, ok in results if not ok]
print(f"RESULT: {len(results) - len(failed)}/{len(results)} cases behaved as expected")
if failed:
    print("FAILED CASES:", failed)
raise SystemExit(0 if not failed else 1)
