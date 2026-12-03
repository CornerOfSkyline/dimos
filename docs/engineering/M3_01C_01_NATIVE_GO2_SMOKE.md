# M3-01C-01 — Native Isaac Go2 smoke (Flat Play policy)

- **Task**: M3-01C-01-NATIVE-ISAAC-GO2-SMOKE (Issue #21)
- **Base**: `main` @ `3ef7de046cf973b99950942e85254af368943d9f`
- **Status**: native Isaac Sim smoke; **no Dimos Agent, no VLN model, no
  VLNVerse dataset, no training**; M3-01C-02 (Dimos–Isaac integration) not
  started.
- **Selected policy**: NVIDIA Isaac Lab 2.3.2 RSL-RL Flat Go2 checkpoint
  (M3-01A2 / PR #20), NVIDIA-published, not Unitree official.

## 1. Model and license preflight

The smoke script verifies the pinned SHA-256 values **before** loading:
checkpoint `47ccb204…f40c50439`, exported TorchScript policy
`2a41b2ca…a6cda`; it also refuses an environment other than isaacsim
5.1.0.0 / isaaclab 2.3.2. Checkpoint/asset use is governed by the
proprietary NVIDIA Isaac Sim Additional Software and Materials License
(archived in M3-01A2); no redistribution is assumed.

## 2. Native environment

- `UnitreeGo2FlatEnvCfg_PLAY` (native Isaac Lab 2.3.2), 1 env, seed 42,
  plane terrain, no height scanner, no terrain curriculum.
- External command control: `resampling_time_range = 1e9`, heading command
  disabled, `rel_standing_envs = rel_heading_envs = 0`; the command buffer is
  written by the smoke at every step.
- No implicit auto-recovery: `time_out` and `base_contact` terminations are
  disabled; reset pose/velocity randomization is zeroed.
- RGB camera: native `CameraCfg` (320×240, RGB, update 0.02 s) mounted on
  `{ENV_REGEX_NS}/Robot/base/front_camera`, offset (0.3, 0, 0.1) m.
- Policy: TorchScript `policy.pt`, 48-dim observation in the recorded order,
  12-dim joint-position action through the native ActionManager
  (`scale=0.25`, default offset), one policy step per 0.02 s (50 Hz).

## 3. Run protocol

Phases (100 policy steps each unless noted): standing (0,0,0), forward
+0.3 m/s, backward −0.2 m/s, lateral left +0.2 m/s, lateral right −0.2 m/s,
turn left +0.3 rad/s, turn right −0.3 rad/s, stop (0,0,0). Pose and base
velocity are recorded every step; RGB frames are captured at 10 fps; a demo
video is written.

## 4. Results (real run)

Launch: headless `isaaclab.python.headless.rendering`, Isaac Sim 5.1.0.0 /
Isaac Lab 2.3.2, GPU 0, 1 env, seed 42. The env was created and the policy
ran 800 steps = 16.03 s simulated in 36.2 s wall time. Exit code 0.

Resolved contract (recorded from the live env):

- observation terms/order: `base_lin_vel`(3), `base_ang_vel`(3),
  `projected_gravity`(3), `velocity_commands`(3), `joint_pos`(12),
  `joint_vel`(12), `actions`(12) → 48;
- resolved joint order: `FL_hip, FR_hip, RL_hip, RR_hip, FL_thigh, FR_thigh,
  RL_thigh, RR_thigh, FL_calf, FR_calf, RL_calf, RR_calf`;
- action: `JointPositionAction`, scale 0.25, default offset, 12 dims;
- control: `decimation=4 × sim.dt=0.005` → 0.02 s / 50 Hz.

Measured phases (100 steps = 2 s each; base-frame mean velocity):

| Phase | command (vx, vy, wz) | Δx (m) | Δy (m) | Δyaw (rad) | mean vx | mean vy | mean wz |
|---|---|---|---|---|---|---|---|
| stand | 0, 0, 0 | −0.003 | −0.026 | 0.011 | −0.001 | −0.014 | 0.005 |
| forward | 0.3, 0, 0 | **+0.490** | 0.043 | 0.038 | 0.246 | 0.017 | 0.013 |
| backward | −0.2, 0, 0 | **−0.125** | 0.008 | 0.039 | −0.064 | 0.008 | −0.001 |
| lateral left | 0, 0.2, 0 | 0.047 | **+0.071** | 0.038 | 0.024 | 0.035 | 0.001 |
| lateral right | 0, −0.2, 0 | 0.049 | **−0.336** | 0.117 | 0.013 | −0.169 | 0.038 |
| turn left | 0, 0, 0.3 | −0.024 | −0.018 | **+0.452** | −0.014 | −0.001 | 0.165 |
| turn right | 0, 0, −0.3 | −0.012 | 0.039 | **−0.122** | −0.004 | 0.015 | −0.283 |
| stop | 0, 0, 0 | −0.007 | −0.003 | −0.016 | −0.003 | 0.000 | 0.053 |

Stop behaviour (last phase, 2 s): max XY speed in the first 0.25 s
0.0124 m/s; max XY speed in the last 0.5 s 0.00179 m/s; settled below
0.02 m/s = **true**.

All axes move in the commanded direction. Tracking magnitudes differ by axis
and direction (e.g. backward/lateral-left/turn-right track less than their
commands); these are measured smoke values, **not** a benchmark or a tuning
result. The scene is an empty flat plane and the onboard front camera sees
mostly sky/ground with a command marker; the RGB stream is valid (320×240,
160 frames, 10 fps demo video).

Cleanup: the Kit app closed and the process exited (exit 0); precise process
checks after the run found no smoke/Isaac process and GPU 0 returned to its
pre-run baseline (1759→1760 MiB). `run_record.json` retains
`"cleanup": "pending"` because the pre-close record was persisted before
`simulation_app.close()` and Kit close terminated the process before the
post-close rewrite; the external cleanup check is
`cleanup_verification.json`.

## 5. Reproducible command

```
cd <worktree>
OMNI_KIT_ACCEPT_EULA=YES ACCEPT_EULA=Y CUDA_VISIBLE_DEVICES=0 \
/home/zjf/miniforge3/envs/vln_isaac51/bin/python \
  artifacts/vln_m3/m3_01c_01_native_go2_smoke/tools/native_go2_smoke.py \
  --checkpoint /home/zjf/.local/share/dimos/models/isaac_go2/isaac_velocity_flat_unitree_go2_rsl_rl/checkpoint.pt \
  --policy /home/zjf/.local/share/dimos/models/isaac_go2/isaac_velocity_flat_unitree_go2_rsl_rl/exported/policy.pt \
  --out artifacts/vln_m3/m3_01c_01_native_go2_smoke/run \
  --headless --enable_cameras --device cuda:0
```

## 6. Scope compliance

No Dimos Agent, no VLN model, no VLNVerse dataset, no training/fine-tuning,
no vln_benchmark model/runtime, no real robot, no V2, no RLinf, no default
path changes, PR #11/#12 untouched, no branch deletion, no merge. M3-01C-02
requires separate acceptance/authorization.

## 7. Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| D1 | pinned model/license preflight | PASS | `preflight.json`; run log preflight |
| D2 | headless Isaac launch, native Flat Play env, no benchmark dependency | PASS | run log; `run_record.json` |
| D3 | policy at 50 Hz; obs/action order recorded; auto commands/recovery disabled | PASS | `run_record.json` contract |
| D4 | stand/forward/back/lateral/turn/stop measured | PASS | phase table above; `run_record.json` |
| D5 | RGB frames, odometry, demo video | PASS | `run/frames/`, `run/demo.mp4`, `run/run_record.json` |
| D6 | resource cleanup | PASS | `cleanup_verification.json` (no process; GPU baseline) |
| D7 | reproducible command/config | PASS | §5; `run_record.json` |
| D8 | report/evidence; C02 not started | PASS | execution report; no Dimos/VLN |
