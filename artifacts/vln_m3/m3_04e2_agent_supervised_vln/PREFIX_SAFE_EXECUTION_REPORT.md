# M3-04E2 — Prefix-safe Action Chunk Execution Report

- Module: `dimos/navigation/experimental/active_vln/prefix_safe_execution.py`
- Mode: explicit opt-in `FLASH_REFERENCE`; **not** the default executor
- Fixture: the real M3-04E `chunk_02` (forward 25 cm, turn left 15°,
  forward 25 cm) on the real 0.02 m kujiale_0047 occupancy map
- Result: forward 25 **COMPLETED**; turn left 15° **BLOCKED**; following
  forward 25 **NOT_EXECUTED**; `physical_success=false`

## 1. What changed

The new `PrefixSafeReferenceExecutor` is independent of the existing
`FlashReferenceChunkExecutor`.  It does not modify the default executor,
the collision margin, the footprint, the planner, or any existing gate.

For each **complete primitive**:

1. check cancellation/deadline;
2. re-check the current map revision and observation identity;
3. compile exactly one primitive at the current pose;
4. call the existing `FlashReferenceExecutor` for that primitive: full
   swept-footprint check, set the reference pose, require a new capture;
5. on success, record the executed primitive, capture ID and end pose;
6. on the first blocked primitive, stop; do **not** execute the blocked
   primitive or any later primitive; capture a new stopped observation;
   return structured feedback.

A blocked turn is never partially executed.  The following primitive is
recorded in `skipped_actions`, not silently dropped.

## 2. Result contract

`PrefixSafeResult` / `ExecutionFeedback` carry:

- `requested_actions` (full raw list);
- `executed_actions` (complete primitives + end pose + capture);
- `blocked_action` (index, action, reason, pose);
- `skipped_actions` (all later raw actions);
- `initial_pose`, `final_pose`;
- `observation_id`, `map_revision`, `action_chunk_id`, `run_id`;
- `next_capture_id`;
- `stop_request`, `stop_ack`, `measured_rest`;
- `physical_success=false`;
- `partial_completion`, `chunk_completed`.

This is the input to the Agent supervisor; the Agent never parses a
natural-language action log.

## 3. Fixture evidence

Source: `artifacts/vln_m3/m3_04e_task30_closed_loop/runs/run_01/actions/chunk_02.json`
and the real `collision_map_1.npz`.

| Primitive | Result |
|---|---|
| forward 25 cm | COMPLETED |
| turn left 15° | BLOCKED (`occupied_footprint`, real bedding mesh) |
| forward 25 cm | NOT_EXECUTED (`skipped_actions`) |

- Executed: 1/3
- Blocked: action index 1 (`turn left 15°`)
- Skipped: 1
- Final reference pose: `(1.661644, 2.111144, 175.4597°)`; the blocked turn
  did not change the yaw (no partial turn)
- `stop_request=true`, `stop_ack=null`, `measured_rest=false`
- `physical_success=false`
- `partial_completion=true`, `chunk_completed=false`

Generated evidence: `evidence/prefix_safe_fixture_result.json`.

## 4. Safety invariants

- Every primitive is independently checked at its current pose.
- The blocked primitive is not executed; no action after it is executed.
- A complete primitive is never shortened (75 cm is never silently replaced
  by 25 cm).
- A stale map/observation aborts with no motion.
- A capture that does not change after motion is rejected.
- The reference mode always reports `physical_success=false`; a reference
  pose is not physical Go2 motion.
- A stop request is not measured rest; the supervisor carries both fields
  separately.
- Raw actions, executed prefix, blocked action and skipped suffix are all
  preserved.

## 5. Tests

`test_m3_04e2_agent_supervised.py` covers:

- the real M3-04E chunk fixture (forward completed / turn blocked /
  following forward skipped);
- no partial turn;
- stop action completion;
- stale map before motion;
- stale capture after motion;
- cancellation and deadline before motion;
- the feedback partition and the ACK/stop/partial non-equivalences;
- the Agent supervisor's first-block re-observe, same-block task-level
  escalation, repeated-failure stop, user STOP priority, timeout budget,
  independent goal verification and separate success flags;
- the skill/MCP surface and the opt-in blueprint;
- the offline closed-loop session with a blocked prefix, new observation,
  VLN replan and independent success.

18 new tests passed; existing ActiveVLN (114) and runtime/Isaac observation
(93) tests passed unchanged.

## 6. Non-goals

- No live model request, vLLM launch, Isaac GPU render or motion trial.
- No change to the default `FlashReferenceChunkExecutor` or default
  `active_vln` path.
- No collision threshold, footprint or safety-gate change.
- No claim that the prefix-safe mode is physically validated; the live
  integration plan defines that stage.