# M3-05-REWORK-04 — Atomic Motion Authority State Machine

Scope: Native VLN motion-authority commit/abort/release/stop/teardown paths.
Baseline `main`: `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`.
Frozen starting head: `6a0f54e41ac28514eede8946b31f45805aa51212`.
Implementation: `9ebcc4f1300519ab0efb907b298ada51f782d891`.

## Exact-token states

A capability hold is identified by `(capability, token)`; a token is unique per
MCP invocation. Only the worker/skill that owns the exact token may commit or
release it. The MCP handler owns only the provisional acquisition it created
for that invocation.

| State | Registry representation | Meaning |
|---|---|---|
| absent | no `_holders[cap]` with token; token not in `_committed` | no authority |
| `PROVISIONAL` | `_holders[cap].token == token`; token not in `_committed` | caller reserved the capability; motion not yet authorized |
| `COMMITTED` | `_holders[cap].token == token`; token in `_committed` | worker positively owns authority until actual terminal lifecycle / exact release |
| `ABORTED` / `RELEASED` | token removed from `_holders` (all caps it held); token discarded from `_committed` | authority no longer held |

`CapabilityRegistry.commit` and `abort_if_uncommitted` both execute entirely
inside the single registry `_cond` critical section. They therefore serialize
as two mutually exclusive outcomes: either the worker's commit is observed
first (abort returns false and preserves the committed token), or the handler's
abort is observed first (the provisional hold is gone, so the late commit
returns false). No handler code performs `is_committed -> release_by_token`.

## Transition table

