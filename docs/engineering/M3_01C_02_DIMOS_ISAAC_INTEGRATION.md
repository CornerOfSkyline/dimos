# M3-01C-02-REWORK-01 — Dimos–Isaac closed loop

- **Task**: M3-01C-02-DIMOS-ISAAC-INTEGRATION / REWORK-01 (Issue #23, PR #24)
- **Base**: `main` @ `efaa2214a803e94b3033554ac2a8902b95d26251`
- **Status**: implementation + one focused live campaign complete; independent
  review pending; **merge NOT AUTHORIZED**.
- **Model**: NVIDIA Isaac Lab 2.3.2 RSL-RL Flat Go2 checkpoint (M3-01A2),
  NVIDIA-published, not Unitree official; checkpoint/policy hashes checked
  before load. No training, fine-tuning or model-identity change.
- **Scope**: no Dimos Agent, no VLN model, no VLNVerse dataset, no
  vln_benchmark runtime, no RLinf, no real robot, V2 OFF.

## 1. REWORK-01 changes

| ID | Review requirement | Implementation |
|---|---|---|
| R1 | true robot-mounted forward camera as official `color_image`; actual intrinsics/extrinsics/TF; external camera demo-only; no fake RGB/TF | `CameraCfg` at `{ENV_REGEX_NS}/Robot/base/front_camera` (pos `(0.30,0,0.10)`, rot wxyz `(0.5,-0.5,0.5,-0.5)`, ROS convention, optical +Z along base +X). Intrinsics read from `camera.data.intrinsic_matrices` (fx=fy=274.8747, cx=160, cy=120) and served as `CameraInfo`; base→optical TF is the first valid Isaac world-pose sample, frozen (mechanical mount, no per-step drift). The external camera at `(3,0,2)` is recorded only as third-person demo video. Native observation raises on missing/stale capture; the fixture pattern is no longer used for the native backend. |
| R2 | sole physical execution authority; ingress only plain state; validation at commit boundary; target vs measured; deterministic late-cancel tests; honest `stop_unconfirmed`; fail closed | Command reader/worker only stages a bounded plain command mailbox (no Isaac tensor). The Kit main thread performs the final abort/generation/TTL/terminal check, the only velocity tensor write, policy inference and exactly one `env.step` per advance. The deferred `applied`/`rejected` ACK is emitted after the physical commit. Target velocity and fresh Isaac measured velocity are separate fields. A zero commitment is confirmed only by a real main-thread commit; a blocked commit latches `stop_unconfirmed`. Observation/physics faults stop the run (no silent continuation). 22 native-backend tests cover staging-only ingress, commit effects, abort/deadline at the boundary, cancel during inference, owner-only writes, target/measured separation, observed-rest window, camera identity and fail-closed faults. |
| R3 | stop from actual Isaac linear/angular velocity and sim time; sim and wall latency separately; cancel while moving/turning, TTL/lease expiry, disconnect; predeclared thresholds; no stop-then-cancel substitute | `acceptance_config.json` (SHA `d0f74f30…`) was written before the run: vxy ≤ 0.05 m/s, \|wz\| ≤ 0.10 rad/s, 1.0 s sim settle window, 5-step confirmation, 20 s wall cap, and pre-invalidation motion ≥ 0.10 m/s (linear) or ≥ 0.10 rad/s (turn). Four fresh sessions: `campaign_a` (TTL and lease expiry while moving), `cancel_motion` (cancel while moving forward in free space), `cancel_turn` (cancel while turning at 0.5 rad/s), `disconnect` (link loss while moving). Settle is computed from `server_steps.jsonl` measured body twist and sim time; wall latency is reported separately. |
| R4 | per-control-step Isaac telemetry; Dimos observation seq/receipt/capture identity/ACKs; verified cached asset; pass/fail exit codes | `server_steps.jsonl` (643/154/131/183 steps) records pose, quaternion, measured twist, joint positions/velocities, requested/applied commands, commit status, sim/wall time and camera capture metadata. `server_observations.jsonl` links observation seq to capture wall time and RGB SHA256; the client records obs seq, capture wall time, receipt monotonic ns, TF, commands and ACK history. Client and server image SHA256 match for every linked observation. The Go2 USD is loaded from a local copy of the hash-verified cache layers (`go2.usd` SHA `ba171c…`, `instanceable_meshes.usd` SHA `290264…`); the unconditional USD-probe bypass is gone. The orchestrator returns nonzero on any session/summary failure. |

## 2. Execution authority and stop semantics

- **Ingress**: socket reader → single command worker; only `NativeIsaacBackend.apply()` stages `(vx, vy, wz, command_id, generation, deadline, should_abort)`. No Isaac API call.
- **Commit boundary**: the simulation thread takes the mailbox under the backend lock, checks terminal/fault/generation/lease/deadline via the core closure, writes `vel_command_b` only on success, and records the applied command. A stop that wins the lock clears the mailbox first; a later nonzero command cannot be committed.
- **ACks**: `accepted` at admission; `applied`/`rejected` only after the main-thread commit/discard. Superseded commands are rejected explicitly.
- **Observed rest**: true only with a zero committed target, fresh measured telemetry and a full 0.5 s sim window below 0.02 m/s / 0.05 rad/s; never synthesised.
- **Stop confirmation**: `_zero` stages zero; if the physics owner has not physically committed it within `backend_timeout_s`, the core faults with `stop_unconfirmed` (watchdog) instead of claiming a stop.
- **Fail closed**: physics/policy/termination/camera-capture faults latch the backend and stop the server loop; the final zero is attempted once on the physics thread, and failures are reported in `shutdown_errors`.

## 3. Camera, extrinsic and calibration evidence

- Front camera actual intrinsics from Isaac: `K = [274.874725, 0, 160; 0, 274.874725, 120; 0, 0, 1]`, D zeros.
- Frozen base→optical transform measured from Isaac world poses at the stationary start: translation `(0.3000, 0.0000, 0.1000)` m, rotation wxyz `(0.5, -0.5, 0.5, -0.5)`, optical axis in base `(1.0, 0.0, 0.0)`.
- Campaign A image validation: motion MAD **18.94**, turn MAD **59.36** (threshold 3.0); landmark projection (orange box centre `(1.5,0.45,0.5)`) detected in **329/330** frames with best error **45.1 px** against the predeclared **60 px** tolerance. Cancel_motion motion MAD 21.79, cancel_turn turn MAD 71.27, disconnect motion MAD 18.02 repeat the image-change checks.
- The external camera frames are never published as `color_image`; only the front camera is served over the protocol. Every linked client image matches the server observation RGB SHA256 by observation sequence (330 + 72 + 60 + 41 images).

## 4. Offline gate (before the live campaign)

| Gate | Result | Log |
|---|---|---|
| `pytest dimos/simulation/isaac_go2/ -q` | **131 passed** (incl. 22 native-backend tests) | `artifacts/vln_m3/m3_01c_02_dimos_isaac/logs_rework01/offline_gate.log` |
| navigation/authorization regressions (auth gate, execution adapter, recovery supervisor, vln task, Go2 connection) | **102 passed** | `.../logs_rework01/regression_gate.log` |
| `ruff check dimos/simulation/isaac_go2/` | clean | `.../logs_rework01/ruff_gate.log` |

The native tests cover: ingress stages plain state only; only the owner thread
writes tensors/steps; abort/deadline checked at the commit boundary; cancel
during inference cannot take effect; owner-only effects; fault/termination
latching; target vs measured velocity; observed-rest settle window; actual
intrinsics and measured camera TF; missing capture is not fabricated; deferred
ACK flow; blocked zero reports `stop_unconfirmed`.

## 5. Live campaign (one focused retest, four fresh sessions)

Campaign total **217.5 s**; each session used its own Isaac process and its
own arm/lease. Measured sim/wall ratio ≈ **0.21** (headless renderer, two
cameras). All sessions: client exit 0, server exit 0, socket removed, no
shutdown errors, `faulted=false`, `capture_failures=0`.

| Session | Duration | Sim time | Client samples | Server steps | Front video | Third-person video |
|---|---|---|---|---|---|---|
| campaign_a | 89.1 s | 12.91 s | 330 | 643 | 443,881 B / 330 frames | 269,277 B / 128 frames |
| cancel_motion | 41.9 s | 3.13 s | 72 | 154 | 99,810 B / 72 frames | 67,785 B / 31 frames |
| cancel_turn | 41.2 s | 2.67 s | 60 | 131 | 105,946 B / 60 frames | 57,744 B / 26 frames |
| disconnect | 45.3 s | 3.71 s | 41 | 183 | 65,519 B / 41 frames | 72,662 B / 36 frames |

### 5.1 Motion phases (campaign_a)

| Phase | command (vx, vy, wz) | Δx (m) | Δy (m) | Δyaw wrapped (rad) |
|---|---|---|---|---|
| stand | 0, 0, 0 | −0.005 | −0.018 | 0.021 |
| forward | 0.3, 0, 0 | **+0.383** | 0.018 | 0.026 |
| backward | −0.2, 0, 0 | **−0.123** | −0.002 | 0.025 |
| lateral left | 0, 0.2, 0 | 0.030 | **+0.072** | −0.033 |
| lateral right | 0, −0.2, 0 | 0.019 | **−0.181** | 0.020 |
| turn left | 0, 0, 0.3 | −0.009 | −0.016 | **+0.335** |
| turn right | 0, 0, −0.3 | −0.015 | 0.015 | **−0.277** |

The dedicated `cancel_motion` session moved **+0.351 m** in 1.52 s before the
cancel; the `cancel_turn` session turned **+0.494 rad** in 1.04 s; the
`disconnect` session moved **+0.355 m** in 1.52 s before the link was closed.

### 5.2 Invalidation / actual stop (Isaac measured body twist + sim time)

| Session / event | pre-invalidation speed | settle latency sim | settle latency wall | max vxy after settle | max \|wz\| after settle | post-invalidation nonzero targets |
|---|---|---|---|---|---|---|
| campaign_a — TTL expiry while moving | 0.259 m/s | **0.12 s** | 0.472 s | 0.0440 m/s | 0.0840 rad/s | **0** |
| campaign_a — lease expiry while moving | 0.256 m/s | **0.12 s** | 0.533 s | 0.0354 m/s | 0.0737 rad/s | **0** |
| cancel_motion — cancel while moving | 0.207 m/s | **0.08 s** | 0.308 s | 0.0398 m/s | 0.0574 rad/s | **0** |
| cancel_turn — cancel while turning | 0.186 rad/s | **0.28 s** | 1.205 s | 0.0213 m/s | 0.0806 rad/s | **0** |
| disconnect — link loss while moving | 0.299 m/s | **0.38 s** | 1.721 s | 0.0469 m/s | 0.0753 rad/s | **0** |

All required invalidations were observed once as physical zero commitments
(`server_zero_events.json`, `confirmed=true`). The pre-invalidation speed
precondition (≥0.10 m/s or ≥0.10 rad/s) rejects a blocked-robot "stop" from
counting as a moving-cancel test. No scenario used a command-zero phase
before cancel.

## 6. Acceptance matrix (REWORK-01)

| ID | Item | Status | Evidence |
|---|---|---|---|
| E1 | PR #17 merged; C01 accepted; pinned model/license preflight; verified cached asset | PASS | checkpoint/policy SHA in `server_record.json`; `asset_verification.source=verified_local_cache` with both layer hashes |
| E2 | arm/command/telemetry at native 50 Hz with one physics owner | PASS | four sessions, 1111 server steps total, owner-only tests; no server faults |
| E3 | motion signs and continuous data; yaw corrected | PASS | phase table; `continuous.jsonl` (330/72/60/41 rows); server steps |
| E4 | front camera intrinsics/extrinsics/TF; sim/wall/monotonic mapping; capture identity | PASS | actual K; frozen mount axis (1,0,0); all linked RGB SHAs match; landmark/motion/turn checks |
| E5 | actual linear+angular stop after cancel/TTL/lease/disconnect; no nonzero after invalidation; honest stop_unconfirmed | PASS | §5.2; `stop_unconfirmed` test in offline gate; all zero commits confirmed |
| E6 | cleanup verified; no leftover Isaac/Dimos process; logs retained | PASS | orchestrator: exits 0, sockets removed, no shutdown errors |
| E7 | reproducible launch/config; scope restrictions | PASS | §7; `acceptance_config.json`; scope statement |
| E8 | report/evidence complete; no Agent/VLN/training/real robot/V2/RLinf | PASS | execution report; evidence tree |

## 7. Reproducible commands

```
cd /home/zjf/workspace/dimos_ws-m3-01c02
/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python \
  artifacts/vln_m3/m3_01c_02_dimos_isaac/tools/run_integration.py \
  --out artifacts/vln_m3/m3_01c_02_dimos_isaac/run_rework01 --run-id r1
```

The orchestrator runs four fresh sessions (`campaign_a`, `cancel_motion`,
`cancel_turn`, `disconnect`), each with the `vln_isaac51` interpreter, then
recomputes `summary.json`; its exit code is nonzero unless every required
check passes. Endpoints are short `/tmp` Unix sockets (the evidence path
exceeds the AF_UNIX path limit). Logs:
`run_rework01/<session>/{server,client}/*.log`, `logs_rework01/campaign.log`,
`logs_rework01/summary_stdout.log`.

## 8. Known issues / notes

- Headless RTF ≈ 0.21 with two cameras; phases and stop windows are evaluated
  in simulation time, with wall latency reported separately.
- The room is a simple static cuboid scene for integration smoke purposes, not
  a benchmark environment.
- The orange reference box is large in the close front view; the landmark
  check uses the predeclared 60 px tolerance and the best observed error was
  45.1 px (the mask centroid is not the geometric centre of a clipped box).
- Raw per-frame captures and the local asset copy are retained on disk under
  `run_rework01/` but gitignored; selected keyframes are committed.
- M3-01C-02 does not include the Dimos Agent or a VLN policy.

## 9. Scope compliance

No training/fine-tuning, no model identity change, no vln_benchmark
self-trained model/runtime, no Dimos Agent/VLN model, no VLNVerse dataset, no
real robot, no V2, no RLinf, no PR #11/#12 changes, no branch deletion, no
merge.
