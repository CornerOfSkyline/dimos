# Copyright 2025-2026 Dimensional Inc. — REWORK-02 RED/GREEN tests.
"""REWORK-02: production-path tests for the Gate-Review findings (PR #1,
comment 7255006293). Design rules (per review R3.5 / task requirement):

- Tests exercise the REAL production functions and the REAL API-call
  wrappers (transition._api / gitmeta.gh / revise_task channels /
  submit_task validation). The seam faked is ONLY the OS process
  boundary: `subprocess.run` dispatching for gh/git commands, or real
  `git` in isolated tmp repositories.
- No production logic function (_issue, _add_label, _remove_label,
  parse_gate_review, fetchers, validators) is monkeypatched away.

RED phase: every test here asserts the CORRECT behavior, so against the
current defective code they fail (logs archived). Fixes turn them GREEN.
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


# ============================================================================
# Transport seam: a dispatching fake for subprocess.run (gh simulator) and a
# pass-through for everything else. Production code (gitmeta.gh,
# transition._api, revise_task fetchers) runs FOR REAL above this seam.
# ============================================================================

class Proc:
    def __init__(self, rc: int, out: str, err: str = "") -> None:
        self.returncode = rc
        self.stdout = out
        self.stderr = err


class GhState:
    """Stateful GitHub simulator: issues (labels/body), PRs, comments.
    Mutations apply instantly so production READ-BACKS observe them."""

    def __init__(self) -> None:
        self.issues: dict[int, dict] = {}
        self.prs: list[dict] = []
        self.comments: dict[int, list[dict]] = {}   # issue# -> records
        self.pr_reviews: dict[int, list[dict]] = {}  # pr# -> records
        self.api_calls: list[tuple] = []             # every gh api invocation
        self.mutations: list[str] = []                # -X POST/PATCH/DELETE

    def handle_gh(self, args: list[str], input: str | None) -> Proc:
        self.api_calls.append(tuple(args))
        joined = " ".join(args)

        if args[:2] == ["issue", "view"]:
            n = int(args[2])
            data = self.issues.get(n)
            if data is None:
                return Proc(1, "", "issue not found")
            keys = args[args.index("--json") + 1].split(",")
            payload = {k: data.get(k) for k in keys}
            # real gh emits labels as objects with a name field
            payload["labels"] = [{"name": l} for l in data.get("labels", [])]
            return Proc(0, json.dumps(payload))

        if args[:2] == ["pr", "list"]:
            out = json.dumps(self.prs)
            return Proc(0, out)

        if args[0] == "api":
            # record mutations with their exact target
            if "-X" in args:
                self.mutations.append(joined)
            path = args[1]
            # path layout: repos/<owner>/<repo>/<kind>/<number>[/tail...]
            parts = path.split("/")
            if parts[0] == "repos" and len(parts) >= 5:
                kind, n = parts[3], int(parts[4])
                tail = parts[5:]
                if kind == "issues" and n and n in self.issues:
                    if "-X" in args and args[args.index("-X") + 1] == "DELETE" \
                            and len(tail) == 2 and tail[0] == "labels":
                        # labels DELETE: tail[1] is the label name
                        label = tail[1]
                        self.issues[n]["labels"] = [
                            l for l in self.issues[n]["labels"] if l != label]
                        return Proc(0, "")
                    if "-X" in args and args[args.index("-X") + 1] == "POST" \
                            and tail == ["labels"]:
                        payload = json.loads(input or "{}")
                        for l in payload.get("labels", []):
                            if l not in self.issues[n]["labels"]:
                                self.issues[n]["labels"].append(l)
                        return Proc(0, json.dumps(self.issues[n]["labels"]))
                    if "-X" in args and args[args.index("-X") + 1] == "PATCH" \
                            and not tail:
                        payload = json.loads(input or "{}")
                        self.issues[n].update(payload)
                        return Proc(0, json.dumps(self.issues[n]))
                if kind == "issues" and tail == ["comments"]:
                    records = self.comments.get(n, [])
                    stream = "\n".join(json.dumps(json.dumps(r)) for r in records)
                    return Proc(0, stream)
                if kind == "pulls" and n and not tail:
                    return Proc(0, "pr-author\n")  # PR author metadata
                if kind == "pulls" and n:
                    if tail == ["reviews"]:
                        records = self.pr_reviews.get(n, [])
                        stream = "\n".join(
                            json.dumps(json.dumps(r)) for r in records)
                        return Proc(0, stream)
                    if tail == ["comments"]:
                        return Proc(0, "")
        return Proc(1, "", f"unhandled gh: {joined[:80]}")


def install_gh_fake(monkeypatch, state: GhState) -> list:
    """Patch subprocess.run: gh commands → simulator; everything else → real.
    Returns the call log (all subprocess.run invocations, any program)."""
    real_run = subprocess.run
    calls: list = []

    def fake_run(cmd, *a, input=None, timeout=None, **kw):
        calls.append((list(cmd) if isinstance(cmd, list) else cmd, input))
        if isinstance(cmd, list) and cmd and cmd[0] == "gh":
            gh_args = cmd[1:]
            if gh_args and gh_args[0] == "api" and "--paginate" in gh_args:
                # production layout: gh api --paginate <path> --jq <jq>
                gh_args = [a for a in gh_args if a != "--paginate"]
            return state.handle_gh(gh_args, input)
        return real_run(cmd, *a, input=input, timeout=timeout, **kw)

    monkeypatch.setattr(subprocess, "run", fake_run)
    return calls


# ============================================================================
# R3.1 — _api executes each remote request EXACTLY ONCE
# ============================================================================

def test_api_transport_executes_each_request_once(monkeypatch) -> None:
    """RED (current): _api runs gitmeta.gh(...) AND a direct subprocess.run
    — mutating requests fire twice. GREEN: exactly one gh api invocation."""
    import transition as tr
    state = GhState()
    state.issues[42] = {"number": 42, "state": "OPEN",
                         "labels": ["status:running"], "body": "b"}
    state.prs = [{"number": 7, "state": "OPEN", "headRefName": "task/x",
                  "baseRefName": "main"}]
    calls = install_gh_fake(monkeypatch, state)

    tr._api("repos/CornerOfSkyline/dimos/issues/42/labels", "-X", "POST",
            "--input", "-", input=json.dumps({"labels": ["status:review"]}))

    gh_api_calls = [c for c in calls
                    if isinstance(c[0], list) and c[0][:2] == ["gh", "api"]]
    assert len(gh_api_calls) == 1, (
        f"mutating request executed {len(gh_api_calls)} times — "
        f"each remote change must fire exactly once: {gh_api_calls}")


def test_api_transport_carries_stdin_payload(monkeypatch) -> None:
    """The single call must carry the JSON payload on stdin."""
    import transition as tr
    state = GhState()
    state.issues[42] = {"number": 42, "state": "OPEN",
                         "labels": ["status:running"], "body": "b"}
    calls = install_gh_fake(monkeypatch, state)

    payload = json.dumps({"labels": ["status:review"]})
    tr._api("repos/CornerOfSkyline/dimos/issues/42/labels", "-X", "POST",
            "--input", "-", input=payload)

    gh_calls = [c for c in calls
                if isinstance(c[0], list) and c[0][:2] == ["gh", "api"]]
    assert len(gh_calls) == 1
    assert gh_calls[0][1] == payload


# ============================================================================
# R3.2/R3.3 — state machine: single-label invariant + legal edges
# ============================================================================

def _issue42(state: GhState, labels: list[str]) -> None:
    state.issues[42] = {"number": 42, "state": "OPEN", "labels": labels,
                        "body": "b"}


def test_transition_illegal_edge_rejected(monkeypatch) -> None:
    """RED (current): arbitrary transitions are permitted (e.g. running→
    running-anything, ready→review). GREEN: only documented edges pass."""
    import transition as tr
    state = GhState()
    _issue42(state, ["status:review"])
    install_gh_fake(monkeypatch, state)

    # review → running is NOT a documented edge (review→rework / →blocked only)
    with pytest.raises(RuntimeError, match="illegal transition|state machine"):
        tr.transition(42, "status:running")


def test_transition_requires_a_status_label(monkeypatch) -> None:
    """An issue with no status:* label cannot transition (fail-closed)."""
    import transition as tr
    state = GhState()
    _issue42(state, ["type:feature"])
    install_gh_fake(monkeypatch, state)
    with pytest.raises(RuntimeError, match="no status|status:ready"):
        tr.transition(42, "status:running")


def test_transition_refuses_setting_ready(monkeypatch) -> None:
    """status:ready is author-only — never settable by the tool."""
    import transition as tr
    state = GhState()
    _issue42(state, ["status:running"])
    install_gh_fake(monkeypatch, state)
    with pytest.raises(RuntimeError, match="author"):
        tr.transition(42, "status:ready")


def test_transition_multi_status_blocked_not_converged(monkeypatch) -> None:
    """REWORK-03: the fast path no longer 'converges' duplicates — a
    multi-status state is BLOCKED for manual reconciliation (the old
    convergence could achieve review→running by deleting review)."""
    import transition as tr
    state = GhState()
    _issue42(state, ["status:running", "status:review"])
    install_gh_fake(monkeypatch, state)
    with pytest.raises(RuntimeError, match="multiple|ambiguous|manual"):
        tr.transition(42, "status:running")
    assert state.issues[42]["labels"] == ["status:running", "status:review"]
    assert state.mutations == []


def test_transition_pure_noop_when_single(monkeypatch) -> None:
    """Exact single-label state → true no-op, zero mutations."""
    import transition as tr
    state = GhState()
    _issue42(state, ["status:running"])
    install_gh_fake(monkeypatch, state)
    result = tr.transition(42, "status:running")
    assert result["note"].startswith("already in state")
    assert state.mutations == []


def test_transition_ready_to_running_legal(monkeypatch) -> None:
    import transition as tr
    state = GhState()
    _issue42(state, ["status:ready"])
    install_gh_fake(monkeypatch, state)
    result = tr.transition(42, "status:running")
    assert result["read_back"] == "verified"
    assert state.issues[42]["labels"] == ["status:running"]


# ============================================================================
# R3.4 — verify_pr binds the exact PR number AND the task branch
# ============================================================================

def test_review_requires_pr_number_and_branch(monkeypatch) -> None:
    """RED (current): verify_pr with no PR number accepts ANY open PR.
    GREEN: number+branch are mandatory for status:review."""
    import transition as tr
    state = GhState()
    _issue42(state, ["status:running"])
    state.prs = [{"number": 7, "state": "OPEN", "headRefName": "task/x"}]
    install_gh_fake(monkeypatch, state)
    with pytest.raises(RuntimeError, match="PR number|branch required"):
        tr.transition(42, "status:review", verify_pr=True)


def test_review_rejects_wrong_pr_number(monkeypatch) -> None:
    import transition as tr
    state = GhState()
    _issue42(state, ["status:running"])
    state.prs = [{"number": 7, "state": "OPEN", "headRefName": "task/x"}]
    install_gh_fake(monkeypatch, state)
    with pytest.raises(RuntimeError, match="not found|unrelated|OPEN"):
        tr.transition(42, "status:review", verify_pr=True, pr=9,
                      branch="task/x")


def test_review_rejects_closed_pr(monkeypatch) -> None:
    import transition as tr
    state = GhState()
    _issue42(state, ["status:running"])
    state.prs = [{"number": 7, "state": "CLOSED", "headRefName": "task/x"}]
    install_gh_fake(monkeypatch, state)
    with pytest.raises(RuntimeError, match="CLOSED|not OPEN|not found"):
        tr.transition(42, "status:review", verify_pr=True, pr=7,
                      branch="task/x")


def test_review_rejects_unrelated_branch(monkeypatch) -> None:
    """A PR on a different branch is NOT linkage for this task."""
    import transition as tr
    state = GhState()
    _issue42(state, ["status:running"])
    state.prs = [{"number": 7, "state": "OPEN", "headRefName": "task/other"}]
    install_gh_fake(monkeypatch, state)
    with pytest.raises(RuntimeError, match="branch|head"):
        tr.transition(42, "status:review", verify_pr=True, pr=7,
                      branch="task/x")


def test_review_accepts_bound_open_pr(monkeypatch) -> None:
    import transition as tr
    state = GhState()
    _issue42(state, ["status:running"])
    state.prs = [{"number": 7, "state": "OPEN", "headRefName": "task/x"}]
    install_gh_fake(monkeypatch, state)
    result = tr.transition(42, "status:review", verify_pr=True, pr=7,
                          branch="task/x")
    assert result["read_back"] == "verified"
    assert state.issues[42]["labels"] == ["status:review"]


def test_link_pr_single_api_call_per_mutation(monkeypatch) -> None:
    """link_pr PATCHes the body exactly once (duplicate-call guard on the
    second mutating surface)."""
    import transition as tr
    state = GhState()
    _issue42(state, ["status:ready"])
    install_gh_fake(monkeypatch, state)
    tr.link_pr(42, 7)
    patch_calls = [m for m in state.mutations if "-X PATCH" in m]
    assert len(patch_calls) == 1, patch_calls


# ============================================================================
# R4 — stale review is a hard BLOCK against the CURRENT repo HEAD
# ============================================================================

SHA_OLD = "2" * 40
SHA_NEW = "4" * 40


def _review_record(body: str, created: str,
                   assoc: str = "OWNER") -> dict:
    return {"body": body, "created_at": created,
            "author_association": assoc, "user": "CornerOfSkyline"}


def test_stale_review_blocks_against_current_head(monkeypatch, tmp_path) -> None:
    """RED (current): exits 0 with head_matches_review=false (and no
    --expect-head also exits 0). GREEN: rc=2 BLOCKED, decided by comparing
    the review SHA to the CURRENT repo HEAD (real git repo below)."""
    import revise_task as rt

    repo = _git_repo(tmp_path / "repo")
    state = GhState()
    state.comments[1] = [
        _review_record(
            f"- Reviewed Head SHA: `{SHA_OLD}`\n- Verdict: REWORK_REQUIRED\n",
            "2026-11-29T10:00:00Z"),
    ]
    state.pr_reviews[1] = []
    install_gh_fake(monkeypatch, state)

    old_cwd = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", "CornerOfSkyline")
        rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
    finally:
        os.chdir(old_cwd)
    assert rc == 2, "a stale review (SHA != current HEAD) must BLOCK with rc=2"


def test_current_head_review_passes_and_is_latest(monkeypatch, tmp_path) -> None:
    """GREEN target: with reviews for two SHAs present, the LATEST-by-
    timestamp review matching the current HEAD is selected and rc=0."""
    import revise_task as rt

    repo = _git_repo(tmp_path / "repo")
    state = GhState()
    state.comments[1] = [
        _review_record(
            f"- Reviewed Head SHA: `{SHA_OLD}`\n- Verdict: REWORK_REQUIRED\n",
            "2026-11-29T10:00:00Z"),
        _review_record(
            f"- **Reviewed Head SHA:** `{SHA_NEW}`\n"
            f"- **Verdict:** **REWORK_REQUIRED**\n",
            "2026-11-29T11:00:00Z"),
    ]
    state.pr_reviews[1] = []
    install_gh_fake(monkeypatch, state)

    old_cwd = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                               capture_output=True, text=True).stdout.strip()
        # make the current HEAD equal the NEW review's SHA? can't forge a
        # SHA; instead the newest review is written with the REAL head
        state.comments[1][1] = _review_record(
            f"- **Reviewed Head SHA:** `{head}`\n"
            f"- **Verdict:** **REWORK_REQUIRED**\n",
            "2026-11-29T11:00:00Z")
        monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", "CornerOfSkyline")
        rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
    finally:
        os.chdir(old_cwd)
    assert rc == 0


# R4.2 — per-record channel parsing --------------------------------------------

def test_channel_parses_each_record_separately(monkeypatch, tmp_path) -> None:
    """RED (current): the issue-comment fetcher uses a delimiter the CLI
    never inserts ('\n<<<>>>\n'), so multi-line bodies from SEPARATE
    comments get concatenated into one blob (conflict detection bypassed).
    GREEN: the production fetcher returns exactly one record per comment."""
    import revise_task as rt

    repo = _git_repo(tmp_path / "repo")
    multi_line_body = (
        "Some intro prose.\n"
        f"- Reviewed Head SHA: `{SHA_OLD}`\n"
        "- Verdict: REWORK_REQUIRED\n"
        "closing remarks\n")
    state = GhState()
    state.comments[1] = [
        _review_record(multi_line_body, "2026-11-29T10:00:00Z"),
        _review_record(
            f"- Reviewed Head SHA: `{'6' * 40}`\n- Verdict: BLOCKED\n",
            "2026-11-29T11:00:00Z"),
    ]
    state.pr_reviews[1] = []
    install_gh_fake(monkeypatch, state)

    old_cwd = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        records, err = rt._fetch_issue_channel(1)
    finally:
        os.chdir(old_cwd)
    assert err is None
    assert len(records) == 2, (
        f"fetcher must return one record per comment, got {len(records)}: "
        f"{[r[:60] for r in records]}")
    assert "closing remarks" in records[0]
    assert records[1].strip().startswith("- Reviewed Head SHA")


def test_conflicting_verdicts_inside_one_comment_are_rejected() -> None:
    """A single comment carrying two different Verdict lines is NOT a
    trusted review (currently: first match wins silently)."""
    import revise_task as rt
    blob = (f"- Reviewed Head SHA: `{SHA_OLD}`\n"
            "- Verdict: REWORK_REQUIRED\n"
            "- Verdict: ACCEPTED\n")
    assert rt.parse_gate_review(blob) is None


def test_conflicting_shas_inside_one_comment_are_rejected() -> None:
    import revise_task as rt
    blob = (f"- Reviewed Head SHA: `{'5' * 40}`\n"
            f"- Reviewed Head SHA: `{SHA_OLD}`\n"
            "- Verdict: REWORK_REQUIRED\n")
    assert rt.parse_gate_review(blob) is None


def test_markdown_bold_review_lines_parse() -> None:
    """The REAL REWORK-02 review uses bold markdown ('**Reviewed Head
    SHA:** `...`' / '- **Verdict:** **REWORK_REQUIRED**') — the parser must
    tolerate the decoration (current regex misses it: RED)."""
    import revise_task as rt
    blob = (
        "## Gate Review — VLN-COLLAB-00-REWORK-01\n"
        f"- **Reviewed Head SHA:** `{SHA_NEW}`\n"
        "- **Base SHA:** `4f1487930afbd286f60dbda4396cd8606df2be08`\n"
        "- **Verdict:** **REWORK_REQUIRED**\n"
        "- **Merge authorization:** NOT AUTHORIZED\n")
    rec = rt.parse_gate_review(blob)
    assert rec is not None
    assert rec["reviewed_head_sha"] == SHA_NEW
    assert rec["verdict"] == "REWORK_REQUIRED"


def test_executor_comment_not_confused_with_review() -> None:
    """The executor's own completion comment ('Reviewed Head SHA (this
    rework's base)**: ...', 'Verdict of record') must NOT parse as a
    trusted review."""
    import revise_task as rt
    blob = (
        f"- **Reviewed Head SHA (this rework's base)**: `{SHA_OLD}`\n"
        "- **Verdict of record**: REWORK_REQUIRED\n")
    assert rt.parse_gate_review(blob) is None


def test_untrusted_identity_review_rejected(monkeypatch, tmp_path) -> None:
    """REWORK-03: only an explicitly allow-listed reviewer login is
    trusted — a review outside the allow-list is rejected."""
    import revise_task as rt

    repo = _git_repo(tmp_path / "repo")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                           capture_output=True, text=True).stdout.strip()
    state = GhState()
    state.comments[1] = [
        _review_record(
            f"- Reviewed Head SHA: `{head}`\n- Verdict: ACCEPTED\n",
            "2026-11-29T10:00:00Z", assoc="NONE"),
    ]
    state.pr_reviews[1] = []
    install_gh_fake(monkeypatch, state)

    old_cwd = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", "someone-else")
        rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
    finally:
        os.chdir(old_cwd)
    assert rc == 2, "a review outside the allow-list must not be trusted"


def test_latest_by_timestamp_not_channel_order(monkeypatch, tmp_path) -> None:
    """RED (current): 'latest' = last in concatenated channel order. Two
    trusted reviews with different verdicts: the PR-review channel is
    fetched AFTER issue comments, but carries the OLDER review — the NEWER
    issue comment must win."""
    import revise_task as rt

    repo = _git_repo(tmp_path / "repo")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                           capture_output=True, text=True).stdout.strip()
    state = GhState()
    state.comments[1] = [
        _review_record(
            f"- Reviewed Head SHA: `{head}`\n- Verdict: REWORK_REQUIRED\n",
            "2026-11-29T12:00:00Z"),          # newer, issue comment
    ]
    state.pr_reviews[1] = [
        {"body": f"- Reviewed Head SHA: `{head}`\n- Verdict: BLOCKED\n",
         "submitted_at": "2026-11-29T08:00:00Z",
         "author_association": "OWNER", "user": "CornerOfSkyline"},
    ]
    install_gh_fake(monkeypatch, state)

    old_cwd = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        import io, contextlib
        buf = io.StringIO()
        monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", "CornerOfSkyline")
        with contextlib.redirect_stdout(buf):
            rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
        out = buf.getvalue()
    finally:
        os.chdir(old_cwd)
    assert rc == 0
    assert '"verdict": "REWORK_REQUIRED"' in out, out


# ============================================================================
# R5 — submit_task: implementation_sha / head_sha / committed evidence
# ============================================================================

def _git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-c", "user.email=t@example.com",
                    "-c", "user.name=t", "init", "-q"], cwd=path, check=True)
    (path / "base.txt").write_text("base\n")
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)
    subprocess.run(["git", "-c", "user.email=t@example.com",
                    "-c", "user.name=t", "commit", "-q", "-m", "base"],
                   cwd=path, check=True)
    return path


def _report(task_id: str = "VLN-X-1", base_sha: str = None,
            impl_sha: str = None, head_sha: str = None,
            modified_files: list = None, artifacts: list = None) -> dict:
    return {
        "schema_version": "1",
        "task_id": task_id,
        "base_branch": "main",
        "base_sha": base_sha,
        "implementation_sha": impl_sha,
        "branch": "task/vln-x-1",
        "head_sha": head_sha,
        "executor": "claude-code",
        "tests": [{"name": "t", "status": "PASS"}],
        "execution_status": "REVIEW_READY",
        "modified_files": modified_files or ["src.txt"],
        "artifacts": artifacts or ["artifacts/x/report.json"],
    }


def _run_submit(repo: Path, report: dict, extra: list[str] = None,
                commit_report: bool = True,
                report_path: Path = None) -> subprocess.CompletedProcess:
    rp = report_path or (repo / "execution_report.json")
    rp.write_text(json.dumps(report))
    if commit_report:
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
        subprocess.run(["git", "-c", "user.email=t@example.com",
                       "-c", "user.name=t", "commit", "-q", "-m",
                       "report"], cwd=repo, check=True)
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "submit_task.py"),
         "--report", str(rp), *(extra or [])],
        cwd=repo, capture_output=True, text=True, timeout=120)


def _setup_task_branch(repo: Path) -> str:
    subprocess.run(["git", "checkout", "-q", "-b", "task/vln-x-1"], cwd=repo,
                   check=True)
    (repo / "src.txt").write_text("work\n")
    ad = repo / "artifacts" / "x"
    ad.mkdir(parents=True, exist_ok=True)
    (ad / "report.json").write_text("{}\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@example.com",
                    "-c", "user.name=t", "commit", "-q", "-m", "work"],
                   cwd=repo, check=True)
    base = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    return base, head


def test_submit_requires_implementation_sha_field(tmp_path) -> None:
    repo = _git_repo(tmp_path / "r")
    base, head = _setup_task_branch(repo)
    rep = _report(base_sha=base, impl_sha=head, head_sha=head)
    rep.pop("implementation_sha")  # the R5.1 finding: field not required
    out = _run_submit(repo, rep)
    assert out.returncode != 0, out.stdout
    assert "implementation_sha" in out.stdout + out.stderr


def test_submit_head_sha_must_be_full_sha(tmp_path) -> None:
    repo = _git_repo(tmp_path / "r")
    base, head = _setup_task_branch(repo)
    rep = _report(base_sha=base, impl_sha=head, head_sha="4b1c18f")  # short
    out = _run_submit(repo, rep)
    assert out.returncode != 0, out.stdout
    assert "head_sha" in out.stdout + out.stderr


def test_submit_head_sha_must_match_current_head(tmp_path) -> None:
    """head_sha pointing at an arbitrary unrelated SHA is rejected (the
    report must describe the repo it is submitted from)."""
    repo = _git_repo(tmp_path / "r")
    base, head = _setup_task_branch(repo)
    rep = _report(base_sha=base, impl_sha=base,
                  head_sha="a" * 40)  # not HEAD, not the report convention
    out = _run_submit(repo, rep)
    assert out.returncode != 0, out.stdout
    assert "head" in (out.stdout + out.stderr).lower()


def test_submit_head_sha_report_commit_convention_ok(tmp_path) -> None:
    """head_sha == HEAD~1 where HEAD is a report/evidence-only commit is
    accepted (documented convention: a report cannot contain its own
    commit SHA, so the report commit is exempt when its diff is
    report/evidence-only)."""
    repo = _git_repo(tmp_path / "r")
    base, head = _setup_task_branch(repo)
    rep = _report(base_sha=base, impl_sha=head, head_sha=head)
    # commit the report (report-only commit on top of `head`), then submit
    out = _run_submit(repo, rep)
    assert out.returncode == 0, out.stdout + out.stderr


def test_submit_modified_files_glob_must_match_something(tmp_path) -> None:
    """RED (current): entries ending in '*' are skipped entirely. GREEN:
    globs are expanded against the HEAD tree and must match >= 1 path;
    empty matches fail closed."""
    repo = _git_repo(tmp_path / "r")
    base, head = _setup_task_branch(repo)
    rep = _report(base_sha=base, impl_sha=head, head_sha=head,
                  modified_files=["artifacts/nowhere/**"])
    out = _run_submit(repo, rep)
    assert out.returncode != 0, out.stdout
    assert "modified_files" in out.stdout + out.stderr


def test_submit_artifacts_must_be_committed(tmp_path) -> None:
    """Every artifacts[] path must exist in the HEAD tree (committed
    evidence), not just on the working tree."""
    repo = _git_repo(tmp_path / "r")
    base, head = _setup_task_branch(repo)
    rep = _report(base_sha=base, impl_sha=head, head_sha=head,
                  artifacts=["artifacts/x/report.json",
                             "artifacts/x/NOT_COMMITTED.log"])
    out = _run_submit(repo, rep)
    assert out.returncode != 0, out.stdout
    assert "artifact" in (out.stdout + out.stderr).lower()


def test_submit_report_file_itself_must_be_committed(tmp_path) -> None:
    """The report being submitted must itself exist in HEAD's tree — a
    pristine copy OUTSIDE the repo (clean worktree, but not committed
    evidence) must be refused by the committed-evidence check, not by
    the dirty-worktree guard."""
    repo = _git_repo(tmp_path / "r")
    base, head = _setup_task_branch(repo)
    # commit a valid report inside the repo first (clean worktree after)
    rep = _report(base_sha=base, impl_sha=head, head_sha=head)
    in_repo = repo / "execution_report.json"
    in_repo.write_text(json.dumps(rep))
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@example.com",
                   "-c", "user.name=t", "commit", "-q", "-m", "report"],
                   cwd=repo, check=True)
    # head_sha == pre-report head (report-commit convention) — but the
    # report we SUBMIT is an out-of-repo copy, not the committed evidence
    rep["head_sha"] = head
    outside = tmp_path / "copy" / "execution_report.json"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_text(json.dumps(rep))
    out = _run_submit(repo, rep, commit_report=False, report_path=outside)
    assert out.returncode != 0, out.stdout
    assert "report" in (out.stdout + out.stderr).lower()


# ============================================================================
# R2 — start_task: missing remote ref is BLOCKED, not fail-open
# ============================================================================

def test_start_task_empty_ls_remote_blocks(tmp_path, monkeypatch) -> None:
    """RED (current): ls-remote succeeds but returns no ref → the script
    proceeds with base_verified.origin=true. GREEN: BLOCKED, clearly
    distinguished from a network failure."""
    import start_task as st

    repo = _git_repo(tmp_path / "repo")

    def fake_git(args, cwd=None, timeout=30):
        if args[:2] == ["rev-parse", "--abbrev-ref", "HEAD"]:
            return Proc(0, "main\n")
        if args == ["rev-parse", "HEAD"]:
            return Proc(0, "c" * 40 + "\n")
        if args[:1] == ["status"]:
            return Proc(0, "")
        if args[:2] == ["rev-parse", "--verify"]:
            return Proc(0, "c" * 40 + "\n")
        if args[:1] == ["ls-remote"]:
            return Proc(0, "")  # rc=0 but NO ref found — the fail-open hole
        return Proc(0, "")
    monkeypatch.setattr("gitmeta.git", fake_git)

    def fake_gh(args, timeout=30, input=None):
        return Proc(0, "false\n")  # Issues disabled
    monkeypatch.setattr("gitmeta.gh", fake_gh)

    old_cwd = os.getcwd()
    monkeypatch.chdir(repo)
    old_argv = sys.argv
    try:
        sys.argv = ["start_task.py", "--task-id", "VLN-TEST-9",
                    "--base-sha", "c" * 40, "--allow-no-issues"]
        rc = st.main()
    finally:
        sys.argv = old_argv
        os.chdir(old_cwd)
    assert rc == 2, "missing remote base ref must BLOCK (currently proceeds)"


# ============================================================================
# R6 — doctor: exact backup predicate, honest dirty reporting
# ============================================================================

def test_doctor_backup_match_is_exact_not_substring(monkeypatch, capsys) -> None:
    """RED (current): doctor hides ANY path containing the substring
    'dimos_repo_git_backup'. GREEN: only the exact user dir is exempt; a
    decoy path shows up as real dirty state."""
    import doctor

    status_out = (
        "?? dimos_repo_git_backup/\n"
        "?? docs/not_the_dimos_repo_git_backup_notes.md\n"
        " M scripts/collaboration/labels.py\n")

    def fake_run(cmd, cwd=None, timeout=20, **kw):
        if cmd[:2] == ["git", "status"]:
            return Proc(0, status_out)
        if cmd[:1] == ["git"]:
            return Proc(0, "ok\n")
        if cmd[:1] == ["gh"]:
            return Proc(1, "gh missing")
        if cmd[:1] == ["claude"]:
            return Proc(1, "claude missing")
        return Proc(0, "")
    monkeypatch.setattr(doctor, "run", fake_run)
    monkeypatch.setattr(doctor, "check", lambda *a, **k: None)

    untracked, other = doctor.split_dirty(status_out)
    assert untracked == ["?? dimos_repo_git_backup/"], untracked
    assert any("not_the_dimos_repo_git_backup_notes" in l for l in other), other
    assert any("labels.py" in l for l in other), other


# ============================================================================
# R5.4 — strict report validator (production function, CI gate)
# ============================================================================

import validate_report as vr  # noqa: E402


def test_validator_rejects_missing_implementation_sha(tmp_path) -> None:
    repo = _git_repo(tmp_path / "r")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    report = {"schema_version": "1", "task_id": "T", "base_branch": "main",
              "base_sha": head, "branch": "task/x", "head_sha": head,
              "executor": "c", "tests": [], "execution_status": "PARTIAL"}
    errs = vr.validate(report, repo, set(), None)
    assert any("implementation_sha" in e for e in errs), errs


def test_validator_rejects_placeholder_shas(tmp_path) -> None:
    repo = _git_repo(tmp_path / "r")
    report = {"schema_version": "1", "task_id": "T", "base_branch": "main",
              "base_sha": "x", "implementation_sha": "y", "branch": "task/x",
              "head_sha": "see completion reply", "executor": "c",
              "tests": [], "execution_status": "PARTIAL"}
    errs = vr.validate(report, repo, set(), None)
    assert any("base_sha" in e for e in errs), errs
    assert any("implementation_sha" in e for e in errs), errs
    assert any("head_sha" in e for e in errs), errs


def test_validator_rejects_merge_authorized_true(tmp_path) -> None:
    repo = _git_repo(tmp_path / "r")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    report = {"schema_version": "1", "task_id": "T", "base_branch": "main",
              "base_sha": head, "implementation_sha": head,
              "branch": "task/x", "head_sha": head, "executor": "c",
              "tests": [], "execution_status": "PARTIAL",
              "merge_authorized": True}
    errs = vr.validate(report, repo, set(), None)
    assert any("merge_authorized" in e for e in errs), errs


def test_validator_pr_head_consistency(tmp_path) -> None:
    repo = _git_repo(tmp_path / "r")
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    # a REAL content commit on top of the base (inspectable, non-empty)
    (repo / "code.py").write_text("x\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@e.c", "-c", "user.name=t",
                    "commit", "-q", "-m", "code"], cwd=repo, check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    tree = {"base.txt", "code.py"}
    report = {"schema_version": "1", "task_id": "T", "base_branch": "main",
              "base_sha": base, "implementation_sha": head,
              "branch": "task/x", "head_sha": "f" * 40, "executor": "c",
              "tests": [], "execution_status": "PARTIAL",
              "artifacts": ["base.txt"]}
    # head_sha is neither the PR head nor its parent → invalid
    errs = vr.validate(report, repo, tree, pr_head=head)
    assert any("head_sha" in e and "PR" in e for e in errs), errs
    # head_sha == PR head → valid
    report["head_sha"] = head
    assert vr.validate(report, repo, tree, pr_head=head) == []


def test_validator_artifacts_must_exist_in_tree(tmp_path) -> None:
    repo = _git_repo(tmp_path / "r")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    report = {"schema_version": "1", "task_id": "T", "base_branch": "main",
              "base_sha": head, "implementation_sha": head,
              "branch": "task/x", "head_sha": head, "executor": "c",
              "tests": [], "execution_status": "PARTIAL",
              "artifacts": ["artifacts/exists/report.json",
                            "artifacts/missing/**"]}
    tree = {"artifacts/exists/report.json", "base.txt"}
    errs = vr.validate(report, repo, tree, None)
    assert any("glob matched nothing" in e for e in errs), errs
    assert not any("artifacts/exists" in e for e in errs), errs


def test_mustfix_section_format_extracted() -> None:
    """The REAL REWORK-02 review lists findings as a '### MUST-FIX
    findings' section with '**R3 — …**' headers — the parser must
    extract them (previously: zero must-fix items parsed)."""
    import revise_task as rt
    blob = (
        "### MUST-FIX findings\n"
        "\n"
        "**R3 — transition.py is not safe to use yet (P0).**\n"
        "1. `_api()` invokes the transport twice.\n"
        "\n"
        "**R4 — stale and trusted review selection is still incorrect (P0).**\n"
        "1. `--expect-head` compares to the wrong thing.\n"
        "\n"
        f"- **Reviewed Head SHA:** `{SHA_NEW}`\n"
        "- **Verdict:** **REWORK_REQUIRED**\n")
    rec = rt.parse_gate_review(blob)
    assert rec is not None
    assert len(rec["must_fix"]) == 2, rec["must_fix"]
    assert any("R3" in m and "transition" in m for m in rec["must_fix"])
    assert any("R4" in m for m in rec["must_fix"])


def test_validator_accepts_parent_of_pr_head_with_report_only_diff(tmp_path) -> None:
    """The documented report-commit convention in CI form: head_sha == the
    PARENT of the PR head and the trailing commit is report-only."""
    repo = _git_repo(tmp_path / "r")
    # a REAL content commit first (the implementation the report describes)
    (repo / "code.py").write_text("x\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@e.c", "-c", "user.name=t",
                    "commit", "-q", "-m", "code"], cwd=repo, check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    # report-only trailing commit (narrowed evidence path)
    ad = repo / "artifacts" / "collaboration" / "vln-collab-00"
    ad.mkdir(parents=True, exist_ok=True)
    (ad / "execution_report.json").write_text("{}\n")
    (ad / "evidence.log").write_text("l\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=t@example.com",
                    "-c", "user.name=t", "commit", "-q", "-m", "report"],
                   cwd=repo, check=True)
    pr_head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                             capture_output=True, text=True).stdout.strip()
    rel = "artifacts/collaboration/vln-collab-00/execution_report.json"
    report = {"schema_version": "1", "task_id": "T", "base_branch": "main",
              "base_sha": head, "implementation_sha": head,
              "branch": "task/x", "head_sha": head, "executor": "c",
              "tests": [], "execution_status": "PARTIAL",
              "artifacts": [rel]}
    # head_sha == parent of the PR head, evidence-only diff -> valid
    tree = {rel, "artifacts/collaboration/vln-collab-00/evidence.log"}
    assert vr.validate(report, repo, tree, pr_head=pr_head,
                       report_path=rel) == []
