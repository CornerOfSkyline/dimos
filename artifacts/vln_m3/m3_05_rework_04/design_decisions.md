# M3-05-REWORK-04 — Design Decisions

Implementation: `9ebcc4f1300519ab0efb907b298ada51f782d891`.
Starting reviewed head: `6a0f54e41ac28514eede8946b31f45805aa51212` (PR #34).
Baseline: `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`.
Scope: residual B1/B2/B3 atomic motion-authority finalization only. Accepted
REWORK-03 A/C behavior and frozen contracts RR3, RR4, R1, `capture_hz=2.0`,
no snapshot/pin are unchanged.

## D-B1. Registry-level atomic `abort_if_uncommitted`

**Decision.** Add `CapabilityRegistry.abort_if_uncommitted(capability, token)`
that performs the committed-state check and provisional hold removal inside
the single `_cond` critical section. It returns false and preserves state if
the exact token is committed, absent, or held under another token; otherwise
it removes all holds of that exact token, discards it from `_committed`,
notifies waiters, and returns true. Remove the handler's split
`is_committed -> release_by_token` condition from all paths.

**Why.** A check in one lock acquisition and a release in another is not a
conditional operation: a worker commit can land between them. Placing both
under the same registry lock makes `commit` and `abort_if_uncommitted` two
mutually exclusive orders over the exact token. Keeping the primitive in the
registry (rather than exposing a lock to callers) ensures no RPC, await, event
wait or lifecycle lock is held while the registry lock is held. Exact-token
matching satisfies old-token cleanup isolation, and repeated commit/abort/
release operations are idempotent.

**Alternatives rejected.** (a) Handler acquires registry lock around separate
`is_committed`/release: leaks locking internals and risks lock-order coupling
with skill lifecycle code. (b) Handler unconditional release: loses live
motion authority after commit. (c) Compare-and-swap via snapshot: still a
separate registry entry point and cannot remove all exact-token holds in one
critical section.

## D-B2. Generalized authority-commit metadata and single handler finalizer

**Decision.** Add an independent `@skill(authority_commit_required=...)` /
`SkillInfo.authority_commit_required` property. Legacy
`background_commit_required=True` continues to exist and implies authority
commit for backward compatibility. Authority skills acquire `CAP_MOVEMENT`
provisionally (`committed=False`) and receive
`require_authority_commit=True` in skill context (plus the legacy
`require_background_commit` for background metadata compatibility). MCP
handler tracks `caps_provisional` and finalizes it in one `finally`:

- authority skills: `abort_if_uncommitted(uses[0], acquire_token)`;
- legacy skills: existing exact-token `release_by_token` and background stream
  handoff unchanged.

Every authority exit path—normal return, `TimeoutError`/transport `Exception`,
propagating `asyncio.CancelledError`, early rejected return—runs this same
atomic disposition. No `except BaseException` swallows cancellation. RPC
failures return honest uncertainty text and never retry, force-release, or
claim the task stopped.

**Why.** Cancellation and transport errors are not evidence about actual world
motion. A handler that branches on committed state in its exception path is
both racy and incomplete for `BaseException` cancellation. One finalizer
guarantees either the provisional token is atomically aborted or the committed
token remains owned by the worker; committed release can only happen at the
actual task lifecycle's legal terminal boundary. Legacy defaults preserve
non-Native skills and existing stop preemption behavior.

**Alternatives rejected.** (a) Catch `BaseException` in the exception branch:
would swallow `CancelledError` and still leave a separate check/release race.
(b) Release on cancellation/timeout: loses live authority. (c) Auto-retry or
restart: could duplicate motion and violates honest outcome reporting.

## D-B3. Worker-owned commit/release for instant recovery without changing lifecycle

**Decision.** Keep `execute_vln_recovery_option` `lifecycle="instant"` and
decorate it with `authority_commit_required=True` and
`allow_same_tool_takeover=False`. After validating arguments/authorization and
snapshotting pre-action observation, the recovery worker calls
`_commit_background_capability(acquire_token)` before any
`world.execute_recovery_option` call. Commit failure releases only the exact
own token, returns `capability_commit_failed`, and moves nothing. A nested
`finally` calls `_release_own_capability(acquire_token)` only after actual
recovery execution and result validation reach their terminal boundary
(including exceptions), then clears the recovery record and sets
`record.teardown_done`.

**Why.** Instant recovery executes synchronously inside an executor thread and
has no background tool stream to own release. Without positive commit before
motion and worker-owned terminal release, an MCP timeout/cancellation releases
the capability while the worker is still acting. Making recovery an
Agent-visible async background tool was explicitly forbidden and would change
Agent-facing semantics. Preserving instant lifecycle while applying the same
provisional → committed → released exact-token protocol keeps stop targeting
and admission behavior intact.

**Alternatives rejected.** (a) Convert recovery to background lifecycle: out
of scope and changes Agent-visible semantics. (b) Continue relying on MCP
handler finally release: releases live authority on RPC loss/cancellation.
(c) Release in world/stop layer: would bypass skill terminal state and risks
releasing before actual execution exits.

## D-Audit. Stop/teardown and legacy boundaries

**Decision.** No stop path force-releases capability tokens. `_stop_impl` /
`_stop_exact_invocation_backend` continue to target the exact active/recovery
record and run/token, register the pending-stop barrier, revoke and request
backend stop before waiting, then wait `teardown_done` and read-only confirm
release via `capability_held_by_token`. Background token release remains the
exact token-scoped tool-stream stop frame at task end; recovery release is the
worker's terminal finally; navigation initialization rollback releases only
its own exact token. Legacy defaults (`background_commit_required=False`,
`authority_commit_required=False`, `allow_same_tool_takeover=True`) and legacy
handler release behavior are unchanged.

**Why.** A stop request or RPC response is not proof that motion ended. Only
the actual task/recovery lifecycle reaching its terminal boundary, or an
explicit atomic abort of a still-provisional reservation, may release the
capability. Exact-token checks ensure old cleanup cannot affect a newer task.

## D-Freeze. Unchanged accepted/frozen contracts

- REWORK-03 A/C (exclusive instant recovery admission, strict stop ack,
  pending-stop barrier, short backend serialization, fail-closed exact-target
  stop) unchanged except where new commit/release protocol wraps recovery.
- RR3 strict backend acknowledgement and RR4 action-associated observation
  freshness unchanged.
- R1 exact observation identity unchanged; `ReferenceWorldConfig.capture_hz`
  remains 2.0; no snapshot/pin, no automatic recovery re-authorization/retry,
  no planner/observation feature change.
- No upstream sync, M3-06B, V2/RLInf, real robot command, GPU simulation,
  model inference or Isaac weight change.
- No modification of historical evidence content, user operational files or
  `dimos_repo_git_backup/`; prior REWORK-03 canonical report is renamed
  content-identically to auxiliary `m3_05_rework_03_execution_report.json` so
  this task has the single canonical `execution_report.json`.
