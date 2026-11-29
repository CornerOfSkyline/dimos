---
name: vln-revise
description: Apply a Gate Review's must-fix items on the existing task branch — bounded to the review scope, re-test, update report/PR, back to review. Never marks the review ACCEPTED.
argument-hint: "<issue-number>"
---

# /vln-revise — apply review findings

Never declare the review ACCEPTED — that verdict belongs to the independent
reviewer (ChatGPT). You implement fixes, update evidence, and return the task
to review state.

## Flow

1. **Read the review** — `python3 scripts/collaboration/revise_task.py <n>`
   (or `--pr <n>` when Issues are disabled). It extracts the verdict, the
   reviewed Head SHA, the MUST-FIX items and the suggestions.
   The trusted reviewer identity is provided ONLY through the protected,
   operator-set environment variable `VLN_TRUSTED_REVIEWERS`
   (comma-separated logins). Never hardcode a login and never pass one on
   the command line — the executor must not select the reviewer. The
   configured identity must be DISTINCT from the PR author/executor.
   If the variable is missing the reader BLOCKS: ask the operator which
   independent reviewer account to configure, then re-run.
2. **Check the review base** — if `reviewed_head_sha != current head`, the
   review is stale for the new head: note it in the report; after your
   revision commits the PR must be re-reviewed anyway (a review binds to one
   Head SHA).
3. **Separate must-fix from suggestions** — must-fix items are the revision
   scope; suggestions are optional improvements. Do NOT expand scope beyond
   the must-fix list without checking with the user (a scope change needs a
   new issue).
4. **Implement on the original task branch** — no new branch, no history
   rewrite, no force-push. Reproduce each fixed defect RED-first where a
   defect is claimed.
5. **Re-run the related tests** — the suites covering the touched code, plus
   the task's original regression set. Real exit codes only.
6. **Update the report** — the same `execution_report.json`, with new
   commits appended and a `revision` section noting: reviewed SHA → new
   implementation SHA, per-item fix status, re-run results.
7. **Push & update PR** — `submit_task.py --report <path> --push`
   (PR exists; the push updates it). Read-back verification is the script's
   job; report any remote failure explicitly.
8. **Back to review** — the task returns to `status:review`; tell the user
   the PR awaits re-review bound to the NEW head.

## Prohibitions

- Never mark or imply GATE_ACCEPTED yourself.
- Never merge the PR (even if the old verdict was ACCEPTED — a new head
  needs a new review, and merges need explicit user authorization).
