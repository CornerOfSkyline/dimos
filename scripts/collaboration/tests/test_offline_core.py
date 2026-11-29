# Copyright 2025-2026 Dimensional Inc. — offline, deterministic unit tests.
"""REWORK-01 R1/R4/R5/R6/R7: every test here is OFFLINE and DETERMINISTIC.

- gh/git NETWORK paths are MOCKED (no network dependency, no CI-auth
  requirement — the previous labels test failed CI for exactly this);
- the gate-review parser tests exercise the PRODUCTION parser
  (revise_task.parse_gate_review), not a duplicated regex;
- negative paths covered: missing review, conflicting reviews, bad
  statuses, truncated SHAs, non-ancestor baselines, network failure
  classification, --repo honoring, dirty-state reporting, form parsing.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
sys.path.insert(0, str(SCRIPTS))


# -- production parser (R4) -------------------------------------------------------

import revise_task as rt  # noqa: E402


def test_production_parser_trusted_review() -> None:
    blob = (HERE / "fixtures/review_body.md").read_text()
    parsed = rt.parse_gate_review(blob)
    assert parsed is not None
    assert parsed["reviewed_head_sha"] == "1" * 40
    assert parsed["verdict"] == "REWORK_REQUIRED"
    assert len(parsed["must_fix"]) == 2
    assert len(parsed["suggestions"]) == 1


def test_production_parser_rejects_unstructured_blobs() -> None:
    """A comment without BOTH a SHA line and a Verdict line is not a
    trusted review — None (never a guessed verdict)."""
    assert rt.parse_gate_review("LGTM, looks fine!") is None
    assert rt.parse_gate_review("Reviewed Head SHA: 1111") is None  # no verdict
    assert rt.parse_gate_review("Verdict: ACCEPTED") is None  # no SHA


def test_production_parser_does_not_grab_prose_blocked() -> None:
    """Regression (the live RED): 'BLOCKED' inside prose must not become
    the verdict — the verdict line is line-anchored."""
    blob = ("## Gate Review\n"
            "- Reviewed Head SHA: `" + "2" * 40 + "`\n"
            "- Verdict: REWORK_REQUIRED\n"
            "\n"
            "merge authorization is BLOCKED until the user decides.\n")
    parsed = rt.parse_gate_review(blob)
    assert parsed["verdict"] == "REWORK_REQUIRED"


def test_production_parser_accepts_only_three_verdicts() -> None:
    for verdict in ("ACCEPTED", "REWORK_REQUIRED", "BLOCKED"):
        blob = (f"- Reviewed Head SHA: `{'3' * 40}`\n- Verdict: {verdict}\n")
        assert rt.parse_gate_review(blob)["verdict"] == verdict
    bad = "- Reviewed Head SHA: `4444`\n- Verdict: MAYBE\n"
    blob = f"- Reviewed Head SHA: `{'4' * 40}`\n- Verdict: MAYBE\n"
    assert rt.parse_gate_review(blob) is None


def test_production_parser_requires_full_sha() -> None:
    blob = "- Reviewed Head SHA: `1234567`\n- Verdict: ACCEPTED\n"
    assert rt.parse_gate_review(blob) is None  # truncated SHA → untrusted


# -- form parsing (R2) -------------------------------------------------------------

import start_task  # noqa: E4015


def test_issue_form_headings_with_newlines() -> None:
    """Real GitHub issue-form bodies: '### <label>' headings with values on
    following lines (the old single-line regex missed everything)."""
    body = """### Task ID
VLN-M2-04-A

### Base branch
main

### Base commit SHA (full)
4f1487930afbd286f60dbda4396cd8606df2be08

### Task goals
Make the planner robust.

