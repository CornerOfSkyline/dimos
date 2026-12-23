# M3-05-REWORK-03 Execution Report

## Identification

- **Task ID:** M3-05-REWORK-03
- **PR:** https://github.com/CornerOfSkyline/dimos/pull/34
- **Review:** https://github.com/CornerOfSkyline/dimos/pull/34#pullrequestreview-6475232370
  (`REWORK_REQUIRED`, merge `NOT_AUTHORIZED`)
- **Branch:** `task/m3-05-native-vln-integration`
- **Task baseline (`base_sha`):** `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- **Rework starting head:** `bfcf053494cc0d704d2b9c507d6b8809fcda19ed`
- **Implementation SHA:** `498ba8528b0a0e2dbe082e3f73cb746b25a902f7`
- **Evidence SHA (`head_sha` in JSON):** `1bda1dbc561a0eb6a76d06660e984fdb4a506629`
- **Final PR head:** trailing report-binding commit on top of the evidence SHA
  (only files inside this task evidence directory change)
- **Execution status:** `REVIEW_READY` (independent Gate re-review required)
- **Merge authorization:** NOT AUTHORIZED

## A/B/C matrix

| ID | Residual finding | RED | GREEN | Status |
|---|---|---|---|---|
| A | Exclusive motion authority for instant recovery | 1 failed | 1 passed | IMPLEMENTED — awaiting review |
| B | Committed authority survives post-commit RPC response loss | B3 failed; B1/B2/B4 baseline passed | 4 passed | IMPLEMENTED — awaiting review |
| C | Stop backend side-effect isolation | 4 failed | 4 passed | IMPLEMENTED — awaiting review |

Root cause → reproduction → design → implementation → RED/GREEN →
integration and I1–I6 invariant mapping are in `residual_findings.md` and
`design_decisions.md`.

## Deterministic MCP verification and phase trace

All new tests use actual MCP `handle_request`, real `CapabilityRegistry`,
`NativeVlnSkill`, real `ReferenceWorld` recovery/action paths where relevant,
and deterministic Event barriers/fault injection. Key phase assertions:

- **A:** duplicate recovery rejected with no second RPC and no T2 install;
  registry still exact T1; third movement refused; MCP stop targets exact T1
  and run ID, revokes before barrier release, executes no second primitive,
  releases T1 only after invocation exit; new navigation then starts.
- **B:** B1 init failure releases own token with no task; B2 post-commit
  pre-thread rollback settles run FAILED and releases exact token; B3 lost
  post-commit response preserves exact live token, refuses other movement,
  returns uncertainty error with no auto-restart, and later stop releases;
  B4 stale exception cannot release newer T2 holder.
- **C:** active, recovery, and planner tests place a barrier in exact-run
  revoke after target capture; while barrier is held a new MCP task attempt
  is refused; old task retires naturally; after barrier release stale stop
  reports `target invocation already finished`, issues no zero velocity,
  `cancel_goal`, `stop_reference`, or revoke against the newer run, and
  removes the barrier; new task then starts normally. Exact-target TypeError
  fallback reports `reference_stop_run_id_unsupported` and never makes an
  unscoped `cleanup=False` call.

`evidence/green/phase_trace_detailed.log` records the actual holder tokens,
committed/processed tokens, run/invocation IDs, stop targets, backend
request/handled/ack/error values and refusal events from the instrumented
deterministic run; `phase_trace.log` records the MCP runtime diagnostics run.
Both passed 9/9.

## Regression and build checks

| Check | Result | Log |
|---|---|---|
| New REWORK-03 tests | 9 passed | `evidence/green/rework_03_all_new_tests.log` |
| Original 85-test regression | 85 passed | `evidence/regression/original_85_tests.log` |
| Original REWORK-01 39-test suite | 39 passed | `evidence/regression/rework_01_39_tests.log` |
| Original MCP/Capability 59-test suite | 59 passed | `evidence/regression/mcp_capability_59_tests.log` |
| Original REWORK-02 32-test suite | 32 passed | `evidence/regression/rework_02_32_tests.log` |
| Combined lifecycle integration | 99 passed | `evidence/regression/integration_lifecycle.log` |
| CDP real Chromium ×3 | 1 passed each | `evidence/regression/cdp_run_1..3.log` |
| Ruff touched files | All checks passed | `evidence/static/ruff.log` |
| Scoped Mypy touched production files | Success, 8 files | `evidence/static/mypy.log` |

Unique test count across required suites is 176 (previous 167 + 9 new
REWORK-03 tests; overlaps are not double-counted; the 99 integration run is
an overlapping subset). CDP runs assert connected session, 64×64 decoded
canvas, fps badge and PNG. Mypy is scoped with `--follow-imports=silent`;
fully following imports retains two pre-existing errors in unmodified
`active_vln/skill.py`.

## Frozen contracts and scope

RR3 strict backend acknowledgement, RR4 action-associated observation
freshness and R1 exact observation identity remain unchanged. No snapshot/pin,
automatic recovery authorization/retry, planner extension, upstream sync,
M3-06B, V2/RLInf, real robot, GPU simulation, model inference or Isaac weight
change was made. The prior REWORK-02 canonical report is retained as content-
identical auxiliary `m3_05_rework_02_execution_report.json` so this report is
the single canonical changed `execution_report.json`.

- Evidence manifest: `MANIFEST.sha256`.
- PR #34 merge NOT AUTHORIZED; PR #36 untouched and NOT AUTHORIZED.
