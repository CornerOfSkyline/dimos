#!/usr/bin/env python3
"""gitmeta.py — shared git/gh helpers for collaboration scripts.

Library module (imported by doctor/status/start/submit/revise); also
runnable directly for a quick repo snapshot:
    python3 gitmeta.py            # prints JSON snapshot
    python3 gitmeta.py --check-remote  # verifies local vs remote refs
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
REPO_SLUG = "CornerOfSkyline/dimos"


def git(args: list[str], cwd: Path | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    """git with list args (no shell), captured. cwd defaults to the
    CALLER's current directory when the process runs inside another repo
    (isolated test repos) — REPO_ROOT is only the import-time default for
    direct script execution."""
    return subprocess.run(["git", *args], cwd=cwd or Path.cwd(),
                          capture_output=True, text=True, timeout=timeout)


def gh(args: list[str], timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout)


def snapshot() -> dict:
    """Read-only repo snapshot (branch, head, dirty, remotes, base)."""
    def out(proc: subprocess.CompletedProcess) -> str:
        return ((proc.stdout or "") + (proc.stderr or "")).strip()
    branch = out(git(["rev-parse", "--abbrev-ref", "HEAD"])) or "?"
    head = out(git(["rev-parse", "HEAD"])) or "?"
    dirty = [l for l in out(git(["status", "--porcelain"])).splitlines()
             if l.strip() and "dimos_repo_git_backup" not in l]
    remotes = {}
    for line in out(git(["remote", "-v"])).splitlines():
        parts = line.split()
        if len(parts) == 3:
            remotes.setdefault(parts[0], {})[parts[2].strip("()")] = parts[1]
    main_sha = out(git(["rev-parse", "main"])) or None
    origin_main = out(git(["rev-parse", "origin/main"])) or None
    return {
        "repo_root": str(REPO_ROOT),
        "branch": branch,
        "head": head,
        "dirty_files": dirty,
        "remotes": remotes,
        "main_local": main_sha,
        "origin_main": origin_main,
        "main_synced": main_sha == origin_main and main_sha is not None,
    }


def check_remote(timeout: int = 60) -> dict:
    """Fetch (safe) and verify local main vs origin/main; returns status."""
    fetch = git(["fetch", "origin", "main", "--quiet"], timeout=timeout)
    if fetch.returncode != 0:
        return {"ok": False, "error": "fetch failed (network?) — no success reported"}
    snap = snapshot()
    return {
        "ok": snap["main_synced"],
        "local": snap["main_local"],
        "origin": snap["origin_main"],
        "note": "local == origin/main" if snap["main_synced"]
                else "DIVERGED: local main != origin/main — investigate before work",
    }


if __name__ == "__main__":
    if "--check-remote" in sys.argv:
        print(json.dumps(check_remote(), indent=2))
        rc = 0
    else:
        print(json.dumps(snapshot(), indent=2))
        rc = 0
    sys.exit(rc)
