# M3-02DE-P2 — Isaac Go2 micro-action repair and valid VLN loop

- **Task**: M3-02DE-P2 (continues PR #32 / `task/m3-02de-isaac-activevln-closed-loop`)
- **P1 baseline**: `2c81b7e`; P1 evidence `aa624cf`
- **Status**: **MOTION_PRIMITIVES_PARTIAL**. C0–C3 passed; C4 (left 45°) was
  BLOCKED by the low-level Go2 PPO pure-yaw stall. C5–C7 were not run after
  stop-on-failure. ActiveVLN D was **NOT RUN** because the 45° primitive did
  not pass; the task precondition forbids model-driven navigation.

## 1. P1 root cause (read-only analysis)

The preserved P1 server evidence (`run/p1/server/`, 12,442 step records) shows:

| ID | Finding | Status |
|---|---|---|
| A1 | P1 used `max_w=0.6` > `protocol.MAX_ABS_VEL=0.5`; **zero** accepted yaw commands; actions 1/2/5 TIMEOUT | CONFIRMED |
| A2 | Legacy `_pd_drive` emitted `linear.x` and `angular.z` together; **zero** combined commands reached the server; only **5** vx-only commands were accepted; actions 3/4/6 BLOCKED | CONFIRMED |
| A3 | P1 window RTF **0.217** (8.02 sim s / 36.91 wall s); 50 Hz wall control vs ~10.9 Hz server and ~5.5 Hz observations; wall timeout/stuck windows too short in sim time | CONFIRMED contributing |
| A4 | When a legal vx=0.25 command was applied, measured vx ramped 0.081→0.251 m/s; height 0.227–0.244 m; no fault. PPO is functional; contact state not recorded | LIKELY functional / contact UNVERIFIED |

Full details: `artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/p2/root_cause/A_ROOT_CAUSE.md`
and `A_ROOT_CAUSE.json`. P1 was **not re-run**.

## 2. P2 implementation

### New opt-in executor

`dimos/navigation/experimental/active_vln/isaac_micro_motion.py`:
`IsaacSingleAxisExecutor`.

- FORWARD: pure `linear.x`; heading correction happens in bounded in-place
  turn phases, never a simultaneous linear+angular command.
- TURN_LEFT / TURN_RIGHT: pure `angular.z`; `linear.x=linear.y=0`.
  Turns larger than 15° are executed as bounded 15° angular segments with
  short zero-command settle pauses; every segment remains single-axis.
- STOP: zero twist.
- All commands are pre-validated against `MAX_ABS_VEL=0.5` and the
  single-axis contract. `max_v=0.25`, `max_w=0.25`; the protocol is never
  widened.
- Wall clock: bounded per-action safety deadline. Simulation clock (from the
  live connection status) drives progress/stuck decisions. Control update is
  10 Hz; one command per control tick.
- Each result carries attempts, command vectors, ACK history, phase changes,
  start/end poses, measured distance/angle, wall and sim durations.

The legacy `_pd_drive` and MuJoCo path are unchanged. The new executor is
selected only by the P2 runners.

### Loop/lifecycle

`isaac_activevln_loop.py` now also:

- terminates after a bounded consecutive `BLOCKED`/`TIMEOUT` streak
  (`failure_streak_limit=3` default);
- passes the runner's actual `run_id` into `VlnTaskRuntime`, the policy
  adapter and the connection (runtime handle identity is unified);
- keeps the P1 post-action capture watermark, server/session identity and
  `require_live_run=True` behavior.

No protocol, Native Backend, observation contract, model, PPO checkpoint or
C-03 gate was modified.

## 3. Predeclared live checks

### C — deterministic motion (no model calls)

Independent Isaac Go2 instance, same Go2 asset and pretrained policy:

| Case | Action | Pass criterion |
|---|---|---|
| C0 | STOP | zero command, rests |
| C1 | forward 25 cm | distance error ≤5 cm |
| C2 | left 15° | angle error ≤3° |
| C3 | right 15° | angle error ≤3° |
| C4 | left 45° | angle error ≤3° |
| C5 | right 45° | angle error ≤3° |
| C6 | forward 75 cm | distance error ≤5 cm |
| C7 | 25 cm → left 30° → 25 cm → STOP | all four actions COMPLETED, final rest |

Runner: `run_p2_motion_check.py` (no ActiveVLN, no model service call).
Proposed budget: **one controlled round, at most the 8 cases above**.

### D — valid ActiveVLN loop (only if C passes)

- Reuse P1 scene/instruction: `Walk forward toward the blue marker and stop.`
- Frozen initial pose: scene reset (x≈0, y≈0, yaw≈0); frozen blue marker
  world position `(3.8, 0.0, 1.1)`.
- Navigation success criterion (predeclared): final horizontal distance to
  the blue marker ≤ **0.75 m**, robot upright, no collision, reliable stop.
  A run that does not reach it is reported as
  `NAVIGATION_SUCCESS_NOT_ESTABLISHED`.
- Proposed budget: max **8** real model turns, max **3** sub-actions per turn,
  max **2** complete trials, total **≤16** model calls.
- Required minimum: at least 2 real turns, at least 1 model-generated motion
  action reaching **COMPLETED**, second-turn input captured after the action,
  actual command/pose evidence, reliable stop.

Runner: `run_p2_isaac_demo.py`; it uses `IsaacSingleAxisExecutor`,
`VlnTaskRuntime` and the existing `tele_cmd_vel`/`cmd_vel` path.

## 4. Reproducible commands

### Server (independent instance; existing cockpit/server untouched)

```bash
/home/zjf/miniforge3/envs/vln_isaac51/bin/python \
  /home/zjf/workspace/dimos_ws-isaac-cockpit/artifacts/vln_m3/m3_01c_02_dimos_isaac/tools/isaac_server.py \
  --checkpoint /home/zjf/.local/share/dimos/models/isaac_go2/isaac_velocity_flat_unitree_go2_rsl_rl/checkpoint.pt \
  --policy /home/zjf/.local/share/dimos/models/isaac_go2/isaac_velocity_flat_unitree_go2_rsl_rl/exported/policy.pt \
  --endpoint unix:///tmp/dimos_p2_isaac.sock \
  --out /home/zjf/workspace/dimos_ws-m3-02de/artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2/server \
  --allow-run p2-motion --headless --enable_cameras --device cuda:0
```

### C0–C7

```bash
cd /home/zjf/workspace/dimos_ws-m3-02de/dimos
PYTHONPATH=$PWD /home/zjf/workspace/dimos_ws/dimos/.venv/bin/python -m \
  dimos.navigation.experimental.active_vln.run_p2_motion_check \
  --endpoint unix:///tmp/dimos_p2_isaac.sock --run-id p2-motion \
  --out ../artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2/motion
```

### D (only after C passes; server must allow `p2-closed-loop`)

```bash
cd /home/zjf/workspace/dimos_ws-m3-02de/dimos
PYTHONPATH=$PWD /home/zjf/workspace/dimos_ws/dimos/.venv/bin/python -m \
  dimos.navigation.experimental.active_vln.run_p2_isaac_demo \
  --endpoint unix:///tmp/dimos_p2_isaac.sock --run-id p2-closed-loop \
  --instruction "Walk forward toward the blue marker and stop." \
  --identity ../artifacts/vln_m3/m3_02c_activevln_policy_integration/model_identity.json \
  --out ../artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2/demo1 \
  --max-turns 8
```

Use a separate server process for D (the external server accepts one
`--allow-run` value); stop the C server after its run, and keep the existing
ActiveVLN service (`127.0.0.1:8003`) and cockpit untouched.

## 5. Safety / scope

- No real robot; no V2; no training/RLinf; no auto-merge.
- No C-03 rerun; no model reload.
- No protocol cap widening, no watchdog/TTL/lease bypass, no new motion
  channel.
- P1 evidence is preserved; the P1 full `server/` and `front_frames/` remain
  local and are not modified by P2.

## 6. Actual C result (2026-12-05)

Run code head: `2f558df6762bfad2e06fc8c0fd105b9a0ca29ec7`
(`run/p2/motion_r5/run_record.json`).

| Case | Result | Measurement |
|---|---|---|
| C0 STOP | COMPLETED | zero command, rests |
| C1 forward 25 cm | **COMPLETED** | 0.2211 m, error 2.89 cm |
| C2 left 15° | **COMPLETED** | heading error 1.89° |
| C3 right 15° | **COMPLETED** | heading error -1.93° |
| C4 left 45° | **BLOCKED** | 15.41° reached; error 30.64°; 1.52 s no progress |
| C5 right 45° | NOT RUN | stop-on-failure |
| C6 forward 75 cm | NOT RUN | stop-on-failure |
| C7 sequence | NOT RUN | stop-on-failure |

C4 evidence: 165 client nonzero attempts; 167 unique native-applied yaw command IDs
(ACK acknowledged); the executor reached one 15° segment, completed its pause,
then the second segment produced no yaw progress. An earlier continuous 45°
attempt at max 0.5 rad/s reached 34.6° and also stalled. C2/C3 15° turns passed.
This confirms a stall under the tested configuration, not inherent PPO
incapability. A fresh-stance B diagnostic is pending; no protocol/PPO change
was made.

ActiveVLN D: **NOT RUN**; 0 model calls; existing ActiveVLN service untouched.
Navigation success: **NAVIGATION_SUCCESS_NOT_ESTABLISHED**.

## 6. Evidence locations

- `artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/p2/root_cause/`
- `artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2/motion/` (C)
- `artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2/demo1/` (D)
- `artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2/server/` (server record/video)
- `p2/logs/` — offline suites and Ruff
