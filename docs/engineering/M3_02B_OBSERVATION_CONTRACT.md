# M3-02B — Embodied observation contract and binding (REWORK-03)

- **Task**: M3-02B-OBSERVATION-CONTRACT (Issue #27; parent M3-02 Issue #25)
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Branch**: `task/m3-02b-observation-contract`
- **Status**: REVIEW_READY; merge NOT AUTHORIZED
- **Rework reviewed head**: `11ad6e23458164b9b95647767ec6150137e48a5a`

## 1. REWORK-03 corrections (bounded to the Binder)

| ID | Correction |
|---|---|
| FIX-01 | Conflict state is sticky per observation id. Identical submissions are idempotent; any competing bytes or metadata mark the id ambiguous, preserve the first cached payload, and cannot be cleared by a later submission. Signatures cover envelope metadata that affects model input plus image timestamp/frame/geometry, not just the RGB hash. The explicit-id compatibility path is strict (image keyed by observation id, no last-write-wins) and atomic-vs-explicit entries are compared on metadata. Live mode forbids fixtures, requires a finite image timestamp and the native backend; replay mode is an explicit clock domain and cannot enter live-run mode. Live-run checks require explicit run id and generation; `None/None` is never authorization. Ordinary unarmed native observations remain usable separately. |
| FIX-02 | `max_consumed` is a hard bound. Consumption is refused with `consumed_ledger_full` when the ledger is full and no entry can safely expire. Pruning requires both local monotonic consumption age and observation wall age beyond retention, so a backwards clock or a manipulated monotonic value cannot free a still-valid consumed capture. Duplicate detection precedes capacity handling; check/consume remains atomic under one lock; concurrent takes have one winner. |

## 2. Tests

`dimos/simulation/isaac_go2/test_observation.py` — **52 tests**, including 11
targeted binder cases: identical idempotency, same-id/same-RGB/different
metadata conflict stickiness, explicit-path competing submissions, missing
live image timestamp, replay/fixture in live-run, hard `max_consumed=2`
capacity with three distinct captures, duplicate-after-pressure, concurrent
take single winner, and ModelObservation CBOR round-trip with RGB bytes.

Gates: isaac_go2 **185 passed**; observation **52 passed**; targeted **11
passed**; navigation/authorization **102 passed**; tool acceptance **5
passed**; package/tools Ruff clean; static evidence, socket anomaly and
readiness tests pass. Logs: `logs_rework03/`.

## 3. Frozen scope

R1 candidate/commit readiness, R2 capture/content identity, the atomic
ModelObservation architecture, the static evidence and the accepted socket
anomaly path were not redesigned. No protocol/server/native-backend or
control-policy change; no new Isaac run; no model inference or motion.

## 4. Limitations

- No new live Isaac run or arm context; fake/recorded clocks only.
- Preserved static evidence unchanged; its legacy send-audit limitation stays
  documented.
- Wire capture sequence/server publish time remain unavailable.
- M3-02C remains separately authorized.

## 5. Scope compliance

No model inference, motion, training, RLinf, real robot, V2, PR #11/#12
changes, branch deletion or merge.
