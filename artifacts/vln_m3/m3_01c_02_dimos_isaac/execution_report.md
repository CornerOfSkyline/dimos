# M3-01C-02-REWORK-03 execution report — bounded manual closure

- **Task ID**: M3-01C-02-DIMOS-ISAAC-INTEGRATION / REWORK-03 (Issue #23)
- **PR**: #24 (same branch; reviewed starting head `ce35d6d`)
- **Branch**: `task/m3-01c-02-dimos-isaac-integration`
- **Base**: `main` @ `efaa2214a803e94b3033554ac2a8902b95d26251`
- **Implementation SHA**: `a8bdfb8f933ce47ab75dfc679643d24996bad5c9`
- **Head SHA (report convention)**: `5f06e1f47cc3a00281b30a184e308e30cd9ea139`
- **Execution Status**: **REVIEW_READY**
- **Authorization**: `OPERATOR_AUTHORIZED_MANUAL_REWORK` — this revision was
  authorized directly by the operator. The automatic trusted-review reader
  remains **BLOCKED** by the operator's decision and was **not** used as a
  pass; this report does not claim the automatic gate passed.
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

The two remaining REWORK-02 review findings were corrected without changing
runtime logic:

- **R3-A**: the summarizer now reports three distinct post-invalidation
  categories: (a) a target committed before invalidation whose physics step
  completed after it, (b) a held target carried into a later step
  (`new_commit=false`), and (c) a genuinely new nonzero commit. (a) and (b)
  are disclosed as in-flight physics effects; (c) remains 0.
- **R2-B**: the lock-order regression test now uses a genuine pending stop
  (`stop_requests > zero_commit_stop_request`), a `zero_snapshot()` Event
  barrier, and asserts the zero remains unconfirmed until the real
  physics-owner commit. No timing sleep is used as synchronization.

The existing `r2c` raw Isaac JSONL was re-summarized; **no Isaac campaign was
rerun** because no runtime code changed. All offline gates pass.

## REWORK-03 corrections

### R3-A — every in-flight physics step is reported

`_settle` now scans from the invalidation event and classifies:

1. `held_target` — `new_commit=false`, nonzero applied target.
2. `pre_invalidation_commit_completed_after_invalidation` — `new_commit=true`,
   `commit_monotonic_s < invalidation.monotonic_s`, `step.sim_time_s >
   invalidation.sim_time_s`, nonzero applied target.
3. `new_nonzero_commit_after_invalidation` — `new_commit=true`, commit time
   at/after invalidation, nonzero applied target. Acceptance requires zero.

Recomputed from the unchanged raw records:

| Session / event | held-target | pre-invalidation commit completed after | new nonzero | settle sim |
|---|---|---|---|---|
| campaign_a — TTL | 1 (`cmd-1-403`, step sim 9.15) | 0 | 0 | 0.12 s |
| campaign_a — lease | 0 | 0 | 0 | 0.48 s |
| cancel_motion | 0 | 1 (`cmd-1-73`, step sim 1.89) | 0 | 0.40 s |
| cancel_turn | 0 | 1 (`cmd-1-47`, step sim 1.39) | 0 | 0.28 s |
| disconnect | 0 | 0 | 0 | 0.36 s |

The `cancel_motion` and `cancel_turn` rows are exactly the two cases the
review identified. They are **not** new command commits.

A regression test covers `new_commit=true` + applied nonzero +
`commit_monotonic_s < invalidation.monotonic_s` + `step.sim_time_s >
invalidation.sim_time_s`; the existing tests cover held targets and genuine
new commits.

### R2-B — deterministic lock-order regression test

`test_zero_confirmation_lock_order_barrier` now:

- sets up a genuine pending stop: `stop_requests=1`,
  `zero_commit_stop_request=0`;
- wraps `zero_snapshot()` with an Event that fires before the backend lock is
  taken, proving the check thread reached the snapshot attempt;
- holds the commit thread in `should_abort` until that event, so there is no
  timing-based synchronization;
- asserts the zero remains unconfirmed while the commit counter is behind;
- performs the real physics-owner zero commit and asserts confirmation only
  then;
- asserts both threads terminate, no deadlock, no fault, and no false
  confirmation.

## Offline gate (REWORK-03 re-run)

| Gate | Result | Log |
|---|---|---|
| `pytest dimos/simulation/isaac_go2/ -q` | **133 passed** (24 native) | `logs_rework03/offline_gate.log` |
| summarizer tests | **8 passed** | `logs_rework03/summarizer_tests.log` |
| navigation/auth regressions | **102 passed** | `logs_rework03/regression_gate.log` |
| adapter ruff | clean | `logs_rework03/ruff_gate.log` |
| tools ruff | clean | `logs_rework03/tools_ruff_gate.log` |

## Summary recomputation (existing raw data)

```
python tools/summarize_run.py \
  --out run_rework02 \
  --acceptance acceptance_config.json \
  --summary run_rework02/summary.json
```

Exit 0; `acceptance_passed=true`; log `logs_rework03/summary_recompute.log`.
The committed `r2c` campaign (2026-12-03T10:18–10:25Z) is unchanged. Its
per-session stop/settle latencies and camera metrics remain as reported in
REWORK-02; only the in-flight classification fields were recomputed.

- TTL: 0.253 m/s pre, zero commit 0.04 s, settle 0.12 s sim / 0.504 s wall.
- lease: 0.158 m/s, 0.02 s, 0.48 s / 2.14 s.
- cancel_motion: 0.297 m/s, 0.04 s, 0.40 s / 1.818 s.
- cancel_turn: 0.159 rad/s, 0.04 s, 0.28 s / 1.194 s.
- disconnect: 0.305 m/s, 0.02 s, 0.36 s / 1.686 s.
- Fiducials: 66 samples each, coverage 1.0, median 0.652–1.112 px, p95
  0.790–1.285 px (limits 10/20 px).

## Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| E1 | PR #17 merged; C01 accepted; pinned model/license; verified asset | PASS | unchanged campaign records |
| E2 | arm/command/telemetry at 50 Hz with one physics owner | PASS | unchanged r2c; owner/lifecycle tests |
| E3 | motion signs, continuous data, corrected yaw | PASS | unchanged phase/continuous records |
| E4 | front camera intrinsics/extrinsics/TF; statistical fiducial projection; identity | PASS | unchanged r2c geometry and RGB hashes |
| E5 | stop lifecycle + actual settle; no new nonzero commit after invalidation; honest unconfirmed | PASS | R3-A categories; new nonzero 0; R2-B deterministic test |
| E6 | cleanup verified | PASS | unchanged r2c exits/sockets |
| E7 | reproducible launch/config; scope restrictions | PASS | acceptance config unchanged; commands above |
| E8 | report/evidence complete; no Agent/VLN/training/real robot/V2/RLinf | PASS | this report; evidence tree |

## Evidence

- `run_rework02/summary.json` (recomputed), `campaign.json` (unchanged),
  `summary_stdout.log` (original)
- `logs_rework03/{offline_gate,summarizer_tests,regression_gate,ruff_gate,tools_ruff_gate,summary_recompute}.log`,
  `file_hashes_gate.txt`
- unchanged r2c session records/videos/keyframes under `run_rework02/`
- `docs/engineering/M3_01C_02_DIMOS_ISAAC_INTEGRATION.md`

## Known issues / notes

- The automatic trusted-review reader remains BLOCKED; this revision is a
  manual operator-authorized rework, not an automatic gate pass.
- No Isaac campaign rerun; summary was recomputed from committed raw JSONL
  because the corrections are summarizer/test/report only.
- Headless RTF ≈ 0.21; settle uses sim time with wall latency reported
  separately.
- Simple static room/fiducials, not a benchmark environment.
- No Dimos Agent or VLN policy is part of this task.

## Required user actions

- Independent review of the new head (PR #24); merge remains NOT AUTHORIZED.
- No branch deletion, no PR #11/#12 changes, no V2/RLinf/real robot.

## Scope compliance

No training/fine-tuning, no model identity change, no vln_benchmark
self-trained model/runtime, no Dimos Agent/VLN model, no VLNVerse dataset,
no real robot, no V2, no RLinf, no PR #11/#12 changes, no branch deletion,
no merge. No collaboration script, skill, trusted-reviewer configuration or
acceptance criterion was modified.
