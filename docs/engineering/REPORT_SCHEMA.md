# REPORT_SCHEMA.md — execution report schema v1 (machine-readable JSON)

Each formal task ships `execution_report.json` (schema below) alongside the
human `execution_report.md`. Field set (task spec §五.11):

```json
{
  "schema_version": "1",
  "task_id": "VLN-COLLAB-00",
  "issue_number": null,          // null while Issues are disabled
  "issue_url": null,
  "pr_number": 12,               // null before PR creation
  "pr_url": "https://github.com/CornerOfSkyline/dimos/pull/12",
  "base_branch": "main",
  "base_sha": "4f1487930afbd286f60dbda4396cd8606df2be08",
  "head_sha": "<LAST implementation/evidence commit (report-commit convention; see Constraints>",
  "implementation_sha": "<SHA of the last code-content commit (ancestor of HEAD)>",
  "branch": "task/vln-collab-00-bootstrap",
  "executor": "claude-code",
  "execution_environment": {
    "os": "Ubuntu 22.04 (Linux 6.8)",
    "python": "3.12.10",
    "git": "2.34.1",
    "gh": "2.4.0",
    "claude_code": "2.1.332"
  },
  "execution_start": "2026-11-29T..Z",
  "execution_end": "2026-11-29T..Z",
  "modified_files": ["AGENTS.md", "..."],
  "commits": [{"sha": "…", "subject": "…"}],
  "tests": [
    {
      "name": "collaboration scripts unit tests",
      "command": "dimos/.venv/bin/python -m pytest scripts/collaboration/tests -q",
      "environment": "local sandbox",
      "exit_code": 0,
      "result": "PASS",
      "log": "artifacts/collaboration/vln-collab-00/test_run.log",
      "status": "PASS"
    }
  ],
  "acceptance_checks": [{"id": "A", "item": "…", "status": "PASS", "evidence": "…"}],
  "artifacts": ["artifacts/collaboration/vln-collab-00/execution_report.md"],
  "known_issues": ["GitHub Issues disabled on the fork"],
  "blocked_items": ["remote label creation (needs Issues enabled + user approval)"],
  "execution_status": "REVIEW_READY",
  "merge_authorized": false
}
```

Constraints:

- `tests[].status` ∈ {PASS, FAIL, SKIPPED, NOT_RUN, BLOCKED} — from real
  executions only.
- `execution_status` ∈ {REVIEW_READY, PARTIAL, BLOCKED}.
- SHA SEMANTICS (REWORK-03, validated fail-closed by
  `scripts/collaboration/validate_report.py` and `submit_task.py`):
  - `base_sha` — the task baseline commit (ancestor of `implementation_sha`).
  - `implementation_sha` — the LAST real code/config/test content commit.
    It must resolve to a real commit, be an ancestor of `head_sha`, and
    its diff must touch at least one non-evidence path (a report-only
    commit can NEVER be the implementation_sha).
  - `head_sha` — the last implementation/evidence commit the report
    describes. A report cannot contain its own commit SHA, so the final
    report/evidence commit on top of it is exempt: validation accepts
    `head_sha == actual head` OR (`head_sha == actual head~1` AND the
    trailing diff touches ONLY the report file itself and files inside
    the report's OWN task evidence directory, e.g.
    `artifacts/collaboration/<task>/`). The exemption is TASK-SCOPED —
    another task's evidence and arbitrary `docs/` or `artifacts/` paths
    are NOT exempt.
  - The FINAL pushed PR head (including trailing report commits) is
    stated in the completion reply and verified three-way
    (ls-remote == API == PR head); CI re-checks it via `--pr-head`
    against the real PR head.
  - CI selection (REWORK-05): `validate_pr_reports.py` validates the
    reports CHANGED by a PR strictly against its actual head; historical
    unchanged reports are validated in BOUND mode against their own
    recorded head; a PR changing no report gets an explicit
    NO REPORT CHANGED notice; deleting a report in a PR fails.
- Every SHA must resolve to a real git object in the repository the
  validator runs in (CI checks out the full history).
- `base_sha`, `implementation_sha`, `head_sha` MUST be full 40-hex SHAs —
  no shorthand, no placeholders, no prose.
- The `artifacts` field is MANDATORY: a non-empty list of committed
  evidence paths; every entry must exist in HEAD's tree (globs must
  match ≥ 1 path) and the report file itself must be committed.
- `merge_authorized` is `false` until the user explicitly authorizes; a
  report carrying `true` is rejected (BLOCKED) by the tooling and CI.
