"""RED probe for review 7283527159 (rework 02), run against the CURRENT
schema v0.2 + validator BEFORE the fix.

Expected RED (each is a defect the review asks to fix):
  R1  a complete failed static record is rejected as invalid (not a valid FAIL record);
  R2  a fault-injection record with no observed zero command is rejected;
  R4a a manifest referenced via path traversal escapes the bundle and is accepted;
  R4b a declared artifact that is a symlink to an outside file is accepted;
  R4c malformed nested fields crash the custom validator instead of returning errors;
  R5  the docs checker embeds a machine-specific absolute path (simulated other checkout).
"""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gatec_schema_validator import validate_record  # noqa: E402

D = Path(__file__).resolve().parents[1]
FIX = D / "tools/fixtures"
BUNDLE = FIX / "bundle"
MOTION = json.loads((FIX / "valid_motion.json").read_text())
STATIC = json.loads((FIX / "valid_static.json").read_text())


def show(name: str, errors: list[str] | str) -> None:
    if isinstance(errors, str):
        print(f"RED  {name}: {errors}")
    elif errors:
        print(f"RED  {name}: rejected with {len(errors)} errors (expected a VALID record)")
    else:
        print(f"RED  {name}: ACCEPTED (escape not rejected)")


# R1: complete failed static record
failed_static = copy.deepcopy(STATIC)
failed_static["software_checks"]["zero_command_emitted"] = False
failed_static["software_checks"]["pass"] = False
show("R1 failed static record", validate_record(failed_static, BUNDLE))

# R2: fault-injection record with no zero-command events
fault = copy.deepcopy(MOTION)
fault["record_kind"] = "fault_injection"
fault["test"] = {**fault["test"], "stage": "C-G3", "scenario": "A-02",
                 "stop_mode": "manual_hardware_estop"}
fault["fault_injection"] = {"fault_type": "mcp_server_kill", "injector_operator": "op2",
                            "injection_mono_ns": 1_500_000, "expected_response": "residue",
                            "observed_response": "unknown", "containment_effective": None}
fault["events"]["first_tele_zero"] = None
fault["events"]["downstream_cmd_zero"] = None
fault["metrics"]["c1"]["zero_latency_ns"] = None
show("R2 fault without zero command", validate_record(fault, BUNDLE))

# R4a: manifest path traversal
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    shutil.copytree(BUNDLE, tmp / "bundle")
    entries = (tmp / "bundle" / "MANIFEST.sha256").read_text()
    (tmp / "outside_manifest").write_text(entries)
    rec = copy.deepcopy(MOTION)
    rec["artifacts"]["sha256_manifest"] = "../outside_manifest"
    show("R4a manifest traversal", validate_record(rec, tmp / "bundle"))

# R4b: symlink escape for a declared trace
with tempfile.TemporaryDirectory() as td:
    tmp = Path(td)
    shutil.copytree(BUNDLE, tmp / "bundle")
    outside = tmp / "outside_odom.jsonl"
    (tmp / "bundle" / "odom.jsonl").replace(outside)
    (tmp / "bundle" / "odom.jsonl").symlink_to(outside)  # same content, outside the root
    rec = copy.deepcopy(MOTION)
    show("R4b symlink escape", validate_record(rec, tmp / "bundle"))

# R4c: malformed nested field must not crash the validator
bad = copy.deepcopy(MOTION)
bad["events"]["first_tele_zero"] = "not-an-event-object"
try:
    validate_record(bad, BUNDLE)
    print("RED  R4c malformed nested field: returned errors (no crash)")
except Exception as exc:  # noqa: BLE001
    print(f"RED  R4c malformed nested field: CRASH {type(exc).__name__}: {exc}")

# R5: simulate a different checkout by replacing the hardcoded workspace root
checker = (D / "tools/check_gatec_docs.py").read_text()
sim = checker.replace("/home/zjf/workspace/dimos_ws", "/nonexistent/other-checkout")
sim_path = D / "tools/.red_probe_checker_sim.py"
sim_path.write_text(sim)
try:
    out = subprocess.run([sys.executable, str(sim_path)], capture_output=True, text=True)
    status = "FAILS (hardcoded path)" if out.returncode != 0 else "PASSES"
    print(f"RED  R5 checker in another checkout: {status}")
finally:
    sim_path.unlink(missing_ok=True)
