# CLAUDE.md — Claude Code engineering entry point

Read this BEFORE starting any task in this repository.

## Pre-task checklist (mandatory)

1. **Current GitHub Issues** — `gh issue list -R CornerOfSkyline/dimos`
   (requires Issues enabled; if disabled, work from the user's task text and
   record `issue_number: null` in reports — see Known Issues in
   `docs/engineering/PROJECT_STATE.md`).
2. **Current repository state** — branch, HEAD, clean worktree, untracked
   user files preserved (`dimos_repo_git_backup/` is the user's; never touch).
3. **Engineering roadmap** — `docs/engineering/ROADMAP.md`.
4. **Task baseline** — the Base branch + Base commit SHA named by the issue;
   verify it exists on the remote (`git ls-remote` / GitHub API) before
   branching.
5. **Acceptance conditions** — the issue's acceptance matrix; treat them as
   immutable.
6. **Existing decisions** — `docs/engineering/DECISIONS.md`; do not re-litigate
   decided matters inside an implementation task.

If any check fails (baseline missing on remote, scope conflict, missing
acceptance conditions, or an operation is not authorized) — STOP at that
safety node and report BLOCKED with the specific reason.

## Hard prohibitions

- Never change task goals, lower acceptance criteria, or declare Gate PASS
  (independent review belongs to ChatGPT — the `/vln-revise` flow never marks
  a review ACCEPTED itself).
- Never merge to `main` without explicit user authorization; never
  `push --force`; never rewrite history; never merge upstream without
  authorization.
- Never run speculative PASS reporting; every test result in a report comes
  from a real execution in this workspace.
- Never touch the running sim stack without authorization; never operate real
  Go2 hardware; always end live tests with the robot stationary.

## Engineering specification

The full cross-model guide is `AGENTS.md` (this file's sibling at the repo
root). It governs: collaboration model, task lifecycle, Git constraints,
testing norms, execution-report format, acceptance levels and merge
authorization. Follow it.

## Project skills

- `/vln-task <issue>` — start/execute a task end-to-end (never auto-merges).
- `/vln-revise <issue>` — apply review findings on the task branch.
- `/vln-status` — read-only engineering status overview.

## Operational facts (verified environment)

- Test cwd: `dimos/` (package dir); venv: `dimos/.venv`.
- Push verification needs retries on TLS timeouts (network is flaky; use
  `git ls-remote` + GitHub API, never trust `Everything up-to-date` alone).
- GitHub Issues on this fork are currently DISABLED (fork setting) — see
  PROJECT_STATE.md Known Issues; user authorization required to enable.
