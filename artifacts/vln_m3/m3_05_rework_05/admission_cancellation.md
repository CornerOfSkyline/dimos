# M3-05-REWORK-05 — Admission Cancellation Closure

- Repository: `CornerOfSkyline/dimos`, PR #34
- Branch: `task/m3-05-native-vln-integration`
- Frozen baseline: `main @ 634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- Frozen starting head: `ac197635e4039513a48cbd82666a614869710661`
- Independent Gate Review: `https://github.com/CornerOfSkyline/dimos/pull/34#pullrequestreview-6477093624`
- Implementation SHA: `bbdf65f18c6a5c21e72a12161d111ca5d53a290a`
- Execution status: `REVIEW_READY` (independent Gate re-review pending)
- Merge: `NOT_AUTHORIZED`

Scope is limited to authority-required MCP admission cancellation. REWORK-04
B1/B2/B3 and previously accepted A/C, R1–R6, RR1–RR4 mechanics are frozen.
RR3/RR4/R1, `capture_hz=2.0`, no snapshot/pin, no retry/re-authorization, and
all existing stop/recovery/freshness semantics are unchanged.

## Root cause

`_handle_tools_call` performs capability admission in an executor thread:

```python
conflict = await asyncio.get_event_loop().run_in_executor(None, _acquire)
```

Cancelling the awaiting handler task does not stop an already-running
executor thread. Admission occurred before the later `try/finally` authority
finalizer, so if the handler was cancelled while waiting for the acquire:

- Case A: the executor had already acquired the provisional token but had not
  yet returned to the handler; the handler exited and the late return left an
  unowned provisional token in the registry.
- Case B: the executor had started but had not yet acquired when the handler
  was cancelled; the executor subsequently acquired the provisional token with
  no owner.
- Waiting on another short-lived holder had the same effect when the holder
  later released and the executor acquired late.

In both cases the registry holder remained `navigate_with_vln`, uncommitted,
the skill RPC was never called, and later legitimate movement was refused by
the orphan hold. Moving the existing `try/finally` earlier is insufficient:
the handler `finally` can finish before the executor thread acquires.

## Design and linearization

A per-admission `_AdmissionCancellationGuard` is created in
`dimos/dimos/agents/mcp/mcp_server.py` before submitting the acquire to the
executor, holding the authoritative invocation's exact `acquire_token` and
capability.

### Guard state and operations

- `_cancelled` is protected by a dedicated `threading.Lock`.
- Handler cancellation path (`_await_acquire` catching
  `asyncio.CancelledError`):
  1. Calls `guard.cancel()`: sets `_cancelled = True` under the guard lock,
     then calls `CapabilityRegistry.abort_if_uncommitted(capability, token)`
     for its exact provisional token.
  2. Logs but does not mask any cleanup exception, then re-raises
     `CancelledError` unconditionally.
  3. Does not join/await/wait for the executor thread. It never reaches the
     worker RPC dispatch because the exception propagates out of admission.
- Executor completion path (`_acquire_guarded`):
  1. Calls `CapabilityRegistry.acquire(...)` normally.
  2. If acquisition succeeded, calls `guard.finish_acquire(acquired=True)`:
     reads `_cancelled` under the same guard lock and, if set, calls
     `CapabilityRegistry.abort_if_uncommitted(capability, token)` for its own
     late-provisional token before returning to asyncio.
  3. If acquisition returned conflict/timeout/failure, `acquired=False` and
     no token cleanup is required.
- `abort_if_uncommitted` is the existing registry-lock atomic operation: it
  removes all holds of that exact token only while the exact holder token
  matches and the token is not committed. Committed tokens return false and
  are preserved; a stale token never matches a newer holder.

### Linearization boundary (ACQUIRING phase)

