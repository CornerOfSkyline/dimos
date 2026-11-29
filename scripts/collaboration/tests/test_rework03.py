# Copyright 2025-2026 Dimensional Inc. — REWORK-03 RED/GREEN tests.
"""REWORK-03: production-path tests for Gate-Review findings (PR #1,
comment 7256050140). Every test drives REAL production functions; the
only seam faked is the OS process boundary (`subprocess.run` dispatch for
gh) or real isolated git repositories.

RED phase: each assertion encodes the CORRECT behavior, so against the
pre-fix code they fail (logs archived as rework03_red.log).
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
ROOT = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))

SHA_A = "a" * 40
SHA_B = "b" * 40


class Proc:
    def __init__(self, rc: int, out: str = "", err: str = "") -> None:
        self.returncode = rc
        self.stdout = out
        self.stderr = err


def _review_body(sha: str, verdict: str = "REWORK_REQUIRED") -> str:
    return (f"- **Reviewed Head SHA:** `{sha}`\n"
            f"- **Verdict:** **{verdict}**\n")


class GhWorld:
    """Stateful gh simulator with per-channel failure toggles.

    failures: {channel_key: (rc, stderr)} where channel_key ∈
    {"issue_comments", "pr_conversation", "pr_reviews", "inline"}."""

    def __init__(self) -> None:
        self.issue_comments: dict[int, list[dict]] = {}
        self.pr_reviews: dict[int, list[dict]] = {}
        self.inline_comments: dict[int, list[dict]] = {}
        self.issues: dict[int, dict] = {}
        self.prs: list[dict] = []
        self.failures: dict[str, tuple[int, str]] = {}
        self.mutations: list[tuple] = []  # (op, path, payload)

    @staticmethod
    def _tojson_stream(records: list[dict]) -> str:
        return "\n".join(json.dumps(r) for r in records)

    def handle_gh(self, args: list[str], input: str | None = None) -> Proc:
        if args[:2] == ["issue", "view"]:
            n = int(args[2])
            data = self.issues.get(n)
            if data is None:
                return Proc(1, "", "issue not found")
            keys = args[args.index("--json") + 1].split(",")
            payload = {k: data.get(k) for k in keys}
            if isinstance(data.get("labels"), list):
                payload["labels"] = [{"name": l} for l in data["labels"]]
            return Proc(0, json.dumps(payload))
        if args[:2] == ["pr", "list"]:
            return Proc(0, json.dumps(self.prs))
        if args[0] == "api" and len(args) > 1:
            path = args[1]
            parts = path.split("/")
            if parts[0] != "repos" or len(parts) < 5:
                return Proc(1, "", f"unhandled gh api: {path}")
            kind, n, tail = parts[3], int(parts[4]), parts[5:]
            if kind == "issues" and n in self.issues and "-X" in args:
                op = args[args.index("-X") + 1]
                self.mutations.append((op, path, input))
                if op == "DELETE" and tail[:1] == ["labels"]:
                    self.issues[n]["labels"].remove(tail[1])
                    return Proc(0, "")
                if op == "POST" and tail == ["labels"]:
                    payload = json.loads(input or "{}")
                    for lb in payload.get("labels", []):
                        if lb not in self.issues[n]["labels"]:
                            self.issues[n]["labels"].append(lb)
                    return Proc(0, json.dumps(self.issues[n]["labels"]))
                if op == "PATCH" and not tail:
                    self.issues[n].update(json.loads(input or "{}"))
                    return Proc(0, "{}")
            if kind == "issues" and tail == ["comments"]:
                ch = "pr_conversation" if any(
                    p.get("number") == n for p in self.prs) else "issue_comments"
                if ch in self.failures:
                    rc, err = self.failures[ch]
                    return Proc(rc, "", err)
                return Proc(0, self._tojson_stream(self.issue_comments.get(n, [])))
            if kind == "pulls" and n and not tail:
                return Proc(0, "pr-author\n")  # PR author metadata
            if kind == "pulls" and tail == ["reviews"]:
                if "pr_reviews" in self.failures:
                    rc, err = self.failures["pr_reviews"]
                    return Proc(rc, "", err)
                return Proc(0, self._tojson_stream(self.pr_reviews.get(n, [])))
            if kind == "pulls" and tail == ["comments"]:
                if "inline" in self.failures:
                    rc, err = self.failures["inline"]
                    return Proc(rc, "", err)
                return Proc(0, self._tojson_stream(self.inline_comments.get(n, [])))
        return Proc(1, "", f"unhandled gh: {' '.join(args)[:80]}")


def install_fake(monkeypatch, world: GhWorld):
    real_run = subprocess.run

    def fake_run(cmd, *a, input=None, timeout=None, **kw):
        if isinstance(cmd, list) and cmd and cmd[0] == "gh":
            gh_args = cmd[1:]
            if gh_args and gh_args[0] == "api" and "--paginate" in gh_args:
                gh_args = [x for x in gh_args if x != "--paginate"]
            return world.handle_gh(gh_args, input)
        return real_run(cmd, *a, input=input, timeout=timeout, **kw)

    monkeypatch.setattr(subprocess, "run", fake_run)


def _git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-c", "user.email=t@e.c", "-c", "user.name=t",
                    "init", "-q"], cwd=path, check=True)
    (path / "base.txt").write_text("base\n")
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)
    subprocess.run(["git", "-c", "user.email=t@e.c", "-c", "user.name=t",
                    "commit", "-q", "-m", "base"], cwd=path, check=True)
    return path


def _head(repo: Path) -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()


def _record(body: str, when: str, user: str = "CornerOfSkyline",
            assoc: str = "OWNER", key: str = "created_at") -> dict:
    return {"body": body, key: when, "author_association": assoc,
            "user": user}


def _run_reader(monkeypatch, tmp_path, world, argv_extra, head_sha=None,
                allow="CornerOfSkyline"):
    import revise_task as rt
    if allow is not None:
        monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", allow)
    repo = _git_repo(tmp_path / "repo")
    if head_sha is not None:
        pass  # caller embeds the real head in review bodies itself
    install_fake(monkeypatch, world)
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        return rt.main_with_args(["revise_task.py", *argv_extra]), _head(repo)
    finally:
        os.chdir(old)


# ============================================================================
# R4-1 (P0) — any required channel failure must BLOCK the whole read
# ============================================================================

def test_partial_channel_failure_blocks_even_with_trusted_record(
        monkeypatch, tmp_path, capsys) -> None:
    """RED: channel A succeeds with a trusted review while channel B fails
    — the old code acts on A's (possibly stale) record. GREEN: BLOCKED."""
    world = GhWorld()
    world.prs = [{"number": 1, "state": "OPEN", "headRefName": "task/x"}]
    world.issue_comments[1] = [
        _record(_review_body(SHA_A), "2026-11-29T10:00:00Z")]
    world.failures["pr_reviews"] = (1, "TLS handshake timeout")  # channel B

    rc, _ = _run_reader(monkeypatch, tmp_path, world,
                        ["--pr", "1"])
    out = capsys.readouterr().out
    assert rc == 2, f"partial channel failure must BLOCK, rc={rc}: {out[-300:]}"
    assert "TLS handshake timeout" in out, "the real error must be preserved"


