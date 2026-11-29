---
name: vln-status
description: Read-only engineering status — baseline, branch, active tasks, PRs, unmerged work, blocked items. Modifies nothing.
---

# /vln-status — read-only status overview

Run, do not modify anything:

    python3 scripts/collaboration/doctor.py      # environment + capabilities
    python3 scripts/collaboration/status.py      # tasks/PRs/unmerged work

Present, grouped:

- **Current baseline**: `main` HEAD (local vs origin, synced or diverged).
- **Current branch & worktree**: branch, head, clean/dirty (user untracked
  backups are expected and not an anomaly).
- **Active tasks** (status:running) and **ready tasks** (status:ready) —
  from Issues when enabled; from `docs/engineering/PROJECT_STATE.md` +
  task branches when disabled.
- **Awaiting-review PRs** (status:review) — list with head branch and SHA.
- **Rework items** (status:rework) — which review each belongs to.
- **Accepted-not-merged** (status:accepted) — including verified-unmerged
  branches (e.g. M1-02A) from PROJECT_STATE.md.
- **Blocked tasks** (status:blocked) — with the blocking reason (e.g.
  "GitHub Issues disabled on the fork").
- **Environment anomalies** — anything doctor.py flagged (WARN/FAIL),
  verbatim and sanitized.

Everything in this skill is read-only: no issue/label/branch/metadata
mutations, no pushes.
