# M3-03-CONTINUE — ActiveVLN capability decoupling status

- Branch: `task/m3-02de-isaac-activevln-closed-loop`
- Base M3-03 head: `52ac8975e1c8e6d8f096ad46bf17233f2047e075`
- Worktree: `/home/zjf/workspace/dimos_ws-m3-02de`
- Live runs: **NONE** in this continuation. The operator budget required by
  the task has not been granted; no model call, Isaac motion run, PPO trial,
  reference trial, or Skill/MCP/cockpit live task was started.
- No real robot, no PPO training/modification, no V2, no RLinf, no merge and
  no history rewrite.

## C — saved M3-03 action-history consistency (COMPLETE)

Evidence:
`artifacts/vln_m3/m3_03_vln_navigation/C_HISTORY_CONSISTENCY.md` and
`.json`.

The raw assistant action list is committed to conversation history before
physical execution. When one action is `BLOCKED` or `TIMEOUT`, the loop
re-observes and skips the remaining actions from that same raw list; those
skipped actions stay in the model history.

| Trial | Turns | Requested | Attempted | Completed | BLOCKED | TIMEOUT | Skipped |
|---|---:|---:|---:|---:|---:|---:|---:|
| simple1 | 7 | 21 | 12 | 6 | 6 | 0 | 9 |
| simple2 | 3 | 9 | 3 | 0 | 3 | 0 | 6 |
| original1 | 9 | 27 | 15 | 6 | 8 | 1 | 12 |
| **Total** | **19** | **57** | **30** | **12** | **17** | **1** | **27** |

Adjacent repeated actions: 3 / 0 / 3 (simple1 / simple2 / original1). The
repetition episodes occur after partial/BLOCKED turns and appear in the next
raw responses. The default prompt/history was not modified. No
execution-feedback experiment was run.

## Concrete fixes implemented in this continuation

1. `IsaacSingleAxisExecutor` caps every RTF-recalculated internal deadline to
   `req.deadline_monotonic`; a low RTF can lengthen the executor budget but
   can never extend the external task deadline. A regression test checks
   that no nonzero command is published after the external deadline.
2. `IsaacArcTurnExecutor` completion now requires, after settle:
   - measured rest confirmed (`require_rest=True` by default);
   - final yaw error within `done_deg`;
   - final translation within `max_translation_m`.
   A timeout/no-rest/drift is `BLOCKED` (`rest_not_confirmed`,
   `final_yaw_not_confirmed`, `arc_translation_exceeded`), never `COMPLETED`.
3. `ActiveVlnPolicyAdapter` counts real SDK requests, responses and errors.
   `LoopResult.request_stats` is attached even on early returns; the CLI
   runner records `model_sdk_requests`, `model_sdk_responses`,
   `model_sdk_errors`, `policy_results_count` and `loop_iterations`
   separately. `len(policy_results)` is no longer used as the model-call
   count.
4. CLI runner records stop evidence separately: stop request sent, matching
   ACK rows, explicit `accepted/stop` ACK, `already_stopped`, observed-rest
   ACK, watchdog reason, and measured rest.
5. `IsaacActiveVlnSkill`:
   - admits through `VlnTaskRuntime` **before** arm; a second invocation is
     refused without a second arm;
   - uses the admitted handle's explicit run id for arm, policy and loop;
   - constructs the combined-axis arc executor only with explicit
     `allow_combined_axis=True`; refuses to arm if the connection/server did
     not negotiate `combined_axis`;
   - `stop_active_vln` returns a JSON payload distinguishing stop request,
     explicit ACK, watchdog stop and measured rest; it no longer returns
     "Stopped" before measured rest.
6. `IsaacGo2Connection` has an operator-configured `allow_run_ids` allow list
   (`RunIdAllowList`); default remains deny-all. The Skill cannot choose its
   own authority.

Tests run in this worktree:

- ActiveVLN suite: **202 passed**
- Isaac Go2 suite (`test_isaac_go2`, `test_native_backend`,
  `test_observation`): **186 passed**
