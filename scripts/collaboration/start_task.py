#!/usr/bin/env python3
"""start_task.py — validate an issue & prepare a task branch (local only).

Rework (REWORK-01 R2/R3 partial):
- parses the REAL GitHub Issue-Form output: headings carry newlines, form
  answers appear as `### <label>` blocks with the value on a following
  line (the previous single-line regex missed everything on real forms);
- requires the REQUIRED fields (task id, base branch, base SHA, goals,
  acceptance) — missing any is BLOCKED, not guessed;
- rejects non-executable issue states/labels (accepted/merged/review/
  rework without an active gate) and FAILS on API errors (never silently
  falls back to local mode);
- --allow-no-issues now actually requires it when Issues are disabled AND
  validates the given --task-id/--base-sha instead of accepting a
  shorthand;
- base SHA must exist LOCALLY and on ORIGIN (git cat-file + ls-remote);
  a base missing remotely is BLOCKED (stale issue baseline);
- resume mode: an existing task branch must be ANCESTROR-CLEAN vs the
  base (base must be reachable from the branch) — a diverged branch is
  BLOCKED, not silently reused.

NO push, NO PR, NO merge — local preparation only.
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

EXECUTABLE_LABELS = ("status:ready",)
NON_EXECUTABLE_LABELS = ("status:accepted", "status:merged",
                         "status:review", "status:rework", "status:blocked")


def slugify(task_id: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", task_id.lower()).strip("-")
    return f"task/{s}" if s else ""


def parse_issue_form(body: str) -> dict[str, str]:
    """Parse a GitHub Issue-Form body: each answer lives under a
    '### <label>' heading, value on the following non-empty line (or a
    fenced/quoted line). Handles markdown checkboxes lists as values."""
    fields: dict[str, str] = {}
    lines = body.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("### "):
            label = line[4:].strip()
            # collect the value lines until the next heading or blank-blank
            vals: list[str] = []
            j = i + 1
            while j < len(lines) and not lines[j].startswith("### "):
                if lines[j].strip():
                    vals.append(lines[j].strip())
                j += 1
            fields[label] = "\n".join(vals).strip()
            i = j
            continue
        i += 1
    return fields


def _find(fields: dict[str, str], *keys: str) -> str | None:
    """First non-empty match across key aliases (case-insensitive)."""
    for k in keys:
        for label, val in fields.items():
            if label.lower() == k.lower() and val.strip():
                return val.strip()
    return None


def extract_full_sha(text: str) -> str | None:
    m = re.search(r"\b([0-9a-f]{40})\b", text or "")
    return m.group(1) if m else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("issue", nargs="?", type=int, help="issue number")
    ap.add_argument("--task-id", help="explicit task id (issue-less mode)")
    ap.add_argument("--base-branch", default=None,
                    help="explicit base branch (defaults: issue field or main)")
    ap.add_argument("--base-sha", help="full 40-hex base SHA (issue-less mode)")
    ap.add_argument("--allow-no-issues", action="store_true",
                    help="proceed locally when GitHub Issues are disabled "
                         "(requires --task-id and full --base-sha)")
    args = ap.parse_args()

    # -- capability read: unknown (network) is a FAILURE, not a fallback --
    p = gitmeta.gh(["api", f"repos/{gitmeta.REPO_SLUG}", "--jq", ".has_issues"],
                   timeout=25)
    if p.returncode != 0:
        print("[FAIL] cannot determine Issues state — API call failed "
              "(network/auth). NOT falling back silently.")
        return 1
    issues_on = (p.stdout or "").strip().lower() == "true"

    task_id: str | None = args.task_id
    base_branch: str | None = args.base_branch
    base_sha: str | None = args.base_sha

    if issues_on:
        if not args.issue:
            print("[FAIL] Issues are enabled — an issue number is required")
            return 1
        p = gitmeta.gh(["issue", "view", str(args.issue), "-R", gitmeta.REPO_SLUG,
                        "--json", "number,title,state,labels,body"], timeout=25)
        if p.returncode != 0:
            print(f"[FAIL] issue read failed: {(p.stderr or '')[:120]}")
            return 1
        issue = json.loads(p.stdout or "{}")
        if issue.get("state") != "OPEN":
            print(f"[BLOCKED] issue #{args.issue} state={issue.get('state')} "
                  "is not executable")
            return 2
        raw_labels = issue.get("labels")
        # REWORK-03 R2: a malformed payload is a FAILURE (data anomaly),
        # distinct from "Issues disabled" and from a legitimate state.
        if not isinstance(raw_labels, list) or any(
                not isinstance(l, dict) for l in raw_labels):
            print("[FAIL] issue payload anomaly: 'labels' is not a list of "
                  f"objects (got {type(raw_labels).__name__}) — refusing to "
                  "interpret; re-read the issue")
            return 1
        labels = [str(l.get("name", "")) for l in raw_labels]
        status_labels = [l for l in labels if l.startswith("status:")]
        non_exec = [l for l in status_labels if l in NON_EXECUTABLE_LABELS]
        ready = [l for l in status_labels if l in EXECUTABLE_LABELS]
        if len(status_labels) > 1:
            print(f"[BLOCKED] issue carries multiple status labels "
                  f"{status_labels} — ambiguous state; reconcile manually")
            return 2
        if non_exec:
            print(f"[BLOCKED] issue labels {non_exec} are non-executable")
            return 2
        # REWORK-03 R2: status:ready must be PRESENT explicitly — an
        # unlabeled issue is not implicitly ready.
        if not ready:
            print(f"[BLOCKED] issue has no status:ready label (labels: "
                  f"{labels or 'none'}) — the author must triage it first")
            return 2
        fields = parse_issue_form(issue.get("body", "") or "")
        task_id = task_id or _find(fields, "Task ID", "task_id")
        base_branch = base_branch or _find(fields, "Base branch", "base_branch")
        sha_text = _find(fields, "Base commit SHA (full)", "Base commit SHA",
                         "base_sha", "Base SHA")
        base_sha = base_sha or extract_full_sha(sha_text or "")
        goals = _find(fields, "Task goals", "Goals", "goals")
        acceptance = _find(fields, "Acceptance conditions (matrix)",
                           "Acceptance conditions", "Acceptance", "acceptance")
        for name, val in (("Task ID", task_id), ("Task goals", goals),
                          ("Acceptance conditions", acceptance)):
            if not val:
                print(f"[BLOCKED] required issue field missing: {name} — "
                      "the issue is incomplete; fix the issue, do not guess")
                return 2
        if not base_sha:
            print("[BLOCKED] Base commit SHA (full 40-hex) missing or "
                  "truncated in the issue — refuse to guess a baseline")
            return 2
        if not base_branch:
            base_branch = "main"
    else:
        # Issues disabled: --allow-no-issues must be EXPLICIT, and the
        # mandatory identity fields must come from the task text.
        if not args.allow_no_issues:
            print("[BLOCKED] Issues disabled and --allow-no-issues not given "
                  "— refusing to guess task identity")
            return 2
        if not (args.task_id and args.base_sha):
            print("[BLOCKED] Issues disabled mode requires BOTH --task-id "
                  "and a FULL 40-hex --base-sha from the task text")
            return 2
        if not re.fullmatch(r"[0-9a-f]{40}", args.base_sha):
            print("[BLOCKED] --base-sha must be a full 40-hex SHA, not a "
                  "shorthand — refuse an ambiguous baseline")
            return 2

    branch = slugify(task_id or "")
    if not branch:
        print("[FAIL] no task id derivable")
        return 1

    snap = gitmeta.snapshot()
    if snap["dirty_files"]:
        print("[BLOCKED] worktree has uncommitted non-user files; commit or "
              "stash them first (the user's untracked backup dir is excluded)")
        return 2

    # -- base SHA must exist locally AND on origin --
    got = gitmeta.git(["rev-parse", "--verify", "--quiet", f"{base_sha}^{{commit}}"])
    if got.returncode != 0:
        print(f"[BLOCKED] base SHA {base_sha[:12]} not present locally "
              "(fetch first or fix the issue baseline)")
        return 2
    remote = gitmeta.git(["ls-remote", "origin", base_branch], timeout=90)
    if remote.returncode != 0:
        print("[FAIL] ls-remote failed (network) — baseline verification "
              "incomplete, NOT proceeding")
        return 1
    remote_lines = (remote.stdout or "").strip().splitlines()
    remote_shas = {ln.split("\t")[0].strip() for ln in remote_lines if "\t" in ln}
    # REWORK-02 R2: an empty result is a MISSING remote ref — BLOCKED,
    # never fail-open (the previous code proceeded and reported
    # base_verified.origin=true when the ref simply was not there).
    if not remote_shas:
        print(f"[BLOCKED] ls-remote returned no ref for {base_branch!r} on "
              "origin — the base branch does not exist remotely; reconcile "
              "the issue baseline (this is a missing ref, distinct from a "
              "network failure)")
        return 2
    if base_sha not in remote_shas:
        print(f"[BLOCKED] base SHA {base_sha[:12]} exists locally but NOT at "
              f"origin/{base_branch} (remote: {sorted(s[:12] for s in remote_shas)}) "
              "— stale issue baseline; reconcile with the issue author")
        return 2

    # -- create or resume --
    br = gitmeta.git(["rev-parse", "--verify", "--quiet", branch])
    if br.returncode == 0:
        # resume: the branch must still contain the base (ancestry check)
        anc = gitmeta.git(["merge-base", "--is-ancestor", base_sha, branch])
        if anc.returncode != 0:
            print(f"[BLOCKED] existing branch {branch} does not contain the "
                  f"base {base_sha[:12]} — it diverged; investigate, do not "
                  "silently reuse")
            return 2
        sw = gitmeta.git(["checkout", branch])
        if sw.returncode != 0:
            print(f"[FAIL] checkout failed: {sw.stderr[:120]}")
            return 1
        mode = "resume (base reachable — ancestry verified)"
    else:
        created = gitmeta.git(["checkout", "-b", branch, base_sha])
        if created.returncode != 0:
            print(f"[FAIL] branch creation failed: {created.stderr[:120]}")
            return 1
        mode = "created"

    out = {
        "mode": mode,
        "branch": branch,
        "base_branch": base_branch,
        "base_sha": base_sha,
        "base_verified": {"local": True, "origin": True},
        "issue": args.issue if issues_on else None,
        "next": "implement within scope; no push/PR/merge from this script",
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
