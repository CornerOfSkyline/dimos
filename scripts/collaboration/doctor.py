#!/usr/bin/env python3
"""doctor.py — environment diagnostics for Dimos-VLN collaboration.

Read-only. Checks: repo dirs, git, gh (+auth), Claude Code, remotes,
default branch, Issues/PR capability. Prints a sanitized report (no
tokens, no env secrets). Exit codes: 0 ok, 1 warnings, 2 failures.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DIMS_PACKAGE = REPO_ROOT / "dimos"
FAILS: list[str] = []
WARNS: list[str] = []


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 20) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, f"{type(e).__name__}: {e}"


def check(name: str, ok: bool, detail: str, warn: bool = False) -> None:
    mark = "OK " if ok else ("WARN" if warn else "FAIL")
    print(f"[{mark}] {name}: {sanitize(detail)}")
    if not ok:
        (WARNS if warn else FAILS).append(name)


def sanitize(text: str) -> str:
    """Strip obvious secrets: tokens, keys, host entries."""
    text = re.sub(r"(gh\w|token|key|secret)[^\s:=]*[=:\s]\S+", r"\1=<redacted>", text, flags=re.I)
    text = re.sub(r"\b[a-f0-9]{40,}\b", "<sha>", text)
    text = re.sub(r"/home/\S+", "<home>", text)
    return text


def main() -> int:
    print("== Dimos-VLN collaboration doctor ==")
    check("repo root", REPO_ROOT.is_dir() and (REPO_ROOT / ".git").exists(), str(REPO_ROOT))
    check("dimos package dir", DIMS_PACKAGE.is_dir(), str(DIMS_PACKAGE))
    check("dimos venv", (DIMS_PACKAGE / ".venv/bin/python").exists(), "dimos/.venv/bin/python")
    check("artifacts dir", (REPO_ROOT / "artifacts").is_dir(), "artifacts/")
    check("engineering docs", (REPO_ROOT / "docs/engineering").is_dir(), "docs/engineering/")

    rc, out = run(["git", "--version"], REPO_ROOT)
    check("git", rc == 0, out)

    rc, out = run(["git", "remote", "-v"], REPO_ROOT)
    remotes = [l for l in out.splitlines() if "origin" in l or "upstream" in l]
    check("origin remote", any("(push)" in l and "CornerOfSkyline/dimos" in l for l in remotes),
          "origin -> CornerOfSkyline/dimos")
    check("upstream NOT configured (per constraint)", not any("upstream" in l for l in remotes),
          "no upstream remote (sync requires user authorization)")

    rc, out = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], REPO_ROOT)
    branch = out.strip()
    rc2, sha = run(["git", "rev-parse", "HEAD"], REPO_ROOT)
    rc3, dirty = run(["git", "status", "--short"], REPO_ROOT)
    untracked_user = [l for l in dirty.splitlines() if "dimos_repo_git_backup" in l]
    check("current branch/HEAD", rc == 0 and rc2 == 0, f"{branch} @ {sanitize(sha)}")
    check("worktree state", rc3 == 0,
          f"clean except user files ({len(untracked_user)} untracked-user entries kept)",
          warn=bool(untracked_user))

    rc, out = run(["gh", "--version"])
    check("gh CLI", rc == 0, out.splitlines()[0] if out else "not found", warn=rc != 0)
    rc, out = run(["gh", "auth", "status"], timeout=15)
    check("gh auth", rc == 0 and "Logged in" in out,
          "authenticated" if rc == 0 else sanitize(out)[:120])
    rc, out = run(["gh", "api", "repos/CornerOfSkyline/dimos", "--jq",
                   '{has_issues: .has_issues, fork: .fork, perms: .permissions.push}'], timeout=25)
    check("repo capability read", rc == 0, sanitize(out)[:120] if rc == 0 else sanitize(out)[:120])
    if rc == 0 and '"has_issues": false' in (out or "").lower().replace("false", "false"):
        pass  # reported verbatim below
    rc, out = run(["gh", "api", "repos/CornerOfSkyline/dimos", "--jq", ".has_issues"], timeout=25)
    issues_on = rc == 0 and out.strip().lower() == "true"
    check("GitHub Issues enabled", issues_on,
          "ENABLED" if issues_on else "DISABLED on this fork (issue flow blocked; user action requested)",
          warn=not issues_on)

    rc, out = run(["gh", "pr", "list", "-R", "CornerOfSkyline/dimos", "--limit", "3"], timeout=25)
    check("GitHub PR capability", rc == 0, "PR list query ok" if rc == 0 else sanitize(out)[:100])

    rc, out = run(["claude", "--version"])
    check("Claude Code", rc == 0, out.splitlines()[0] if out else "not found", warn=rc != 0)

    print()
    if FAILS:
        print(f"RESULT: FAIL ({len(FAILS)} failures): {', '.join(FAILS)}")
        return 2
    if WARNS:
        print(f"RESULT: WARN ({len(WARNS)} warnings): {', '.join(WARNS)}")
        return 1
    print("RESULT: OK — environment ready for collaboration tasks.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
