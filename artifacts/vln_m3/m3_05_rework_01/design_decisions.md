# M3-05-REWORK-01 — Design Decisions

Implementation: `086f685e927c8c42d168f51acc9e171241baf5f7`.
Review baseline: `d25907cbea5d1d12831f2d5244b04a4b5348e065` (PR #34).
All changes are confined to the M3-05 native skill/reference world,
token-scoped capability registry/MCP stop integration, their tests and
M3-05 architecture/runbook documentation. No upstream sync, V2/RLInf,
real robot, GPU simulator or model-weight change is included.

## D1. Recovery observation binding is strict and fail-closed

**Decision.** A recovery plan is bound to the exact current observation
identity in addition to run ID, world/map revision and start pose. A plan is
issued only when the world reports a current observation. Missing current
observation returns `OBSERVATION_UNAVAILABLE`; a changed or empty observation
returns `STALE_OBSERVATION`; reusing an existing plan requires map, pose and
observation identity to match; issuing a new plan invalidates the previous
plan ID for that run.

**Why.** The review found that `observation_id` was recorded but not
validated, allowing recovery motion based on an observation that no longer
described the scene. Pose-only or map-only binding would silently weaken the
observation contract, so both reuse and execution enforce exact identity.

**Trade-off / usability limitation requiring separate approval.**
`ReferenceWorld` publishes RGB continuously at roughly 50 Hz and every
capture receives a new `capture_id`. Strict equality therefore means a
plan's observation window is only one frame unless the agent obtains and
executes the plan within the same stable observation snapshot. In an
agent turn-based call sequence with two separate RPCs, a continuous stream
can invalidate a plan between `get_vln_recovery_options` and
`execute_vln_recovery_option`. The implementation intentionally does not
pause the stream or weaken to pose-only: the tests keep the continuous
capture producer active, demonstrate controlled fresh-plan success by
serializing plan and execution against the world lock for one observation
snapshot, and separately demonstrate that a real background capture tick
invalidates an earlier plan. A future approved design could add an explicit
action-scoped observation snapshot/token or a bounded observation-pin RPC;
that would change the observation contract and therefore requires separate
review and approval rather than being slipped into this rework.

## D2. Explicit stop revocation is separate from normal backend cleanup

**Decision.** An explicit operator/tool stop is an authorization boundary.
`stop_vln` (when targeting the active invocation) and
`stop_reference(cleanup=False)` record a non-blocking revocation for the
current/latest run at both skill and world layers. Revoked runs cannot issue
options, reuse/consume plans, or continue a recovery primitive loop.
Revocation is rechecked under the consume lock before plan consumption and
between primitives. Normal background-loop cleanup calls
`stop_reference(cleanup=True)` and deliberately does not revoke recovery, so
a naturally `BLOCKED` run remains eligible for the existing gated recovery
path. Revocation is scoped to the stopped run; starting a later explicitly
valid task is not permanently blocked. The stop result reports the actual
observed dimensions rather than claiming that in-flight work was cancelled.

**Why.** The review showed a `BLOCKED` run could plan/execute after an
explicit stop, and a race could consume a plan while stop was being
requested. A separate explicit-stop marker closes both the happy path and
the consumption race while preserving the intended post-`BLOCKED` recovery
workflow.

## D3. Stop confirmation uses independent truthful dimensions

**Decision.** `stop_vln` exposes independent fields for backend stop request,
backend acknowledgement, background-loop exit, capability release,
motion-authority release and physical rest, plus an explicit release status
and note. `STOPPED` requires every required confirmation; otherwise the
result is `STOP_REQUESTED_NOT_CONFIRMED`. An idle stop returns
`NO_ACTIVE_TASK` with no false release claim. Reference-world
acknowledgement does not prove physical rest, and the result says so.

**Why.** Loop exit and loopback request success cannot prove backend
acknowledgement or capability release. Reporting raw dimensions makes
failure, timeout and unknown states observable instead of collapsing them
into an optimistic status.

## D4. Capability release is proven for the exact holder token

**Decision.** `CapabilityRegistry` exposes `holds(capability, token)` and
`holder_token(capability)`; `McpServer` exposes
`capability_held_by_token(capability, token)`. During stop, the skill uses
the active invocation's acquire token and waits for an authoritative
registry answer that this exact token is no longer held. Missing token,
missing MCP server, query error or deadline yields unknown / not released,
never confirmed. No forced release and no name-only release is performed.
Direct fixture calls without a verifiable token/MCP path must not claim
verified release.

**Why.** The previous `_running` proxy could return before the asynchronous
MCP stop frame released the actual holder. Querying the registry for the
exact token is the authoritative proof and also prevents releasing or
mistaking a newer same-tool invocation for the stopped one.

## D5. MCP stop preemption executes a paired stopper once and preserves its result

**Decision.** When an MCP `tools/call` conflicts with a held capability,
`_preempt_capability_holders` verifies the original holder token is still
held, invokes one selected stopper RPC exactly once with a
`target_acquire_token` context, waits for that exact token's release, and
returns a structured outcome. If the requested tool itself is the executed
stopper, its first structured result is preserved and returned without a
second RPC invocation (optionally acquiring the stop tool's own token after
release). A mismatch between a stop tool's `target_acquire_token` and the
current active token returns `STOP_TARGET_MISMATCH` without stopping or
revoking the newer invocation. Different holder/stopper pairs keep their
existing acquire/execute behavior.

**Why.** The review identified a double invocation of the same stop tool and
loss of the first structured result. Single execution plus exact-token
attribution preserves the authoritative result and prevents a delayed stop
from cancelling a newly started run. The integration tests exercise the
actual `handle_request` path with the real `CapabilityRegistry` and a fake
transport, not mapping-only unit doubles.

## D6. Required observation evidence fails closed

**Decision.** A usable capture is a non-empty mapping with a numeric,
non-boolean, finite `captured_at` timestamp. Missing/malformed/non-finite
captures are rejected. Pre-action freshness waits for a frame at or after
the action start and raises `ReferenceObservationUnavailable` on timeout.
Partial action execution terminates as `SENSOR_UNAVAILABLE` without issuing
another inference/action and preserves achieved pose/partial evidence. The
recovery execution aggregate reports the last actually executed action's
capture, capture ID, terminal status and error instead of `_last_capture`.

**Why.** Returning success for a missing timestamp or reusing a pre-motion
frame could authorize motion on stale visual evidence, and aggregating a
cached capture could disguise a failed final capture as fresh success. The
chosen behavior fails closed while retaining truthful partial-motion
evidence for diagnosis.
