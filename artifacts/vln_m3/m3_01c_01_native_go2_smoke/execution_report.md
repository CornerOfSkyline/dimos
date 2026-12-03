# M3-01C-01 execution report — native Isaac Go2 smoke

- **Task ID**: M3-01C-01-NATIVE-ISAAC-GO2-SMOKE (Issue #21)
- **Branch**: `task/m3-01c-01-native-isaac-go2-smoke`
- **Base**: `main` @ `3ef7de046cf973b99950942e85254af368943d9f`
- **Implementation SHA**: `17ff403685002c9f9133ff548c41ee06dbc2afb3`
- **Head SHA (report convention)**: `17ff403685002c9f9133ff548c41ee06dbc2afb3`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

The native Isaac Sim 5.1 / Isaac Lab 2.3.2 smoke ran headless with the
official Go2 Flat Play environment and the provisioned NVIDIA policy. The
policy executed 800 steps (16.03 s simulated, 50 Hz) over standing,
forward, backward, lateral-left, lateral-right, turn-left, turn-right and
stop phases; all axes moved in the commanded direction and the stop phase
settled below 0.02 m/s. RGB frames (320×240, 160 frames) and a 10 fps demo
video were produced; the process exited 0 with no leftover Isaac process and
GPU memory back to baseline.

No Dimos Agent, VLN model, VLNVerse dataset, vln_benchmark model/runtime,
training or real robot was involved. M3-01C-02 was not started.

## Model / environment preflight

- Checkpoint SHA-256 `47ccb2046ec3064257997f879c62d64217b937713c30d827883b2c2f40c50439`
  and exported policy SHA-256
  `2a41b2ca75ac0ce93a3a97d79d7f5b0b058194f89bbad14e37b1386fd31a6cda` were
  checked before launch (`preflight.json`).
- isaacsim 5.1.0.0, isaaclab 2.3.2, torch 2.7.0+cu128, GPU 0 (RTX 4090).
- License: Isaac Lab framework BSD-3-Clause; checkpoint/asset under the
  NVIDIA Isaac Sim Additional Software and Materials License (no
  redistribution). Headless launch used the operator-authorized EULA
  acceptance environment.

## Resolved contract

| Item | Value |
|---|---|
| Observation | 48: `base_lin_vel`(3), `base_ang_vel`(3), `projected_gravity`(3), `velocity_commands`(3), `joint_pos`(12), `joint_vel`(12), `actions`(12) |
| Joint order | `FL_hip, FR_hip, RL_hip, RR_hip, FL_thigh, FR_thigh, RL_thigh, RR_thigh, FL_calf, FR_calf, RL_calf, RR_calf` |
| Action | `JointPositionAction`, 12 dims, scale 0.25, default offset |
| Control | 0.02 s / 50 Hz (`sim.dt=0.005`, decimation 4) |
| Commands | external buffer write each step; resampling/heading disabled |
| Terminations | `time_out`, `base_contact` disabled (no implicit auto-recovery) |

## Measured phases (100 steps = 2 s each)

| Phase | command (vx, vy, wz) | Δx (m) | Δy (m) | Δyaw (rad) | mean vx | mean vy | mean wz |
|---|---|---|---|---|---|---|---|
| stand | 0, 0, 0 | −0.003 | −0.026 | 0.011 | −0.001 | −0.014 | 0.005 |
| forward | 0.3, 0, 0 | +0.490 | 0.043 | 0.038 | 0.246 | 0.017 | 0.013 |
| backward | −0.2, 0, 0 | −0.125 | 0.008 | 0.039 | −0.064 | 0.008 | −0.001 |
| lateral left | 0, 0.2, 0 | 0.047 | +0.071 | 0.038 | 0.024 | 0.035 | 0.001 |
| lateral right | 0, −0.2, 0 | 0.049 | −0.336 | 0.117 | 0.013 | −0.169 | 0.038 |
| turn left | 0, 0, 0.3 | −0.024 | −0.018 | +0.452 | −0.014 | −0.001 | 0.165 |
| turn right | 0, 0, −0.3 | −0.012 | 0.039 | −0.122 | −0.004 | 0.015 | −0.283 |
| stop | 0, 0, 0 | −0.007 | −0.003 | −0.016 | −0.003 | 0.000 | 0.053 |

Stop: max XY speed first 0.25 s **0.0124 m/s**, last 0.5 s **0.00179 m/s**,
settled below 0.02 m/s = **true**.

## RGB / video

- Onboard front camera (native `CameraCfg`, 320×240, 0.02 s update).
- 160 frames captured; 16 keyframe PNGs; `demo.mp4` 104,386 bytes, 160
  frames at 10 fps, 320×240.
- The scene is an empty flat plane; the onboard view is mostly sky/ground
  with the command marker. The RGB stream is valid (non-black, mean ~118).

## Cleanup

Exit code 0. After the run, precise process checks found no smoke/Isaac
process and GPU 0 returned to its pre-run baseline (1759→1760 MiB).
`run_record.json` still says `"cleanup": "pending"` because the pre-close
record is persisted before `simulation_app.close()` and Kit close terminated
the process before the post-close rewrite; the external check is
`cleanup_verification.json`.

## Test results (real executions)

| Check | Command | Result | Log |
|---|---|---|---|
| model/license preflight | `preflight.json` builder | PASS (hashes/versions) | `preflight.json` |
| native smoke | `native_go2_smoke.py --headless --enable_cameras` | PASS, exit 0, 800 steps | `run/run.log`, `logs/smoke_run.log` |
| RGB/video | 160 frames + MP4 | PASS | `run/frames/`, `run/demo.mp4` |
| cleanup | process/GPU check | PASS | `cleanup_verification.json` |

## Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| D1 | pinned model/license preflight | PASS | `preflight.json` |
| D2 | headless Isaac launch, native Flat Play env, no benchmark dependency | PASS | run log; `run_record.json` |
| D3 | policy at 50 Hz; obs/action order recorded; auto commands/recovery disabled | PASS | `run_record.json` contract |
| D4 | stand/forward/back/lateral/turn/stop measured | PASS | phase table; `run_record.json` |
| D5 | RGB frames, odometry, demo video | PASS | `run/frames/`, `run/demo.mp4` |
| D6 | resource cleanup | PASS | `cleanup_verification.json` |
| D7 | reproducible command/config | PASS | doc §5; `run_record.json` |
| D8 | report/evidence; C02 not started | PASS | this report |

## Known issues / live notes

- Tracking magnitudes differ by axis/direction; these are measured smoke
  values, not a benchmark or tuning result.
- The onboard camera sees mostly sky/ground because the smoke scene is an
  empty flat plane; camera extrinsics/mapping should be refined for
  M3-01C-02.
- `run_record.json` retains `cleanup: pending`; cleanup was verified
  externally (see above).
- M3-01C-02 (Dimos–Isaac integration) is **NOT STARTED** and requires
  separate acceptance/authorization.

## Scope compliance

No Dimos Agent, no VLN model, no VLNVerse dataset, no training/fine-tuning,
no vln_benchmark model/runtime, no real robot, no V2, no RLinf, no default
path changes, PR #11/#12 untouched, no branch deletion, no merge.