- Ruff on changed files: clean
- All-blueprints generation test: updates the registry; it fails only until
  the generated `all_blueprints.py` is committed.

## A — ideal kinematic reference (NOT RUN; NOT IMPLEMENTED)

No new reference executor/protocol was added in this continuation. The task
requires a simulator-only reference path that is isolated from the physical
PPO/cmd_vel path, enforces scene geometry/collision legality, and re-renders
the real first-person camera after each action. That needs an operator-
approved Isaac session to implement and validate honestly; adding untested
tensor-write code without a live run would not establish the claimed
capability.

Required statuses if authorized:
`KINEMATIC_REFERENCE_GOAL_REACHED` /
`KINEMATIC_REFERENCE_MODEL_STOP` / `KINEMATIC_REFERENCE_NAVIGATION_SUCCESS`.
None may be described as Go2 physical success.

## B — native PPO tracking and controller selection (NOT RUN)

No native Isaac Lab PPO trial was run. The existing B1/B2/B3/B4/P2C history
is not repeated. The required fresh cases (pure forward, pure yaw,
forward+yaw, from stand, stop/restart, with policy inputs/joints/contact/
measured velocity) remain unexecuted. No controller replacement, training or
production selection was made.

## D — actual DimOS Skill/MCP/cockpit runtime (BLOCKED)

Offline Skill API/import/admission/stop tests pass, but the actual cockpit
launch still fails before a task can be submitted:

```text
TimeoutError: RPC call to 'IsaacGo2Connection/set_transport'
timed out after 120.0 seconds
```

The failure is in `ModuleCoordinator._connect_streams` during
`ModuleCoordinator.build`, after the worker modules are created and before
the cockpit is served.  The blueprint previously inherited the global
default `n_workers=2` while it has four process modules; it now requests
`n_workers=8`.  That mismatch is a plausible but unverified cause; no live
cockpit retry was performed in this continuation. The previously running cockpit at
`https://172.23.53.132:7780` (robot `zjf-4090`) was not modified. Therefore
there is **no live MCP/Agent task creation, status, live image, decision,
motion, user-stop or measured-stop evidence** for this continuation. The CLI
remains the diagnostic path; no diagnostic runner is treated as formal
authorization.

## Final decision matrix (current evidence)

| Question | Status |
|---|---|
| ActiveVLN model visual navigation ability | `NOT_ESTABLISHED` (M3-03 navigation failed; no new A run) |
| Go2 PPO low-speed velocity tracking | `PARTIAL / LOW-SPEED-YAW-STALL` (historical B1/B2; no new B run) |
| VLN discrete action ↔ actual motion semantics | `ACTION_COMPLETION_PARTIAL`, `IN_PLACE_TURN_NOT_VALIDATED`, `ARC_TURN_PASS` (historical) |
| Actual DimOS Agent/Skill runtime | `BLOCKED` (cockpit `set_transport` timeout; no live task) |

Collision status remains `COLLISION_FREE: UNVERIFIED`; there is no new
collision evidence.

## Priority change (2026-12-06)

The operator has reprioritized the work to independent Go2 controller
validation and selection.  The ActiveVLN results above are frozen; no further
navigation trial is being run.  The new task is documented in
`M3_03C_GO2_CONTROLLER_SELECTION.md`: full actor-observation/config audit,
official Unitree controller survey, and a frozen A/B/C fixed-command matrix.
That matrix has not been run and still requires operator authorization.  The
existing MuJoCo Go2 path was found to be a Go1 policy and is not a Go2
candidate.

## Operator authorization required before any live work

Proposed bounded budget (for approval; not yet consumed):

- A: 2 frozen tasks × 1 trial × ≤12 real model calls = **≤24** calls.
- B: one native diagnostic matrix (forward, yaw, forward+yaw, stand-start,
  stop/restart), no ActiveVLN calls; bounded simulation time.
- D: one Skill/MCP/cockpit live task, ≤12 real model calls, one Isaac
  instance and one motion task; can share the A run only if the operator
  explicitly says so.

No threshold changes, no deletion of failed trials, no merge.