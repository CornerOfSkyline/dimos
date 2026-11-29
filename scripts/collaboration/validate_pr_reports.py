#!/usr/bin/env python3
"""validate_pr_reports.py — PR-scoped execution-report validation (CI).

REWORK-05 (VLN-COLLAB-SMOKE-01 D4): the old CI step validated EVERY
`execution_report.json` in the tree against the current PR head — so the
merged historical reports (bound to their own heads) failed any new PR.
This selector fixes that WITHOUT silently skipping anything:

- STRICT mode — every report CHANGED by this PR (git diff base..pr_head,
  additions/modifications) is validated against the ACTUAL PR head
  (`--pr-head`), including the report-commit exemption.
- BOUND mode — historical reports present in the tree but NOT changed by
  this PR are validated against their OWN recorded head (schema, git
  objects, ancestry, evidence, report committed) and are NEVER compared
  with the unrelated PR head.
- EXPLICIT no-report mode — a PR that changes no report prints
  "NO REPORT CHANGED" (no hidden skip) and still bound-validates the
  historical reports.
- Deleted/changed-but-missing reports are an explicit FAILURE.

CANONICAL REPORT DEFINITION: only files whose basename is exactly
`execution_report.json` are gated task reports (the pre-existing CI
contract). Distinct-in-name sandbox evidence (e.g.
`smoke_execution_report.json`, whose SHAs describe an isolated /tmp
repository) is deliberately NOT part of the gate and is reported as such
explicitly, never validated against this repository.

Exit codes: 0 valid / 1 invalid (per-finding messages) / 2 usage.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_report as vr  # noqa: E402


def _git(repo: Path, *args: str) -> tuple[int, str]:
    p = subprocess.run(["git", *args], cwd=repo, capture_output=True,
                       text=True, timeout=60)
    return p.returncode, (p.stdout or "").strip()


def _read_at(repo: Path, ref: str, path: str) -> dict | None:
    rc, out = _git(repo, "show", f"{ref}:{path}")
    if rc != 0 or not out:
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return None


def _default_base(repo: Path, pr_head: str) -> str:
    rc, out = _git(repo, "merge-base", pr_head, "origin/main")
    if rc == 0 and out:
        return out
    rc, out = _git(repo, "rev-parse", f"{pr_head}~1")
    return out if rc == 0 else ""


CANONICAL_NAME = "execution_report.json"


def _is_canonical(path: str) -> bool:
    return path.rsplit("/", 1)[-1] == CANONICAL_NAME


def select(repo: Path, base: str, pr_head: str):
    """Return (strict, bound, deleted, tree_paths, ignored)."""
    _, added_mod = _git(repo, "diff", "--name-only", "--diff-filter=d",
                        base, pr_head)
    # deletion detection must also catch add-then-delete INSIDE the PR
    # range (the endpoint diff cannot see it)
    _, deleted_out = _git(repo, "log", "--diff-filter=D", "--name-only",
                          "--format=", f"{base}..{pr_head}", "--",
                          "*execution_report.json")
    changed = [p for p in added_mod.splitlines() if _is_canonical(p)]
    deleted = sorted({p for p in deleted_out.splitlines()
                      if _is_canonical(p)})
    _, tree_out = _git(repo, "ls-tree", "-r", "--name-only", pr_head)
    tree_paths = {p for p in tree_out.splitlines() if p.strip()}
    existing = sorted(p for p in tree_paths if _is_canonical(p))
    ignored = sorted(p for p in tree_paths
                     if not _is_canonical(p)
                     and p.endswith("execution_report.json"))
    strict = [p for p in changed if p in tree_paths]
    bound = [p for p in existing if p not in changed]
    return strict, bound, deleted, tree_paths, ignored


def run(repo: Path, pr_head: str, base: str | None = None,
        ) -> tuple[int, list[str], dict]:
    """The production entry point (CLI and tests share it)."""
    msgs: list[str] = []
    info: dict = {"pr_head": pr_head, "base": base, "strict": [],
                  "bound": [], "deleted": []}
    if not base:
        base = _default_base(repo, pr_head)
    if not base:
        return 1, ["[FAIL] cannot determine the PR base — refusing to "
                   "guess which reports belong to this PR"], info
    info["base"] = base

    tree_rc, _ = _git(repo, "rev-parse", "--verify", "--quiet",
                      f"{pr_head}^{{commit}}")
    if tree_rc != 0:
        return 1, [f"[FAIL] PR head {pr_head[:12]} is not a commit in this "
                   "repository"], info

    strict, bound, deleted, tree_paths, ignored = select(repo, base,
                                                          pr_head)
    info["strict"], info["bound"], info["deleted"] = strict, bound, deleted
    info["ignored"] = ignored
    rc = 0

    for p in ignored:
        msgs.append(f"[NOTICE] {p}: NOT a canonical task report "
                    "(basename != execution_report.json) — sandbox/aux "
                    "evidence is outside the gate (never validated against "
                    "this repository)")

    for p in deleted:
        rc = 1
        msgs.append(f"[FAIL] this PR DELETES report {p} — a changed task "
                    "report is never silently skipped")
    changed_missing = [p for p in strict if p not in tree_paths]
    for p in changed_missing:
        rc = 1
        msgs.append(f"[FAIL] report {p} changed by this PR is missing at "
                    "the PR head")

    if not strict:
        msgs.append("[NOTICE] NO REPORT CHANGED in this PR — explicit "
                    "no-new-report mode: historical reports are validated "
                    "in BOUND mode only (schema/objects/ancestry/evidence; "
                    "no comparison with this PR head)")

    for p in strict:
        report = _read_at(repo, pr_head, p)
        if report is None:
            rc = 1
            msgs.append(f"[FAIL] {p}: cannot read/parse at PR head")
            continue
        errs = vr.validate(report, repo, tree_paths, pr_head=pr_head,
                           report_path=p, bound_mode=False)
        if errs:
            rc = 1
            msgs += [f"[FAIL] {p} (strict, PR head): {e}" for e in errs]
        else:
            msgs.append(f"[OK] {p}: STRICT validation against the PR head")

    for p in bound:
        report = _read_at(repo, pr_head, p)
        if report is None:
            rc = 1
            msgs.append(f"[FAIL] {p}: historical report unreadable at PR "
                        "head")
            continue
        errs = vr.validate(report, repo, tree_paths, pr_head=None,
                           report_path=p, bound_mode=True)
        if errs:
            rc = 1
            msgs += [f"[FAIL] {p} (bound, own head): {e}" for e in errs]
        else:
            msgs.append(f"[OK] {p}: BOUND validation against its own "
                        "recorded head")
    return rc, msgs, info


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pr-head", default=None,
                    help="actual PR head (CI: github.event.pull_request."
                         "head.sha; default: current HEAD)")
    ap.add_argument("--base", default=None,
                    help="PR base sha (CI: github.event.pull_request."
                         "base.sha); default: merge-base with origin/main")
    args = ap.parse_args()

    rc, top = _git(Path.cwd(), "rev-parse", "--show-toplevel")
    if rc != 0 or not top:
        print("[FAIL] not inside a git repository")
        return 2
    repo = Path(top)
    pr_head = args.pr_head or _git(repo, "rev-parse", "HEAD")[1]
    rc, msgs, _ = run(repo, pr_head, args.base)
    for m in msgs:
        print(m)
    return rc


if __name__ == "__main__":
    sys.exit(main())
