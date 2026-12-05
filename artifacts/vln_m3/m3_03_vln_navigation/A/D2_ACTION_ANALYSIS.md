# M3-03 A — D2 navigation action analysis

Source: `artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2c/demo2/run/run_record.json`
(D2 code `2043f11`). No D1/D2 rerun.

## Summary

- 6 real ActiveVLN requests/responses, 7 loop iterations (the 7th is the
  timeout entry, not an inference).
- 11 executed actions: **5 COMPLETED**, **6 BLOCKED**, 0 TIMEOUT.
- Model returned 18 action requests; after each BLOCKED action the remaining
  actions of that model turn were skipped (7 skipped actions). The original
  raw responses are retained; no prompt change was made.
- Forward 25 cm actions: all 5 COMPLETED with ~0.221 m measured progress.
- All six BLOCKED actions are turns; they stopped after partial yaw at
  10–13°, and arc turns carried 0.05–0.16 m attached translation.

## Per-action table

| Model turn | Action (raw order) | Executed result | Δyaw | Forward | Arc translation | Wall time | Outcome |
|---:|---|---|---:|---:|---:|---:|---|
| 1 | left 15° | COMPLETED | +13.03° | 0.1635 m | 0.1647 m | 7.84 s | arc_turn_done |
| 1 | left 45° | BLOCKED | +10.54° | 0.0997 m | 0.1155 m | 12.33 s | stuck |
| 1 | left 30° | skipped after block | — | — | — | — | not executed |
| 2 | left 45° | BLOCKED | +9.84° | 0.0403 m | 0.0538 m | 17.04 s | stuck |
| 2 | left 15° | skipped | — | — | — | — | not executed |
| 2 | forward 25 cm | skipped | — | — | — | — | not executed |
| 3 | forward 25 cm | COMPLETED | -0.35° | 0.2216 m | — | 8.72 s | done |
| 3 | left 15° | BLOCKED | +10.19° | 0.0380 m | 0.0597 m | 18.24 s | stuck |
| 3 | forward 25 cm | skipped | — | — | — | — | not executed |
| 4 | forward 25 cm | COMPLETED | -0.11° | 0.2233 m | — | 8.32 s | done |
| 4 | right 15° | BLOCKED | -11.96° | 0.1168 m | 0.1249 m | 17.53 s | stuck |
| 4 | forward 25 cm | skipped | — | — | — | — | not executed |
| 5 | left 15° | BLOCKED | +12.06° | 0.0615 m | 0.0842 m | 13.43 s | stuck |
| 5 | forward 25 cm | skipped | — | — | — | — | not executed |
| 5 | left 15° | skipped | — | — | — | — | not executed |
| 6 | forward 25 cm | COMPLETED | +0.48° | 0.2214 m | — | 10.61 s | done |
| 6 | right 15° | COMPLETED | -13.07° | 0.0445 m | 0.0526 m | 8.12 s | arc_turn_done |
| 6 | right 15° | BLOCKED | -11.92° | 0.0428 m | 0.0478 m | 12.59 s | stuck |

Raw model responses are in `D2_ACTION_ANALYSIS.json` and the run record.
Policy input `velocity_commands` equalled the backend target in the Native
Backend telemetry for inspected nonzero steps; this was not an ACK-only
claim.

## Trajectory / target

- Start: x=-0.0207, y=-0.0112, yaw=0.459°.
- End: x=0.9241, y=0.7346, yaw=16.363°.
- Blue target truth (evaluation only): (3.8, 0.0); final horizontal distance
  **2.968 m**; target not reached.
- D2 wall time was ~141 s, exceeding the configured 120 s because the old
  loop checked the deadline only at turn boundaries; the 120 s task deadline
  is not claimed as met.

## Failure-factor classification

| Factor | Assessment |
|---|---|
| A. Model output unreasonable | **NOT PRIMARY**. Actions were valid ActiveVLN actions and forward requests were appropriate; repeated turn requests followed incomplete turns. |
| B. Action not completed | **DOMINANT**. 6/6 turn actions blocked at partial yaw; 5/5 forward actions completed. |
| C. Action semantics mismatch | **CONTRIBUTING**. Arc turns attached translation and did not provide in-place semantics; model's next image was after the arc. |
| D. Execution time | **CONTRIBUTING**. Long turn attempts consumed the 120 s task slice; the old deadline was not propagated into observation/inference/action/arc settle. |
| E. Vision/scene recognition | **NO EVIDENCE** of target-recognition failure; target was visible and model responses were coherent; no oracle was fed to the model. |

The next M3-03 iteration should improve turn completion/reliability and
deadline propagation, then run the frozen simple target and original blue
marker tasks.
