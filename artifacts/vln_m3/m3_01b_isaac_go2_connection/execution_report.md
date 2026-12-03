# M3-01B execution report — Isaac Go2 connection and server (offline, R1–R5 + REWORK-01 follow-up)

- **Task ID**: M3-01B-ISAAC-GO2-CONNECTION (Issue #16)
- **Branch**: `task/m3-01b-isaac-go2-connection` (PR #17)
- **Base**: `main` @ `3ef7de046cf973b99950942e85254af368943d9f`
- **Implementation SHA**: `16df7e2c25d93d35f50321086f7e446ff32156fd`
- **Head SHA (report convention)**: `9ed4d4473fbaefb76acbc4bf02fadcaca45303bc`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

The independent R1–R5 review, its REWORK-01 re-review and the narrow
REWORK-01 follow-up are addressed with a protocol bump to
`dimos.isaac_go2/0.3.1` and a reworked server/connection.
The package is model-independent: it has no S1, P1-controller-manifest or
vln_benchmark runtime dependency. The operator selected the NVIDIA Isaac Lab
2.3.2 Flat Go2 checkpoint on 2026-12-03; M3-01A2 (PR #20) provisioned and
offline-verified it. Actual Isaac Sim integration, policy loading and
physical settling remain **NOT_RUN** (M3-01C).

The operator direction of 2026-12-02 (no vln_benchmark-trained locomotion
weights, no S1 recovery, no low-level locomotion research) is recorded and
reflected in the design, tests and handoff. M3-01A / PR #18 S1 recovery work
has been stopped without rewriting its historical evidence.

## R1–R5 disposition

| Item | Change | Tests |
|---|---|---|
| R1 socket watchdog/termination | Dedicated watchdog thread independent of ingress; 50 Hz simulation thread; single bounded command worker; queued-command TTL check; late/overrun apply faults with zero + watchdog and no `applied` ACK; bounded assembly buffer; reentrant send lock; `finally` zero/latch/close; `shutdown()` joins owned workers, closes/unlinks its socket and reports failures | `TestServerCore.test_stop_during_inflight_apply`, `test_slow_backend_never_reaches_applied`, `test_backend_timeout_faults`; `TestSocketLoopback.test_socket_flood_does_not_starve_watchdog`, `test_malformed_prefix_closes_connection`, `test_partial_frame_overflow_closes`, `test_peer_close_disconnects_and_latches` |
| R2 authorization/lease/cancel | `arm`/`armed`/`renew`/`renewed` with run identity and lease; `hello` never grants motion; injected `SimulationAuthority` (deny-all default); stop latches locally before send (survives send failure); `cancel()` distinct from module teardown; client state/send serialized; no rearm after terminal; no direct bypass | `TestServerCore.test_command_before_arm_rejected`, `test_arm_renew_and_lease_expiry`, `test_stop_priority_and_terminal_latch`, `test_reset_and_rearm`; `TestClientCore.test_arm_flow`, `test_stop_latches_before_send`, `test_stop_latch_survives_send_failure`, `test_terminal_ack_latches`, `test_concurrent_commands_are_serialized`; socket deny-all/arm/cancel test |
| R3 observation/clock contract | Strict observation schema (exact keys, version/type, unit quaternions, required health/rgb/calibration, RGB mode match); capture-age freshness plus bounded future skew; stale/out-of-order clears readiness; epoch change resets sequence/freshness/ACK; server gates commands on its own fresh observations and revokes motion on stale telemetry; invalid frames/publish failures close the link | `TestObservationSchema`; `TestClientCore.test_observation_freshness_and_sequence`, `test_stale_capture_cannot_extend_freshness`, `test_epoch_change_resets_sequence`, `test_missing_declared_rgb_is_a_violation`; `TestServerCore.test_stale_telemetry_revokes_current_motion` |
| R4 stream integration/fake execution | Socket loop now steps the fake backend and emits RGB/pose/TF/calibration at a negotiated 64×36 mode; Dimos messages use wall timestamps; TF chain `base_link → camera_link → camera_optical`; bounded replay/error state; overflow-safe numerics; socket mode 0600; ResourceWarning investigated (harness watchdog, not the adapter) | socket stream assertions; `TestProtocolValidation.test_qualified_front_camera_budget`; `TestScopeGuards`; `red_evidence.md` |
| R5 evidence | Review + operator direction archived; RED failures recorded; historical 65/102 logs preserved; fresh 91/102 logs and hashes; explicit B1–B8 statuses | `artifacts/vln_m3/m3_01b_isaac_go2_connection/` |

## REWORK-01 disposition

| Item | Change | Tests |
|---|---|---|
| P0-1 CLI/lifecycle + shutdown + socket ownership | `run()` starts workers and serves; CLI and tests share it; process-level fake lifecycle test; non-blocking shutdown sentinel; `_bind` refuses an existing endpoint and cleanup only unlinks the bound inode/owned path | `test_cli_process_fake_lifecycle`, `test_full_queue_shutdown_does_not_block`, `test_bind_refuses_existing_endpoint`, `test_cleanup_does_not_unlink_replaced_endpoint` |
| P0-2 state vs backend concurrency | Separate `state_lock`/`backend_lock`; stop/lease/stale/disconnect/reset/fault invalidate the run generation before waiting on the backend; post-apply recheck discards stale/terminal/lease-expired work; no late `applied`/`current`; bounded backend contract with fault on overrun; worker send failures fault + close and keep workers alive | `test_late_apply_after_cancel_is_discarded`, `test_queued_receipt_lease_expiry`, `test_stop_during_inflight_apply`, `test_slow_backend_never_reaches_applied`, `test_backend_timeout_faults`, flood/peer-close tests |
| P0-3 authorization identity | Server-side deny-all `ServerAuthority`; `arm` carries `server_id`; commands carry `run_id` + generation; re-arm while active rejected; stale run/generation rejected; restart replay rejected; client reports `request_sent`/pending vs correlated ACK vs observed rest; reader failure closes the transport | `test_server_default_deny_and_server_binding`, `test_rearm_and_run_identity_rejected`, `test_restart_replay_rejected`, client arm/ACK tests, socket tests |

## REWORK-01 follow-up (protocol 0.3.1)

| Item | Change | Tests |
|---|---|---|
| Expired lease zeroing | Expired `renew` and an `arm` replacing an expired lease zero the old motion before any new authorization; renew re-checks authority and is bound to `server_id` + generation; renew/command replay after restart rejected | `test_expired_renew_zeroes_before_tick`, `test_expired_arm_zeroes_before_rearm`, `test_renew_and_command_replay_after_restart` |
| Authorization/execution atomicity | Admission identity is captured once and revalidated immediately before dispatch; the watchdog enforces the in-flight deadline; late apply is discarded without committing; shutdown uses a bounded lock acquire and reports `stop_unconfirmed`; worker exceptions fault + close and keep the worker alive | `test_expired_inflight_deadline_is_enforced`, `test_late_apply_after_cancel_is_discarded`, `test_queued_receipt_lease_expiry` |
| ACK correlation | Client tracks outstanding command/stop ids with monotonic send time; unsolicited/stale ACKs cannot change latch/readiness; delayed `armed` after cancel is ignored | `test_stale_ack_is_ignored`, `test_delayed_arm_after_cancel_does_not_rearm`; CLI TTL-expiry → fresh-command → cancel flow |

## Final effect-level closure (protocol 0.3.1, backend contract)

| Item | Change | Tests |
|---|---|---|
| Mutation-boundary cancellation | Exact admission identity; revalidation before dispatch; backend `should_abort` checked at the actual write; cooperative abort raises before any nonzero effect; fixture records `nonzero_effect_times` | `test_late_apply_after_cancel_is_discarded`, `test_expired_inflight_deadline_is_enforced` assert zero new nonzero dispatches/effect timestamps, not just final velocity |
| Noncooperative backend | If the backend still writes after invalidation, the server faults with `stop_unconfirmed` and emits a watchdog instead of claiming a confirmed stop | `test_noncooperative_backend_reports_stop_unconfirmed` |
| Revoked authorization | A denied `renew` invalidates and zeroes the active run immediately | `test_denied_renew_revokes_and_zeroes` |
| Shutdown exit status | `shutdown()` reports `stop_unconfirmed`; the CLI returns a nonzero exit code when shutdown errors exist | `test_shutdown_reports_unconfirmed_stop`; CLI main exit mapping |
| Evidence | Regenerated clean `ruff_v0.3.1.log` (previous stale EXIT_CODE=1 replaced); fresh 109/102 logs/hashes | `logs/*_final.log`, `logs/ruff_v0.3.1.log` |

## Pretrained-policy source findings (operator request)

| Channel | Finding |
|---|---|
| `unitree_rl_gym` main @ `276801e4…` | `deploy/pre_train/` has only g1/h1/h1_2 `motion.pt`; no Go2 weights |
| `unitree_rl_lab` main @ `4960b847…` | Go2 deploy config points to a local training output dir; no exported Go2 policy |
| `unitree_rl_mjlab` main @ `f954f6e2…` | Go2 policy dir has only `params/deploy.yaml`; trained `policy.onnx` must be supplied by the user |
| GitHub releases (all three) | none |
| Unitree download center | firmware/SDK/software; no RL policy/checkpoint items found |
| Hugging Face | unreachable from this environment; no Unitree official HF channel verified |
| NVIDIA Isaac Lab (installed 2.3.2 / Isaac Sim 5.1) | official published Go2 checkpoints verified with HTTP 200: rsl_rl flat (983,322 B) and rough (6,881,762 B), skrl flat/rough — **NVIDIA-published, not Unitree official**, selection pending operator approval |

No download, load or inference of any policy was performed. No third-party
model is labelled Unitree official.

## Changed paths

| Path | Content |
|---|---|
| `dimos/dimos/simulation/isaac_go2/protocol.py` | v0.3.1 contract: arm/lease + server/run identity, strict observation schema, bounds, errors |
| `dimos/dimos/simulation/isaac_go2/server.py` | shared `run()` lifecycle, ingress-independent watchdog, single command worker, generation invalidation, fault/terminal latches, socket ownership/cleanup |
| `dimos/dimos/simulation/isaac_go2/transport.py` | loopback-only transport, bounded length-prefixed receive |
| `dimos/dimos/simulation/isaac_go2/connection.py` | authority arm with server_id, request/ACK correlation, local stop latch, strict inbound validation, wall/sim clocks and camera TF chain |
| `dimos/dimos/simulation/isaac_go2/__init__.py` | exports |
| `dimos/dimos/simulation/isaac_go2/test_isaac_go2.py` | 109 offline tests |
| `docs/engineering/M3_01B_ISAAC_GO2_CONNECTION.md` | v0.3 contract, R1–R5 + REWORK-01 disposition, model-source findings, M3-01C handoff |
| `artifacts/.../review_R1_R5.md`, `operator_direction_20261202.md`, `red_evidence.md` | archived review/direction and RED history |
| `artifacts/.../logs/offline_suite_v0.3.log`, `regression_suite_v0.3.log`, `ruff_v0.3.log`, `file_hashes_v0.3.txt`, v0.2/v0.1 archives | real execution evidence |

## Test results (real executions)

| Suite | Command | Result | Log |
|---|---|---|---|
| Reworked offline suite | `python -m pytest dimos/simulation/isaac_go2/test_isaac_go2.py -q` (dimos venv, cwd `dimos/`) | **109 passed**, exit 0 | `logs/offline_suite_v0.3.1_final.log` |
| Regressions | `pytest test_execution_adapter.py test_recovery_supervisor.py test_connection.py test_vln_task.py test_auth_gate_matrix.py -q` | **102 passed**, exit 0 | `logs/regression_suite_v0.3.1_final.log` |
| Lint | `ruff check dimos/simulation/isaac_go2/` | clean, exit 0 | `logs/ruff_v0.3.1.log` |

The historical v0.1 65/102 and v0.2 91/102 logs are preserved. Import
isolation (fresh `-I` interpreter) loads none of torch/isaacsim/isaaclab/
omni/pxr/vln_benchmark/unitree/webrtc.

CI note: no check-runs were reported for the reviewed heads; the repository
contains `.github/workflows/agent-check.yml`, which is infrastructure-only.
This report does not claim it exercises the runtime or that the repository
has no CI configuration.

## Acceptance matrix (revised)

| ID | Item | Status | Evidence |
|---|---|---|---|
| B1 | exact baseline verified; isolated branch/worktree | PASS | main `3ef7de0` three-way; worktree B |
| B2 | interface mapping; versioned protocol roundtrip/negative tests | PASS | doc §2; `TestProtocol*`, `TestObservationSchema` |
| B3 | server/fake lifecycle identical in CLI and tests; bounded waits/queues; ingress-independent watchdog; generation invalidation; socket ownership; cleanup | PASS | `TestServerCore`, `TestSocketLoopback`, `TestTransportEndpoint`, process-level CLI test |
| B4 | connection preserves types, wall/sim clocks and camera frames; request/ACK correlation; no default path change | PASS | doc §5; socket stream assertions; client core tests |
| B5 | stop/cancel/TTL/lease/watchdog/disconnect/replay/stale-run/terminal fail closed; no physical claim from ACK | PASS | `TestServerCore`, `TestClientCore` |
| B6 | no GT leakage, no hardware fallback or unauthorized motion; server-side default deny; regressions pass | PASS | strict schema, server authority tests, import isolation, 102 regression passes |
| B7 | actual Isaac runtime/policy/settling NOT_RUN; selected policy provisioned offline (M3-01A2) and handoff prepared | PASS (handoff) / NOT_RUN (live) | doc §7; PR #20 provisioning record; `IsaacRuntimeBackend.status == "NOT_RUN"` |
| B8 | exact evidence and report; scope restrictions respected | PASS | this report, logs, hashes |

## Not run / live gaps

- Isaac Sim/Kit launch, real stepping, policy load/inference and physical
  settling: **NOT_RUN** (M3-01C).
- Pretrained-policy selection is resolved: the operator approved the NVIDIA
  Isaac Lab 2.3.2 Flat Go2 checkpoint; M3-01A2 (PR #20) downloaded and
  offline-verified it. It is NVIDIA-published, not Unitree official; live
  compatibility remains an M3-01C check.
- The fake backend is a deterministic contract fixture (`kind=fake,
  simulated=true`), not a locomotion model or a benchmark/physical result.
- Depth/IMU are declared unsupported by the fake; a real backend must declare
  them truthfully.

## Scope compliance

No Isaac/Kit launch, no real simulation step, no policy load/inference, no
training/export, no dataset/model download, no tracked `vln_benchmark`
change, no real-robot access, no V2 activation, no RLinf, no default-path
change, PR #11/#12 untouched, no branch deletion, no merge, no
self-acceptance.