def test_all_channels_ok_single_trusted_review_reads(monkeypatch, tmp_path,
                                                     capsys) -> None:
    world = GhWorld()
    world.prs = [{"number": 1, "state": "OPEN", "headRefName": "task/x"}]
    install_fake(monkeypatch, world)
    import revise_task as rt
    repo = _git_repo(tmp_path / "repo")
    head = _head(repo)
    world.issue_comments[1] = [
        _record(_review_body(head), "2026-11-29T10:00:00Z")]
    world.pr_reviews[1] = []
    monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", "CornerOfSkyline")
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
    finally:
        os.chdir(old)
    assert rc == 0, capsys.readouterr().out


def test_newest_review_by_timestamp_selected(monkeypatch, tmp_path,
                                             capsys) -> None:
    world = GhWorld()
    world.prs = [{"number": 1, "state": "OPEN", "headRefName": "task/x"}]
    install_fake(monkeypatch, world)
    import revise_task as rt
    repo = _git_repo(tmp_path / "repo")
    head = _head(repo)
    world.issue_comments[1] = [
        _record(_review_body(SHA_A, "BLOCKED"), "2026-11-29T09:00:00Z"),
        _record(_review_body(head, "REWORK_REQUIRED"), "2026-11-29T11:00:00Z"),
    ]
    world.pr_reviews[1] = []
    monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", "CornerOfSkyline")
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
        out = buf.getvalue()
    finally:
        os.chdir(old)
    assert rc == 0
    assert '"verdict": "REWORK_REQUIRED"' in out, out


