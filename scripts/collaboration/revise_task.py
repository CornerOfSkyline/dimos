#!/usr/bin/env python3
"""revise_task.py — read the latest trusted Gate Review for a task.

REWORK-03 (review comment 7256050140, R4 fixes):
- FAIL-CLOSED CHANNELS: the authoritative Gate-Review channel set is
  explicit — (A) issue/PR conversation comments, (B) PR review
  submissions (when --pr is given). If ANY required channel fails, the
  whole read returns BLOCKED (rc=2) with the real error preserved; a
  partially-successful read NEVER produces a "latest review". Empty
  data, network errors, auth errors and "reviews exist but none
  trusted" are reported distinctly.
- REVIEWER ALLOW-LIST (protected): association is NOT trust, and a CLI
  argument is NOT accepted (the executor must not pick the reviewer).
  The allow-list comes from the operator-set environment variable
  VLN_TRUSTED_REVIEWERS (comma-separated), and the trusted login must be
  DISTINCT from the PR author/executor — identity matching is not an
  independent review. Without this configuration the gate stays BLOCKED.
- INLINE CODE COMMENTS ARE NOT GATE REVIEWS: pulls/{pr}/comments is
  fetched for information only and can never satisfy the gate; only
  conversation comments and PR review submissions are authoritative —
  a SHA/Verdict pair in an inline comment does not make it a review.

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
import os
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

_REVIEWED_SHA = re.compile(
    r"[Rr]eviewed\s+(?:PR\s+)?Head\s+SHA\D{0,10}([0-9a-f]{40})")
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
    r"^\s*\*{0,2}(R\d+(?:\s*/\s*[^—\n-]+)?\s*[—-][^\n]*)\*{0,2}"
    r"\s*$", re.M)
_SUGG = re.compile(
    r"^[-*]\s*(?:\[ \]\s*)?(Suggestion[^.\n]*[.\n]?.*)$", re.M | re.I)

# Authoritative Gate-Review channels (REWORK-03 R4-1). Every entry is
# REQUIRED when its scope is requested; any failure blocks the whole read.
AUTHORITATIVE_CHANNELS = (
    "issue_comments",     # issues/{issue}/comments (task-issue conversation)
    "pr_conversation",    # issues/{pr}/comments (PR conversation — where
                          # the real Gate Reviews arrive)
    "pr_reviews",         # pulls/{pr}/reviews (formal review submissions)
)
# pulls/{pr}/comments (inline code comments) is fetched for information
# only and is NEVER authoritative — an inline comment containing SHA and
# Verdict lines must not become a standalone Gate Review (REWORK-03 R4).


def _classify_error(stderr: str, rc: int) -> str:
    s = (stderr or "").lower()
    if "not found" in s or "http 404" in s:
        return "not-found"
    if "gh auth" in s or "http 401" in s or "http 403" in s \
            or "not logged in" in s:
        return "auth"
    if "timeout" in s or "connection" in s or "network" in s or "tls" in s \
            or rc == 124:
        return "network"
    return "unknown"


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


def _trusted_identity(record: dict, allowlist: list[str]) -> bool:
    """REWORK-03 R4: ONLY an explicitly allow-listed reviewer login is
    trusted. Author association is deliberately NOT sufficient — it does
    not establish independence from the executor/PR author."""
    return bool(allowlist) and record.get("user") in allowlist


def _fetch_records(path: str, jq: str) -> tuple[list[dict], dict | None]:
    """Fetch one channel as individual records. Returns (records, error)
    where error is a dict {kind, detail} — kind ∈ network/auth/not-found/
    unknown — or None. The real error text is preserved, never swallowed."""
    p = gitmeta.gh(["api", "--paginate", path, "--jq", jq], timeout=30)
    if p.returncode != 0:
        detail = (p.stderr or "channel read failed").strip()[:200]
        return [], {"kind": _classify_error(p.stderr or "", p.returncode),
                    "detail": detail}
    records: list[dict] = []
    bad_lines = 0
    for line in (p.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            inner = json.loads(line)   # line is a JSON-encoded string
            record = json.loads(inner) if isinstance(inner, str) else inner
        except json.JSONDecodeError:
            bad_lines += 1
            continue
        if not (isinstance(record, dict) and isinstance(
                record.get("body"), str)):
            bad_lines += 1              # wrong shape — not a review record
            continue
        records.append(record)
    if bad_lines:
        # REWORK-03 review R4 (P0): a malformed line could BE the newest
        # review — any invalid record line makes the whole channel a
        # payload failure, even when other records parsed. No partial
        # success on an authoritative channel, ever.
        return [], {"kind": "payload",
                    "detail": f"{bad_lines} malformed/invalid record "
                              "line(s) in the channel — refusing a partial "
                              "read"}
    return records, None


def _fetch_issue_channel(issue: int) -> tuple[list[str], str | None]:
    records, err = _fetch_records(
        f"repos/{gitmeta.REPO_SLUG}/issues/{issue}/comments",
        _ISSUE_COMMENTS_JQ)
    return [r["body"] for r in records], (err["detail"] if err else None)


def _fetch_channel(name: str, issue: int | None = None,
                    pr: int | None = None) -> tuple[list[dict], dict | None]:
    """Fetch ONE named authoritative channel."""
    if name == "issue_comments":
        if issue is None:
            return [], None
        return _fetch_records(
            f"repos/{gitmeta.REPO_SLUG}/issues/{issue}/comments",
            _ISSUE_COMMENTS_JQ)
    if name == "pr_conversation":
        if pr is None:
            return [], None
        return _fetch_records(
            f"repos/{gitmeta.REPO_SLUG}/issues/{pr}/comments",
            _ISSUE_COMMENTS_JQ)
    if name == "pr_reviews":
        if pr is None:
            return [], None
        return _fetch_records(
            f"repos/{gitmeta.REPO_SLUG}/pulls/{pr}/reviews", _PR_REVIEWS_JQ)
    raise ValueError(f"unknown channel {name!r}")


def collect_trusted_records(issue: int | None, pr: int | None,
                             allowlist: list[str],
                             ) -> tuple[list[tuple[str, dict]],
                                        list[dict], list[dict]]:
    """Fetch ALL authoritative channels; trust only allow-listed,
    structured reviews. Returns (trusted, channel_results, inline_info).

    channel_results[i] = {channel, ok, kind, detail, records}. A channel
    that failed is REPORTED (ok=False) — the caller must BLOCK overall;
    a partial read never yields a "latest review". Inline code comments
    are fetched for information only and are NEVER trusted (REWORK-03 R4).
    """
    channel_results: list[dict] = []
    all_records: list[dict] = []
    for name in AUTHORITATIVE_CHANNELS:
        if name == "issue_comments" and issue is None:
            continue
        if name in ("pr_conversation", "pr_reviews") and pr is None:
            continue
        records, err = _fetch_channel(name, issue=issue, pr=pr)
        channel_results.append({
            "channel": name,
            "ok": err is None,
            "kind": "ok" if err is None else err["kind"],
            "detail": "" if err is None else err["detail"],
            "records": len(records),
        })
        all_records += records

    inline_info: list[dict] = []
    if pr is not None:
        inline, ierr = _fetch_records(
            f"repos/{gitmeta.REPO_SLUG}/pulls/{pr}/comments",
            _ISSUE_COMMENTS_JQ)
        inline_info.append({
            "channel": "inline_comments",
            "ok": ierr is None,
            "kind": "ok" if ierr is None else ierr["kind"],
            "detail": "" if ierr is None else ierr["detail"],
            "records": len(inline),
            "authoritative": False,
        })

    trusted: list[tuple[str, dict]] = []
    for record in all_records:  # authoritative records only
        if not _trusted_identity(record, allowlist):
            continue
        parsed = parse_gate_review(record["body"])
        if parsed is not None:
            trusted.append((_record_timestamp(record), parsed))
    return trusted, channel_results, inline_info


def _current_head() -> str:
    p = gitmeta.git(["rev-parse", "HEAD"])
    return (p.stdout or "").strip()


def main_with_args(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("issue", nargs="?", type=int,
                    help="task issue number (issue-comments channel)")
    ap.add_argument("--pr", type=int,
                    help="PR number (reviews + conversation channels)")
    ap.add_argument("--expect-head",
                    help="secondary cross-check of the repo HEAD")
    ap.add_argument("--trusted-reviewer", action="append",
                    metavar="LOGIN", dest="trusted_reviewer",
                    help="NOT accepted for the production gate — the "
                         "allow-list must come from the operator-set "
                         "VLN_TRUSTED_REVIEWERS environment variable.")
    args = ap.parse_args(argv[1:])

    if not args.issue and not args.pr:
        print("[BLOCKED] need an issue number or --pr <n>")
        return 2

    # REWORK-03 review R4 (P0): the allow-list comes from a PROTECTED
    # source the executor does not control at call time — never a CLI
    # argument (that would let the executor pick its own login).
    if args.trusted_reviewer:
        print("[BLOCKED] --trusted-reviewer is not accepted for the "
              "production gate — the executor must not select the reviewer "
              "identity. Configure the operator-set environment variable "
              "VLN_TRUSTED_REVIEWERS (comma-separated logins) instead.")
        return 2

    allowlist = [x.strip()
                 for x in os.environ.get("VLN_TRUSTED_REVIEWERS", "").split(
                     ",") if x.strip()]

    trusted, channel_results, inline_info = collect_trusted_records(
        args.issue, args.pr, allowlist)

    # per-channel status: kinds are DISTINCT (network/auth/not-found/
    # unknown/payload vs ok; empty is counted, not failed)
    for c in channel_results + inline_info:
        if c["ok"]:
            suffix = " (non-authoritative)" if not c.get(
                "authoritative", True) else ""
            print(f"[channel] {c['channel']}{suffix}: ok, "
                  f"records={c['records']}", file=sys.stderr)
        else:
            print(f"[channel] {c['channel']}: FAILED ({c['kind']}): "
                  f"{c['detail']}", file=sys.stderr)

    # R4-1 (REWORK-03): ANY required channel failure blocks the whole
    # read — a partial result could miss a newer review.
    failed = [c for c in channel_results if not c["ok"]]
    if failed:
        print("[BLOCKED] required review channel(s) failed — a partial "
              "read cannot establish the LATEST Gate Review:")
        for c in failed:
            print(f"  - {c['channel']}: [{c['kind']}] {c['detail']}")
        return 2

    # R4 (REWORK-03): protected allow-list required; association is not trust.
    if not allowlist:
        print("[BLOCKED] no reviewer allow-list configured — author "
              "association alone is not trust. The operator must set the "
              "protected environment variable VLN_TRUSTED_REVIEWERS "
              "(comma-separated logins) to an identity DISTINCT from the "
              "PR author/executor.")
        return 2

    # REWORK-03 review R4 (P0): the trusted reviewer must be INDEPENDENT
    # of the PR author/executor — identity matching is not peer review.
    if args.pr is not None:
        pa = gitmeta.gh(["api", f"repos/{gitmeta.REPO_SLUG}/pulls/{args.pr}",
                         "--jq", ".user.login"], timeout=30)
        if pa.returncode != 0:
            print("[BLOCKED] cannot read the PR author — independence of "
                  "the reviewer cannot be verified: "
                  f"[{_classify_error(pa.stderr or '', pa.returncode)}] "
                  f"{(pa.stderr or '').strip()[:160]}")
            return 2
        author = (pa.stdout or "").strip()
        same = [a for a in allowlist if a == author]
        if same:
            print(f"[BLOCKED] the trusted reviewer(s) {same} equal the PR "
                  f"author {author!r} — the reviewer must be DISTINCT from "
                  "the PR author/executor for an independent Gate Review. "
                  "Configure VLN_TRUSTED_REVIEWERS with the independent "
                  "reviewer identity.")
            return 2

    total_records = sum(c["records"] for c in channel_results)
    if not trusted:
        if total_records == 0:
            print(f"[BLOCKED] no Gate Review: all "
                  f"{len(channel_results)} authoritative channel(s) are "
                  "EMPTY (data is empty — not a read failure)")
        else:
            print(f"[BLOCKED] no trusted structured Gate Review in "
                  f"{total_records} record(s): reviews exist, but none is "
                  "an allow-listed structured Gate Review")
        return 2

    # chronological: newest trusted review by its real timestamp
    trusted.sort(key=lambda t: t[0])
    ts, latest = trusted[-1]
    same_ts = [t for t_ts, t in trusted
               if t_ts == ts
               and (t["reviewed_head_sha"], t["verdict"])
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

    # stale is a HARD BLOCK against the CURRENT repo HEAD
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
