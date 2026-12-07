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
   CONFIRMED BY LIVE EVIDENCE (2026-12-01, cockpit session, run
   `20261201-123925-c984`): instruction "walk to the right front chair and
   stop behind it" (中文指令由 agent 译英后传入). 15 policy turns, motion
   chain itself healthy (every action physically executed; two actions hit
   obstacles and aborted at the 30 s timeout: `move did not complete: turn
   right -30` @12:42:18, `move forward 25` @12:42:54). Measured: net rotation
   ~480° right (~1.3 full circles, only one 45° left), commanded forward
   total 350 cm, actual path 2.76 m, NET DISPLACEMENT ONLY 0.80 m (29%
   efficiency) — the robot circled in place. The policy self-issued `stop`
   at turn 15 (POLICY_STOP) at position (−1.32, 1.80) heading −0.39 rad,
   i.e. it believed it had arrived; whether it actually stood behind any
   chair is unverifiable BY DESIGN because nothing closes the loop. Root
   causes: (a) domain gap — the R2R-RL policy was trained on photorealistic
   Matterport scans, the MuJoCo office is low-texture synthetic rendering,
   and small-steps + continuous right-scanning is its lost-search behavior
   in unfamiliar visuals; (b) egocentric relative directions ("right front
   chair") are outside the R2R instruction distribution (route descriptions,
   not robot-relative bearings) — turns 1–2 immediately rotated +150°
   right, consistent with a literal take on "right front". SECOND RUN, SAME
   SESSION ("walk past the humman, stop at the desk", 24 turns, POLICY_STOP
   @12:51:07): motion LOOKED healthy — net displacement 2.39 m, serpentine
   left-turn corrections turns 11–23 — and was initially mis-assessed as
   "real navigation" from the motion shape alone. Ground truth via MuJoCo
   scene load (geom world coords): the robot ended at (0.40, 0.01), 0.32 m
   from the BLACK SwivlChair, 1.26 m from BigWhiteTable, and **6.16 m from
   the woodenDesk (the scene's only "desk")** — it stopped beside a chair
   in the open area, NOT at any desk. This second sample is the stronger
   evidence: even a plausible-looking trajectory with a POLICY_STOP proves
   nothing about semantic arrival, and motion-shape analysis (including
   the engineer's own first-pass read) can be fooled. Hypothesis (b) is
   hereby REVISED: both robot-relative ("right front chair") AND
   route-style ("walk past X, stop at the desk") phrasings produced wrong
   endpoints — no instruction phrasing is verified to reach the named
   object in this domain. Baseline failure samples for any future
   semantic verification loop (e.g. policy stop → observe + VLM arrival
   check → re-issue if not at goal). Durable evidence:
   `artifacts/vln_m2_02/live_demo_20261201/` (raw turn logs + summary
   JSON + scene ground-truth object coordinates).
   DOMAIN-GAP CONTROL EXPERIMENT (2026-12-01, same policy/vllm endpoint,
   same day): ran the identical ActiveVLN stack on Habitat + HM3D
   00861-GLAQ4DNUx5U (photorealistic — the R2R TRAINING domain) via a
   one-off habitat-vln blueprint (Odometry→PoseStamped bridge,
   NoOpNavigation spec provider, tele_cmd_vel→cmd_vel remap; not part of
   the dimos package — see artifacts for the wiring files). Instruction
   "walk to the chair and stop", 12 turns, POLICY_STOP. MOTION
   QUALITATIVELY AND DECISIVELY DIFFERENT: forward progress from turn 1
   (25/50/75 cm steps with 15° corrections), zero rotation-only scanning
   turns, zero stalls/timeouts, straight 6.57 m corridor transit — the
   MuJoCo motion pathology (circling, obstacle stalls, search behavior)
   is hereby CONFIRMED to be the domain gap, not a policy or stack
   defect. HOWEVER semantic arrival STILL failed: the endpoint render
   shows a long corridor with NO chair (the scene's basis glb carries no
   semantic annotations, so ground-truth object lookup was not possible;
   endpoint assessed by rendered view). Two-layer separation now
   established: (1) DOMAIN GAP drives the motion pathology — fixed by
   running on photorealistic scenes (Habitat is the correct bench for
   VLN policy work; MuJoCo office is a stress domain); (2) SEMANTIC
   CLOSURE is a policy-level defect INDEPENDENT of domain — POLICY_STOP
   is semantically untrustworthy in BOTH domains, so the observe+VLM
   arrival-verification loop (issue above) remains the needed fix in
   both. Durable evidence:
   `artifacts/vln_m2_02/habitat_vln_20261201/` (start/endpoint renders,
   12-turn action log, setup-reproducible summary JSON).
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
8. `TOOL_RESULT_STALE_AFTER_S` (dimos/agents/mcp/constants.py) is a hardcoded
   15 s constant with no configuration entry. With a slow remote brain
   (qwen3-vl:32b over LAN, 15–40 s turn cycles) every observe image queued
   behind its own reply turn exceeds the threshold and is dropped for the
   LLM (observed 2026-12-01: ages 38.1 s and 15.4 s, both dropped). The
   primary call-liveness gate is unaffected. WORKAROUND (uncommitted
   workspace patch, 2026-12-01): raised to 120.0 in the live stack.
   ENGINEERING FIX NEEDED: make the threshold configurable (CLI/env) and
   re-derive the regression tests from the configured value instead of the
   imported constant.
9. Observe ack-turn narration: observe is an instant-ack + async-artefact
   skill, so an ack-text reply turn precedes the image turn. The 32b brain
   narrates speculative observations on the ack turn (a second, genuine
   reply follows when the image lands), producing duplicate-looking double
   answers in the cockpit chat (observed 2026-12-01: ack turn
   "I see the current environment through the camera..." + image turn
   "office room with desks, red chairs..."). WORKAROUND (uncommitted
   launch-script prompt edit, 2026-12-01): run_go2_activevln.sh prompt now
   instructs the model to reply "Observing" only on ack turns.
   ENGINEERING FIX NEEDED: handle ack-text turns structurally — either mark
   ack tool results so the agent loop suppresses the ack-turn model call, or
   teach the ack-message template to be tool-call-only without narrating.
   Prompt-only suppression is model-dependent and does not scale to other
   brains.

## Live-task status

In-flight task state lives in GitHub Issues (enabled) with `status:*` labels;
this file is the verified snapshot. Collaboration V1.0 is frozen; the running
sim stack (office_555) was not touched by this review; the last observed robot
rest state is historical (no new observation in this revision).