| Transition | Caller / path | Atomic boundary | Exact-token and state check | Normal vs exception handling | Idempotency | Old/new token isolation |
|---|---|---|---|---|---|---|
| absent → `PROVISIONAL` | `_handle_tools_call` calls `CapabilityRegistry.acquire(..., committed=False)` for `authority_commit_required` skills | registry `_cond` inside `_acquire_locked` | all requested capabilities acquired; token stored in `_holders`; token not committed | runs before RPC; conflict returns refusal before skill call | re-acquire with same token replaces same tool's holder only when allowed (native tools forbid takeover) | native `allow_same_tool_takeover=False`; legacy takeover only replaces old holder and drops old token from `_committed` |
| `PROVISIONAL` → `COMMITTED` | background navigation worker (`_navigate_impl` → `_commit_background_capability`) or instant recovery worker (`execute_vln_recovery_option` → `_commit_background_capability`) via `McpServer.commit_background_capability` → `CapabilityRegistry.commit(cap, token)` | registry `_cond` critical section | holder must exist for `cap` and `holder.token == token`; adds token to `_committed` | navigation commits before thread/motion start; recovery commits after authorization and before `world.execute_recovery_option`; commit returns false on failure and skill performs no motion | repeated commit on same held exact token returns true (idempotent) | a stale/mismatched token returns false; commit can never install authority for a newer holder |
| `PROVISIONAL` → `ABORTED` | `_handle_tools_call` `finally` for every authority exit: normal return, `TimeoutError`/transport `Exception`, propagating `asyncio.CancelledError`, and cleanup after early return | registry `_cond` inside `CapabilityRegistry.abort_if_uncommitted(cap, token)` | `_holders[cap].token == token` and token not in `_committed`; otherwise returns false and changes nothing | no exception is caught/swallowed by cleanup; cancellation re-raises; provisional reservation removed once on any exit | repeat abort returns false after first; abort after commit returns false; abort absent returns false | exact holder check prevents an old aborted token from removing a newer holder; removes only holds whose `hold.token == token` |
| `COMMITTED` → preserves authority on RPC failure/cancel | `_handle_tools_call` exception branch and `finally` for authority skills | handler `finally` calls `abort_if_uncommitted`; registry lock sees `_committed` | committed exact token is never passed to `release_by_token` by the handler | RPC timeout/transport error returns honest uncertainty error; `CancelledError` propagates; committed token remains held for actual worker/task | repeated timeouts/finally have no effect on committed token | old handler still only names its old exact token; cannot release newer holder |
| `PROVISIONAL` → rollback exact release | worker commit-failure branch (`_navigate_impl` / `execute_vln_recovery_option`) calls `_release_own_capability(acquire_token)`; `McpServer.release_capability_token` releases only that exact token | registry `_cond` inside `release_by_token` (MCP server's `holds` check precedes it, but token is exact) | only exact own `acquire_token` passed; after abort it is a no-op (no hold) | no motion starts on commit failure; navigation settles rejected handle and closes stream; recovery returns `capability_commit_failed` | repeat returns false/empty list | stale old token release returns no hold and cannot affect a newer token |
| `COMMITTED` → `RELEASED` (background actual lifecycle end) | `_run_background` `finally` closes the tool stream via `stop_tool(record.tool_name)`; tool-stream stop frame carries the exact `acquire_token`; MCP subscriber calls `release_by_token(token)` | tool-stream publisher and registry `_cond` | exact `token` from stop frame; only matching hold(s) removed | runs only as the background task reaches its teardown/finally; explicit stop waits for this teardown barrier and confirms via `capability_held_by_token` | repeated/late old stop frame token-scoped (`release_by_token` returns `[]`) | delayed old stop frame with old token cannot release a newer task's token (covered by prior RR tests and F3/F8/F9) |
| `COMMITTED` → `RELEASED` (instant recovery actual terminal end) | `execute_vln_recovery_option` nested `finally` calls `_release_own_capability(acquire_token)` after `world.execute_recovery_option` and validation have completed/returned or raised | registry `_cond` via exact release API | exact committed token owned by this recovery invocation | released only after actual recovery execution/validation terminal boundary, including exceptions; not on caller RPC timeout or cancellation; stop waits `record.teardown_done` then confirms release | repeat release returns false | release only old exact token; cannot touch new holder |
| `COMMITTED` → rollback `RELEASED` (navigation pre-thread failure) | `_navigate_impl` `except Exception` when `committed` is true (e.g., thread-start failure) | registry `_cond` via exact release API | exact committed token owned by this invocation | settles unstarted handle/manual teardown; no motion thread exists; re-raises exception so MCP returns uncertainty without releasing again | idempotent exact release | only own token |
| `COMMITTED` / `PROVISIONAL` unchanged by stop request | `_stop_impl` / `_stop_exact_invocation_backend` | lifecycle lock only for record/barrier; registry untouched | stop captures exact record/token/target; stop does not call `release_by_token` or `abort_if_uncommitted` | backend stop and revoke use exact run; waits `record.teardown_done` then read-only `capability_held_by_token` confirmation | repeated stop after teardown returns `NO_ACTIVE_TASK`; mismatched target returns `STOP_TARGET_MISMATCH` | exact record/token/run checks prevent stopping or releasing a newer task |
| any state → removed via legacy `release_by_token` | legacy instant MCP handler `finally` (non-authority skills), or legacy background stream/rollback | registry `_cond` | exact token only | unchanged legacy defaults for non-authority skills | repeated release empty | stale token mismatched, cannot release new token |

## MCP handler path audit (`dimos/agents/mcp/mcp_server.py`)

- Authority detection: `authority_commit_required` from `SkillInfo`, with legacy
  `background_commit_required` treated as implying it.
- Acquisition: provisional (`committed=False`) for authority skills; existing
  committed default for legacy skills (`committed=not authority_commit_required`).
- Context: `require_authority_commit=True` always for authority skills;
  `require_background_commit=True` remains for background metadata compatibility.
- Normal authority return: `caps_provisional` remains true so `finally` calls
  `abort_if_uncommitted`. A committed worker token is preserved (worker owns
  later release); an uncommitted/rejected start is removed atomically.
- RPC `Exception` (including `TimeoutError`, transport exceptions) on authority
  skill: returns uncertainty text (`outcome is uncertain`, `may still be
  running`, query status or stop; no restart/retry); `finally` performs the same
  atomic disposition. No `is_committed` branch.
- `asyncio.CancelledError`: not caught by `except Exception`; propagates after
  `finally` runs `abort_if_uncommitted`. The handler never suppresses it and
  never claims motion stopped due cancellation.
- Legacy background non-authority normal return: ownership handed to the tool
  stream (`caps_provisional=False`), preserving prior behavior.
- Legacy instant non-authority and preemption: exact-token `release_by_token` in
  `finally`; stop preemption first structured result and pending-stop barrier
  behavior unchanged.
- `McpServer.commit_background_capability`: exact `registry.commit`.
- `McpServer.release_capability_token`: exact-token release of caller's own
  token (returns false if not held).
- `McpServer.capability_held_by_token`: read-only exact holder query used for
  stop/recovery release proof.
- Tool stream stop-frame subscriber: exact `release_by_token(token)` from frame;
  token-scoped teardown release for background streams.

## Native VLN skill path audit (`dimos/navigation/experimental/native_vln/skill.py`)

- `_navigate_impl`: opens tool stream; when authority commit required, calls
  `_commit_background_capability(acquire_token)` before installing active record,
  marking running or starting worker. Failure releases own exact token, closes
  stream and settles rejected handle with no thread/motion. If committed and
  later initialization raises, exception rollback releases own exact token and
  clears active state before re-raising.
- `_run_background`: actual policy loop runs only after commit and thread start.
  Terminal `finally` performs backend cleanup and `stop_tool`, whose exact-token
  stop frame releases authority at actual lifecycle end. It does not release
  authority before task teardown.
- `execute_vln_recovery_option`: remains instant `@skill` lifecycle. Registers
  exact recovery invocation, validates authorization, snapshots observation,
  then positively commits exact token before `world.execute_recovery_option`.
  Commit failure releases own exact token (no-op if already aborted), returns
  error and moves nothing. Nested `finally` releases exact committed token only
  after actual recovery execution/validation finishes (including exceptions),
  then clears recovery record and sets `teardown_done` for stop observers.
- `_stop_exact_invocation_backend` / `_stop_impl`: exact record/run/token stop,
  pending-stop admission barrier, exact backend revoke/stop, no direct token
  release, bounded wait on `teardown_done`, read-only confirmation of exact
  token release. First stop result is preserved by MCP preemption.
- `_capability_release_proven` / `_confirm_motion_authority_released`: read-only
  exact-token queries; absence/unknown never claimed as release.
- No Native VLN path uses `is_committed` or split check-then-release.

## Legacy compatibility audit

- `@skill` / `SkillInfo` defaults remain `background_commit_required=False`,
  `authority_commit_required=False`, `allow_same_tool_takeover=True`.
- Legacy background skills still hand ownership to their tool stream on normal
  return and use the existing exact-token handler cleanup on failure.
- Legacy instant skills still acquire committed and release via exact-token
  handler `finally`.
- Legacy same-tool takeover remains default; only Native navigation/recovery
  opt out with `allow_same_tool_takeover=False`.

## Lock ordering and non-blocking invariant

Registry methods hold only `CapabilityRegistry._cond` and perform no callbacks,
RPCs, event waits or lifecycle-lock acquisition. `abort_if_uncommitted` and
`commit` contain no await/blocking wait, so the MCP handler cannot deadlock
against worker teardown or hold the registry lock while doing I/O. Native
navigation's commit is called while holding its own `_lifecycle_lock`, so the
only ordering is lifecycle lock → registry lock; stop and recovery paths never
acquire the lifecycle lock while holding the registry lock.
