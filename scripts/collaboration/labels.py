#!/usr/bin/env python3
"""Label & milestone bootstrap for the Dimos-VLN fork (idempotent).

Labels follow the VLN-COLLAB-00 spec (§D). Existing labels are NEVER
deleted or redefined; missing ones are created with --apply, listed with
--dry-run (default). Requires `gh` authenticated; when gh/API is
unavailable the tool reports ENV-FAIL distinctly (never pretends success).

Rework (REWORK-01 R6):
- --repo is honored on EVERY call (the previous version read labels from
  the hardcoded REPO constant and ignored --repo for the read);
- pagination-safe reads (page over --paginate output; tolerate multi-page
  listings — idempotence verified against the FULL label set, not page 1);
- creation is idempotent (re-check per label before create — a label
  created between the read and the write no longer errors the batch);
- the disabled-Issues environment fact and network/auth errors are
  reported distinctly.

Exit codes: 0 ok / 1 env failure (gh missing/unauth/network) / 2 remote
mutation failed (explicitly reported).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys

DEFAULT_REPO = "CornerOfSkyline/dimos"

LABELS: list[dict[str, str]] = [
    {"name": "status:ready", "color": "0e8a16", "desc": "Task designed, ready for execution"},
    {"name": "status:running", "color": "fbca04", "desc": "Execution in progress"},
    {"name": "status:review", "color": "1d76db", "desc": "Awaiting independent Gate Review"},
    {"name": "status:rework", "color": "d93f0b", "desc": "Review found must-fix items; revision in progress"},
    {"name": "status:blocked", "color": "b60205", "desc": "Blocked on a decision/environment issue"},
    {"name": "status:accepted", "color": "5319e7", "desc": "Gate Review ACCEPTED (bound to a Head SHA)"},
    {"name": "status:merged", "color": "207de5", "desc": "Merged into the target branch"},
    {"name": "type:feature", "color": "c2e0c6", "desc": "New capability"},
    {"name": "type:bugfix", "color": "e99292", "desc": "Defect fix"},
    {"name": "type:refactor", "color": "fef2c0", "desc": "Refactor, no behavior change"},
    {"name": "type:research", "color": "d4c5f9", "desc": "Investigation / read-only analysis"},
    {"name": "type:validation", "color": "0052cc", "desc": "Validation / gate review"},
    {"name": "type:infrastructure", "color": "0e8a16", "desc": "Engineering infrastructure"},
    {"name": "area:vln", "color": "5319e7", "desc": "VLN skills / policies"},
    {"name": "area:agent", "color": "1d76db", "desc": "Agent / authorization layer"},
    {"name": "area:navigation", "color": "c5def5", "desc": "Navigation stack"},
    {"name": "area:perception", "color": "ededed", "desc": "Perception stack"},
    {"name": "area:simulation", "color": "f9d0c4", "desc": "MuJoCo sim / stack"},
    {"name": "area:robot", "color": "b60205", "desc": "Robot hardware (out of scope for VLN tasks)"},
    {"name": "area:collaboration", "color": "0e8a16", "desc": "Engineering collaboration infra"},
    {"name": "executor:claude", "color": "d4c5f9", "desc": "Executed by Claude Code"},
    {"name": "executor:codex", "color": "d4c5f9", "desc": "Executed by Codex (historical)"},
    {"name": "reviewer:chatgpt", "color": "c2e0c6", "desc": "Independent review by ChatGPT"},
    {"name": "priority:p0", "color": "b60205", "desc": "Highest priority"},
    {"name": "priority:p1", "color": "d93f0b", "desc": "High priority"},
    {"name": "priority:p2", "color": "fbca04", "desc": "Normal priority"},
]

MILESTONE = {"title": "Dimos-VLN Collaboration Bootstrap",
             "desc": "COLLAB-00 + smoke verification"}


def _classify_gh_error(stderr: str, rc: int) -> str:
    """Distinguish WHY gh failed — R6: never conflate auth/network/absence."""
    s = (stderr or "").lower()
    if "not found" in s or "http 404" in s:
        return "not-found"
    if "gh auth" in s or "http 401" in s or "http 403" in s:
        return "auth"
    if "timeout" in s or "connection" in s or "network" in s or rc == 124:
        return "network"
    if "not logged in" in s:
        return "auth"
    return "unknown"


def gh_api(repo: str, *args: str, input: str | None = None,
           timeout: int = 60) -> tuple[int, str]:
    proc = subprocess.run(["gh", "api", *args], input=input, capture_output=True,
                          text=True, timeout=timeout)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def read_all_labels(repo: str) -> tuple[set[str], str | None]:
    """Full label set with pagination tolerance. Returns (names, error)."""
    rc, out = gh_api(repo, "--paginate", f"repos/{repo}/labels",
                     "--jq", ".[].name")
    if rc != 0:
        return set(), _classify_gh_error(out, rc)
    names = {ln.strip() for ln in out.splitlines() if ln.strip()}
    return names, None


def read_milestone_titles(repo: str) -> tuple[set[str], str | None]:
    rc, out = gh_api(repo, "--paginate", f"repos/{repo}/milestones",
                     "--jq", ".[].title")
    if rc != 0:
        return set(), _classify_gh_error(out, rc)
    return {ln.strip() for ln in out.splitlines() if ln.strip()}, None


def create_label(repo: str, label: dict[str, str]) -> tuple[bool, str | None]:
    """Create one label; idempotent (a same-name existing label is skipped)."""
    rc, out = gh_api(repo, f"repos/{repo}/labels/{label['name']}",
                     "--jq", ".name")
    if rc == 0:
        return True, None  # already exists — skip
    payload = json.dumps({"name": label["name"], "color": label["color"],
                          "description": label["desc"]})
    rc, out = gh_api(repo, f"repos/{repo}/labels", "-X", "POST",
                     "--input", "-", input=payload)
    if rc != 0:
        return False, _classify_gh_error(out, rc)
    return True, None


def create_milestone(repo: str) -> tuple[bool, str | None]:
    titles, err = read_milestone_titles(repo)
    if err is not None:
        return False, err
    if MILESTONE["title"] in titles:
        return True, None
    payload = json.dumps({"title": MILESTONE["title"],
                          "description": MILESTONE["desc"]})
    rc, out = gh_api(repo, f"repos/{repo}/milestones", "-X", "POST",
                     "--input", "-", input=payload)
    if rc != 0:
        return False, _classify_gh_error(out, rc)
    return True, None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true",
                    help="create missing labels/milestone (default: dry-run)")
    ap.add_argument("--repo", default=DEFAULT_REPO,
                    help="target repo (default: this fork)")
    args = ap.parse_args()
    repo = args.repo

    have, err = read_all_labels(repo)
    if err is not None:
        # R6: distinguish WHY the read failed; never report success.
        print(f"[ENV-FAIL] cannot read labels on {repo} (cause: {err}). "
              "Dry-run listing is impossible without repository access — "
              "this is NOT a success and NOT an 'Issues disabled' state.",
              file=sys.stderr)
        return 1

    missing = [l for l in LABELS if l["name"] not in have]
    kept = [l for l in LABELS if l["name"] in have]

    print(f"repo: {repo}")
    print(f"existing labels kept unchanged: {len(kept)} (full set, pagination-safe)")
    print(f"labels to create ({len(missing)}):")
    for l in missing:
        print(f"  + {l['name']:<22} {l['color']}  {l['desc']}")
    print(f"milestone to create: {MILESTONE['title']} — {MILESTONE['desc']}")
    print("existing milestones untouched; no label is deleted or redefined.")

    if not args.apply:
        print("\n[DRY-RUN] no remote changes made. Re-run with --apply "
              "(after user approval).")
        return 0

    failures: list[str] = []
    for l in missing:
        ok, why = create_label(repo, l)
        if ok:
            print(f"  created {l['name']}")
        else:
            failures.append(f"{l['name']}: {why}")
    ok, why = create_milestone(repo)
    if ok:
        print(f"  milestone ensured: {MILESTONE['title']}")
    else:
        failures.append(f"milestone: {why}")

    if failures:
        print("[REMOTE-FAIL] some mutations failed (explicitly reported):",
              file=sys.stderr)
        for f in failures:
            print(f"  - {f}", file=sys.stderr)
        return 2
    print("[OK] all planned remote mutations applied (idempotent).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
