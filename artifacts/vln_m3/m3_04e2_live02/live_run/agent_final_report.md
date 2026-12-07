## Outcome: FAILURE — blocked-budget termination

**What was executed (task `m3-04e2-live02-1c0c4c5354`, single episode, one start)**

| Turn | Decision (raw policy output) | Execution | Pose result |
|---|---|---|---|
| 1 | fwd 25cm, right 15°, fwd 75cm | COMPLETED (3 prims) | x 2.904→1.911, yaw −169.54° |
| 2 | fwd 75cm, left 15°, fwd 75cm | COMPLETED (3 prims) | x→0.426, y 2.015, yaw −169.54° |
| 3 | fwd 75cm, fwd 25cm, right 15° | **BLOCKED** (0 prims) | no change |
| 4 | fwd 75cm, fwd 25cm, left 15° | **BLOCKED** (0 prims) | no change |
| 5 | fwd 75cm, fwd 25cm, left 15° | **BLOCKED** (0 prims) | no change |

The recurring block was a **supervisor/map precheck rejection** (`occupied_footprint`) on the first forward primitive, at the identical pose, three times. It is explicitly a precheck rejection, not a detected physical collision.

**Recoveries:** 2 of 2 used (both prefix-safe, semantic only, no coordinates/speeds/motion commands accepted). Recovery 1 target: pass the doorway and dining area keeping the bathroom/dining table on the right. Recovery 2 target: stop attempting the blocked straight-ahead alignment and find open floor off to the left. Neither changed policy behaviour — the model re-emitted the same straight-ahead command each turn. One additional recovery call was rejected for length and correctly did **not** count against budget.

**Reported flags**

| Flag | Value |
|---|---|
| agent_task_success | **false** |
| vln_navigation_success | **false** |
| reference_goal_reached | **false** |
| model_stop_emitted | **false** (policy never emitted STOP; termination was supervisor `blocked_budget`) |
| reference_execution_success | **false** |
| physical_motion_success | **false** (always false in this reference domain) |
| collision_free | **false** per supervisor (`blocked_streak` 3, `blocked_budget`) — note this reflects blocked prechecks, not a physical impact; `physical_collision` = `NOT_OBSERVED` |
| recovery_success | **false** (0 of 2 recovered) |

**Budgets consumed:** ActiveVLN 5/12, primitives 6/45, recoveries 2/2, episode wall-clock ≈ 35 s of 900 s. Final supervisor state `FAILED`, `termination_reason` = `BLOCKED_BUDGET`, stop recorded (`reference_stop_recorded`). Measured rest is NOT_APPLICABLE; no physical rest is claimed, and no success of any kind is claimed — the independent geometric verifier was never engaged because no STOP was emitted.

**Diagnosis:** `yaw −169.54°` means the agent was facing essentially the reverse of the instruction's "forward," so the doorway passage never opened; the model kept commanding straights into occupied map cells. A usable run would have required the policy to rotate out of that heading, which neither recovery subgoal induced — likely because it cannot see the map frame and I cannot supply coordinates or turn magnitudes.
