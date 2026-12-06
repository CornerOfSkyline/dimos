# M3-04A — VLN execution adaptation for legged motion capability

- Branch: `task/m3-04a-vln-motion-adaptation`
- Base: `7b4cdf674aef11279ef57ea15581e4357e3b1007`
- VLN frozen baseline: `708129a291225195f2596483a278020e79ef0580`
- Original stacked PR: #32 (not merged, not rewritten)
- M3-04A draft PR: #33 (stacked on PR #32 head; not merged)
- Status: **OFFLINE CORE IMPLEMENTED / LIVE B BLOCKED BY ISAAC GPU/CAMERA STARTUP / D/E NOT RUN**
- No ActiveVLN model call, no real robot, no PPO training, no default
  real-robot path change, no V2/RLinf integration, no merge.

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

## D/E/F and live budget

- D independent motion trials: **NOT_RUN**; needs operator approval. Frozen
  D1–D5 blocks and one trial per block/executor are documented in the task.
- E continuous ActiveVLN navigation: **NOT_RUN**; needs a separate operator
  budget of one orange-box task, ≤12 real model calls, 0.75 m unchanged.
- F controller decision: **PENDING**; no PPO replacement and no training.
  Current PPO is used only behind the conservative capability profile.

Proposed budgets (not consumed):
- B FLASH reference: 2 tasks × 1 trial × ≤12 calls = ≤24 model calls.
- D fixed motion: ≤10 actual simulator trials; each time/path bound frozen
  before execution.
- E continuous ActiveVLN: 1 task × ≤12 calls, 0.75 m success distance.

## Tests

Offline only, no GPU/model:

- `dimos/navigation/experimental/active_vln/test_flash_motion.py`:
  **32 passed** (SE(2) conversion, empty/STOP/after-STOP, ±π wrap, forward
  merging, pure-turn semantics, translation/rotation sweep, obstacle/unknown/
  out-of-bounds rejection, reference capture identity, mode isolation,
  tracker caps/combined/deadline/stop, physical tracker zero on stop).
- Full ActiveVLN suite: **234 passed**.
- PR #33 CI `agent-check`: **success** (run 47610486707).
- Ruff: clean.

## Evidence

- `artifacts/vln_m3/m3_04a_motion_adaptation/reference/` (read-only source
  extracts and hashes; not vendored into the package)
- `dimos/dimos/navigation/experimental/active_vln/flash_motion.py`
- `dimos/dimos/navigation/experimental/active_vln/test_flash_motion.py`

No actual FLASH images, no model calls, no D/E evidence yet.
