# PROJECT_STATE.md — verified engineering state (fork: CornerOfSkyline/dimos)

- **State updated**: 2026-11-30 (VLN-STATE-REVIEW, Issue #4; git-verified at the documentation baseline)
- **Repository**: https://github.com/CornerOfSkyline/dimos (fork of
  https://github.com/dimensionalOS/dimos; upstream NOT configured as a remote —
  syncing requires explicit user authorization)
- **Default branch**: `main`. **Working branch for the current task**:
  `task/vln-state-review`
- **Current baseline commit on main**: `f662ece6c344fc91a9ca0ae1d65947180af07d15`
  (collaboration V1.0 freeze merge; local == origin/main, byte-verified)

## Collaboration V1.0 (frozen)

- **Issues**: ENABLED. **CI**: `agent-check` active (126 collaboration tests,
  strict report validator, PR-scoped strict + historical bound report checks,
  templates, docs).
- **PR #1** (COLLAB-00 bootstrap, incl. REVIEW-04) merged at `4f2a18a`.
- **PR #3** (VLN-COLLAB-SMOKE-01 + authorized revision) merged at `f662ece`;
  **Issue #2** closed as `status:merged`.
- **Gate mode: Scheme A (manual)** — standing operator policy. ChatGPT technical
  review arrives as a PR/Issue comment bound to an exact Head SHA; the operator
  explicitly authorizes any revision and any merge. The **automated independent
  identity gate is BLOCKED by design** (the shared account is the PR author; an
  independent reviewer identity would have to be configured via the protected
  `VLN_TRUSTED_REVIEWERS` environment variable).
- **Limitations**: no self-approval, no automated merge, no fake reviewer
  identity; collaboration infrastructure is frozen — reopen only for a
  demonstrated blocker, reported separately.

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

Full capability matrix, runtime wiring map and classification (VERIFIED_MERGED /
IMPLEMENTED_NOT_WIRED / DESIGN_ONLY / VERIFIED_UNMERGED / UNVERIFIED / NOT_RUN):
see **`docs/engineering/VLN_STATE_REVIEW.md`** (Issue #4).

## Verified unmerged work

- **M1-02A Episode Recording** — `task/vln-m1-02a-episode-recording` @
  `52ff853b51a7842827be4a54684e9286d9f36cf5`; **1 commit ahead / 47 behind**
  main (merge base `6748b3113180c25a4f963e5a929f5a1bee0b9bc5`); 16 changed
  paths; the recorder source is NOT in main (`git ls-tree` count 0). Status:
  **VERIFIED_UNMERGED** — awaits a separate M1-02A review (hook conflicts with
  M1-01B/M2 skill-loop changes are HIGH-risk; no merge/cherry-pick authorized).
- All other VLN task branches are fully merged into main (0 ahead).

## Known technical debts / open issues (carried forward honestly)

1. Real `move_to` arrival success unverified in live evidence (six calls, zero
   arrivals; displacement retracted from 5.7 m to 23.60 m per GATE-RC; dead-corner
   situation documented).
2. Semantic goal confirmation unverified (the served ActiveVLN policy is not a
   VQA model).
3. Task-level authorization design is DESIGN-ONLY (no cross-turn autonomous
   motion enabled anywhere).
4. LCM environmental test failures (`dimos/core/` suite) — sandbox lacks UDP
   multicast; listed separately in every round.
5. Dead-corner at robot positions ~(−10.6, −15.4) in office_555 for A* local
   planner (environmental, documented in M2-03 evidence).
6. MissionPlanner/SkillSelector are not wired into the live agent path
   (demo-only integration).
7. Current-baseline test evidence: focused VLN unit tests 109 passed; collaboration
   suite 126 passed (see `docs/engineering/VLN_STATE_REVIEW.md` §7). Live sim,
   LCM suite and Windows remain NOT_RUN for this read-only review.

## Live-task status

In-flight task state lives in GitHub Issues (enabled) with `status:*` labels;
this file is the verified snapshot. Collaboration V1.0 is frozen; the running
sim stack (office_555) was not touched by this review; the last observed robot
rest state is historical (no new observation in this revision).
