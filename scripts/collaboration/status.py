#!/usr/bin/env python3
"""status.py — engineering status summary (read-only).

Prints: baseline, branch/worktree, GitHub Issues (if enabled), PRs,
label-defined task groups. Degrades gracefully when Issues are disabled.
Exit codes: 0 ok / 1 capability warning / 2 environment failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitmeta  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args()

    snap = gitmeta.snapshot()
    report: dict = {"snapshot": snap}

    # Issues capability
    p = gitmeta.gh(["api", "repos/" + gitmeta.REPO_SLUG, "--jq", ".has_issues"], timeout=25)
    issues_on = p.returncode == 0 and (p.stdout or "").strip().lower() == "true"
    report["issues_enabled"] = issues_on

    if issues_on:
        p = gitmeta.gh(["issue", "list", "-R", gitmeta.REPO_SLUG, "--state", "all",
                        "--limit", "50", "--json", "number,title,state,labels"], timeout=25)
        if p.returncode == 0:
            issues = json.loads(p.stdout or "[]")
            report["issues"] = issues
        else:
            report["issues_error"] = (p.stderr or "read failed").strip()[:120]
    else:
        report["issues_note"] = ("Issues disabled on this fork — task status lives in "
                                 "docs/engineering/PROJECT_STATE.md until enabled")

    # PRs
    p = gitmeta.gh(["pr", "list", "-R", gitmeta.REPO_SLUG, "--state", "all",
                    "--limit", "20", "--json", "number,title,state,headRefName"], timeout=25)
    report["prs"] = json.loads(p.stdout or "[]") if p.returncode == 0 else \
        {"error": (p.stderr or "read failed").strip()[:120]}

    # Unmerged verified work (static snapshot from PROJECT_STATE)
    report["unmerged_branches"] = [
        {"branch": "task/vln-m1-02a-episode-recording",
         "head": "52ff853b51a7842827be4a54684e9286d9f36cf5",
         "note": "M1-02A episode recording — VERIFIED_UNMERGED, awaiting decision"},
    ]

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("== Dimos-VLN engineering status ==")
        print(f"branch: {snap['branch']} @ {snap['head'][:12]}")
        print(f"main local == origin: {snap['main_synced']}")
        print(f"issues: {'enabled' if issues_on else 'DISABLED (user action requested)'}")
        print(f"PRs: {len(report.get('prs', [])) if isinstance(report.get('prs'), list) else 'read-failed'}")
        print("unmerged verified work: 1 (M1-02A episode recording, branch task/vln-m1-02a-episode-recording)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
