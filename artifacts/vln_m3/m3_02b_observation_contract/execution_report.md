# M3-02B-REWORK-03 execution report — Binder conflict and ledger closure

- **Task**: M3-02B-OBSERVATION-CONTRACT / REWORK-03 (Issue #27, PR #28)
- **Branch**: `task/m3-02b-observation-contract`
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Reviewed Head**: `11ad6e23458164b9b95647767ec6150137e48a5a`
- **New Implementation SHA**: `a6fc6fe87fa1608a29bc7e96b8d78dfaaf044a65`
- **New Head SHA (report convention)**: `a6fc6fe87fa1608a29bc7e96b8d78dfaaf044a65`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED
- **Authorization**: `OPERATOR_AUTHORIZED_MANUAL_REWORK`; the automatic
  trusted-reviewer identity gate remains unchanged and was not used as a pass.
- **Review**: https://github.com/CornerOfSkyline/dimos/pull/28#issuecomment-7409065852

## REWORK-03 closure matrix

| ID | Finding | Correction | Status |
|---|---|---|---|
| FIX-01 | `submit` set `existing.conflict=True` then unconditionally replaced the payload, losing the conflict; explicit paths used last-write-wins; atomic vs explicit compared only hashes. | Conflicts are sticky per observation id. Identical submissions are idempotent; a competing atomic payload with different bytes **or metadata** marks the id ambiguous, preserves the first cached payload, and cannot be cleared by later submissions. The metadata signature covers envelope fields affecting model input plus image timestamp/frame/geometry (publish wall excluded). The explicit-id path is strict (image keyed by observation id, no hash-only/last-write-wins); atomic vs explicit entries are compared on metadata. `take` rejects conflicts with `ambiguous_binding`. Live mode requires a finite image timestamp and native backend; replay is an explicit clock domain and cannot enter live-run mode; live-run requires explicit run id and generation; `None/None` is never authorization. | **PASS** |
| FIX-02 | `max_consumed` was not a hard bound; pruning used caller wall time and could free fresh records. | `max_consumed` is a hard cap. Consumption is refused with `consumed_ledger_full` when the ledger is full and no entry can safely expire. Pruning requires **both** local monotonic consumption age and observation wall age beyond retention; clock rollback or a manipulated monotonic value cannot free a still-valid capture. Duplicate detection precedes capacity; check/consume remains atomic under one lock; concurrent takes have one winner. | **PASS** |

## Targeted regression tests (requested A–H)

| Case | Test | Result |
|---|---|---|
| A identical submission idempotent | `test_binder_identical_submission_is_idempotent` | PASS |
| B same id / same RGB / different metadata sticky | `test_binder_same_id_conflicting_metadata_is_sticky` | PASS |
| C explicit-path competing/conflicting submissions | `test_binder_explicit_path_conflicts` | PASS |
| D missing live image timestamp; replay/fixture in live-run | `test_binder_live_and_replay_clock_boundaries` | PASS |
| E `max_consumed=2`, three distinct valid consumptions | `test_binder_consumed_ledger_is_hard_capped` | PASS |
| F duplicate after capacity pressure | `test_binder_ledger_pressure_does_not_resurrect_consumed` | PASS |
| G concurrent take single winner | `test_binder_concurrent_take_has_one_winner` | PASS |
| H ModelObservation CBOR preserves envelope + RGB | `test_model_observation_cbor_roundtrip_keeps_rgb_bytes` | PASS |

## Tests and gates (real executions)

| # | Check | Result | Log |
|---|---|---|---|
| 1 | `pytest dimos/simulation/isaac_go2/ -q` | **185 passed** | `logs_rework03/offline_gate.log` |
| 2 | observation contract tests | **52 passed** | `logs_rework03/observation_tests.log` |
| 3 | targeted binder tests | **11 passed** | `logs_rework03/binder_targeted.log` |
| 4 | navigation/authorization regressions | **102 passed** | `logs_rework03/regression_gate.log` |
| 5 | static tool acceptance tests | **5 passed** | `logs_rework03/tools_acceptance_tests.log` |
| 6 | package ruff | all checks passed | `logs_rework03/ruff_gate.log` |
| 7 | tools ruff | all checks passed | `logs_rework03/tools_ruff_gate.log` |
| 8 | preserved static evidence offline verification | 1 passed | `logs_rework03/static_evidence_verification.log` |
| 9 | socket anomaly replay | 1 passed | `logs_rework03/socket_anomaly_replay.log` |
| 10 | readiness concurrency | 2 passed | `logs_rework03/readiness_concurrency.log` |
| 11 | report schema validation | PASS (after report commit) | completion reply |
| 12 | real VLN model inference | **NOT_RUN** (not authorized) | — |
| 13 | new Isaac live simulation run | **NOT_RUN** (not authorized) | — |
| 14 | robot motion / nonzero velocity | **NOT_RUN** (never sent) | — |

## Frozen scope preserved

R1 candidate/commit readiness, R2 capture/content identity, the atomic
ModelObservation architecture, the static evidence and the accepted socket
anomaly path were not redesigned. `protocol.py`/`server.py`/`native_backend.py`
and the control policy are untouched. `run/static/` is unchanged.

## Evidence

- `artifacts/vln_m3/m3_02b_observation_contract/observation_contract.md`
- `artifacts/vln_m3/m3_02b_observation_contract/logs_rework03/`
- `artifacts/vln_m3/m3_02b_observation_contract/run/static/` (unchanged)
- `docs/engineering/M3_02B_OBSERVATION_CONTRACT.md`
- code: `dimos/dimos/simulation/isaac_go2/{observation.py,test_observation.py}`

## Known issues / notes

- No new Isaac live run or arm context; fake/recorded clocks and payloads only.
- Preserved static data unchanged; its pre-rework send audit remains a
  documented legacy limitation.
- Wire capture sequence/server publish time remain unavailable.
- No model inference, motion, training, RLinf, real robot, V2, PR #11/#12
  changes, branch deletion or merge.

## Required user actions

- Independent review of the new head; merge remains NOT AUTHORIZED.
- M3-02C remains separately authorized (ActiveVLN fixture inference and the
  recorded rights position).

## Scope compliance

No `protocol.py`/`server.py`/`native_backend.py` change, no control-policy
change, no model inference, no motion/nonzero velocity, no training, no
RLinf, no real robot, no V2, no PR #11/#12 changes, no branch deletion, no
merge.
