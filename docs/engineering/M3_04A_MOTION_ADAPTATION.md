# M3-04A — VLN execution adaptation for legged motion capability

- Branch: `task/m3-04a-vln-motion-adaptation`
- Base: `7b4cdf674aef11279ef57ea15581e4357e3b1007`
- VLN frozen baseline: `708129a291225195f2596483a278020e79ef0580`
- Original stacked PR: #32 (not merged, not rewritten)
- M3-04A draft PR: #33 (stacked on PR #32 head; not merged)
- Status: **LIVE FLASH REFERENCE RUN — NEGATIVE NAVIGATION RESULT /
  D/E NOT RUN (BUDGETS UNSPENT)**
- Live B: 24 real ActiveVLN model calls across two reference-only tasks;
  no goal and no model STOP.  The reference executor applied every action;
  the failure is in the policy's action selection, not in motion execution.
- No real robot, no PPO training, no default real-robot path change, no
  V2/RLinf integration, no merge.

## A — reference source verification

Read-only inspection of the requested sources (remote commits recorded
2026-12-06; no source copied into this repository):

| Source | Commit | Relevant files | Finding |
|---|---|---|---|
| `CornerOfSkyline/RLinf_VLNVerse_ActiveVLN` | `652eaef0…` | `dog_flash_controller.py`, `dog_collision_map.py`, `aliengo_flash.py`, `flash_camera.py`, ActiveVLN configs | flash action 0/1/2/3, exact target pose, all-or-nothing sweep; height-clipped USD occupancy; fixed-FK camera body |
| `Sage-PhysicalAI/StreamVLN` | `e48f6ff7…` | `realworld/go2_vln_client.py`, `realworld/pid_controller.py` | incremental SE(2) goal and P controller; no STOP constraint; thread/lock details are not reused |
| `yang-zj1026/NaVILA-Bench` | `e9d2db12…` | `scripts/demo_planner.py`, `scripts/navila_eval.py` | path following/velocity command; expert path is evaluation-only and is not fed to ActiveVLN |
| `InternRobotics/InternNav` | `7a5c6240…` | `h1_vln_move_by_flash_controller.py`, `vln_move_by_flash_with_collision_controller.py`, `http_internvla_client.py` | target-point/depth collision variant; target-only check is insufficient; our own full sweep is used instead |

The local `m3_00_sources/vlnverse_emr-54bfb50…` checkout predates the dog
files, so the fork at `652eaef0…` was the source for those modules. The
Aliengo fixed-FK body and its 1.25 m default camera height are **not** used
for Go2; the DimOS scene keeps the existing Go2 footprint and camera contract.

Source/license notes are tracked in
`artifacts/vln_m3/m3_04a_motion_adaptation/reference/` locally; no third-party
source is vendored into the DimOS package.

## B — FLASH reference execution interface

Implemented in `dimos/navigation/experimental/active_vln/flash_motion.py`:

- `ReferenceMotionSurface` protocol: `get_pose`, `set_pose`,
  `render_capture`, `collision_map`.
- `FlashReferenceExecutor`: simulator/reference-only; composes the same
  frozen action space (forward 25/50/75 cm, turn 15/30/45°, STOP), checks the
  full swept footprint, sets the reference pose, and requires a **new
  non-empty capture ID** after every action. It does not publish `cmd_vel`,
  does not use Native Backend physical motion, and reports
  `physical_success: false`.
- `FlashReferenceChunkExecutor`: runs a raw action block, preserves raw
  actions, skips actions after STOP, renders after each action, and returns
  COMPLETED/PARTIAL/BLOCKED/SKIPPED per action. Reference `rest_observed` is
  always false; direct pose writes are never called physical rest.
- `ExecutionMode.FLASH_REFERENCE` is isolated by construction; the executor
  rejects `PHYSICAL_*` modes.

### Live attempt result (2026-12-06)

The reference surface code was started but no reference socket was created in
any attempt:

- GPU 0 (`CUDA_VISIBLE_DEVICES=0`): the new app stalls in scene setup with the
  pre-existing cockpit Isaac Server PID `3360794` left untouched. Logs:
  `artifacts/vln_m3/m3_04a_live/flash_server*.log`.
- GPU 1 (`CUDA_VISIBLE_DEVICES=1 --device cuda:0`): the app reaches scene
  creation but the camera/RTX initialization does not produce a socket; the
  ActiveVLN VLLM process on GPU 1 was not stopped. A first attempt with
  `--device cuda:1` failed with `cudaErrorInvalidDevice`; logs preserved in
  `flash_server_gpu1*.log`.
