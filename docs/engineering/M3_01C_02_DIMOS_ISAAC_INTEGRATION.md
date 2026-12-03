# M3-01C-02 — Dimos–Isaac simulation integration

- **Task**: M3-01C-02-DIMOS-ISAAC-INTEGRATION (Issue #23)
- **Base**: `main` @ `efaa2214a803e94b3033554ac2a8902b95d26251`
  (PR #17 merged; C01 accepted/merged)
- **Status**: integration run; **no Dimos Agent, no VLN model, no VLNVerse
  dataset, no training, no real robot**.
- **Model**: NVIDIA Isaac Lab 2.3.2 RSL-RL Flat Go2 checkpoint (M3-01A2),
  NVIDIA-published, not Unitree official; pinned hashes checked before load.

## 1. Architecture and execution authority

- **Isaac process** (vln_isaac51): owns the Kit app, the native
  `UnitreeGo2FlatEnvCfg_PLAY` environment with a simple room, the policy and
  the `IsaacGo2Server`. Only the server simulation loop (Kit main thread)
  calls `backend.advance()`; only the single command worker calls
  `backend.apply()`. The backend's owner-thread contract rejects a physics
  step from any other thread.
- **Dimos process**: `IsaacGo2Connection` over the versioned Unix-socket
  protocol; arms through the injected authority, sends Twist commands,
  publishes `color_image`/`odom`/`tf`/`camera_info`, cancels and records.
- **Offline gate before the live run**: full `isaac_go2` suite plus
  regression suite and the native-backend sole-owner/atomic-command/
  exception tests (see §4). The live run starts only after these pass.

## 2. C01 corrections implemented here

| C01 gap | C02 implementation |
|---|---|
| yaw statistic | per-phase **wrapped** `end − start` yaw delta from received odometry (not absolute heading) |
| camera optical axis/calibration | external camera with recorded world pose/optical axis and pinhole K/D/R/P; the same calibration is served in the wire observation and published as `CameraInfo` |
| sim vs wall clock | each continuous sample records observation wall time, server sim time from adapter status, and the client receipt time |
| continuous data | per-observation JSONL (`continuous.jsonl`) with phase, command, pose, yaw, wall/sim times |
| stop check | finite-difference **linear and angular** speeds after cancel; settle thresholds 0.02 m/s and 0.05 rad/s |

## 3. Native backend contract

- `NativeIsaacBackend.apply(vx, vy, wz, should_abort)` checks the cooperative
  abort predicate before writing the command buffer; `advance(dt)` refreshes
  the observation, runs the TorchScript policy at the native 50 Hz interval
  and steps the environment exactly once; any environment/policy exception
  faults the backend.
- `advance()` is bound to the sole physics-owner thread; `apply()` never
  steps physics. The server core serializes backend effects under its
  backend lock and keeps the generation/lease/terminal checks.

## 4. Offline gate results (before any live Isaac launch)

| Gate | Command | Result | Log |
|---|---|---|---|
| full adapter package | `pytest dimos/simulation/isaac_go2/ -q` | **116 passed** | `logs/offline_gate.log` |
| navigation/authorization regressions | execution adapter, recovery supervisor, Go2 connection, vln task, auth gate | **102 passed** | `logs/regression_gate.log` |
| lint | `ruff check dimos/simulation/isaac_go2/` | clean | `logs/ruff_gate.log` |
| native backend authority/atomicity/exception | `pytest dimos/simulation/isaac_go2/test_native_backend.py` | **7 passed** | included in `offline_gate.log` |

The native-backend gate specifically covers: sole physics-owner thread
(advance from another thread is rejected and does not step), cooperative
`should_abort` preventing the command-buffer mutation, environment/policy
exceptions faulting the backend, termination faulting, server RGB/calibration
passthrough, and `advance_simulation` stepping the native backend exactly
once.

## 5. Live integration results (real run)

- Orchestrator: server ready, **client exit 0, server exit 0, socket removed**;
  shutdown errors `[]`; total 133 s. Sim time 17.61 s; **445** continuous
  samples; measured sim/wall ratio **0.222** (the headless renderer runs below
  real time; phases are driven by simulation time, 2 s each).
- Server backend: `nonzero_dispatches=543`, `zero_dispatches=183`,
  `faulted=false`; no exception path was taken.
- RGB: external camera at `(3.0, 0.0, 2.0)` looking at `(0.0, 0.0, 0.3)`
  (recorded quaternion), 320×240, pinhole K `fx=fy=274.9`, `cx=159.5`,
  `cy=119.5`, D zeros; the same calibration was served over the protocol and
  published as `CameraInfo`. 445 video frames at 10 fps (`demo.mp4`,
  484,899 B); 89 keyframe PNGs. Frames show the Go2, room walls and boxes.

| Phase | command (vx, vy, wz) | Δx (m) | Δy (m) | Δyaw wrapped (rad) |
|---|---|---|---|---|
| stand | 0, 0, 0 | −0.050 | −0.070 | 0.056 |
| forward | 0.3, 0, 0 | **+0.501** | 0.024 | 0.036 |
| backward | −0.2, 0, 0 | **−0.138** | 0.034 | −0.012 |
| lateral left | 0, 0.2, 0 | 0.063 | **+0.057** | 0.067 |
| lateral right | 0, −0.2, 0 | 0.072 | **−0.336** | 0.075 |
| turn left | 0, 0, 0.3 | −0.030 | −0.033 | **+0.256** |
| turn right | 0, 0, −0.3 | −0.033 | 0.042 | **−0.550** |
| stop command | 0, 0, 0 | −0.013 | −0.005 | 0.135 |

Stop after `cancel()`: max XY speed first 0.25 s **0.00129 m/s**, last 0.5 s
**0.00196 m/s**, max |wz| last 0.5 s **0.00878 rad/s**; settled linear
(<0.02 m/s) = **true**, settled angular (<0.05 rad/s) = **true**.

All axes move in the commanded direction. The measured magnitudes are
closed-loop smoke evidence, not a benchmark or tuning result.

## 6. Reproducible commands

```
cd /home/zjf/workspace/dimos_ws-m3-01c02
/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python \
  artifacts/vln_m3/m3_01c_02_dimos_isaac/tools/run_integration.py \
  --out artifacts/vln_m3/m3_01c_02_dimos_isaac/run --run-id r1
```

The orchestrator starts the Isaac server with the `vln_isaac51` interpreter
(`isaac_server.py --headless --enable_cameras --device cuda:0`), waits for
the Unix socket, runs `dimos_client.py` in the Dimos venv, then sends SIGINT
and verifies exit codes and socket removal. Logs: `run/server/server.log`,
`run/client/client.log`, `logs/orchestrator.log`.

## 7. Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| E1 | PR #17 accepted/merged; C01 accepted; pinned model/license preflight | PASS | main `efaa221`; `run/server/server_record.json` hashes; offline gate |
| E2 | Dimos↔Isaac arm/command/telemetry end-to-end at native 50 Hz with one physics owner | PASS | orchestrator exit 0; 445 samples; backend `advance` owner contract + offline gate |
| E3 | motion phases with correct signs; continuous per-step data; C01 yaw statistic corrected | PASS | phase table; `continuous.jsonl`; wrapped yaw deltas |
| E4 | camera optical axis/extrinsics/calibration recorded/validated; sim/wall/monotonic mapping | PASS | server record extrinsics+K/D/R/P; client `CameraInfo`; 0.222 ratio |
| E5 | stop/cancel settles in linear AND angular velocity; no nonzero after terminal/expiry; honest unconfirmed handling | PASS | stop metrics; backend counts; PR #17 effect-level tests |
| E6 | cleanup verified; no leftover Isaac/Dimos process; logs retained | PASS | orchestration: socket removed, exits 0; process/GPU checks |
| E7 | reproducible launch/config; scope restrictions | PASS | §6; server/client logs |
| E8 | report/evidence complete; no Dimos Agent/VLN/training/real robot/V2/RLinf | PASS | execution report; scope statement |
