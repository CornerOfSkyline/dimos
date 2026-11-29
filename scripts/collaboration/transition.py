#!/usr/bin/env python3
"""transition.py — Issue status transitions & PR linkage (REWORK-01 R3,
hardened in REWORK-02 per review comment 7255006293).

State machine (status:* labels on the issue):
    status:ready → status:running → status:review
        status:review → status:rework → status:review
    running/review/rework → status:blocked;  blocked → status:running
    status:accepted / status:merged are set ONLY by the reviewer/user
    out-of-band — this tool refuses to set them; status:ready is the
    issue author's label and is never set by the tool.

REWORK-02 guarantees:
- SINGLE TRANSPORT: every remote call goes through gitmeta.gh exactly
  once (the old _api ran the request twice — once without the stdin
  payload, which was a malformed mutation on the wire).
- SINGLE STATUS LABEL enforced everywhere, including the idempotent
  fast path: a no-op is returned ONLY when the target is the sole
  status label; duplicates are converged (removed) with read-back.
- LEGAL EDGES only (see TRANSITIONS); anything else raises.
- verify_pr binds the EXACT PR number AND the task branch: the PR must
  exist, be OPEN, and its headRefName must equal the given branch.
- read-back after every mutation; API failures raise (never ok).
- retry-safe: reruns converge (labels to add that exist are skipped,
  labels to remove that are absent are skipped).

Exit codes: 0 ok / 2 blocked (state machine or read-back) /
3 remote failure (explicitly reported).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitmeta  # noqa: E402

STATUS_PREFIX = "status:"

# The tool may only ever SET these states (ready/accepted/merged are
# author/reviewer/user-owned and are refused as targets):
TOOL_SETTABLE = {"status:running", "status:review", "status:rework",
                 "status:blocked"}
AUTHOR_ONLY = {"status:ready"}
REVIEWER_USER_ONLY = {"status:accepted", "status:merged"}

# Documented state machine — a transition is legal only along an edge:
TRANSITIONS: dict[str, set[str]] = {
    "status:ready":   {"status:running"},
    "status:running": {"status:review", "status:blocked"},
    "status:review":  {"status:rework", "status:blocked"},
    "status:rework":  {"status:review", "status:blocked"},
    "status:blocked": {"status:running"},
}


def _api(path: str, *args: str, input: str | None = None) -> str:
    """THE single remote transport (REWORK-02 R3.1): exactly one gh api
    invocation per call, carrying `input` on stdin when given."""
    p = gitmeta.gh(["api", path, *args], timeout=30, input=input)
    if p.returncode != 0:
        raise RuntimeError(
            f"api {path.split('/')[-1]} failed: {(p.stderr or '')[:160]}")
    return (p.stdout or "").strip()


def _issue(issue: int) -> dict:
    p = gitmeta.gh(["issue", "view", str(issue), "-R", gitmeta.REPO_SLUG,
                    "--json", "number,state,labels,body,title"], timeout=25)
    if p.returncode != 0:
        raise RuntimeError(f"issue read failed: {(p.stderr or '')[:120]}")
    return json.loads(p.stdout or "{}")


def _labels(issue: int) -> list[str]:
    return [l["name"] for l in _issue(issue).get("labels", [])]


def _remove_label(issue: int, label: str) -> None:
    _api(f"repos/{gitmeta.REPO_SLUG}/issues/{issue}/labels/{label}",
         "-X", "DELETE")


def _add_label(issue: int, label: str) -> None:
    payload = json.dumps({"labels": [label]})
    _api(f"repos/{gitmeta.REPO_SLUG}/issues/{issue}/labels",
         "-X", "POST", "--input", "-", input=payload)


def _pr_mentioned(body: str, pr: int) -> bool:
    """A body 'mentions' the PR when it carries a PR-tagged reference
    (PR: #7, PR #7, pull/7 URL) — punctuation between the tag and the
    number is tolerated."""
    return bool(re.search(rf"PR[^\S\n]*[:#]?[^\S\n]*#{pr}\b", body)
                or re.search(rf"/pull/{pr}\b", body)
                or re.search(rf"PR[^\S\n]*[:#]?[^\S\n]*{pr}\b", body))


def link_pr(issue: int, pr: int) -> dict:
    """Ensure the issue body mentions the PR (append a linkage line when
    missing). Fails loudly on API errors; idempotent; single PATCH."""
    data = _issue(issue)
    body = data.get("body", "") or ""
    if _pr_mentioned(body, pr):
        return {"issue": issue, "pr": pr, "note": "already linked (no-op)"}
    addition = f"\n- PR: #{pr} (linked by collaboration tooling)\n"
    payload = json.dumps({"body": body + addition})
    _api(f"repos/{gitmeta.REPO_SLUG}/issues/{issue}", "-X", "PATCH",
         "--input", "-", input=payload)
    after = _issue(issue).get("body", "") or ""
    if not _pr_mentioned(after, pr):
        raise RuntimeError("PR linkage read-back failed — NOT success")
    return {"issue": issue, "pr": pr, "note": "linked (appended, verified)"}


def _verify_pr_binding(pr: int, branch: str) -> None:
    """status:review linkage (REWORK-02 R3.4): the EXACT PR number must
    exist, be OPEN, and carry the task branch as its head."""
    if pr is None:
        raise RuntimeError("PR number and branch required for status:review "
                           "linkage — refusing to accept 'any open PR'")
    if not branch:
        raise RuntimeError("PR linkage requires the task branch name")
    p = gitmeta.gh(["pr", "list", "-R", gitmeta.REPO_SLUG,
                    "--json", "number,headRefName,state", "--limit", "50"],
                   timeout=25)
    if p.returncode != 0:
        raise RuntimeError("pr list read failed — cannot verify PR linkage; "
                           "NOT reporting success")
    try:
        prs = json.loads(p.stdout or "[]")
    except json.JSONDecodeError as e:
        raise RuntimeError(f"pr list payload not JSON: {e}") from e
    if not isinstance(prs, list):
        raise RuntimeError("pr list payload not a list — NOT reporting success")
    match = next((x for x in prs if x.get("number") == pr), None)
    if match is None:
        raise RuntimeError(f"PR #{pr} not found on {gitmeta.REPO_SLUG} — "
                           "refusing status:review without valid linkage")
    if match.get("state") != "OPEN":
        raise RuntimeError(f"PR #{pr} is {match.get('state')} — only an OPEN "
                           "PR can back status:review")
    if match.get("headRefName") != branch:
        raise RuntimeError(
            f"PR #{pr} headRefName {match.get('headRefName')!r} != task "
            f"branch {branch!r} — unrelated PR refused")


def transition(issue: int, target: str, *, verify_pr: bool = False,
               pr: int | None = None, branch: str | None = None) -> dict:
    """Transition the issue to `target` (a tool-settable status label).

    Raises RuntimeError on any API failure, illegal edge, or read-back
    mismatch (callers map to rc=2/3)."""
    if target in AUTHOR_ONLY:
        raise RuntimeError("status:ready is the issue author's label — "
                           "the tool never sets it")
    if target in REVIEWER_USER_ONLY:
        raise RuntimeError("refusing to set {t!r}: accepted/merged are "
                           "reviewer/user verdicts set out-of-band".format(
                               t=target))
    if target not in TOOL_SETTABLE:
        raise RuntimeError(f"unknown target label {target!r}")

    data = _issue(issue)
    if data.get("state") != "OPEN":
        raise RuntimeError(f"issue #{issue} is {data.get('state')} — closed "
                           "issues are not transitioned")
    current = [l for l in _labels(issue) if l.startswith(STATUS_PREFIX)]

    if not current:
        raise RuntimeError(
            f"issue #{issue} carries no status:* label — the author must "
            "triage it (status:ready) before the tool can transition")

    if verify_pr:
        _verify_pr_binding(pr, branch)

    if current == [target]:
        # true idempotent no-op: the target IS the sole status label
        return {"issue": issue, "from": [target], "to": target,
                "note": "already in state (idempotent no-op)",
                "labels_after": current, "read_back": "verified"}

    if target in current:
        # CONVERGENCE (single-label invariant first): the target is present
        # alongside duplicate status labels — remove the duplicates and read
        # back exactly one. This is a cleanup, not a state-machine edge.
        for old in current:
            if old != target:
                _remove_label(issue, old)
        after = [l for l in _labels(issue) if l.startswith(STATUS_PREFIX)]
        if after != [target]:
            raise RuntimeError(
                f"read-back mismatch: expected exactly [{target}], got "
                f"{after} — duplicate convergence failed; NOT reported as "
                "success")
        return {"issue": issue, "from": current, "to": target,
                "labels_after": after, "read_back": "verified",
                "note": "converged duplicate status labels"}

    for src in current:
        if target not in TRANSITIONS.get(src, set()):
            raise RuntimeError(
                f"illegal transition {src} -> {target}: the documented "
                f"state machine allows {sorted(TRANSITIONS.get(src, set()))}")

    # apply the legal edge (retry-safe: removals of absent labels are
    # skipped by GitHub, additions of present labels re-verify below)
    for old in current:
        if old != target:
            _remove_label(issue, old)
    if target not in _labels(issue):
        _add_label(issue, target)

    after = [l for l in _labels(issue) if l.startswith(STATUS_PREFIX)]
    if after != [target]:
        raise RuntimeError(
            f"read-back mismatch: expected exactly [{target}], got {after} — "
            "partial apply or concurrent edit; NOT reported as success")
    note = "converged duplicate status labels" if len(current) > 1 else None
    result = {"issue": issue, "from": current, "to": target,
              "labels_after": after, "read_back": "verified"}
    if note:
        result["note"] = note
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("transition", help="move an issue's status label")
    t.add_argument("issue", type=int)
    t.add_argument("target", help=f"one of {sorted(TOOL_SETTABLE)}")
    t.add_argument("--verify-pr", action="store_true",
                   help="require the bound OPEN PR before status:review")
    t.add_argument("--pr", type=int, help="the exact PR number to bind")
    t.add_argument("--branch", help="the task branch the PR must carry")
    l = sub.add_parser("link-pr", help="append PR linkage to the issue body")
    l.add_argument("issue", type=int)
    l.add_argument("pr", type=int)
    args = ap.parse_args()

    try:
        if args.cmd == "transition":
            result = transition(args.issue, args.target,
                                verify_pr=args.verify_pr, pr=args.pr,
                                branch=args.branch)
        else:
            result = link_pr(args.issue, args.pr)
    except RuntimeError as e:
        msg = str(e)
        print(f"[{'REMOTE-FAIL' if 'failed' in msg.lower() else 'BLOCKED'}] {msg}")
        return 3 if "failed" in msg.lower() else 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
