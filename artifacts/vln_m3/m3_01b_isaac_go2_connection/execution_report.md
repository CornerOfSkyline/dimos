# M3-01B execution report — Isaac Go2 connection and server (offline)

- **Task ID**: M3-01B-ISAAC-GO2-CONNECTION (Issue #16)
- **Branch**: `task/m3-01b-isaac-go2-connection`
- **Base**: `main` @ `3ef7de046cf973b99950942e85254af368943d9f`
- **Implementation SHA**: `02a7659f9abb7a737d874e33254626d035b9e2a4`
- **Head SHA (report convention)**: `a59928f764725f96221669f26e3137fb31c28296`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

The versioned Dimos↔Isaac Go2 communication adapter, the simulator-side
server skeleton with a deterministic fake backend, and the Dimos connection
are implemented and covered by offline tests. Actual Isaac Sim integration is
**NOT_RUN** by design (M3-01C); no Isaac/Kit process, policy, dataset or
hardware was touched. All acceptance conditions B1–B8 are satisfied at the
offline level.

## Changed paths

| Path | Content |
|---|---|
| `dimos/dimos/simulation/isaac_go2/protocol.py` | frozen `dimos.isaac_go2/0.1.0` wire protocol, framing, validation, capabilities, ACK/error vocabulary, image/calibration/pose validation |
| `dimos/dimos/simulation/isaac_go2/server.py` | `IsaacGo2ServerCore` state machine, `FakeRuntimeBackend` fixture, `IsaacRuntimeBackend` NOT_RUN placeholder, unix/loopback socket skeleton, `--fake` CLI gate |
| `dimos/dimos/simulation/isaac_go2/transport.py` | loopback-only transport, length-prefixed JSON client, in-memory test link |
| `dimos/dimos/simulation/isaac_go2/connection.py` | `IsaacGo2ClientCore` + `IsaacGo2Connection(Module)` streams and fail-closed command path |
| `dimos/dimos/simulation/isaac_go2/__init__.py` | package exports |
| `dimos/dimos/simulation/isaac_go2/test_isaac_go2.py` | 65 offline tests covering the Issue #16 test matrix |
| `docs/engineering/M3_01B_ISAAC_GO2_CONNECTION.md` | protocol contract, source audit/mapping, ownership, M3-01C handoff, errata, acceptance matrix |

## Interface mapping (summary; full table in the doc)

- `GO2Connection` (`dimos/robot/unitree/go2/connection.py:353-363`) streams
  `cmd_vel: In[Twist]`, `odom: Out[PoseStamped]`, `color_image: Out[Image]`,
  `camera_info: Out[CameraInfo]`, `tf: Out[TFMessage]` — mirrored exactly.
- `HabitatConnection` (`dimos/simulation/habitat/connection.py:89-101`) uses
  the same `cmd_vel`/RGB/TF contract; depth stays capability-gated (fake off).
- `MovementManager`/`VlnExecutionAdapter`/`RecoverySupervisor` remain the only
  motion authority; the connection is a `cmd_vel` consumer.
- Pinned `P1IsaacRuntimeAdapter` (`vln_benchmark` @
  `ef5b5db4bba88bc29a819a6302840e379243937b`,
  `adapters/simulators/isaac/p1_runtime.py:143`, `p1.isaac_runtime` v0.3):
  M3-01C maps wire commands to `VelocityAction`/`StopAction`, one 0.02 s step,
  settle 600, camera frame `front_camera`; `benchmark_evidence` never crosses
  the wire.

## Test results (real executions)

| Suite | Command | Result | Log |
|---|---|---|---|
| M3-01B offline suite | `python -m pytest dimos/simulation/isaac_go2/test_isaac_go2.py -q` (dimos venv, cwd `dimos/`) | **65 passed**, exit 0 | `logs/offline_suite.log` |
| Navigation/authorization/connection regressions | `pytest test_execution_adapter.py test_recovery_supervisor.py test_connection.py test_vln_task.py test_auth_gate_matrix.py -q` | **102 passed**, exit 0 | `logs/regression_suite.log` |
| Lint | `ruff check dimos/simulation/isaac_go2/` | clean, exit 0 | `logs/ruff.log` |

The offline suite includes a fresh-interpreter import-isolation check
(`-I -c`): importing the package and all four modules loads none of `torch`,
`isaacsim`, `isaaclab`, `omni`, `pxr`, `unitree_sdk2py`, `unitree_legged_sdk`,
`webrtc`. File hashes and the environment record are in `logs/`.

## Coverage of the Issue #16 test matrix

| Required case | Where |
|---|---|
| valid roundtrip | `TestProtocolFraming.test_roundtrip_every_message` |
| malformed/version/size/type/NaN/Inf/bounds/combined-axis rejects | `TestProtocolFraming`, `TestProtocolValidation` |
| unsupported capabilities | `TestProtocolValidation.test_capability_flags`, `TestClientCore.test_unsupported_*` |
| duplicate/out-of-order/stale commands and observations | `TestServerCore.test_duplicate_and_out_of_order`, `TestClientCore.test_observation_freshness_and_sequence` |
| wrong epoch/session | `TestServerCore.test_wrong_session_epoch_rejected`, `TestClientCore.test_ack_epoch_mismatch_rejected` |
| TTL/watchdog | `TestServerCore.test_ttl_watchdog_zeroes_and_prevents_replay`, `test_slow_backend_expires_on_receiver_clock` |
| disconnect | `TestServerCore.test_disconnect_latches_until_reset`, socket lifecycle test |
| slow/failed backend | `test_slow_backend_expires_on_receiver_clock`, `test_backend_failure_fail_closed` |
| stop priority, repeated stop/cancel | `test_stop_priority_and_idempotent_latch` |
| terminal latch, no nonzero after terminal | `test_terminal_latch…`, `test_terminal_reset_rearms_with_new_epoch`, `test_backend_failure_fail_closed` |
| reconnect/restart cannot resume old motion | `test_disconnect_latches_until_reset`, `test_terminal_reset_rearms_with_new_epoch` |
| ACK/applied/rest distinction | `test_observed_rest_distinguishes_ack_from_motion` |
| lifecycle and cleanup | `TestSocketLoopback.test_end_to_end_lifecycle` (unix socket created, stopped, unlinked) |
| no hardware fallback | `TestTransportEndpoint.test_loopback_only`, `TestScopeGuards` |
| GT isolation | `TestServerCore.test_observation_labels_truth_and_has_no_gt`, `TestScopeGuards.test_no_gt_field_helpers_in_protocol` |

## Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| B1 | local and remote exact baseline verified; isolated branch/worktree | PASS | main `3ef7de0` three-way before branch; independent worktree B |
| B2 | actual interface mapping; versioned protocol roundtrip/negative tests | PASS | doc §2; `TestProtocolFraming`/`TestProtocolValidation` |
| B3 | server/fake lifecycle/command/telemetry; bounded waits and queues | PASS | `TestServerCore`, `TestSocketLoopback` |
| B4 | connection preserves stream/control types, frame/time/session metadata, no default path change | PASS | doc §5; `TestClientCore`, `TestSocketLoopback` |
| B5 | stop/cancel/TTL/watchdog/disconnect/replay/terminal cases fail closed; no physical stop claim from ACK | PASS | `TestServerCore`, `TestClientCore` |
| B6 | no GT leakage, no hardware fallback or unauthorized motion; regressions pass | PASS | import isolation, scope guards, 102 regression passes |
| B7 | actual Isaac runtime/physical settling explicitly NOT_RUN; M3-01C handoff prepared | PASS (handoff) / NOT_RUN (live) | doc §7; `IsaacRuntimeBackend.status == "NOT_RUN"` |
| B8 | exact evidence and report; scope restrictions respected | PASS | this report + logs + hashes |

## Not run / live gaps

- Actual Isaac Sim / Kit launch, real simulation stepping, S1 policy load and
  physical settling: **NOT_RUN** (M3-01C, requires M3-01A A2 and separate
  live authorization).
- Fake backend is a deterministic contract fixture, explicitly labelled
  `kind="fake", simulated=True`; it is not a locomotion model, benchmark
  result or physical claim.
- Depth/IMU are declared unsupported (`false`) by the fake; a real backend
  must declare them truthfully in M3-01C.
- The predeclared live thresholds (stop-to-zero ≤ one tick; observed speed
  ≤ 0.02 m/s within 0.5 s; observation age ≤ 0.2 s) are declared in doc §7 and
  are **not measured** yet.

## Scope compliance

No Isaac/Kit launch, no actual simulation step/run, no policy loading or
inference, no dataset/model download, no tracked `vln_benchmark` change, no
real-robot connection/probe/command/stop, no V2 activation, no RLinf, no
default-path change, PR #11/#12 untouched, no branch deletion, no merge, no
self-acceptance.
