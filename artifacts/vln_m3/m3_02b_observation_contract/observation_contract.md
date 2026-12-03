# M3-02B — Embodied observation contract and binding (REWORK-01)

- **Task**: M3-02B-OBSERVATION-CONTRACT (Issue #27; parent M3-02 Issue #25)
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Branch**: `task/m3-02b-observation-contract`
- **Reviewed head for this rework**: `1f42a5b3aaa72ff682c8aba15e29398c9c29abf0`
- **Scope**: observation envelope, production gate, capture identity, atomic
  binder, rejection/negative tests, one previously authorized static capture
  (no new live run). No wire-protocol, server or control-policy change.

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
| server identity | welcome frame (`server_id`) | stable per server process; tracked separately from the integer epoch |
| session epoch | observation frame | must equal the explicitly bound welcome epoch |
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

## 2. Atomic envelope and capture identity

`dimos/simulation/isaac_go2/observation.py` (`m3_02b.observation/2`):

- One accepted event produces one `ObservationEnvelope`. It carries:
  server id, session epoch, observation seq, `capture_id`, capture wall/sim,
  receipt wall/monotonic, client publish wall, run receipt context, image
  geometry/encoding/RGB SHA-256, pose, TF, calibration, health, backend
  labels, `content_repeat`, `capture_duplicate`, `sequence_gap`.
- **Capture identity ≠ content identity.** `capture_id` is
  `(server_id, session_epoch, capture_wall, capture_sim)`. Identical RGB at a
  *different* capture identity is a real new observation (`content_repeat=true`,
  `capture_duplicate=false`). The same capture identity at a new observation
  seq is `capture_duplicate=true`; the transport accepts it (the observation
  is fresh) but the binder refuses it as a new model input.
- Same capture identity with different bytes is rejected
  (`capture_identity_mismatch`). A capture clock that moves backwards beyond
  the documented tolerance (wall 50 ms, sim 1 µs) is rejected
  (`capture_time_regression`). Sequence gaps are flagged, never hidden.
- `server_publish_wall_time_s` and `capture_seq` are `None` with explicit
  source strings; never fabricated.

## 3. Production gate (R1)

`IsaacGo2Connection.start()` installs exactly one `ObservationGate` after the
verified welcome, with the negotiated RGB dimensions and an explicit
`bind_session(server_id, session_epoch)`. An event can never reset the gate by
claiming a new epoch; only a verified re-bind does.

`_publish_observation()` runs the gate **before publishing any
observation-derived stream**. On rejection:

- no `observation` envelope is published (no partial model record);
- no `color_image`/`odom`/`tf`/`camera_info` is published for that event;
- the core's `ready_for_motion` is cleared (`note_observation_rejected`);
- the reason and counters are exposed in `status()["observation_gate"]` and
  `status()["last_observation_rejection"]`.

On acceptance, the image is published first and the envelope second; the
envelope's `image_sha256` is the hash of the published image bytes. Run/generation
context is snapshotted under the core lock (`receipt_context`) and is labelled
client receipt-time context, not capture-time authorization. Existing core
freshness/epoch/authorization protections are unchanged.

## 4. Atomic binder (R3)

`ObservationBinder` buffers images and envelopes in bounded maps (64) and
accepts either arrival order. `take(envelope_id, ...)` verifies:

- current server and session epoch; fixture backends are rejected unless
  `allow_fixture=True`;
- optional run context (`require_run_context=True`);
- monotonic receipt age (`now_monotonic_ns - receipt_monotonic_ns`) within the
  configured input age, and no monotonic rollback;
- wall capture age/future skew;
- duplicate consumption by envelope id **or** by capture identity within the
  documented wall/sim tolerances;
- exact image binding by SHA-256 plus dimensions, byte count, `RGB` format,
  camera frame id, and image timestamp equal to the capture wall time;
- `capture_duplicate` envelopes are refused as new input; `content_repeat`
  from a genuinely new capture is allowed by default (`allow_content_repeat_input`).

A consumed capture cannot be reused silently; there is no implicit retry (a
new capture is required), and every rejection carries server/epoch/seq and
envelope/capture identity where available.

## 5. Tests and evidence (REWORK-01)

`dimos/simulation/isaac_go2/test_observation.py` — **38 tests**:

- C02 replay: 331/331 server-observation ↔ client-image joins (seq/hash/sim/wall);
  keyframe envelope (seq 4) with `capture_id`, schema v2 and unavailable-field
  sources; projected-fiducial RGB positive check **and** an R/B-swap negative
  counterexample on the exact wire bytes.
- Gate: explicit session binding; cross-server same-epoch rejection; explicit
  re-bind; sequence continuity/gaps; same content/new capture accepted; same
  capture/new seq flagged; same capture/different bytes rejected; capture
  clock regression; duplicate/out-of-order; full rejection matrix; resolution
  and camera-TF requirements; repeated-content config.
- Binder: both arrival orders; duplicate consumption; capture-duplicate input;
  same content from a new capture; unbound/mismatched frame/timestamp/format;
  wrong server/epoch; fixture rejection; monotonic stale/rollback; wall
  stale/future; run-context mismatch; unknown envelope identity.
- Production path: stub-core publication (valid, invalid, gap, repeat,
  capture duplicate, no partial stream on rejection) and a **real socket**
  integration test on the actual connection module with invalid/gap/repeat/
  duplicate crafted events.
- Committed static evidence is re-verified offline: 40 requested = accepted,
  0 rejections, 0 commands, exact camera-seq/server joins, zero nonzero
  applied targets, positive color checks and an R/B-swap negative check on the
  original raw frames.
- CBOR round-trip preserves identity/capture id and carries no raw bytes.

Gates (real runs, logs in `logs_rework01/`):

| Gate | Result |
|---|---|
| `pytest dimos/simulation/isaac_go2/ -q` | **171 passed** |
| observation tests | **38 passed** |
| navigation/authorization regressions | **102 passed** |
| package ruff | all checks passed |
| tools ruff | all checks passed |
| static evidence offline verification | passed |
| socket integration test | passed |

## 6. Static capture evidence and tool rigor (R4)

The previously authorized healthy static capture (40 observations, no arm, no
velocity) is preserved **unmodified** in `run/static/`. It was produced by the
pre-rework tool (core+gate directly, not the module Out path); this limitation
is recorded. Its raw frames are re-checked offline with the tightened rules,
including the R/B-swap negative counterexample.

The static tool was tightened for any future authorized run:

- `gate.bind_session()` after the verified welcome;
- an actual frame audit (`frame_types_sent`) — only `hello` is allowed;
- acceptance requires the **requested** observation count, zero unexpected
  rejections, positive color checks and negative swap detection on every saved
  frame, exact joins, server exit 0 and socket removal.

The old `static_capture.json` does not contain the new sent-frame audit; the
old run's command state is evidenced by `commands_sent=0`, no arm/renew/stop,
and zero nonzero applied targets in the server step records. No new live
session was run (not authorized).

## 7. Scope compliance

No `protocol.py`/`server.py`/`native_backend.py` change, no control-policy
change, no model inference, no motion/nonzero velocity, no training, no
RLinf, no real robot, no V2, no PR #11/#12 changes, no branch deletion, no
merge.
