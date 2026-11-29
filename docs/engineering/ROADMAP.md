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
| M2-04 | not defined by ChatGPT yet | TBD |
| LCM environmental failures | enable UDP multicast in sandbox or mark permanent-skip policy | TBD |
| Upstream sync strategy | fork is behind/ahead of `dimensionalOS/dimos` by design; sync requires user decision | TBD |

## Standing constraints (apply to every future milestone)

- No new capability silently changes default behavior (opt-in configs only).
- M1 authorization semantics are immutable without explicit architecture review.
- Real Go2 hardware remains out of scope; sim stack is never restarted by tasks.
- Every merge requires independent Gate Review + explicit user authorization.
