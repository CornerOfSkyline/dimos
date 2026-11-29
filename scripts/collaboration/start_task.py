#!/usr/bin/env python3
"""start_task.py — validate an issue & prepare a task branch (local only).

Checks: issue exists + allowed state, base SHA exists on remote, clean
worktree, then creates/switches to task/<slug>. NO push, NO PR, NO
merge — pure local preparation. Issues-disabled graceful mode: with
--allow-no-issues, the local checks still run (branch, baseline, remote
SHA existence).

Exit codes: 0 prepared / 1 check failure / 2 blocked (needs decision).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitmeta  # noqa: E402

ALLOWED_ISSUE_STATES = ("OPEN",)


def slugify(task_id: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", task_id.lower()).strip("-")
    return f"task/{s}" if s else ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("issue", nargs="?", type=int, help="issue number")
    ap.add_argument("--task-id", help="explicit task id when issue unavailable")
    ap.add_argument("--base-branch", default="main")
    ap.add_argument("--base-sha", help="required without an issue (from the task text)")
    ap.add_argument("--allow-no-issues", action="store_true",
                    help="proceed locally when GitHub Issues are disabled")
    args = ap.parse_args()

    blocked: list[str] = []
    warns: list[str] = []

    p = gitmeta.gh(["api", f"repos/{gitmeta.REPO_SLUG}", "--jq", ".has_issues"], timeout=25)
    issues_on = p.returncode == 0 and (p.stdout or "").strip().lower() == "true"

    issue = None
    if issues_on and args.issue:
        p = gitmeta.gh(["issue", "view", str(args.issue), "-R", gitmeta.REPO_SLUG,
                        "--json", "number,title,state,labels,body"], timeout=25)
        if p.returncode != 0:
            print(f"[FAIL] issue read failed: {(p.stderr or '')[:120]}")
            return 1
        issue = json.loads(p.stdout or "{}")
        if issue.get("state") not in ALLOWED_ISSUE_STATES:
            print(f"[BLOCKED] issue #{args.issue} state={issue.get('state')} not executable")
            return 2
        labels = [l.get("name", "") for l in issue.get("labels", [])]
        if any(n in labels for n in ("status:accepted", "status:merged")):
            print("[BLOCKED] issue already accepted/merged — no re-execution")
            return 2
        body = issue.get("body", "") or ""
        m = re.search(r"Base commit SHA.*?`?([0-9a-f]{40})`?", body, re.I)
        if m:
            args.base_sha = args.base_sha or m.group(1)
        m2 = re.search(r"Task ID[:\s]+`?([A-Za-z0-9\-]+)`?", body, re.I)
        if m2:
            args.task_id = args.task_id or m2.group(1)
    elif not issues_on:
        if not (args.task_id and args.base_sha):
            print("[BLOCKED] Issues disabled AND --task-id/--base-sha missing; "
                  "provide both from the task text (or enable Issues)")
            return 2
        warns.append("Issues disabled — running local checks only")

    task_id = args.task_id or (f"issue-{args.issue}" if args.issue else "")
    branch = slugify(task_id)
    if not branch:
        print("[FAIL] no task id derivable")
        return 1

    snap = gitmeta.snapshot()
    if snap["dirty_files"]:
        print("[BLOCKED] worktree has uncommitted non-user files; commit/stash first "
              "(user untracked backups are ignored by this check)")
        return 2

    base_sha = args.base_sha
    if base_sha:
        got = gitmeta.git(["rev-parse", "--verify", f"{base_sha}^{{commit}}"])
        if got.returncode != 0:
            print(f"[BLOCKED] base SHA {base_sha[:12]} not present locally; run fetch "
                  "or verify the issue's baseline")
            return 2
    else:
        got = gitmeta.git(["rev-parse", "--verify", f"{args.base_branch}^{{commit}}"])
        base_sha = (got.stdout or "").strip()
        warns.append("base SHA not given; using local base-branch HEAD")

    br = gitmeta.git(["rev-parse", "--verify", "--quiet", branch])
    if br.returncode == 0:
        print(f"[OK] branch {branch} exists — switching (resume mode)")
        sw = gitmeta.git(["checkout", branch])
        if sw.returncode != 0:
            print(f"[FAIL] checkout failed: {sw.stderr[:120]}")
            return 1
    else:
        created = gitmeta.git(["checkout", "-b", branch, base_sha])
        if created.returncode != 0:
            print(f"[FAIL] branch creation failed: {created.stderr[:120]}")
            return 1
        print(f"[OK] created {branch} from {base_sha[:12]}")

    out = {
        "branch": branch,
        "base_branch": args.base_branch,
        "base_sha": base_sha,
        "issue": args.issue,
        "issue_read": bool(issue),
        "warnings": warns,
        "next": "implement within scope; no push/PR/merge from this script",
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
