# M3-03 — ActiveVLN navigation and DimOS integration

- Branch/PR: `task/m3-02de-isaac-activevln-closed-loop` / PR #32
- Accepted diagnostic head: `6966856`
- D2 actual code: `2043f11`
- Status: implementation + frozen live trials pending; no new REWORK PR.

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

## Tests

- ActiveVLN/executor/loop/arc: 28 targeted tests (plus core regressions)
- Isaac Go2 suite
- Navigation/runtime suite
- Ruff

No real robot, V2, training, PPO modification, C-03/P1 rerun, or merge.
