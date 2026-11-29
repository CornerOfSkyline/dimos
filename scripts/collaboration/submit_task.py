#!/usr/bin/env python3
"""submit_task.py — validate & (on request) push/PR for the current task.

REWORK-02 (review comment 7255006293, R5 fixes):
- `implementation_sha` is REQUIRED (was missing from REPORT_REQUIRED);
  must be a full 40-hex commit and an ancestor of HEAD.
- `head_sha` must be a full 40-hex SHA AND consistent with the current
  HEAD: either equal to it, or equal to HEAD~1 when the only difference
  between them is report/evidence files (the documented convention: a
  report cannot contain its own commit SHA, so the final report-only
  commit is exempt — see REPORT_SCHEMA.md).
- Committed-evidence checks: the report file ITSELF, every artifacts[]
  entry, and every modified_files entry must exist in HEAD's tree;
  glob entries are expanded and must match >= 1 path (previously all
  '*' entries were skipped).
- Issue transition binds the EXACT PR number and the task branch
  (transition.transition(..., pr=N, branch=...)).
- Fail closed everywhere: read failures are errors, never empty.

Exit codes: 0 ok (or dry-run) / 1 validation failure / 2 blocked /
3 remote failure (explicitly reported).
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitmeta  # noqa: E402
import transition  # noqa: E402
from validate_report import is_evidence_path  # noqa: E402

REPORT_REQUIRED = [
    "schema_version", "task_id", "base_branch", "base_sha",
    "implementation_sha", "branch", "head_sha", "executor", "tests",
    "execution_status",
]
TEST_STATUSES = {"PASS", "FAIL", "SKIPPED", "NOT_RUN", "BLOCKED"}
EXECUTION_STATUSES = {"REVIEW_READY", "PARTIAL", "BLOCKED"}
_FULL_SHA = re.compile(r"[0-9a-f]{40}")
# REWORK-03 R5C: the report-commit exemption is NARROW — only the
# COLLAB-00 evidence subtree or the submitted report file itself; the
# predicate is shared with validate_report.py (CI).


def fail(msg: str, code: int = 1) -> int:
    print(f"[FAIL] {msg}")
    return code


def _tree_has(repo: Path, path: str) -> bool:
    """Does HEAD's tree contain this exact path?"""
    p = subprocess.run(["git", "ls-tree", "--name-only", "HEAD", "--", path],
                       cwd=repo, capture_output=True, text=True)
    return (p.stdout or "").strip() != ""


def _glob_in_tree(repo: Path, pattern: str) -> list[str]:
    """All HEAD-tree paths matching a glob pattern (path-aware fnmatch)."""
    p = subprocess.run(["git", "ls-tree", "-r", "--name-only", "HEAD"],
                       cwd=repo, capture_output=True, text=True)
    return [l for l in (p.stdout or "").splitlines()
            if fnmatch(l, pattern)]


def _paths_between(repo: Path, frm: str, to: str) -> list[str]:
    p = subprocess.run(["git", "diff", "--name-only", frm, to],
                       cwd=repo, capture_output=True, text=True)
    return [l for l in (p.stdout or "").splitlines() if l.strip()]


