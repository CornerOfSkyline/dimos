# M3-05-REWORK-03 — Design Decisions

Implementation: `498ba8528b0a0e2dbe082e3f73cb746b25a902f7`.
Starting reviewed head: `bfcf053494cc0d704d2b9c507d6b8809fcda19ed` (PR #34).
Scope is limited to the three residual motion-authority/lifecycle defects
A/B/C. RR3, RR4 and R1 observation identity contracts are frozen.

## D-A. Separate admission exclusivity from background commit

**Decision.** Add `allow_same_tool_takeover` (default `True`) as an
independent `@skill` / `SkillInfo` attribute. Native background navigation
(`navigate_with_vln`/`active_vln`) and instant recovery
(`execute_vln_recovery_option`) opt out; other skills retain existing
same-tool takeover. MCP passes the attribute to `CapabilityRegistry.acquire`.
Holders with a paired stop tool (background tasks and the long-running
instant recovery invocation) are not waited on by acquisition; conflict is
returned immediately so stop preemption can act and duplicate approval does
not hang for the acquire timeout.

**Why.** Tying exclusivity to `background_commit_required` left instant
recovery unprotected: a duplicate recovery replaced active T1 with T2 and
then released T2 after skill rejection, leaving motion under an unrepresented
token. Independent opt-out fixes recovery without globally breaking legitimate
takeover.

## D-B. Committed live authority survives response loss

**Decision.** The MCP RPC exception path checks positive commit for the exact
token. If committed, MCP does not release it and reports error text stating
the background invocation was accepted and may still be running under its
committed capability; callers query status or stop. If uncommitted (or the
worker explicitly rolled back/released), only the caller's own provisional
token is released. No automatic restart/retry, no force release, no
name-only release. A stale old handler releases only its old exact token and
cannot touch a newer holder.

**Why.** A transport exception/timeout says nothing about whether the worker
executed. Releasing after commit creates a live-motion authority gap.
Preserving the exact committed token until explicit rollback or normal
teardown maintains I1/I3/I4; reporting uncertainty avoids claiming the task
did not run.

## D-C. Pending-stop barrier plus short backend serialization

**Decision.** Before potentially blocking exact-run revocation, stop
registers an opaque pending-stop barrier under the lifecycle lock if the
captured invocation is still active. New native navigation/recovery admission
and recovery planning fail closed while any barrier exists. Revocation targets
only the exact run; handle cancellation is exact-handle; after revocation,
the stop re-enters the lifecycle lock and calls `_stop_motion_backend` only if
the exact record is still active, holding that lock only for the short
backend call (never waiting for worker teardown). If the record retired during
revocation, no zero-velocity/cancel_goal/backend stop is issued. The barrier
is removed in `finally`. Exact-target explicit stops whose backend rejects
`run_id` fail closed with `reference_stop_run_id_unsupported`; internal
cleanup may retain the legacy cleanup-only fallback because `cleanup=True`
never revokes recovery authorization.

**Why.** A single non-atomic `still_active` recheck cannot cover a barrier in
revocation where the old task retires and a new task starts; admission
barrier + short serialization closes the check-to-act race for both active
and recovery invocations and for planner `cancel_goal`/zero velocity without
deadlocking worker teardown. Failing closed on exact-target TypeError prevents
global recovery revocation against a newer run.

## D-Freeze. Prior contracts unchanged

RR3 backend acknowledgement strictness, RR4 action/scoped observation
freshness, R1 exact observation identity, no snapshot/pin, no automatic
re-authorization/retry, no planner/observation feature changes. Reference
`physical_rest` remains unverified; backend ack is not physical rest.
