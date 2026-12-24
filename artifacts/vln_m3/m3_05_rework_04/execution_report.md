# M3-05-REWORK-04 Execution Report

## Identification

- **Task ID:** M3-05-REWORK-04 (Atomic Motion Authority Finalization)
- **PR:** https://github.com/CornerOfSkyline/dimos/pull/34
- **Review:** https://github.com/CornerOfSkyline/dimos/pull/34#pullrequestreview-6476361162
  (`REWORK_REQUIRED`, merge `NOT_AUTHORIZED`)
- **Branch:** `task/m3-05-native-vln-integration`
- **Task baseline (`base_sha`):** `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- **Frozen starting head:** `6a0f54e41ac28514eede8946b31f45805aa51212`
- **Implementation SHA:** `9ebcc4f1300519ab0efb907b298ada51f782d891`
- **Evidence SHA (`head_sha` in JSON):** `3c800dc95d76dc03b4bbbbb329cb1372bc9a4a0e`
- **Final PR head:** trailing report-binding commit on top of the evidence SHA
  (only files in this task evidence directory change)
- **Execution status:** `REVIEW_READY` (independent Gate re-review required)
- **Merge authorization:** NOT AUTHORIZED
- **PR #36:** untouched; merge NOT AUTHORIZED

## B1/B2/B3 matrix

| ID | Residual finding | RED on frozen 6a0f54e4 | GREEN on 9ebcc4f1 | Status |
|---|---|---|---|---|
| B1 | Atomic provisional commit/abort; no split `is_committed -> release_by_token` | F1 failed token lost; F2 registry failed missing `abort_if_uncommitted`; F2 MCP baseline passed | 3 passed | IMPLEMENTED — awaiting review |
| B2 | All MCP handler paths (normal/exception/CancelledError/finally) use one atomic disposition | F3 failed committed token lost on cancellation; F4 baseline passed | 2 passed | IMPLEMENTED — awaiting review |
| B3 | Exact-token worker authority for instant `execute_vln_recovery_option`; no async-background bypass | F5/F6/F10 failed committed token lost; F7/F8/F9 baseline passed | 4 passed + F8/F9 2 passed | IMPLEMENTED — awaiting review |

All new tests: RED `6 failed, 5 passed`
(`evidence/red/rework_04_all_new_tests_red.log`); GREEN `11 passed`
(`evidence/green/rework_04_all_new_tests_green.log`).

Root cause → reproduction → design → implementation → RED/GREEN →
integration/state audit mapping is in `residual_findings.md`,
`design_decisions.md`, and `authority_state_machine.md`.

## Atomic authority state audit

`authority_state_machine.md` records the complete transition table and every
Native VLN commit/abort/release/stop/teardown path:

- `PROVISIONAL -> COMMITTED`: worker positive exact-token commit through
  `McpServer.commit_background_capability` / `CapabilityRegistry.commit` under
  the registry lock.
- `PROVISIONAL -> ABORTED`: MCP handler `finally` calls atomic
  `CapabilityRegistry.abort_if_uncommitted(capability, token)`;
  committed/absent state returns false and changes nothing; provisional state
  removes all exact-token holds and blocks late commit in the same critical
  section.
- `COMMITTED -> RELEASED`: only actual task/recovery lifecycle terminal end
  (background tool-stream stop frame or recovery worker terminal finally) or
  exact own rollback after commit/init failure; stale old cleanup cannot touch
  a newer holder.

The worker positively commits exact authority before motion for both background
navigation and instant recovery. Recovery remains `lifecycle="instant"` (not an
Agent-visible async background tool). Legacy `background_commit_required` and
`allow_same_tool_takeover=True` defaults are preserved for non-Native skills.

## Deterministic F1–F10 verification

All new tests use actual MCP `handle_request`, real `CapabilityRegistry`,
`NativeVlnSkill`, and real `ReferenceWorld` recovery/action paths for F5/F6/
F7/F10, with deterministic Event barriers and no random sleeps.

| Case | RED on 6a0f54e4 | GREEN on 9ebcc4f1 |
|---|---|---|
| F1 commit wins / abort race | FAILED token lost | PASSED |
| F2 abort wins / late commit rejected (registry + MCP) | Registry FAILED missing method; MCP baseline passed | PASSED |
| F3 committed background cancellation | FAILED token lost | PASSED |
| F4 uncommitted background cancellation | baseline passed | PASSED |
| F5 instant recovery timeout while active | FAILED token lost | PASSED |
| F6 instant recovery cancellation while active | FAILED token lost | PASSED |
| F7 normal completion exact release | baseline passed | PASSED |
| F8 old-token cleanup cannot release new token | baseline passed | PASSED |
| F9 competing motion rejected | baseline passed | PASSED |
| F10 stop during uncertain recovery | FAILED token lost | PASSED |

## Regression and build checks

| Check | Result | Log |
|---|---|---|
| All new REWORK-04 tests | 11 passed | `evidence/green/rework_04_all_new_tests_green.log` |
| Original 85-test regression | 85 passed | `evidence/regression/original_85_tests.log` |
| Original REWORK-01 39-test suite | 39 passed | `evidence/regression/rework_01_39_tests.log` |
| Original MCP/Capability 59-test suite | 59 passed | `evidence/regression/mcp_capability_59_tests.log` |
| Original REWORK-02 32-test suite | 32 passed | `evidence/regression/rework_02_32_tests.log` |
| REWORK-03 9-test suite | 9 passed | `evidence/regression/rework_03_9_tests.log` |
| Combined lifecycle integration | 110 passed | `evidence/regression/integration_lifecycle.log` |
| Real Chromium cockpit CDP ×3 | 1 passed each | `evidence/regression/cdp_run_1..3.log` |
| Ruff changed Python files | All checks passed | `evidence/static/ruff.log` |
| Scoped Mypy touched production files | Success, 8 files | `evidence/static/mypy.log` |

Deduplicated unique test count across required suites is **187** (previous 176
+ 11 new REWORK-04 tests; overlaps not double-counted; combined 110-test
integration run is an overlapping subset). CDP runs assert connected session,
64×64 decoded canvas, fps badge and PNG. Mypy is scoped with
`--follow-imports=silent`; fully following imports retains two pre-existing
errors in unmodified `active_vln/skill.py`.

## Frozen contracts and scope

REWORK-03 accepted A/C behavior was not expanded. RR3 strict backend
acknowledgement, RR4 action-associated observation freshness, R1 exact
observation identity, `capture_hz=2.0` and no snapshot/pin remain unchanged. No
upstream sync, M3-06B, V2/RLInf, model weight/inference, GPU simulation, real
robot command, user operational file change or `dimos_repo_git_backup/` change
was made. The prior REWORK-03 canonical report was renamed content-identically
to auxiliary `m3_05_rework_03_execution_report.json` so this task has the single
canonical `execution_report.json`.

- Evidence manifest: `MANIFEST.sha256`.
- PR #34 merge NOT AUTHORIZED; PR #36 untouched and NOT AUTHORIZED.
