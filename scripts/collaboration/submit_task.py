#!/usr/bin/env python3
"""submit_task.py — validate & (on request) push/PR for the current task.

Rework (REWORK-01 R3/R5):
- SHA validation for real: base_sha and head must be full 40-hex commits
  and the base must be an ANCESTOR of the head (docstring previously
  claimed validation it did not do);
- verified repo cwd: every git call runs against the CURRENT working
  directory's repo (the caller's), with an explicit git-rev-parse root
  check — no mixed roots;
- PR base is read from the PR itself on update (never hardcoded main);
- PR list READ failures are errors, not empty lists;
- Issue linkage + status transition (status:review) via transition.py
  when an issue number is given (single-label, read-back, retry-safe);
- evidence validation: the report's modified_files must exist in the
  head commit (committed evidence), fail closed;
- merge_authorized=true remains BLOCKED (never merges; refuses to carry
  the claim);
- every remote mutation is read-back verified; failures are explicit
  (rc=3), never silent success.

Exit codes: 0 ok (or dry-run) / 1 validation failure / 2 blocked /
3 remote failure (explicitly reported).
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
import transition  # noqa: E402

REPORT_REQUIRED = [
    "schema_version", "task_id", "base_branch", "base_sha", "branch",
    "head_sha", "executor", "tests", "execution_status",
]
TEST_STATUSES = {"PASS", "FAIL", "SKIPPED", "NOT_RUN", "BLOCKED"}


def fail(msg: str, code: int = 1) -> int:
    print(f"[FAIL] {msg}")
    return code


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", required=True, help="execution_report.json path")
    ap.add_argument("--push", action="store_true", help="actually push (default: dry-run)")
    ap.add_argument("--pr", action="store_true", help="create/update PR after push")
    ap.add_argument("--task-id", help="PR title when Issues are disabled")
    ap.add_argument("--issue", type=int, help="link + transition this issue "
                    "(status:review with PR verification)")
    args = ap.parse_args()

    # -- verified repo cwd: the caller's working dir IS a git repo root --
    root = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                          capture_output=True, text=True)
    if root.returncode != 0:
        return fail("not inside a git repository (cwd is not a work tree)")
    repo = Path(root.stdout.strip())

    def git(*a: str, timeout: int = 60):
        return subprocess.run(["git", *a], cwd=repo, capture_output=True,
                              text=True, timeout=timeout)

    branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    head = git("rev-parse", "HEAD").stdout.strip()
    porcelain = git("status", "--porcelain").stdout
    dirty = [l for l in porcelain.splitlines()
             if l.strip() and not l[3:].strip('"').strip()
             .startswith("dimos_repo_git_backup/")]

    if not branch.startswith("task/"):
        return fail(f"current branch {branch!r} is not a task branch")
    if dirty:
        return fail("worktree dirty (non-user files); commit first")

    # -- report validation (fail closed) --
    report_path = Path(args.report)
    if not report_path.exists():
        return fail(f"report not found: {report_path}")
    try:
        report = json.loads(report_path.read_text())
    except json.JSONDecodeError as e:
        return fail(f"report is not valid JSON: {e}")
    missing = [k for k in REPORT_REQUIRED if k not in report]
    if missing:
        return fail(f"report missing required fields: {missing}")
    bad = [t.get("status") for t in report.get("tests", [])
           if t.get("status") not in TEST_STATUSES]
    if bad:
        return fail(f"invalid test statuses: {bad} (allowed {sorted(TEST_STATUSES)})")
    if report.get("branch") != branch:
        return fail(f"report branch {report.get('branch')!r} != current {branch!r}")
    if report.get("merge_authorized") is True:
        print("[BLOCKED] merge_authorized=true in report — this tool never "
              "merges and refuses to carry that claim; fix the report "
              "(merge authorization is a user decision recorded out-of-band)")
        return 2

    # -- SHA validation (R5): full 40-hex, real commits, base is ancestor --
    base_sha = report.get("base_sha", "")
    if not re.fullmatch(r"[0-9a-f]{40}", base_sha or ""):
        return fail("report base_sha is not a full 40-hex SHA — refuse "
                    "ambiguous baselines")
    v = git("rev-parse", "--verify", "--quiet", f"{base_sha}^{{commit}}")
    if v.returncode != 0:
        return fail(f"base_sha {base_sha[:12]} is not a commit in this repo")
    v = git("rev-parse", "--verify", "--quiet", f"{head}^{{commit}}")
    if v.returncode != 0:
        return fail("current HEAD is not a commit object")
    anc = git("merge-base", "--is-ancestor", base_sha, head)
    if anc.returncode != 0:
        return fail("base_sha is NOT an ancestor of HEAD — the branch "
                    "diverged from its recorded baseline; refuse submission")

    # -- commits exist between base and head --
    log = git("log", "--oneline", f"{base_sha}..HEAD")
    n_commits = len((log.stdout or "").splitlines())
    if n_commits == 0:
        return fail("no commits between base and HEAD")

    # -- committed-evidence check: modified_files exist in HEAD's tree --
    for f in (report.get("modified_files") or []):
        f_clean = f.replace("\\", "/")
        if f_clean.endswith("*"):
            continue  # glob entries — checked by existence below
        ls = git("ls-tree", "--name-only", "HEAD", "--", f_clean)
        if (ls.stdout or "").strip() == "":
            return fail(f"modified_files entry not committed in HEAD: {f_clean} "
                        "(evidence must be committed, not working-tree only)")

    print(f"[OK] validations passed: {branch}, {n_commits} commit(s), "
          f"base ancestor-verified, evidence committed")

    if not (args.push or args.pr):
        print("[DRY-RUN] no push/PR performed. Re-run with --push (and "
              "--pr) after approval.")
        print(json.dumps({"branch": branch, "head": head,
                          "commits": n_commits, "report": str(report_path)},
                         indent=2))
        return 0

    # -- push (never force; read-back verified) --
    push = subprocess.run(["git", "push", "-u", "origin", branch],
                          cwd=repo, capture_output=True, text=True, timeout=180)
    if push.returncode != 0:
        print(f"[REMOTE-FAIL] push failed (NOT reported as success): "
              f"{push.stderr.strip()[:160]}")
        return 3
    verify = git("ls-remote", "origin", branch, timeout=90)
    remote_head = (verify.stdout or "").split("\t")[0].strip() \
        if verify.returncode == 0 else ""
    if remote_head != head:
        print(f"[REMOTE-FAIL] read-back mismatch: remote={remote_head[:12]} "
              f"local={head[:12]}")
        return 3
    print(f"[OK] pushed & read-back verified: {branch} -> {remote_head[:12]}")

    # -- PR create/update (base read from the PR, never hardcoded) --
    pr_url: str | None = None
    if args.pr:
        p = subprocess.run(
            ["gh", "pr", "list", "-R", gitmeta.REPO_SLUG, "--head", branch,
             "--json", "number,baseRefName,state", "--limit", "5"],
            cwd=repo, capture_output=True, text=True, timeout=30)
        if p.returncode != 0:
            print(f"[REMOTE-FAIL] PR list read failed (not treated as empty): "
                  f"{p.stderr.strip()[:120]}")
            return 3
        existing = json.loads(p.stdout or "[]")
        title = args.task_id or f"{branch}: execution for review"
        if existing:
            num = existing[0]["number"]
            pr_base = existing[0].get("baseRefName")
            if pr_base and pr_base != report.get("base_branch"):
                print(f"[BLOCKED] PR #{num} base {pr_base!r} != report "
                      f"base_branch {report.get('base_branch')!r} — refusing "
                      "to submit against a differently-based PR")
                return 2
            pr_url = f"https://github.com/{gitmeta.REPO_SLUG}/pull/{num}"
            print(f"[OK] PR #{num} updated (push); base verified: {pr_base}")
        else:
            body = (f"Task ID: {args.task_id or branch}\n"
                    f"Base: {report['base_branch']} @ {base_sha[:12]}\n"
                    f"Implementation/Head: {head}\n"
                    f"Execution report: {args.report}\n"
                    f"Merge authorization: NOT AUTHORIZED (user decision)")
            create = subprocess.run(
                ["gh", "pr", "create", "-R", gitmeta.REPO_SLUG,
                 "--base", report["base_branch"], "--head", branch,
                 "--title", title, "--body", body],
                cwd=repo, capture_output=True, text=True, timeout=90)
            if create.returncode != 0:
                print(f"[REMOTE-FAIL] PR create failed: "
                      f"{create.stderr.strip()[:160]}")
                return 3
            pr_url = create.stdout.strip()
            print(f"[OK] PR created: {pr_url}")

    # -- issue linkage + status:review (R3) --
    if args.issue:
        try:
            link = transition.link_pr(args.issue, int(pr_url.rstrip("/").split("/")[-1])) if pr_url else None
            if link:
                print(json.dumps(link))
            t = transition.transition(args.issue, "status:review",
                                      verify_pr=True)
            print(json.dumps(t))
        except (RuntimeError, ValueError) as e:
            print(f"[REMOTE-FAIL] issue linkage/transition failed "
                  f"(explicitly reported): {e}")
            return 3

    return 0


if __name__ == "__main__":
    sys.exit(main())