def test_stale_review_blocks(monkeypatch, tmp_path, capsys) -> None:
    world = GhWorld()
    world.prs = [{"number": 1, "state": "OPEN", "headRefName": "task/x"}]
    world.issue_comments[1] = [
        _record(_review_body(SHA_A), "2026-11-29T10:00:00Z")]
    world.pr_reviews[1] = []
    rc, _ = _run_reader(monkeypatch, tmp_path, world,
                        ["--pr", "1"])
    assert rc == 2


def test_all_channels_empty_is_distinct_from_failure(monkeypatch, tmp_path,
                                                     capsys) -> None:
    """Empty data must be distinguished from channel failure and from
    'reviews exist but none trusted'."""
    world = GhWorld()
    world.prs = [{"number": 1, "state": "OPEN", "headRefName": "task/x"}]
    rc, _ = _run_reader(monkeypatch, tmp_path, world,
                        ["--pr", "1"])
    out = capsys.readouterr().out.lower()
    assert rc == 2
    assert "empty" in out, f"must name the empty-channel distinction: {out[-300:]}"


# ============================================================================
# R4 (P1) — explicit reviewer allow-list; inline comments are not reviews
# ============================================================================

def test_no_allowlist_configured_blocks(monkeypatch, tmp_path, capsys) -> None:
    """RED: association-wide trust accepted the OWNER review with no
    configured allow-list. GREEN: BLOCKED until the operator configures
    the protected VLN_TRUSTED_REVIEWERS allow-list."""
    world = GhWorld()
    world.prs = [{"number": 1, "state": "OPEN", "headRefName": "task/x"}]
    install_fake(monkeypatch, world)
    import revise_task as rt
    repo = _git_repo(tmp_path / "repo")
    head = _head(repo)
    world.issue_comments[1] = [
        _record(_review_body(head), "2026-11-29T10:00:00Z")]
    world.pr_reviews[1] = []
    monkeypatch.delenv("VLN_TRUSTED_REVIEWERS", raising=False)
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
        out = capsys.readouterr().out
    finally:
        os.chdir(old)
    assert rc == 2, out
    assert "allow-list" in out or "allowlist" in out, out


def test_reviewer_not_in_allowlist_rejected(monkeypatch, tmp_path,
                                            capsys) -> None:
    world = GhWorld()
    world.prs = [{"number": 1, "state": "OPEN", "headRefName": "task/x"}]
    install_fake(monkeypatch, world)
    import revise_task as rt
    repo = _git_repo(tmp_path / "repo")
    head = _head(repo)
    world.issue_comments[1] = [
        _record(_review_body(head), "2026-11-29T10:00:00Z",
                user="someone-else")]
    world.pr_reviews[1] = []
    monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", "CornerOfSkyline")
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
        out = capsys.readouterr().out
    finally:
        os.chdir(old)
    assert rc == 2, out


