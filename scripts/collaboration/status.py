#!/usr/bin/env python3
"""status.py — engineering status summary (read-only).

Rework (REWORK-01 R6):
- distinguishes NETWORK-FAIL from Issues-disabled (a failed API call is
  never conflated with `has_issues:false`, and never reported as success);
- unmerged work is derived FROM THE REPO (branches ahead of main, by
  object ancestry), not a hardcoded list — no task is assumed accepted
  merely for being unmerged (labels, when Issues exist, are the only
  `status:*` source);
- PR read failures are reported as errors, never as "empty".

Exit codes: 0 ok / 1 capability warning / 2 environment failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitmeta  # noqa: E402


def issues_capability() -> tuple[bool | None, str | None]:
    """(enabled?, error?) — None+error means the CHECK itself failed."""
    p = gitmeta.gh(["api", f"repos/{gitmeta.REPO_SLUG}", "--jq", ".has_issues"],
                   timeout=25)
    if p.returncode != 0:
        return None, "API call failed — cannot determine Issues state (network?)"
    val = (p.stdout or "").strip().lower()
    if val == "true":
        return True, None
    if val == "false":
        return False, None
    return None, f"unexpected has_issues payload: {val[:40]!r}"


def list_issues() -> tuple[list[dict] | None, str | None]:
    p = gitmeta.gh(["issue", "list", "-R", gitmeta.REPO_SLUG, "--state", "all",
                    "--limit", "50", "--json",
                    "number,title,state,labels"], timeout=25)
    if p.returncode != 0:
        return None, "issue list read failed (network/auth)"
    return json.loads(p.stdout or "[]"), None


def list_prs() -> tuple[list[dict] | None, str | None]:
    p = gitmeta.gh(["pr", "list", "-R", gitmeta.REPO_SLUG, "--state", "all",
                    "--limit", "20", "--json", "number,title,state"], timeout=25)
    if p.returncode != 0:
        return None, "pr list read failed (network/auth) — NOT empty"
    try:
        parsed = json.loads(p.stdout or "[]")
    except json.JSONDecodeError:
        return None, "pr list payload not JSON — NOT empty"
    if not isinstance(parsed, list):
        return None, "pr list payload not a list — NOT empty"
    return parsed, None


def unmerged_branches() -> list[dict]:
    """Branches with commits not in main — derived from the repo objects.
    Labeled accepted/merged ONLY via issue labels (none here); an unmerged
    branch is reported as 'unmerged', never as accepted."""
    out: list[dict] = []
    p = gitmeta.git(["for-each-ref", "--format=%(refname:short)",
                     "refs/heads/task"])
    if p.returncode != 0:
        return out
    for branch in (p.stdout or "").splitlines():
        branch = branch.strip()
        if not branch or branch == "main":
            continue
        cnt = gitmeta.git(["rev-list", "--count", f"main..{branch}"])
        if cnt.returncode != 0:
            continue
        try:
            n = int((cnt.stdout or "0").strip())
        except ValueError:
            continue
        if n > 0:
            sha = gitmeta.git(["rev-parse", branch])
            out.append({
                "branch": branch,
                "ahead_of_main": n,
                "head": (sha.stdout or "").strip() or None,
                "note": "commits not in main (unmerged); any accept/merge "
                        "decision lives in issue labels/Gate Review only",
            })
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args()

    snap = gitmeta.snapshot()
    report: dict = {"snapshot": snap}
    warn = 0
    fail = 0

    issues_on, err = issues_capability()
    if err is not None:
        report["issues_state"] = "unknown"
        report["issues_error"] = err
        fail += 1
    elif issues_on:
        report["issues_enabled"] = True
        issues, ierr = list_issues()
        if ierr is not None:
            report["issues_error"] = ierr
            fail += 1
        else:
            report["issues"] = issues
    else:
        report["issues_enabled"] = False
        report["issues_note"] = ("Issues disabled on this fork — task "
                                  "status lives in task branches + "
                                  "docs/engineering/PROJECT_STATE.md")
        warn += 1

    prs, prerr = list_prs()
    if prerr is not None:
        report["prs_error"] = prerr
        fail += 1
    else:
        report["prs"] = prs

    report["unmerged_branches"] = unmerged_branches()

    if args.json:
        print(json.dumps(report, indent=2))
        if fail:
            return 2
        if warn:
            return 1
        return 0
    print("== Dimos-VLN engineering status ==")
    print(f"branch: {snap['branch']} @ {snap['head'][:12]}")
    print(f"main local == origin: {snap['main_synced']}")
    if err is not None:
        print(f"issues: UNKNOWN — {err}")
    else:
        print(f"issues: {'enabled' if issues_on else 'DISABLED (user action requested)'}")
    print(f"prs: {len(prs) if isinstance(prs, list) else 'READ FAILED'}")
    for b in report["unmerged_branches"]:
        print(f"unmerged: {b['branch']} (+{b['ahead_of_main']}, head "
              f"{(b['head'] or '')[:10]}) — awaiting Gate Review/decision")
    if fail:
        return 2
    if warn:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
