# M3-02B — Embodied observation contract and binding (Isaac)

- **Task**: M3-02B-OBSERVATION-CONTRACT (Issue #27; parent M3-02 Issue #25)
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Branch**: `task/m3-02b-observation-contract`
- **Status**: REVIEW_READY; merge NOT AUTHORIZED
- **Scope**: observation envelope/binding/rejection, C02 offline tests, one
  static Isaac capture with no arm and no velocity command. No model
  inference, no motion, no wire-protocol change.

## 1. What was implemented

`dimos/simulation/isaac_go2/observation.py`:

- `ObservationEnvelope` — one atomic record per accepted server observation
  event: server id, session epoch, observation sequence, camera capture
  wall/sim time, receipt wall/monotonic time, client publish wall time, image
  geometry/encoding/RGB SHA-256, pose, TF, calibration, health, backend
  labels, run context, repeated-capture and sequence-gap flags. Deterministic
  `envelope_id`. No raw image bytes (the image is bound by hash).
- `ObservationGate` — transport state machine (epoch/seq/hash continuity) and
  input gate (`accept_for_model_input`) with explicit rejection reasons. It
  never fabricates a fresh frame or silently falls back to a newer one.
- Honest source availability: the v0.3.1 wire carries capture wall/sim time
  (native backend) but **not** a camera capture sequence or a server publish
  timestamp; those fields are `None` with explicit source strings.

`dimos/simulation/isaac_go2/connection.py`:

- publishes `observation: Out[ObservationEnvelope]` from the same event that
  publishes `color_image`/`odom`/`tf`/`camera_info`, after the image; the
  envelope's `image_sha256` is the hash of the published image bytes. A
  consumer binds the image by hash, not by latest-stream ordering.
- the client core event now carries `session_epoch`, `fresh`, `stale_s`,
  `backend_kind`, `backend_simulated` and `receipt_wall_s` (Dimos-side only;
  no wire change).

## 2. Rejection coverage

Transport: missing RGB/pose/TF/calibration/health, invalid numbers, stale
capture, stale receipt, future capture, duplicate sequence, out-of-order,
older session epoch, image-size/calibration/pose-time/TF-time/TF-chain/
resolution mismatches, repeated capture.

Input: stale input, repeated capture at input, session change, unbound image.

A new epoch resets sequence state and is accepted; an older epoch is rejected.
A repeated camera capture with a new observation sequence is flagged, not
silently treated as independent, and is rejected only at the model-input
boundary when configured.

## 3. Evidence

- Offline: `test_observation.py` (28 tests), including the C02 331-record
  exact join, the keyframe envelope (seq 4), the projected-fiducial RGB-order
  check on the exact wire bytes, the full rejection matrix, the connection
  envelope publication, and the CBOR worker-boundary round-trip.
- Gates: `pytest dimos/simulation/isaac_go2/ -q` → **161 passed**; observation
  tests → **28 passed**; package and tools ruff clean.
- Live: one static Isaac session, no arm/no velocity. 40 observations,
  **40 envelopes accepted, 0 rejected**, 0 commands, capture age 7.7–16.1 ms,
  all three fiducials channel-dominant on 3 saved frames, 40/40 camera-seq
  offline join and 40/40 server-observation join, server exit 0, socket
  removed.
- Details: `artifacts/vln_m3/m3_02b_observation_contract/observation_contract.md`
  and `run/static/session.json`.

## 4. Carry-forward constraints (unchanged)

- No blind alternating combined-Twist decomposition; M3-02D will use an
  opt-in Isaac-specific micro-action executor with measured odometry feedback.
- `MovementManager._on_teleop` emits `stop_movement` for every
  `tele_cmd_vel`; it must not be wired to an unconditional terminal Isaac
  cancel. Ordinary nonzero/zero PD cycles are not terminal cancels.
- ActiveVLN only; StreamVLN deferred. No model calls without separate
  authorization and a recorded rights/license position.

## 5. Scope compliance

No wire-protocol or control-policy change, no model inference, no training,
no RLinf, no real robot, no V2, no PR #11/#12 changes, no branch deletion, no
merge. The live capture sent no arm/renew/stop/velocity command.