def test_allowlist_accepts_multiple_logins(monkeypatch, tmp_path,
                                           capsys) -> None:
    world = GhWorld()
    world.prs = [{"number": 1, "state": "OPEN", "headRefName": "task/x"}]
    install_fake(monkeypatch, world)
    import revise_task as rt
    repo = _git_repo(tmp_path / "repo")
    head = _head(repo)
    world.issue_comments[1] = [
        _record(_review_body(head), "2026-11-29T10:00:00Z", user="reviewer2")]
    world.pr_reviews[1] = []
    monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", "CornerOfSkyline,reviewer2")
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
    finally:
        os.chdir(old)
    assert rc == 0, "comma-separated allow-list must accept reviewer2"


def test_inline_code_comment_is_not_a_gate_review(monkeypatch, tmp_path,
                                                  capsys) -> None:
    """RED: a structured review posted as an INLINE code comment was
    fetched and trusted. GREEN: inline comments are not authoritative
    gate reviews; the conversation/review channels decide."""
    world = GhWorld()
    world.prs = [{"number": 1, "state": "OPEN", "headRefName": "task/x"}]
    install_fake(monkeypatch, world)
    import revise_task as rt
    repo = _git_repo(tmp_path / "repo")
    head = _head(repo)
    world.inline_comments[1] = [
        _record(_review_body(head, "ACCEPTED"), "2026-11-29T10:00:00Z")]
    # authoritative channels are empty
    world.issue_comments[1] = []
    world.pr_reviews[1] = []
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        rc = rt.main_with_args(["revise_task.py", "--pr", "1",
                                "--trusted-reviewer", "CornerOfSkyline"])
    finally:
        os.chdir(old)
    assert rc == 2, "an inline code comment must never satisfy the gate"


# ============================================================================
# R3 (P1) — multi-status labels fail closed; no cleanup-based rollback
# ============================================================================

def _run_transition(monkeypatch, labels: list[str], target: str):
    """Drive the REAL transition() through the transport simulator —
    production _issue/_api/_add_label/_remove_label/read-back all run."""
    import transition as tr
    world = GhWorld()
    world.issues[42] = {"number": 42, "state": "OPEN",
                        "labels": list(labels), "body": "b"}
    world.prs = [{"number": 7, "state": "OPEN", "headRefName": "task/x"}]
    install_fake(monkeypatch, world)
    try:
        result = tr.transition(42, target)
        return world, None, result
    except RuntimeError as e:
        return world, e, None


def test_multi_status_labels_block_not_converge(monkeypatch) -> None:
    """RED: [running, review] + target running converges (deletes review).
    GREEN: ambiguous multi-status state is BLOCKED for manual fix."""
    world, err, result = _run_transition(
        monkeypatch, ["status:running", "status:review"], "status:running")
    assert err is not None, (
        "multi-status state must BLOCK, got result: %r" % (result,))
    assert "multiple" in str(err) or "ambiguous" in str(err) or         "manual" in str(err), str(err)
    assert world.issues[42]["labels"] == ["status:running", "status:review"
                                          ], "no label may change on BLOCK"
    assert world.mutations == [], world.mutations


def test_multi_status_blocks_even_for_legal_edge(monkeypatch) -> None:
    """Even though review→blocked is legal, a multi-status state is
    ambiguous — refuse auto-resolution from it."""
    world, err, result = _run_transition(
        monkeypatch, ["status:review", "status:running"], "status:blocked")
    assert err is not None, (
        "multi-status state must BLOCK even for a legal edge, got: %r"
        % (result,))
    assert world.mutations == [], world.mutations


def test_review_to_running_cannot_be_achieved_via_cleanup(monkeypatch) -> None:
    world, err, result = _run_transition(
        monkeypatch, ["status:review", "status:running"], "status:running")
    assert err is not None
    assert world.issues[42]["labels"] == ["status:review", "status:running"], (
        "no label may be removed on a blocked multi-status request")
    assert world.mutations == []


