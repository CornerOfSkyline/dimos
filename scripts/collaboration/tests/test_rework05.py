# Copyright 2025-2026 Dimensional Inc. — SMOKE-01 CI-selection tests.
"""VLN-COLLAB-SMOKE-01 D4: the agent-check report step must validate the
reports CHANGED by the PR strictly against the actual PR head, while
historical (unchanged) reports are validated in BOUND mode against their
own recorded head — never against an unrelated PR head.

Real isolated git repositories are used; production functions
(`validate_report.validate`, `validate_pr_reports.run`,
`validate_report.is_evidence_path`) execute for real.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
ROOT = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))

REPORT_OLD = "artifacts/collaboration/vln-collab-00/execution_report.json"
EVID_OLD = "artifacts/collaboration/vln-collab-00/evidence.log"
REPORT_NEW = "artifacts/collaboration/vln-collab-smoke-01/execution_report.json"
EVID_NEW = "artifacts/collaboration/vln-collab-smoke-01/evidence.log"


def _g(repo: Path, *a: str) -> str:
    p = subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True)
    return (p.stdout or "").strip()


def _commit(repo: Path, msg: str, files: dict[str, str]) -> str:
    for name, content in files.items():
        fp = repo / name
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content)
    _g(repo, "add", "-A")
    _g(repo, "-c", "user.email=t@e.c", "-c", "user.name=t", "commit", "-q",
       "-m", msg)
    return _g(repo, "rev-parse", "HEAD")


def _report(base: str, impl: str, head: str, artifacts: list[str]) -> str:
    return json.dumps({"schema_version": "1", "task_id": "T",
                       "base_branch": "main", "base_sha": base,
                       "implementation_sha": impl, "branch": "task/x",
                       "head_sha": head, "executor": "c", "tests": [],
                       "execution_status": "PARTIAL",
                       "artifacts": artifacts})


def _fixture(tmp_path: Path) -> dict:
    """C1 base -> C2 old code -> C3 old report -> C4 PR BASE ->
    C5 new code -> C6 new report (PR HEAD)."""
    repo = tmp_path / "r"
    repo.mkdir()
    _g(repo, "init", "-q")
    c1 = _commit(repo, "base", {"base.txt": "b\n"})
    c2 = _commit(repo, "old code", {"scripts_old.py": "x\n"})
    c3 = _commit(repo, "old report", {
        REPORT_OLD: _report(c1, c2, c2, [EVID_OLD]),
        EVID_OLD: "old evidence\n"})
    # non-canonical sandbox evidence already on the PR BASE (unchanged by
    # the PR later) — it must be explicitly ignored, never gated
    c4 = _commit(repo, "pr base", {
        "main_marker.txt": "m\n",
        "artifacts/collaboration/vln-collab-00/smoke_execution_report.json":
            json.dumps({"merge_authorized": True, "base_sha": "x"})})
    c5 = _commit(repo, "new code", {"scripts_new.py": "y\n"})
    c6 = _commit(repo, "new report", {
        REPORT_NEW: _report(c4, c5, c5, [EVID_NEW]),
        EVID_NEW: "new evidence\n"})
    return {"repo": repo, "c1": c1, "c2": c2, "c3": c3, "c4": c4,
            "c5": c5, "c6": c6}


def test_selector_new_strict_historical_bound(tmp_path) -> None:
    """The core fix: the new report is validated STRICTLY against the PR
    head; the historical report is validated in BOUND mode (its own head),
    never compared with the unrelated PR head."""
    import validate_pr_reports as vpr
    f = _fixture(tmp_path)
    rc, msgs, info = vpr.run(f["repo"], pr_head=f["c6"], base=f["c4"])
    blob = "\n".join(msgs)
    assert rc == 0, blob
    assert REPORT_NEW in info["strict"], info
    assert REPORT_OLD in info["bound"], info
    assert "strict" in blob.lower() and "bound" in blob.lower(), blob


def test_changed_report_with_wrong_head_fails(tmp_path) -> None:
    """A report CHANGED by the PR is strictly gated — a head mismatch is a
    failure, never silently skipped."""
    import validate_pr_reports as vpr
    f = _fixture(tmp_path)
    # rewrite the smoke report (part of the PR) with a bogus head, amend
    bad = _report(f["c4"], f["c5"], "a" * 40, [EVID_NEW])
    c7 = _commit(f["repo"], "bad new report", {REPORT_NEW: bad})
    rc, msgs, info = vpr.run(f["repo"], pr_head=c7, base=f["c4"])
    assert rc == 1, "\n".join(msgs)
    assert any(REPORT_NEW in m for m in msgs), msgs


def test_no_changed_report_is_explicit(tmp_path) -> None:
    """A PR touching no report gets an EXPLICIT no-new-report notice; the
    historical report is still bound-validated."""
    import validate_pr_reports as vpr
    f = _fixture(tmp_path)
    rc, msgs, info = vpr.run(f["repo"], pr_head=f["c5"], base=f["c4"])
    blob = "\n".join(msgs)
    assert rc == 0, blob
    assert "NO REPORT CHANGED" in blob, blob
    assert REPORT_OLD in info["bound"], info


def test_deleted_report_fails(tmp_path) -> None:
    """Deleting a report in the PR is explicit failure, not silent skip."""
    import validate_pr_reports as vpr
    f = _fixture(tmp_path)
    (f["repo"] / REPORT_NEW).unlink()
    _g(f["repo"], "add", "-A")
    _g(f["repo"], "-c", "user.email=t@e.c", "-c", "user.name=t", "commit",
       "-q", "-m", "delete report")
    c7 = _g(f["repo"], "rev-parse", "HEAD")
    rc, msgs, info = vpr.run(f["repo"], pr_head=c7, base=f["c4"])
    blob = "\n".join(msgs)
    assert rc == 1, blob
    assert any("delete" in m.lower() or "missing" in m.lower()
               for m in msgs), msgs


def test_bound_mode_skips_head_comparison_but_keeps_object_checks(tmp_path) -> None:
    import validate_report as vr
    f = _fixture(tmp_path)
    repo = f["repo"]
    tree = set(_g(repo, "ls-tree", "-r", "--name-only", "HEAD").splitlines())
    rep = json.loads(_report(f["c4"], "d" * 40, f["c5"], [EVID_NEW]))
    errs = vr.validate(rep, repo, tree, pr_head=None, report_path=REPORT_NEW,
                       bound_mode=True)
    assert any("not a commit" in e for e in errs), errs


def test_evidence_path_is_task_scoped() -> None:
    """REWORK-05: the report-commit exemption is the report's OWN task
    evidence directory — not another task's evidence, not docs/."""
    import validate_report as vr
    smoke_rel = REPORT_NEW
    assert vr.is_evidence_path(EVID_NEW, smoke_rel)
    assert vr.is_evidence_path(REPORT_NEW, smoke_rel)
    assert not vr.is_evidence_path(EVID_OLD, smoke_rel), (
        "another task's evidence must NOT be exempt")
    assert not vr.is_evidence_path(
        "docs/engineering/ACCEPTANCE.md", smoke_rel)
    # and the old report's own scope still works
    assert vr.is_evidence_path(EVID_OLD, REPORT_OLD)


