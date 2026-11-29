# Dimos-VLN Engineering Agent Guide (AGENTS.md)

> **Scope note**: this file is the VLN engineering collaboration layer for the
> `CornerOfSkyline/dimos` working fork of `dimensionalOS/dimos`. The upstream
> project guide lives at `dimos/AGENTS.md` (agent operating manual: blueprints,
> modules, skills, MCP, CLI). The two do not overlap: this file governs HOW
> engineering tasks are executed, reviewed and merged in THIS repository.

## 1. Project goal and layout

Build VLN (vision-language navigation) and agent task-execution capability on
DimOS: M0 closed-loop validation → M1 task lifecycle & authorization → M2
execution supervision & mission planning, all validated in MuJoCo simulation
(office_555) against the live stack.

| Path | Meaning |
|---|---|
| `dimos/` | the upstream DimOS source tree (package root for tests: `dimos/dimos/…`) |
| `artifacts/` | engineering evidence: per-task reports, RED/GREEN logs, live-run JSON |
| `docs/engineering/` | collaboration specs, project state, roadmap, decisions, acceptance |
| `scripts/collaboration/` | deterministic Git/GitHub helper scripts |
| `.github/` | issue/PR templates, workflows (this fork's own, non-conflicting with `dimos/.github/`) |

**Do not confuse** `dimos/.github/` (upstream's) with the fork-root `.github/`
(this project's collaboration templates). Both exist; only the fork-root one is
ours to extend.

## 2. Collaboration model

| Party | Responsibility |
|---|---|
| **ChatGPT** | architecture, technical direction, task design, independent review, stage acceptance |
| **Claude Code** | local analysis, implementation, testing, Git commits, execution reports |
| **GitHub** | shared tasks (Issues), status, code, evidence, review results |
| **User** | key technical decisions, final merge authorization |

Claude Code must NEVER: change task goals on its own, lower acceptance criteria,
declare `GATE_ACCEPTED` (that verdict belongs to the independent reviewer), or
merge to `main` without explicit user authorization.

## 3. Development environment

- Linux (Ubuntu 22.04) + zsh; git ≥ 2.34; Python 3.12 (`dimos/.venv`)
- `gh` CLI authenticated (`CornerOfSkyline`), admin on this repo
- Claude Code 2.1.x; project skills in `.claude/skills/`
- The sim stack (office_555) usually runs; **never restart or stop it** without
  explicit authorization. Real Go2 hardware is out of bounds for all VLN tasks.

## 4. Task lifecycle (states map 1:1 to issue labels)

```
status:ready → status:running → status:review
                              ↘ status:rework → status:review
       status:blocked (any time)  → status:accepted → status:merged
```

- Tasks are GitHub Issues created from `.github/ISSUE_TEMPLATE/engineering_task.yml`
  (or `gate_review.yml` for reviews).
- One task = one branch `task/<task-id-slug>` from the recorded Base commit.
- Execution follows the skill `/vln-task`; revision `/vln-revise`; read-only
  status `/vln-status`.

## 5. Git constraints (non-negotiable)

1. Never modify `main` directly; always branch.
2. Never `git push --force`, never auto-merge, never rewrite history.
3. Preserve user untracked files (e.g. `dimos_repo_git_backup/`).
4. Pushes verified independently (`git ls-remote` AND GitHub API, byte-exact).
5. Sensitive material (API keys, tokens, SSH keys) never committed.
6. Upstream sync requires explicit user authorization — do not add `upstream`
   or merge `dimensionalOS/dimos` on your own.

## 6. Testing norms

- Unit tests: `dimos/.venv/bin/python -m pytest dimos/navigation/experimental/ …`
  from the `dimos/` package directory (cwd matters).
- Static: ruff + mypy on touched production files.
- LCM-dependent failures in `dimos/core/` are environmental (no UDP multicast in
  sandbox) — always listed separately, never counted as regressions.
- Evidence-first: reproduce bugs RED before fixing; archive the RED log; only
  then fix. Test results come from real executions only — no speculated PASS.
- Live-sim validation: never restart the stack, never touch a real robot,
  ensure the robot is stationary at the end, record executor/channels honestly.

## 7. Execution report norm

Every task ships `artifacts/<area>/<task-id>/report.md` (+ machine-readable
JSON where specified) covering: SHAs, scope, tests (PASS/FAIL/SKIPPED/NOT_RUN/
BLOCKED only), acceptance matrix, known issues, blocked items. Reports
distinguish the **implementation SHA** from the **final PR Head SHA** (the
report commit itself changes the head — never self-reference).

Large logs / weights / videos stay out of Git; commit summaries, paths,
checksums or links only.

## 8. Stage acceptance

Acceptance levels (see `docs/engineering/ACCEPTANCE.md`) are NOT
interchangeable: IMPLEMENTATION_COMPLETE ≠ TEST_PASS ≠ REVIEW_READY ≠
GATE_ACCEPTED ≠ MERGE_AUTHORIZED ≠ MERGED. A Gate Review binds to one PR Head
SHA; new commits after a review require re-review.

## 9. Merge authorization

Only the user authorizes `main` merges. After a GATE_ACCEPTED review, prepare
the merge report and request authorization explicitly. Three-way SHA
verification (local HEAD == ls-remote == GitHub API) is mandatory before
declaring any merge complete.
