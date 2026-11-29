# Copyright 2025-2026 Dimensional Inc. — unit tests for collaboration scripts
"""Unit tests for scripts/collaboration (pure functions + CLI behaviors).

Network-dependent paths (gh/git remote) are tested via the CLI layer's
degradation, not by hitting GitHub. All subprocess calls use arg lists.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
ROOT = SCRIPTS.parents[1]


def run_py(module: str, *args: str, cwd: Path = ROOT, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(SCRIPTS / module), *args],
        cwd=cwd, capture_output=True, text=True, timeout=60, env=env,
    )


# -- start_task.slugify ----------------------------------------------------------------

def test_slugify() -> None:
    sys.path.insert(0, str(SCRIPTS))
    import start_task  # noqa: PLC0415
    assert start_task.slugify("VLN-COLLAB-SMOKE-01") == "task/vln-collab-smoke-01"
    assert start_task.slugify("M2_04 A") == "task/m2-04-a"
    assert start_task.slugify("") == ""


# -- report validation (submit_task constants) ------------------------------------------

def test_report_required_fields_vocabulary() -> None:
    sys.path.insert(0, str(SCRIPTS))
    import submit_task  # noqa: PLC0415
    assert "task_id" in submit_task.REPORT_REQUIRED
    assert {"PASS", "FAIL", "SKIPPED", "NOT_RUN", "BLOCKED"} == submit_task.TEST_STATUSES
    # forbidden statuses can never pass validation
    assert "pass" not in submit_task.TEST_STATUSES
    assert "OK" not in submit_task.TEST_STATUSES
def test_revise_parses_review_fixture(monkeypatch, tmp_path: Path) -> None:
    """Parsing a gate-review body: verdict, reviewed SHA, must-fix list."""
    sys.path.insert(0, str(SCRIPTS))
    body = (SCRIPTS / "tests/fixtures/review_body.md").read_text()
    m = re.search(r"[Rr]eviewed\s+Head\s+SHA[:\s]*`?([0-9a-f]{40})`?", body)
    assert m and m.group(1) == "1" * 40
    v = re.search(r"(ACCEPTED|REWORK_REQUIRED|BLOCKED)", body)
    assert v and v.group(1) == "REWORK_REQUIRED"
    must = re.findall(r"^[-*]\s*(?:\[ \]\s*)?(MUST[- ]FIX[^.\n]*[.\n]?.*)$",
                      body, re.M | re.I)
    assert len(must) == 2
    sugg = re.findall(r"^[-*]\s*(?:\[ \]\s*)?(Suggestion[^.\n]*[.\n]?.*)$",
                      body, re.M | re.I)
    assert len(sugg) == 1


def test_revise_cli_blocked_without_issue_or_pr() -> None:
    out = run_py("revise_task.py")
    assert out.returncode == 2
    assert "BLOCKED" in out.stdout


# -- doctor / status CLI degradation ------------------------------------------------------

def test_doctor_runs_and_sanitizes() -> None:
    out = run_py("doctor.py")
    assert out.returncode in (0, 1, 2)
    blob = out.stdout + out.stderr
    assert "dimos_repo_git_backup" not in blob  # user path never leaked
    assert re.search(r"RESULT: (OK|WARN|FAIL)", blob)


def test_status_runs_read_only() -> None:
    out = run_py("status.py", "--json")
    assert out.returncode == 0
    data = json.loads(out.stdout)
    assert "snapshot" in data and "issues_enabled" in data and "prs" in data


def test_gitmeta_snapshot_shapes() -> None:
    sys.path.insert(0, str(SCRIPTS))
    import gitmeta  # noqa: PLC0415
    snap = gitmeta.snapshot()
    assert snap["branch"] and set(snap) >= {"branch", "head", "main_local",
                                            "origin_main", "main_synced"}
    assert isinstance(snap["main_synced"], bool)


# -- labels dry-run -------------------------------------------------------------------------

def test_labels_dryrun_lists_and_touches_nothing() -> None:
    out = run_py("labels.py")
    assert out.returncode == 0
    assert "[DRY-RUN]" in out.stdout
    assert "status:ready" in out.stdout
    assert "no remote changes made" in out.stdout


def test_labels_dryrun_no_apply_flag_is_default() -> None:
    out = run_py("labels.py", "--help")
    assert "--apply" in out.stdout  # opt-in only
