# M3-02B — Embodied observation contract and binding (REWORK-01)

- **Task**: M3-02B-OBSERVATION-CONTRACT (Issue #27; parent M3-02 Issue #25)
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Branch**: `task/m3-02b-observation-contract`
- **Status**: REVIEW_READY; merge NOT AUTHORIZED
- **Rework reviewed head**: `1f42a5b3aaa72ff682c8aba15e29398c9c29abf0`

## 1. REWORK-01 corrections

| ID | Correction |
|---|---|
| R1 | `IsaacGo2Connection` installs one `ObservationGate` after the verified welcome and validates **before** publishing observation-derived streams. Rejected events publish no envelope/streams, clear motion readiness, and expose the reason and counters in `status()`. One socket integration test and one stub-core test exercise invalid events, gaps, repeats and duplicate captures. |
| R2 | Capture identity `(server, epoch, capture wall+sim)` is now distinct from image content SHA. Same pixels at a new capture are accepted (`content_repeat`); same capture at a new seq is flagged `capture_duplicate`; same capture with different bytes is rejected; clock regression beyond 50 ms wall / 1 µs sim is rejected; server identity is tracked separately from the integer epoch; only explicit `bind_session()` resets state. |
| R3 | `ObservationBinder` atomically binds exact RGB bytes to the envelope in either arrival order. It verifies hash, dimensions, byte count, RGB format, camera frame, image timestamp, monotonic receipt age, wall capture age/future, server/epoch, run context, fixture backend, duplicate consumption and duplicate captures. A consumed capture cannot be reused. |
| R4 | The static tool now binds the session, audits actually sent frames (hello only), requires the requested sample count and zero unexpected rejects, and runs positive **and** R/B-swap negative color checks. The existing static data is preserved unmodified; it is re-verified offline, including the negative swap and exact joins. |

## 2. Behaviour

- One event → one `ObservationEnvelope` (`m3_02b.observation/2`) with server id,
  epoch, seq, `capture_id`, capture/receipt/client-publish clocks, image
  geometry/format/SHA-256, pose/TF/calibration, health, run receipt context,
  `content_repeat`, `capture_duplicate`, `sequence_gap`.
- The wire has no camera capture sequence or server publish timestamp; both
  stay `None` with explicit source strings. No fabricated fields.
- The image is published before the envelope; the envelope hash binds it. The
  binder never joins "latest" streams.
- Fixture/replay clocks are distinct from live readiness: the binder rejects
  non-`isaac` backends unless explicitly allowed for offline replay.

## 3. Evidence

- `pytest dimos/simulation/isaac_go2/ -q` → **171 passed**.
- Observation tests → **38 passed** (C02 331-record replay, keyframe envelope,
  projected RGB positive + swap negative, gate identity/session/regression
  matrix, binder arrival orders and rejections, production stub + real socket,
  committed static evidence re-verification, CBOR).
- Navigation/authorization regressions → **102 passed**.
- Package and tools Ruff clean.
- Static evidence (pre-rework run, preserved): 40/40 accepted, 0 commands,
  0 nonzero applied targets, 40/40 camera-seq and server-observation joins,
  all three fiducials channel-dominant, swap counterexample detects red/blue.
- Logs: `artifacts/vln_m3/m3_02b_observation_contract/logs_rework01/`.

## 4. Limitations

- No new Isaac live run was performed (not authorized). The old static run used
  the pre-rework tool (core+gate directly); its data is preserved and
  re-verified offline. The tightened sent-frame audit applies to future runs;
  the old run's no-command state is evidenced by client counts and zero
  nonzero applied server targets.
- `armed_run_id`/generation were not exercised live (no arm); the binder
  supports an explicit run-context requirement for M3-02C.
- The model adapter and any real inference remain M3-02C, separately
  authorized, with the ActiveVLN rights position recorded.

## 5. Scope compliance

No wire-protocol/server/native-backend or control-policy change, no model
inference, no motion, no training, no RLinf, no real robot, no V2, no
PR #11/#12 changes, no branch deletion, no merge.
