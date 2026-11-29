#!/usr/bin/env python3
"""revise_task.py — read the latest Gate Review and list must-fix items.

Read-only helper for /vln-revise: fetches the review issue/PR comments,
extracts the reviewed Head SHA, and prints the formal must-fix items
vs suggestions. No implementation, no push, no status mutation here.

Exit codes: 0 ok / 1 read failure / 2 blocked (review SHA mismatch).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitmeta  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("issue", nargs="?", type=int, help="task issue number")
    ap.add_argument("--pr", type=int, help="PR number (fallback when Issues disabled)")
    ap.add_argument("--expect-head", help="current implementation head to match the review")
    args = ap.parse_args()

    p = gitmeta.gh(["api", f"repos/{gitmeta.REPO_SLUG}", "--jq", ".has_issues"], timeout=25)
    issues_on = p.returncode == 0 and (p.stdout or "").strip().lower() == "true"

    reviews: list[str] = []
    reviewed_sha: str | None = None
    verdict: str | None = None

    if issues_on and args.issue:
        p = gitmeta.gh(["issue", "view", str(args.issue), "-R", gitmeta.REPO_SLUG,
                        "--json", "body,comments"], timeout=25)
        if p.returncode != 0:
            print(f"[FAIL] issue read failed: {(p.stderr or '')[:120]}")
            return 1
        data = json.loads(p.stdout or "{}")
        reviews = [data.get("body", "") or ""] + \
            [c.get("body", "") for c in data.get("comments", [])]
    elif args.pr:
        p = gitmeta.gh(["pr", "view", str(args.pr), "-R", gitmeta.REPO_SLUG,
                        "--json", "body,comments,headRefOid"], timeout=25)
        if p.returncode != 0:
            print(f"[FAIL] PR read failed: {(p.stderr or '')[:120]}")
            return 1
        data = json.loads(p.stdout or "{}")
        reviews = [data.get("body", "") or ""] + \
            [c.get("body", "") for c in data.get("comments", [])]
    else:
        print("[BLOCKED] need --pr <n> (Issues disabled) or an issue number")
        return 2

    blob = "\n".join(r for r in reviews if r)
    m = re.search(r"[Rr]eviewed\s+Head\s+SHA[:\s]*`?([0-9a-f]{40})`?", blob)
    if m:
        reviewed_sha = m.group(1)
    v = re.search(r"(ACCEPTED|REWORK_REQUIRED|BLOCKED)", blob)
    if v:
        verdict = v.group(1)

    must = re.findall(r"^[-*]\s*(?:\[ \]\s*)?(MUST[- ]FIX[^.\n]*[.\n]?.*)$",
                      blob, re.M | re.I)
    sugg = re.findall(r"^[-*]\s*(?:\[ \]\s*)?(Suggestion[^.\n]*[.\n]?.*)$",
                      blob, re.M | re.I)

    snap = gitmeta.snapshot()
    out = {
        "verdict": verdict,
        "reviewed_head_sha": reviewed_sha,
        "current_head": snap["head"],
        "head_matches_review": None if reviewed_sha is None
        else reviewed_sha == snap["head"],
        "must_fix": [s.strip()[:160] for s in must],
        "suggestions": [s.strip()[:160] for s in sugg],
    }
    if reviewed_sha and args.expect_head and reviewed_sha != args.expect_head:
        out["head_matches_review"] = False
    print(json.dumps(out, indent=2))
    if reviewed_sha is not None and reviewed_sha != snap["head"]:
        print("[WARN] the current head differs from the reviewed SHA — re-review "
              "is required after new commits; do not merge on the old verdict")
    return 0


if __name__ == "__main__":
    sys.exit(main())
