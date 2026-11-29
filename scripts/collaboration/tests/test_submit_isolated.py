# Copyright 2025-2026 Dimensional Inc. — isolated-repo tests for submit_task
"""submit_task.py CLI behaviors in an ISOLATED temp git repo: clean tree
(the placeholder report is committed), one base commit + one work commit on
a task branch. The real validations run against the repo the process cwd
points at (no hardcoded root)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent


@pytest.fixture()
def isolated_repo(tmp_path: Path) -> Path:
    """Temp repo: main(base) -> task/collab-x(work + committed report file)."""
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=tmp_path,
                              capture_output=True, text=True, timeout=30)
    git("init", "-q", "-b", "main")
    (tmp_path / "f.txt").write_text("x")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "base")
    base = git("rev-parse", "HEAD").stdout.strip()
    git("checkout", "-q", "-b", "task/collab-x")
    (tmp_path / "g.txt").write_text("y")
    (tmp_path / "placeholder.json").write_text("{}")
    (tmp_path / "__base__").write_text(base)
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "work")
    return tmp_path


def run_submit(repo: Path, report_path: Path, *extra: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "submit_task.py"),
         "--report", str(report_path), *extra],
        cwd=repo, capture_output=True, text=True, timeout=60, env=env)


def _report(repo: Path, **over: object) -> dict:
    base = (repo / "__base__").read_text().strip()
    # real repo SHAs: implementation_sha == the work commit (HEAD before
    # the report commit); head_sha follows the report-commit convention
    # (== HEAD~1 at validation time, report-only trailing commit)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    r = {
        "schema_version": "1", "task_id": "T", "issue_number": None,
        "issue_url": None, "pr_number": None, "pr_url": None,
        "base_branch": "main", "base_sha": base, "head_sha": head,
        "implementation_sha": head, "branch": "task/collab-x",
        "executor": "claude-code", "execution_environment": {},
        "execution_start": "t", "execution_end": "t",
        "modified_files": [], "commits": [],
        "tests": [{"name": "unit", "command": "cmd", "environment": "local",
                    "exit_code": 0, "result": "PASS", "log": "l", "status": "PASS"}],
        "acceptance_checks": [], "artifacts": [], "known_issues": [],
        "blocked_items": [], "execution_status": "REVIEW_READY",
        "merge_authorized": False,
    }
    r.update(over)
    return r


def _write(repo: Path, report: dict, name: str = "artifacts/collab/t/r.json") -> Path:
    """Write the report file under artifacts/ (the real project convention:
    reports are evidence and live under artifacts/ or docs/) and commit it.
    __base__ is already committed."""
    p = repo / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report))
    subprocess.run(["git", "add", name], cwd=repo, capture_output=True, text=True)
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                    "commit", "-q", "-m", f"report {name}"],
                   cwd=repo, capture_output=True, text=True)
    return p


def test_rejects_invalid_test_status(isolated_repo: Path) -> None:
    r = _report(isolated_repo)
    r["tests"][0]["status"] = "maybe"
    p = _write(isolated_repo, r)
    out = run_submit(isolated_repo, p)
    assert out.returncode == 1
    assert "invalid test statuses" in out.stderr + out.stdout


def test_rejects_missing_required_field(isolated_repo: Path) -> None:
    r = _report(isolated_repo)
    del r["base_sha"]
    p = _write(isolated_repo, r)
    out = run_submit(isolated_repo, p)
    assert out.returncode == 1
    assert "missing required fields" in out.stderr + out.stdout


def test_rejects_report_branch_mismatch(isolated_repo: Path) -> None:
    r = _report(isolated_repo, branch="task/somewhere-else")
    p = _write(isolated_repo, r)
    out = run_submit(isolated_repo, p)
    assert out.returncode == 1
    assert "report branch" in out.stderr + out.stdout


def test_valid_report_dryrun_does_not_push(isolated_repo: Path) -> None:
    r = _report(isolated_repo)
    p = _write(isolated_repo, r)
    out = run_submit(isolated_repo, p)  # no --push
    assert out.returncode == 0, out.stderr + out.stdout
    assert "[DRY-RUN]" in out.stdout
    assert "no push/PR performed" in out.stdout


def test_merge_authorized_report_is_blocked(isolated_repo: Path) -> None:
    """A report claiming merge authorization must block the push path —
    this script never merges and refuses to carry that claim."""
    r = _report(isolated_repo, merge_authorized=True)
    p = _write(isolated_repo, r)
    out = run_submit(isolated_repo, p, "--push")
    blob = out.stderr + out.stdout
    assert out.returncode in (1, 2, 3)
    assert "merge_authorized" in blob or "never merges" in blob


def test_push_without_remote_fails_loudly_not_silently(isolated_repo: Path) -> None:
    """No 'origin' remote in the isolated repo: --push must FAIL with an
    explicit remote error — never report success (task §G requirement)."""
    r = _report(isolated_repo)
    p = _write(isolated_repo, r)
    out = run_submit(isolated_repo, p, "--push")
    assert out.returncode == 3  # REMOTE-FAIL, explicit
    assert "REMOTE-FAIL" in out.stderr + out.stdout or "push failed" in out.stderr
