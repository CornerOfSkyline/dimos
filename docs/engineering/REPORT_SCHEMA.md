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
  "head_sha": "<final PR head AFTER the report commit>",
  "implementation_sha": "<SHA of the code-content commit, before report/docs>",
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
- `head_sha` vs `implementation_sha`: the report commit changes the head, so
  the SHA of the *tested* implementation is recorded separately; the final
  `head_sha` is written in the completion reply (and verified three-way),
  avoiding JSON self-reference (the file cannot contain its own commit SHA).
- `merge_authorized` is `false` until the user explicitly authorizes.