| Transition | Caller / path | Atomic boundary | Exact-token / state check | Cancellation / normal handling | Idempotency and isolation |
|---|---|---|---|---|---|
| `ABSENT -> ACQUIRING` | `_handle_tools_call` creates `_AdmissionCancellationGuard(registry, uses[0], acquire_token)` and submits `_acquire_guarded` to executor | Guard `_cancelled` initialized false; token unique UUID | no registry hold yet; guard pins exact token/capability | cancellation marker exists before executor can run | token exact; no shared state |
| `ACQUIRING -> ABSENT` | Executor `CapabilityRegistry.acquire` returns conflict/timeout or raises | registry `_cond` inside acquire; no hold installed on conflict | no token held | normal refusal path unchanged | conflict refusal unchanged; no cleanup needed |
| `ACQUIRING -> PROVISIONAL` (normal, not cancelled) | Executor registry acquire succeeds; `finish_acquire` reads `_cancelled == False` | registry `_cond` acquire result; guard lock read | exact token becomes held provisional (`committed=False`) | normal handler continues to worker dispatch, then REWORK-04 provisional→committed/finalization transition table applies | normal acquisition/stop semantics unchanged; legacy non-authority skills never create guard |
| `ACQUIRING -> PROVISIONAL -> ABORTED` (Case A) | Executor acquired exact provisional token; handler is cancelled before executor returns | Handler sets `_cancelled=True` under guard lock, then registry `_cond` atomic abort | handler abort checks exact holder token and uncommitted state; removes exact token | handler re-raises `CancelledError`; no worker RPC; executor late return sees `_cancelled=True`, calls atomic abort (no-op idempotent) | exact token only; no wait on executor |
| `ACQUIRING(cancelled) -> PROVISIONAL -> ABORTED` (Case B) | Handler cancelled before executor acquires; executor later acquires | Handler marks `_cancelled=True` and atomic abort on absent token (no-op); executor acquire result then `finish_acquire` reads `_cancelled=True` and atomically aborts its own late provisional token | exact holder token match required; removes only exact token | handler returns `CancelledError` immediately; executor bounded by registry timeout; late token has final cleanup | old late token exact; new token unaffected |
| `ACQUIRING(cancelled, waiting holder) -> PROVISIONAL -> ABORTED` | Handler cancelled while executor waits in `Registry.acquire` condition on another short holder; holder later releases | Handler marks `_cancelled=True`; executor wakes after holder release, acquires provisional, then `finish_acquire` sees marker and atomically aborts | exact token only; committed other/new holder never touched | no handler wait for holder/thread; `CancelledError` propagates; holder release causes late acquire and immediate exact abort | holder token unchanged until explicit release; new movement gets distinct token |
| `ACQUIRING -> PROVISIONAL -> COMMITTED` | Only normal uncancelled admission reaches dispatch; worker then commits per REWORK-04 | registry `_cond` commit; guard is not cancelled | exact token holder + positive worker commit | cancellation during worker RPC is handled by REWORK-04 committed/provisional finalizer, not admission guard | committed token unaffected by admission cleanup; old token cannot affect new |
| `PROVISIONAL -> ABORTED` (handler after cancel) | Handler `guard.cancel()` atomic abort | registry `_cond` | exact holder + not committed; removes all holds whose token equals exact token | cleanup exception logged; `CancelledError` always re-raised | repeated cancel/abort idempotent |

### Why both sides are required

- Handler abort alone cannot cover Case B/waiting-holder: the executor may
  acquire after the handler's abort ran and finished.
- Executor post-acquire check alone cannot guarantee immediate cleanup in
  Case A and cannot avoid holding a provisional token until the executor
  returns; handler abort closes that window without waiting for the thread.
- Both use the same cancellation marker and the same exact-token atomic
  registry operation. Whichever cleanup observes the hold first removes it;
  the other cleanup is an idempotent no-op. The linearization point is the
  registry `_cond` critical section for the exact token; the cancellation
  marker read is always protected by the guard lock, and setting the marker
  happens before any handler abort.

### No indefinite waits / no unsafe fallback

- The handler never calls `join`/`wait` on the acquiring thread or executor.
  `guard.cancel()` only performs the short registry atomic abort; the exception
  then propagates immediately.
- The executor's own `CapabilityRegistry.acquire` is bounded by the existing
  `cap_acquire_timeout`; a conflict/timeout returns no hold. If a holder
  releases later, the late provisional acquisition is immediately cleaned.
- No TTL force release, no name-based release, no global force release, and
  no automatic retry are used. Cleanup always uses the exact `acquire_token`.
- Legacy non-authority skills have no guard (`admission_guard is None`); their
  default takeover and lifecycle paths are unchanged.

## Deterministic AC1–AC5 evidence

All tests use actual MCP `handle_request`, real `CapabilityRegistry`
(subclass instrumentation only supplies deterministic Event/condition gates and
observations), and real `NativeVlnSkill` background call chain. No random
sleeps control race ordering.