- The reference mode initially exposed an absent `demo_camera` entity; that
  was fixed, but the remaining GPU/camera startup block is environmental, not
  an action or collision result. No model request was made.

Therefore `KINEMATIC_REFERENCE_GOAL_REACHED`,
`KINEMATIC_REFERENCE_MODEL_STOP`, and
`KINEMATIC_REFERENCE_NAVIGATION_SUCCESS` are all **NOT_RUN**; no
`physical_success=true` claim exists. B/D/E live remain blocked until a clean
Isaac camera-capable GPU/window is available; the existing services must not
be stopped without operator action.

## C — action chunk compiler, capability profile, planner, tracker

Implemented in the same module:

1. **ActionChunkCompiler** maps the frozen actions into ideal SE(2) poses,
   local reference poses, observation nodes and final pose. It handles ±π
   wrap, empty blocks, consecutive motion, pure turns and STOP; raw actions
   are retained and actions after STOP are marked `SKIPPED` (never executed).
2. **CapabilityProfile** is conservative and loads from the M3-03C A1/A2
   summary: forward is supported by the observed ~0.75 tracking ratio, while
   pure yaw and combined motion are marked not reliable; lateral is unverified;
   STOP is supported only as a command/measurement gate.
3. **TrajectoryPlanner** merges consecutive same-heading forward blocks,
   preserves observation nodes, keeps pure turns translation-free, checks
   every path segment with `GridCollisionMap`, and refuses a blocked plan.
   The turn/forward curve hook is reserved but V0 preserves the exact action
   endpoints (a pure turn never gains translation).
4. **TrajectoryTracker** is a small feedback mapper to legal `vx`/`yaw_rate`
   commands; combined axis is opt-in, caps are 0.25 m/s and 0.25 rad/s,
   deadline/stop/complete statuses are explicit.
5. **PhysicalTrajectoryExecutor** takes a caller-supplied legal command
   publisher and pose/velocity getters; it does not bypass TTL/watchdog/
   lease/generation/Native Backend authority. It reports `rest_observed=False`
   and never claims a whole chunk complete from the plan alone.

`ExecutionResult`/`TrajectoryExecutionResult` records raw actions, reference
poses/path, actual poses, per-action status, final pose, stop/rest flags and
failure reason.

## Live FLASH reference runs (2026-12-06)

A reference-only Isaac instance ran on GPU0 (independent of the pre-existing
cockpit app and the ActiveVLN service, neither of which was stopped).  Code
head used for both runs: `06f981b48c19bc91ea4665aa46987c160884604a`.
The kinematic reference world executed every action against a occupancy map
rasterized from the actual USD stage; no physics/PPO controller was used and
`physical_success=false` in every record.

Model: `Arvil/Qwen2.5-VL-3B_rl_r2r_4000` revision
`160987313e3e869705f42400d1b8f28177044518`, weights manifest
`5d0a42ca…`, served as `activevln` at `http://localhost:8003/v1`.
The prompt contained only the task instruction and the first-person RGB
image (320×240); target coordinates and the collision map were never sent
to the model.

| Run | Instruction | Target (x, y) | Calls | Terminal | Final distance | Goal | STOP | Actions F/L/R/S | Blocked |
|---|---|---|---|---|---|---|---|---|---|
| `flash_orange_1` | "Walk to the orange box and stop." | (1.50, 0.45) | 12 | `TURN_BUDGET_EXHAUSTED` | 1.0892 m | no | no | 12/6/18/0 | 0 |
| `flash_blue_1` | "Walk to the blue marker and stop." | (3.80, 0.00) | 12 | `TURN_BUDGET_EXHAUSTED` | 4.1168 m | no | no | 12/9/15/0 | 0 |

- Orange: initial distance 1.566 m → final 1.0892 m (0.477 m closer);
  36 applied actions, 3.0 m path, final pose (0.670, −0.255, −135°).
  The first response was three left turns (105°); the box left the view.
- Blue: initial distance 3.80 m → final 4.1168 m (0.317 m farther);
  36 applied actions, 3.0 m path, final pose (−0.054, 1.447, 15°).
  The first response was 75° of left turns although the blue marker was
  only slightly left of the image centre; the marker left the view.
