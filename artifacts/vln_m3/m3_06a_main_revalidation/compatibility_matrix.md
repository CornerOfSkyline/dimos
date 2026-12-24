# M3-06A-MAIN-INTEGRATION — Compatibility Matrix

Integration Commit: `e30770043113aa71b769aa1b34543669f9cc92fc`
New Frozen Base: `20ef7e177e1242ff036e9f958f35487ba41b4cdc` (`main`)
Original PR #36 Head: `ce9d47f81367a69256dcfd887de7f2589bbba764`
Local candidate branch: `task/m3-06a-main-integration-candidate` (temporary
worktree; remote PR #36 and branch were not updated).

All logs below are fresh executions on the integration candidate; historical
M3-06A evidence remains byte-unchanged and is not substituted for these runs.

## A1–A6 compatibility matrix

| Item | Retained original change | Constraint checks | Candidate revalidation result |
|---|---|---|---|
| A1 PositionTracker | `position_tracker.py` timestamps annotation and allocation are `float64`; original `test_position_tracker.py` unchanged | Stuck threshold/time window and navigation parameters unchanged; diff vs new frozen base equals original PR #36 delta | `test_position_tracker.py`: **1 passed** (`evidence/a1_position_tracker.log`) |
| A2 tag_location | `navigation.py` stores `orientation.to_euler()`; original 4 yaw cases retained | No SpatialMemory/RobotLocation schema migration or data deletion; old tagged-row compatibility risk documented below | 180/90/-90/0 heading tests: **4 passed** (`evidence/a2_tag_location_heading.log`); full navigation suite: **18 passed, 3 pre-existing LCM failures** matching baseline names (below) |
| A3 Agent MCP HTTP | `agent.py` sets `_http_client.headers["Connection"] = "close"`; original deterministic header + `_mcp_request("tools/list")` test retained | No automatic retry, provider/API-key/authorization changes; no claim that live TCP reset race was reproduced | `test_mcp_client_unit.py`: **20 passed** (`evidence/a3_mcp_client_unit.log`); MCP Server compatibility below |
| A4/A5 topic video | Original test-only clock pinning for shared encoder fan-out, PLI, overflowing peer; no runtime change | No reconfigure runtime API added; A5 reconfigure test hunks remain omitted as original | Selected 3 tests **3 passed × 3 runs** (`evidence/a4_a5_topic_video_selected_run_1..3.log`); full `test_topic_video.py`: **17 passed** (`evidence/a4_a5_topic_video_full.log`) |
| A6 direct rate | Original test-only criterion uses `min(a+b for a,b in itertools.pairwise(gaps(slow_frames))) >= 0.3`; actual fps, extra-fast-frame, and fast>slow ordering assertions retained | Runtime video behavior unchanged | Selected direct-rate test **1 passed × 5 runs** (`evidence/a6_direct_rate_run_1..5.log`) |

## A3 compatibility with latest MCP Server control plane

A3 changes only the Agent HTTP client session policy (`Connection: close`).
Latest main MCP Server capability authority mechanisms were re-executed on the
integration candidate and all passed:

| Mechanism | Suite | Result | Log |
|---|---|---|---|
| Capability acquire / conflict / release | MCP/Capability 59 | 59 passed | `evidence/regression/mcp_capability_59_tests.log` |
| Stop preemption / exact answering | stop-preemption included in 59/39 | passed | `evidence/regression/rework_01_39_tests.log`, `mcp_capability_59_tests.log` |
| Admission + recovery lifecycle | REWORK-02 32 | 32 passed | `evidence/regression/rework_02_32_tests.log` |
| Stop isolation / exclusive recovery / freshness | REWORK-03 9 | 9 passed | `evidence/regression/rework_03_9_tests.log` |
| Atomic commit / abort / release / cancellation | REWORK-04 11 | 11 passed | `evidence/regression/rework_04_11_tests.log` |
| Admission cancellation closure | REWORK-05 5 | 5 passed | `evidence/regression/rework_05_5_tests.log` |
| MCP HTTP client Connection: close + request path | MCP client unit | 20 passed | `evidence/a3_mcp_client_unit.log` |

No MCP server capability, admission, commit, abort, release, cancellation or
stop-preemption code was modified by this integration.

## M3-05 safety mechanism preservation proof

- Integration diff vs `20ef7e17` is exactly the original PR #36 delta
  (36 paths, including historical M3-06A evidence/artifacts); no path outside
  A1–A6 production/test/report/evidence is changed.
- `evidence/scope_diff_check.log` records `UNCHANGED_VS_MAIN` for all M3-05
  authority/observation paths: `annotation.py`, `capabilities.py`,
  `mcp_server.py`, `spec.py`, `test_rework_02..05`, `test_stop_preemption.py`,
  `core/module.py`, `native_vln/{reference_world,skill,agent_prompt,motion,recovery}.py`,
  and `experimental/vln_task.py`.
- REWORK-01 through REWORK-05 exact suites all pass on the candidate:
  39 + 59 (MCP/Capability) + 32 + 9 + 11 + 5, plus M3-05.2 85 and lifecycle
  integration 110.
- `scope_diff_check.log` confirms no new `pytest.mark.skip`, `skipif`, or
  `xfail` markers were added.
- R1 observation identity/freshness, RR3 strict stop ack, RR4 action freshness,
  capability commit/abort/stop and admission cancellation behavior remain the
  merged-main implementations unchanged.

## Full regression and revalidation results

| Check | Result | Log |
|---|---|---|
| M3-05.2 85-test suite | 85 passed | `evidence/regression/m3_05_2_85_tests.log` |
| REWORK-01 39-test suite | 39 passed | `evidence/regression/rework_01_39_tests.log` |
| MCP/Capability 59-test suite | 59 passed | `evidence/regression/mcp_capability_59_tests.log` |
| REWORK-02 32-test suite | 32 passed | `evidence/regression/rework_02_32_tests.log` |
| REWORK-03 9-test suite | 9 passed | `evidence/regression/rework_03_9_tests.log` |
| REWORK-04 11-test suite | 11 passed | `evidence/regression/rework_04_11_tests.log` |
| REWORK-05 5-test suite | 5 passed | `evidence/regression/rework_05_5_tests.log` |
| Existing lifecycle integration | 110 passed | `evidence/regression/lifecycle_integration_110_tests.log` |
| Original M3-06A combined regression (M3-05.2 + A1/A2/A3) | 110 passed | `evidence/regression/m3_06a_combined_110_tests.log` |
| A1 position tracker | 1 passed | `evidence/a1_position_tracker.log` |
| A2 yaw heading 4 cases | 4 passed | `evidence/a2_tag_location_heading.log` |
| A3 MCP client unit | 20 passed | `evidence/a3_mcp_client_unit.log` |
| A4/A5 selected topic video tests ×3 | 3 passed each run | `evidence/a4_a5_topic_video_selected_run_1..3.log` |
| A4/A5 full `test_topic_video.py` | 17 passed | `evidence/a4_a5_topic_video_full.log` |
| A6 direct rate test ×5 | 1 passed each run | `evidence/a6_direct_rate_run_1..5.log` |
| Full `test_navigation.py` | 18 passed, 3 pre-existing LCM failures | `evidence/a2_navigation_full_suite_lcm_env.log` |
| Real Chromium cockpit CDP ×3 | 1 passed each | `evidence/regression/cdp_run_1..3.log` |
| Ruff changed files excluding pre-existing agent.py RUF001 | All checks passed | `evidence/static/ruff_changed_excluding_agent.log` |
| Scoped Mypy touched production files | Success, 3 source files | `evidence/static/mypy_scoped.log` |

### Deduplicated collect-only statistics

`evidence/regression/dedup_collect_only.log` records exact node-ID union via
`pytest -o addopts='' --collect-only -q` for all 14 test-set selections:

- Native VLN baseline suites S1–S7 union: **192 unique tests** (the frozen
  baseline count).
- All collected tests this task S1–S14 union: **252 unique tests**.
- New unique M3-06A specialized tests beyond the 192 baseline: **60**.
- 3 of the 252 are the pre-existing LCM-environment failures in full
  `test_navigation.py`; **249 pass**. The 110-test combined/integration runs
  are overlapping subsets and add no unique tests.

### Baseline environmental failures and lint/mypy evidence (separate)

- Candidate full `test_navigation.py`: 3 failed, 18 passed, 3 warnings; fails
  `test_stop_movement` (ExceptionGroup wrapping LCM handler thread startup
  failure), `test_start_exploration`, `test_go_to_semantic_location`
  (`RuntimeError: LCM handler thread failed to start within 5s`). The 4 new A2
  yaw tests pass.
- New Frozen Base `20ef7e17` full `test_navigation.py` baseline:
  3 failed, 14 passed, 3 warnings; same three test names fail with
  `RuntimeError: LCM handler thread failed to start within 5s`
  (`evidence/baseline_navigation_lcm_env.log`). Candidate adds only the 4
  passing A2 yaw cases; no new failure introduced.
- Ruff `agent.py`: current candidate reports 2 `RUF001` fullwidth
  punctuation findings at lines 1097 (3 lines shifted by A3); baseline
  `20ef7e17` reports the same 2 findings at lines 1094
  (`evidence/static/ruff_agent_current.log`,
  `evidence/baseline_ruff_agent.log`). All other changed Python files pass
  Ruff.
- Scoped Mypy on `position_tracker.py`, `navigation.py`, `agent.py`: clean on
  candidate (`evidence/static/mypy_scoped.log`) and clean on baseline
  `20ef7e17` (`evidence/baseline_mypy_scoped.log`).

## Risks retained

- A2: old persisted `SpatialMemory` tagged locations that stored raw quaternion
  components in rotation fields are not migrated or deleted; they may need
  re-tagging or a separate migration.
- A3: live TCP `ConnectionResetError` race was not reproduced; deterministic
  header and request-path test only.
- A5: reconfigure runtime API/test hunks remain absent and out of scope.
- Phase 5 remote update (push, PR #36 base retarget, CI, Issue #35 transition)
  awaits explicit user authorization; not executed here.
