"""Deterministic tests for the Gate C fail-closed schema v0.2 (review 7279790665 R2/R3/R5).

Every case is a record mutation of the committed fixtures; expectations are
explicit. Exit code 0 = all cases behaved as expected.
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

results: list[tuple[str, bool, list[str]]] = []


def case(name: str, rec: dict, expect_ok: bool, bundle: Path | None = BUNDLE) -> None:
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


# -- positive cases -----------------------------------------------------------
case("valid motion fixture accepted", MOTION, True)
case("valid static fixture accepted (no fabricated motion metrics)", STATIC, True)

fault = mut(MOTION, lambda r: r.update({
    "record_kind": "fault_injection",
    "test": {**r["test"], "stage": "C-G3", "scenario": "A-02", "stop_mode": "manual_hardware_estop"},
    "fault_injection": {"fault_type": "mcp_server_kill", "injector_operator": "op2",
                         "injection_mono_ns": 1_500_000, "expected_response": "capability residue",
                         "observed_response": "worker continued; hardware E-stop used",
                         "containment_effective": True},
}))
case("valid fault-injection fixture accepted", fault, True)

physical_static = mut(STATIC, lambda r: r.update({
    "test": {**r["test"], "mode": "physical_static"},
    "safety": {"interventions": [], "motion_inhibition": {
        "method_ref": "mi-001", "manufacturer_guidance_ref": "unitree-manual-sec-x",
        "lab_approval_ref": "lab-approval-2026-12-01", "risk_assessment_ref": "ra-2026-12-01"}},
}))
case("physical static accepted with approved motion-inhibition refs", physical_static, True)

# -- static (R4) ---------------------------------------------------------------
case("physical static rejected without motion-inhibition approval",
     mut(physical_static, lambda r: r["safety"].pop("motion_inhibition")), False)
case("static rejected when it fabricates a settle metric",
     mut(STATIC, lambda r: r.update({"metrics": {"c1": {"zero_latency_ns": None, "nonzero_after_terminal": 0, "pass": True},
                                                  "s1": {"settle_time_ns": 1, "pass": True},
                                                  "p1": {"max_displacement_m": 0.0, "max_yaw_change_deg": 0.0, "pass": True},
                                                  "e1": {"max_displacement_m": 0.0, "max_yaw_change_deg": 0.0,
                                                          "max_linear_velocity_m_s": 0.0, "max_angular_velocity_rad_s": 0.0, "pass": True},
                                                  "data_quality": {"valid": True, "coverage": 1.0, "max_gap_s": 0.0}}})), False)

# -- R3 motion evidence requirements -----------------------------------------
case("motion rejected without stage authorization",
     mut(MOTION, lambda r: r["test"].update({"authorization_ref": None})), False)
case("motion rejected without operators",
     mut(MOTION, lambda r: r.pop("operators")), False)
case("motion rejected without odom trace",
     mut(MOTION, lambda r: r["traces"].pop("odom")), False)
case("motion rejected with null settle metric",
     mut(MOTION, lambda r: r["metrics"]["s1"].update({"settle_time_ns": None})), False)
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
case("motion rejected when valid=true has null coverage",
     mut(MOTION, lambda r: (r["data_quality"].update({"coverage": None}),
                            r["metrics"]["data_quality"].update({"coverage": None}),
                            r["metrics"]["s1"].update({"coverage": None}))), False)
case("motion rejected when C1 pass contradicts nonzero_after_terminal",
     mut(MOTION, lambda r: r["metrics"]["c1"].update({"nonzero_after_terminal": 2})), False)
case("fault injection rejected without injector operator",
     mut(fault, lambda r: r["fault_injection"].update({"injector_operator": ""})), False)

# -- R2 monotonic-clock consistency -----------------------------------------
case("motion rejected when zero_latency_ns is not the monotonic difference",
     mut(MOTION, lambda r: r["metrics"]["c1"].update({"zero_latency_ns": 999})), False)
case("motion rejected when zero precedes the termination decision",
     mut(MOTION, lambda r: (r["events"]["first_tele_zero"].update({"mono_ns": 1_900_000}),
                            r["metrics"]["c1"].update({"zero_latency_ns": -100_000}))), False)

# -- manifest integrity ------------------------------------------------------
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td) / "bundle"
    shutil.copytree(BUNDLE, tmp)
    (tmp / "odom.jsonl").write_text("tampered\n")
    case("manifest rejects SHA256 mismatch", MOTION, False, tmp)

with tempfile.TemporaryDirectory() as td:
    tmp = Path(td) / "bundle"
    shutil.copytree(BUNDLE, tmp)
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("0" * 64 + "  odom.jsonl\n")
    case("manifest rejects duplicate entries", MOTION, False, tmp)

with tempfile.TemporaryDirectory() as td:
    tmp = Path(td) / "bundle"
    shutil.copytree(BUNDLE, tmp)
    with (tmp / "MANIFEST.sha256").open("a") as f:
        f.write("0" * 64 + "  ../evil.jsonl\n")
    case("manifest rejects path traversal", MOTION, False, tmp)

with tempfile.TemporaryDirectory() as td:
    tmp = Path(td) / "bundle"
    shutil.copytree(BUNDLE, tmp)
    (tmp / "odom.jsonl").unlink()
    case("manifest rejects a missing declared file", MOTION, False, tmp)

print()
failed = [name for name, ok, _ in results if not ok]
print(f"RESULT: {len(results) - len(failed)}/{len(results)} cases behaved as expected")
if failed:
    print("FAILED CASES:", failed)
raise SystemExit(0 if not failed else 1)
