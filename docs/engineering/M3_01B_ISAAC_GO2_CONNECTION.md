# M3-01B — Isaac Go2 connection and server (offline adapter)

- **Task**: M3-01B-ISAAC-GO2-CONNECTION (Issue #16)
- **Base**: `main` @ `3ef7de046cf973b99950942e85254af368943d9f`
- **Branch**: `task/m3-01b-isaac-go2-connection`
- **Status**: offline gate implemented and tested; **actual Isaac runtime NOT_RUN**
  (M3-01C live gate). No benchmark merge or physical claim is made here.
- **Pinned read-only reference**: `vln_benchmark` @
  `ef5b5db4bba88bc29a819a6302840e379243937b` (never modified).

## 1. Purpose and scope

M3-01B implements the versioned communication contract, the simulator-side
server skeleton (separate process), the Dimos-side connection, and the
deterministic offline test suite. It does **not**:

- launch Isaac Sim / Kit / AppLauncher, step a real simulation, or load S1;
- import torch, Isaac, or any hardware SDK in the Dimos path;
- change any default MuJoCo/real/Skill/V0/V1/V2 behavior or shared runtime;
- modify `vln_benchmark`, PR #11/#12, historical branches, or the physical
  robot path;
- add a second motion authority.

No blueprint or default path was added. The module is instantiable only
explicitly (`IsaacGo2Connection(endpoint=...)`) and is not wired into any
existing blueprint; the explicit simulation blueprint is deferred to M3-01C.

## 2. Existing-interface audit and mapping

The adapter reproduces the existing stream/control types rather than
inventing a parallel surface.

| Existing component | Path | Types/ports | M3-01B relationship |
|---|---|---|---|
| `GO2Connection` | `dimos/robot/unitree/go2/connection.py:353` | `cmd_vel: In[Twist]`, `odom: Out[PoseStamped]`, `color_image: Out[Image]`, `camera_info: Out[CameraInfo]`, `tf: Out[TFMessage]` (`:357-363`) | `IsaacGo2Connection` mirrors the same core ports/types |
| `HabitatConnection` | `dimos/simulation/habitat/connection.py:89` | `cmd_vel: In[Twist]`, `color_image`, `depth_image`, `camera_info`, `odometry: Out[Odometry]`, `tf` (`:94-101`) | same `cmd_vel`/RGB/TF contract; depth is capability-gated and off in the fake |
| `MovementManager` (arbiter) | `dimos/navigation/movement_manager/movement_manager.py:51` | owns movement arbitration | unchanged; the connection is a `cmd_vel` consumer, never an arbiter |
| `VlnExecutionAdapter` | `dimos/navigation/experimental/vln_execution_adapter.py:154` | publishes only the skill's `tele_cmd_vel` under the skill's `CAP_MOVEMENT`; no second channel | unchanged; the connection is downstream of the existing skill authority |
| `RecoverySupervisor` | `dimos/navigation/experimental/vln_execution_adapter.py:491` | never replans, never touches `CAP_MOVEMENT` | unchanged |
| P1 benchmark runtime | `vln_benchmark` @ ef5b5db `adapters/simulators/isaac/p1_runtime.py:143` | `P1IsaacRuntimeAdapter` implements `RuntimeAdapter.prepare/reset/step/close`; `step()` maps `VelocityAction(frame_id, vx_m_s, vy_m_s, yaw_rate_rad_s)` / `StopAction` to the injected bridge and advances exactly one 0.02 s step; `P1_RUNTIME_SETTLE_STEPS=600`; `P1_CAMERA_FRAME_ID='front_camera'`; adapter id `p1.isaac_runtime` v0.3 | M3-01C wires this adapter behind the server's `IsaacRuntimeBackend`; the wire protocol carries only permitted observation data |
| Production integration | `product/registry.py:439-480`, `product/run.py:440-467` | hash-verified `Go2VelocityPolicyBridge(require_qualified=True)`; `P1IsaacRuntimeAdapter(bridge)` | recorded as existing evidence; not re-implemented or bypassed |

Interface mapping for M3-01C (declared now, executed later):

- wire `command` `(vx, vy, yaw_rate)` → `VelocityAction(frame_id="base_link",
  vx_m_s=vx, vy_m_s=vy, yaw_rate_rad_s=yaw_rate)`;
- wire `stop` → `StopAction()` + the server's own zero-command latch;
- `RuntimeStep.observation.rgb` (uint8 H×W×3, top-left row-major,
  `front_camera`) → wire `rgb` (`raw_rgb8` + base64);
- runtime pose/root state used for the simulator's own odometry/TF may be
  published as the labelled simulation odometry; `benchmark_evidence`
  (including root pose / GT) is **never** serialized into the wire protocol;
- `reset` → `RuntimeAdapter.reset()` under a new session epoch.

## 3. Protocol contract v0.1.0 (`dimos.isaac_go2/0.1.0`)

Module: `dimos/dimos/simulation/isaac_go2/protocol.py`.

- **Transport**: local only — Unix domain socket (`unix:///abs/path`, default)
  or `127.0.0.1:<port>` TCP. Non-loopback endpoints are rejected at both ends.
  No network fallback, no TLS, no pickle, no code execution.
- **Framing**: 4-byte big-endian length + UTF-8 JSON object; 1 MiB frame cap;
  zero/oversized/mismatched lengths rejected; bounded reads.
- **Version**: every frame carries `v`; a mismatch is `bad_version`.
- **Message types**: `hello`, `welcome`, `command`, `stop`, `ack`, `error`,
  `watchdog`, `observation`.
- **Session identity**: `session_epoch >= 1` on every command/ack/watchdog/
  observation. An explicit server `reset()` increments the epoch; frames from
  an older epoch are `bad_state`. A reconnect cannot resume old motion.
- **Clocks**: `sim_time_s` is simulation time (observations only);
  `wall_time_s` is wall clock for online freshness; TTL deadlines and the
  watchdog use the receiver's monotonic clock only.
- **Commands**: finite `vx`, `vy`, `yaw_rate` bounded to ±0.5 (S1 single-axis
  qualification), **single-axis only** — combined-axis commands are rejected;
  `ttl_s` in [0.01, 1.0]; unique `command_id`; strictly increasing `seq`
  (duplicate/out-of-order rejected, duplicate ids rejected). A zero command is
  permitted and counted separately from nonzero dispatches.
- **ACK semantics**: `accepted` (validated and taken), `applied` (dispatched
  to the backend), `rejected` (with reason), `already_stopped` (idempotent
  stop), `observed_rest` (a simulation-backend observation, never a physical
  stop/arrival claim). The server emits `observed_rest` via `drain_acks()`
  after a stop once the backend's own velocity is exactly zero (reason
  `simulation_velocity_zero`), once per stop. Stop is always prioritised: it
  zeroes immediately and latches the terminal state; repeated stops are
  idempotent.
