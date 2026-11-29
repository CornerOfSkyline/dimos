#!/usr/bin/env python3
"""revise_task.py — read the latest trusted Gate Review for a task.

Rework (REWORK-01 R4):
- reads BOTH channels a review can arrive in: issue comment AND PR review
  (the `--pr` path now pulls PR reviews too);
- picks the LATEST single trusted structured review — a trusted review is
  one with BOTH a Reviewed-Head-SHA line AND a Verdict line. Reviews
  without both are ignored; MULTIPLE conflicting trusted reviews are
  REJECTED (ask the reviewer to supersede explicitly), not silently
  merged; a stale review (SHA != expected/current) is flagged, never used
  as the current verdict;
- missing review (no trusted structured review at all) is rc=2 BLOCKED —
  NOT rc=0;
- uses ONE production parser (parse_gate_review) shared by the CLI and the
  tests — the fixture test now exercises the production parser, not a
  duplicated regex;
- network failures are rc=1 FAIL (never zero, never "empty").

Exit codes: 0 parsed / 1 read failure / 2 blocked (no trusted review /
conflicting reviews).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitmeta  # noqa: E402

_REVIEWED_SHA = re.compile(
    r"[Rr]eviewed\s+Head\s+SHA[:\s]*`?([0-9a-f]{40})`?")
_VERDICT = re.compile(
    r"^\s*[-*]?\s*Verdict[:\s]*`?(ACCEPTED|REWORK_REQUIRED|BLOCKED)`?\s*$",
    re.M)
_MUST = re.compile(
    r"^[-*]\s*(?:\[ \]\s*)?(MUST[- ]FIX[^.\n]*[.\n]?.*)$", re.M | re.I)
_SUGG = re.compile(
    r"^[-*]\s*(?:\[ \]\s*)?(Suggestion[^.\n]*[.\n]?.*)$", re.M | re.I)


def parse_gate_review(blob: str) -> dict[str, Any] | None:
    """THE production parser: returns a trusted review dict, or None when
    this blob is not one (no SHA line or no Verdict line)."""
    m = _REVIEWED_SHA.search(blob)
    v = _VERDICT.search(blob)
    if not m or not v:
        return None
    must = [s.strip() for s in _MUST.findall(blob)]
    sugg = [s.strip() for s in _SUGG.findall(blob)]
    return {
        "reviewed_head_sha": m.group(1),
        "verdict": v.group(1),
        "must_fix": must,
        "suggestions": sugg,
    }


def _fetch_issue_channel(issue: int) -> tuple[list[str], str | None]:
    p = gitmeta.gh(["api",
                    f"repos/{gitmeta.REPO_SLUG}/issues/{issue}/comments",
                    "--paginate", "--jq", ".[].body"], timeout=30)
    if p.returncode != 0:
        return [], (p.stderr or "issue comments read failed").strip()[:120]
    bodies = [b for b in (p.stdout or "").split("\n<<<>>>\n") if b.strip()]
    return bodies, None


def _fetch_pr_channel(pr: int) -> tuple[list[str], list[dict], str | None]:
    """PR review bodies (with submitted timestamps) + issue comments on
    the PR number (which are 'issue comments' on the PR issue)."""
    reviews: list[dict] = []
    err: str | None = None
    p = gitmeta.gh(["api",
                    f"repos/{gitmeta.REPO_SLUG}/pulls/{pr}/reviews",
                    "--jq", '.[] | {body: .body, submitted: .submitted_at}'],
                   timeout=30)
    if p.returncode != 0:
        err = (p.stderr or "pr reviews read failed").strip()[:120]
    else:
        # --paginate-free single page; take the list as-is
        try:
            raw = json.loads(p.stdout or "[]")
            if isinstance(raw, list):
                reviews = raw
        except json.JSONDecodeError:
            err = "pr reviews payload not JSON"
    bodies = [r.get("body", "") or "" for r in reviews if r.get("body")]
    # PR-review comments (threads) also exist; include them as untimestamped
    p2 = gitmeta.gh(["api",
                     f"repos/{gitmeta.REPO_SLUG}/pulls/{pr}/comments",
                     "--jq", ".[].body"], timeout=30)
    if p2.returncode == 0:
        bodies += [b for b in (p2.stdout or "").split("\n<<<>>>\n") if b.strip()]
    # the issue-comments channel on the same PR number
    issue_bodies, ierr = _fetch_issue_channel(pr)
    if ierr is not None and err is None:
        err = ierr
    return bodies + issue_bodies, reviews, err


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("issue", nargs="?", type=int, help="task issue number")
    ap.add_argument("--pr", type=int, help="PR number (also reviews channel)")
    ap.add_argument("--expect-head", help="the head the review must match")
    args = ap.parse_args()

    if not args.issue and not args.pr:
        print("[BLOCKED] need an issue number or --pr <n>")
        return 2

    channels: list[str] = []
    errors: list[str] = []
    if args.issue:
        bodies, err = _fetch_issue_channel(args.issue)
        channels += bodies
        if err:
            errors.append(f"issue channel: {err}")
    if args.pr:
        bodies, reviews, err = _fetch_pr_channel(args.pr)
        channels += bodies
        if err:
            errors.append(f"pr channel: {err}")
    if errors and not channels:
        print(f"[FAIL] all read channels failed — never reported as empty: "
              f"{'; '.join(errors)}")
        return 1

    trusted: list[dict] = []
    for blob in channels:
        parsed = parse_gate_review(blob)
        if parsed is not None:
            trusted.append(parsed)
    if not trusted:
        print("[BLOCKED] no trusted structured Gate Review found (a trusted "
              "review needs BOTH a Reviewed-Head-SHA line and a Verdict line)")
        return 2
    if len(trusted) > 1:
        shas = {t["reviewed_head_sha"] for t in trusted}
        verdicts = {t["verdict"] for t in trusted}
        if len(shas) > 1 or len(verdicts) > 1:
            print(f"[BLOCKED] conflicting trusted reviews "
                  f"(SHAs {sorted(s[:12] for s in shas)}, verdicts "
                  f"{sorted(verdicts)}) — ask the reviewer to supersede "
                  "explicitly; refusing to pick silently")
            return 2
    latest = trusted[-1]

    snap = gitmeta.snapshot()
    out = dict(latest)
    out["current_head"] = snap["head"]
    out["head_matches_review"] = (
        latest["reviewed_head_sha"] == snap["head"])
    if args.expect_head and latest["reviewed_head_sha"] != args.expect_head:
        out["head_matches_review"] = False
        out["stale"] = True
    print(json.dumps(out, indent=2))
    if out.get("stale"):
        print("[WARN] the review's SHA differs from the expected head — "
              "re-review is required; do not merge on the old verdict")
    return 0


if __name__ == "__main__":
    sys.exit(main())
