# M3-02B — Embodied observation contract and binding

- **Task**: M3-02B-OBSERVATION-CONTRACT (Issue #27)
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Branch**: `task/m3-02b-observation-contract`
- **Date**: 2026-12-03
- **Scope**: observation envelope, binding, rejection, RGB-order validation;
  one static Isaac observation capture with **no arm and no velocity command**.
  No model inference, no motion, no wire-protocol change.

## 1. Wire source availability (checked before designing the envelope)

The `dimos.isaac_go2/0.3.1` observation frame is frozen. `protocol.py` allows
exactly: `v, type, session_epoch, seq, sim_time_s, wall_time_s, backend,
health, pose, tf, rgb, calibration`. For the native backend,
`IsaacGo2ServerCore.observation()` takes `wall_time_s`/`sim_time_s` from
`NativeIsaacBackend.rgb_snapshot()` (the actual front-camera capture), and the
`rgb` payload is the same capture. On the Dimos side,
`IsaacGo2ClientCore._observation()` records the receipt clock.

| Field | Source | Notes |
|---|---|---|
| server identity | welcome frame (`server_id`) | stable per server process |
| session epoch | observation frame | resets sequence state on a new epoch |
| observation sequence | observation frame (`seq`) | increments per observation |
| camera capture time (wall) | observation `wall_time_s` | native backend sets it from `rgb_snapshot.capture_wall_s` |
| camera capture time (sim) | observation `sim_time_s` | from `rgb_snapshot.capture_sim_s` |
| camera capture sequence | **not on the wire** | envelope records `None`; the live evidence joins it offline by exact (capture wall, capture sim, sha256) to the server step record |
| server publish time | **not on the wire** | envelope records `None`; never relabelled from capture time |
| receipt wall / monotonic | client (`time.time()`, `time.monotonic_ns()`) | recorded at event parse |
| client publish wall | Dimos connection | recorded when the envelope is published |
| image bytes/hash | observation `rgb.raw` | SHA-256 over the exact RGB bytes; the envelope carries no image bytes |
| pose / TF / calibration | observation frame | bound from the same event; timestamps checked against capture sim |
| fresh / stale_s / observed_rest | observation `health` | the gate rejects `fresh=false` or excessive `stale_s` |

The wire contract was **not** modified. The envelope is a Dimos-side layer.

## 2. Atomic envelope

`dimos/simulation/isaac_go2/observation.py` defines `ObservationEnvelope` and
`ObservationGate`. One accepted observation event produces exactly one
envelope. The connection publishes the image first and then the envelope on a
new `observation: Out[ObservationEnvelope]` stream; the envelope's
`image_sha256` is the SHA-256 of the exact `Image.data.tobytes()` bytes. A
consumer binds the image by hash (not by "latest"), and the input gate refuses
an unbound image. The envelope carries no raw bytes, so it crosses the worker
boundary via the existing CBOR codec (tested round-trip).

Identity fields: `schema_version`, `envelope_id` (deterministic over server id,
epoch, seq, capture wall/sim and image hash), `server_id`, `session_epoch`,
`observation_seq`, capture/receipt/publish clocks, `armed_run_id`,
`armed_run_generation`, image geometry/format/hash/byte count, pose, TF,
calibration, health, backend labels, `capture_repeat`, `sequence_gap`.

Clock semantics recorded explicitly:

- `capture_time_source = "server_observation_wall_time_s(native_camera_capture)"`
- `publish_time_source = "unavailable_on_wire"`
- `capture_seq_source = "unavailable_on_wire"`
- `server_publish_wall_time_s = None`, `capture_seq = None` — never fabricated.
- `armed_run_id=None` means the session was not armed; `armed_run_generation`
  is the client core's counter (0 before any arm) and is not an authorization
  claim.

## 3. Acceptance and rejection

Transport gate (`ObservationGate.accept`) state: last epoch, last seq, last
image hash. Rejection reasons (explicit, recorded, never silently replaced):

`missing_rgb`, `missing_pose`, `missing_tf`, `missing_calibration`,
`missing_health`, `invalid_number`, `stale_capture`, `stale_receipt`,
`future_capture`, `duplicate_seq`, `out_of_order`, `cross_session_old`,
`image_size_mismatch`, `calibration_mismatch`, `pose_time_mismatch`,
`tf_time_mismatch`, `tf_chain_missing`, `resolution_mismatch`,
`repeated_capture`.

Input gate (`accept_for_model_input`): `stale_input`,
`repeated_capture_input`, `session_changed_input`, `image_not_bound`. It takes
the caller's current clocks and the exact image-binding result; it never
fabricates freshness or an image.

Policy details:

- A new session epoch resets the sequence/hash state and is accepted; an older
  epoch is rejected (`cross_session_old`).
- A repeated camera capture with a new observation sequence is legitimate
  (camera and observation rates differ): it is flagged `capture_repeat=True`
  and only rejected at the model-input boundary when configured to reject it.
- Missing/out-of-order/duplicate observations are never replaced by a newer
  frame.
- The required TF chain is `odom -> base_link` for every backend and
  additionally `base_link -> front_camera_optical` for the native Isaac
  backend.

## 4. Offline tests (C02 data first)

`dimos/simulation/isaac_go2/test_observation.py` — 28 tests:

- **C02 join**: all 331 `campaign_a` server observations match the client
  image records on `seq`, `rgb_sha256`, capture sim and capture wall exactly.
- **Keyframe envelope**: the committed `keyframes/campaign_a/first.png`
  decodes to the exact wire RGB bytes (its SHA-256 equals the recorded
  `rgb_sha256`); the record is observation seq 4. The envelope binds image,
  pose, TF and calibration and records `capture_seq=None`,
  `server_publish_wall_time_s=None` with the source strings.
- **RGB order**: the three fiducials (red `(3.8,-0.9,0.5)`, blue
  `(3.8,0,1.1)`, magenta `(3.8,-0.5,1.3)`) are projected through the recorded
  pose/TF/calibration; the raw RGB patch at each projection is channel-
  dominant in the expected order. This is a real check of the wire byte order,
  because the committed PNG's decoded bytes hash to the wire SHA.
- **Rejection matrix**: every reason above is exercised, including missing
  fields, stale capture, stale receipt, future capture, duplicate/out-of-order
  sequence, old epoch + new-epoch reset, image/calibration/pose/TF/time
  mismatches, missing chain, resolution mismatch, repeated capture, and the
  input-gate cases.
- **Connection integration**: the fake-backend socket loop publishes an
  envelope whose `image_sha256` equals the published `Image` bytes.
- **CBOR round-trip**: the envelope crosses the worker boundary with identity,
  pose and TF preserved and without raw image bytes.

Gates (real runs, logs in `logs/`):

| Gate | Result |
|---|---|
| `pytest dimos/simulation/isaac_go2/ -q` | **161 passed** |
| `pytest .../test_observation.py -q` | **28 passed** |
| package ruff | all checks passed |
| tools ruff | all checks passed |

## 5. One static Isaac capture (no arm, no velocity)

Command (recorded in `logs/static_capture_stdout.log`):

```
PYTHONPATH=<worktree>/dimos <dimos-venv>/python \
  artifacts/vln_m3/m3_02b_observation_contract/tools/run_static_capture.py \
  --out artifacts/.../run/static --max-observations 40 --timeout-s 120
```

Result: **PASS**, `session.json`.

- Server `server_id=470a4344cdde4a4f9286c397c0d12613`, epoch 1; server exit 0,
  socket removed.
- 40 observations received, **40 envelopes accepted, 0 rejected**, seq 0–39,
  0 sequence gaps, 0 repeated captures.
- **0 commands sent** (no arm, no renew, no stop, no velocity; nonzero
  commands 0). The client only sent `hello`.
- Capture age at receipt 7.7–16.1 ms (median 8.9 ms).
- **Color order**: all three fiducials visible and channel-dominant on each
  of the 3 saved raw frames; e.g. seq 0 projected red (230,116), blue
  (159,69), magenta (198,53).
- **Camera sequence join**: 40/40 envelopes matched the server step record by
  exact `(camera_capture_wall_s, camera_capture_sim_s, camera_sha256)`;
  camera seq values 3, 5, 7, … (50 Hz camera, 20 Hz observations). This is an
  **offline annotation** (`camera_seq_join.jsonl`), not a wire field.
- **Server observation join**: 40/40 equal on seq/hash/sim/wall/fresh.
- Session wall time 34.1 s including Isaac startup/shutdown; capture 6.3 s.

Artifacts: `run/static/server/{server_record,server_steps,server_observations}.jsonl`,
`run/static/client/{envelopes,rejections,camera_seq_join}.jsonl`,
`run/static/client/frames/` (3 raw RGB + PNG), `session.json`.

## 6. Limitations / notes

- The wire carries capture time (native backend) but **not** a camera capture
  sequence or a server publish time. The envelope records these as `None`
  with explicit sources. The live capture recovers the camera sequence only
  as an offline join annotation.
- `armed_run_id`/`armed_run_generation` were exercised only in the unarmed
  state (the authorized run sends no arm and no motion). The arm-context
  fields are pass-through receipt-time values.
- No real VLN model inference and no motion were performed. The model-input
  gate is implemented and unit-tested; the actual model adapter is M3-02C.
- The fake-backend socket test uses the fixture RGB; the native RGB order is
  proven by the C02 keyframe projection and the live static capture.
- The live run had no stale/duplicate frames (healthy stream), so the
  rejection paths are proven by the offline tests, not by inducing faults on
  the live server. Inducing protocol faults was outside this task.

## 7. Scope compliance

No wire-protocol change (`protocol.py`/`server.py` untouched), no control
policy change, no model inference, no training, no RLinf, no real robot, no
V2, no PR #11/#12 changes, no branch deletion, no merge. The only runtime
change is the Dimos-side observation envelope stream and contract module.
