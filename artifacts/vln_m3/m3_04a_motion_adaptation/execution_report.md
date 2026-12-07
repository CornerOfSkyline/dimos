# M3-04A-LIVE — FLASH reference navigation execution report

- Task: M3-04A-LIVE (reference-only FLASH navigation + continuous-trajectory
  adaptation study)
- Status: **PARTIAL** — live FLASH reference runs completed with a negative
  navigation result; D/E not run; F pending
- Branch: `task/m3-04a-vln-motion-adaptation`
- Base: `7b4cdf674aef11279ef57ea15581e4357e3b1007`
- Code head used for the runs:
  `06f981b48c19bc91ea4665aa46987c160884604a`
- Evidence/head commit: `36a7c137b61395b48f12da64d117046880aa1bc5`
- PR: [#33](https://github.com/CornerOfSkyline/dimos/pull/33) (stacked on
  `task/m3-02de-isaac-activevln-closed-loop`; not merged)
- Merge authorization: **NOT AUTHORIZED**

## Environment

- Ubuntu 22.04.5, 2× RTX 4090.
- Reference-only Isaac instance on GPU0 (independent of the pre-existing
  cockpit app); ActiveVLN vLLM on GPU1. Both pre-existing services stayed
  running throughout (cockpit PID 3360794, vLLM PID 2476445).
- Model: `Arvil/Qwen2.5-VL-3B_rl_r2r_4000`, revision
  `160987313e3e869705f42400d1b8f28177044518`, manifest
  `5d0a42ca346c1e4601268e891a20b96b15769be07e8c56c8034d8fdb0ca3bb41`,
  served as `activevln` at `http://localhost:8003/v1`.
- Observation: live 320×240 front-camera RGB from the Isaac room scene,
  explicitly bound as a fixture (`backend_kind="flash_reference"`,
  `observation_domain="replay_fixture"`). No target coordinates or
  collision map were sent to the model.
- Execution: kinematic reference world; `physical_success=false` in every
  record. No real robot, no PPO training, no RLinf/V2, no default
  real-robot path change.

## Live runs

| | Orange box | Blue marker |
|---|---|---|
| Instruction | "Walk to the orange box and stop." | "Walk to the blue marker and stop." |
| Target (x, y) | (1.50, 0.45) | (3.80, 0.00) |
| Model calls | 12 | 12 |
| SDK errors | 0 | 0 |
| Terminal | `TURN_BUDGET_EXHAUSTED` | `TURN_BUDGET_EXHAUSTED` |
| Actions (F/L/R/STOP) | 12/6/18/0 | 12/9/15/0 |
| Blocked actions | 0 | 0 |
| Path length | 3.0 m | 3.0 m |
| Initial distance | 1.566 m | 3.800 m |
| Final distance | 1.0892 m | 4.1168 m |
| Goal (≤0.75 m) | no | no |
| Model STOP | no | no |
| Final pose | (0.670, −0.255, −135°) | (−0.054, 1.447, 15°) |

Both runs completed in 16 s wall time (task deadline 300 s, outer process
timeout 420 s). All 72 executed actions were applied exactly; the swept
collision map blocked none of them. The model's first responses were large
left-turn batches (105° for orange, 75° for blue), which took the target
out of the camera view. The blue marker was only slightly left of the
image centre, so the 75° turn was a clear overshoot. No turn emitted STOP.

Because execution was exact and collision-free, the negative navigation
result isolates the failure to the frozen policy's action selection and
visual grounding under the strict discrete action space, not to the
low-level motion or collision layer.

## Live-surface fixes required to obtain the data

All fixes were committed before the runs:

1. `64a6007` — reference mode omits the unused demo camera. The second RTX
   render product stalled scene construction on GPU1; the configuration
   without it reached the reference branch in ~24 s in the 16:56 run.
2. `10fd13d` — rasterize `UsdGeom.Cube` and `UsdGeom.Plane` in addition to
   `UsdGeom.Mesh`. The room walls/boxes are Cube prims; the earlier map
   failed with `missing support/obstacle geometry`. Both run maps:
   511×511 at 0.02 m, origin (−5.1, −5.1), 1 mesh + 6 cubes + 1 plane,
   76 triangles, 3492 obstacle / 261121 support pixels, hash
   `71b52e63…`.
3. `981def4`, `ef4793f` — render before pulling camera data and advance
   the camera by its own update period; earlier captures repeated the
   previous action's frame. A no-model smoke verified 25→50 cm forward,
   45° turn, and four distinct capture hashes.
4. `06f981b` — bind the runner as an explicit fixture. The M3-02B gate
   rejects fixture backends in the live clock domain; the documented
   replay-fixture path is used, and the run records say
   `observation_domain="replay_fixture"` and `reference_only=true`.

## Tests

- `flash_motion` offline suite: **33 passed** (pytest, exit 0).
- Ruff on all changed live files: **clean** (exit 0).
- No-model reference smoke: map ready, forward 25→50 cm, turn 45°,
  four distinct capture SHA-256 values, exit 0.
- Live runs: 24 SDK requests / 24 responses / 0 errors; 72 actions applied;
  0 blocked.
- Full ActiveVLN suite not rerun in this round (previous head: 234 passed).
- PR #33 CI: not yet run for this head; the previous success run
  (47610486707) predates the live commits.

## Budget

| Group | Approved | Used |
|---|---|---|
| B FLASH reference | ≤24 model requests | **24** |
| D fixed motion | ≤10 simulator trials | 0 |
| E continuous ActiveVLN | ≤12 model requests | 0 |
| Total | ≤36 model requests | **24** |

D and E were not run in this round: D needs a native-physics execution
instance and a live primitive-vs-trajectory runner distinct from the
pre-existing cockpit server; E is conditional on the D comparison. Their
budgets remain unspent.

## Evidence

- `artifacts/vln_m3/m3_04a_live/run/flash_orange_1/` and
  `flash_blue_1/` — `run_record.json` plus 48 frames each (12 turn inputs
  and 36 action captures).
- `artifacts/vln_m3/m3_04a_live/flash_server_gpu0a/` (no-model smoke),
  `flash_server_gpu0b/` (orange server), `flash_server_gpu0c/` (blue
  server) — collision maps, `reference_server.json`, `server_record.json`,
  `captures.jsonl`, JPEG captures.
- `flash_server_gpu0a/b/c.log`; failed/stalled GPU1 attempts preserved as
  `flash_server_gpu1*.log`.
- `artifacts/vln_m3/m3_04a_motion_adaptation/test_run.log`,
  `M3_04A_STATUS.json`, and
  `docs/engineering/M3_04A_MOTION_ADAPTATION.md`.

## Known issues / next steps

- Reference Isaac startup is intermittent on GPU1 (scene construction
  stalls); the successful runs used GPU0. The failed logs are preserved.
- The reference world is kinematic; no physics/tracking claim is made.
- The observation is a fixture in the replay clock domain, not a
  live-native binding.
- D/E remain available under their approved budgets; F (controller
  decision) stays pending. The live B result does not justify a
  controller replacement.
