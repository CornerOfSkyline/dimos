# M3-02B-REWORK-01 execution report — bounded observation closure

- **Task**: M3-02B-OBSERVATION-CONTRACT / REWORK-01 (Issue #27, PR #28)
- **Branch**: `task/m3-02b-observation-contract`
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Reviewed Head**: `1f42a5b3aaa72ff682c8aba15e29398c9c29abf0`
- **New Implementation SHA**: `770ba603f356a3e1dc303e26cadeddd96e788a9e`
- **New Head SHA (report convention)**: `770ba603f356a3e1dc303e26cadeddd96e788a9e`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED
- **Authorization**: `OPERATOR_AUTHORIZED_MANUAL_REWORK`; the automatic
  trusted-reviewer identity gate remains unchanged and was not used as a pass.
- **Review**: https://github.com/CornerOfSkyline/dimos/pull/28#issuecomment-7395797439

## REWORK-01 scope and result

The review's four bounded findings were closed without protocol, server,
native-backend, control-policy or live-simulation changes:

| ID | Finding | Correction | Status |
|---|---|---|---|
| R1 | Production publication bypassed the gate | `IsaacGo2Connection.start()` installs one `ObservationGate` after the verified welcome (negotiated RGB dimensions, explicit `bind_session`). `_publish_observation()` validates **before** publishing any observation-derived stream; a rejected event publishes no envelope/streams, clears motion readiness via `note_observation_rejected`, and records the reason/counters in `status()`. The run/generation context is snapshotted under the core lock and labelled client receipt context. Stub-core and real-socket tests cover invalid events, gaps, repeats, duplicate captures and no partial model record. | **PASS** |
| R2 | Capture identity was confused with content identity | `capture_id = (server, epoch, capture wall, capture sim)` is separate from the image SHA. Same pixels at a new capture are accepted as a real new observation (`content_repeat`); the same capture at a new observation seq is flagged `capture_duplicate`; the same capture with different bytes is rejected; capture-clock regression beyond 50 ms wall / 1 µs sim is rejected. Server identity is tracked separately from the integer epoch; only an explicit `bind_session()` resets state; an invalid event cannot reset valid state. No wire field is fabricated (`capture_seq`, server publish time = `None` + source). | **PASS** |
| R3 | Input gate was only a caller boolean | `ObservationBinder` buffers images/envelopes (bounded, 64) and binds the exact RGB bytes to the envelope in either arrival order. It verifies SHA-256, dimensions, byte count, `RGB` format, camera frame id, image timestamp = capture wall, monotonic receipt age (local clock), wall capture age/future skew, server/epoch, optional run context, fixture backend, duplicate consumption (envelope or capture identity within tolerance) and duplicate captures. A consumed capture cannot be silently reused; every rejection carries identity. | **PASS** |
| R4 | Static tool/evidence rigor | The tool now binds the session, audits actually sent frames (only `hello`), requires the requested sample count and zero unexpected rejects, and performs positive **and** R/B-swap negative color checks on every saved frame. The existing static raw data is preserved unmodified and re-verified offline (counts, joins, zero nonzero applied targets, positive/negative color). No new live Isaac run was performed (not authorized). | **PASS** |

## Tests and gates (real executions)

| # | Check | Result | Log |
|---|---|---|---|
| 1 | `pytest dimos/simulation/isaac_go2/ -q` | **171 passed** | `logs_rework01/offline_gate.log` |
| 2 | observation contract tests | **38 passed** | `logs_rework01/observation_tests.log` |
| 3 | navigation/authorization regressions | **102 passed** | `logs_rework01/regression_gate.log` |
| 4 | package ruff | all checks passed | `logs_rework01/ruff_gate.log` |
| 5 | tools ruff | all checks passed | `logs_rework01/tools_ruff_gate.log` |
| 6 | committed static evidence re-verification | 1 passed | `logs_rework01/static_evidence_verification.log` |
| 7 | real-socket production-path integration | 1 passed | `logs_rework01/socket_integration.log` |
| 8 | report schema validation | PASS (after report commit) | completion reply |
| 9 | real VLN model inference | **NOT_RUN** (not authorized) | — |
| 10 | Isaac live run | **NOT_RUN** (not authorized this round) | — |
| 11 | robot motion / nonzero velocity | **NOT_RUN** (never sent) | — |

## REWORK-01 test coverage highlights

- **C02 replay**: 331/331 observation ↔ image joins; keyframe envelope
  (seq 4, schema v2, `capture_id`); projected-fiducial RGB positive check and
  an R/B-swap negative counterexample on the exact wire bytes.
- **Gate**: explicit session binding; cross-server same-epoch rejection;
  explicit re-bind; gaps; same content/new capture accepted; same capture/new
  seq flagged; same capture/different bytes rejected; clock regression;
  duplicate/out-of-order; full rejection matrix; resolution/camera-TF; repeated
  content policy.
- **Binder**: both arrival orders; duplicate consumption; capture-duplicate
  input; new-capture content repeat allowed; unbound/mismatched frame/time/
  format; wrong server/epoch; fixture rejection; monotonic stale/rollback;
  wall stale/future; run-context mismatch; unknown envelope identity.
- **Production path**: stub-core publication (valid/invalid/gap/repeat/
  duplicate/no partial stream) and a real Unix-socket integration test against
  the actual `IsaacGo2Connection` module.
- **Static evidence**: 40 requested = accepted, 0 rejects, 0 commands, exact
  camera-seq and server-observation joins, zero nonzero applied targets,
  positive color checks and swap-negative checks on the preserved raw frames.
- **CBOR**: envelope crosses the worker boundary preserving identity/capture
  id and carrying no raw bytes.

## Preserved static evidence and its limitation

The previously authorized static capture (40 observations, no arm, no
velocity) remains byte-identical in `run/static/`. It was produced by the
pre-rework tool, which used `IsaacGo2ClientCore` + gate directly rather than
the module Out path. That limitation is recorded; the data is re-verified
offline with the tightened rules. The new sent-frame audit applies to future
runs; the old run's no-command state is evidenced by `commands_sent=0`, no
arm/renew/stop, and zero nonzero applied targets in the server step records.

## Evidence

- `artifacts/vln_m3/m3_02b_observation_contract/observation_contract.md`
- `artifacts/vln_m3/m3_02b_observation_contract/logs_rework01/`
- `artifacts/vln_m3/m3_02b_observation_contract/run/static/` (unchanged)
- `docs/engineering/M3_02B_OBSERVATION_CONTRACT.md`
- code: `dimos/dimos/simulation/isaac_go2/{observation.py,connection.py,test_observation.py}`

## Known issues / notes

- The v0.3.1 wire has no camera capture sequence or server publish timestamp;
  both remain `None` with explicit sources. The camera sequence in the static
  evidence is an offline join annotation only.
- No live arm context was exercised; the binder supports an explicit
  run-context requirement for M3-02C.
- The old static run was healthy; rejection/regression paths are proven by
  offline and socket tests, not by inducing live faults.
- No model inference, no motion, no training, no RLinf, no real robot, no V2,
  no PR #11/#12 changes, no branch deletion, no merge.

## Required user actions

- Independent review of the new head; merge remains NOT AUTHORIZED.
- M3-02C remains separately authorized (ActiveVLN fixture inference and the
  recorded rights position).
- M3-02D must follow the carry-forward design corrections (Isaac-specific
  micro-action executor with measured odometry; no unconditional
  `stop_movement` → terminal cancel; no blind combined-Twist decomposition).

## Scope compliance

No `protocol.py`/`server.py`/`native_backend.py` change, no control-policy
change, no model inference, no motion/nonzero velocity, no training, no
RLinf, no real robot, no V2, no PR #11/#12 changes, no branch deletion, no
merge.
