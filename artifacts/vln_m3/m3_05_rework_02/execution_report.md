# M3-05-REWORK-02 Execution Report

## Identification

- **Task ID:** M3-05-REWORK-02
- **PR:** https://github.com/CornerOfSkyline/dimos/pull/34
- **Review:** https://github.com/CornerOfSkyline/dimos/pull/34#pullrequestreview-6474344750
  (`REWORK_REQUIRED`, merge `NOT_AUTHORIZED`)
- **Repository branch:** `task/m3-05-native-vln-integration`
- **Task baseline (`base_sha`):** `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- **Rework starting head (reviewed):** `d9d0e0f470d1a6c0fbc662bee468ccd5e1845197`
- **Implementation SHA:** `c63505f92289dc8179faed18ce3d8316177f7055`
- **Evidence SHA (`head_sha` in JSON):** `9db69ae32b23a63a2ad99d09af99ae3ba4d84bb7`
- **Final PR head:** report-binding commit on top of the Evidence SHA (only
  files inside this task evidence directory change)
- **Execution status:** REVIEW_READY (independent Gate re-review required)
- **Merge authorization:** NOT AUTHORIZED

## RR1–RR4 matrix

| ID | Residual finding | RED | GREEN | Status |
|---|---|---|---|---|
| RR1 | Duplicate start / capability token conflict | 6 failed | 6 passed | IMPLEMENTED — awaiting review |
| RR2 | End-to-end stop, revocation and lifecycle closure | 6 failed, 1 passed baseline | 7 passed | IMPLEMENTED — awaiting review |
| RR3 | Strict backend stop acknowledgement | 10 failed, 2 passed baseline | 12 passed | IMPLEMENTED — awaiting review |
| RR4 | Action-associated observation freshness | 4 failed, 3 passed baseline | 7 passed | IMPLEMENTED — awaiting review |

Root cause → reproduction → design → implementation → RED/GREEN →
integration for each finding is in `residual_findings.md`; design trade-offs
are in `design_decisions.md`.

## Actual MCP integration and identity

- RR1 tests use actual `handle_request` + `CapabilityRegistry` +
  `NativeVlnSkill` + real ToolStream stop-frame callback. The acceptance
  chain is: navigate T1 → duplicate navigate T2 rejected with no second skill
  call/token → registry still exact T1 → MCP stop stops original →
  background exits → exact T1 release confirmed → new navigation starts.
  `active_vln`/`stop_active_vln`, missing image/odom, init exception and
  concurrent duplicate race are covered.
- RR2 recovery tests execute a blocked run's real plan through MCP, block the
  first primitive at a deterministic Event, stop via MCP `stop_vln`, observe
  revocation before releasing the barrier, verify the recovery token remains
  held while moving, verify no second primitive runs, recovery returns
  `RECOVERY_REVOKED` with the executed action, and stop reports exact release.
- Lifecycle tests cover deterministic A–E: old idle stop/new task race,
  terminal commit with pending teardown, delayed old `tool_stopped` frame,
  stop vs recovery consumption, and completed old task → next task.
- Recovery planning fails closed when the original token is still held even
  after `_running` is false.

## Regression and validation

| Check | Result | Log |
|---|---|---|
| New RR1–RR4 + MCP tests | 32 passed | `evidence/green/rework_02_all_new_tests.log` |
| Original 85-test M3-05.2 regression | 85 passed | `evidence/regression/original_85_tests.log` |
| Original REWORK-01 39-test suite | 39 passed | `evidence/regression/original_39_tests.log` |
| Original MCP/Capability 59-test suite | 59 passed | `evidence/regression/original_59_mcp_capability_tests.log` |
| Combined new/old integration suite | 90 passed | `evidence/regression/integration_start_stop_recovery.log` |
| CDP real Chromium cockpit run 1/2/3 | 1 passed each | `evidence/regression/cdp_run_1.log`, `cdp_run_2.log`, `cdp_run_3.log` |
| Ruff touched Python files | All checks passed | `evidence/static/ruff.log` |
| Mypy changed production files (scoped) | Success, 8 files | `evidence/static/mypy.log` |

Unique test count across the required suites is 167 (85 original + 50
additional capability/rework/stop tests beyond the 9 MCP tests shared with
the 85 suite + 32 new tests); overlaps are not double counted. The combined
integration result of 90 is an overlapping subset. CDP runs assert connected
session, decoded 64×64 canvas, fps badge and PNG data URL. Mypy uses
`--follow-imports=silent`; fully following imports still reports two
pre-existing errors in unmodified `active_vln/skill.py`.

## Frozen R1 and design limitation

R1 exact observation identity is unchanged. No snapshot/pin protocol, stream
pause or pose-only relaxation was added. Default reference `capture_hz`
remains `2.0`; 50 Hz remains only the continuous-capture stress test. The
separate Agent plan/execute RPC usability limitation under continuous capture
is retained in `design_decisions.md` for a separately approved design task.

## Safety and scope

- Only normal commits appended on the original PR #34 branch; no force push,
  rebase, squash, main push, merge or duplicate PR.
- PR #36 was not touched, pushed, rebased or retargeted; its protected head
  remains `ce9d47f81367a69256dcfd887de7f2589bbba764`.
- No V2/RLInf, M3-06B, upstream sync (#5531/#5418/#5985), real robot, GPU
  simulation, live model inference or Isaac environment/weight changes.
- Historical M3-05-REWORK-01 report renamed (100% identical content) to the
  auxiliary path `m3_05_rework_01_execution_report.json` to maintain the
  single canonical changed `execution_report.json` gate convention; old
  reports remain intact and traceable.
- Evidence manifest: `MANIFEST.sha256`.
