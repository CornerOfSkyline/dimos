# M3-02B — Embodied observation contract and binding (REWORK-02)

- **Task**: M3-02B-OBSERVATION-CONTRACT (Issue #27; parent M3-02 Issue #25)
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Branch**: `task/m3-02b-observation-contract`
- **Reviewed head for this rework**: `b322fe80d46b133093b1c1ced21537a2d598c17e`
- **Scope**: readiness commit ordering, atomic model-input payload/binder,
  static tool acceptance and socket anomaly replay. No wire-protocol,
  server, native-backend or control-policy change; no new live run.

## 1. Wire source availability (unchanged)

The `dimos.isaac_go2/0.3.1` observation frame is frozen. The native backend
sets observation `wall_time_s`/`sim_time_s` from `rgb_snapshot()` capture
clocks; the RGB payload is the same capture. The wire has no camera capture
sequence and no server publish timestamp: both stay `None` with explicit
source strings, never fabricated. Receipt wall/monotonic is client-side.

## 2. Candidate vs accepted readiness (R1-CLOSURE)

`IsaacGo2ClientCore.on_frame(..., commit_ready=False)` stages a **candidate**
under the core lock: it records the receipt clocks, receipt-time run context,
capture clocks and TF, but does **not** set `ready_for_motion` or refresh the
valid freshness fields. `commit_observation(seq, receipt_monotonic_ns)` only
commits that exact candidate, under the same lock. A superseded candidate
returns `False` and never commits.

`IsaacGo2Connection` uses the deferred path in its reader:

1. core stages the candidate (no readiness);
2. the connection gate validates;
3. on acceptance, `commit_observation` commits readiness/freshness;
4. on rejection, `reject_observation` clears the candidate and readiness and
   never refreshes freshness;
5. a rejected event publishes no observation-derived stream and no model
   payload.

The default `commit_ready=True` keeps the core-only path compatible. Core
stale/out-of-order/future events now carry their real seq/epoch/server/wall/
receipt identity and reason; the connection records them without inventing
fields.

## 3. Atomic model-facing payload (R3-CLOSURE)

The connection now publishes `model_observation: Out[ModelObservation]` built
from the same accepted event: the accepted envelope plus the exact RGB bytes,
geometry, format, camera frame and image timestamp. Consumers do not pair
streams. The existing `color_image`/`odom`/`tf`/`camera_info` semantics are
unchanged.

`ObservationBinder` consumes that atomic payload (or an explicit-id
compatibility path where the image names its `observation_id`; hash alone is
never identity). All checks and the single consumption are performed under
one lock:

- finite clock inputs and envelope/image timestamps (`non_finite_clock`);
- live mode rejects fixture backends; replay mode is explicit;
- current server and session epoch;
- live-run mode requires explicit run id **and** generation, and they must
  match the envelope (no `None/None` authorization);
- monotonic receipt age and wall capture age/future skew;
- duplicate consumption by capture identity within documented wall/sim
  tolerances; duplicate capture envelopes are refused;
- payload hash, byte count, dimensions, `RGB` format, camera frame and image
  timestamp;
- conflicting submissions with the same envelope id are `ambiguous_binding`.

Pending payloads and consumed markers are bounded. Consumed markers are
pruned only after the declared retention window; a still-valid consumed
capture can never be re-allowed by simple eviction. A superseded candidate and
a consumed capture fail closed.

## 4. Static acceptance and socket evidence (R4-CLOSURE)

`acceptance_failures()` is the single static-capture acceptance rule. It
requires: the requested count, zero unexpected rejects, an actual
`frame_types_sent == ["hello"]` audit, and for **every** saved frame visible
red/blue/magenta positive checks and visible red/blue negative-swap failures.
All-invisible checks, missing negatives, missing audit or wrong counts cannot
pass. The preserved `run/static/` data is byte-identical; the old run predates
the sent-frame audit (recorded as a legacy limitation), and is re-verified
offline with exact joins, required `applied_command` fields (never defaulted),
zero nonzero applied targets, positive colors and recomputed swap negatives.

The anomaly socket test is a true wire path: a fake backend emits
protocol-valid observations where a same-capture identity changes bytes. The
frame travels Socket → Core → Gate → Module Out; the gate rejects the second
event (`capture_identity_mismatch`), no Out envelope/payload is published for
it, and the third valid observation is accepted.

## 5. Tests and evidence (REWORK-02)

`dimos/simulation/isaac_go2/test_observation.py` — **44 tests**, including:

- candidate/commit/reject readiness, paused-gate command interleaving with a
  recording fake transport, superseded candidate, core stale identity;
- atomic payload binder: equal-pixel distinct captures concurrently pending,
  either arrival order on the explicit-id path, cross-server same pixels/time,
  ambiguous/conflicting binding, run id+generation, `None/None`, non-finite
  clocks/timestamps, duplicate/concurrent consumption, capacity/lifecycle,
  image frame/format/timestamp checks, fixture/replay separation;
- true socket anomaly replay through Core→Gate→Out;
- preserved static evidence exact joins and positive/negative color checks.

Tool acceptance tests (`tools/test_static_capture.py`) — **5 tests** for the
false-pass conditions.

Gates (real runs, logs in `logs_rework02/`):

| Gate | Result |
|---|---|
| `pytest dimos/simulation/isaac_go2/ -q` | **177 passed** |
| observation tests | **44 passed** |
| navigation/authorization regressions | **102 passed** |
| tool acceptance tests | **5 passed** |
| package + tools ruff | all checks passed |
| static evidence offline verification | passed |
| socket anomaly replay | passed |
| readiness concurrency tests | 2 passed |

## 6. Limitations

- No new Isaac live run was performed (not authorized). The preserved static
  evidence was produced by the pre-rework tool; its data is unchanged and
  re-verified offline. The new send audit applies to future runs.
- No live arm context or real motion was exercised; fake/recorded transports
  only. No model inference.
- The wire still lacks capture sequence/server publish time; declared as
  unavailable.

## 7. Scope compliance

No `protocol.py`/`server.py`/`native_backend.py` change, no control-policy
change, no model inference, no motion, no training, no RLinf, no real robot,
no V2, no PR #11/#12 changes, no branch deletion, no merge.