def test_smoke_fixture_is_tracked_and_stable() -> None:
    """The harmless real change: a committed smoke fixture with a recorded
    digest (proves a real tracked artifact, not a virtual change)."""
    fixture = ROOT / "artifacts/collaboration/vln-collab-smoke-01/smoke_fixture.txt"
    assert fixture.is_file(), f"missing smoke fixture: {fixture}"
    digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
    recorded = (ROOT / "artifacts/collaboration/vln-collab-smoke-01/"
                "smoke_fixture.sha256").read_text().split()[0]
    assert digest == recorded, f"fixture digest mismatch: {digest} != {recorded}"


def test_noncanonical_sandbox_evidence_is_explicitly_ignored(tmp_path) -> None:
    """Sandbox evidence with a distinct name (smoke_execution_report.json)
    describes another repository and must be explicitly OUT of the gate —
    never validated against this repo, never silently dropped."""
    import validate_pr_reports as vpr
    f = _fixture(tmp_path)
    sandbox = "artifacts/collaboration/vln-collab-00/smoke_execution_report.json"
    rc, msgs, info = vpr.run(f["repo"], pr_head=f["c6"], base=f["c4"])
    blob = "\n".join(msgs)
    assert rc == 0, blob
    assert sandbox in info["ignored"], info
    assert any("NOT a canonical task report" in m for m in msgs), msgs


