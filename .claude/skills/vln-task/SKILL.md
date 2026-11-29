---
name: vln-task
description: Execute a Dimos-VLN engineering task from a GitHub issue (or task text when Issues are disabled) — branch, implement, test, report, push, PR. Never merges.
argument-hint: "<issue-number> | --task-id ID --base-sha SHA (Issues-disabled mode)"
---

# /vln-task — execute an engineering task end-to-end

You are the executing engineer for this repository. Follow AGENTS.md and
CLAUDE.md (repo root) at every step. NEVER auto-merge, NEVER force-push,
NEVER declare Gate PASS.

## Flow

1. **Read the task** — if GitHub Issues are enabled:
   `gh issue view <n> -R CornerOfSkyline/dimos --json number,title,state,labels,body`
   If Issues are disabled (check `gh api repos/CornerOfSkyline/dimos --jq .has_issues`),
   the user's pasted task text is the source; require the task ID and the
   full Base SHA from it.
2. **Pre-flight checks** (STOP + report BLOCKED on any failure):
   - issue state is OPEN and not already accepted/merged (labels);
   - task ID, Base branch, Base commit SHA, acceptance conditions all present;
   - `git fetch` + verify the Base SHA exists on the remote (`git ls-remote`,
     GitHub API — byte-exact);
   - worktree clean apart from user untracked files (`dimos_repo_git_backup/`).
3. **Prepare the branch** — `python3 scripts/collaboration/start_task.py <n>`
   (or `--task-id ID --base-sha SHA --allow-no-issues` in disabled mode).
   The branch is `task/<task-id-slug>` from the Base SHA.
4. **Plan** — write the implementation plan (scope, tests, evidence
   locations) before touching code. Respect forbidden-modification areas.
5. **Implement within scope** — evidence-first: reproduce defects RED and
   archive the log before fixing. Never lower acceptance criteria.
6. **Test for real** — run the exact test commands; record real exit codes.
   Test status vocabulary: PASS/FAIL/SKIPPED/NOT_RUN/BLOCKED only.
   LCM environmental failures are listed separately, never as regressions.
7. **Report** — `artifacts/<area>/<task-id>/execution_report.md` +
   `.json` per `docs/engineering/REPORT_SCHEMA.md` (distinguish the
   implementation SHA from the final PR head; no JSON self-reference).
8. **Submit** — `python3 scripts/collaboration/submit_task.py --report <path>`
   first (validations, dry-run), then with `--push --pr` once the user has
   authorized pushing. The script never merges; it read-backs the remote
   SHA byte-exact and fails loudly on any remote error.
9. **Status** — after push/PR the task is `status:review` (label the issue
   if Issues are enabled; otherwise record it in PROJECT_STATE.md).
10. **Reply** — handoff format: Task ID, Execution Status (REVIEW_READY/
    PARTIAL/BLOCKED), Repository, Base SHA, Head SHA, Issue/PR URLs,
    Acceptance Matrix results, Unit/Smoke test summary, Evidence paths,
    Known Issues, Required User Actions, Merge Authorization: NOT AUTHORIZED.

## Safety stops (report BLOCKED, do not proceed)

- baseline moved on the remote vs the issue's Base SHA;
- scope conflict or missing acceptance conditions;
- any requested operation outside the issue's authorization rules;
- review verdict found on a DIFFERENT head than current (requires re-review).
