"""Gate C plan deliverable checker (documentation-only; no robot access).

Verifies: required files present and non-empty, the data schema parses,
cross-references resolve, Mermaid fences are balanced, the verified baseline
SHA is stated, and the plan does not claim Gate C execution/PASS.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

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

# data schema parses
try:
    schema = json.loads((D / "GATE_C_DATA_SCHEMA.json").read_text())
    check("properties" in schema and "required" in schema, "data schema parses and has properties/required")
except Exception as exc:  # noqa: BLE001
    check(False, f"data schema JSON parses ({exc})")

# cross references from README exist
readme = (D / "README.md").read_text()
for m in re.findall(r"`(GATE_C_[A-Z_]+\.(?:md|json))`", readme):
    check((D / m).is_file(), f"README reference resolves: {m}")

# baseline SHAs stated
plan = (D / "GATE_C_PLAN.md").read_text()
chain = (D / "GATE_C_CONTROL_CHAIN.md").read_text()
check(BASE_RUNTIME_SHA in plan and BASE_STACK_SHA in plan, "plan states both baseline SHAs")
check(BASE_RUNTIME_SHA in chain, "control-chain doc states the runtime baseline SHA")

# Mermaid fences balanced (every ```mermaid block has a closing fence)
for name in ("GATE_C_PLAN.md", "GATE_C_CONTROL_CHAIN.md", "GATE_C_SAFETY_CASE.md"):
    text = (D / name).read_text()
    fence_lines = [ln for ln in text.splitlines() if ln.strip().startswith("```")]
    check(len(fence_lines) % 2 == 0, f"{name}: code fences balanced ({len(fence_lines)})")

# status declarations in the plan
for token in ("REVIEW_READY", "NOT_AUTHORIZED", "NOT_PERFORMED", "OFF"):
    check(token in plan, f"plan declares status token {token}")

# no executor Gate C PASS claim: the verdict must stay with the reviewer
plan_text = (D / "GATE_C_PLAN.md").read_text()
readme_text = (D / "README.md").read_text()
index_text = Path("/home/zjf/workspace/dimos_ws/docs/engineering/GATEC_PLAN_INDEX.md").read_text()
check("独立评审" in plan_text and "不得" in plan_text,
      "plan: Gate C PASS explicitly reserved to the independent reviewer")
check("independent reviewer" in readme_text or "独立评审" in readme_text,
      "README: Gate C PASS explicitly reserved to the independent reviewer")
check("不得宣布 Gate C PASS" in index_text,
      "index: executor must not declare Gate C PASS")

print()
print("RESULT:", "PASS" if not failures else f"FAIL ({len(failures)} failures)")
raise SystemExit(0 if not failures else 1)
