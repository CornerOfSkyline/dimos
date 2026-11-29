#!/usr/bin/env python3
"""validate_report.py — strict execution-report validation (REWORK-02 R5.4).

The CI "schema" step previously checked only a small key list and the
allowed test-status strings. This validator enforces the documented
schema strictly and fail-closed:

- required keys (INCLUDING implementation_sha — absent in the old check)
- full 40-hex SHAs for base_sha / implementation_sha / head_sha
- test statuses ∈ {PASS, FAIL, SKIPPED, NOT_RUN, BLOCKED}
- execution_status ∈ {REVIEW_READY, PARTIAL, BLOCKED}
- merge_authorized must be false/absent (never true)
- every artifacts[] entry exists in the current checkout (globs must
  match >= 1 path) — committed evidence, not working-tree-only
- SHA CONSISTENCY with the actual repository: with --pr-head (CI passes
  the PR head) head_sha must equal it, or equal its parent when the
  difference is report/evidence-only (the documented report-commit
  convention — a report cannot contain its own commit SHA); without
  --pr-head the same check runs against the local HEAD.

Exit codes: 0 valid / 1 invalid (with a per-finding report) / 2 usage.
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
    "execution_status",
]
TEST_STATUSES = {"PASS", "FAIL", "SKIPPED", "NOT_RUN", "BLOCKED"}
EXECUTION_STATUSES = {"REVIEW_READY", "PARTIAL", "BLOCKED"}
_FULL_SHA = re.compile(r"[0-9a-f]{40}")
_REPORT_ONLY_PREFIXES = ("artifacts/", "docs/")


def _git(args: list[str], cwd: Path) -> str:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True,
                       text=True, timeout=30)
    return (p.stdout or "").strip() if p.returncode == 0 else ""


def validate(report: dict, repo: Path, tree_paths: set[str] | None,
             pr_head: str | None) -> list[str]:
    """All findings (empty list == valid). tree_paths: the set of paths in
    the current tree (from git ls-tree of HEAD); None disables the
    committed-evidence checks (still runs the pure-schema ones)."""
    errs: list[str] = []

    missing = [k for k in REQUIRED if k not in report]
    if missing:
        errs.append(f"missing required fields: {missing}")

    for key in ("base_sha", "implementation_sha", "head_sha"):
        val = report.get(key, "")
        if not isinstance(val, str) or not _FULL_SHA.fullmatch(val):
            errs.append(f"{key} is not a full 40-hex SHA: {str(val)[:60]!r}")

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

    if tree_paths is not None:
        for entry in (report.get("artifacts") or []):
            e = str(entry).replace("\\", "/")
            if "*" in e:
                if not any(fnmatch(p, e) for p in tree_paths):
                    errs.append(f"artifacts glob matched nothing in the "
                                f"tree: {e}")
            elif e and e not in tree_paths:
                errs.append(f"artifacts entry not in the tree: {e}")

    # -- SHA consistency vs the actual repository head ---------------------
    head_sha = report.get("head_sha", "")
    if _FULL_SHA.fullmatch(head_sha or ""):
        cur = pr_head or _git(["rev-parse", "HEAD"], repo)
        if cur:
            if head_sha == cur:
                pass  # exact match with the actual head
            else:
                # parent of the ACTUAL head (pr_head when given — the local
                # checkout may be the merge ref, whose parent is NOT the
                # PR head's parent)
                parent = _git(["rev-parse", "--verify", "--quiet",
                               f"{cur}^"], repo)
                if parent != head_sha:
                    errs.append(
                        f"head_sha {head_sha[:12]} is neither the actual "
                        f"{'PR' if pr_head else 'repo'} head "
                        f"({cur[:12]}) nor its parent")
                else:
                    # head_sha == parent: allowed only for a report/evidence-
                    # only trailing commit (the documented convention)
                    diff = _git(["diff", "--name-only", head_sha, cur], repo)
                    rogue = [p for p in diff.splitlines()
                             if p.strip()
                             and not p.startswith(_REPORT_ONLY_PREFIXES)
                             and not p.endswith("execution_report.json")]
                    if rogue:
                        errs.append(
                            f"head_sha == parent of the actual head but the "
                            f"trailing commit changes non-report files: "
                            f"{rogue[:3]}")
        else:
            errs.append("cannot determine the actual head (git failed) — "
                        "consistency check not performed, failing closed")
    return errs


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("reports", nargs="+", help="execution_report.json paths")
    ap.add_argument("--pr-head", default=None,
                    help="the PR head SHA (CI: github.event.pull_request"
                         ".head.sha)")
    args = ap.parse_args()

    repo = Path(_git(["rev-parse", "--show-toplevel"], Path.cwd()))
    if not str(repo):
        print("[FAIL] not inside a git repository")
        return 2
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
        errs = validate(report, repo, tree_paths, args.pr_head)
        if errs:
            any_bad = True
            for e in errs:
                print(f"[FAIL] {path}: {e}")
        else:
            print(f"[OK] {path}: strict schema + SHA consistency valid")
    return 1 if any_bad else 0


if __name__ == "__main__":
    sys.exit(main())
