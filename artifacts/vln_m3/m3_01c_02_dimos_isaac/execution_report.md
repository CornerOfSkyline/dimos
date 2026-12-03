# M3-01C-02-REWORK-02 execution report — Dimos–Isaac closed-loop closure

- **Task ID**: M3-01C-02-DIMOS-ISAAC-INTEGRATION / REWORK-02 (Issue #23)
- **PR**: #24 (same branch; starting reviewed head `f104322`)
- **Branch**: `task/m3-01c-02-dimos-isaac-integration`
- **Base**: `main` @ `efaa2214a803e94b3033554ac2a8902b95d26251`
- **Implementation SHA**: `823c1838cbdd856bb90cdeb1e6ccf8ca8cba130a`
- **Head SHA (report convention)**: `60a27d804b6e75c5f33ab0929ea94bbc5170fe04`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

All four bounded REWORK-02 corrections were implemented, tested, and
exercised in one focused live campaign of four fresh Isaac sessions
(`r2c-*`). The acceptance summary passes every predeclared criterion.

- **Offline**: 133 `isaac_go2` tests (24 native-executor tests), 7
  summarizer rule tests, 102 navigation/auth regressions; adapter and tools
  ruff clean.
- **Live**: `campaign_a` (TTL and lease expiry), `cancel_motion`, `cancel_turn`,
  `disconnect`; all client/server exits 0, sockets removed, no shutdown
  errors, no faults, no capture failures.
- **Stop semantics**: zero-commit latency 0.02–0.04 s sim; measured settle
  0.12–0.48 s sim (0.50–2.14 s wall); one already-in-flight physics step in
  the TTL scenario was reported separately and **zero new nonzero commits**
  occurred in any invalidation window.
- **Camera**: three fiducials, 66 eligible samples each, detection coverage
  1.0; median projection error 0.652–1.112 px and p95 0.790–1.285 px against
  predeclared 10/20 px limits; every linked RGB SHA matches the server.

No Dimos Agent, VLN model, VLNVerse dataset, training, real robot, V2 or
RLinf was involved.

## REWORK-02 corrections

### R2-A — accepted-command lifecycle on stop-before-commit

`NativeIsaacBackend.stop()` preserves the staged command identity and emits
exactly one `rejected/stopped_before_commit` event with commit telemetry. The
core clears the matching `_inflight` when that event is applied and sends one
terminal ACK; the zero target is still committed by the physics owner. If the
command already committed, the stop does not duplicate its terminal ACK.
Tests cover accepted→rejected with zero physical effect, no orphaned
inflight, stop-before-commit, and stop-after-commit.

### R2-B — lock-order inversion removed

The server now documents and follows **backend lock → state_lock, never the
reverse**. Zero confirmation calls `zero_snapshot()` before taking
`state_lock`; observation snapshots pose, rest, calibration and camera TF
before `state_lock`. A barrier-controlled test races zero confirmation against
a staged command's final abort check and verifies bounded termination, a
truthful stop/fault result, and no deadlock.

### R3 — invalidation vs in-flight physics vs commit

Every physical commit records command ID, seq, generation, session epoch,
commit sim/wall/monotonic time, and `new_commit`. The summarizer anchors at the
invalidation event, reports held-target (in-flight) steps separately, reports
zero-commit latency separately from settle latency, and fails on any new
nonzero commit within the declared window. In the TTL run, step sim 9.15 held
`cmd-1-403`'s previously committed `[0.3,0,0]`; it is reported as one
in-flight step, not a new commit. All other scenarios had zero in-flight
steps.

### R1 — statistically meaningful camera geometry

Three static fiducial spheres (red, blue, magenta) at known world points are
detected by stable colour blobs. The predeclared rule uses `stand`+`forward`
frames only, a 5 px safety margin, ≥20 eligible samples per marker, coverage
≥0.85, median error ≤10 px and p95 ≤20 px. Excluded frames are counted by
reason (265 phase-out-of-scope; zero missing projection, behind camera or
outside the margin).

## Offline gate

| Gate | Result | Log |
|---|---|---|
| `pytest dimos/simulation/isaac_go2/ -q` | **133 passed** | `logs_rework02/offline_gate.log` |
| summarizer rules (`tools/test_summarize_run.py`) | **7 passed** | `logs_rework02/summarizer_tests.log` |
| navigation/auth regressions | **102 passed** | `logs_rework02/regression_gate.log` |
| adapter ruff | clean | `logs_rework02/ruff_gate.log` |
| tools ruff | clean | `logs_rework02/tools_ruff_gate.log` |

## Live campaign (run `r2c`, four fresh sessions, 427.5 s wall)

All sessions: client exit 0, server exit 0, socket removed, no shutdown
errors, `faulted=false`, `capture_failures=0`.

| Session | duration | sim | samples/steps | front video | third-person |
|---|---|---|---|---|---|
| campaign_a | 89.6 s | 12.97 s | 331 / 646 | 506,952 B / 331 f | 270,192 B / 129 f |
| cancel_motion | 118.5 s | 3.17 s | 80 / 156 | 128,692 B / 80 f | 67,336 B / 31 f |
| cancel_turn | 173.9 s | 2.69 s | 65 / 132 | 125,317 B / 65 f | 58,537 B / 26 f |
| disconnect | 45.6 s | 3.65 s | 42 / 180 | 78,474 B / 42 f | 72,928 B / 36 f |

### Motion phases (campaign_a)

| Phase | command | Δx | Δy | Δyaw |
|---|---|---|---|---|
| stand | 0,0,0 | −0.006 | −0.018 | 0.022 |
| forward | 0.3,0,0 | +0.379 | 0.016 | 0.028 |
| backward | −0.2,0,0 | −0.121 | 0.001 | 0.014 |
| lateral left | 0,0.2,0 | 0.028 | +0.069 | −0.041 |
| lateral right | 0,−0.2,0 | 0.014 | −0.178 | 0.022 |
| turn left | 0,0,0.3 | −0.011 | −0.022 | +0.329 |
| turn right | 0,0,−0.3 | −0.015 | 0.017 | −0.281 |

### Invalidation → zero commit → settle

| Session / event | pre-invalidation | zero-commit latency | settle sim | settle wall | in-flight | new nonzero |
|---|---|---|---|---|---|---|
| TTL expiry | 0.253 m/s | 0.04 s | 0.12 s | 0.504 s | 1 (held) | 0 |
| lease expiry | 0.158 m/s | 0.02 s | 0.48 s | 2.14 s | 0 | 0 |
| cancel while moving | 0.297 m/s | 0.04 s | 0.40 s | 1.818 s | 0 | 0 |
| cancel while turning | 0.159 rad/s | 0.04 s | 0.28 s | 1.194 s | 0 | 0 |
| disconnect while moving | 0.305 m/s | 0.02 s | 0.36 s | 1.686 s | 0 | 0 |

### Camera geometry

| Fiducial | eligible | coverage | median px | p95 px | max px |
|---|---|---|---|---|---|
| red | 66 | 1.0 | 0.822 | 0.995 | 1.070 |
| blue | 66 | 1.0 | 0.652 | 0.790 | 0.829 |
| magenta | 66 | 1.0 | 1.112 | 1.285 | 1.364 |

Motion/turn image-change MAD 21.39 / 56.59 (threshold 3.0). The orange-box
min-error metric (best 45.4 px) is informational only.

## Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| E1 | PR #17 merged; C01 accepted; pinned model/license; verified asset | PASS | model SHA; `asset_verification` |
| E2 | arm/command/telemetry at 50 Hz with one physics owner | PASS | 1114 steps; owner/lifecycle tests; no faults |
| E3 | motion signs, continuous data, corrected yaw | PASS | phase table; `continuous.jsonl` |
| E4 | front camera intrinsics/extrinsics/TF; statistical fiducial projection; capture identity | PASS | actual K; frozen mount; 66 samples/marker, coverage 1.0, median <1.2 px, p95 <1.3 px; RGB SHAs match |
| E5 | stop lifecycle + actual linear/angular settle; no new nonzero commit after invalidation; honest unconfirmed | PASS | lifecycle/lock tests; §stop table; in-flight separated; zero events confirmed |
| E6 | cleanup verified | PASS | exits 0, sockets removed, no shutdown errors |
| E7 | reproducible launch/config; scope restrictions | PASS | command; `acceptance_config.json` SHA `89933eea…` |
| E8 | report/evidence complete; no Agent/VLN/training/real robot/V2/RLinf | PASS | this report; evidence tree |

## Evidence

- `run_rework02/summary.json`, `campaign.json`, `summary_stdout.log`
- per session: `client/{client_record.json,continuous.jsonl,images.jsonl,tf.jsonl,front_camera.mp4}`,
  `server/{server_record.json,server_steps.jsonl,server_observations.jsonl,server_zero_events.json,demo_third_person.mp4}`, logs
- `run_rework02/keyframes/` selected front/third-person frames
- `logs_rework02/{offline_gate,summarizer_tests,regression_gate,ruff_gate,tools_ruff_gate,campaign}.log`,
  `file_hashes_gate.txt`
- `docs/engineering/M3_01C_02_DIMOS_ISAAC_INTEGRATION.md`

Raw per-frame captures and the local verified asset copy are retained on
disk but gitignored; selected keyframes and both videos are committed.

## Known issues / notes

- Headless RTF ≈ 0.21; settle is judged in sim time, wall latency reported
  separately. Two sessions ran long in wall time under machine load; their
  sim-time records and acceptance are unaffected.
- Simple static room/fiducials, not a benchmark environment.
- The orange box metric is informational; acceptance uses the fiducial rule.
- No Dimos Agent or VLN policy is part of this task.

## Required user actions

- Independent review of the new head (PR #24); merge is NOT AUTHORIZED.
- No branch deletion, no PR #11/#12 changes, no V2/RLinf/real robot.

## Scope compliance

No training/fine-tuning, no model identity change, no vln_benchmark
self-trained model/runtime, no Dimos Agent/VLN model, no VLNVerse dataset,
no real robot, no V2, no RLinf, no PR #11/#12 changes, no branch deletion,
no merge.
