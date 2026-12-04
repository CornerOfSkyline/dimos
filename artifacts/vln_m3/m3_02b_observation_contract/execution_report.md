# M3-02B-REWORK-02 execution report — final bounded observation closure

- **Task**: M3-02B-OBSERVATION-CONTRACT / REWORK-02 (Issue #27, PR #28)
- **Branch**: `task/m3-02b-observation-contract`
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Reviewed Head**: `b322fe80d46b133093b1c1ced21537a2d598c17e`
- **New Implementation SHA**: `a5c2173ccc48108a570fb5c461762fac8639565a`
- **New Head SHA (report convention)**: `a5c2173ccc48108a570fb5c461762fac8639565a`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED
- **Authorization**: `OPERATOR_AUTHORIZED_MANUAL_REWORK`; the automatic
  trusted-reviewer identity gate remains unchanged and was not used as a pass.
- **Review**: https://github.com/CornerOfSkyline/dimos/pull/28#issuecomment-7407614992

## REWORK-02 closure matrix

| ID | Finding | Correction | Status |
|---|---|---|---|
| R1-CLOSURE | Readiness was committed before the gate accepted the observation (TOCTOU) | The client core stages a **candidate** under its lock without setting `ready_for_motion` or refreshing freshness. `commit_observation(seq, receipt_monotonic_ns)` commits only that exact candidate; `reject_observation` clears it and readiness without refreshing freshness; a superseded candidate commits `False`. The connection uses the deferred path. Core-only `commit_ready=True` remains compatible. Core stale/out-of-order/future events keep real seq/epoch/server/clock identity and reason. A paused-gate test with a recording fake transport proves an unaccepted candidate cannot authorize a nonzero command; a valid observation still commits and authorizes through the existing path. | **PASS** |
| R3-CLOSURE | Binder bound by hash alone; image lacked observation identity; run generation unchecked; non-finite clocks; consumption not atomic | The connection publishes an atomic `ModelObservation` (accepted envelope + exact RGB bytes/geometry/format/frame/timestamp) from the same event. `ObservationBinder` consumes it (or an explicit-id explicit-image path), never hash-only. Under one lock it validates finite clocks/timestamps, live server/epoch, fixture vs replay, explicit run id **and** generation (no `None/None` authorization), monotonic/wall age, duplicate consumption/capture, conflicts, image hash/geometry/format/frame/timestamp, then consumes. Pending/consumed state is bounded; consumed markers prune only after retention, so a still-valid capture cannot be re-allowed. | **PASS** |
| R4-CLOSURE | Static tool could pass with invisible colors; no send audit; socket test used direct injection | `acceptance_failures()` requires the requested count, zero rejects, a real hello-only send audit, visible red/blue/magenta positives and visible red/blue negative swaps on every saved frame. Tool tests prove invisible/missing-audit cases fail. The preserved static data is unchanged and re-verified with exact joins and required `applied_command` fields. A true socket anomaly test replays a protocol-valid, gate-rejected (same capture identity, different bytes) event through Socket → Core → Gate → Module Out, with no Out publication and correct rejection identity. | **PASS** |

## Tests and gates (real executions)

| # | Check | Result | Log |
|---|---|---|---|
| 1 | `pytest dimos/simulation/isaac_go2/ -q` | **177 passed** | `logs_rework02/offline_gate.log` |
| 2 | observation contract tests | **44 passed** | `logs_rework02/observation_tests.log` |
| 3 | navigation/authorization regressions | **102 passed** | `logs_rework02/regression_gate.log` |
| 4 | static tool acceptance tests | **5 passed** | `logs_rework02/tools_acceptance_tests.log` |
| 5 | package ruff | all checks passed | `logs_rework02/ruff_gate.log` |
| 6 | tools ruff | all checks passed | `logs_rework02/tools_ruff_gate.log` |
| 7 | preserved static evidence offline verification | 1 passed | `logs_rework02/static_evidence_verification.log` |
| 8 | true socket anomaly replay | 1 passed | `logs_rework02/socket_anomaly_replay.log` |
| 9 | readiness concurrency (paused gate + core commit) | 2 passed | `logs_rework02/readiness_concurrency.log` |
| 10 | report schema validation | PASS (after report commit) | completion reply |
| 11 | real VLN model inference | **NOT_RUN** (not authorized) | — |
| 12 | new Isaac live simulation run | **NOT_RUN** (not authorized) | — |
| 13 | robot motion / nonzero velocity | **NOT_RUN** (never sent) | — |

## REWORK-02 test highlights

- **R1**: candidate staging/commit/reject, superseded candidate, core stale
  identity, and a paused-gate interpretation test where the command thread
  attempts a nonzero send while the gate is blocked; the fake send recorder
  stays empty until the gate accepts and `commit_observation` runs.
- **R3**: two equal-pixel observations from different captures pending
  simultaneously both bind; either explicit-path arrival order; cross-server
  same pixels/timestamp cannot bind; ambiguous/conflicting payload; run
  id+generation and `None/None`; NaN/Inf clocks and timestamps; duplicate and
  consecutive consumption; capacity/retention; image frame/format/timestamp;
  fixture vs replay; atomic payload + explicit-id paths.
- **R4**: acceptance false-pass tests (all invisible, missing audit, missing
  negative, wrong count); preserved static exact joins with required
  `applied_command`; true socket anomaly replay.

## Preserved static evidence

`run/static/` is byte-identical to the REWORK-01 evidence. It predates the
sent-frame audit; the test records that limitation and does not invent the
field. Counts, exact joins, zero nonzero applied targets and the positive +
recomputed negative color checks are re-verified offline.

## Evidence

- `artifacts/vln_m3/m3_02b_observation_contract/observation_contract.md`
- `artifacts/vln_m3/m3_02b_observation_contract/logs_rework02/`
- `artifacts/vln_m3/m3_02b_observation_contract/run/static/` (unchanged)
- `docs/engineering/M3_02B_OBSERVATION_CONTRACT.md`
- code: `dimos/dimos/simulation/isaac_go2/{observation.py,connection.py,test_observation.py}`
- tools: `artifacts/vln_m3/m3_02b_observation_contract/tools/{static_capture.py,test_static_capture.py}`

## Known issues / notes

- The v0.3.1 wire has no camera capture sequence or server publish timestamp;
  both remain `None` with explicit sources.
- No new live Isaac run or arm context; fake/recorded transports only.
- No model inference, motion, training, RLinf, real robot, V2, PR #11/#12
  changes, branch deletion or merge.

## Required user actions

- Independent review of the new head; merge remains NOT AUTHORIZED.
- M3-02C remains separately authorized (ActiveVLN fixture inference and the
  recorded rights position).
- M3-02D must follow the review carry-forward corrections.

## Scope compliance

No `protocol.py`/`server.py`/`native_backend.py` change, no control-policy
change, no model inference, no motion/nonzero velocity, no training, no
RLinf, no real robot, no V2, no PR #11/#12 changes, no branch deletion, no
merge.