- **Terminal latch**: set by stop, disconnect, or backend failure; nonzero
  commands are rejected (`terminal_latched:<reason>`); only an explicit
  server-side `reset()` (new epoch) rearms. A reconnecting client sees
  `terminal: true` in `welcome`.
- **Observations**: `seq`, `sim_time_s`, `wall_time_s`, labelled
  `backend: {kind, simulated}`, `health: {fresh, stale_s, observed_rest}`,
  `pose` (`odom` → `base_link`, m, quaternion xyzw), `tf`, optional `rgb`
  (`raw_rgb8`, exactly 3 channels, ≤ 768 KiB raw so the qualified
  640×360×3 = 691,200-byte frame fits), optional `calibration`
  (pinhole K/R/P/D). Unsupported capability payloads are rejected by the
  client. **No goal/scene/oracle/ground-truth fields exist in the protocol.**
- **Capabilities**: `rgb`, `depth`, `imu`, `tf`, `odometry`, `calibration`;
  every flag is boolean and only `true` may be relied on. The fake fixture
  declares `rgb/tf/odometry/calibration = true`, `depth/imu = false`.

## 4. Server ownership and state machine

Module: `dimos/dimos/simulation/isaac_go2/server.py`.

- The server process owns physics stepping, command hold, TTL zeroing, the
  watchdog, reset and the terminal latch. The Dimos side never steps.
- `FakeRuntimeBackend` is a deterministic kinematic fixture, explicitly
  labelled `kind="fake", simulated=True`. It exists only to test the contract;
  it is **not** a locomotion model, a benchmark result, or a physical claim.