| Case | Test | RED on frozen `ac19763` | GREEN on `bbdf65f1` |
|---|---|---|---|
| AC1 | `test_ac1_cancel_after_acquire_before_executor_returns_no_orphan` | FAILED: `snapshot()` still `{'movement': 'navigate_with_vln'}` after cancel (executor acquired, handler exit left provisional token) | PASSED |
| AC2 | `test_ac2_cancel_before_late_acquire_cleans_late_token` | FAILED: executor abort observation false; late acquire orphaned token | PASSED |
| AC3 | `test_ac3_cancel_while_waiting_holder_release_no_late_orphan` | FAILED: executor abort observation false after holder release; late acquire orphaned token | PASSED |
| AC4 | `test_ac4_cancel_then_new_movement_late_cleanup_isolated` | FAILED: old provisional token still held (`snapshot()` non-empty), blocking new movement | PASSED: new task starts/commits, old late cleanup does not release new holder |
| AC5 | `test_ac5_normal_admission_and_committed_worker_lifecycle_unchanged` | PASSED baseline | PASSED |

RED summary (`evidence/red/rework_05_all_new_tests_red.log`):
**4 failed, 1 passed** (AC1, AC2, AC3, AC4 failed; AC5 baseline passed).
GREEN summary (`evidence/green/rework_05_all_new_tests_green.log`):
**5 passed**. Group logs: AC1/AC2 2 passed, AC3 1 passed, AC4 1 passed,
AC5 1 passed.

Assertions verified by AC1–AC5:

- `CancelledError` propagates (`_async_cancel_handler` returns
  `task.cancelled() is True`).
- Canceled request worker RPC call count is zero (`rpc_calls[...].calls == []`
  and world action calls zero).
- No provisional token remains after both Case A and late Case B cleanup;
  handler-side and executor-side exact abort observations are recorded against
  their distinct threads.
- While another short holder holds `CAP_MOVEMENT`, cancellation returns
  promptly without waiting for that holder; holder release is followed by
  exact cleanup of the late acquisition.
- New legitimate movement acquires its own token, starts, commits, refuses
  competing motion, and releases via normal stop; stale old cleanup cannot
  release it.
- AC5 verifies normal uncanceled acquisition, worker commit, competing motion
  refusal, confirmed stop release, and a fresh subsequent normal acquisition.

## Frozen regression and static results

| Check | Result | Log |
|---|---|---|
| New REWORK-05 tests | 5 passed | `evidence/green/rework_05_all_new_tests_green.log` |
| Original 85-test suite | 85 passed | `evidence/regression/original_85_tests.log` |
| REWORK-01 39-test suite | 39 passed | `evidence/regression/rework_01_39_tests.log` |
| MCP/Capability 59-test suite | 59 passed | `evidence/regression/mcp_capability_59_tests.log` |
| REWORK-02 32-test suite | 32 passed | `evidence/regression/rework_02_32_tests.log` |
| REWORK-03 9-test suite | 9 passed | `evidence/regression/rework_03_9_tests.log` |
| REWORK-04 11-test suite | 11 passed | `evidence/regression/rework_04_11_tests.log` |
| Existing 110-test lifecycle integration | 110 passed | `evidence/regression/integration_lifecycle_110.log` |
| Real Chromium cockpit CDP ×3 | 1 passed each | `evidence/regression/cdp_run_1..3.log` |
| Ruff changed Python files | All checks passed | `evidence/static/ruff.log` |
| Scoped Mypy touched production files | Success, 8 files | `evidence/static/mypy.log` |

Deduplicated unique test count across required suites is **192** (previous 187
+ 5 new REWORK-05 tests; overlap counted once; 110 integration is an
overlapping subset). Mypy remains scoped with `--follow-imports=silent`;
fully following imports retains two pre-existing errors in unmodified
`active_vln/skill.py`. CDP runs assert connected session, 64×64 decoded
canvas, fps badge and PNG.

## Frozen contracts and scope compliance

- REWORK-04 B1/B2/B3 atomic commit/abort, handler timeout/exception/cancel
  finalization, and instant recovery authority lifecycle were not redesigned.
- Previously accepted A/C and R1–R6, RR1–RR4 mechanisms are unchanged.
- No VLN lifecycle redesign, snapshot/pin, `capture_hz` change, observation
  identity change, stop/recovery/freshness semantic change, upstream sync,
  PR #36/Issue #35 mutation, M3-06B, V2/RLInf, model/Isaac/GPU change, model
  inference, GPU simulation, or real robot connection/probing/control.
- Prior REWORK-04 canonical report was renamed content-identically to
  auxiliary `m3_05_rework_04_execution_report.json`; this task keeps the
  single canonical `execution_report.json` in its own archive.
