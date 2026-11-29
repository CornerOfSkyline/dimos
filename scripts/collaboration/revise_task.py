#!/usr/bin/env python3
"""revise_task.py — read the latest trusted Gate Review for a task.

REWORK-02 (review comment 7255006293, R4 fixes):
- STALE IS HARD-BLOCKED against the CURRENT repository HEAD (git
  rev-parse in the caller's repo). A review whose SHA differs from HEAD
  returns rc=2 — regardless of --expect-head (which is now only a
  secondary consistency cross-check).
- PER-RECORD channel reads: every issue comment / PR review / PR review
  comment is fetched as an individual record (one `tojson` line per
  record — a JSON-encoded string, immune to multi-line bodies; the old
  fake-delimiter split concatenated separate comments into one blob).
- CHRONOLOGICAL selection: trusted records are sorted by their real
  timestamp (created_at / submitted_at) — "latest" is the newest by
  time, not the last in channel concatenation order.
- TRUSTED REVIEWER IDENTITY: records from accounts without
  OWNER/COLLABORATOR/MEMBER author-association are not trusted Gate
  Reviews (pin an explicit login with --trusted-reviewer to tighten).
- CONFLICT REJECTION: a record carrying conflicting Verdict lines or
  conflicting Reviewed-Head-SHA lines is not trusted; multiple trusted
  reviews with different (SHA, verdict) that cannot be ordered are
  BLOCKED, never silently picked.
- The parser tolerates markdown decoration ('**Reviewed Head SHA:**'
  / '**Verdict:** **REWORK_REQUIRED**') but does NOT match executor
  prose like 'Reviewed Head SHA (this rework's base)' or 'Verdict of
  record'.

Exit codes: 0 parsed & current / 1 read failure / 2 BLOCKED (no trusted
review, conflicting reviews, or stale vs current HEAD).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gitmeta  # noqa: E402

# One JSON string per record: `--jq '.[] | tojson'` guarantees a single
# line per record even when bodies contain newlines.
_ISSUE_COMMENTS_JQ = (
    ".[] | {body: .body, created_at: .created_at, "
    "author_association: .author_association, user: .user.login} | tojson")
_PR_REVIEWS_JQ = (
    ".[] | {body: .body, submitted_at: .submitted_at, "
    "author_association: .author_association, user: .user.login} | tojson")

_REVIEWED_SHA = re.compile(r"[Rr]eviewed\s+Head\s+SHA\D{0,10}([0-9a-f]{40})")
_VERDICT_LINE = re.compile(
    r"^\s*[-*]\s*[`*]*\s*Verdict[`]*\s*[:：]?[\s`*]*"
    r"(ACCEPTED|REWORK_REQUIRED|BLOCKED)[`*]*\s*$", re.M)
_MUST = re.compile(
    r"^[-*]\s*(?:\[ \]\s*)?(MUST[- ]FIX[^.\n]*[.\n]?.*)$", re.M | re.I)
# REWORK-02 review format: '### MUST-FIX findings' section with bold
# finding headers like '**R3 — transition.py is not safe to use yet (P0).**'
_MUST_SECTION = re.compile(
    r"^#+\s*MUST[- ]FIX.*$|^\*\*MUST[- ]FIX.*\*\*\s*$", re.M | re.I)
_FINDING_HEADER = re.compile(
    r"^\s*\*{0,2}(R\d+\s*[—-][^\n]*)\*{0,2}\s*$", re.M)
_SUGG = re.compile(
    r"^[-*]\s*(?:\[ \]\s*)?(Suggestion[^.\n]*[.\n]?.*)$", re.M | re.I)

TRUSTED_ASSOCIATIONS = {"OWNER", "COLLABORATOR", "MEMBER"}


def parse_gate_review(blob: str) -> dict[str, Any] | None:
    """THE production parser. Returns a trusted review dict, or None when
    this blob is not one: no SHA line, no Verdict line, truncated SHA,
    unknown verdict, or CONFLICTING SHA/verdict lines inside one record.
    Markdown decoration (bold/code) is tolerated; executor phrasings
    ('Verdict of record', 'Reviewed Head SHA (…)') do not match."""
    shas = _REVIEWED_SHA.findall(blob or "")
    if len(set(shas)) != 1:
        return None  # missing or conflicting SHA lines
    verdicts = _VERDICT_LINE.findall(blob or "")
    if len(set(verdicts)) != 1:
        return None  # missing or conflicting Verdict lines
    must = [s.strip() for s in _MUST.findall(blob)]
    if not must and _MUST_SECTION.search(blob):
        # numbered finding headers (R1-R7, P0/P1 tags) inside a
        # MUST-FIX section
        must = [s.strip("* \t") for s in _FINDING_HEADER.findall(blob)]
    sugg = [s.strip() for s in _SUGG.findall(blob)]
    return {
        "reviewed_head_sha": shas[0],
        "verdict": verdicts[0],
        "must_fix": must,
        "suggestions": sugg,
    }


def _record_timestamp(record: dict) -> str:
    return record.get("created_at") or record.get("submitted_at") or ""


def _trusted_identity(record: dict, pinned: str | None) -> bool:
    if pinned is not None:
        return record.get("user") == pinned
    return record.get("author_association") in TRUSTED_ASSOCIATIONS


def _fetch_records(path: str, jq: str) -> tuple[list[dict], str | None]:
    """Fetch one channel as individual records (dicts with body +
    timestamp + identity). Returns (records, error)."""
    p = gitmeta.gh(["api", "--paginate", path, "--jq", jq], timeout=30)
    if p.returncode != 0:
        return [], (p.stderr or "channel read failed").strip()[:160]
    records: list[dict] = []
    for line in (p.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            inner = json.loads(line)   # line is a JSON-encoded string
            record = json.loads(inner) if isinstance(inner, str) else inner
        except json.JSONDecodeError:
            continue                    # skip malformed lines, never merge
        if isinstance(record, dict) and record.get("body"):
            records.append(record)
    return records, None


def _fetch_issue_channel(issue: int) -> tuple[list[str], str | None]:
    records, err = _fetch_records(
        f"repos/{gitmeta.REPO_SLUG}/issues/{issue}/comments",
        _ISSUE_COMMENTS_JQ)
    return [r["body"] for r in records], err


def _fetch_pr_channels(pr: int) -> tuple[list[dict], str | None]:
    """All PR-side channels as individual records: PR reviews, PR review
    (inline) comments, AND the PR's issue-conversation comments
    (`issues/{pr}/comments` — a PR's conversation comments ARE issue
    comments on the PR number; the real Gate Reviews arrive here)."""
    records: list[dict] = []
    reviews, err1 = _fetch_records(
        f"repos/{gitmeta.REPO_SLUG}/pulls/{pr}/reviews", _PR_REVIEWS_JQ)
    records += reviews
    inline, err2 = _fetch_records(
        f"repos/{gitmeta.REPO_SLUG}/pulls/{pr}/comments", _ISSUE_COMMENTS_JQ)
    records += inline
    convo, err3 = _fetch_records(
        f"repos/{gitmeta.REPO_SLUG}/issues/{pr}/comments", _ISSUE_COMMENTS_JQ)
    records += convo
    return records, err1 or err2 or err3


def collect_trusted_records(issue: int | None, pr: int | None,
                             pinned_reviewer: str | None = None
                             ) -> tuple[list[tuple[str, dict]], list[str], bool]:
    """Fetch all channels, keep only identity-trusted structured reviews.
    Returns ([(timestamp, parsed)], errors, any_channel_ok)."""
    all_records: list[dict] = []
    errors: list[str] = []
    any_ok = False
    if issue is not None:
        records, err = _fetch_records(
            f"repos/{gitmeta.REPO_SLUG}/issues/{issue}/comments",
            _ISSUE_COMMENTS_JQ)
        all_records += records
        if err:
            errors.append(f"issue channel: {err}")
        else:
            any_ok = True
    if pr is not None:
        records, err = _fetch_pr_channels(pr)
        all_records += records
        if err:
            errors.append(f"pr channel: {err}")
        else:
            any_ok = True

    trusted: list[tuple[str, dict]] = []
    for record in all_records:
        if not _trusted_identity(record, pinned_reviewer):
            continue
        parsed = parse_gate_review(record["body"])
        if parsed is not None:
            trusted.append((_record_timestamp(record), parsed))
    return trusted, errors, any_ok


def _current_head() -> str:
    p = gitmeta.git(["rev-parse", "HEAD"])
    return (p.stdout or "").strip()


def main_with_args(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("issue", nargs="?", type=int,
                    help="task issue number (issue-comments channel)")
    ap.add_argument("--pr", type=int,
                    help="PR number (reviews + inline + issue comments)")
    ap.add_argument("--expect-head",
                    help="secondary cross-check: the head you believe is "
                         "current (must equal the review SHA AND the repo "
                         "HEAD)")
    ap.add_argument("--trusted-reviewer",
                    help="pin the reviewer login (default: trust "
                         "OWNER/COLLABORATOR/MEMBER association)")
    args = ap.parse_args(argv[1:])

    if not args.issue and not args.pr:
        print("[BLOCKED] need an issue number or --pr <n>")
        return 2

    trusted, errors, any_ok = collect_trusted_records(
        args.issue, args.pr, args.trusted_reviewer)
    if not trusted:
        detail = f"; channels: {'; '.join(errors)}" if errors else ""
        print(f"[BLOCKED] no identity-trusted structured Gate Review found "
              f"({len(errors)} channel errors, any_ok={any_ok}){detail}")
        return 2

    # chronological: newest trusted review by its real timestamp
    trusted.sort(key=lambda t: t[0])
    ts, latest = trusted[-1]
    duplicates = [t for _, t in trusted
                  if (t["reviewed_head_sha"], t["verdict"])
                  != (latest["reviewed_head_sha"], latest["verdict"])]
    if duplicates:
        # same-content repeats (edits/reposts) are fine; DIFFERENT content
        # that cannot be resolved chronologically is a conflict only when
        # it carries the same timestamp — newest-wins is the documented
        # resolution otherwise (a superseding review is explicitly newer)
        same_ts = [t for t_ts, t in trusted
                   if t_ts == ts and (t["reviewed_head_sha"], t["verdict"])
                   != (latest["reviewed_head_sha"], latest["verdict"])]
        if same_ts:
            print("[BLOCKED] conflicting trusted reviews with equal "
                  "timestamps — ask the reviewer to supersede explicitly; "
                  "refusing to pick silently")
            return 2

    head = _current_head()
    out = dict(latest)
    out["current_head"] = head
    out["review_timestamp"] = ts
    out["head_matches_review"] = latest["reviewed_head_sha"] == head

    if args.expect_head and args.expect_head != head:
        out["expect_head_differs_from_repo_head"] = True

    print(json.dumps(out, indent=2))

    # R4.1: STALE IS A HARD BLOCK against the CURRENT repo HEAD.
    if not out["head_matches_review"]:
        print("[BLOCKED] the review is stale: its Reviewed Head SHA "
              f"({latest['reviewed_head_sha'][:12]}) != current repo HEAD "
              f"({head[:12]}) — a NEW review of the current head is "
              "required; do not act on the old verdict")
        return 2
    return 0


def main() -> int:
    return main_with_args(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