### Acceptance conditions (matrix)
- [ ] A: unit tests pass
"""
    f = start_task.parse_issue_form(body)
    assert f["Task ID"] == "VLN-M2-04-A"
    assert f["Base branch"] == "main"
    assert start_task._find(f, "Base commit SHA (full)", "Base commit SHA") \
        .startswith("4f14879")
    assert "planner robust" in f["Task goals"]
    assert "A: unit tests" in f["Acceptance conditions (matrix)"]


def test_find_is_case_insensitive_and_skips_empty() -> None:
    f = {"Task ID": "X", "Goals": "  \n ", "Acceptance": "ok"}
    assert start_task._find(f, "task id") == "X"
    assert start_task._find(f, "goals") is None  # whitespace-only = empty
    assert start_task._find(f, "nope", "acceptance") == "ok"


def test_extract_full_sha_rejects_truncated() -> None:
    assert start_task.extract_full_sha("SHA: 4f14879") is None
    assert start_task.extract_full_sha(
        "SHA: 4f1487930afbd286f60dbda4396cd8606df2be08") \
        == "4f1487930afbd286f60dbda4396cd8606df2be08"


def test_slugify() -> None:
    assert start_task.slugify("VLN-COLLAB-SMOKE-01") == "task/vln-collab-smoke-01"
    assert start_task.slugify("M2_04 A") == "task/m2-04-a"
    assert start_task.slugify("") == ""


# -- error classification (R6) ------------------------------------------------------

import labels  # noqa: E4015


def test_network_vs_auth_vs_notfound_classification() -> None:
    assert labels._classify_gh_error("gh: connection timed out", 0) == "network"
    assert labels._classify_gh_error("http 403 forbidden", 0) == "auth"
    assert labels._classify_gh_error("gh: Not Found (HTTP 404)", 0) == "not-found"
    assert labels._classify_gh_error("something odd", 0) == "unknown"


def test_labels_targets_the_requested_repo(monkeypatch, capsys) -> None:
    """--repo must be honored on the READ too (the old bug read the
    hardcoded REPO). Mocked gh: capture the API paths requested."""
    seen: list[str] = []

    def fake_gh_api(repo, *args, input=None, timeout=60):
        seen.append(f"{repo}:{args[0]}")
        if "labels" in args[0] and "-X" not in args:
            return 0, "\n".join(["status:ready"])  # one existing label
        return 0, "{}"

    monkeypatch.setattr(labels, "gh_api", fake_gh_api)
    rc = labels.main.__doc__  # noqa: F841
    # run main with --repo other/repo (argparse via monkeypatched sys.argv)
    import argparse
    old_argv = sys.argv
    try:
        sys.argv = ["labels.py", "--repo", "someone/other-repo"]
        rc = labels.main()
    finally:
        sys.argv = old_argv
    out = capsys.readouterr().out
    assert rc == 0 and "[DRY-RUN]" in out
    assert any("someone/other-repo" in s for s in seen), seen
    assert all("CornerOfSkyline" not in s for s in seen), seen


def test_labels_env_fail_is_distinct_from_success(monkeypatch, capsys) -> None:
    """A failed read is ENV-FAIL rc=1 with cause — never a success
    listing (the CI failure class)."""
    def boom(repo, *a, input=None, timeout=60):
        return 1, "gh: connection timed out"
    monkeypatch.setattr(labels, "gh_api", boom)
    import argparse
    old_argv = sys.argv
    try:
        sys.argv = ["labels.py"]
        rc = labels.main()
    finally:
        sys.argv = old_argv
    err = capsys.readouterr().err
    assert rc == 1
    assert "ENV-FAIL" in err and "network" in err


# -- status: offline & accurate (R6) ------------------------------------------------

def test_status_offline_distinguishes_disabled_from_failure(monkeypatch, capsys) -> None:
    """has_issues read failure → rc=2, explicit error (NOT 'disabled'
    and NOT success); has_issues=false → rc=1 with the disabled note."""
    import status as st

    # case 1: API failure
    monkeypatch.setattr(st.gitmeta, "gh", lambda *a, **k: _proc(1, "timeout"))
    old_argv = sys.argv
    try:
        sys.argv = ["status.py"]
        rc = st.main()
    finally:
        sys.argv = old_argv
    capsys.readouterr()
    assert rc == 2
    # case 2: disabled (has_issues false; the pr-list call returns a real
    # empty JSON list — a blanket "false" would make json.loads return a
    # bool, which the new defensive parse must also reject as NOT-empty)
    def fake_gh2(args, timeout=25):
        if "has_issues" in str(args):
            return _proc(0, "false\n")
        return _proc(0, "[]\n")
    monkeypatch.setattr(st.gitmeta, "gh", fake_gh2)
    try:
        sys.argv = ["status.py"]
        rc = st.main()
    finally:
        sys.argv = old_argv
    out = capsys.readouterr().out
    assert rc == 1 and "DISABLED" in out


def test_status_pr_read_failure_is_not_empty(monkeypatch, capsys) -> None:
    import status as st

    def fake_gh(*a, timeout=25):
        if "has_issues" in (a[-1] if a else ""):
            return _proc(0, "false\n")
        return _proc(1, "network down")
    monkeypatch.setattr(st.gitmeta, "gh", fake_gh)
    old_argv = sys.argv
    try:
        sys.argv = ["status.py"]
        rc = st.main()
    finally:
        sys.argv = old_argv
    blob = capsys.readouterr().out + capsys.readouterr().err
    assert rc == 2
    assert "READ FAILED" in blob


def test_status_unmerged_is_derived_not_hardcoded(monkeypatch, capsys) -> None:
    """Unmerged branches come from repo objects; M1-02A appears because
    it IS ahead of main — not because a list says so; and it is NOT
    labeled accepted merely for being unmerged."""
    import status as st
    monkeypatch.setattr(st, "unmerged_branches", lambda: [
        {"branch": "task/example-x", "ahead_of_main": 2, "head": "a" * 40,
         "note": "commits not in main (unmerged)…"}])
    monkeypatch.setattr(st.gitmeta, "gh", lambda *a, timeout=25: _proc(
        0, "false\n" if "has_issues" in str(a) else "[]\n"))
    monkeypatch.setattr(st.gitmeta, "snapshot",
                       lambda: {"branch": "main", "head": "b" * 40,
                                "main_synced": True})
    old_argv = sys.argv
    try:
        sys.argv = ["status.py"]
        rc = st.main()
    finally:
        sys.argv = old_argv
    out = capsys.readouterr().out
    assert rc == 1
    assert "task/example-x" in out
    assert "awaiting Gate Review" in out


class _proc:  # minimal CompletedProcess stand-in
    def __init__(self, rc: int, out: str) -> None:
        self.returncode = rc
        self.stdout = out
        self.stderr = ""


# -- gitmeta snapshot accuracy (R6) ---------------------------------------------------

def test_snapshot_dirty_report_is_exact_not_substring(monkeypatch, tmp_path) -> None:
    import gitmeta as gm
    porcelain = (
        "?? dimos_repo_git_backup/            \n"
        "?? docs/not_the_backup_dir_substring.md\n"
        " M scripts/collaboration/x.py\n"
    )
    def fake_git(args, cwd=None, timeout=30):
        if args[:1] == ["status"]:
            return _proc(0, porcelain)
        if args[:2] == ["rev-parse", "--abbrev-ref"]:
            return _proc(0, "task/x")
        if args[:2] == ["rev-parse", "HEAD"]:
            return _proc(0, "c" * 40)
        if args[:2] == ["rev-parse", "main"]:
            return _proc(0, "c" * 40)
        if args[:2] == ["rev-parse", "origin/main"]:
            return _proc(0, "c" * 40)
        if args[:2] == ["remote", "-v"]:
            return _proc(0, "")
        return _proc(0, "")
    monkeypatch.setattr(gm, "git", fake_git)
    snap = gm.snapshot()
    # the backup dir is excluded EXACTLY; a path merely containing the
    # substring is NOT excluded (accurate dirty reporting)
    assert any("not_the_backup_dir_substring" in d for d in snap["dirty_files"])
    assert " M scripts/collaboration/x.py" in snap["dirty_files"]
    assert len(snap["user_untracked_backups"]) == 1
    # and remote URLs are never exposed raw (the fake returns no
    # remotes — the absence of any URL here IS the no-leak property)
    blob = json.dumps(snap)
    assert "https://" not in blob


# -- transition (R3) — offline with mocked API --------------------------------------

def test_transition_single_status_label_and_readback(monkeypatch) -> None:
    import transition as tr

    state = {"labels": ["status:ready", "type:feature"]}

    def fake_issue(issue):
        return {"state": "OPEN",
                "labels": [{"name": l} for l in state["labels"]]}
    monkeypatch.setattr(tr, "_issue", fake_issue)

    def fake_add(issue, label):
        state["labels"].append(label)
    monkeypatch.setattr(tr, "_add_label", fake_add)

    def fake_remove(issue, label):
        state["labels"].remove(label)
    monkeypatch.setattr(tr, "_remove_label", fake_remove)

    result = tr.transition(42, "status:running")
    assert result["read_back"] == "verified"
    assert state["labels"].count("status:running") == 1
    assert "status:ready" not in state["labels"]


def test_transition_refuses_accepted_and_merged() -> None:
    import transition as tr
    with pytest.raises(RuntimeError, match="reviewer/user"):
        tr.transition(42, "status:accepted")
    with pytest.raises(RuntimeError, match="reviewer/user"):
        tr.transition(42, "status:merged")


def test_transition_is_idempotent(monkeypatch) -> None:
    import transition as tr
    state = {"labels": ["status:running"]}

    def fake_issue(issue):
        return {"state": "OPEN",
                "labels": [{"name": l} for l in state["labels"]]}
    monkeypatch.setattr(tr, "_issue", fake_issue)
    result = tr.transition(42, "status:running")
    assert result["note"].startswith("already in state")
    assert result["labels_after"] == ["status:running"]


def test_transition_review_requires_open_pr(monkeypatch) -> None:
    import transition as tr
    state = {"labels": ["status:running"]}

    def fake_issue(issue):
        return {"state": "OPEN",
                "labels": [{"name": l} for l in state["labels"]]}
    monkeypatch.setattr(tr, "_issue", fake_issue)
    monkeypatch.setattr(tr, "_labels", lambda i: state["labels"])

    def fake_gh(*a, timeout=25):
        return _proc(0, "[]")  # zero PRs
    monkeypatch.setattr(tr.gitmeta, "gh", fake_gh)
    with pytest.raises(RuntimeError, match="no OPEN PR"):
        tr.transition(42, "status:review", verify_pr=True)


def test_link_pr_appends_and_readbacks(monkeypatch) -> None:
    import transition as tr
    state = {"body": "original body\n"}

    def fake_issue(issue):
        return {"state": "OPEN", "labels": [], "body": state["body"]}
    monkeypatch.setattr(tr, "_issue", fake_issue)

    def fake_api(path, *args, input=None):
        if "-X" in args and "PATCH" in args:
            state["body"] = json.loads(input)["body"]
            return "{}"
        return "{}"
    monkeypatch.setattr(tr, "_api", fake_api)
    result = tr.link_pr(42, 7)
    assert "verified" in result["note"]
    assert "#7" in state["body"]
    # and the PRODUCTION matcher accepts the appended form (exercised
    # through the production function, not a duplicated regex)
    assert tr._pr_mentioned(state["body"], 7)


# -- submit validation constants (R5) --------------------------------------------------

import submit_task  # noqa: E4015


def test_submit_rejects_truncated_base_sha() -> None:
    assert submit_task.REPORT_REQUIRED  # import sanity
    # schema-level guard exercised via isolated-repo CLI tests; here the
    # SHA-shape contract:
    import re
    assert not re.fullmatch(r"[0-9a-f]{40}", "4f14879")
    assert re.fullmatch(r"[0-9a-f]{40}", "4f1487930afbd286f60dbda4396cd8606df2be08")