def _push_branch(repo: Path, branch: str,
                 timeout: int = 180) -> tuple[bool, str]:
    """Push (never force). SMOKE-01: a hung/flaky network must produce the
    explicit REMOTE-FAIL contract, never an uncaught TimeoutExpired."""
    try:
        p = subprocess.run(["git", "push", "-u", "origin", branch],
                           cwd=repo, capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"push timed out after {timeout}s"
    if p.returncode != 0:
        return False, (p.stderr or "").strip()[:160]
    return True, ""


def _head_consistent(repo: Path, head_sha: str,
                     report_rel: str | None = None) -> tuple[bool, str]:
    """head_sha vs current HEAD: equal, or the documented report-commit
    exemption (head_sha == HEAD~1 and the diff touches ONLY the COLLAB-00
    evidence subtree or the report file itself — REWORK-03 R5C)."""
    cur = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    if head_sha == cur:
        return True, "head_sha == current HEAD"
    parent = subprocess.run(["git", "rev-parse", "--verify", "--quiet",
                             "HEAD~1"], cwd=repo, capture_output=True,
                            text=True)
    if parent.returncode == 0 and parent.stdout.strip() == head_sha:
        paths = _paths_between(repo, head_sha, cur)
        rogue = [p for p in paths if not is_evidence_path(p, report_rel)]
        if not rogue:
            return True, ("head_sha == HEAD~1 and the trailing commit is "
                         "report/evidence-only (narrowed exemption)")
        return False, (f"head_sha == HEAD~1 but the trailing commit changes "
                      f"non-evidence files: {rogue[:3]} — only "
                      "artifacts/collaboration/vln-collab-00/ and the "
                      "report file may be exempt")
    return False, (f"head_sha {head_sha[:12]} is neither the current HEAD "
                   f"({cur[:12]}) nor HEAD~1 under the report-commit "
                   "convention")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", required=True, help="execution_report.json path")
    ap.add_argument("--push", action="store_true", help="actually push (default: dry-run)")
    ap.add_argument("--pr", action="store_true", help="create/update PR after push")
    ap.add_argument("--task-id", help="PR title when Issues are disabled")
    ap.add_argument("--issue", type=int, help="link + transition this issue "
                    "(status:review bound to the PR and this branch)")
    args = ap.parse_args()

    # -- verified repo cwd: the caller's working dir IS a git work tree --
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
             if l.strip() and not gitmeta.is_user_backup(l[3:])]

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
    if report.get("execution_status") not in EXECUTION_STATUSES:
        return fail(f"invalid execution_status: "
                    f"{report.get('execution_status')!r} "
                    f"(allowed {sorted(EXECUTION_STATUSES)})")
    if report.get("branch") != branch:
        return fail(f"report branch {report.get('branch')!r} != current {branch!r}")
    if report.get("merge_authorized") is True:
        print("[BLOCKED] merge_authorized=true in report — this tool never "
              "merges and refuses to carry that claim")
        return 2

    # -- SHA validation (R5): full 40-hex, real commits, ancestry --
    base_sha = report.get("base_sha", "")
    if not _FULL_SHA.fullmatch(base_sha or ""):
        return fail("report base_sha is not a full 40-hex SHA — refuse "
                    "ambiguous baselines")
    impl_sha = report.get("implementation_sha", "")
    if not _FULL_SHA.fullmatch(impl_sha or ""):
        return fail("report implementation_sha is not a full 40-hex SHA")
    head_sha = report.get("head_sha", "")
    if not _FULL_SHA.fullmatch(head_sha or ""):
        return fail("report head_sha is not a full 40-hex SHA")
    for name, sha in (("base_sha", base_sha), ("implementation_sha", impl_sha),
                      ("head_sha", head_sha)):
        v = git("rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}")
        if v.returncode != 0:
            return fail(f"{name} {sha[:12]} is not a commit in this repo")
    anc = git("merge-base", "--is-ancestor", base_sha, head)
    if anc.returncode != 0:
        return fail("base_sha is NOT an ancestor of HEAD — the branch "
                    "diverged from its recorded baseline; refuse submission")
    anc = git("merge-base", "--is-ancestor", impl_sha, head)
    if anc.returncode != 0:
        return fail("implementation_sha is NOT an ancestor of HEAD — the "
                    "report does not describe the submitted history")

    # -- head_sha consistency with the current repo HEAD (R5.2/R5C) --
    rp = report_path.resolve()
    try:
        rel_report = str(rp.relative_to(repo.resolve()))
    except ValueError:
        rel_report = None  # handled right below by the committed check
    consistent, why = _head_consistent(repo, head_sha, rel_report)
    if not consistent:
        return fail(f"report head_sha inconsistent with current HEAD: {why}")

    # -- commits exist between base and head --
    log = git("log", "--oneline", f"{base_sha}..HEAD")
    n_commits = len((log.stdout or "").splitlines())
    if n_commits == 0:
        return fail("no commits between base and HEAD")

    # -- committed evidence (R5.2): report file itself, artifacts, globs --
    if rel_report is None:
        return fail(f"the report file must live INSIDE the repository "
                    f"(got {report_path}; repo {repo}) — evidence must be "
                    "committed")
    if not _tree_has(repo, rel_report):
        return fail(f"the report file itself is not committed in HEAD: "
                    f"{rel_report} (evidence must be committed, not "
                    "working-tree only)")
    for entry in (report.get("artifacts") or []):
        e = str(entry).replace("\\", "/")
        if "*" in e:
            if not _glob_in_tree(repo, e):
                return fail(f"artifacts glob matched nothing in HEAD: {e}")
        elif not _tree_has(repo, e):
            return fail(f"artifacts entry not committed in HEAD: {e}")
    for entry in (report.get("modified_files") or []):
        e = str(entry).replace("\\", "/")
        if "*" in e:
            # globs are no longer skipped (R5.2): must match >= 1 path
            if not _glob_in_tree(repo, e):
                return fail(f"modified_files glob matched nothing in HEAD: {e}")
        elif e and not _tree_has(repo, e):
            return fail(f"modified_files entry not committed in HEAD: {e}")

    print(f"[OK] validations passed: {branch}, {n_commits} commit(s), "
          f"base+implementation ancestry verified, head consistent "
          f"({why}), evidence committed")

    if not (args.push or args.pr):
        print("[DRY-RUN] no push/PR performed. Re-run with --push (and "
              "--pr) after approval.")
        print(json.dumps({"branch": branch, "head": head,
                          "commits": n_commits, "report": str(report_path)},
                         indent=2))
        return 0

    # -- push (never force; read-back verified) --
    ok, detail = _push_branch(repo, branch)
    if not ok:
        print(f"[REMOTE-FAIL] push failed (NOT reported as success): "
              f"{detail}")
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
    pr_number: int | None = None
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
            pr_number = existing[0]["number"]
            pr_base = existing[0].get("baseRefName")
            if pr_base and pr_base != report.get("base_branch"):
                print(f"[BLOCKED] PR #{pr_number} base {pr_base!r} != report "
                      f"base_branch {report.get('base_branch')!r} — refusing "
                      "to submit against a differently-based PR")
                return 2
            pr_url = (f"https://github.com/{gitmeta.REPO_SLUG}"
                      f"/pull/{pr_number}")
            print(f"[OK] PR #{pr_number} updated (push); base verified: {pr_base}")
        else:
            body = (f"Task ID: {args.task_id or branch}\n"
                    f"Base: {report['base_branch']} @ {base_sha[:12]}\n"
                    f"Implementation: {impl_sha}\n"
                    f"Head: {head}\n"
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
            m = re.search(r"/pull/(\d+)", pr_url)
            if m:
                pr_number = int(m.group(1))
            print(f"[OK] PR created: {pr_url}")

    # -- issue linkage + status:review bound to the exact PR + branch (R3.4) --
    if args.issue:
        try:
            if pr_number is None:
                raise RuntimeError("no PR number known — status:review "
                                   "requires the bound PR; pass --pr")
            link = transition.link_pr(args.issue, pr_number)
            print(json.dumps(link))
            t = transition.transition(args.issue, "status:review",
                                      verify_pr=True, pr=pr_number,
                                      branch=branch)
            print(json.dumps(t))
        except (RuntimeError, ValueError) as e:
            print(f"[REMOTE-FAIL] issue linkage/transition failed "
                  f"(explicitly reported): {e}")
            return 3

    return 0


if __name__ == "__main__":
    sys.exit(main())
