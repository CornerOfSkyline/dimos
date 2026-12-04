# M3-02B — Embodied observation contract and binding (REWORK-02)

- **Task**: M3-02B-OBSERVATION-CONTRACT (Issue #27; parent M3-02 Issue #25)
- **Base**: `main` @ `a5ab36117abeaecfb72f265b8cef1abdb4950cb0`
- **Branch**: `task/m3-02b-observation-contract`
- **Status**: REVIEW_READY; merge NOT AUTHORIZED
- **Rework reviewed head**: `b322fe80d46b133093b1c1ced21537a2d598c17e`

## 1. REWORK-02 corrections

| ID | Correction |
|---|---|
| R1-CLOSURE | Core stages a **candidate** observation under its lock without setting readiness/freshness; `commit_observation` commits only that exact candidate after the gate accepts it; `reject_observation` clears the candidate and readiness without refreshing freshness. The connection uses the deferred path; the core-only default stays compatible. A paused-gate concurrency test with a recording fake transport proves an unaccepted candidate cannot authorize a nonzero command. Core stale events now keep their real seq/epoch/server/clock identity and reason. |
| R3-CLOSURE | The connection publishes an atomic `ModelObservation` (accepted envelope + exact RGB bytes/geometry/format/frame/timestamp); the binder consumes that payload (or an explicit-id explicit image path), never hash-only. It validates finite clocks, live server/epoch, fixture vs replay, explicit run id **and** generation, monotonic/wall freshness, duplicate consumption, duplicate captures, conflicts, image hash/geometry/format/frame/timestamp, and performs check-and-consume under one lock. Pending/consumed state is bounded; consumed markers prune only after retention. |
| R4-CLOSURE | `acceptance_failures()` requires the requested count, zero rejects, a real hello-only send audit, visible red/blue/magenta positives and visible red/blue negative swaps on every saved frame. Tool tests prove invisible/missing-audit cases fail. The preserved static data is unchanged and re-verified with exact joins and required `applied_command` fields. A true socket anomaly test replays a gate-rejected but protocol-valid event through Socket → Core → Gate → Out. |

## 2. Behaviour

- One accepted event → one `ObservationEnvelope` (`m3_02b.observation/2`) plus
  one `ModelObservation` payload. The envelope carries server/epoch/seq,
  `capture_id` (capture identity), capture/receipt/client-publish clocks,
  image hash, pose/TF/calibration, health, receipt-time run context,
  `content_repeat`, `capture_duplicate`, `sequence_gap`.
- Capture identity is separate from image content; identical pixels at a new
  capture are a real new observation, while the same capture at a new seq is
  refused as a new model input.
- Missing wire fields (camera capture sequence, server publish time) stay
  `None` with explicit sources.
- Fixture/replay clocks are explicitly separated from live readiness; live
  bindings require run id and generation.

## 3. Evidence

- `pytest dimos/simulation/isaac_go2/ -q` → **177 passed**.
- Observation tests → **44 passed**.
- Navigation/authorization regressions → **102 passed**.
- Tool acceptance tests → **5 passed**.
- Package/tools Ruff clean; static evidence and socket anomaly tests pass;
  readiness concurrency tests pass.
- Logs: `artifacts/vln_m3/m3_02b_observation_contract/logs_rework02/`.

## 4. Limitations

- No new Isaac live run (not authorized); the preserved static run predates
  the send audit and is re-verified offline.
- No live arm context or real motion; fake/recorded transports only.
- No model inference; M3-02C remains separately authorized.

## 5. Scope compliance

No wire-protocol/server/native-backend or control-policy change, no model
inference, no motion, no training, no RLinf, no real robot, no V2, no
PR #11/#12 changes, no branch deletion, no merge.
