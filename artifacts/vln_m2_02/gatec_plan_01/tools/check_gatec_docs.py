"""Gate C plan deliverable checker (documentation-only; no robot access).

Verifies:
- required files present and non-empty;
- the data schema parses, is v0.2, and the deterministic validator + fixtures exist;
- cross-references resolve; Mermaid fences balanced; baseline SHAs stated;
- status declarations present; Gate C PASS reserved to the independent reviewer;
- the UNKNOWN register count is 32 (H10/S6/C7/M5/L4) and the documents agree;
- MANIFEST.sha256 integrity: every bundle file covered exactly once, files exist,
  SHA-256 matches, no duplicates, no path traversal (review P2-2).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gatec_schema_validator import parse_manifest, _sha256  # noqa: E402

D = Path(__file__).resolve().parents[1]
REQUIRED = [
    "GATE_C_PLAN.md",
    "GATE_C_CONTROL_CHAIN.md",
    "GATE_C_SAFETY_CASE.md",
    "GATE_C_TEST_MATRIX.md",
    "GATE_C_METRICS.md",
    "GATE_C_DATA_SCHEMA.json",
    "GATE_C_READINESS_CHECKLIST.md",
    "GATE_C_OPEN_QUESTIONS.md",
    "README.md",
    "execution_report.md",
    "execution_report.json",
    "MANIFEST.sha256",
    "tools/gatec_schema_validator.py",
    "tools/test_gatec_schema.py",
    "tools/fixtures/valid_motion.json",
    "tools/fixtures/valid_static.json",
    "tools/fixtures/bundle/MANIFEST.sha256",
    "rework_01_red_schema.log",
    "rework_01_green_schema.log",
]
BASE_RUNTIME_SHA = "3a384bd89874111306bd8cdaa97aa1230d8729ca"
BASE_STACK_SHA = "78df3a5bbacc8060d640d258cf8f63ebb241dcfb"
failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        failures.append(msg)


for name in REQUIRED:
    p = D / name
    check(p.is_file() and p.stat().st_size > 0, f"required file present: {name}")

# -- data schema v0.2 + validator -------------------------------------------
try:
    schema = json.loads((D / "GATE_C_DATA_SCHEMA.json").read_text())
    check(schema.get("properties", {}).get("schema_version", {}).get("const") == "0.2",
          "data schema is version 0.2")
    check("allOf" in schema, "data schema carries stage-conditional allOf rules")
    kinds = schema["properties"]["record_kind"]["enum"]
    check(kinds == ["static", "motion", "fault_injection"],
          f"schema separates static/motion/fault_injection ({kinds})")
except Exception as exc:  # noqa: BLE001
    check(False, f"data schema JSON parses ({exc})")

# -- cross references --------------------------------------------------------
readme = (D / "README.md").read_text()
for m in re.findall(r"`(GATE_C_[A-Z_]+\.(?:md|json))`", readme):
    check((D / m).is_file(), f"README reference resolves: {m}")

# -- baseline SHAs -----------------------------------------------------------
plan = (D / "GATE_C_PLAN.md").read_text()
chain = (D / "GATE_C_CONTROL_CHAIN.md").read_text()
check(BASE_RUNTIME_SHA in plan and BASE_STACK_SHA in plan, "plan states both baseline SHAs")
check(BASE_RUNTIME_SHA in chain, "control-chain doc states the runtime baseline SHA")

# -- Mermaid fences ----------------------------------------------------------
for name in ("GATE_C_PLAN.md", "GATE_C_CONTROL_CHAIN.md", "GATE_C_SAFETY_CASE.md"):
    text = (D / name).read_text()
    fence_lines = [ln for ln in text.splitlines() if ln.strip().startswith("```")]
    check(len(fence_lines) % 2 == 0, f"{name}: code fences balanced ({len(fence_lines)})")

# -- status declarations -----------------------------------------------------
for token in ("REVIEW_READY", "NOT_AUTHORIZED", "NOT_PERFORMED", "OFF"):
    check(token in plan, f"plan declares status token {token}")

# -- reviewer-only Gate C PASS ----------------------------------------------
index_text = Path("/home/zjf/workspace/dimos_ws/docs/engineering/GATEC_PLAN_INDEX.md").read_text()
check("独立评审" in plan and "不得" in plan,
      "plan: Gate C PASS explicitly reserved to the independent reviewer")
check("independent reviewer" in readme or "独立评审" in readme,
      "README: Gate C PASS explicitly reserved to the independent reviewer")
check("不得宣布 Gate C PASS" in index_text,
      "index: executor must not declare Gate C PASS")

# -- UNKNOWN register count (P2-1) ------------------------------------------
register = (D / "GATE_C_OPEN_QUESTIONS.md").read_text()
ids = re.findall(r"^\|\s*([HSCML]-\d{2})\s*\|", register, flags=re.M)
counts = {p: len([i for i in ids if i.startswith(p + "-")]) for p in ("H", "S", "C", "M", "L")}
total = sum(counts.values())
check(total == 32 and counts == {"H": 10, "S": 6, "C": 7, "M": 5, "L": 4},
      f"UNKNOWN register has 32 items (H10/S6/C7/M5/L4); got {counts}")
for doc in ("README.md", "execution_report.md"):
    text = (D / doc).read_text()
    check("32" in text and "UNKNOWN" in text, f"{doc}: states the 32-item UNKNOWN count")
report = json.loads((D / "execution_report.json").read_text())
check("32" in json.dumps(report), "execution_report.json: states the 32-item count")
check("32" in index_text, "GATEC_PLAN_INDEX: states the 32-item count")

# -- manifest integrity (P2-2) ----------------------------------------------
manifest_path = D / "MANIFEST.sha256"
entries, m_errors = parse_manifest(manifest_path)
for e in m_errors:
    check(False, f"manifest: {e}")
if not m_errors:
    # The checker's own output log is generated by this tool after the manifest
    # is built, so it is exempt from coverage/SHA verification (self-referential).
    exempt = {"MANIFEST.sha256", "gatec_docs_check.log"}
    files = {str(p.relative_to(D)) for p in D.rglob("*") if p.is_file() and str(p.relative_to(D)) not in exempt}
    missing_from_manifest = sorted(files - set(entries))
    extra_in_manifest = sorted(set(entries) - files)
    check(not missing_from_manifest,
          f"manifest covers every bundle file (missing: {missing_from_manifest[:3]})")
    check(not extra_in_manifest,
          f"manifest lists no missing files (extra: {extra_in_manifest[:3]})")
    bad = []
    for rel, sha in entries.items():
        p = D / rel
        if not p.is_file():
            bad.append(f"{rel}: missing")
        elif _sha256(p) != sha:
            bad.append(f"{rel}: sha mismatch")
    check(not bad, f"manifest SHA256 matches every file (bad: {bad[:3]})")

print()
print("RESULT:", "PASS" if not failures else f"FAIL ({len(failures)} failures)")
raise SystemExit(0 if not failures else 1)
