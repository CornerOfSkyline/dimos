# M3-01B — Isaac Go2 connection and server (offline adapter, R1–R5 + REWORK-01)

- **Task**: M3-01B-ISAAC-GO2-CONNECTION (Issue #16)
- **Base**: `main` @ `3ef7de046cf973b99950942e85254af368943d9f`
- **Branch**: `task/m3-01b-isaac-go2-connection` (PR #17)
- **Status**: offline gate implemented and tested after the independent R1–R5
  review and its REWORK-01 re-review; **actual Isaac runtime NOT_RUN**
  (M3-01C live gate). No benchmark merge or physical claim is made here.
- **Selected model (operator, 2026-12-03)**: NVIDIA Isaac Lab 2.3.2 RSL-RL
  PPO `Isaac-Velocity-Flat-Unitree-Go2-v0` checkpoint, provisioned offline in
  M3-01A2 (PR #20). NVIDIA-published, not Unitree official.
- **Direction (operator, 2026-12-02)**: Dimos-VLN will not train a Go2
  locomotion policy and will not restore S1 or use vln_benchmark-trained
  locomotion weights. The backend is model-independent and will adapt an
  externally provisioned pretrained velocity policy once the operator selects
  one. S1/P1 manifest/A2 are no longer prerequisites for this task.
- **Pinned read-only reference**: `vln_benchmark` @
  `ef5b5db4bba88bc29a819a6302840e379243937b` remains historical context only;
  it is **not** a runtime/controller dependency of this package.

## 1. Purpose and scope

M3-01B implements the versioned communication contract, the simulator-side
server skeleton (separate process), the Dimos-side connection, and the
deterministic offline test suite. It does **not**:

- launch Isaac Sim / Kit / AppLauncher, step a real simulation, or load any
  policy (vendor or otherwise);
- import torch, Isaac, vln_benchmark, or any hardware SDK in the Dimos path;
- change any default MuJoCo/real/Skill/V0/V1/V2 behavior or shared runtime;
- modify `vln_benchmark`, PR #11/#12, historical branches, or the physical
  robot path;
- add a second motion authority or a bypass of authorization;
- train, fine-tune, export or re-export any locomotion policy.

No blueprint or default path was added. The module is instantiable only
explicitly (`IsaacGo2Connection(endpoint=...)`) and is not wired into any
existing blueprint; the explicit simulation blueprint is deferred to M3-01C.

## 2. Existing-interface audit and mapping

The adapter reproduces the existing stream/control types rather than
inventing a parallel surface.

| Existing component | Path | Types/ports | M3-01B relationship |
|---|---|---|---|
| `GO2Connection` | `dimos/robot/unitree/go2/connection.py:353` | `cmd_vel: In[Twist]`, `odom: Out[PoseStamped]`, `color_image: Out[Image]`, `camera_info: Out[CameraInfo]`, `tf: Out[TFMessage]` (`:357-363`) | `IsaacGo2Connection` mirrors the same core ports/types, including wall-clock timestamps and the `base_link → camera_link → camera_optical` chain |
| `HabitatConnection` | `dimos/simulation/habitat/connection.py:89` | `cmd_vel: In[Twist]`, `color_image`, `depth_image`, `camera_info`, `odometry: Out[Odometry]`, `tf` (`:94-101`) | same `cmd_vel`/RGB/TF contract; depth is capability-gated and off in the fake |
| `MovementManager` (arbiter) | `dimos/navigation/movement_manager/movement_manager.py:51` | owns movement arbitration | unchanged; the connection is a `cmd_vel` consumer, never an arbiter |
| `VlnExecutionAdapter` | `dimos/navigation/experimental/vln_execution_adapter.py:154` | publishes only the skill's `tele_cmd_vel` under the skill's `CAP_MOVEMENT`; no second channel | unchanged; the connection is downstream of the existing skill authority |
| `RecoverySupervisor` | `dimos/navigation/experimental/vln_execution_adapter.py:491` | never replans, never touches `CAP_MOVEMENT` | unchanged |
| Pinned benchmark runtime (historical) | `vln_benchmark` @ ef5b5db `adapters/simulators/isaac/p1_runtime.py:143` | `RuntimeAdapter.prepare/reset/step/close`; `VelocityAction(frame_id, vx_m_s, vy_m_s, yaw_rate_rad_s)` / `StopAction` | **not a dependency**; kept only as a reference for the M3-01C lazy backend adapter if the operator selects that path |
| Benchmark production integration (historical) | `product/registry.py:439-480`, `product/run.py:440-467` | hash-verified controller bridge | recorded for context; not imported, not required, not modified |

Model-independent backend boundary (M3-01C): the chosen pretrained velocity
policy lives **inside the Isaac process**. The backend must expose `apply`,
`stop`, `advance` and a pose/velocity readout; its observation order, action
order, units, normalization, joint mapping, default pose, gains, cadence and
reset behaviour come from that policy's own deployment configuration, never
from Dimos. The wire contract carries velocity commands in and permitted
observations out only.

## 3. Protocol contract v0.3.1 (`dimos.isaac_go2/0.3.1`)

Module: `dimos/dimos/simulation/isaac_go2/protocol.py`.

- **Transport**: local only — Unix domain socket (`unix:///abs/path`, default;
  absolute path, mode 0600) or `127.0.0.1:<port>`. Non-loopback endpoints are
  rejected at both ends. No network fallback, no TLS, no pickle, no code
  execution.
- **Framing**: 4-byte big-endian length + UTF-8 JSON object; 1 MiB frame cap;
  zero/oversized/mismatched lengths rejected; bounded reads and bounded
  assembly (an oversized partial frame closes the connection).
- **Version**: every frame carries `v`; a mismatch is `bad_version`.
- **Message types**: `hello`, `welcome`, `arm`, `armed`, `renew`, `renewed`,
  `command`, `stop`, `ack`, `error`, `watchdog`, `observation`.
- **Session/server identity**: `session_epoch >= 1` on every command/ack/
  watchdog/observation; `welcome` carries a per-process `server_id`. An
  explicit server `reset()` increments the epoch; frames from an older epoch
  are `bad_state`. `arm` must echo the current `server_id`; a restart (new
  `server_id`) rejects an old arm, so a reconnect cannot resume old motion.
- **Arm/lease (simulation-only)**: `hello` never grants motion. The server
  default is **deny-all**: `arm` is accepted only if a server-side
  `ServerAuthority` authorizes the `run_id` and the `server_id` matches. `arm`
  binds a `run_id`, a monotonically increasing run `generation`, and a lease
  (0.05–5 s) on the receiver monotonic clock; `renew` extends it and is bound
  to `server_id` + `run_id` + generation and re-checks the server authority.
  Re-arming an active run is rejected (renew or reset). An expired renew or
  an arm replacing an expired lease zeroes the old motion **before** any new
  authorization is installed. A nonzero command carries
  `run_id` + `generation`, requires `armed` **and** a live lease **and** the
  server's own fresh observations. Lease expiry zeroes the current command and
  clears the arm; terminal stop/cancel and faults require an explicit
  reset + new arm. Ordinary TTL expiry is recoverable with a fresh authorized
  command under the same arm/generation.
- **Clocks**: `sim_time_s` is simulation time (observations only);
  `wall_time_s` is wall clock for online freshness (future skew > 0.5 s is
  rejected); TTL/lease/watchdog use the receiver's monotonic clock only.
- **Commands**: finite `vx`, `vy`, `yaw_rate` bounded to ±0.5 (an initial
  software cap, not an inherited controller qualification), **single-axis
  only**; `ttl_s` in [0.01, 1.0]; unique `command_id`; strictly increasing
  `seq`; `server_id` + `run_id` + `generation` must match the active arm.
  Duplicate/out-of-order/replayed/cross-run/stale-generation commands are
  rejected. A zero command
  is permitted and counted separately.
- **ACK semantics**: `accepted` (validated and taken), `applied` (dispatched
  to the backend), `rejected` (with reason), `already_stopped` (idempotent
  stop), `observed_rest` (a simulation-backend observation, emitted by
  `drain_acks()` once the backend's own velocity is exactly zero; never a
  physical stop/arrival claim). Stop always prioritises: it latches locally
  and server-side, zeroes immediately (or after a bounded in-flight apply)
  and is idempotent.
- **Terminal latch**: set by stop, disconnect, or backend fault; nonzero
  commands are rejected; only an explicit server-side `reset()` (new epoch)
  plus a new arm rearms. A reconnecting client sees `terminal: true` in
  `welcome`.
- **Observations (strict schema)**: exactly the contract keys
  `v/type/session_epoch/seq/sim_time_s/wall_time_s/backend/health/pose/tf/rgb/
  calibration`; unknown keys are rejected (GT cannot be smuggled). `backend`
  must be `{kind, simulated: true}`; `health` must carry `fresh`,
  `stale_s`, `observed_rest`; pose quaternions and TF rotations must be unit
  quaternions; `rgb` is required when the capability is declared and must
  match the negotiated mode; calibration must match the RGB shape. The fake
  negotiates 64×36 RGB8; the protocol cap is 640×360 (691,200 bytes). **720p
  is not supported and must not be claimed.**
- **Capabilities**: `rgb`, `depth`, `imu`, `tf`, `odometry`, `calibration`;
  every flag is boolean and only `true` may be relied on. The fake declares
  `rgb/tf/odometry/calibration = true`, `depth/imu = false`.
- **Boundedness**: server replay state is an LRU capped at 4096 command IDs;
  the command queue is capped at 16 entries; client error history is capped at
  64 entries; numeric conversions reject overflow (`10**400` → error, not an
  exception escape).

## 4. Server ownership and state machine

Module: `dimos/dimos/simulation/isaac_go2/server.py`.

- The server process owns physics stepping, command hold, TTL/lease zeroing,
  the watchdog, reset and the terminal/fault latch. The Dimos side never
  steps.
- **Ingress-independent watchdog**: a dedicated watchdog thread enforces
  TTL/lease/telemetry deadlines every `tick_s` (default 0.05 s), so floods of
  invalid/duplicate frames cannot starve expiry. A separate simulation thread
  advances the fake backend at 50 Hz and emits observations at 10 Hz.
- **Single command authority**: one command worker is the only path that
  calls `backend.apply`; commands sit in a bounded queue. A command whose TTL
  expires while queued is rejected (`expired_in_queue`) and never applied. A
  command that applies slower than its TTL (or the backend timeout contract)
  is zeroed immediately and faults (`apply_exceeded_ttl` /
  `backend_timeout`); no `applied` ACK is emitted. The backend is required to
  be bounded; a backend that blocks cannot be interrupted in-process, and the
  server reports a fault instead of claiming a safe stop.
- **Stop priority**: a stop frame drains pending commands, zeroes under the
  backend lock (after any bounded in-flight apply), latches terminal and is
  idempotent. No nonzero dispatch can follow a terminal latch, TTL expiry,
  lease expiry, stale telemetry, disconnect or backend fault without a fresh
  authorized command.
- **Cooperative commit (final follow-up)**: the exact command identity is
  captured once at admission, revalidated before dispatch, and the backend is
  given a `should_abort` predicate checked at the **actual mutation
  boundary** (before any nonzero velocity/joint write). A cooperative backend
  aborts when the run generation/lease/terminal/deadline changed; the fixture
  records `nonzero_effect_times` so tests assert the absence of a
  post-invalidation write. A noncooperative/blocked backend is reported as
  `stop_unconfirmed` and faulted, never as a confirmed stop. Renewal by a
  revoked authority immediately invalidates and zeroes the active run.
- **Generation invalidation (REWORK-01)**: state transitions use a
  `state_lock`; backend effects use a separate `backend_lock`. A stop, lease
  expiry, stale telemetry, disconnect, reset or fault increments the run
  generation **before** waiting on the backend, so an in-flight `apply` that
  returns later is discarded (rechecked generation/run/terminal/lease/clock)
  and never commits `current` or emits `applied`. The exact admission identity
  is revalidated immediately before dispatch, and the watchdog enforces the
  in-flight deadline itself. A backend that blocks cannot be interrupted
  in-process: the core faults (`backend_timeout` / `apply_exceeded_ttl`) after
  return instead of claiming a hard stop; shutdown uses a bounded lock
  acquire and reports `stop_unconfirmed` rather than blocking forever.
- **Production/test lifecycle identity (REWORK-01)**: `run()` starts the
  watchdog, simulation and command workers and then serves; `start_background()`
  and the CLI `main()` use the same path. A process-level test launches the
  fake server, arms/commands/expires/cancels/exits, and asserts clean shutdown.
- **Socket ownership (REWORK-01)**: `_bind` refuses an existing endpoint
  (never unlinks another process's socket); cleanup only unlinks the inode the
  server itself bound and owns. `shutdown()` uses a non-blocking sentinel,
  closes its own listener/client, zeroes+latch-disconnects the core, joins its
  workers with bounded timeouts and returns failures. It never kills unrelated
  processes. Worker-level exceptions fault, close the client and keep the
  worker alive; a failed send does the same.
- **Cleanup**: on client exit the handler drains its queue, zeroes/latches,
  closes its connection and marks the client disconnected.
- `FakeRuntimeBackend` is a deterministic kinematic fixture, explicitly
  labelled `kind="fake", simulated=True`; it is not a locomotion model, a
  benchmark result, or a physical claim.
- `IsaacRuntimeBackend` is the model-independent M3-01C boundary
  (`status = "NOT_RUN"`); no policy is loaded or executed here.

## 5. Dimos connection

Module: `dimos/dimos/simulation/isaac_go2/connection.py`.

- Streams: `color_image: Out[Image]` (RGB, `camera_optical`),
  `odom: Out[PoseStamped]`, `tf: Out[TFMessage]` (odom → base_link plus the
  static base_link → camera_link → camera_optical chain),
  `camera_info: Out[CameraInfo]` (`camera_optical`), `cmd_vel: In[Twist]`.
- **Wall vs sim time**: Dimos messages use the observation's wall timestamp
  (matching GO2Connection conventions); the last simulation time is retained
  in adapter status, not used as a wall timestamp. An epoch reset clears
  freshness/sequence/ACK state.
- **Authorization**: `arm(run_id)` consults an injected
  `SimulationAuthority` (default `DenyAllAuthority`) and sends `arm` with the
  server's `server_id`; the server independently enforces its own deny-all
  authority. `armed` becomes true only after the correlated server ACK — the
  RPC returns `request_sent`/`pending_run_id`, not a success claim.
  There is no motion on `hello` or on module start. `cancel()` is the VLN
  task-cancel intent (local latch + stop, module stays alive) and returns
  `request_sent` + local `terminal` + last ACK/observed-rest, not "stopped";
  module `stop()` teardown is separate. ACKs are correlated to outstanding
  command/stop ids and bounded by monotonic receipt time; unsolicited or
  stale ACKs cannot change the latch/readiness state, and a delayed `armed`
  response after cancel is ignored.
- **Fail-closed**: local finite/bounds/single-axis validation; nonzero
  commands require `armed`, a live session, a fresh capture **and** a fresh
  receipt; stale/out-of-order/future observations clear readiness; a stop
  latches locally before the send (survives send failure) and blocks racing
  `cmd_vel`; inbound protocol violations, malformed TF/RGB/calibration and
  publish failures close the link and zero readiness.
- `status()` exposes connection/epoch/capabilities/rgb mode/armed/run/
  terminal/fault/readiness/last ACK/watchdog/observed-rest/sim time and
  bounded error history.

## 6. Offline test matrix (real executions)

Artifact: `artifacts/vln_m3/m3_01b_isaac_go2_connection/`.

| Area | Covered by |
|---|---|
| framing roundtrip, oversized/zero/mismatch/partial/non-JSON/version | `TestProtocolFraming` |
| NaN/Inf/bool/string/overflow/bounds, TTL, combined axis, identity, arm/lease bounds, capabilities, RGB mode, ACK/error codes, images, calibration, pose/TF | `TestProtocolValidation` |
| strict observation schema: unknown/GT keys, backend, health, quaternion, RGB/calibration shape, declared-rgb missing/unsupported | `TestObservationSchema` |
| arm-gated motion, server default-deny + server_id binding, run generation/stale-run rejection, restart replay, observation readiness, lease/renew/expiry, queued-receipt lease expiry, TTL recovery, stop priority/idempotence, terminal reset/rearm, disconnect, backend failure/timeout, slow/hung apply, late apply after cancel, stale telemetry revokes motion, observed-rest ACK, bounded replay memory | `TestServerCore` |
| welcome/server_id, request_sent vs correlated armed ACK, wrong run/generation, local bounds, stop-before-send latch, send-failure latch, freshness/sequence/future, epoch reset, missing RGB, watchdog lease, concurrent sends, bounded errors | `TestClientCore` |
| loopback-only endpoints, server refusal, `--fake` requirement | `TestTransportEndpoint` |
| unix socket end-to-end: no motion before arm, deny-all authority, armed motion, stream/RGB/TF/calibration publications with wall timestamps and camera frames, cancel latch, post-cancel no motion, no rearm after terminal, socket mode 0600, cleanup | `TestSocketLoopback` |
| ingress flood does not starve the watchdog; malformed prefix and partial-frame overflow close; backend failure over the socket; process-level CLI fake lifecycle; socket ownership/bind refusal | `TestSocketLoopback`, `TestTransportEndpoint` |
| fresh-interpreter import isolation (no torch/isaacsim/isaaclab/omni/pxr/vln_benchmark/unitree/webrtc) | `TestImportIsolation` |
| no trainer/benchmark runtime dependency, model-agnostic backend, no GT helpers, fake capabilities, JSON-not-pickle | `TestScopeGuards` |

Results (real exit codes in `logs/`):

- reworked offline suite: **109 passed**, exit 0;
- regression suite — `test_execution_adapter.py`, `test_recovery_supervisor.py`,
  `test_connection.py` (Go2), `test_vln_task.py`, `test_auth_gate_matrix.py`:
  **102 passed**, exit 0;
- `ruff check`: clean, exit 0 (`logs/ruff_v0.3.1.log` was regenerated after
  the final import-order fix; the previous stale EXIT_CODE=1 log is replaced).

CI note: no check-runs were reported for the reviewed heads. The repository
does contain `.github/workflows/agent-check.yml`; it is infrastructure-only
and this document does not claim it exercises the runtime or that the
repository has no CI configuration.

### ResourceWarning investigation (R4)

Running the suite with `-W error::ResourceWarning` shows one warning:
`subprocess … is still running`, emitted by the repository's pytest
lifecycle watchdog (`dimos.core.coordination.process_lifecycle` spawns
`dimos.core.coordination.watchdog_main`). It is pre-existing test-harness
behavior, not a leak of the Isaac Go2 adapter; this document does not claim a
clean teardown of that harness process. The adapter's own socket, client,
worker threads and Unix socket are explicitly closed/joined/unlinked and the
socket tests assert that.

## 7. M3-01C handoff (live gate; NOT executed here)

### Pretrained-policy source findings (operator request, 2026-12-02)

Unitree official channels (GitHub API tree/release inspection, no download):

| Channel | Finding |
|---|---|
| `unitree_rl_gym` main @ `276801e4…` | `deploy/pre_train/` contains only `g1/motion.pt`, `h1/motion.pt`, `h1_2/motion.pt`; Go2 has training configs/URDF but **no exported Go2 weights** |
| `unitree_rl_lab` main @ `4960b847…` | Go2 deploy config points to `../../../logs/rsl_rl/unitree_go2_velocity` (a local training output); no exported Go2 policy in the tree |
| `unitree_rl_mjlab` main @ `f954f6e2…` | Go2 policy dir has only `params/deploy.yaml`; README requires placing a trained `policy.onnx`; **no exported Go2 weights** |
| GitHub releases (all three) | none |
| Unitree official download center | firmware/SDK/software only; no RL policy/checkpoint items found |
| Hugging Face | unreachable from this environment (connection refused); no Unitree official HF channel could be verified here |

**Conclusion**: no Unitree-official Go2 pretrained locomotion weights were
found in the requested public channels. No third-party model is labelled
Unitree official, and no training/export was performed.

NVIDIA Isaac Lab official alternative — **selected by the operator on
2026-12-03 and provisioned offline in M3-01A2 (PR #20)**:

- Installed environment: `vln_isaac51` (isaacsim 5.1.0.0, isaaclab 2.3.2)
  registers `Isaac-Velocity-Flat-Unitree-Go2-v0` and
  `Isaac-Velocity-Rough-Unitree-Go2-v0` (plus Play variants).
- Published checkpoints (HTTP 200 verified on 2026-12-02):
  `…/Assets/Isaac/5.1/Isaac/IsaacLab/PretrainedCheckpoints/rsl_rl/Isaac-Velocity-Flat-Unitree-Go2-v0/checkpoint.pt`
  (983,322 B), rough (6,881,762 B), skrl flat (672,738 B), skrl rough
  (4,605,365 B).
- These are **NVIDIA-published**, not Unitree official. The operator
  approved the flat checkpoint; M3-01A2 downloaded and verified it
  (checkpoint SHA-256 `47ccb204…f40c50439`, official-exported TorchScript
  policy SHA-256 `2a41b2ca…a6cda`) and archived the 48-dim observation order,
  0.25 joint action scale, default pose/gains and 0.02 s cadence. See
  `artifacts/vln_m3/m3_01a2_pretrained_go2/provisioning.json` in PR #20.
  License/provenance was recorded there; the live compatibility check remains
  M3-01C.

### Selected-policy provisioning/preflight gate (replaces S1/A2)

Before M3-01C live integration, the operator-selected artifact must pass:

- exact artifact identity (SHA-256) and provenance/license record;
- deployment configuration captured from the policy's own repository:
  observation order/layout, action order/layout, units, normalization,
  joint names/order/mapping, default pose, gains, control decimation/cadence,
  reset/stand behaviour;
- a finite-output smoke test of the exact artifact in the target environment
  (no Kit launch required for a TorchScript/ONNX smoke if the format allows);
- declared command envelope for the live gate; the ±0.5 single-axis values in
  this adapter remain an initial software cap, not the policy's qualification.

### Process topology, rates, thresholds

1. **Dimos process**: `IsaacGo2Connection` (proposed
   `unix:///run/dimos/isaac_go2.sock`) plus the existing skill /
   `MovementManager` / `tele_cmd_vel` authority. It never steps physics and
   never loads a policy.
2. **Isaac server process** (`vln_isaac51`): Kit `AppLauncher` (headless,
   `enable_cameras=True`), the selected pretrained policy behind
   `IsaacRuntimeBackend`, and this server core. It owns stepping, reset,
   TTL/lease/watchdog and shutdown.
3. Record the actual OS PIDs of the Kit app, the server process and the Dimos
   process in the live run log; terminate only those PIDs.
4. Suggested live rates: 50 Hz stepping/observation, command TTL 0.25 s
   (max 1.0 s), lease 1–2 s with renew, watchdog tick 0.02–0.05 s, client
   `freshness_s` 0.2 s for nonzero admission.
5. Predeclared measured thresholds (to measure, not claimed): command-to-zero
   dispatch after stop/TTL/fault ≤ one tick (0.05 s); observed linear speed
   ≤ 0.02 m/s within 0.5 s after a stop (physical settling only if the
   runtime exposes it, otherwise NOT_RUN); observation age ≤ 0.2 s for
   nonzero admission; zero nonzero dispatches after a terminal latch, fault,
   disconnect or expiry without a fresh authorized command.

### Prerequisites and failure handling

- A selected pretrained policy that passes the provisioning gate above; no
  S1 checkpoint, P1 manifest or vln_benchmark runtime is required.
- Go2 asset bundle v0.2 / compatible Go2 USD and sensor configuration may be
  reused; no dataset download in the live gate unless separately authorized.
- Separate operator authorization for the live simulation; M3-01C remains
  gated by this offline acceptance and the selected-policy preflight.
- Backend failure → zero + fault latch + watchdog; disconnect → zero +
  terminal latch; TTL expiry → zero + watchdog (recoverable with a fresh
  authorized command); lease expiry → zero + disarm; stale telemetry →
  zero current motion (the arm survives); rearm only through explicit
  reset + new arm.

## 8. Review errata reflected

- Benchmark production integration **exists** at ef5b5db
  (`product/registry.py:439-480`; `product/run.py:440-467`); this task neither
  re-litigates nor depends on it.
- Online `VERIFIED_SUCCESS` may use only permitted observations; ground-truth
  scoring stays offline (`benchmark_evidence` is never forwarded).
- Deterministic episode identities are distinct from the predeclared physical
  simulation metric tolerance.
- MuJoCo desk failure is established; chair/HM3D remain **unverified**. The
  fake backend here is a contract fixture, not evidence for either.
- Operator direction: no vln_benchmark-trained locomotion weights, no S1
  recovery, no low-level locomotion research; vendor/approved pretrained
  policy only, selected externally.

## 9. Scope compliance

No Isaac/Kit launch, no real simulation step, no policy load/inference, no
training/export, no dataset/model download, no tracked `vln_benchmark`
change, no real-robot connection/probe/command/stop, no V2 activation, no
RLinf, no default-path change, PR #11/#12 untouched, no branch deletion, no
merge, no self-acceptance.

## 10. Acceptance matrix (revised for R1–R5)

| ID | Item | Status | Evidence |
|---|---|---|---|
| B1 | exact baseline local/remote verified; isolated branch/worktree | PASS | main `3ef7de0` three-way; independent worktree B |
| B2 | actual interface mapping; versioned protocol roundtrip/negative tests | PASS | §2 table; `TestProtocol*`, `TestObservationSchema` |
| B3 | server/fake lifecycle identical in CLI and tests; bounded waits/queues; ingress-independent watchdog; single command worker; generation invalidation; socket ownership; cleanup | PASS | `TestServerCore`, `TestSocketLoopback`, `TestTransportEndpoint`, process-level CLI test |
| B4 | connection preserves stream/control types, wall/sim clock mapping, camera frames, no default path change | PASS | §5; `TestClientCore`, socket stream assertions |
| B5 | stop/cancel/TTL/lease/watchdog/disconnect/replay/terminal fail closed; no physical stop claim from ACK | PASS | `TestServerCore`, `TestClientCore` |
| B6 | no GT leakage, no hardware fallback or unauthorized motion; regressions pass | PASS | strict observation schema, import isolation, 102 regression passes |
| B7 | actual Isaac runtime/policy/settling explicitly NOT_RUN; M3-01C handoff + pretrained-policy gate prepared | PASS (handoff) / NOT_RUN (live) | §7; `IsaacRuntimeBackend.status == "NOT_RUN"` |
| B8 | exact evidence and report; scope restrictions respected | PASS | report + logs/hashes |
