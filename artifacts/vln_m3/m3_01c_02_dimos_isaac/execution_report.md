# M3-01C-02-REWORK-01 execution report — Dimos–Isaac closed loop

- **Task ID**: M3-01C-02-DIMOS-ISAAC-INTEGRATION / REWORK-01 (Issue #23)
- **PR**: #24 (same branch; rework of head `4f0229c`)
- **Branch**: `task/m3-01c-02-dimos-isaac-integration`
- **Base**: `main` @ `efaa2214a803e94b3033554ac2a8902b95d26251`
- **Implementation SHA**: `cbb23ba7ad5092ef170f2e4de53272412e22a5f8`
- **Head SHA (report convention)**: `d03d00ea240145d8fb6e92b882df84c6f6c29b7e`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

All four required REWORK-01 fixes were implemented and exercised in one
focused live campaign of four fresh authorized Isaac sessions. The
acceptance summary passes every predeclared criterion:

- 131 `isaac_go2` tests (22 native-executor tests), 102 navigation/auth
  regressions, ruff clean before the live launch.
- Sessions: `campaign_a` (TTL expiry, lease expiry), `cancel_motion` (cancel
  while moving forward in free space), `cancel_turn` (cancel while turning),
  `disconnect` (link loss while moving). Client/server exit 0, sockets
  removed, no shutdown errors, no faults, no capture failures.
- Actual measured stop settle after removing authority: 0.08–0.38 s sim
  (0.31–1.72 s wall), with pre-invalidation motion 0.207–0.299 m/s or
  0.186 rad/s; zero post-invalidation nonzero targets in every case.
- Front camera: actual Isaac intrinsics, frozen base→optical mount, optical
  axis `(1,0,0)`; 329/330 campaign-A frames with the reference box landmark
  and best projection error 45.1 px (60 px predeclared tolerance);
  motion/turn image change 18.94 / 59.36 (threshold 3.0). Every linked client
  frame matches the server RGB SHA256 by observation seq.

No Dimos Agent, VLN model, VLNVerse dataset, training, real robot, V2 or
RLinf was involved.

## REWORK-01 changes

### R1 — first-person camera

- Added `{ENV_REGEX_NS}/Robot/base/front_camera` (pos `(0.30,0,0.10)`,
  rot wxyz `(0.5,-0.5,0.5,-0.5)`, ROS convention, optical +Z along base +X).
  This is the official `color_image`; the external `(3,0,2)` camera is
  demo-only.
- Intrinsics are read from Isaac (`camera.data.intrinsic_matrices`):
  fx=fy=274.8747, cx=160, cy=120; D zeros. Base→optical TF is the first
  valid Isaac world-pose sample, frozen to the mechanical mount (no
  per-step drift).
- Native observation raises on missing/stale capture; there is no fixture
  RGB fallback and no fabricated camera TF. Capture failures were 0 in all
  sessions.

### R2 — sole physical execution authority

- Socket reader/worker only stage a bounded plain command mailbox. The Kit
  main thread performs the final generation/lease/TTL/terminal check, the
  only velocity tensor write, policy inference and exactly one `env.step`.
- Deferred `applied`/`rejected` ACKs are emitted after the physical commit.
  A stop that wins the commit lock clears the mailbox; a late nonzero
  command cannot take effect.
- Target velocity and measured velocity are separate; observed rest requires
  a zero target plus a full 0.5 s sim measured window. A blocked zero commit
  faults with `stop_unconfirmed`. Physics/observation faults stop the run.
- 22 native tests cover staging-only ingress, owner-only writes, boundary
  abort/deadline, cancel-during-inference, target/measured separation,
  observed-rest windows, camera identity and fail-closed faults.

### R3 — actual stop verification

- Predeclared in `acceptance_config.json` (SHA
  `d0f74f30db3e4c78057a5fd5a0db74482c82250afbd68abf251917b5f7f376d3`):
  vxy ≤ 0.05 m/s, |wz| ≤ 0.10 rad/s, 1.0 s sim window, 5 confirm steps, 20 s
  wall cap, and pre-invalidation motion ≥ 0.10 m/s (linear) or ≥ 0.10 rad/s
  (turn).
- Four fresh sessions; no command-zero phase before any cancel. The
  dedicated `cancel_motion` session was added because the earlier campaign's
  final approach had been blocked by the reference box; the summary now
  rejects a blocked-robot stop as a moving-cancel result. Settle is computed
  from Isaac measured body twist and sim time; wall latency is separate.

| Scenario | pre-invalidation | settle sim | settle wall | max vxy after | max \|wz\| after | post-invalidation nonzero |
|---|---|---|---|---|---|---|
| TTL expiry while moving | 0.259 m/s | 0.12 s | 0.472 s | 0.0440 | 0.0840 | 0 |
| lease expiry while moving | 0.256 m/s | 0.12 s | 0.533 s | 0.0354 | 0.0737 | 0 |
| cancel while moving | 0.207 m/s | 0.08 s | 0.308 s | 0.0398 | 0.0574 | 0 |
| cancel while turning | 0.186 rad/s | 0.28 s | 1.205 s | 0.0213 | 0.0806 | 0 |
| disconnect while moving | 0.299 m/s | 0.38 s | 1.721 s | 0.0469 | 0.0753 | 0 |

### R4 — complete records

- `server_steps.jsonl` 643/154/131/183 steps: pose/quaternion, measured
  twist, joint positions/velocities, requested/applied commands, commit
  status, sim and wall clocks, camera capture identity.
- `server_observations.jsonl` links observation seq to capture wall time and
  RGB SHA256; client `continuous.jsonl` records obs seq, capture wall,
  receipt monotonic ns, TF, commands and `ack_history`; `images.jsonl`
  records image identity and landmark projection.
- The Go2 USD is a local copy of the hash-verified cache layers (root
  `ba171c…`, meshes `290264…`); the unconditional USD-probe bypass is gone.
- `run_integration.py` returns nonzero unless every session and the summary
  pass; the report cannot turn an acceptance failure into success.

## Offline gate

| Gate | Result | Log |
|---|---|---|
| `pytest dimos/simulation/isaac_go2/ -q` | **131 passed** | `logs_rework01/offline_gate.log` |
| navigation/auth regressions | **102 passed** | `logs_rework01/regression_gate.log` |
| `ruff check dimos/simulation/isaac_go2/` | clean | `logs_rework01/ruff_gate.log` |

## Live campaign

Campaign total 217.5 s; sim/wall ratio ≈ 0.21 (headless, two cameras).
All sessions: client exit 0, server exit 0, socket removed, `faulted=false`,
`capture_failures=0`, no shutdown errors.

| Session | duration | sim | samples/steps | front video | third-person |
|---|---|---|---|---|---|
| campaign_a | 89.1 s | 12.91 s | 330 / 643 | 443,881 B / 330 f | 269,277 B / 128 f |
| cancel_motion | 41.9 s | 3.13 s | 72 / 154 | 99,810 B / 72 f | 67,785 B / 31 f |
| cancel_turn | 41.2 s | 2.67 s | 60 / 131 | 105,946 B / 60 f | 57,744 B / 26 f |
| disconnect | 45.3 s | 3.71 s | 41 / 183 | 65,519 B / 41 f | 72,662 B / 36 f |

### Motion phases (campaign_a)

| Phase | command | Δx | Δy | Δyaw |
|---|---|---|---|---|
| stand | 0,0,0 | −0.005 | −0.018 | 0.021 |
| forward | 0.3,0,0 | +0.383 | 0.018 | 0.026 |
| backward | −0.2,0,0 | −0.123 | −0.002 | 0.025 |
| lateral left | 0,0.2,0 | 0.030 | +0.072 | −0.033 |
| lateral right | 0,−0.2,0 | 0.019 | −0.181 | 0.020 |
| turn left | 0,0,0.3 | −0.009 | −0.016 | +0.335 |
| turn right | 0,0,−0.3 | −0.015 | 0.015 | −0.277 |

`cancel_motion` moved +0.351 m in 1.52 s before cancel; `cancel_turn` turned
+0.494 rad in 1.04 s; `disconnect` moved +0.355 m in 1.52 s before link
loss.

## Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| E1 | PR #17 merged; C01 accepted; pinned model/license; verified asset | PASS | model SHA in `server_record.json`; `asset_verification` |
| E2 | arm/command/telemetry at 50 Hz with one physics owner | PASS | 1111 server steps; owner-only tests; no faults |
| E3 | motion signs, continuous data, corrected yaw | PASS | phase table; `continuous.jsonl` |
| E4 | front camera intrinsics/extrinsics/TF; sim/wall/monotonic; capture identity | PASS | actual K; frozen mount; all linked SHA matches; landmark/motion/turn |
| E5 | actual linear+angular settle for cancel/TTL/lease/disconnect; no nonzero after invalidation; honest unconfirmed | PASS | stop table; `server_zero_events.json`; `stop_unconfirmed` test |
| E6 | cleanup verified | PASS | orchestrator exits/sockets; no shutdown errors |
| E7 | reproducible launch/config; scope restrictions | PASS | §commands; `acceptance_config.json`; scope statement |
| E8 | report/evidence complete; no Agent/VLN/training/real robot/V2/RLinf | PASS | this report; evidence tree |

## Evidence

- `run_rework01/summary.json`, `campaign.json`, `summary_stdout.log`
- per session: `client/{client_record.json,continuous.jsonl,images.jsonl,tf.jsonl,front_camera.mp4}`,
  `server/{server_record.json,server_steps.jsonl,server_observations.jsonl,server_zero_events.json,demo_third_person.mp4}`, logs
- `run_rework01/keyframes/` selected first/motion/turn/last front frames and
  one third-person frame per session
- `logs_rework01/{offline_gate,regression_gate,ruff_gate,campaign}.log`,
  `file_hashes_gate.txt`
- `docs/engineering/M3_01C_02_DIMOS_ISAAC_INTEGRATION.md`

Raw per-frame captures (`front_frames/`, `demo_frames/`) and the local
verified asset copy are retained under `run_rework01/` on disk but are
gitignored; selected keyframes and both videos are committed.

## Known issues / notes

- Headless RTF ≈ 0.21 with two cameras; settle is judged in sim time and
  wall latency is reported separately.
- The room is a simple static cuboid scene for integration smoke, not a
  benchmark environment.
- The reference box is large/clipped in the close front view; the landmark
  check uses the predeclared 60 px tolerance, best observed error 45.1 px.
- The earlier three-session campaign's cancel approach was blocked by the
  box; it is retained only as a local debug attempt and is superseded by the
  four-session campaign plus the pre-invalidation precondition.
- No Dimos Agent or VLN policy is part of this task.

## Required user actions

- Independent review of the new head (PR #24); merge is NOT AUTHORIZED.
- No branch deletion, no PR #11/#12 changes, no V2/RLinf/real robot.

## Scope compliance

No training/fine-tuning, no model identity change, no vln_benchmark
self-trained model/runtime, no Dimos Agent/VLN model, no VLNVerse dataset,
no real robot, no V2, no RLinf, no PR #11/#12 changes, no branch deletion,
no merge.