def test_submit_push_timeout_is_remote_fail(monkeypatch, tmp_path) -> None:
    """SMOKE-01: a hung push maps to the explicit REMOTE-FAIL contract via
    the REAL production helper (no uncaught TimeoutExpired)."""
    import subprocess as sp
    import submit_task as st

    def boom(*a, **k):
        raise sp.TimeoutExpired(cmd="git push", timeout=180)
    monkeypatch.setattr(sp, "run", boom)
    ok, detail = st._push_branch(tmp_path, "task/x")
    assert ok is False
    assert "timed out" in detail, detail

    class _P:
        returncode = 1
        stderr = "fatal: TLS connection terminated"
    monkeypatch.setattr(sp, "run", lambda *a, **k: _P())
    ok, detail = st._push_branch(tmp_path, "task/x")
    assert ok is False and "TLS" in detail

    class _OK:
        returncode = 0
        stderr = ""
    monkeypatch.setattr(sp, "run", lambda *a, **k: _OK())
    ok, detail = st._push_branch(tmp_path, "task/x")
    assert ok is True and detail == ""


# ============================================================================
# R1 (technical review 7257925644) — the selector must FAIL CLOSED on git
# read failures: never treat failed discovery as "no report changed".
# ============================================================================

class _P:
    def __init__(self, rc: int, out: str = "", err: str = "") -> None:
        self.returncode = rc
        self.stdout = out
        self.stderr = err


def _patch_git(monkeypatch, match: str, rc: int = 128):
    """Process-boundary failure: the FIRST git command containing `match`
    fails; every other command runs for real."""
    import subprocess as sp
    import validate_pr_reports as vpr  # noqa: F401  (ensures module loaded)
    real = sp.run

    def fake(cmd, *a, **k):
        if isinstance(cmd, list) and cmd[:1] == ["git"] and match in cmd:
            return _P(rc, "", f"injected failure for {match}")
        return real(cmd, *a, **k)
    monkeypatch.setattr(sp, "run", fake)


def test_selector_invalid_base_fails(tmp_path) -> None:
    """An explicit but non-existent base must FAIL with a diagnostic —
    the old code silently produced empty change sets and classified
    everything as BOUND (rc 0)."""
    import validate_pr_reports as vpr
    f = _fixture(tmp_path)
    rc, msgs, info = vpr.run(f["repo"], pr_head=f["c6"], base="f" * 40)
    blob = "\n".join(msgs)
    assert rc == 1, blob
    assert "base" in blob.lower(), blob


def test_selector_diff_failure_fails(tmp_path, monkeypatch) -> None:
    import validate_pr_reports as vpr
    f = _fixture(tmp_path)
    _patch_git(monkeypatch, "diff")
    rc, msgs, info = vpr.run(f["repo"], pr_head=f["c6"], base=f["c4"])
    blob = "\n".join(msgs)
    assert rc == 1, blob
    assert "discovery" in blob.lower() or "git" in blob.lower(), blob
    assert "[NOTICE] NO REPORT CHANGED" not in blob, (
        "a failed discovery must never be reported as NO REPORT CHANGED")


def test_selector_log_failure_fails(tmp_path, monkeypatch) -> None:
    import validate_pr_reports as vpr
    f = _fixture(tmp_path)
    _patch_git(monkeypatch, "log")
    rc, msgs, info = vpr.run(f["repo"], pr_head=f["c6"], base=f["c4"])
    blob = "\n".join(msgs)
    assert rc == 1, blob
    assert "[NOTICE] NO REPORT CHANGED" not in blob, blob


def test_selector_tree_failure_fails(tmp_path, monkeypatch) -> None:
    import validate_pr_reports as vpr
    f = _fixture(tmp_path)
    _patch_git(monkeypatch, "ls-tree")
    rc, msgs, info = vpr.run(f["repo"], pr_head=f["c6"], base=f["c4"])
    blob = "\n".join(msgs)
    assert rc == 1, blob
    assert "[NOTICE] NO REPORT CHANGED" not in blob, blob


def test_changed_but_missing_report_fails(tmp_path, monkeypatch) -> None:
    """A canonical report listed as changed by discovery but ABSENT at the
    PR head must fail explicitly (the old code filtered it out before the
    missing-check could ever see it)."""
    import subprocess as sp
    import validate_pr_reports as vpr
    f = _fixture(tmp_path)
    ghost = "artifacts/collaboration/ghost-task/execution_report.json"
    real = sp.run

    def fake(cmd, *a, **k):
        if isinstance(cmd, list) and cmd[:1] == ["git"] \
                and "diff" in cmd and "--name-only" in cmd \
                and "--diff-filter=d" in cmd:
            return _P(0, ghost + "\n", "")
        return real(cmd, *a, **k)
    monkeypatch.setattr(sp, "run", fake)
    rc, msgs, info = vpr.run(f["repo"], pr_head=f["c6"], base=f["c4"])
    blob = "\n".join(msgs)
    assert rc == 1, blob
    assert "missing" in blob.lower(), blob
    assert ghost in blob, blob
