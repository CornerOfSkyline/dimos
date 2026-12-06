# M3-03 — ActiveVLN navigation and DimOS integration

- Branch/PR: `task/m3-02de-isaac-activevln-closed-loop` / PR #32
- Accepted diagnostic head: `6966856`
- D2 actual code: `2043f11`
- Status: **MOTION_PRIMITIVES_PARTIAL / IN_PLACE_TURN_NOT_VALIDATED /
  ARC_TURN_PASS / CLOSED_LOOP_WITH_COMPLETED_ACTION_PASS /
  NAVIGATION_SUCCESS_NOT_ESTABLISHED**. The frozen 3 navigation trials
  (simple1/simple2/original1) did not reach their targets; 19/36 model calls
  used. Simple1 ended 0.8403 m from the orange box (threshold 0.75 m).

## A — D2 action analysis

`artifacts/vln_m3/m3_03_vln_navigation/A/D2_ACTION_ANALYSIS.md/json`.

- 6 real model calls, 7 loop iterations (the last is the timeout entry).
- 11 executed actions: 5 COMPLETED, 6 BLOCKED; 7 later actions in failed
  model turns were skipped.
- All 5 forward-25 actions COMPLETED at ~0.221 m.
- All 6 blocked actions were turns, stopping at 10–13°; arc turns carried
  0.05–0.16 m attached translation.
- Dominant factor: action not completed (B). Contributing: arc semantics (C)
  and the old task deadline boundary (D). No evidence of model-output or
  vision failure (A/E).

## B — reliability fixes implemented

- Combined-axis opt-in is now restricted to **vx + yaw_rate, vy=0**; default
  remains single-axis and per-axis caps/TTL/watchdog/lease/generation/arm-stop
  gates are unchanged.
- Hybrid D executor uses single-axis for 15° turns and opt-in segmented arcs
  for 30°/45°.
- Arc executor checks the predeclared translation bound before commands,
  during progress, and after a settle; records net translation and path
  length; never marks an arc as in-place.
- Task deadline is propagated into observation wait, post-inference check,
  and each action (including arc segment rest); no new nonzero command after
  the task deadline. Stop/settle time is separate.
- Loop iterations are distinguished from real model requests/responses.

## C — frozen navigation trials (operator authorized)

Simple target: existing orange box `box_a` at world (1.5, 0.45); instruction
`Walk forward toward the orange box and stop.` Initial pose is the scene reset
(≈0,0,yaw 0). Success distance: **≤0.75 m** horizontal to box center. Max
**2 trials**, **12 real model calls** each, **180 s** task budget.

Original baseline: blue marker at (3.8, 0.0), instruction
`Walk forward toward the blue marker and stop.`, same 0.75 m success
distance. Max **1 trial**, **12 calls**, **240 s**. Target truth is used for
evaluation only and is not passed to ActiveVLN.

Total live model-call budget: **≤36**. All failed trials are preserved.

## D — Agent/Skill integration

Reuse `IsaacGo2Connection`, `ObservationBinder`, `ActiveVlnPolicyAdapter`,
`IsaacActiveVlnLoop`, `VlnTaskRuntime`, `IsaacSingleAxisExecutor` and
`IsaacArcTurnExecutor`; no new agent framework or model service. The opt-in
DimOS Skill/blueprint and cockpit demo entry are added separately; CLI
remains the diagnostic path.

## Observed navigation results

- simple1: 7 calls, 12 actions, 6 completed; final 0.8403 m; goal not reached;
  rest confirmed.
- simple2: 3 calls, 3 actions, 0 completed; final 1.4243 m; goal not reached;
  rest confirmed.
- original1: 9 calls, 15 actions, 6 completed; final 3.1485 m; goal not
  reached; rest confirmed.
- No model STOP; target truth was used only for evaluation.
- Remaining blocker: turn completion/reliability under the current PPO and
  arc execution, not target recognition or forward-25 execution.

## DimOS Agent / Skill entry

`IsaacActiveVlnSkill` and `isaac_activevln_cockpit` blueprint are implemented
with `active_vln`, `stop_active_vln`, and `get_vln_task_status`; offline API
and import tests pass. No additional live model trials were used for the
Skill entry.

## Tests

- ActiveVLN/executor/loop/arc/skill: **197 passed**
- Isaac Go2: **186 passed**
- Navigation/runtime: **76 passed**
- Ruff

No real robot, V2, training, PPO modification, C-03/P1 rerun, or merge.

## M3-03-CONTINUE status

See `M3_03_CONTINUE.md`. C (saved action-history consistency) is complete;
the executor/loop/Skill stop/deadline/count fixes are implemented and tested.
A (ideal kinematic reference), B (fresh native PPO tracking) and D (actual
MCP/Skill/cockpit task) are not run: the operator budget was not granted and
the cockpit still fails at `IsaacGo2Connection/set_transport` timeout.
No live model or simulation run was started in the continuation.
