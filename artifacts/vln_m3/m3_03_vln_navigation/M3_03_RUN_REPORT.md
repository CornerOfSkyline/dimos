# M3-03 execution report — ActiveVLN navigation and DimOS integration

- Navigation run code: `7f1e44e465d7bc734c9eae86192fa86705c9b24f`
- Branch/PR: `task/m3-02de-isaac-activevln-closed-loop` / #32
- Real model calls: **19 / 36** (3 trials)
- Real robot: no; training/PPO retraining: no; model reload: no

## Status

- **MOTION_PRIMITIVES_PARTIAL**
- **IN_PLACE_TURN_NOT_VALIDATED**
- **ARC_TURN_PASS**
- **CLOSED_LOOP_WITH_COMPLETED_ACTION_PASS**
- **NAVIGATION_GOAL_REACHED: NO**
- **MODEL_STOP_EMITTED: NO**
- **FINAL_REST_CONFIRMED: YES**
- **COLLISION_FREE: UNVERIFIED**
- **NAVIGATION_SUCCESS: NOT_ESTABLISHED**

## Frozen trials and results

### Simple target — orange box box_a (1.5, 0.45)

Instruction: `Walk forward toward the orange box and stop.`
Frozen success distance: **≤0.75 m** horizontal to box center.
Budget: max 2 trials, 12 calls each, 180 s each.

| Trial | Calls | Actions | Completed | Failed | Final distance | Goal | Stop |
|---|---:|---:|---:|---:|---:|---|---|
| simple1 | 7 | 12 | 6 | 6 | **0.8403 m** | NO | rest=true |
| simple2 | 3 | 3 | 0 | 3 | 1.4243 m | NO | rest=true |

Simple1 was a near miss (0.09 m beyond the frozen threshold), but it is
**not** recorded as goal reached. Simple2 ended early after three failed
turns. No model STOP in either trial.

### Original baseline — blue marker (3.8, 0.0)

Instruction: `Walk forward toward the blue marker and stop.`
Frozen success distance: **≤0.75 m**.
Budget: max 1 trial, 12 calls, 240 s.

| Trial | Calls | Actions | Completed | Failed | Final distance | Goal | Stop |
|---|---:|---:|---:|---:|---:|---|---|
| original1 | 9 | 15 | 6 | 9 | 3.1485 m | NO | rest=true |

The original task did not reach the target; no model STOP. It remains
separate from the simple-target result.

## Failure analysis

`A/D2_ACTION_ANALYSIS.md/json` and the trial records show:

- All forward-25 actions that executed completed at ~0.221 m in D2; in M3-03
  simple1 good forward actions also completed.
- Turn completion remains the dominant failure: BLOCKED turn actions reached
  only partial yaw; 45° arcs sometimes failed at segment rest or yaw progress.
- The model frequently emitted 45° turns and repeated turns; after a BLOCKED
  action the remaining actions of that model turn were skipped; the raw model
  history is preserved.
- Simple1 final 0.8403 m is close but outside 0.75; no threshold change.
- No evidence of target-recognition failure; no oracle was passed to the
  policy.

## B/C code changes applied

- Combined opt-in restricted to `vx + yaw_rate, vy=0`; default remains
  single-axis; per-axis caps and all authority/TTL/watchdog/lease gates
  unchanged.
- Task deadline propagated through observation wait, post-inference and
  action execution, with bounded settle; no nonzero command after deadline.
- Arc translation checked before command, during progress and after settle;
  net translation and path length recorded; arcs never reported as in-place.
- Hybrid action execution uses single-axis 15° turns and opt-in segmented
  arcs for larger turns.
- Model requests/responses, loop iterations, completed/failed actions are
  recorded separately.

## DimOS Agent / Skill entry

Implemented `IsaacActiveVlnSkill` and
`isaac_activevln_cockpit` blueprint:

- `active_vln`, `stop_active_vln`, `get_vln_task_status` skills.
- Real `IsaacGo2Connection`, ObservationBinder, ActiveVlnPolicyAdapter,
  IsaacActiveVlnLoop, VlnTaskRuntime, single-axis and arc executors.
- Front-camera/odom/model-observation streams and MCP/cockpit composition.
- CLI remains the diagnostic/reproducible entry.

The Skill entry passed offline API/import tests; it was not given additional
live model trials beyond the frozen 19 calls. This is an implementation
entry, not a claim of a live Agent demo.

## Evidence

`artifacts/vln_m3/m3_03_vln_navigation/simple1|simple2|original1/`:
run records (gz), selected turn RGB/JPEG, server records/steps (gz),
third-person video, launch logs; plus `A/` action analysis and this report.
The full 800+ frame sets remain local due size.

## Tests

- ActiveVLN/executor/loop/arc/skill: **197 passed**
- Isaac Go2: **186 passed**
- Navigation/runtime: **76 passed**
- Ruff

No merge authorization; default real robot path unchanged.
