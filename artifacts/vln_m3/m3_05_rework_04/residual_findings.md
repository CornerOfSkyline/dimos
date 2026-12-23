# M3-05-REWORK-04 — Residual Findings B1/B2/B3

Source: independent Gate Review
`https://github.com/CornerOfSkyline/dimos/pull/34#pullrequestreview-6476361162`
(verdict `REWORK_REQUIRED`, merge `NOT_AUTHORIZED`).

- Repository: `CornerOfSkyline/dimos` (PR #34)
- Frozen task baseline: `main @ 634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- Frozen starting head: `6a0f54e41ac28514eede8946b31f45805aa51212`
- Branch: `task/m3-05-native-vln-integration` (normal commits only)
- Implementation SHA: `9ebcc4f1300519ab0efb907b298ada51f782d891`
- Final PR head: trailing report-binding commit on top of the evidence commit
- Execution status: `REVIEW_READY` (independent Gate re-review required)
- PR #34 merge: `NOT_AUTHORIZED`; PR #36 untouched and `NOT_AUTHORIZED`

Scope is limited to residual B/authority finalization (B1/B2/B3). REWORK-03 A
and C are accepted and were not redesigned or expanded. RR3 strict backend
acknowledgement, RR4 action-associated observation freshness, R1 exact
observation identity, `capture_hz=2.0`, no snapshot/pin and no
re-authorization/retry remain frozen.

RED evidence was produced by copying the final
`dimos/dimos/agents/mcp/test_rework_04_mcp.py` into a detached temporary
worktree at the frozen starting head `6a0f54e4` and running it there before any
fix. GREEN logs come from the committed implementation SHA above. This document
records implementation evidence; it does not declare a Gate verdict.

## Finding result matrix

| ID | Residual finding | RED evidence (frozen 6a0f54e4) | GREEN evidence (9ebcc4f1) | Status |
|---|---|---|---|---|
| B1 | Check-then-act provisional cleanup vs commit race (`is_committed` → `release_by_token`) | F1 failed (token lost); F2 registry failed (`abort_if_uncommitted` absent); F2 MCP passed baseline | 3 passed (`B1_atomic_commit_abort_green.log`) | IMPLEMENTED — awaiting review |
| B2 | Handler timeout/transport/cancel/finally must use one atomic disposition; no early release of committed token | F3 failed (token released on cancellation); F4 passed baseline | 2 passed (`B2_handler_finalization_green.log`) | IMPLEMENTED — awaiting review |
| B3 | Same authority protocol for instant `execute_vln_recovery_option`; no Agent-visible background bypass | F5 failed (token released on timeout); F6 failed (token released on cancellation); F10 failed (token released on timeout/stop); F7/F8/F9 passed baseline | 4 passed (`B3_recovery_authority_green.log`) + 2 passed (`F8_F9_isolation_green.log`) | IMPLEMENTED — awaiting review |

All 11 new tests: RED `6 failed, 5 passed`
(`evidence/red/rework_04_all_new_tests_red.log`); GREEN `11 passed`
(`evidence/green/rework_04_all_new_tests_green.log`).

## Deterministic F1–F10 matrix

All new tests use actual MCP `handle_request`, real `CapabilityRegistry`, and
`NativeVlnSkill` (real `ReferenceWorld` recovery/action paths for F5/F6/F7/F10),
with deterministic Event/barrier synchronization and no random sleeps.

| Case | Test | RED on 6a0f54e4 | GREEN on 9ebcc4f1 | What it proves |
|---|---|---|---|---|
| F1 | `test_f1_commit_wins_abort_race_preserves_worker_token` | FAILED: `holder_token` `None` (handler released after worker commit won) | PASSED | Commit wins atomic race; handler abort preserves exact committed token; competing motion refused; explicit stop confirms exact release |
| F2 | `test_f2_registry_abort_wins_late_commit_fails_atomic` + `test_f2_mcp_abort_wins_late_worker_commit_no_motion_and_next_starts` | Registry: FAILED `AttributeError` (no atomic abort method); MCP baseline passed | PASSED (2) | Atomic abort wins; late commit rejected; repeat idempotent; commit idempotent; MCP late worker commit moves nothing and next task starts |
| F3 | `test_f3_committed_background_rpc_cancellation_preserves_token` | FAILED: token `None` after `CancelledError` | PASSED | Committed background token survives caller handler cancellation; competing motion refused; stop releases |
| F4 | `test_f4_uncommitted_background_rpc_cancellation_aborts_provisional` | Baseline passed | PASSED | Uncommitted provisional token atomically aborted on caller cancellation; late worker commit fails, no motion; next task starts |
| F5 | `test_f5_instant_recovery_rpc_timeout_preserves_token_until_actual_completion` | FAILED: token `None` after recovery RPC timeout | PASSED | Committed instant recovery token survives RPC timeout while action runs; competing motion refused; actual recovery completion releases exact token |
| F6 | `test_f6_instant_recovery_rpc_cancellation_preserves_token_until_stop` | FAILED: token `None` after recovery handler cancellation | PASSED | Committed recovery token survives `CancelledError`; exact stop targets original recovery token, revokes before action release, no later primitive, result `RECOVERY_REVOKED`, stop confirmed only after actual completion/release |
| F7 | `test_f7_normal_background_and_recovery_completion_release_exact_token` | Baseline passed | PASSED | Normal background completion and normal instant recovery completion each release their exact token and leave registry empty |
| F8 | `test_f8_old_token_cleanup_cannot_release_new_token` | Baseline passed | PASSED | Old handler cleanup for old token cannot release new holder token; competing motion refused; stop new task releases |
| F9 | `test_f9_competing_motion_request_rejected_while_authority_held` | Baseline passed | PASSED | Competing motion tool refused while native authority held, holder unchanged, stop releases |
| F10 | `test_f10_stop_during_uncertain_recovery_timeout_revokes_and_releases` | FAILED: token `None` after timeout before stop | PASSED | After recovery timeout, live exact token survives; stop targets original recovery token, revokes exact run, no later action, result `RECOVERY_REVOKED`, stop returns `STOPPED` with confirmed release only after actual completion |

F1/F2/F3/F5/F6/F10 RED failures are token-loss assertions on the old production
head, not harness errors. F2 MCP/F4/F7/F8/F9 are documented baseline/boundary
cases that guard behavior the old handler happened to satisfy and must remain
true after atomic finalization.

## B1 — Atomic commit/abort race

### Root cause

`_handle_tools_call` decided conditional cleanup by calling
`cap_registry.is_committed(uses[0], acquire_token)` and later, in a separate
`finally` operation, calling `release_by_token(acquire_token)`. A worker commit
could interleave between the check and the release, causing the handler to
release an already-committed live motion token (F1).

### Fix

- `CapabilityRegistry.abort_if_uncommitted(capability, token)` performs the
  state check and hold removal in one `_cond` critical section. If the exact
  token is committed or no longer holds `capability`, it returns false and does
  nothing. If provisional, it removes every hold of that exact token, discards
  it from `_committed`, notifies waiters and returns true.
- `commit` remains exact-token/idempotent under the same lock. Commit wins →
  abort sees committed and preserves; abort wins → late commit sees no holder
  and returns false.
- MCP authority `finally` calls `abort_if_uncommitted`; no production handler
  uses `is_committed` → `release_by_token`.
- Audit table: `authority_state_machine.md`.

### Files

`dimos/dimos/agents/capabilities.py`, `dimos/dimos/agents/mcp/mcp_server.py`.

## B2 — All MCP handler paths, cancellation, honest uncertainty

### Root cause

The old exception path for `background_commit_required` only handled
`Exception` and required `is_committed`; `asyncio.CancelledError` inherits
`BaseException`, bypassed the except branch, and the `finally` released the
committed token. Normal return also inferred ownership from `is_committed` and
could leak a provisional hold if a skill returned before commit.

### Fix

- Generalized `authority_commit_required` skill metadata (with legacy
  `background_commit_required` implying it). Authority skills acquire
  provisional tokens; MCP sets `require_authority_commit=True` in skill context
  and passes `committed=False`.
- `caps_provisional` is initialized for the handler's own acquisition and
  finalized in one `finally` operation for all exits: normal return, RPC
  `TimeoutError`/transport `Exception`, propagating `asyncio.CancelledError`,
  and cleanup after early return.
- Authority RPC exceptions return honest uncertainty text: outcome uncertain,
  authority not released by RPC failure, task may still be running, query
  status or call stop instead of restarting. No auto retry/restart, no claim
  motion stopped, no force release.
- `CancelledError` is never caught or swallowed; `finally` atomically aborts
  only an uncommitted provisional token, preserving a committed one.
- Legacy non-authority skills retain existing normal background stream handoff
  and exact-token release; stop preemption keeps the first structured stop
  result and its existing behavior.

### Files

`dimos/dimos/agents/annotation.py`, `dimos/dimos/core/module.py`,
`dimos/dimos/agents/mcp/mcp_server.py`.

## B3 — Instant recovery authority protocol

### Root cause

`execute_vln_recovery_option` had no commit/release protocol of its own. It was
instant lifecycle with no tool stream, acquired provisionally only when
`background_commit_required` (it was not), and the MCP handler released its
token on timeout/cancellation while the recovery worker could still be running.
Changing it into an Agent-visible background tool was explicitly forbidden.

### Fix

- Add independent `authority_commit_required` metadata on `@skill` / `SkillInfo`
  and decorate `execute_vln_recovery_option` with it while keeping
  `lifecycle="instant"`. The tool remains synchronous/instant to the Agent.
- Recovery worker registers its exact recovery invocation, validates
  authorization and snapshots pre-action observation, then positively commits
  its exact acquire token through `McpServer.commit_background_capability`
  before `world.execute_recovery_option`. Commit failure releases only its own
  exact token, starts no world motion and returns `capability_commit_failed`.
- A nested `finally` releases the exact worker-owned token only after actual
  recovery execution and observation validation reach their terminal boundary
  (including exceptions), then clears the recovery record and sets
  `record.teardown_done`.
- Handler timeout/cancellation leaves the committed exact token held; competing
  motion is refused. `stop_vln` still targets the original recovery record and
  token, revokes before waiting, prevents later primitives, reports stop
  confirmation only after actual completion and proven release; no false
  `STOPPED`/`physical_rest`/release claims.
- Navigation background paths retain worker commit before thread start, exact
  rollback on commit/init failure, and tool-stream terminal exact release.
- Audit table and every path: `authority_state_machine.md`.

### Files

`dimos/dimos/agents/annotation.py`, `dimos/dimos/core/module.py`,
`dimos/dimos/navigation/experimental/native_vln/skill.py`,
`dimos/dimos/agents/mcp/mcp_server.py`.

## Regression and static checks (implementation SHA 9ebcc4f1)

| Check | Result | Log |
|---|---|---|
| All new REWORK-04 tests | 11 passed | `evidence/green/rework_04_all_new_tests_green.log` |
| B1 group | 3 passed | `evidence/green/B1_atomic_commit_abort_green.log` |
| B2 group | 2 passed | `evidence/green/B2_handler_finalization_green.log` |
| B3 group | 4 passed | `evidence/green/B3_recovery_authority_green.log` |
| F8/F9 group | 2 passed | `evidence/green/F8_F9_isolation_green.log` |
| Original M3-05.2 regression | 85 passed | `evidence/regression/original_85_tests.log` |
| REWORK-01 suite | 39 passed | `evidence/regression/rework_01_39_tests.log` |
| MCP/Capability suite | 59 passed | `evidence/regression/mcp_capability_59_tests.log` |
| REWORK-02 suite | 32 passed | `evidence/regression/rework_02_32_tests.log` |
| REWORK-03 suite | 9 passed | `evidence/regression/rework_03_9_tests.log` |
| Combined lifecycle integration (new + prior suites) | 110 passed | `evidence/regression/integration_lifecycle.log` |
| Real Chromium cockpit CDP run 1 | 1 passed | `evidence/regression/cdp_run_1.log` |
| Real Chromium cockpit CDP run 2 | 1 passed | `evidence/regression/cdp_run_2.log` |
| Real Chromium cockpit CDP run 3 | 1 passed | `evidence/regression/cdp_run_3.log` |
| Ruff on changed Python files | All checks passed | `evidence/static/ruff.log` |
| Scoped Mypy on touched production files | Success, 8 files | `evidence/static/mypy.log` |

Deduplicated unique test count across the required suites is **187** (original
176 + 11 new REWORK-04 tests; overlaps counted once; combined 110-test
integration run is an overlapping subset and adds no unique tests). CDP runs
assert connected session, 64×64 decoded canvas, fps badge and PNG. Mypy is
scoped with `--follow-imports=silent`; full import following retains the two
pre-existing errors in unmodified `active_vln/skill.py`.

## Frozen contracts and scope

RR3 strict backend acknowledgement, RR4 action-associated observation freshness
and R1 exact observation identity were not modified. No snapshot/pin, automatic
recovery re-authorization/retry, planner/observation feature change, upstream
sync, M3-06B, V2/RLInf, real robot, GPU simulation, model inference or Isaac
weight change was made. `ReferenceWorldConfig.capture_hz` remains 2.0. No file
under `dimos_repo_git_backup/` or user operational scripts/certs was touched.