def test_single_status_exact_noop(monkeypatch) -> None:
    world, err, result = _run_transition(
        monkeypatch, ["status:running"], "status:running")
    assert err is None
    assert result["note"].startswith("already in state")
    assert world.mutations == [], "an exact no-op must not mutate"


def test_single_status_legal_edge_applies(monkeypatch) -> None:
    world, err, result = _run_transition(
        monkeypatch, ["status:review"], "status:rework")
    assert err is None
    assert result["read_back"] == "verified"
    assert world.issues[42]["labels"] == ["status:rework"]
    assert len(world.mutations) == 2, world.mutations  # 1 DELETE + 1 POST


# ============================================================================
# R2 (P1) — start_task requires an EXPLICIT status:ready
# ============================================================================

def _issue_body(task: str = "VLN-T-9") -> str:
    return (f"### Task ID\n{task}\n\n### Base branch\nmain\n\n"
            "### Base commit SHA (full)\n" + "c" * 40 + "\n\n"
            "### Task goals\nx\n\n### Acceptance conditions (matrix)\n- [ ] A\n")


def _run_start(monkeypatch, tmp_path, labels) -> tuple[int, str]:
    import start_task as st

    repo = _git_repo(tmp_path / "repo")

    def fake_git(args, cwd=None, timeout=30):
        if args[:2] == ["rev-parse", "--abbrev-ref"]:
            return Proc(0, "main\n")
        if args == ["rev-parse", "HEAD"]:
            return Proc(0, "c" * 40 + "\n")
        if args[:1] == ["status"]:
            return Proc(0, "")
        if args[:2] == ["rev-parse", "--verify"]:
            return Proc(0, "c" * 40 + "\n")
        if args[:1] == ["ls-remote"]:
            return Proc(0, "c" * 40 + "\trefs/heads/main\n")
        return Proc(0, "")
    monkeypatch.setattr("gitmeta.git", fake_git)

    world = GhWorld()
    world.issues[5] = {"number": 5, "state": "OPEN", "labels": labels,
                       "body": _issue_body(), "title": "t"}

    def fake_gh(args, timeout=30, input=None):
        if args[:2] == ["api", "repos/CornerOfSkyline/dimos"]:
            return Proc(0, "true\n")  # Issues enabled
        return world.handle_gh(args, input)
    monkeypatch.setattr("gitmeta.gh", fake_gh)

    import io, contextlib
    old_argv = sys.argv
    old_cwd = os.getcwd()
    buf = io.StringIO()
    try:
        os.chdir(repo)
        sys.argv = ["start_task.py", "5"]
        with contextlib.redirect_stdout(buf):
            rc = st.main()
    finally:
        sys.argv = old_argv
        os.chdir(old_cwd)
    return rc, buf.getvalue()


def test_issue_with_no_labels_blocks(monkeypatch, tmp_path) -> None:
    """RED: `if labels and not ready` lets an unlabeled issue through."""
    rc, out = _run_start(monkeypatch, tmp_path, [])
    assert rc == 2, f"unlabeled issue must BLOCK, rc={rc}: {out[-300:]}"


def test_issue_without_ready_label_blocks(monkeypatch, tmp_path) -> None:
    rc, out = _run_start(monkeypatch, tmp_path, ["type:feature"])
    assert rc == 2, out


def test_issue_with_multiple_status_labels_blocks(monkeypatch, tmp_path) -> None:
    rc, out = _run_start(monkeypatch, tmp_path,
                         ["status:ready", "status:running"])
    assert rc == 2, f"ambiguous status labels must BLOCK, rc={rc}: {out[-300:]}"


def test_issue_labels_payload_anomaly_fails(monkeypatch, tmp_path) -> None:
    """Malformed labels payload → explicit FAIL, never silent progress."""
    rc, out = _run_start(monkeypatch, tmp_path, None)  # null labels
    assert rc == 1, f"malformed payload must FAIL (rc=1), got rc={rc}: {out[-300:]}"
    assert "payload" in out.lower() or "anomal" in out.lower(), out


