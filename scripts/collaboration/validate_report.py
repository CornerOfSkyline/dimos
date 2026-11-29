#!/usr/bin/env python3
"""validate_report.py — strict execution-report validation (CI gate).

REWORK-03 (review comment 7256050140, R5):
- SHA SEMANTICS: base_sha = task baseline; implementation_sha = the last
  REAL code/config/test content commit; head_sha = the implementation/
  evidence commit the report describes (report-commit convention: a
  report cannot contain its own commit SHA). The actual PR head is read
  by CI and checked against head_sha.
- GIT OBJECT CHECKS: all three SHAs must resolve to real commits; base
  must be an ancestor of implementation_sha; implementation_sha must be
  an ancestor of head_sha; implementation_sha must NOT be a report-only
  commit (its diff must touch at least one non-evidence path).
- NARROWED EXEMPTION: a trailing report commit may only change the
  COLLAB-00 evidence subtree (artifacts/collaboration/vln-collab-00/)
  or the submitted report file itself — NOT arbitrary docs/ or
  artifacts/ paths.
- MANDATORY EVIDENCE CONTRACT: `artifacts` must exist, be a non-empty
  list, every entry must exist in the committed tree (globs must match
  >= 1 path), and the report file itself must be committed.
- merge_authorized must be false/absent.

Exit codes: 0 valid / 1 invalid (per-finding report) / 2 usage.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

REQUIRED = [
    "schema_version", "task_id", "base_branch", "base_sha",
    "implementation_sha", "branch", "head_sha", "executor", "tests",
    "execution_status", "artifacts",
]
TEST_STATUSES = {"PASS", "FAIL", "SKIPPED", "NOT_RUN", "BLOCKED"}
EXECUTION_STATUSES = {"REVIEW_READY", "PARTIAL", "BLOCKED"}
_FULL_SHA = re.compile(r"[0-9a-f]{40}")

# REWORK-05 (SMOKE-01): the report-commit exemption is TASK-SCOPED — a
# trailing report/evidence commit may touch only the report file itself
# and files inside the report's OWN task evidence directory. Another
# task's evidence and all other docs/artifacts paths are NOT exempt.
def is_evidence_path(path: str, report_rel: str | None = None) -> bool:
    p = str(path).replace("\\", "/")
    if report_rel is None:
        return False
    rp = str(report_rel).replace("\\", "/")
    if p == rp:
        return True
    if "/" not in rp:
        return False
    task_dir = rp.rsplit("/", 1)[0] + "/"
    return p.startswith(task_dir)


def _git(args: list[str], cwd: Path) -> str:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                       text=True, timeout=30)
    return (p.stdout or "").strip() if p.returncode == 0 else ""


def _is_commit(repo: Path, sha: str) -> bool:
    p = subprocess.run(["git", "rev-parse", "--verify", "--quiet",
                        f"{sha}^{{commit}}"], cwd=repo, capture_output=True,
                       text=True, timeout=30)
    return p.returncode == 0 and bool((p.stdout or "").strip())


def _is_ancestor(repo: Path, a: str, b: str) -> bool:
    p = subprocess.run(["git", "merge-base", "--is-ancestor", a, b],
                       cwd=repo, capture_output=True, text=True, timeout=30)
    return p.returncode == 0


def validate(report: dict, repo: Path, tree_paths: set[str] | None,
             pr_head: str | None,
             report_path: str | None = None,
             bound_mode: bool = False) -> list[str]:
    """All findings (empty list == valid).

    repo: the git repository. tree_paths: paths in the current tree
    (git ls-tree of the checked-out head); None disables the tree-based
    evidence checks. pr_head: the ACTUAL PR head SHA (CI). report_path:
    the repo-relative path of the submitted report file."""
    errs: list[str] = []

    missing = [k for k in REQUIRED if k not in report]
    if missing:
        errs.append(f"missing required fields: {missing}")

    # -- SHA formats ------------------------------------------------------
    shas: dict[str, str] = {}
    for key in ("base_sha", "implementation_sha", "head_sha"):
        val = report.get(key, "")
        if not isinstance(val, str) or not _FULL_SHA.fullmatch(val):
            errs.append(f"{key} is not a full 40-hex SHA: {str(val)[:60]!r}")
        else:
            shas[key] = val

    # -- test / status enums ---------------------------------------------
    bad = [t.get("status") for t in report.get("tests", [])
           if t.get("status") not in TEST_STATUSES]
    if bad:
        errs.append(f"invalid test statuses: {bad}")

    if report.get("execution_status") not in EXECUTION_STATUSES:
        errs.append(f"execution_status {report.get('execution_status')!r} "
                    f"not in {sorted(EXECUTION_STATUSES)}")

    if report.get("merge_authorized") is True:
        errs.append("merge_authorized=true — merge authorization is a user "
                    "decision recorded out-of-band; a report never carries "
                    "it as true")

    # -- REWORK-03 R5D: mandatory, non-empty artifacts --------------------
    arts = report.get("artifacts")
    if not isinstance(arts, list) or not arts:
        errs.append("artifacts must be a non-empty list of committed "
                    "evidence paths (the evidence contract is mandatory)")

    # -- REWORK-03 R5B: real git objects + ancestry -----------------------
    for key, sha in shas.items():
        if not _is_commit(repo, sha):
            errs.append(f"{key} {sha[:12]} is not a commit in this "
                        "repository (object does not exist)")
    base, impl, head_sha = (shas.get("base_sha"), shas.get("implementation_sha"),
                            shas.get("head_sha"))
    if base and impl and _is_commit(repo, base) and _is_commit(repo, impl):
        if not _is_ancestor(repo, base, impl):
            errs.append(f"base_sha {base[:12]} is not an ancestor of "
                        f"implementation_sha {impl[:12]}")
    if impl and head_sha and _is_commit(repo, impl) \
            and _is_commit(repo, head_sha):
        if not _is_ancestor(repo, impl, head_sha):
            errs.append(f"implementation_sha {impl[:12]} is not an ancestor "
                        f"of head_sha {head_sha[:12]}")

    # implementation_sha must be a REAL content commit (REWORK-03 review
    # R5): the diff inspection is fail-closed — a git failure is NOT
    # skipped, and an EMPTY commit is explicitly rejected.
    if impl and _is_commit(repo, impl):
        dp = subprocess.run(["git", "diff", "--name-only", f"{impl}^", impl],
                            cwd=repo, capture_output=True, text=True,
                            timeout=30)
        if dp.returncode != 0:
            errs.append(
                f"cannot inspect the implementation_sha {impl[:12]} diff "
                f"(git rc={dp.returncode}: "
                f"{(dp.stderr or '').strip()[:100]}) — an uninspectable "
                "implementation cannot be accepted (failing closed)")
        else:
            paths = [x for x in (dp.stdout or "").splitlines() if x.strip()]
            if not paths:
                errs.append(
                    f"implementation_sha {impl[:12]} is an EMPTY commit "
                    "(no content changes) — implementation_sha must "
                    "identify a real code/config/test content commit")
            elif all(is_evidence_path(x, report_path) for x in paths):
                errs.append(
                    f"implementation_sha {impl[:12]} is a report-only "
                    "commit (its diff touches only evidence paths) — "
                    "implementation_sha must identify a real code/config/"
                    "test content commit")

    # -- REWORK-03 R5D: committed evidence in the tree --------------------
    if tree_paths is not None:
        if isinstance(arts, list):
            for entry in arts:
                e = str(entry).replace("\\", "/")
                if "*" in e:
                    if not any(fnmatch(p, e) for p in tree_paths):
                        errs.append(f"artifacts glob matched nothing in the "
                                    f"tree: {e}")
                elif e and e not in tree_paths:
                    errs.append(f"artifacts entry not in the tree: {e}")
        if report_path is not None:
            rp = str(report_path).replace("\\", "/")
            if rp not in tree_paths:
                errs.append(f"the report file itself is not committed in "
                            f"the checkout: {rp}")

    # -- head consistency vs the ACTUAL head (report-commit convention) ---
    # bound_mode: a HISTORICAL report is checked against its own recorded
    # head only (existence/ancestry/evidence above) — it must never be
    # compared with an unrelated PR head (REWORK-05 SMOKE-01 D4).
    if head_sha and _FULL_SHA.fullmatch(head_sha) and not bound_mode:
        cur = pr_head or _git(["rev-parse", "HEAD"], repo)
        if cur:
            if head_sha == cur:
                pass  # exact match with the actual head
            else:
                parent = _git(["rev-parse", "--verify", "--quiet",
                               f"{cur}^"], repo)
                if parent != head_sha:
                    errs.append(
                        f"head_sha {head_sha[:12]} is neither the actual "
                        f"{'PR' if pr_head else 'repo'} head "
                        f"({cur[:12]}) nor its parent")
                else:
                    diff = _git(["diff", "--name-only", head_sha, cur], repo)
                    rogue = [p for p in diff.splitlines()
                             if p.strip()
                             and not is_evidence_path(p, report_path)]
                    if rogue:
                        errs.append(
                            f"head_sha == parent of the actual head but the "
                            f"trailing commit changes non-report/non-"
                            f"evidence paths: {rogue[:3]} (only the report "
                            "file and its own task evidence directory may "
                            "be exempt)")
        else:
            errs.append("cannot determine the actual head (git failed) — "
                        "consistency check not performed, failing closed")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("reports", nargs="+", help="execution_report.json paths")
    ap.add_argument("--pr-head", default=None,
                    help="the ACTUAL PR head SHA (CI: github.event."
                         "pull_request.head.sha)")
    args = ap.parse_args()

    repo_root = _git(["rev-parse", "--show-toplevel"], Path.cwd())
    if not repo_root:
        print("[FAIL] not inside a git repository")
        return 2
    repo = Path(repo_root)
    tree_paths = {p for p in _git(["ls-tree", "-r", "--name-only", "HEAD"],
                                  repo).splitlines() if p.strip()}

    any_bad = False
    for path in args.reports:
        p = Path(path)
        if not p.exists():
            print(f"[FAIL] {path}: file not found")
            any_bad = True
            continue
        try:
            report = json.loads(p.read_text())
        except json.JSONDecodeError as e:
            print(f"[FAIL] {path}: not valid JSON: {e}")
            any_bad = True
            continue
        try:
            rel = str(p.resolve().relative_to(repo.resolve()))
        except ValueError:
            print(f"[FAIL] {path}: report must live inside the repository")
            any_bad = True
            continue
        errs = validate(report, repo, tree_paths, args.pr_head,
                        report_path=rel)
        if errs:
            any_bad = True
            for e in errs:
                print(f"[FAIL] {path}: {e}")
        else:
            print(f"[OK] {path}: strict schema + git-object/ancestry + "
                  "evidence + head-consistency valid")
    return 1 if any_bad else 0


if __name__ == "__main__":
    sys.exit(main())
