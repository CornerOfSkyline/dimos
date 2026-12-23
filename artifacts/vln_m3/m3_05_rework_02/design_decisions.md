# M3-05-REWORK-02 — Design Decisions

Implementation: `c63505f92289dc8179faed18ce3d8316177f7055`.
Starting reviewed head: `d9d0e0f470d1a6c0fbc662bee468ccd5e1845197` (PR #34).
Scope is limited to the residual RR1–RR4 integration defects; no new M3-05
feature, upstream sync, V2/RLInf, real robot, GPU simulation or model-weight
change is included.

## D-RR1. Explicit capability admission for native background starts

**Decision.** Native `navigate_with_vln` and the `active_vln` compatibility
alias opt into `background_commit_required=True`. MCP acquires their
CAP_MOVEMENT token provisionally with same-tool takeover disabled, passes
`acquire_token` plus the commit requirement in the skill context, and only
hands ownership to the tool-stream lifecycle after the skill positively
commits that exact token (`McpServer.commit_background_capability`). A
rejected call is refused before invoking the skill; the skill opens/commits
only after accepting an active run, and any failure rolls back the stream,
runtime handle and its own token. `release_capability_token` is exact-token
scoped and cannot release another holder. Existing background skills keep
their previous same-tool takeover because the new flag defaults to false.

**Why.** Same-tool takeover is legitimate for some skills but incorrect for
Native VLN, whose runtime rejects duplicate starts. Acquiring before the
skill and treating any normal return as handoff installed an orphan token.
The provisional+commit protocol gives one consistent admission boundary while
leaving legacy behavior intact and avoiding name-only or forced release.

## D-RR2. Recovery stop pairs with the instant recovery holder and revokes first

**Decision.** `execute_vln_recovery_option` registers an exact
`_InvocationRecord` (run ID + acquire token) before authorization/execution.
MCP maps that instant holder to `stop_vln` in `_HOLDER_STOP_TOOLS`, and stop
tools can preempt a paired holder without waiting for the holder's instant
call to return. `stop_vln` targeting the recovery token revokes the exact
blocked run at the skill and world layers immediately, before waiting for an
in-flight uninterruptible primitive. It does not release the CAP_MOVEMENT
token; the recovery handler releases it only when the invocation actually
returns. The already-started primitive is recorded; the world loop checks the
revocation marker before any later primitive and returns
`RECOVERY_REVOKED`/partial evidence. The backend `stop_reference` accepts an
optional exact `run_id` so an explicit stop never revokes a newer run.

**Why.** The previous recovery path could only wait for the instant holder
to complete. Revocation-first plus token-held-until-exit preserves safety and
truthful reporting without early release.

## D-RR3. Lifecycle identity, serialized teardown and exact stop targets

**Decision.** Each accepted navigation/recovery invocation has an explicit
record and teardown event under `_lifecycle_lock`. Admission rejects while
any invocation record exists, including after terminal state commit but
before cleanup + ToolStream close finish. The background finally performs
backend cleanup and `stop_tool` while the record is still active, then clears
only its own identity and sets the event. Stop captures the exact active or
recovery record under the lock at entry; a supplied `target_acquire_token`
must match it or returns `STOP_TARGET_MISMATCH` with no side effects. Active
cancel calls `request_cancel(captured_handle)`, which ignores a newer current
run; explicit revocation targets only the captured run ID; idle stop captures
its latest run ID atomically at entry. Recovery planning requires proof of
exact capability release via `McpServer.capability_held_by_token`, not merely
`_running.clear()`, and fails closed if proof is unavailable/timeout.

**Why.** Terminal state commit is not lifecycle completion. Serialized
teardown prevents old cleanup/stop from cancelling or clearing a newer task
and avoids a capability gap. Exact captured targets close races with new
starts and delayed old stop frames.

## D-RR4. Strict truthful backend stop acknowledgement

**Decision.** Backend stop returns four separate facts: request delivered,
backend handled, valid acknowledgement, and error text. Reference valid ack
requires literal `stop_requested is True` and a `stop_ack` dict with status
`reference_stop_recorded` (and any explicit `acknowledged` true). planner_pd
requires literal `True` from `cancel_goal()`. Unavailable backend,
exceptions, `False`, missing fields and malformed values are reported as
not-confirmed with explicit error/reason and never produce `STOPPED`.
`physical_rest` remains `NOT_APPLICABLE`/`NOT_MEASURED`; backend ack is not
physical rest.

**Why.** `stop_requested`/call completion are transport facts, not
acknowledgement. Separating the dimensions makes negative/missing/malformed
responses fail closed and keeps the stop result truthful.

## D-RR5. Action-associated observation freshness

**Decision.** Production action freshness is action-scoped. Before dispatch,
the skill snapshots the pre-action observation sequence, image object,
timestamp and action-start wall lower bound. Validation requires exact
result/capture `run_id`/`turn_id`/`action_index`, a fresh unaccepted capture
ID, capture timestamp strictly newer than the pre-action image and at or
after action start, and a newly published stream frame (sequence advanced,
object different from the pre-action image) whose timestamp reaches capture
metadata. It accepts either the exact action capture or a strictly later
verified post-action frame; this is documented as the contract. Re-stamping
the old image object or returning a pre-action frame/capture fails closed.
Recovery aggregate capture/status must equal the last executed action's
actual result and that action result is validated with the recovery call's
pre-action baseline.

**Why.** Timestamp format alone cannot prove provenance. Monotonic publish
sequence + object identity + action-start lower bound + capture identity
provide evidence without inventing image metadata. The strict path leaves
legacy direct helper calls compatible for old unit probes while all
production action/recovery paths enforce the association. Partial recovery
keeps PARTIAL, executed count, final pose, actual capture/error and
SENSOR_UNAVAILABLE evidence.

## D-R1. Frozen R1 observation identity

No new snapshot/pin protocol or relaxation is introduced. Exact observation
identity binding from REWORK-01 remains frozen; the separate-RPC usability
limitation under continuous capture remains recorded for a separate design
task. The reference blueprint default remains 2 Hz; 50 Hz is only the
continuous-capture stress test. No existing observation check was reduced.