def test_issue_with_ready_label_proceeds(monkeypatch, tmp_path) -> None:
    rc, out = _run_start(monkeypatch, tmp_path, ["status:ready"])
    assert rc == 0, out


# ============================================================================
# R5 (P0) — validator: git objects, ancestry, report-only detection,
# narrowed exemption, mandatory evidence contract
# ============================================================================

def _clone_repo(tmp_path: Path) -> Path:
    """base -> code commit -> report commit (allowed evidence path)."""
    repo = _git_repo(tmp_path / "v")
    # code commit
    (repo / "scripts").mkdir(exist_ok=True)
    (repo / "scripts" / "s.py").write_text("x\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@e.c", "-c", "user.name=t",
                    "commit", "-q", "-m", "code"], cwd=repo, check=True)
    # report commit (allowed evidence path)
    rep = repo / "artifacts" / "collaboration" / "vln-collab-00"
    rep.mkdir(parents=True)
    (rep / "execution_report.json").write_text("{}\n")
    (rep / "evidence.log").write_text("log\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@e.c", "-c", "user.name=t",
                    "commit", "-q", "-m", "report"], cwd=repo, check=True)
    return repo


def _shas(repo: Path) -> tuple[str, str, str]:
    base = subprocess.run(["git", "rev-parse", "HEAD~2"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    code = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    head = _head(repo)
    return base, code, head


def _report(base: str, impl: str, head: str, **over) -> dict:
    r = {"schema_version": "1", "task_id": "T", "base_branch": "main",
         "base_sha": base, "implementation_sha": impl, "branch": "task/x",
         "head_sha": head, "executor": "c", "tests": [],
         "execution_status": "PARTIAL",
         "artifacts": ["artifacts/collaboration/vln-collab-00/evidence.log"]}
    r.update(over)
    return r


def _tree(repo: Path) -> set[str]:
    p = subprocess.run(["git", "ls-tree", "-r", "--name-only", "HEAD"],
                       cwd=repo, capture_output=True, text=True)
    return {l for l in p.stdout.splitlines() if l.strip()}


def _validate(repo: Path, report: dict, pr_head: str | None = None,
              report_path: str = "artifacts/collaboration/vln-collab-00/execution_report.json"):
    import validate_report as vr
    return vr.validate(report, repo, _tree(repo), pr_head,
                       report_path=report_path)


def test_validator_valid_control_passes(tmp_path) -> None:
    repo = _clone_repo(tmp_path)
    base, code, head = _shas(repo)
    errs = _validate(repo, _report(base, code, code), pr_head=head)
    assert errs == [], errs


def test_validator_rejects_nonexistent_sha(tmp_path) -> None:
    """RED: well-formed but non-existent SHAs passed format-only checks."""
    repo = _clone_repo(tmp_path)
    base, code, head = _shas(repo)
    errs = _validate(repo, _report(base, "d" * 40, code), pr_head=head)
    assert any("not a commit" in e or "does not exist" in e for e in errs), errs


def test_validator_rejects_non_ancestor_base(tmp_path) -> None:
    """base must be an ancestor of implementation."""
    repo = _clone_repo(tmp_path)
    base, code, head = _shas(repo)
    # head (report commit) is NOT an ancestor of code
    errs = _validate(repo, _report(head, code, code), pr_head=head)
    assert any("ancestor" in e for e in errs), errs


def test_validator_rejects_report_only_implementation(tmp_path) -> None:
    """RED: implementation_sha pointing at the report-only commit passed.
    GREEN: implementation_sha must be a real content commit."""
    repo = _clone_repo(tmp_path)
    base, code, head = _shas(repo)
    errs = _validate(repo, _report(base, head, code), pr_head=head)
    assert any("report-only" in e or "content" in e for e in errs), errs


def test_validator_exemption_rejects_docs_change(tmp_path) -> None:
    """RED: any docs/ path was exempt in a trailing 'report' commit.
    GREEN: only the COLLAB-00 evidence subtree (or the report file) is
    exempt — head_sha is the parent of the actual head, and the trailing
    commit's docs/ change is REJECTED."""
    repo = _clone_repo(tmp_path)          # base -> code -> report (R)
    base, code, _ = _shas(repo)
    r_commit = _head(repo)                # the report commit itself
    d = repo / "docs" / "engineering"     # substantive doc change on top
    d.mkdir(parents=True)
    (d / "ACCEPTANCE.md").write_text("changed\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@e.c", "-c", "user.name=t",
                    "commit", "-q", "-m", "sneaky docs"], cwd=repo,
                   check=True)
    head = _head(repo)                    # actual head = docs commit
    errs = _validate(repo, _report(base, code, r_commit), pr_head=head)
    assert any("non-report" in e or "non-evidence" in e for e in errs), errs


def test_validator_requires_artifacts_field(tmp_path) -> None:
    """RED: missing `artifacts` was silently treated as empty."""
    repo = _clone_repo(tmp_path)
    base, code, head = _shas(repo)
    rep = _report(base, code, code)
    del rep["artifacts"]
    errs = _validate(repo, rep, pr_head=head)
    assert any("artifacts" in e for e in errs), errs


def test_validator_requires_artifacts_nonempty(tmp_path) -> None:
    repo = _clone_repo(tmp_path)
    base, code, head = _shas(repo)
    errs = _validate(repo, _report(base, code, code, artifacts=[]),
                     pr_head=head)
    assert any("artifacts" in e for e in errs), errs


def test_validator_requires_report_file_committed(tmp_path) -> None:
    """RED: the report path itself was never checked against the tree."""
    repo = _clone_repo(tmp_path)
    base, code, head = _shas(repo)
    errs = _validate(repo, _report(base, code, code), pr_head=head,
                     report_path="artifacts/collaboration/vln-collab-00/"
                                 "UNCOMMITTED.json")
    assert any("report file" in e for e in errs), errs


def test_validator_pr_head_mismatch_rejected(tmp_path) -> None:
    repo = _clone_repo(tmp_path)
    base, code, head = _shas(repo)
    errs = _validate(repo, _report(base, code, "e" * 40), pr_head=head)
    assert any("head_sha" in e for e in errs), errs


# ============================================================================
# R5 — submit_task shares the NARROW exemption (no docs/ free pass)
# ============================================================================

def test_submit_rejects_docs_trailing_commit_under_exemption(tmp_path) -> None:
    repo = _git_repo(tmp_path / "s")
    subprocess.run(["git", "checkout", "-q", "-b", "task/vln-x-1"], cwd=repo,
                   check=True)
    (repo / "src.py").write_text("w\n")
    ad = repo / "artifacts" / "collaboration" / "vln-collab-00"
    ad.mkdir(parents=True)
    (ad / "evidence.log").write_text("l\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@e.c", "-c", "user.name=t",
                    "commit", "-q", "-m", "work"], cwd=repo, check=True)
    code = _head(repo)
    base = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    # ONE trailing commit: the report AND a sneak docs change
    rep = _report(base, code, code)
    rep["branch"] = "task/vln-x-1"
    rep["modified_files"] = ["src.py"]
    rp = ad / "execution_report.json"
    rp.write_text(json.dumps(rep))
    d = repo / "docs" / "engineering"
    d.mkdir(parents=True)
    (d / "ACCEPTANCE.md").write_text("x\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@e.c", "-c", "user.name=t",
                    "commit", "-q", "-m", "report+docs"], cwd=repo, check=True)
    out = subprocess.run(
        [sys.executable, str(SCRIPTS / "submit_task.py"), "--report",
         str(rp)], cwd=repo, capture_output=True, text=True, timeout=120)
    assert out.returncode != 0, out.stdout
    assert "head" in (out.stdout + out.stderr).lower(), out.stdout
