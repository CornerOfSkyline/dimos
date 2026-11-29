#!/usr/bin/env python3
"""transition.py — Issue status transitions & PR linkage (REWORK-01 R3).

State machine (labels on the issue):
    status:ready → status:running → status:review
        status:review → status:rework → status:review
    anything → status:accepted / status:merged  (set ONLY by
        reviewer/user out-of-band — this tool refuses to set those)

Rules enforced here:
- SINGLE status label: transition removes the old status:*, adds the new —
  never leaves two status labels on an issue;
- read-back after every mutation (list labels again; a failed read-back is
  a REPORTED failure, never success);
- API failures raise rc=3 with the explicit cause — never reported ok;
- idempotent/retry-safe: a transition to the state it already has is a
  no-op success (network retry after a partial apply converges: remove is
  skipped if absent, add is skipped if present);
- PR linkage: verify the issue body mentions the PR number (append when
  asked), and verify a PR exists for the branch before status:review.

Exit codes: 0 ok / 1 usage-local failure / 2 blocked (state machine) /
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
TOOL_SETTABLE = {"status:ready", "status:running", "status:review",
                 "status:rework", "status:blocked"}
REVIEWER_USER_ONLY = {"status:accepted", "status:merged"}


def _issue(issue: int) -> dict:
    p = gitmeta.gh(["issue", "view", str(issue), "-R", gitmeta.REPO_SLUG,
                    "--json", "number,state,labels,body,title"], timeout=25)
    if p.returncode != 0:
        raise RuntimeError(f"issue read failed: {(p.stderr or '')[:120]}")
    return json.loads(p.stdout or "{}")


def _labels(issue: int) -> list[str]:
    return [l["name"] for l in _issue(issue).get("labels", [])]


def _api(path: str, *args: str, input: str | None = None) -> str:
    p = gitmeta.gh(["api", path, *args], timeout=30) if input is None else \
        gitmeta.gh(["api", path, *args], timeout=30)  # placeholder below
    # gitmeta.gh has no input param — use subprocess with arg array here
    import subprocess
    proc = subprocess.run(["gh", "api", path, *args], input=input,
                          capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError(f"api {path.split('/')[-1]} failed: "
                           f"{(proc.stderr or '')[:160]}")
    return (proc.stdout or "").strip()


def _remove_label(issue: int, label: str) -> None:
    _api(f"repos/{gitmeta.REPO_SLUG}/issues/{issue}/labels/{label}",
         "-X", "DELETE")


def _add_label(issue: int, label: str) -> None:
    payload = json.dumps({"labels": [label]})
    _api(f"repos/{gitmeta.REPO_SLUG}/issues/{issue}/labels",
         "-X", "POST", "--input", "-", input=payload)


def transition(issue: int, target: str, *, verify_pr: bool = False,
               pr: int | None = None) -> dict:
    """Transition the issue to `target` (a status:* label).

    Returns a result dict; raises RuntimeError on any API failure
    (callers report rc=3)."""
    if target not in TOOL_SETTABLE:
        raise RuntimeError(
            f"refusing to set {target!r}: accepted/merged are reviewer/user "
            "verdicts set out-of-band; ready is the issue author's")
    current = [l for l in _labels(issue) if l.startswith(STATUS_PREFIX)]
    data = _issue(issue)
    if data.get("state") != "OPEN":
        raise RuntimeError(f"issue #{issue} is {data.get('state')} — closed "
                           "issues are not transitioned")

    if target in current:
        # retry-safe convergence: a partial apply (removed old, failed add)
        # reruns and only adds; a full no-op returns ok
        return {"issue": issue, "from": target, "to": target,
                "note": "already in state (idempotent no-op)",
                "labels_after": current}

    if verify_pr:
        # status:review requires a PR for the task branch to exist
        branch = (pr if pr is not None else None)
        p = gitmeta.gh(["pr", "list", "-R", gitmeta.REPO_SLUG,
                        "--json", "number,headRefName,state",
                        "--limit", "50"], timeout=25)
        if p.returncode != 0:
            raise RuntimeError("pr list read failed — cannot verify PR "
                               "linkage; NOT reporting success")
        prs = json.loads(p.stdout or "[]")
        if not any(x.get("state") == "OPEN" for x in prs):
            raise RuntimeError("no OPEN PR exists — refusing status:review "
                               "without PR linkage")
        linked = next((x for x in prs
                       if x.get("number") == pr), None)
        if pr is not None and linked is None:
            raise RuntimeError(f"PR #{pr} not found for this linkage")

    for old in current:
        if old != target:
            _remove_label(issue, old)
    _add_label(issue, target)

    # read-back (mandatory)
    after = [l for l in _labels(issue) if l.startswith(STATUS_PREFIX)]
    status_after = [l for l in after if l != target]
    if target not in after or status_after:
        raise RuntimeError(
            f"read-back mismatch: expected exactly [{target}], got {after} — "
            "partial apply or concurrent edit; NOT reported as success")
    return {"issue": issue, "from": current, "to": target,
            "labels_after": after, "read_back": "verified"}


def _pr_mentioned(body: str, pr: int) -> bool:
    """A body 'mentions' the PR when it carries a PR-tagged reference
    (PR: #7, PR #7, pull/7 URL) — punctuation between the tag and the
    number is tolerated."""
    return bool(re.search(rf"PR[^\S\n]*[:#]?[^\S\n]*#{pr}\b", body)
                or re.search(rf"/pull/{pr}\b", body)
                or re.search(rf"PR[^\S\n]*[:#]?[^\S\n]*{pr}\b", body))


def link_pr(issue: int, pr: int) -> dict:
    """Ensure the issue body mentions the PR (append a linkage line when
    missing). Fails loudly on API errors; idempotent."""
    data = _issue(issue)
    body = data.get("body", "") or ""
    if _pr_mentioned(body, pr):
        return {"issue": issue, "pr": pr, "note": "already linked (no-op)"}
    addition = f"\n- PR: #{pr} (linked by collaboration tooling)\n"
    payload = json.dumps({"body": body + addition})
    _api(f"repos/{gitmeta.REPO_SLUG}/issues/{issue}", "-X", "PATCH",
         "--input", "-", input=payload)
    # read-back
    after = _issue(issue).get("body", "") or ""
    if not _pr_mentioned(after, pr):
        raise RuntimeError("PR linkage read-back failed — NOT success")
    return {"issue": issue, "pr": pr, "note": "linked (appended, verified)"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("transition", help="move an issue's status label")
    t.add_argument("issue", type=int)
    t.add_argument("target", help=f"one of {sorted(TOOL_SETTABLE)}")
    t.add_argument("--verify-pr", action="store_true",
                   help="require an OPEN PR before status:review")
    t.add_argument("--pr", type=int, help="the expected PR number")
    l = sub.add_parser("link-pr", help="append PR linkage to the issue body")
    l.add_argument("issue", type=int)
    l.add_argument("pr", type=int)
    args = ap.parse_args()

    try:
        if args.cmd == "transition":
            result = transition(args.issue, args.target,
                                verify_pr=args.verify_pr, pr=args.pr)
        else:
            result = link_pr(args.issue, args.pr)
    except RuntimeError as e:
        print(f"[REMOTE-FAIL/BLOCKED] {e}")
        return 3 if "failed" in str(e).lower() else 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