- `IsaacRuntimeBackend` is the lazy M3-01C boundary (`status = "NOT_RUN"`);
  every method raises `NotImplementedError` with the M3-01C message. No Isaac
  import happens at module load.
- `IsaacGo2Server` is a one-client Unix-socket/loopback skeleton with bounded
  reads, a periodic watchdog tick and fake observations; on disconnect it
  zeroes and latches, and on shutdown it closes and unlinks its socket. It
  never kills unrelated processes and exposes no rearm endpoint other than the
  core's explicit `reset()`.

## 5. Dimos connection

Module: `dimos/dimos/simulation/isaac_go2/connection.py`.

- Streams: `color_image: Out[Image]` (RGB), `odom: Out[PoseStamped]`,
  `tf: Out[TFMessage]`, `camera_info: Out[CameraInfo]`
  (`frame_id="front_camera"`), `cmd_vel: In[Twist]`.
- Local fail-closed validation before any frame is sent: finite values,
  ±0.5 envelope, single axis, live session, no terminal latch, and a fresh
  observation for nonzero commands. Zero/stop remain available without
  telemetry.
- Inbound: stale (`health.fresh=false` or wall age > `freshness_s`) and
  out-of-order observations are dropped and counted; wrong-epoch frames break
  the link (fail closed); protocol violations break the link.
- `status()` exposes `connected`, `session_epoch`, capabilities, terminal
  state, last ACK/watchdog, observation/drop counters, `last_fresh_wall`.
- `stop()` sends a stop, joins the reader, closes the socket, marks the link
  lost, and runs the standard Module teardown (subscription disposed).

## 6. Offline test matrix (real executions)

Artifact: `artifacts/vln_m3/m3_01b_isaac_go2_connection/`.

| Area | Covered by |
|---|---|
| framing roundtrip, oversized/zero/mismatch/partial/non-JSON/version | `TestProtocolFraming` |
| NaN/Inf/bool/string/bounds/μ±0.5, TTL, combined axis, identity fields, capabilities, ACK/error codes, images, calibration, pose | `TestProtocolValidation` |
| accept/apply, zero-vs-nonzero counts, not-ready, duplicate/out-of-order/replay, wrong epoch, TTL watchdog, stop priority, repeated stop, terminal/reset, disconnect, backend failure, slow backend, observed-rest distinction, no replay, labelled truth/no GT | `TestServerCore` |
| welcome/epoch, local bounds, terminal welcome/rejection, freshness + sequence, stale telemetry blocking nonzero, link loss, unsupported rgb/calibration | `TestClientCore` |
| loopback-only endpoints, server refusal, `--fake` requirement | `TestTransportEndpoint` |
| unix-socket end-to-end module lifecycle: connect → command → rejects → stop → latch → cleanup | `TestSocketLoopback` |
| fresh-interpreter import isolation (no torch/isaacsim/isaaclab/omni/pxr/unitree/webrtc) | `TestImportIsolation` |
| no second motion authority, no GT helpers, fake capabilities, JSON-not-pickle | `TestScopeGuards` |

Results (real exit codes in `logs/`):

- new offline suite: **65 passed**, exit 0 (`logs/offline_suite.log`);
- regression suite — `test_execution_adapter.py`, `test_recovery_supervisor.py`,
  `test_connection.py` (Go2), `test_vln_task.py`, `test_auth_gate_matrix.py`:
  **102 passed**, exit 0 (`logs/regression_suite.log`);
- `ruff check` on the new package: clean, exit 0 (`logs/ruff.log`).

## 7. M3-01C handoff (live gate; NOT executed here)

### Process topology and ownership

1. **Dimos process**: runs `IsaacGo2Connection` (endpoint
   `unix:///run/dimos/isaac_go2.sock` proposed) plus the existing skill /
   `MovementManager` / `tele_cmd_vel` authority. It never steps physics.
2. **Isaac server process** (`vln_isaac51`): hosts the Kit `AppLauncher`
   (headless, `enable_cameras=True`), the pinned
   `P1IsaacRuntimeAdapter` (`p1.isaac_runtime` v0.3) and an
   `IsaacRuntimeBackend` implementation of the existing server core. It owns
   stepping, reset, TTL/watchdog and shutdown.
