# M3-01C-02 execution report — Dimos–Isaac simulation integration

- **Task ID**: M3-01C-02-DIMOS-ISAAC-INTEGRATION (Issue #23)
- **Branch**: `task/m3-01c-02-dimos-isaac-integration`
- **Base**: `main` @ `efaa2214a803e94b3033554ac2a8902b95d26251`
- **Implementation SHA**: `1cb26f7ebb1820446af056906118f421d74a48c3`
- **Head SHA (report convention)**: `1cb26f7ebb1820446af056906118f421d74a48c3`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

The Dimos `IsaacGo2Connection` and the Isaac-side server ran an end-to-end
closed loop in a simple indoor room with the native Isaac Lab 2.3.2 Go2 Flat
Play environment and the M3-01A2 NVIDIA policy. The Dimos process armed,
sent velocity phases, received RGB/Odometry/TF/CameraInfo, cancelled, and
measured a settled stop in both linear and angular velocity. The Isaac
process owned the only Kit/physics instance; the server simulation loop was
the sole physics caller and the command worker the sole command writer.

Offline gates passed before the live launch: **116** `isaac_go2` tests
(incl. 7 native-backend authority/atomicity/exception tests), **102**
navigation/authorization regressions, and clean ruff. The live orchestrator
reported server ready, client exit 0, server exit 0, socket removed, and no
shutdown errors.

No Dimos Agent, VLN model, VLNVerse dataset, training, real robot, V2 or
RLinf was involved.

## Architecture / execution authority

- **Isaac process**: Kit + native `UnitreeGo2FlatEnvCfg_PLAY` + room +
  policy + `IsaacGo2Server`/`NativeIsaacBackend`. Only the server simulation
  loop (Kit main thread) calls `advance()`; `apply()` only writes the command
  buffer and never steps physics. The backend rejects `advance()` from any
  other thread and faults on environment/policy exceptions.
- **Dimos process**: `IsaacGo2Connection` over the versioned Unix-socket
  protocol; authority-gated arm, lease renewal, command identity, strict
  observations, local stop latch, cancel and status.
- **Command path**: Dimos `cmd_vel` → protocol command → single server
  command worker → `NativeIsaacBackend.apply(should_abort)` → policy command
  buffer. **Observation path**: policy/env step → RGB/pose/sim time →
  protocol observation → Dimos `color_image`/`odom`/`tf`/`camera_info`.

## C01 corrections

| C01 gap | C02 implementation |
|---|---|
| yaw statistic | wrapped `end − start` yaw per phase (table below), not absolute heading |
| camera optical axis/calibration | external camera pose/optical axis recorded; pinhole K/D/R/P served in the observation and published as `CameraInfo`; frames show the robot/room |
| sim vs wall clock | per-sample observation wall time + server sim time; measured ratio 0.222 |
| continuous data | `continuous.jsonl`, 445 per-observation samples with phase/command/pose/yaw/wall+sim times |
| stop check | finite-difference linear **and** angular speeds after cancel; both settle thresholds met |

## Offline gate (before live launch)

| Gate | Result | Log |
|---|---|---|
| `pytest dimos/simulation/isaac_go2/ -q` | **116 passed** | `logs/offline_gate.log` |
| navigation/authorization regressions | **102 passed** | `logs/regression_gate.log` |
| `ruff check dimos/simulation/isaac_go2/` | clean | `logs/ruff_gate.log` |

Native-backend gate: sole physics owner, cooperative `should_abort` before
mutation, environment/policy exception faulting, termination faulting,
server RGB/calibration passthrough, single `advance_simulation` step.

## Live results

- Orchestrator total 133 s; sim time 17.61 s; 445 continuous samples;
  sim/wall ratio 0.222; server `nonzero_dispatches=543`,
  `zero_dispatches=183`, `faulted=false`; shutdown errors `[]`.
- Room: static walls (8×0.2×2.5 m) at ±4 m and two boxes; external camera at
  (3.0, 0.0, 2.0) looking at (0.0, 0.0, 0.3), 320×240, K
  `[274.9,0,159.5; 0,274.9,119.5; 0,0,1]`, D zeros.
- Video: `run/client/demo.mp4`, 445 frames at 10 fps, 484,899 B; 89 keyframe
  PNGs under `run/client/frames/`.

| Phase | command (vx, vy, wz) | Δx (m) | Δy (m) | Δyaw wrapped (rad) |
|---|---|---|---|---|
| stand | 0, 0, 0 | −0.050 | −0.070 | 0.056 |
| forward | 0.3, 0, 0 | +0.501 | 0.024 | 0.036 |
| backward | −0.2, 0, 0 | −0.138 | 0.034 | −0.012 |
| lateral left | 0, 0.2, 0 | 0.063 | +0.057 | 0.067 |
| lateral right | 0, −0.2, 0 | 0.072 | −0.336 | 0.075 |
| turn left | 0, 0, 0.3 | −0.030 | −0.033 | +0.256 |
| turn right | 0, 0, −0.3 | −0.033 | 0.042 | −0.550 |
| stop command | 0, 0, 0 | −0.013 | −0.005 | 0.135 |

Stop after cancel: max XY speed first 0.25 s 0.00129 m/s, last 0.5 s
0.00196 m/s, max |wz| last 0.5 s 0.00878 rad/s; settled linear and angular =
true.

## Cleanup

Orchestration: server ready, client exit 0, server exit 0, socket removed,
shutdown errors `[]`. No smoke/Isaac process remains; the server record and
logs are retained.

## Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| E1 | PR #17 accepted/merged; C01 accepted; pinned model/license preflight | PASS | main `efaa221`; server record hashes; offline gate |
| E2 | end-to-end arm/command/telemetry at native 50 Hz with one physics owner | PASS | orchestrator exit 0; 445 samples; native-backend gate |
| E3 | motion phases correct signs; continuous data; yaw corrected | PASS | phase table; `continuous.jsonl` |
| E4 | camera axis/extrinsics/calibration; sim/wall/monotonic mapping | PASS | server/client records; ratio 0.222 |
| E5 | stop/cancel linear+angular settling; no nonzero after terminal/expiry | PASS | stop metrics; PR #17 effect-level tests |
| E6 | cleanup verified | PASS | socket removed; exits 0; process checks |
| E7 | reproducible launch/config | PASS | doc §6; logs |
| E8 | report/evidence; no Agent/VLN/training/real robot/V2/RLinf | PASS | this report |

## Known issues / notes

- The headless renderer runs below real time (sim/wall 0.222); phases were
  driven by simulation time (2 s each), not wall time.
- The remote USD availability probe was skipped because the Go2 asset is
  already cached from the validated C01 run; the asset path/identity is
  unchanged.
- The room is a simple static cuboid scene for smoke purposes, not a
  benchmark environment.
- M3-01C-02 does not include the Dimos Agent or a VLN policy.

## Scope compliance

No training/fine-tuning, no vln_benchmark self-trained model/runtime, no
Dimos Agent/VLN model, no VLNVerse dataset, no real robot, no V2, no RLinf,
no PR #11/#12 changes, no branch deletion, no merge.
