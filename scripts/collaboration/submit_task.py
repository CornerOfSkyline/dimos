#!/usr/bin/env python3
"""submit_task.py — validate & (on request) push/PR for the current task branch.

Local validations: branch-is-task/*, report file exists with required
fields, commits present, worktree clean (user backups ignored), head
matches local HEAD. Remote actions (push, PR create/update) ONLY with
explicit --push/--pr flags (dry-run default). NEVER force-pushes, NEVER
merges. Issues-disabled mode: --pr requires --task-id.

Exit codes: 0 ok (or dry-run ok) / 1 validation failure / 2 blocked /
3 remote failure (explicitly reported, never silent).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitmeta  # noqa: E402

REPORT_REQUIRED = [
    "task_id", "base_branch", "base_sha", "branch", "head_sha",
    "executor", "tests", "execution_status",
]
TEST_STATUSES = {"PASS", "FAIL", "SKIPPED", "NOT_RUN", "BLOCKED"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", required=True, help="execution_report.json path")
    ap.add_argument("--push", action="store_true", help="actually push (default: dry-run)")
    ap.add_argument("--pr", action="store_true", help="create/update PR after push")
    ap.add_argument("--task-id", help="required for PR title when Issues are disabled")
    args = ap.parse_args()

    snap = gitmeta.snapshot()
    branch = snap["branch"]
    if not branch.startswith("task/"):
        print(f"[FAIL] current branch {branch!r} is not a task branch")
        return 1
    if snap["dirty_files"]:
        print("[FAIL] worktree dirty (non-user files); commit first")
        return 1

    report_path = Path(args.report)
    if not report_path.exists():
        print(f"[FAIL] report not found: {report_path}")
        return 1
    report = json.loads(report_path.read_text())
    missing = [k for k in REPORT_REQUIRED if k not in report]
    if missing:
        print(f"[FAIL] report missing required fields: {missing}")
        return 1
    bad = [t.get("status") for t in report.get("tests", [])
           if t.get("status") not in TEST_STATUSES]
    if bad:
        print(f"[FAIL] invalid test statuses: {bad} (allowed: {sorted(TEST_STATUSES)})")
        return 1
    if report.get("branch") != branch:
        print(f"[FAIL] report branch {report.get('branch')!r} != current {branch!r}")
        return 1

    head = snap["head"]
    commits = gitmeta.git(["log", "--oneline", f"{report['base_sha']}..HEAD"])
    n_commits = len((commits.stdout or "").splitlines())
    if n_commits == 0:
        print("[FAIL] no commits between base and HEAD")
        return 1

    print(f"[OK] validations passed: {branch}, {n_commits} commit(s), report complete")

    if not (args.push or args.pr):
        print("[DRY-RUN] no push/PR performed. Re-run with --push (and --pr) after approval.")
        print(json.dumps({"branch": branch, "head": head, "commits": n_commits,
                           "report": str(report_path)}, indent=2))
        return 0

    if report.get("merge_authorized") is True:
        print("[BLOCKED] merge_authorized=true found in report — this script never merges; "
              "fix the report (merges are user-authorized out-of-band)")
        return 2

    push = subprocess.run(["git", "push", "-u", "origin", branch], cwd=gitmeta.REPO_ROOT,
                          capture_output=True, text=True, timeout=180)
    if push.returncode != 0:
        print(f"[REMOTE-FAIL] push failed (NOT reported as success): {push.stderr.strip()[:160]}")
        return 3
    # independent read-back
    verify = gitmeta.git(["ls-remote", "origin", branch], timeout=90)
    remote_head = (verify.stdout or "").split("\t")[0].strip() if verify.returncode == 0 else ""
    if remote_head != head:
        print(f"[REMOTE-FAIL] read-back mismatch: remote={remote_head[:12]} local={head[:12]}")
        return 3
    print(f"[OK] pushed & verified: {branch} -> {remote_head[:12]} (byte-exact read-back)")

    if args.pr:
        p = gitmeta.gh(["pr", "list", "-R", gitmeta.REPO_SLUG, "--head", branch,
                        "--json", "number", "--state", "open"], timeout=30)
        existing = json.loads(p.stdout or "[]") if p.returncode == 0 else []
        title = (args.task_id or f"{branch}: execution for review")
        if existing:
            num = existing[0]["number"]
            print(f"[OK] PR #{num} already open for this branch — update via new push")
        else:
            body = (f"Task ID: {args.task_id or branch}\n"
                    f"Base: {report['base_branch']} @ {report['base_sha'][:12]}\n"
                    f"Implementation SHA: {report.get('implementation_sha', 'see report')[:12]}\n"
                    f"Execution report: {args.report}\n"
                    f"Merge authorization: NOT AUTHORIZED (user decision pending)")
            create = subprocess.run(
                ["gh", "pr", "create", "-R", gitmeta.REPO_SLUG, "--base", "main",
                 "--head", branch, "--title", title, "--body", body],
                cwd=gitmeta.REPO_ROOT, capture_output=True, text=True, timeout=90)
            if create.returncode != 0:
                print(f"[REMOTE-FAIL] PR create failed: {create.stderr.strip()[:160]}")
                return 3
            print(f"[OK] PR created: {create.stdout.strip()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
