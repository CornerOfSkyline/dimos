# M3-01C-02-REWORK-01 execution report — Dimos–Isaac closed loop

- **Task ID**: M3-01C-02-DIMOS-ISAAC-INTEGRATION / REWORK-01 (Issue #23)
- **PR**: #24 (same branch; rework of head `4f0229c`)
- **Branch**: `task/m3-01c-02-dimos-isaac-integration`
- **Base**: `main` @ `efaa2214a803e94b3033554ac2a8902b95d26251`
- **Implementation SHA**: `cbb23ba7ad5092ef170f2e4de53272412e22a5f8`
- **Head SHA (report convention)**: `246a9f74c8a9fbaaea023fcb2aa0df2417d6575e`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

All four required REWORK-01 fixes were implemented and exercised in one
focused live campaign of three fresh authorized Isaac sessions. The
acceptance summary passes every predeclared criterion:

- 131 `isaac_go2` tests (22 native-executor tests), 102 navigation/auth
  regressions, ruff clean before the live launch.
- Three sessions: `campaign_a` (TTL expiry, lease expiry, cancel while
  moving), `cancel_turn` (cancel while turning), `disconnect` (link loss
  while moving). Client/server exit 0, sockets removed, no shutdown errors.
- Actual measured stop settle after removing authority: 0.10–0.52 s sim
  (0.47–2.46 s wall) for the campaign A scenarios, 0.26 s sim for the
  turning cancel and 0.40 s sim for the disconnect; zero post-invalidation
  nonzero targets in every case.
- Front camera: actual Isaac intrinsics, frozen base→optical mount, optical
  axis `(1,0,0)`; 422/423 frames with the reference box landmark and best
  projection error 45.0 px (60 px predeclared tolerance); motion/turn image
  change 18.96 / 54.95 (threshold 3.0). 423/423 client frames match the
  server RGB SHA256 by observation seq.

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

- Predeclared in `acceptance_config.json` (SHA `fb7c847f…`): vxy ≤ 0.05 m/s,
  |wz| ≤ 0.10 rad/s, 1.0 s sim window, 5 confirm steps, 20 s wall cap.
- Fresh sessions per scenario; no command-zero phase before cancel. Settle
  is computed from Isaac measured body twist and sim time; wall latency is
  reported separately. All zero commits are confirmed by the physics owner.

| Scenario | settle sim | settle wall | max vxy after | max \|wz\| after | post-invalidation nonzero |
|---|---|---|---|---|---|
| TTL expiry while moving | 0.12 s | 0.473 s | 0.0447 | 0.0860 | 0 |
| lease expiry while moving | 0.10 s | 0.479 s | 0.0377 | 0.0675 | 0 |
| cancel while moving | 0.52 s | 2.460 s | 0.0485 | 0.0141 | 0 |
| cancel while turning | 0.26 s | 1.176 s | 0.0117 | 0.0998 | 0 |
| disconnect while moving | 0.40 s | 1.887 s | 0.0494 | 0.0674 | 0 |

### R4 — complete records

- `server_steps.jsonl` 780/153/181 steps: pose/quaternion, measured twist,
  joint positions/velocities, requested/applied commands, commit status,
  sim and wall clocks, camera capture identity.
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

Campaign total 221.8 s; sim/wall ratio ≈ 0.21 (headless, two cameras).
All sessions: client exit 0, server exit 0, socket removed, `faulted=false`,
`capture_failures=0`, no shutdown errors.

| Session | duration | sim | samples/steps | front video | third-person |
|---|---|---|---|---|---|
| campaign_a | 106.1 s | 15.65 s | 423 / 780 | 526,710 B / 423 f | 323,044 B / 156 f |
| cancel_turn | 44.7 s | 3.11 s | 74 / 153 | 121,580 B / 74 f | 62,100 B / 30 f |
| disconnect | 71.0 s | 3.67 s | 46 / 181 | 71,822 B / 46 f | 73,042 B / 36 f |

### Motion phases (campaign_a)

| Phase | command | Δx | Δy | Δyaw |
|---|---|---|---|---|
| stand | 0,0,0 | −0.007 | −0.019 | 0.022 |
| forward | 0.3,0,0 | +0.383 | 0.018 | 0.026 |
| backward | −0.2,0,0 | −0.123 | −0.002 | 0.025 |
| lateral left | 0,0.2,0 | 0.029 | +0.071 | −0.032 |
| lateral right | 0,−0.2,0 | 0.019 | −0.179 | 0.024 |
| turn left | 0,0,0.3 | −0.011 | −0.021 | +0.317 |
| turn right | 0,0,−0.3 | −0.014 | 0.014 | −0.271 |

## Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| E1 | PR #17 merged; C01 accepted; pinned model/license; verified asset | PASS | model SHA in `server_record.json`; `asset_verification` |
| E2 | arm/command/telemetry at 50 Hz with one physics owner | PASS | 1114 server steps; owner-only tests; no faults |
| E3 | motion signs, continuous data, corrected yaw | PASS | phase table; `continuous.jsonl` |
| E4 | front camera intrinsics/extrinsics/TF; sim/wall/monotonic; capture identity | PASS | actual K; frozen mount; 423/423 SHA match; landmark/motion/turn |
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
  check uses the predeclared 60 px tolerance, best observed error 45.0 px.
- No Dimos Agent or VLN policy is part of this task.

## Required user actions

- Independent review of this new head (PR #24); merge is NOT AUTHORIZED.
- No branch deletion, no PR #11/#12 changes, no V2/RLinf/real robot.

## Scope compliance

No training/fine-tuning, no model identity change, no vln_benchmark
self-trained model/runtime, no Dimos Agent/VLN model, no VLNVerse dataset,
no real robot, no V2, no RLinf, no PR #11/#12 changes, no branch deletion,
no merge.