- All 72 actions were applied by the reference executor with zero
  collisions and zero blocked actions; no turn emitted `stop`.  Because
  execution was exact, the negative result isolates the failure to the
  frozen policy's action selection/visual grounding under the strict
  discrete action space, not to the low-level motion or collision layer.

Live-surface fixes required to obtain this data (all committed before the
runs):

- `64a6007` — reference mode omits the unused demo camera; the second RTX
  render product stalled scene construction on GPU1.
- `10fd13d` — rasterize `UsdGeom.Cube` and `UsdGeom.Plane` in addition to
  `UsdGeom.Mesh`; the room walls/boxes are Cube prims and the map had
  failed with `missing support/obstacle geometry`.  Both run maps:
  511×511 @ 0.02 m, origin (−5.1, −5.1), 1 mesh + 6 cubes + 1 plane,
  76 triangles, 3492 obstacle / 261121 support pixels, hash
  `71b52e63…`.
- `981def4`, `ef4793f` — render before pulling camera data and advance the
  camera update by its own period; earlier captures repeated the previous
  action's frame.  A no-model smoke verified 25→50 cm forward, 45° turn,
  and four distinct capture hashes.
- `06f981b` — the reference observation is an explicit fixture
  (`backend_kind="flash_reference"`); the M3-02B gate supports fixtures in
  the replay clock domain.  The run records state
  `observation_domain="replay_fixture"` and `reference_only=true`; no
  live-native observation claim is made.

## D/E/F and live budget

- D independent motion trials: **NOT_RUN**.  The ≤10-trial budget is
  approved but unspent; D needs a native-physics execution instance and a
  live primitive-vs-trajectory runner distinct from the pre-existing
  cockpit server, which was not built in this round.
- E continuous ActiveVLN navigation: **NOT_RUN**.  The ≤12-call budget is
  unspent; E was conditional on the D comparison.
- F controller decision: **PENDING**; no PPO replacement and no training.
  The live B result points at the policy's action selection, not at the
  low-level controller, so it does not justify a controller replacement.

Budget consumption:

| Group | Approved | Used |
|---|---|---|
| B FLASH reference | ≤24 model requests | **24** (12 + 12) |
| D fixed motion | ≤10 simulator trials | 0 |
| E continuous ActiveVLN | ≤12 model requests | 0 |
| Total | ≤36 model requests | **24** |

## Tests

- `dimos/navigation/experimental/active_vln/test_flash_motion.py`:
  **33 passed** at this head (adds the USD occupancy sweep contract to the
  32 offline cases).
- No-model reference smoke: occupancy map ready (511×511), forward
  25 cm → 50 cm, turn 45°, four distinct capture hashes; exit 0.
- Live runs: 24 SDK requests / 24 responses / 0 errors; 72 actions applied;
  0 blocked; per-turn input images and per-action images saved.
- Ruff: clean on the changed live modules and runner.
- Full ActiveVLN suite was not rerun in this live round; the previous
  `234 passed` result belongs to the earlier head.
- PR #33 CI: pending after the evidence push (run 47610486707 predates
  these live commits).

## Evidence

- `artifacts/vln_m3/m3_04a_live/run/flash_orange_1/` — `run_record.json`
  and `frames/` (48 images: 12 turn inputs + 36 action captures).
- `artifacts/vln_m3/m3_04a_live/run/flash_blue_1/` — same layout.
- `artifacts/vln_m3/m3_04a_live/flash_server_gpu0b/` and
  `flash_server_gpu0c/` — collision map (`collision_map_1.json/.npz/.png`),
  `reference_server.json`, `server_record.json`, `captures.jsonl`, and the
  raw front-camera captures for the two runs.
- `artifacts/vln_m3/m3_04a_live/flash_server_gpu0a/` — no-model smoke.
- Logs: `flash_server_gpu0a/b/c.log`, plus the preserved failed/stalled
  GPU1 attempts (`flash_server_gpu1*.log`) and `flash_server.log`.
- `artifacts/vln_m3/m3_04a_motion_adaptation/reference/` (read-only source
  extracts and hashes; not vendored into the package).
- Code: `dimos/dimos/navigation/experimental/active_vln/flash_motion.py`,
  `dimos/dimos/simulation/isaac_go2/reference_world.py`,
  `dimos/dimos/simulation/isaac_go2/usd_collision.py`,
  `artifacts/vln_m3/m3_04a_live/tools/flash_reference_runner.py`.
