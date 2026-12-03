# M3-02B execution report — atomic observation envelope and binding

- **Task**: M3-02B-OBSERVATION-CONTRACT (Issue #27; parent M3-02 Issue #25)
- **PR**: #28 (https://github.com/CornerOfSkyline/dimos/pull/28)
- **Branch**: `task/m3-02b-observation-contract`
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0` (PR #26 merge)
- **Implementation SHA**: `735518e45d279c65af60cd607228da1f522a237a`
- **Head SHA (report convention)**: `735518e45d279c65af60cd607228da1f522a237a`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED
- **Authorization**: operator instruction of 2026-12-03 authorized M3-02B on
  the post-merge main, with one static Isaac observation capture allowed and
  **no nonzero velocity command**. Issue #27 was created as a standard task
  issue and `start_task.py 27` prepared the branch; no manual bypass was
  needed this time.

## Outcome

M3-02B delivered the embodied observation contract and binding:

1. `dimos/simulation/isaac_go2/observation.py` — `ObservationEnvelope`,
   `ObservationGate` and the input gate. One accepted server event produces
   one atomic envelope; no joining of latest independent streams.
2. `connection.py` — publishes `observation: Out[ObservationEnvelope]` from
   the same event as `color_image`/`odom`/`tf`/`camera_info`, after the image.
   The envelope carries the exact image SHA-256, so consumers bind the image
   by content.
3. Rejection of missing, stale, duplicate, out-of-order, cross-session and
   mismatched observations with explicit reasons; the input gate additionally
   rejects stale, repeated, session-changed and unbound images.
4. RGB channel order verified offline (C02 keyframe + projected fiducials)
   and live (three static frames, all three fiducials channel-dominant).
5. Offline tests use the committed C02 campaign records first: all 331
   `campaign_a` observations join the client images exactly; the keyframe
   (observation seq 4) builds a complete envelope.
6. One static Isaac capture (no arm, no velocity): 40/40 envelopes, 0
   rejections, 0 commands, 40/40 server observation joins, 40/40 camera-seq
   offline joins, server exit 0, socket removed.

The `dimos.isaac_go2/0.3.1` wire contract and the server/native backend were
not modified. The wire has no camera capture sequence or server publish
timestamp; the envelope records both as `None` with explicit source strings
and never relabels capture time.

## Source availability (verified before implementation)

| Field | Wire source | Envelope |
|---|---|---|
| server identity | welcome `server_id` | preserved |
| session epoch / observation seq | observation frame | preserved |
| camera capture wall/sim | observation `wall_time_s`/`sim_time_s` (native backend sets from `rgb_snapshot`) | preserved as capture clocks |
| camera capture sequence | **absent on wire** | `None` + `capture_seq_source` |
| server publish wall | **absent on wire** | `None` + `publish_time_source` |
| receipt wall / monotonic | client | preserved |
| client publish wall | Dimos connection | preserved |
| RGB bytes/hash | observation `rgb.raw` | SHA-256; no bytes in envelope |
| pose / TF / calibration | observation frame | bound, timestamp-checked |
| fresh / stale_s / observed_rest | observation `health` | preserved and gated |

## Acceptance matrix (Issue #27)

| ID | Condition | Status | Evidence |
|---|---|---|---|
| B1 | One record per accepted event; coherent envelope | **PASS** | `observation.py`; 28 tests; live 40/40 |
| B2 | server/session/seq, capture wall+sim, wall, monotonic receipt preserved; capture time not relabelled | **PASS** | envelope fields + source strings; live samples |
| B3 | RGB/hash, pose, TF, CameraInfo bound from the same event | **PASS** | keyframe envelope + live server-observation join 40/40 |
| B4 | RGB channel order verified; wrong order fails closed | **PASS** | C02 projected-fiducial test; live color checks; unit test |
| B5 | missing/stale/duplicate/out-of-order/cross-session/mismatched rejected | **PASS** | rejection matrix test (transport + input) |
| B6 | stable traceable observation interface for future model input | **PASS** | envelope + observation stream + input gate + CBOR round-trip |
| B7 | offline tests use C02 data first | **PASS** | 331/331 join; keyframe seq 4 |
| B8 | at most one static Isaac capture; no nonzero velocity; clean shutdown; validated | **PASS** | `run/static/session.json`, 0 commands, exit 0 |
| B9 | no protocol/control change, no model inference, scope guardrails | **PASS** | diff list; report |

## Tests and checks (real executions)

| # | Check | Command | Result | Log |
|---|---|---|---|---|
| 1 | isaac_go2 offline gate (existing + new) | `pytest dimos/simulation/isaac_go2/ -q` | **161 passed** | `logs/offline_gate.log` |
| 2 | observation contract tests | `pytest .../test_observation.py -q` | **28 passed** | `logs/observation_tests.log` |
| 3 | package ruff | `ruff check dimos/simulation/isaac_go2/` | all checks passed | `logs/ruff.log` |
| 4 | tools ruff | `ruff check .` in the evidence tools | all checks passed | `logs/tools_ruff.log` |
| 5 | one static Isaac capture | `run_static_capture.py --max-observations 40` | **PASS** (exit 0) | `logs/static_capture_stdout.log`, `run/static/session.json` |
| 6 | report schema validation | `validate_report.py` | PASS (run after the report commit) | completion reply |
| 7 | real VLN model inference | — | **NOT_RUN** (not authorized) | — |
| 8 | robot motion / nonzero command | — | **NOT_RUN** (not authorized; never sent) | — |

## Static capture details (`run/static/session.json`)

- server id `470a4344cdde4a4f9286c397c0d12613`, epoch 1; server exit 0,
  socket removed, session 34.1 s (including Isaac start/stop), capture 6.3 s.
- 40 observations received; **40 envelopes accepted; 0 rejected**; seq 0–39;
  0 gaps; 0 repeated captures.
- **0 commands sent**, 0 nonzero; no arm, renew or stop; only `hello`.
- Capture age at receipt 7.7–16.1 ms (median 8.9 ms).
- 3 saved raw RGB frames; all three fiducials visible and channel-dominant
  in each (red 230,116; blue 159,69; magenta 198,53 at seq 0).
- Camera-seq offline join 40/40 by exact `(capture wall, capture sim, sha256)`;
  camera seq 3,5,7,… (50 Hz camera vs 20 Hz observation).
- Server observation join 40/40 on seq/hash/sim/wall/fresh.
- The 40 `envelopes.jsonl` records carry `capture_seq=null` and
  `server_publish_wall_time_s=null` throughout; no fabricated clock.

## Evidence

- `artifacts/vln_m3/m3_02b_observation_contract/observation_contract.md`
- `artifacts/vln_m3/m3_02b_observation_contract/logs/`
- `artifacts/vln_m3/m3_02b_observation_contract/run/static/`
- `docs/engineering/M3_02B_OBSERVATION_CONTRACT.md`
- code: `dimos/dimos/simulation/isaac_go2/{observation.py,connection.py,test_observation.py}`

## Known issues / notes

- The v0.3.1 wire has no camera capture sequence and no server publish time.
  They are recorded as unavailable; the camera sequence in the live evidence
  is an offline join annotation only. The wire contract was not expanded.
- `armed_run_id=None` in the authorized run (no arm). The arm/generation
  context fields are pass-through receipt-time values; they were not
  exercised live because arm is motion authorization and was not authorized.
- The live run was healthy (no stale/duplicate/out-of-order frames), so those
  rejection paths are proven by the offline tests rather than induced on the
  live server. Inducing wire faults was outside scope.
- The fake-backend socket test uses the fixture RGB; native RGB order is
  proven by the C02 keyframe projection and the live static capture.
- No model inference, no motion, no training, no RLinf, no real robot, no V2,
  no PR #11/#12 changes, no branch deletion, no merge.

## Required user actions

- Independent review of the M3-02B PR; merge remains NOT AUTHORIZED.
- Authorize M3-02C (model adapter / isolated inference) separately; the
  ActiveVLN rights position remains a precondition.
- M3-02D must use the carry-forward design corrections (Isaac-specific
  micro-action executor with measured odometry; no unconditional
  `stop_movement` → terminal cancel; no blind combined-Twist decomposition).

## Scope compliance

No wire-protocol or control-policy change, no model inference, no training,
no RLinf, no real robot, no V2, no PR #11/#12 changes, no branch deletion,
no merge. The static capture sent no arm/renew/stop/velocity command.
