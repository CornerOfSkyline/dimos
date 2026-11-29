# Copyright 2025-2026 Dimensional Inc. — OFFLINE, deterministic unit tests.
"""REWORK-01 R1: every test is offline — gh/git network paths are mocked
or run against local fixtures. The previous live-API tests (labels dry-run
hitting GitHub, doctor/status live queries) failed CI exactly because CI
has no authenticated gh; those behaviors are now covered by offline
mocked-transport tests plus --help contract checks that need no network."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
ROOT = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))


def run_py(module: str, *args: str) -> subprocess.CompletedProcess:
    """Run a script with argv; NO network expectation — only offline-safe
    commands (help, blocked-paths) are invoked here."""
    return subprocess.run([sys.executable, str(SCRIPTS / module), *args],
                          cwd=ROOT, capture_output=True, text=True, timeout=60)


# -- start_task.slugify --------------------------------------------------------

def test_slugify() -> None:
    import start_task  # noqa: PLC0415
    assert start_task.slugify("VLN-COLLAB-SMOKE-01") == "task/vln-collab-smoke-01"
    assert start_task.slugify("M2_04 A") == "task/m2-04-a"
    assert start_task.slugify("") == ""


# -- submit vocabulary ---------------------------------------------------------

def test_report_required_fields_vocabulary() -> None:
    import submit_task  # noqa: PLC0415
    assert "task_id" in submit_task.REPORT_REQUIRED
    assert {"PASS", "FAIL", "SKIPPED", "NOT_RUN", "BLOCKED"} == submit_task.TEST_STATUSES
    assert "pass" not in submit_task.TEST_STATUSES
    assert "OK" not in submit_task.TEST_STATUSES


# -- revise: production parser on the fixture (R4: no duplicated regex) --------

def test_revise_fixture_uses_production_parser() -> None:
    import revise_task as rt  # noqa: PLC0415
    blob = (HERE / "fixtures/review_body.md").read_text()
    parsed = rt.parse_gate_review(blob)
    assert parsed is not None
    assert parsed["verdict"] == "REWORK_REQUIRED"
    assert parsed["reviewed_head_sha"] == "1" * 40
    assert len(parsed["must_fix"]) == 2


def test_revise_cli_blocked_without_issue_or_pr() -> None:
    """Offline-safe: the CLI's argument-missing path needs no network."""
    out = run_py("revise_task.py")
    assert out.returncode == 2
    assert "BLOCKED" in out.stdout + out.stderr


# -- doctor / status / labels: offline contract checks --------------------------

def test_doctor_help_needs_no_network() -> None:
    out = run_py("doctor.py", "--help")
    assert out.returncode == 0 and "usage" in out.stdout.lower()


def test_status_help_needs_no_network() -> None:
    out = run_py("status.py", "--help")
    assert out.returncode == 0 and "--json" in out.stdout


def test_labels_help_declares_apply_optin() -> None:
    out = run_py("labels.py", "--help")
    assert out.returncode == 0 and "--apply" in out.stdout


def test_labels_dry_run_is_the_default(monkeypatch, capsys) -> None:
    """Offline dry-run: the gh read is MOCKED (CI has no auth). Asserts
    the same contract as the previous live test — list planned labels,
    zero remote mutation, DRY-RUN note — without any network."""
    import labels  # noqa: PLC0415

    monkeypatch.setattr(labels, "read_all_labels",
                        lambda repo: ({"status:ready"}, None))
    monkeypatch.setattr(labels, "read_milestone_titles",
                        lambda repo: (set(), None))
    monkeypatch.setattr(labels, "create_label",
                        lambda repo, l: (True, None))
    monkeypatch.setattr(labels, "create_milestone",
                        lambda repo: (True, None))
    old = sys.argv
    try:
        sys.argv = ["labels.py"]
        rc = labels.main()
    finally:
        sys.argv = old
    blob = capsys.readouterr().out
    assert rc == 0
    assert "[DRY-RUN]" in blob and "no remote changes made" in blob
    assert "status:running" in blob  # planned creation listed


def test_labels_apply_reports_env_fail_not_success(monkeypatch, capsys) -> None:
    """A failed read is ENV-FAIL with the classified cause — the CI
    failure mode (unauthenticated gh) is now explicit, never a fake list."""
    import labels  # noqa: PLC0415
    monkeypatch.setattr(labels, "read_all_labels",
                        lambda repo: (set(), "network"))
    old = sys.argv
    try:
        sys.argv = ["labels.py", "--apply"]
        rc = labels.main()
    finally:
        sys.argv = old
    err = capsys.readouterr().err
    assert rc == 1 and "ENV-FAIL" in err and "network" in err


# -- gitmeta ---------------------------------------------------------------------

def test_gitmeta_snapshot_shapes() -> None:
    import gitmeta  # noqa: PLC0415
    snap = gitmeta.snapshot()
    assert snap["branch"] and set(snap) >= {"branch", "head", "main_local",
                                            "origin_main", "main_synced",
                                            "user_untracked_backups",
                                            "remote_hosts"}
    assert isinstance(snap["main_synced"], bool)
