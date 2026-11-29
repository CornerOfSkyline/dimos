# COLLABORATION.md — Dimos-VLN engineering collaboration spec

Owner layer for the collaboration model (the task-level execution rules live in
the repo-root `AGENTS.md`; this file adds the working agreement between
parties).

## Roles

| Party | Decides / does | Must not |
|---|---|---|
| User | technical direction, merge authorization, repo settings | — |
| ChatGPT | architecture, task design, independent Gate Review | — |
| Claude Code | analysis, implementation, tests, commits, execution reports | declare GATE_ACCEPTED; merge main; alter acceptance criteria |
| GitHub | task tracking (Issues), code review (PRs), shared evidence | — |

## Task flow (authoritative sequence)

```
1. ChatGPT/user opens an engineering Issue (engineering_task.yml)
       → status:ready
2. Claude Code runs /vln-task <n>
       → checks issue, baseline, workspace → creates task branch
       → implements within scope → runs tests → writes execution report
       → pushes, opens/updates PR → status:review
3. ChatGPT runs the Gate Review (gate_review.yml format)
       → ACCEPTED / REWORK_REQUIRED / BLOCKED (bound to the PR Head SHA)
4. On REWORK_REQUIRED → /vln-revise <n> → back to status:review (re-review)
5. On ACCEPTED → user grants merge authorization → merge (no-ff for feature
   blocks) → status:merged
```

## Change safety rules

- One task, one branch, one PR. Scope drift requires a new issue.
- The Base commit named in an issue is verified on the remote before work
  starts; if the remote moved, re-check with the issue author.
- Remote metadata changes (labels, milestones) are **dry-run first, user
  approval second** — never mutate directly.
- Idempotency: re-running any setup step must not duplicate labels, issues or
  PRs.
- Network failures are never reported as success; every remote mutation is
  followed by an independent read-back.

## Evidence rules

- Reproduce-first: bug fixes archive a RED log before the fix.
- Live-sim evidence records executor, motion channel, start/end poses and
  end-of-test rest verification.
- Honest limits: unverified capabilities are listed as such (e.g. M2-03's
  "six real move_to calls, zero verified arrivals" is recorded, not hidden).
- Reports use the shared schema in
  `docs/engineering/REPORT_SCHEMA.md` (v1) and distinguish the implementation
  SHA from the final PR head SHA.

## Communication contract

- Final task replies use the handoff format (Task ID, Status, Repository,
  Base SHA, Head SHA, Issue/PR URLs, Acceptance Matrix, Known Issues,
  Required User Actions, Merge Authorization) so they can be pasted to
  ChatGPT without re-editing.
