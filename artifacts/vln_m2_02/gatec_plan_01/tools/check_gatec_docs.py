"""Gate C plan deliverable checker (documentation-only; no robot access).

Portable (R5, review 7283527159): the repository root is derived from this
file's location (or passed explicitly with --repo-root); no machine-specific
absolute paths are embedded. Run it from any working directory.

Checks:
- required files present and non-empty; schema v0.3 + conditional rules;
  validator/red-probe/test files and fixtures present;
- cross-references, Mermaid fences, baseline SHAs, status declarations,
  reviewer-only Gate C PASS;
- UNKNOWN register count = 32 (H10/S6/C7/M5/L4) and documents agree;
- MANIFEST.sha256 integrity: every bundle file covered exactly once, paths
  confined to the bundle (no absolute/traversal/symlink), files exist and
  SHA-256 matches (review P2-2/R4).
"""

from __future__ import annotations

import argparse
import json
import re
import sys

sys.dont_write_bytecode = True
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gatec_schema_validator import _safe_path, _sha256, parse_manifest  # noqa: E402

TOOLS = Path(__file__).resolve().parent
D = TOOLS.parent                      # artifacts/<area>/<task>
DEFAULT_REPO_ROOT = D.parents[2]      # .../artifacts/<area>/<task> -> repo root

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
    "tools/test_gatec_docs_portability.py",
    "tools/test_gatec_fresh_checkout.py",
    "tools/gatec_rework03_red_probe.py",
    "tools/fixtures/valid_motion.json",
    "tools/fixtures/valid_static.json",
    "tools/fixtures/failed_static.json",
    "tools/fixtures/never_settled_motion.json",
    "tools/fixtures/c1_failed_motion.json",
    "tools/fixtures/fault_no_zero.json",
    "tools/fixtures/valid_qualification.json",
    "tools/fixtures/failed_qualification.json",
    "tools/fixtures/bundle/MANIFEST.sha256",
    "rework_03_red.log",
    "rework_03_green_schema.log",
    "rework_03_fresh_checkout.log",
]
BASE_RUNTIME_SHA = "3a384bd89874111306bd8cdaa97aa1230d8729ca"
BASE_STACK_SHA = "78df3a5bbacc8060d640d258cf8f63ebb241dcfb"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo-root", type=Path, default=None,
                    help="repository root (default: derived from this file)")
    args = ap.parse_args()
    repo_root = (args.repo_root or DEFAULT_REPO_ROOT).resolve()
    failures: list[str] = []

    def check(cond: bool, msg: str) -> None:
        print(("PASS " if cond else "FAIL ") + msg)
        if not cond:
            failures.append(msg)

    print(f"bundle: {D}")
    print(f"repo_root: {repo_root}")

    for name in REQUIRED:
        p = D / name
        check(p.is_file() and p.stat().st_size > 0, f"required file present: {name}")

    # schema v0.3 + conditional rules
    try:
        schema = json.loads((D / "GATE_C_DATA_SCHEMA.json").read_text())
        check(schema.get("properties", {}).get("schema_version", {}).get("const") == "0.4",
              "data schema is version 0.4")
        check("allOf" in schema, "data schema carries stage-conditional allOf rules")
        kinds = schema["properties"]["record_kind"]["enum"]
        check(kinds == ["static", "motion", "fault_injection", "containment_qualification"],
              f"schema separates static/motion/fault/qualification ({kinds})")
        check("test_outcome" in schema["properties"], "schema separates test_outcome")
        check("record_integrity" in schema["properties"], "schema separates record_integrity")
        check("evidence_ref" in schema.get("definitions", {}), "schema defines typed evidence refs")
        qual = schema["properties"].get("qualification", {}).get("properties", {})
        check("activation" in qual and "backup_control" in qual,
              "qualification requires hardware activation + backup control")
        fi = schema["properties"].get("fault_injection", {}).get("properties", {})
        check("containment_effect_reason" in fi, "fault containment outcome is explicit")
        ev = schema["properties"]["events"]["properties"]["first_tele_zero"]["$ref"]
        check(ev.endswith("event_record"), "events use the stateful event_record definition")
    except Exception as exc:  # noqa: BLE001
        check(False, f"data schema JSON parses ({exc})")

    readme = (D / "README.md").read_text()
    for m in re.findall(r"`(GATE_C_[A-Z_]+\.(?:md|json))`", readme):
        check((D / m).is_file(), f"README reference resolves: {m}")

    plan = (D / "GATE_C_PLAN.md").read_text()
    chain = (D / "GATE_C_CONTROL_CHAIN.md").read_text()
    check(BASE_RUNTIME_SHA in plan and BASE_STACK_SHA in plan, "plan states both baseline SHAs")
    check(BASE_RUNTIME_SHA in chain, "control-chain doc states the runtime baseline SHA")

    for name in ("GATE_C_PLAN.md", "GATE_C_CONTROL_CHAIN.md", "GATE_C_SAFETY_CASE.md"):
        text = (D / name).read_text()
        fence_lines = [ln for ln in text.splitlines() if ln.strip().startswith("```")]
        check(len(fence_lines) % 2 == 0, f"{name}: code fences balanced ({len(fence_lines)})")

    for token in ("REVIEW_READY", "NOT_AUTHORIZED", "NOT_PERFORMED", "OFF"):
        check(token in plan, f"plan declares status token {token}")

    index_path = repo_root / "docs/engineering/GATEC_PLAN_INDEX.md"
    check(index_path.is_file(), f"index present relative to repo root ({index_path})")
    index_text = index_path.read_text() if index_path.is_file() else ""
    check("独立评审" in plan and "不得" in plan,
          "plan: Gate C PASS explicitly reserved to the independent reviewer")
    check("independent reviewer" in readme or "独立评审" in readme,
          "README: Gate C PASS explicitly reserved to the independent reviewer")
    check("不得宣布 Gate C PASS" in index_text,
          "index: executor must not declare Gate C PASS")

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

    # manifest integrity (portable, containment-checked)
    manifest_path = D / "MANIFEST.sha256"
    entries, m_errors = parse_manifest(manifest_path)
    for e in m_errors:
        check(False, f"manifest: {e}")
    if not m_errors:
        exempt = {"MANIFEST.sha256", "gatec_docs_check.log"}
        generated = ("__pycache__",)
        files = {str(p.relative_to(D)) for p in D.rglob("*")
                 if p.is_file() and str(p.relative_to(D)) not in exempt
                 and p.suffix != ".pyc" and not any(g in p.parts for g in generated)}
        missing_from_manifest = sorted(files - set(entries))
        extra_in_manifest = sorted(set(entries) - files)
        check(not missing_from_manifest,
              f"manifest covers every bundle file (missing: {missing_from_manifest[:3]})")
        check(not extra_in_manifest,
              f"manifest lists no missing files (extra: {extra_in_manifest[:3]})")
        bad = []
        for rel, sha in entries.items():
            target, terr = _safe_path(D, rel)
            if terr:
                bad.append(f"{rel}: {terr}")
            elif target is None or not target.is_file():
                bad.append(f"{rel}: missing")
            elif _sha256(target) != sha:
                bad.append(f"{rel}: sha mismatch")
        check(not bad, f"manifest SHA256 matches every file (bad: {bad[:3]})")

    print()
    print("RESULT:", "PASS" if not failures else f"FAIL ({len(failures)} failures)")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
