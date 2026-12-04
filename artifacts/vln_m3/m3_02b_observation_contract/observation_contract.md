# M3-02B — Embodied observation contract and binding (REWORK-03)

- **Task**: M3-02B-OBSERVATION-CONTRACT (Issue #27; parent M3-02 Issue #25)
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Branch**: `task/m3-02b-observation-contract`
- **Reviewed head for this rework**: `11ad6e23458164b9b95647767ec6150137e48a5a`
- **Scope**: ObservationBinder conflict/identity and consumed-ledger closure
  only. R1 candidate/commit readiness, R2 capture/content identity, the atomic
  ModelObservation architecture, static evidence and the accepted socket
  anomaly path are frozen; no protocol/server/native-backend/control-policy
  change and no new live run.

## 1. Frozen context

- Wire v0.3.1 is unchanged; capture wall/sim are the native camera capture
  clocks, while camera capture sequence and server publish time remain
  unavailable and recorded as `None` with explicit sources.
- The client core stages a candidate and commits readiness only after gate
  acceptance; rejected/superseded candidates never refresh freshness.
- The connection publishes the atomic `ModelObservation` (accepted envelope +
  exact RGB bytes/geometry/format/frame/timestamp) from the same event; the
  generic RGB/Odom/TF/CameraInfo streams keep their semantics.

## 2. Binder conflict and identity semantics (FIX-01)

`ObservationBinder` now treats every observation id as a **sticky conflict
domain**:

- An identical re-submission is idempotent: the first cached payload is kept
  and no conflict is raised.
- Any competing atomic payload with the same id but different bytes **or
  metadata** marks the id ambiguous. The metadata signature includes the
  envelope fields that affect model input (server/epoch/seq/capture/receipt
  clocks, pose, TF, calibration, run context, image hash/geometry/format) and
  the image timestamp/frame. `client_publish_wall_time_s` is excluded because
  it does not change the input.
- A conflicting submission never overwrites the cached valid payload; the
  conflict is sticky, so a later identical submission cannot clear it, and
  `take` rejects with `ambiguous_binding`.
- The explicit-id compatibility path is strict and fixture-oriented: an image
  is keyed by its observation id (never hash-only); a second image or envelope
  for the same id with different bytes/metadata marks a conflict and preserves
  the first value. There is no last-write-wins.
- When both the atomic payload and explicit entries exist for one id, their
  envelope and image metadata signatures are compared (not only the hash);
  disagreement is ambiguous.
- The atomic `ModelObservation` remains the formal model-input path.

Live/replay boundaries:

- `clock_domain="live"` (default) forbids `allow_fixture=True`, requires a
  finite image timestamp on the atomic payload (`missing_image_timestamp`),
  and requires the backend to be the native `isaac` source.
- `clock_domain="replay"` is the explicit recorded/fixture clock domain and
  cannot enter live-run mode (`replay_in_live_run`).
- `require_live_run=True` requires explicit run id **and** generation and
  matches them against the envelope; `None/None` is never authorization
  (`run_context_missing`).
- Ordinary unarmed native observations remain usable with
  `require_live_run=False`; they are not treated as live-run authorization.
- Live receipt freshness uses the local monotonic receipt clock; replay skips
  that cross-clock comparison and explicitly documents its replay clock.

## 3. Consumed ledger (FIX-02)

- `max_consumed` is a hard bound: a new consumption is refused with
  `consumed_ledger_full` when the ledger is full and no entry can be safely
  expired.
- Entries are pruned only when **both** the local monotonic consumption age
  and the observation wall age exceed the retention window; a backwards
  clock, a wall-fresh capture with a manipulated monotonic value, or cache
  pressure cannot free a still-valid consumed record.
- Duplicate detection runs before capacity handling, so an already-consumed
  capture is `duplicate_consumption` even under pressure.
- Check, duplicate detection, capacity decision and append happen under one
  binder lock; concurrent `take` calls have exactly one winner.
- Pending payloads and the consumed ledger remain bounded; no external cache
  framework or database is introduced.

## 4. Tests and evidence (REWORK-03)

`dimos/simulation/isaac_go2/test_observation.py` — **52 tests**, with 11
targeted binder tests covering the requested cases:

| Case | Test |
|---|---|
| A identical submission idempotent | `test_binder_identical_submission_is_idempotent` |
| B same id / same RGB / different metadata sticky | `test_binder_same_id_conflicting_metadata_is_sticky` |
| C explicit-path competing/conflicting submissions | `test_binder_explicit_path_conflicts` |
| D missing live image timestamp; replay/fixture in live-run | `test_binder_live_and_replay_clock_boundaries` |
| E max_consumed=2, three distinct valid consumptions | `test_binder_consumed_ledger_is_hard_capped` |
| F duplicate after capacity pressure | `test_binder_ledger_pressure_does_not_resurrect_consumed` |
| G concurrent take single winner | `test_binder_concurrent_take_has_one_winner` |
| H ModelObservation CBOR preserves envelope + RGB | `test_model_observation_cbor_roundtrip_keeps_rgb_bytes` |

Existing binder tests for equal-pixel distinct captures, either arrival order,
cross-server same pixels/timestamp, ambiguity, run generation, `None/None`,
non-finite clocks, duplicate consumption, capacity/lifecycle, image
frame/format/timestamp checks and fixture/replay separation remain.

Gates (real runs, logs in `logs_rework03/`):

| Gate | Result |
|---|---|
| `pytest dimos/simulation/isaac_go2/ -q` | **185 passed** |
| observation tests | **52 passed** |
| targeted binder tests | **11 passed** |
| navigation/authorization regressions | **102 passed** |
| tool acceptance tests | **5 passed** |
| package + tools ruff | all checks passed |
| static evidence offline verification | passed |
| socket anomaly replay | passed |
| readiness concurrency | 2 passed |

## 5. Limitations

- No new Isaac live run or arm context; fake/recorded clocks and payloads only.
- The preserved static evidence is unchanged and re-verified offline; its
  pre-rework send audit remains a documented legacy limitation.
- No model inference or motion; M3-02C remains separately authorized.
- Wire capture sequence/server publish time remain unavailable.

## 6. Scope compliance

No `protocol.py`/`server.py`/`native_backend.py` change, no control-policy
change, no model inference, no motion, no training, no RLinf, no real robot,
no V2, no PR #11/#12 changes, no branch deletion, no merge.
