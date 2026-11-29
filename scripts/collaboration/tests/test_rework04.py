# Copyright 2025-2026 Dimensional Inc. — REVIEW-04 revision tests.
"""Revision for Gate Review 7256771830 (bound to 0856f38):

1. R4 (P0): a channel containing ANY malformed/invalid record line is a
   PAYLOAD FAILURE — a valid subset must never produce a partial-success
   channel (a malformed line could be the newest review).
2. R4 (P0): the reviewer allow-list must come from a PROTECTED source
   (operator-set environment variable VLN_TRUSTED_REVIEWERS), not a CLI
   argument the executor controls; and the trusted reviewer must be
   DISTINCT from the PR author/executor.
3. R5 (P0): the validator must reject an EMPTY implementation commit and
   an UNINSPECTABLE diff (git failure) — not silently skip.
4. Parser: the real review format 'Reviewed PR Head SHA:' must parse.
5. Skill: /vln-revise must reference the protected config and never
   hardcode a reviewer login.

Seam policy unchanged: real production functions; fakes only at the OS
process boundary or real isolated git repos.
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


class Proc:
    def __init__(self, rc: int, out: str = "", err: str = "") -> None:
        self.returncode = rc
        self.stdout = out
        self.stderr = err


class World:
    """gh simulator: conversation records + optional raw malformed lines."""

    def __init__(self) -> None:
        self.records: list[dict] = []
        self.raw_extra: list[str] = []      # verbatim malformed lines
        self.pr_author = "pr-author"
        self.failures: dict[str, tuple[int, str]] = {}

    def handle(self, args: list[str], input=None) -> Proc:
        if args[:2] == ["pr", "view"]:
            n = int(args[2])
            keys = args[args.index("--json") + 1].split(",")
            payload = {"number": n, "state": "OPEN",
                       "headRefName": "task/x", "author": {
                           "login": self.pr_author}}
            return Proc(0, json.dumps({k: payload.get(k) for k in keys}))
        if args[:2] == ["pr", "list"]:
            return Proc(0, "[]")
        if args[0] == "api" and len(args) > 1:
            path = args[1]
            parts = path.split("/")
            if parts[:1] == ["repos"] and len(parts) >= 5:
                kind, n, tail = parts[3], int(parts[4]), parts[5:]
                if kind == "pulls" and not tail:
                    return Proc(0, self.pr_author + "\n")
                if kind == "issues" and tail == ["comments"]:
                    if "pr_conversation" in self.failures:
                        return Proc(*self.failures["pr_conversation"])
                    lines = [json.dumps(r) for r in self.records]
                    lines += self.raw_extra
                    return Proc(0, "\n".join(lines))
                if kind == "pulls" and tail == ["reviews"]:
                    return Proc(0, "")
                if kind == "pulls" and tail == ["comments"]:
                    return Proc(0, "")
        return Proc(1, "", f"unhandled gh: {' '.join(args)[:80]}")


def install(monkeypatch, world: World):
    real_run = subprocess.run

    def fake_run(cmd, *a, input=None, timeout=None, **kw):
        if isinstance(cmd, list) and cmd and cmd[0] == "gh":
            gh = cmd[1:]
            if gh and gh[0] == "api" and "--paginate" in gh:
                gh = [x for x in gh if x != "--paginate"]
            return world.handle(gh, input)
        return real_run(cmd, *a, input=input, timeout=timeout, **kw)

    monkeypatch.setattr(subprocess, "run", fake_run)


def _repo(tmp_path: Path) -> Path:
    p = tmp_path / "repo"
    p.mkdir(parents=True, exist_ok=True)
    def g(*a):
        subprocess.run(["git", *a], cwd=p, check=True)
    g("-c", "user.email=t@e.c", "-c", "user.name=t", "init", "-q")
    (p / "b.txt").write_text("b\n")
    g("add", "-A")
    g("-c", "user.email=t@e.c", "-c", "user.name=t", "commit", "-q",
      "-m", "base")
    return p


def _head(p: Path) -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=p,
                          capture_output=True, text=True).stdout.strip()


def _review(when: str, sha: str, user: str = "reviewer2") -> dict:
    return {"body": (f"- Reviewed Head SHA: `{sha}`\n"
                     f"- Verdict: REWORK_REQUIRED\n"),
            "created_at": when, "author_association": "OWNER", "user": user}


def _run(monkeypatch, tmp_path, world: World, env_allow="reviewer2"):
    import revise_task as rt
    repo = _repo(tmp_path)
    install(monkeypatch, world)
    if env_allow is not None:
        monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", env_allow)
    else:
        monkeypatch.delenv("VLN_TRUSTED_REVIEWERS", raising=False)
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
        return rc, _head(repo)
    finally:
        os.chdir(old)


# ============================================================================
# R4 (P0) — malformed record lines are a payload failure, never partial
# ============================================================================

def test_valid_plus_malformed_record_blocks(monkeypatch, tmp_path, capsys) -> None:
    """RED: one valid review + one malformed line returned the valid subset
    with ok=True (the malformed line could be the newest review). GREEN:
    the channel is a payload failure and the whole read BLOCKS."""
    world = World()
    repo_head_holder = {}
    world.records = [_review("2026-11-29T10:00:00Z", SHA_A)]
    world.raw_extra = ["{this-is-not-json"]
    rc, head = _run(monkeypatch, tmp_path, world)
    out = capsys.readouterr().out
    assert rc == 2, f"malformed record must BLOCK the channel, rc={rc}: {out[-300:]}"
    assert "payload" in out.lower(), out[-300:]


def test_invalid_record_shape_blocks(monkeypatch, tmp_path, capsys) -> None:
    """A non-empty line that is not a review record object is a payload
    failure too (never silently skipped)."""
    world = World()
    world.records = [_review("2026-11-29T10:00:00Z", SHA_A)]
    world.raw_extra = ['"just-a-string"']
    rc, head = _run(monkeypatch, tmp_path, world)
    out = capsys.readouterr().out
    assert rc == 2, out[-300:]
    assert "payload" in out.lower(), out[-300:]


# ============================================================================
# R4 (P0) — protected allow-list + independent reviewer
# ============================================================================

def test_cli_flag_is_not_trusted(monkeypatch, tmp_path, capsys) -> None:
    """RED: --trusted-reviewer let the executor pick any login. GREEN: the
    allow-list must come from the operator-set protected env var; a CLI
    argument is refused for the production gate."""
    import revise_task as rt
    repo = _repo(tmp_path)
    world = World()
    install(monkeypatch, world)
    monkeypatch.delenv("VLN_TRUSTED_REVIEWERS", raising=False)
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        rc = rt.main_with_args(["revise_task.py", "--pr", "1",
                                "--trusted-reviewer", "reviewer2"])
        out = capsys.readouterr().out
    finally:
        os.chdir(old)
    assert rc == 2, out
    assert "VLN_TRUSTED_REVIEWERS" in out, out[-300:]


def test_env_allowlist_trusts_independent_reviewer(monkeypatch, tmp_path,
                                                   capsys) -> None:
    world = World()
    repo_head = {}
    import revise_task as rt
    repo = _repo(tmp_path)
    world.records = [_review("2026-11-29T10:00:00Z", "")]  # fill below
    install(monkeypatch, world)
    head = _head(repo)
    world.records = [_review("2026-11-29T10:00:00Z", head)]
    monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", "reviewer2")
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
    finally:
        os.chdir(old)
    assert rc == 0, capsys.readouterr().out


def test_reviewer_equal_pr_author_blocks(monkeypatch, tmp_path, capsys) -> None:
    """RED: an allow-listed login identical to the PR author was accepted —
    identity matching, not independent review. GREEN: BLOCKED."""
    world = World()
    world.pr_author = "reviewer2"          # same as the allow-list entry
    world.records = [_review("2026-11-29T10:00:00Z", SHA_A)]
    rc, head = _run(monkeypatch, tmp_path, world, env_allow="reviewer2")
    out = capsys.readouterr().out
    assert rc == 2, out[-300:]
    assert "distinct" in out.lower() or "independen" in out.lower(), out[-300:]


def test_allowlist_multiple_env_logins(monkeypatch, tmp_path, capsys) -> None:
    world = World()
    world.records = []
    import revise_task as rt
    repo = _repo(tmp_path)
    head = _head(repo)
    world.records = [_review("2026-11-29T10:00:00Z", head, user="reviewer3")]
    install(monkeypatch, world)
    monkeypatch.setenv("VLN_TRUSTED_REVIEWERS", "reviewer2, reviewer3")
    old = os.getcwd()
    monkeypatch.chdir(repo)
    try:
        rc = rt.main_with_args(["revise_task.py", "--pr", "1"])
    finally:
        os.chdir(old)
    assert rc == 0


# ============================================================================
# Parser — the REAL review format ('Reviewed PR Head SHA:') must parse
# ============================================================================

def test_parser_accepts_reviewed_pr_head_sha_format() -> None:
    """RED: the REWORK-03 review (7256771830) writes
    '**Reviewed PR Head SHA:** `…`' — the old regex required exactly
    'Reviewed Head SHA' and missed the whole review."""
    import revise_task as rt
    blob = (
        "## Gate Review — VLN-COLLAB-00-REWORK-03\n"
        f"- **Reviewed PR Head SHA:** `{SHA_A}`\n"
        "- **Base SHA:** `4f1487930afbd286f60dbda4396cd8606df2be08`\n"
        "- **Verdict:** **REWORK_REQUIRED**\n"
        "- **Merge authorization:** NOT AUTHORIZED\n")
    rec = rt.parse_gate_review(blob)
    assert rec is not None
    assert rec["reviewed_head_sha"] == SHA_A
    assert rec["verdict"] == "REWORK_REQUIRED"


# ============================================================================
# R5 (P0) — empty / uninspectable implementation diff
# ============================================================================

def _git_commit(repo: Path, msg: str, files: dict[str, str],
                allow_empty: bool = False) -> str:
    for name, content in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    cmd = ["git", "-c", "user.email=t@e.c", "-c", "user.name=t", "commit",
           "-q", "-m", msg]
    if allow_empty:
        cmd.append("--allow-empty")
    subprocess.run(cmd, cwd=repo, check=True)
    return _head(repo)


def _mk_report(base: str, impl: str, head: str, artifacts: list[str]) -> dict:
    return {"schema_version": "1", "task_id": "T", "base_branch": "main",
            "base_sha": base, "implementation_sha": impl,
            "branch": "task/x", "head_sha": head, "executor": "c",
            "tests": [], "execution_status": "PARTIAL",
            "artifacts": artifacts}


def _tree(repo: Path) -> set[str]:
    p = subprocess.run(["git", "ls-tree", "-r", "--name-only", "HEAD"],
                       cwd=repo, capture_output=True, text=True)
    return {l for l in p.stdout.splitlines() if l.strip()}


def test_validator_rejects_empty_implementation_commit(tmp_path) -> None:
    """RED: an empty commit's diff produced '' and was treated as a pass.
    GREEN: an EMPTY implementation commit is rejected."""
    import validate_report as vr
    repo = _repo(tmp_path)
    base = _head(repo)
    impl = _git_commit(repo, "empty", {}, allow_empty=True)
    ev = "artifacts/collaboration/vln-collab-00/evidence.log"
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    rep = _mk_report(base, impl, impl, [ev])
    errs = vr.validate(rep, repo, _tree(repo), pr_head=impl)
    assert any("empty" in e.lower() for e in errs), errs


def test_validator_rejects_uninspectable_diff(tmp_path) -> None:
    """RED: a git diff failure (root commit / no parent) yielded '' and
    the report-only check silently passed. GREEN: fail closed."""
    import validate_report as vr
    repo = _repo(tmp_path)
    base = _head(repo)                     # root commit
    rep = _mk_report(base, base, base, ["b.txt"])
    errs = vr.validate(rep, repo, {"b.txt"}, pr_head=base)
    assert any("inspect" in e.lower() for e in errs), errs


# ============================================================================
# Skill — protected configuration, no hardcoded login
# ============================================================================

def test_skill_references_protected_config() -> None:
    skill = (ROOT / ".claude/skills/vln-revise/SKILL.md").read_text()
    assert "VLN_TRUSTED_REVIEWERS" in skill, (
        "the Skill must consume the protected reviewer configuration")
    assert "CornerOfSkyline" not in skill, (
        "the Skill must never hardcode a reviewer login")


def test_finding_header_with_area_suffix_extracted() -> None:
    """The real review's fourth finding uses '**R4 / workflow integration —
    …**' — the header regex must capture the area suffix too."""
    import revise_task as rt
    blob = (
        "### MUST-FIX findings\n\n"
        "**R4 — malformed records can still produce a partial-success "
        "channel (P0).**\n1. x\n\n"
        "**R4 / workflow integration — the /vln-revise Skill does not "
        "pass the required allow-list (P1).**\n1. y\n\n"
        f"- **Reviewed PR Head SHA:** `{SHA_A}`\n"
        "- **Verdict:** **REWORK_REQUIRED**\n")
    rec = rt.parse_gate_review(blob)
    assert rec is not None
    assert len(rec["must_fix"]) == 2, rec["must_fix"]
    assert any("workflow integration" in m for m in rec["must_fix"])
