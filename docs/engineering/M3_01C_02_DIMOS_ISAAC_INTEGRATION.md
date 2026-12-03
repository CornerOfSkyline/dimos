# M3-01C-02-REWORK-03 — Dimos–Isaac closed-loop closure

- **Task**: M3-01C-02-DIMOS-ISAAC-INTEGRATION / REWORK-03 (Issue #23, PR #24)
- **Base**: `main` @ `efaa2214a803e94b3033554ac2a8902b95d26251`
- **Status**: REWORK-03 corrections complete; **operator-authorized manual
  rework** (`OPERATOR_AUTHORIZED_MANUAL_REWORK`); the automatic
  trusted-review reader remains **BLOCKED** and this is **not** an automatic
  gate pass; independent review pending; **merge NOT AUTHORIZED**.
- **Model**: NVIDIA Isaac Lab 2.3.2 RSL-RL Flat Go2 checkpoint (M3-01A2),
  NVIDIA-published, not Unitree official; checkpoint/policy hashes checked
  before load. No training, fine-tuning or model-identity change.
- **Scope**: no Dimos Agent, no VLN model, no VLNVerse dataset, no
  vln_benchmark runtime, no RLinf, no real robot, V2 OFF.

## 1. REWORK-02 corrections

| ID | Review finding | Implementation |
|---|---|---|
| R2-A | stop cleared an accepted-but-uncommitted command without a terminal rejection | `NativeIsaacBackend.stop()` now preserves the pending identity and emits exactly one `rejected/stopped_before_commit` event with commit telemetry. The core clears the matching `_inflight` when that event is applied and emits exactly one terminal ACK; no applied effect and no duplicate terminal ACK. Deterministic tests cover accepted→rejected, stop-before-commit, and stop-after-commit. |
| R2-B | lock-order inversion between `state_lock` and the native backend lock | Documented order: **backend lock → state_lock, never the reverse**. Zero confirmation takes a `zero_snapshot()` before `state_lock`; observation snapshots pose/rest/calibration/camera TF before `state_lock`. A barrier-controlled test races zero confirmation against a staged command's final abort check and proves bounded termination and truthful stop/fault behaviour. |
| R3 | stop semantics measured only from the later zero commit | Every physical commit now records command ID, seq, generation, session epoch, commit sim/wall/monotonic time, and `new_commit`. The summarizer anchors at the invalidation event, reports already-in-flight physics steps separately from new nonzero commits, reports zero-commit latency separately from settle latency, and fails if any new nonzero commit occurs within the declared invalidation window. |
| R1 | min-error camera rule allowed one good frame to pass | The scene has three static fiducials (red/blue/magenta spheres) at known world points, detected by stable colour blobs. The predeclared rule uses only `stand`/`forward` frames, requires projection inside a safety margin, and demands per-fiducial sample count, detection coverage, median error and p95 error. Excluded frames are counted by reason (phase/outside/behind/missing projection), not silently dropped. |

### 1.1 REWORK-03 corrections (operator-authorized manual rework)

| ID | Remaining review finding | Correction |
|---|---|---|
| R3-A | summarizer skipped a command committed before invalidation whose physics step completed after invalidation | The summarizer now reports three distinct categories: (a) a pre-invalidation commit whose physics step completed after invalidation, (b) a held target carried into a later step (`new_commit=false`), and (c) a genuinely new nonzero commit after invalidation. (a) and (b) are in-flight physics effects, not new commits; (c) remains 0. The summary was recomputed from the unchanged raw `r2c` JSONL. |
| R2-B | barrier test used an already-satisfied `0 >= 0` counter and a timing sleep | The test now sets a genuine pending stop (`stop_requests=1 > zero_commit_stop_request=0`), instruments `zero_snapshot()` with an Event to prove the check thread reached the snapshot attempt, asserts the zero remains unconfirmed until the real physics-owner commit, and uses no sleep as synchronization. |

The automatic `VLN_TRUSTED_REVIEWERS` reader was **not** used and remains
blocked by the operator's decision; the operator directly authorized this
manually assigned rework. No collaboration script, skill, trusted-reviewer
configuration or acceptance criterion was changed.

## 2. Execution authority, stop lifecycle and lock order

- **Ingress**: socket reader → single command worker; only `apply()` stages a
  bounded plain command mailbox (no Isaac API call).
- **Commit boundary**: the physics-owner thread takes the mailbox under the
  backend lock, performs the final authorization/generation/TTL/terminal
  check, writes `vel_command_b` only on success, and records the commit event.
- **Stop lifecycle**: a stop that wins the lock clears a staged command and
  emits its terminal `rejected` event; the zero target is committed on the
  next step. If the command already committed, only the applied event exists
  and the stop does not duplicate the terminal ACK.
- **ACks**: `accepted` at admission; `applied`/`rejected` only after the
  main-thread commit/discard. Superseded and stopped-before-commit commands
  are rejected explicitly.
- **Lock order**: backend locks before `state_lock` or not at all; a backend
  snapshot is taken before entering `state_lock`. The commit path invokes the
  core `should_abort` closure (backend → state); zero confirmation and
  observation use snapshots first.
- **Stop confirmation**: a zero is confirmed only by a real physics-owner
  commit; a blocked commit faults with `stop_unconfirmed`.
- **Link loss**: a send failure is treated as the peer gone (zero + terminal),
  not as a server fault; the server records `link_failures` and exits cleanly.
- **Fail closed**: physics/policy/termination/camera faults latch and stop
  the run.

## 3. Camera geometry evidence

- Front camera actual Isaac intrinsics: `K = [274.874725, 0, 160; 0,
  274.874725, 120; 0, 0, 1]`, D zeros; frozen base→optical mount
  `(0.3000,0,0.1000)` m, wxyz `(0.5,-0.5,0.5,-0.5)`, optical axis
  `(1.0,0,0)`.
- Fiducials (static spheres on the far wall): red `(3.8,-0.9,0.5)`, blue
  `(3.8,0,1.1)`, magenta `(3.8,-0.5,1.3)`, radius 0.08 m; RGB/HSV ranges in
  `tools/fiducials.py`.
- Predeclared rule (`acceptance_config.json`):
  phases `stand`+`forward`, 5 px safety margin, ≥20 eligible samples per
  marker, detection coverage ≥0.85, median error ≤10 px, p95 ≤20 px.
- Measured (campaign A): each marker **66 eligible samples, coverage 1.0**;
  median error red 0.822 px, blue 0.652 px, magenta 1.112 px; p95
  0.995 / 0.790 / 1.285 px. Excluded: 265 frames outside the declared
  phases; 0 missing projection, 0 outside the safety margin.
- Motion/turn image-change MAD 21.39 / 56.59 (threshold 3.0). The orange box
  min-error metric (best 45.4 px) is retained as informational only.
- Every linked client image matches the server observation RGB SHA256 by
  observation sequence; the external camera remains demo-only.

## 4. Offline gate (REWORK-03 re-run)

| Gate | Result | Log |
|---|---|---|
| `pytest dimos/simulation/isaac_go2/ -q` | **133 passed** (24 native-executor tests) | `logs_rework03/offline_gate.log` |
| summarizer rules (`tools/test_summarize_run.py`) | **8 passed** | `logs_rework03/summarizer_tests.log` |
| navigation/authorization regressions | **102 passed** | `logs_rework03/regression_gate.log` |
| adapter ruff | clean | `logs_rework03/ruff_gate.log` |
| tools ruff | clean | `logs_rework03/tools_ruff_gate.log` |

The native tests include: accepted→rejected stop lifecycle; no duplicate
terminal ACK after an applied commit; barrier-controlled lock-order race;
commit telemetry fields; in-flight/held-target separation; sole-owner writes;
fail-closed faults; observed-rest window; camera identity.

## 5. Live campaign (four fresh sessions, run id `r2c`)

Campaign total **427.5 s** (wall; the machine was loaded during two sessions);
sim/wall ratio ≈ 0.21. All sessions: client exit 0, server exit 0, socket
removed, no shutdown errors, no server faults, `capture_failures=0`.

| Session | duration | sim | samples/steps | front video | third-person |
|---|---|---|---|---|---|
| campaign_a | 89.6 s | 12.97 s | 331 / 646 | 506,952 B / 331 f | 270,192 B / 129 f |
| cancel_motion | 118.5 s | 3.17 s | 80 / 156 | 128,692 B / 80 f | 67,336 B / 31 f |
| cancel_turn | 173.9 s | 2.69 s | 65 / 132 | 125,317 B / 65 f | 58,537 B / 26 f |
| disconnect | 45.6 s | 3.65 s | 42 / 180 | 78,474 B / 42 f | 72,928 B / 36 f |

### 5.1 Motion phases (campaign_a)

| Phase | command | Δx (m) | Δy (m) | Δyaw wrapped (rad) |
|---|---|---|---|---|
| stand | 0,0,0 | −0.006 | −0.018 | 0.022 |
| forward | 0.3,0,0 | **+0.379** | 0.016 | 0.028 |
| backward | −0.2,0,0 | **−0.121** | 0.001 | 0.014 |
| lateral left | 0,0.2,0 | 0.028 | **+0.069** | −0.041 |
| lateral right | 0,−0.2,0 | 0.014 | **−0.178** | 0.022 |
| turn left | 0,0,0.3 | −0.011 | −0.022 | **+0.329** |
| turn right | 0,0,−0.3 | −0.015 | 0.017 | **−0.281** |

`cancel_motion` moved +0.363 m in 1.52 s before cancel; `cancel_turn` turned
+0.488 rad in 1.02 s; `disconnect` moved +0.345 m in 1.52 s before link loss.

### 5.2 Invalidation → commit → settle (Isaac measured twist + sim time)

| Session / event | pre-invalidation | zero-commit latency | settle latency sim | settle wall | held-target steps | pre-invalidation commit steps completed after invalidation | new nonzero commits |
|---|---|---|---|---|---|---|---|
| campaign_a — TTL | 0.253 m/s | 0.04 s | **0.12 s** | 0.504 s | 1 (`cmd-1-403`) | 0 | **0** |
| campaign_a — lease | 0.158 m/s | 0.02 s | **0.48 s** | 2.14 s | 0 | 0 | **0** |
| cancel_motion — moving | 0.297 m/s | 0.04 s | **0.40 s** | 1.818 s | 0 | 1 (`cmd-1-73`, step sim 1.89) | **0** |
| cancel_turn — turning | 0.159 rad/s | 0.04 s | **0.28 s** | 1.194 s | 0 | 1 (`cmd-1-47`, step sim 1.39) | **0** |
| disconnect — link loss | 0.305 m/s | 0.02 s | **0.36 s** | 1.686 s | 0 | 0 | **0** |

The TTL row is a held target; the cancel_motion/cancel_turn rows are targets
committed before the stop event whose `env.step()` was recorded after it.
Both are already-in-flight physical effects, not new post-invalidation
commits. `new_nonzero_commits_after_invalidation` is **0** everywhere. The
summary was recomputed from the unchanged raw `r2c` JSONL; no Isaac campaign
was rerun because no runtime logic changed.

## 6. Acceptance matrix (REWORK-03)

| ID | Item | Status | Evidence |
|---|---|---|---|
| E1 | PR #17 merged; C01 accepted; pinned model/license; verified asset | PASS | model SHA; `asset_verification` |
| E2 | arm/command/telemetry at 50 Hz with one physics owner | PASS | 1114 steps; owner-only and lifecycle tests; no faults |
| E3 | motion signs, continuous data, corrected yaw | PASS | phase table; `continuous.jsonl` (331/80/65/42); server steps |
| E4 | front camera intrinsics/extrinsics/TF; statistical fiducial projection; capture identity | PASS | actual K; frozen mount; 66 samples/marker, coverage 1.0, median <1.2 px, p95 <1.3 px; all RGB SHAs match |
| E5 | stop lifecycle + actual linear/angular settle after cancel/TTL/lease/disconnect; no new nonzero commit after invalidation; honest unconfirmed | PASS | §5.2; held-target vs pre-invalidation-commit in-flight categories; `server_zero_events.json`; lifecycle/lock tests |
| E6 | cleanup verified; no leftover process | PASS | exits 0, sockets removed, no shutdown errors; link failure recorded without fault |
| E7 | reproducible launch/config; scope restrictions | PASS | §7; `acceptance_config.json` SHA `89933eea…` |
| E8 | report/evidence complete; no Agent/VLN/training/real robot/V2/RLinf | PASS | execution report; evidence tree |

## 7. Reproducible commands

```
cd /home/zjf/workspace/dimos_ws-m3-01c02
/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python \
  artifacts/vln_m3/m3_01c_02_dimos_isaac/tools/run_integration.py \
  --out artifacts/vln_m3/m3_01c_02_dimos_isaac/run_rework02 --run-id r2c
```

Four fresh sessions (`campaign_a`, `cancel_motion`, `cancel_turn`,
`disconnect`), each with its own Isaac process and arm/lease, then the
summarizer recomputes `summary.json`; the exit code is nonzero unless every
required check passes. Logs: `run_rework02/<session>/{server,client}/*.log`,
`logs_rework02/*.log`.

## 8. Known issues / notes

- Headless RTF ≈ 0.21 with two cameras; settle uses sim time, wall latency is
  reported separately.
- The room and fiducials are simple static integration props, not a benchmark.
- The orange reference box metric is informational; the acceptance uses the
  three fiducials with the predeclared median/p95/coverage rule.
- Raw per-frame captures and the local verified asset copy are retained on
  disk but gitignored; selected keyframes and videos are committed.
- M3-01C-02 does not include the Dimos Agent or a VLN policy.
- REWORK-03 is an operator-authorized manual rework; the automatic trusted
  reviewer gate is still BLOCKED and was not used as a pass.

## 9. Scope compliance

No training/fine-tuning, no model identity change, no vln_benchmark
self-trained model/runtime, no Dimos Agent/VLN model, no VLNVerse dataset, no
real robot, no V2, no RLinf, no PR #11/#12 changes, no branch deletion, no
merge.
