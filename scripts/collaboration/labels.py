#!/usr/bin/env python3
"""Label & milestone bootstrap for the Dimos-VLN fork (idempotent).

Labels follow the VLN-COLLAB-00 spec (§D). Existing labels are NEVER
deleted or redefined; missing ones are created with --apply, listed with
--dry-run (default). Requires `gh` authenticated; graceful degradation
when GitHub Issues are disabled on the fork (labels API still works —
labels exist independent of the issue tracker).

Exit codes: 0 ok / 1 environment failure / 2 remote mutation failed.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from typing import Any

REPO = "CornerOfSkyline/dimos"

LABELS: list[dict[str, str]] = [
    # task status
    {"name": "status:ready", "color": "0e8a16", "desc": "Task designed, ready for execution"},
    {"name": "status:running", "color": "fbca04", "desc": "Execution in progress"},
    {"name": "status:review", "color": "1d76db", "desc": "Awaiting independent Gate Review"},
    {"name": "status:rework", "color": "d93f0b", "desc": "Review found must-fix items; revision in progress"},
    {"name": "status:blocked", "color": "b60205", "desc": "Blocked on a decision/environment issue"},
    {"name": "status:accepted", "color": "5319e7", "desc": "Gate Review ACCEPTED (bound to a Head SHA)"},
    {"name": "status:merged", "color": "207de5", "desc": "Merged into the target branch"},
    # task type
    {"name": "type:feature", "color": "c2e0c6", "desc": "New capability"},
    {"name": "type:bugfix", "color": "e99292", "desc": "Defect fix"},
    {"name": "type:refactor", "color": "fef2c0", "desc": "Refactor, no behavior change"},
    {"name": "type:research", "color": "d4c5f9", "desc": "Investigation / read-only analysis"},
    {"name": "type:validation", "color": "0052cc", "desc": "Validation / gate review"},
    {"name": "type:infrastructure", "color": "0e8a16", "desc": "Engineering infrastructure"},
    # engineering area
    {"name": "area:vln", "color": "5319e7", "desc": "VLN skills / policies"},
    {"name": "area:agent", "color": "1d76db", "desc": "Agent / authorization layer"},
    {"name": "area:navigation", "color": "c5def5", "desc": "Navigation stack"},
    {"name": "area:perception", "color": "ededed", "desc": "Perception stack"},
    {"name": "area:simulation", "color": "f9d0c4", "desc": "MuJoCo sim / stack"},
    {"name": "area:robot", "color": "b60205", "desc": "Robot hardware (out of scope for VLN tasks)"},
    {"name": "area:collaboration", "color": "0e8a16", "desc": "Engineering collaboration infra"},
    # executor / reviewer
    {"name": "executor:claude", "color": "d4c5f9", "desc": "Executed by Claude Code"},
    {"name": "executor:codex", "color": "d4c5f9", "desc": "Executed by Codex (historical)"},
    {"name": "reviewer:chatgpt", "color": "c2e0c6", "desc": "Independent review by ChatGPT"},
    # priority
    {"name": "priority:p0", "color": "b60205", "desc": "Highest priority"},
    {"name": "priority:p1", "color": "d93f0b", "desc": "High priority"},
    {"name": "priority:p2", "color": "fbca04", "desc": "Normal priority"},
]

MILESTONE = {"title": "Dimos-VLN Collaboration Bootstrap", "desc": "COLLAB-00 + smoke verification"}


def gh(*args: str, check: bool = True) -> tuple[int, str]:
    """Run gh, return (rc, stdout+stderr)."""
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    out = (proc.stdout or "") + (proc.stderr or "")
    if check and proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:2])} failed rc={proc.returncode}: {out.strip()[:200]}")
    return proc.returncode, out


def existing_labels() -> list[str]:
    rc, out = gh("api", "--paginate", f"repos/{REPO}/labels", "--jq", ".[].name")
    if rc != 0:
        raise RuntimeError(f"cannot read labels: {out.strip()[:200]}")
    return [line.strip() for line in out.splitlines() if line.strip()]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true",
                    help="create missing labels/milestone (default: dry-run)")
    ap.add_argument("--repo", default=REPO, help="target repo (default: this fork)")
    args = ap.parse_args()

    try:
        have = set(existing_labels())
    except RuntimeError as e:
        print(f"[ENV-FAIL] {e}")
        return 1

    missing = [l for l in LABELS if l["name"] not in have]
    kept = [l for l in LABELS if l["name"] in have]

    print(f"repo: {args.repo}")
    print(f"existing labels kept unchanged: {len(kept)}")
    print(f"labels to create ({len(missing)}):")
    for l in missing:
        print(f"  + {l['name']:<22} {l['color']}  {l['desc']}")
    print(f"milestone to create: {MILESTONE['title']} — {MILESTONE['desc']}")
    print("existing milestones untouched; no label is deleted or redefined.")

    if not args.apply:
        print("\n[DRY-RUN] no remote changes made. Re-run with --apply (after user approval).")
        return 0

    failures: list[str] = []
    for l in missing:
        payload = json.dumps({
            "name": l["name"], "color": l["color"],
            "description": l["desc"],
        })
        rc, out = gh("api", f"repos/{args.repo}/labels", "-X", "POST",
                     "--input", "-", check=False) if False else (0, "")
        # gh api with stdin payload:
        proc = subprocess.run(
            ["gh", "api", f"repos/{args.repo}/labels", "-X", "POST",
             "--input", "-"],
            input=payload, capture_output=True, text=True)
        if proc.returncode != 0:
            failures.append(f"{l['name']}: {proc.stderr.strip()[:120]}")
        else:
            print(f"  created {l['name']}")
    # milestone (skip existing)
    rc, out = gh("api", f"repos/{args.repo}/milestones", "--jq", ".[].title", check=False)
    if rc == 0:
        titles = {t.strip() for t in out.splitlines()}
        if MILESTONE["title"] not in titles:
            m = json.dumps({"title": MILESTONE["title"], "description": MILESTONE["desc"]})
            proc = subprocess.run(
                ["gh", "api", f"repos/{args.repo}/milestones", "-X", "POST", "--input", "-"],
                input=m, capture_output=True, text=True)
            if proc.returncode != 0:
                failures.append(f"milestone: {proc.stderr.strip()[:120]}")
            else:
                print(f"  created milestone {MILESTONE['title']}")
    else:
        failures.append(f"milestone read: {out.strip()[:120]}")

    if failures:
        print("[REMOTE-FAIL] some mutations failed:", file=sys.stderr)
        for f in failures:
            print(f"  - {f}", file=sys.stderr)
        return 2
    print("[OK] all planned remote mutations applied (idempotent).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