3. Record the actual OS PIDs of the Kit app, the server process and the Dimos
   process in the live run log; terminate only those PIDs (no broad process
   kill).

### Pins and rates

- `vln_benchmark` = `ef5b5db4bba88bc29a819a6302840e379243937b` (read-only;
  no patch); adapter `p1.isaac_runtime` v0.3; settle 600 steps; one 0.02 s
  simulation step per action; camera frame `front_camera`; RGB uint8 H×W×3
  top-left row-major.
- Controller: S1 `go2.velocity_policy` v0.1, artifact SHA-256
  `3a6cc065ee09d762bfa683903251965ba5bc37be59c7f6065731a74481206cf5`,
  manifest fingerprint `c8afa8cf…b94`, `require_qualified=True`, envelope
  ±0.5 m/s / ±0.5 rad/s, **single-axis only** (do not generalise to terrain or
  hardware).
- Suggested live rates: 50 Hz stepping/observation, command TTL 0.25 s
  (max 1.0 s), watchdog tick 0.02–0.05 s, client `freshness_s` 0.2 s for
  nonzero admission.

### Predeclared measured thresholds (to measure, not claimed)

- command-to-zero dispatch after stop / TTL / backend failure ≤ one tick
  (0.05 s);
- observed linear speed ≤ 0.02 m/s within 0.5 s after a stop (physical
  settling only if the benchmark runtime exposes it; otherwise reported as
  NOT_RUN, never inferred from an ACK);
- observation age ≤ 0.2 s for nonzero command admission;
- audit count: **zero** nonzero dispatches after a terminal latch, backend
  failure, disconnect, or TTL expiry without a fresh command.

### Prerequisites / failure handling

- M3-01A acceptance (exact S1 artifact and environment) and this offline gate
  accepted; separate operator authorization for the live simulation.
- Go2 asset bundle v0.2; `vln_isaac51` environment; no dataset download in the
  live gate unless separately authorized.
- Backend failure → zero + terminal latch + watchdog; disconnect → zero +
  latch; TTL expiry → zero + watchdog; rearm only through explicit reset with
  a new epoch; no nonzero after terminal; reconnect cannot resume old motion.

## 8. Final-review errata reflected

- Benchmark production integration **exists** at ef5b5db
  (`product/registry.py:439-480`; `product/run.py:440-467`); this task does not
  re-litigate or duplicate it.
- Online `VERIFIED_SUCCESS` may use only permitted observations; ground-truth
  scoring stays offline (`benchmark_evidence` is never forwarded).
- Deterministic episode identities are distinct from the predeclared physical
  simulation metric tolerance.
- MuJoCo desk failure is established; chair/HM3D remain **unverified**. The
  fake backend here is a contract fixture, not evidence for either.

## 9. Scope compliance

No Isaac/Kit launch, no real simulation step, no policy load/inference, no
dataset/model download, no tracked `vln_benchmark` change, no real-robot
connection/probe/command/stop, no V2 activation, no RLinf, no default-path
change, PR #11/#12 untouched, no branch deletion, no merge, no self-acceptance.

## 10. Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| B1 | exact baseline local/remote verified; isolated branch/worktree | PASS | main `3ef7de0` three-way; independent worktree B |
| B2 | actual interface mapping; versioned protocol roundtrip/negative tests | PASS | §2 table + `TestProtocol*` |
| B3 | server/fake lifecycle/command/telemetry; bounded waits/queues | PASS | `TestServerCore`, `TestSocketLoopback` |
| B4 | connection preserves stream/control types, frame/time/session metadata, no default path change | PASS | §5 + `TestClientCore`/`TestSocketLoopback` |
| B5 | stop/cancel/TTL/watchdog/disconnect/replay/terminal fail closed; no physical stop claim from ACK | PASS | `TestServerCore`, `TestClientCore` |
| B6 | no GT leakage, no hardware fallback or unauthorized motion; regressions pass | PASS | `TestImportIsolation`, `TestScopeGuards`, 102 regression passes |
| B7 | actual Isaac runtime/physical settling explicitly NOT_RUN; M3-01C handoff prepared | PASS (handoff) / NOT_RUN (live) | §7; `IsaacRuntimeBackend.status == "NOT_RUN"` |
| B8 | exact evidence and report; scope restrictions respected | PASS | report + logs/hashes |
