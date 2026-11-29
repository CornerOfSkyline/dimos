# PROJECT_STATE.md — verified engineering state (fork: CornerOfSkyline/dimos)

- **State updated**: 2026-11-29 (VLN-COLLAB-00 bootstrap survey; git-verified)
- **Repository**: https://github.com/CornerOfSkyline/dimos (fork of
  https://github.com/dimensionalOS/dimos; upstream NOT configured as a remote —
  syncing requires explicit user authorization)
- **Default branch**: `main`. **Working branch for this task**:
  `task/vln-collab-00-bootstrap`
- **Current baseline commit on main**: `4f1487930afbd286f60dbda4396cd8606df2be08`
  (M2-03-MERGE report; local == origin/main, byte-verified)

## Verified milestones (all VERIFIED_MERGED — ancestry-checked against main)

| Milestone | Scope | Merge evidence | Artifacts |
|---|---|---|---|
| M0 Closed-Loop Validation + Gate | VLN skills closed-loop in MuJoCo; PD damping, BGR wire order, drive_hz=50, MCP RPC timeout fix | `95ebead` (merge), `0244d73` (gate docs) | `artifacts/vln_m0/` |
| M1-01 Task Lifecycle | VlnTaskRuntime, states/reasons, tool-stream lifecycle, status skill | `d02041a`, `bb28ee0` | `artifacts/vln_m1/m1_01/` + `m1_merge_report.md` |
| M1-01B Message Lifecycle + Gates | message kinds, stale gating, product-turn motion guard, arming ledger, stop-race epoch (FINAL-GATE/STOP-RACE) | `16a61b3`, `f5f1a21`, `9f91a8c`, `91b5e30` | `artifacts/vln_m1/m1_01b*/` |
| M1-01B OBSERVE + FOLLOWUP | in-turn observe fixes, product-turn hard layer | `37ddb68`, `962b427`, `edf8f9c`, `83bf4a5`, `fbcf650` | same dirs |
| M2-01 Execution Adapter | supervised execution adapter (default legacy) | `f704351` merge block, `624c924` | `artifacts/vln_m2/m2_01/`, `m2_merge_report.md` |
| M2-02 Feedback + Recovery + Gate | feedback bridge, RecoverySupervisor, GATE semantics fixes | same merge (`f704351`) | `artifacts/vln_m2/{m2_02,m2_02_final_gate}/` |
| M2-03 Mission Planning + Gates | MissionPlanner/SkillSelector pure library + RC + merge audits | `c0a556a` merge, `a7662fc`…`86603b1` | `artifacts/vln_m2/{m2_03,m2_03_final_gate,m2_03_gate_rc,m2_03_merge_audit}/`, `m2_03_merge_report.md` |

All 13 supplied historical commit clues verified as ancestors of `main`
(VERIFIED_MERGED). "Active VLN Follow-up Validation" is covered by the M1-01B
and M2 live-sim evidence above.

## Verified unmerged work

- **M1-02A Episode Recording** — `task/vln-m1-02a-episode-recording` @
  `52ff853` (1 commit ahead of main). The episode recorder source is NOT in
  main (verified: `git ls-tree main` finds no episode_recorder.py). Status:
  **VERIFIED_UNMERGED** — awaiting merge decision.
- All other VLN task branches are fully merged into main (0 ahead).

## Known technical debts / open issues (carried forward honestly)

1. Real `move_to` arrival success unverified in live evidence (six calls, zero
   arrivals; dead-corner situation documented).
2. Semantic goal confirmation unverified (the served ActiveVLN policy is not a
   VQA model).
3. Task-level authorization design is DESIGN-ONLY (no cross-turn autonomous
   motion enabled anywhere).
4. LCM environmental test failures (`dimos/core/` suite) — sandbox lacks UDP
   multicast; listed separately in every round.
5. Dead-corner at robot positions ~(−10.6, −15.4) in office_555 for A* local
   planner (environmental, documented in M2-03 evidence).

## Known collaboration gaps (this bootstrap's findings — need user decisions)

1. **GitHub Issues DISABLED on this fork** (`has_issues: false`). The
   Issue-based workflow cannot run until the user enables Issues in repo
   settings. Authorization requested; scripts degrade gracefully meanwhile.
2. **GitHub Actions: zero workflows on the fork** (upstream's `dimos/.github/`
   workflows are not active on this fork). A minimal `agent-check.yml` is
   proposed in this task — needs user approval to run.
3. **No upstream remote configured** — intentional per constraints; sync only
   on explicit authorization.

## Live-task status

GitHub Issue tracking is pending (disabled); until enabled, in-flight task
status lives in the task branches + this file's snapshot. The running sim
stack (office_555) and the last verified robot rest state are recorded in the
M2-03 evidence — the stack is not touched by this infrastructure task.
