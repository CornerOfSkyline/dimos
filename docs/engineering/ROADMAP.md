# ROADMAP.md — Dimos-VLN engineering roadmap (recovered + proposed)

Recovered from the verified evidence tree (`artifacts/vln_m0..m2`, merge
reports). Future items are marked PROPOSED/TBD and belong to ChatGPT/the user
to confirm — this file records, it does not decide.

## Verified, merged (facts)

| Stage | Content | State |
|---|---|---|
| M0 | VLN closed-loop in MuJoCo (ActiveVLN + StreamVLN); PD controller calibration; MCP background-skill timeout fix | MERGED (`95ebead`) |
| M0-GATE | read-only review material + acceptance | MERGED (`0244d73`) |
| M1-01 | task lifecycle: VlnTaskRuntime, states/reasons, stop skill semantics, status query | MERGED |
| M1-01B (+GATE/OBSERVE/STOP-RACE/FINAL-GATE) | agent message classification, provenance & freshness gating, product-turn motion guard, arming ledger, cancellation epoch | MERGED |
| M2-01 | Execution Adapter (supervised mode, default legacy), safety pre-check semantics | MERGED |
| M2-02 (+GATE) | execution feedback bridge (VlnExecutionFeedback), RecoverySupervisor R1–R6, semantics fixes | MERGED |
| M2-03 (+GATE/RC) | MissionPlanner / SkillSelector pure library, identity-bound adjudication | MERGED (`c0a556a`) |
| COLLAB-00 | engineering collaboration infrastructure (this task) | IN PROGRESS → REVIEW_READY |

## Verified, unmerged (awaiting decision)

| Item | Branch | Note |
|---|---|---|
| M1-02A episode recording | `task/vln-m1-02a-episode-recording` @ `52ff853` | opt-in recorder, off by default; needs Gate Review + user merge authorization |

## Proposed / TBD (no evidence yet — not committed as plans)

| Item | Content | Status |
|---|---|---|
| M2-03 follow-up: task-level authorization | implement the designed whitelist + count/time/target budgets on top of the accepted design (`docs` in `artifacts/vln_m2/m2_03/authorization_review.md`) | PROPOSED — requires user authorization |
| M2-03 follow-up: real-arrival validation | a live `move_to` arrival positive sample (open-area goal), and semantic confirmation via a VQA-capable model (cockpit LLM) | PROPOSED |
| M2-04 (candidate scope, from LIVE-DEMO-20261201) | semantic arrival-verification loop: policy POLICY_STOP → observe + VLM check "is the named object in view / are we at it?" → re-issue or report failure. Baseline failure samples recorded (both MuJoCo runs + the Habitat control run, PROJECT_STATE issue #2); the loop is domain-independent per the control experiment | PROPOSED — evidence exists, scope awaits ChatGPT |
| M2-04 (candidate scope) | agent/skill interaction hardening from the live sessions: (a) make `TOOL_RESULT_STALE_AFTER_S` configurable (CLI/env) and re-derive `test_agent_gate_timing.py` bounds from config (issue #8); (b) structural ack-turn suppression instead of prompt-only (issue #9); (c) background-skill terminal state via tool-stream instead of the agent's synchronous RPC wait (kills the ReadTimeout noise line) | PROPOSED |
| M2-04 (candidate scope) | medium-aware agent prompts as blueprint-chain defaults instead of per-launch-script patches (DEC-010) | PROPOSED |
| HABITAT-BENCH track (new, from LIVE-DEMO-20261201) | promote the one-off habitat cockpit bench (`habitat_vln_test/`) toward first-class support: official habitat+VLN blueprint (Odometry→PoseStamped bridge included), ObserveSkill wired, click-z grounding fix pushed upstream (front-end z sampling or planner snap tolerance), HABITAT embodiment strafe pricing revisit (strafe=1.5 slides sideways for meters; 2.6 tested locally), HM3D semantic annotations for ground-truth goal checking | PROPOSED — confirmed as the correct VLN policy bench by the domain-gap control experiment |
| LCM environmental failures | enable UDP multicast in sandbox or mark permanent-skip policy | TBD |
| Upstream sync strategy | fork is behind/ahead of `dimensionalOS/dimos` by design; sync requires user decision | TBD |

## Standing constraints (apply to every future milestone)

- No new capability silently changes default behavior (opt-in configs only).
- M1 authorization semantics are immutable without explicit architecture review.
- Real Go2 hardware remains out of scope; sim stack is never restarted by tasks.
- Every merge requires independent Gate Review + explicit user authorization.
