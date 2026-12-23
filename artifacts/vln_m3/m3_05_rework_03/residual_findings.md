# M3-05-REWORK-03 — Residual Findings A/B/C

Source: independent Gate Re-review
`https://github.com/CornerOfSkyline/dimos/pull/34#pullrequestreview-6475232370`
(verdict `REWORK_REQUIRED`, merge `NOT_AUTHORIZED`).

- Frozen rework starting head: `bfcf053494cc0d704d2b9c507d6b8809fcda19ed`
- Original baseline: `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- Implementation commit: `498ba8528b0a0e2dbe082e3f73cb746b25a902f7`
- Branch: `task/m3-05-native-vln-integration` (PR #34, normal commits only)

RED logs were produced by copying the final REWORK-03 test file into a
detached temporary worktree at the frozen starting head `bfcf053` and running
it there before any fix. GREEN logs come from the committed implementation.
This document records the implementation and deterministic evidence; it does
not declare a Gate verdict.

| ID | Residual finding | RED evidence | GREEN evidence | Status |
|---|---|---|---|---|
| A | Duplicate instant recovery replaces active motion token | `evidence/red/A_red.log` (1 failed) | `evidence/green/A_green.log` (1 passed) | IMPLEMENTED — awaiting review |
| B | RPC response loss after positive commit releases live authority | `evidence/red/B_red.log` (B3 failed; B1/B2/B4 baseline passed) | `evidence/green/B_green.log` (4 passed) | IMPLEMENTED — awaiting review |
| C | Stale stop check-to-act race leaks backend side effects | `evidence/red/C_red.log` (4 failed) | `evidence/green/C_green.log` (4 passed) | IMPLEMENTED — awaiting review |

All nine new tests pass: `evidence/green/rework_03_all_new_tests.log`.
Detailed deterministic runtime traces with actual tokens, invocation IDs,
stop targets and backend-effect decisions are archived in
`evidence/green/phase_trace_detailed.log` (instrumented run) and
`evidence/green/phase_trace.log` (MCP diagnostics run).

---

## A — Exclusive motion authority for instant recovery

### Root cause

`execute_vln_recovery_option` is an instant `CAP_MOVEMENT` skill. MCP tied
same-tool takeover suppression to `background_commit_required`, so instant
recovery still used `allow_same_tool_takeover=True`. A duplicate recovery
acquired T2, replaced active recovery token T1 in the registry, entered the
rejected skill path (`recovery_in_progress`), and MCP's finally released T2.
The first recovery still executed motion under T1 while the registry was
empty, allowing another movement skill to acquire CAP_MOVEMENT.

### Reproduction (RED)

`test_a_duplicate_recovery_preserves_token_blocks_motion_and_stop_releases`
using actual `handle_request`, `CapabilityRegistry`, `NativeVlnSkill`, a real
`ReferenceWorld` recovery plan with the first primitive held at a deterministic
Event, duplicate recovery, a third movement tool, and MCP stop. Old code
invoked the skill a second time (`len(calls)==2`) and lost T1 from the
registry.

### Design

- Decouple same-tool takeover from background commit: add independent
  `@skill(allow_same_tool_takeover=...)` → `SkillInfo.allow_same_tool_takeover`
  (default `True` for backwards compatibility).
- `navigate_with_vln`, `active_vln`, and `execute_vln_recovery_option` set
  `allow_same_tool_takeover=False`; MCP passes it to
  `CapabilityRegistry.acquire` without applying it globally to other skills.
- Holders with a paired stop tool (including the long-running instant
  recovery invoker) are not waited on by acquisition: conflict returns
  immediately, allowing `stop_vln` preemption and preventing a 30 s wait.
- A duplicate recovery is rejected before the skill RPC; no T2 is installed
  and no second invocation occurs. T1 remains held until the original
  invocation actually returns and MCP finally releases its own exact token.
- A third movement tool is refused while T1 is held. Stop preemption targets
  exact T1, revokes the exact run before waiting, prevents the second
  recovery primitive, and releases T1 only after the invocation exits.

### Implementation

- `dimos/dimos/agents/annotation.py` (`allow_same_tool_takeover` metadata)
- `dimos/dimos/core/module.py` (`SkillInfo.allow_same_tool_takeover`)
- `dimos/dimos/agents/mcp/mcp_server.py` (independent flag, acquire/preempt
  conflict behavior, conflict message)
- `dimos/dimos/navigation/experimental/native_vln/skill.py`
  (`allow_same_tool_takeover=False` on navigation aliases and recovery)

### RED → GREEN and recorded phase sequence

RED: `evidence/red/A_red.log` — 1 failed (duplicate reached skill / token
vanished). GREEN: `evidence/green/A_green.log` — 1 passed.

Deterministic phases from `phase_trace_detailed.log` (actual values from that
archived run; every run uses fresh random tokens and all assertions check the
live values):

| Phase | Registry holder | Invocation | Stop target / backend effect |
|---|---|---|---|
| Blocked run created | `navigate_with_vln`, token `71265378…` | run `08a1554c…` | blocked; run token released by tool-stream stop |
| Recovery T1 active | `execute_vln_recovery_option`, token `93a51585…` (committed instant) | recovery run `08a1554c…`, first primitive at Event | no stop yet |
| Duplicate recovery T2 | still `93a51585…`; duplicate acquire `1ecbdc2d…` returns conflict `(movement, execute_vln_recovery_option)` | no second invocation (trace has no second `[recovery] request`) | rejected before skill; no T2 installed |
| Third movement tool | still `93a51585…`; `other_motion` acquire returns same conflict | `other_motion` not called | refused |
| MCP stop | holder `93a51585…` | stop target kind `recovery`, run `08a1554c…`, target token `93a51585…` | revoke exact run before barrier; backend request/handled/ack all true; token stays held while primitive runs; no second primitive |
| Recovery exit | `93a51585…` released by original MCP handler finally | recovery result `RECOVERY_REVOKED`, 1 executed action | exact T1 released; stop token briefly acquired/released; registry empty |
| New task | new `navigate_with_vln` token `992a198f…` committed and started | new run `b0bd8a7c…` | starts only after T1 exact release |

---

## B — Committed authority survives RPC response loss

### Root cause

For `background_commit_required` skills, a normal return checked
`is_committed` before ownership handoff, but the RPC exception path returned
immediately and left `caps_held=True`; `finally` then released the caller's
token without checking whether the worker had already positively committed it.
A lost/timed-out RPC response after commit therefore dropped live motion
authority while the worker was still running.

### Reproduction (RED)

`test_b3_post_commit_rpc_response_loss_preserves_token_until_stop` uses actual
`handle_request` and a deterministic transport fault: the RPC wrapper invokes
the real skill (positive commit + live worker) and then raises `TimeoutError`.
Old code returned the error and released the live token; other movement was
then allowed and the registry no longer represented the running task. B1
(pre-commit init failure), B2 (post-commit/pre-thread rollback) and B4 (stale
old exception while new holder exists) are explicit baseline/boundary cases.

### Design

- MCP exception path checks
  `cap_registry.is_committed(uses[0], acquire_token)` for
  `background_commit_required`.
- If positively committed, keep the exact token (`caps_held=False`) and return
  an MCP tool error stating the background invocation was accepted and may
  still be running under its committed capability; query status or stop
  instead of restarting. No retry/restart and no forced release.
- If uncommitted (or already rolled back/released by the worker), release
  only the caller's own provisional token in `finally`.
- Worker explicit start rollback already releases only its exact token
  through `McpServer.release_capability_token`; exact-token release makes a
  stale exception handler harmless when a newer holder exists.
- RPC error is never treated as proof that the worker did not execute.

### Implementation

`dimos/dimos/agents/mcp/mcp_server.py` (`_handle_tools_call` exception branch)
plus existing exact commit/release bridge in `capabilities.py` /
`mcp_server.py` and skill rollback in `skill.py`.

### RED → GREEN and test matrix

RED: `evidence/red/B_red.log` — B3 failed; B1/B2/B4 passed baseline.
GREEN: `evidence/green/B_green.log` — 4 passed.

| Case | Deterministic injection | Observed phase / result |
|---|---|---|
| B1 pre-commit init failure | `start_tool` raises | acquire token `a78f5f28…`; no commit; MCP error; token released; runtime current `None`, next start works |
| B2 post-commit pre-thread rollback | first `runtime.mark_running` raises after commit | token `43e8463f…` committed then explicitly released by skill rollback; runtime failed and no active run; next start works |
| B3 post-commit response loss | RPC wrapper starts real skill then raises TimeoutError | token `6a101446…` commit true; trace shows tool error; holder remains `6a101446…`; `other_motion` refused; MCP stop targets exact token/run `0bbff62f…`, backend ack true, task exits, token released; only one navigate RPC (no auto-restart) |
| B4 stale exception + new holder | old handler's RPC starts old, old finishes/releases, new MCP invocation commits new holder, then old raises TimeoutError | old handler's `release_by_token(old)` returns `[]`; new holder remains committed; stop of new task releases exact new token |

---

## C — Stop backend side effects cannot cross lifecycle boundaries

### Root cause

`_stop_impl` checked `still_active` under the lifecycle lock, released it,
called a potentially blocking exact-run revocation, and if the earlier
boolean was true later called `_stop_motion_backend` globally (unscoped zero
velocity publish and planner `cancel_goal`). During the revocation barrier
the old invocation could finish/retire and a new task start; the old stop
then published zero velocity or cancelled the new planner goal. The
exact-target TypeError fallback could also call `stop_reference(cleanup=False)`
without `run_id`, degenerating to a global recovery revocation on legacy
backends.

### Reproduction (RED)

`test_c_active_stale_stop_barrier_blocks_new_admission_and_backend_effect`,
`test_c_recovery_stale_stop_barrier_skips_backend_and_revoke_new`,
`test_c_planner_stale_stop_does_not_cancel_new_goal`, and
`test_c_exact_target_stop_rejects_unscoped_typeerror_fallback`: actual MCP
calls with a deterministic barrier in exact-run `revoke_recovery`, first
primitive/action barriers, a recorder around zero-velocity publish,
`navigation.cancel_goal`, `world.stop_reference`, and recovery revoke. Old
code allowed a new navigation to start while the old stop was blocked,
then issued old backend stop after the old task retired; the TypeError case
fell back to an unscoped stop call.

### Design

- Add `_pending_stop_barriers` under the existing lifecycle lock.
- `_stop_exact_invocation_backend(record, kind)`:
  1. Under lock, capture exact active/recovery identity and, if still active,
     register a unique barrier object **before** the revoke RPC.
  2. Revoke exactly `record.run_id` and cancel only `record.handle` (active).
  3. Re-enter lifecycle lock: issue `_stop_motion_backend(cleanup=False,
     run_id=record.run_id)` only if the exact record is still active, and
     while holding the lifecycle lock for that short backend call. Worker
     teardown can clear only its own identity and may briefly wait for that
     short boundary; it is never waited for while the lock is held.
  4. Remove the barrier in `finally`.
  5. If the record retired during revocation, no backend side effect is
     issued; a zero-velocity/planner stop cannot touch a newer task.
- `_navigate_impl`, `execute_vln_recovery_option`, and
  `_recovery_authorization_error` fail closed while any pending stop barrier
  exists, so native admission/recovery cannot overtake a pending stop.
- `_stop_motion_backend` exact-target TypeError handling fails closed with
  `reference_stop_run_id_unsupported` for `cleanup=False` + `run_id` instead of
  retrying without `run_id`; cleanup fallback remains only for internal
  `cleanup=True` teardown.
- Existing protections remain: exact run revoke, exact handle cancel, old
  `tool_stopped` token scoping, no barrier wait for worker teardown outside
  backend boundary, and old task cleanup cannot clear newer state.

### Implementation

`dimos/dimos/navigation/experimental/native_vln/skill.py`
(`_pending_stop_barriers`, `_stop_exact_invocation_backend`, admission checks,
`_stop_motion_backend` fallback).

### RED → GREEN and deterministic phases

RED: `evidence/red/C_red.log` — 4 failed. GREEN:
`evidence/green/C_green.log` — 4 passed.

Active invocation recorded phases (from `phase_trace_detailed.log`):

1. Old task `navigate_with_vln` run `9c388487…`, token `24573bcb…`
   committed, first action held at Event.
2. MCP `stop_vln` acquires conflict holder `navigate_with_vln`, stop target
   kind `active`, run `9c388487…`, target token `24573bcb…`,
   `active_match=True`; barrier added; revoke blocks at deterministic Event.
3. While revoke blocked, old action is released and the task completes and
   tears down; token `24573bcb…` is released by its own tool-stream stop.
4. New MCP navigate during barrier acquires provisional token `57f5e164…`
   (uncommitted), skill returns "A VLN stop is in progress", MCP releases
   only `57f5e164…`; no new task/thread starts.
5. Release revoke barrier: old stop re-enters lock, exact record is retired,
   returns `requested=False handled=False ack=False
   error=target invocation already finished`; no zero-velocity publish, no
   `cancel_goal`, no `stop_reference`, no revocation of the later run; barrier
   removed; stop reports not-confirmed (not `STOPPED`).
6. New task then starts normally as run `c45973ba…` / token `1c501757…`,
   remains under its own authority, and completes normally.

Recovery invocation phases:

1. Blocked run `b82393ff…` (blocked navigate token `52244f7b…`) has a
   2-action plan; recovery instant token `deb51286…` is active with first
   primitive held.
2. Stop preempts `execute_vln_recovery_option`, targets recovery run
   `b82393ff…` and exact recovery token `deb51286…`; revoke blocks at the
   barrier while the recovery completes its primitives and its MCP handler
   releases the exact recovery token.
3. New MCP navigate during barrier acquires provisional `62d0f84c…`, skill
   reports `A VLN stop is in progress`, MCP releases only `62d0f84c…`; no
   new task starts.
4. After barrier release, old stop sees recovery record retired and skips
   backend stop; trace records `target invocation already finished`, no
   `stop_reference`; revoke entries contain only the old run ID.
5. New task run `babcfcae…` / token `5a28d3d9…` completes with a distinct
   run ID; its run ID never appears in `revoked_entries`.

Planner phases:

- Planner old run `00363d65…` / token `ad34d8d7…` commits, blocks first PD
  drive; stop targets active record; during revoke barrier old task completes
  and releases token; early navigate token `31178b20…` is refused and
  released; after barrier release old stop result is `requested=False
  error=target invocation already finished`; `navigation.cancel_goal` count
  and zero-velocity publish count do not increase after the barrier; old run
  revoked only. New task run `7a23bdf9…` / token `0ce32ea5…` starts and
  completes with its own cleanup counted once.

Exact-target fallback case:

- Legacy fake backend exposes only `stop_reference(cleanup=False)`. Active
  stop run `12cff5cb…` / token `625148f3…` with exact `run_id` raises
  TypeError at signature binding; fixed code returns
  `backend_stop_error=reference_stop_run_id_unsupported`, no unscoped
  `cleanup=False` call occurs (`False not in stop_cleanup_args`), and stop
  reports not-confirmed. Internal cleanup later uses `cleanup=True`.

### Integration verification

`evidence/green/rework_03_all_new_tests.log` (9 passed),
`evidence/green/phase_trace_detailed.log` (instrumented 9 passed),
`evidence/green/phase_trace.log` (MCP diagnostics 9 passed).
Combined lifecycle integration: `evidence/regression/integration_lifecycle.log`
— 99 passed. Previous frozen regressions 85/39/59/32 remain green.

---

## Cross-cutting invariants I1–I6 verification

| Invariant | Evidence / behavior |
|---|---|
| I1 any possibly-moving invocation retains its motion token | Navigation background holds provisional→committed exact token; recovery holds exact instant token; tests assert registry holder equals exact token at every active phase |
| I2 rejected/failed/duplicate invocation cannot replace active holder | Same-tool takeover disabled independently for navigation and recovery; duplicate recovery/navigation refused before RPC; exact-token release only |
| I3 release only after original termination or explicit start rollback | Background rollback releases exact own token and fails runtime; recovery token released only after invocation returns; stop waits exact token release; tests B1/B2 and A/C |
| I4 committed invocation does not lose authority on RPC loss/timeout | MCP exception path preserves committed token and reports uncertainty; B3 asserts holder remains, other movement refused, no auto-restart, stop later releases |
| I5 old stop/cancel/revoke/cleanup has no backend side effect on newer task | Pending stop barrier + lifecycle lock backend serialization + exact run/handle targets + TypeError fail-closed; C active/recovery/planner tests assert zero velocity/cancel/revoke/stop_reference counts unchanged and new task unaffected |
| I6 unconfirmed stop/release reported truthfully | Stale/finished stop returns not-confirmed (`requested=False`, error `target invocation already finished`), stale cleanup retry error, unavailable/exception/negative ack never STOPPED; physical_rest unchanged |

## Frozen functionality

RR3 strict backend ack semantics, RR4 action-associated observation
freshness, and R1 exact observation identity are unchanged. No recovery
planner extension, observation snapshot/pin, automatic re-authorization/retry,
upstream sync, V2/RLInf, M3-06B, real robot, GPU simulator or model-weight
change was made.

## Regression summary

- `evidence/regression/original_85_tests.log` — 85 passed.
- `evidence/regression/rework_01_39_tests.log` — 39 passed.
- `evidence/regression/mcp_capability_59_tests.log` — 59 passed.
- `evidence/regression/rework_02_32_tests.log` — 32 passed.
- `evidence/green/rework_03_all_new_tests.log` — 9 passed.
- `evidence/regression/integration_lifecycle.log` — 99 passed (combined new +
  previous overlapping integration suite, not added to unique total).
- CDP real Chromium ×3 — 1 passed each.
- Ruff — all checks passed; scoped Mypy on 8 changed production files —
  success (unmodified `active_vln/skill.py` retains two pre-existing baseline
  errors when fully followed).

Unique test count across required suites: previous 167 + 9 new REWORK-03
tests = **176** (overlaps not double-counted).
