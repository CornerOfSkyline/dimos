# M3-05-REWORK-05 Execution Report

## Identification

- **Task ID:** M3-05-REWORK-05 (Admission Cancellation Closure)
- **PR:** https://github.com/CornerOfSkyline/dimos/pull/34
- **Review:** https://github.com/CornerOfSkyline/dimos/pull/34#pullrequestreview-6477093624
  (`REWORK_REQUIRED`, merge `NOT_AUTHORIZED`)
- **Branch:** `task/m3-05-native-vln-integration`
- **Task baseline (`base_sha`):** `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- **Frozen starting head:** `ac197635e4039513a48cbd82666a614869710661`
- **Implementation SHA:** `bbdf65f18c6a5c21e72a12161d111ca5d53a290a`
- **Evidence SHA (`head_sha` in JSON):** `12a8f735c3f18e3294b94172ac48b560ac86b3ed`
- **Final PR head:** trailing report-binding commit on top of the evidence SHA
  (only files in this task evidence directory change)
- **Execution status:** `REVIEW_READY` (independent Gate re-review required)
- **Merge authorization:** NOT AUTHORIZED

## Admission cancellation fix

`_handle_tools_call` runs `CapabilityRegistry.acquire` in an executor thread.
Cancelling the awaiting handler does not stop that thread. Admission was
previously outside the authority finalizer, so cancellation while waiting for
acquisition could leave an unowned provisional token (already acquired before
executor return, or acquired late after handler exit), block later movement,
and dispatch zero skill RPCs.

The fix adds a thread-safe `_AdmissionCancellationGuard` per authority-required
admission before submitting the executor call:

- Handler cancellation during admission sets the guard's `_cancelled` marker
  under its dedicated lock, atomically calls
  `CapabilityRegistry.abort_if_uncommitted(capability, exact_token)`, and
  re-raises `asyncio.CancelledError` without waiting for or joining the
  acquiring thread and without reaching worker RPC dispatch.
- The executor wrapper checks the same marker after `CapabilityRegistry.acquire`
  returns success; if the handler was cancelled, it atomically aborts its own
  late provisional exact token before returning to asyncio.
- Commitment is impossible before admission dispatch; the atomic registry
  operation still preserves committed tokens and exact-token matching prevents
  old cleanup from releasing a newer holder.
- No force release, name-based release, automatic retry, TTL cleanup, or legacy
  behavior change is introduced. Legacy non-authority skills create no guard.

The full ACQUIRING phase transition table, cancellation marker/thread
coordination, linearization boundary, lock ordering, and required proof are in
`admission_cancellation.md`.

## AC1–AC5 RED/GREEN matrix

All tests use actual MCP `handle_request`, real `CapabilityRegistry` with
deterministic Event/Condition gates and observations, and real `NativeVlnSkill`
call chains. No random sleep controls race ordering.

| Case | Frozen `ac19763` RED | Implementation `bbdf65f1` GREEN |
|---|---|---|
| AC1 cancel after acquire success, before executor return | FAILED: provisional holder remained after handler cancellation | PASSED |
| AC2 cancel before executor acquire; late acquire follows | FAILED: executor completed late acquire without cleanup | PASSED |
| AC3 cancel while waiting other short holder release | FAILED: holder release led to late orphan token | PASSED |
| AC4 new legitimate movement after cancellation; old late cleanup isolation | FAILED: old provisional token blocked new movement | PASSED |
| AC5 normal acquisition and committed worker lifecycle unchanged | PASSED baseline | PASSED |

RED summary: `evidence/red/rework_05_all_new_tests_red.log`
(**4 failed, 1 passed**). GREEN summary:
`evidence/green/rework_05_all_new_tests_green.log` (**5 passed**). Group logs:
AC1/AC2 2 passed, AC3 1 passed, AC4 1 passed, AC5 1 passed.

Verified assertions:

- `CancelledError` propagates (`task.cancelled()` true).
- Canceled request worker RPC count is zero (and no world action occurred).
- Handler-side cancellation abort and executor-thread late cleanup both use
  exact-token atomic `abort_if_uncommitted`; no provisional token remains.
- AC3 cancellation returns promptly while the other holder remains held, and
  holder release causes late acquire followed by exact cleanup.
- AC4 new movement acquires, commits, refuses competing motion, and stops with
  confirmed release; old late cleanup does not touch the new token.
- AC5 normal acquisition, committed worker, competing-motion refusal, stop
  release, and a fresh subsequent normal acquisition are unchanged.

## Frozen regression and build checks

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
+ 5 new REWORK-05 tests; overlapping tests counted once; 110 integration is an
overlapping subset). CDP runs assert connected session, 64×64 decoded canvas,
fps badge and PNG. Mypy is scoped with `--follow-imports=silent`; fully
following imports retains two pre-existing errors in unmodified
`active_vln/skill.py`.

## Frozen contracts and scope

REWORK-04 B1/B2/B3 and previously accepted A/C, R1–R6 and RR1–RR4 mechanisms
were not redesigned. RR3 strict backend acknowledgement, RR4 action-associated
observation freshness, R1 exact observation identity, `capture_hz=2.0` and no
snapshot/pin remain unchanged. No VLN lifecycle redesign, stop/recovery/
freshness semantic change, PR #36/Issue #35 mutation, upstream sync, M3-06B,
V2/RLInf, model/Isaac/GPU environment change, real model inference, GPU
simulation, or real robot connection/probing/control was performed.

The prior REWORK-04 canonical report was renamed content-identically to
auxiliary `m3_05_rework_04_execution_report.json`; this task keeps the single
canonical `execution_report.json`.

- Evidence manifest: `MANIFEST.sha256`.
- PR #34 merge NOT AUTHORIZED; PR #36 untouched and NOT AUTHORIZED.
