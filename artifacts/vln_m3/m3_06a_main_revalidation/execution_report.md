# M3-06A-MAIN-INTEGRATION Execution Report

## Identification

- **Task ID:** M3-06A-MAIN-INTEGRATION (PR #36 new-main baseline integration/revalidation)
- **Repository:** `CornerOfSkyline/dimos`
- **Issue:** #35 — `status:review`, open, labels unchanged
- **PR:** #36 — `task/m3-06a-upstream-bugfix-backport`, open/unmerged
- **Original Base:** `d25907cbea5d1d12831f2d5244b04a4b5348e065`
- **Original PR #36 Starting Head:** `ce9d47f81367a69256dcfd887de7f2589bbba764`
- **New Frozen Base (`main`):** `20ef7e177e1242ff036e9f958f35487ba41b4cdc`
- **Integration Commit:** `e30770043113aa71b769aa1b34543669f9cc92fc`
- **Evidence SHA (`head_sha` in JSON):** `2cec297727d007f0acd9a52bbc18bfd96e0a8dcc`
- **Local Candidate Branch:** `task/m3-06a-main-integration-candidate`
  (temporary worktree `/tmp/m3_06a_main_candidate`; remote PR #36 branch untouched)
- **Final Handoff Status:** `LOCAL_VALIDATED_AWAITING_AUTHORIZATION`
- **Report Execution Status:** `PARTIAL` (local validation complete; Phase 5 remote update gated on explicit user authorization)
- **PR #36 Merge:** `NOT_AUTHORIZED`

## Phase 0 and Phase 1 integration

Read-only preflight verified PR #34 merge readback (`20ef7e17` three-way match),
PR #36 original head/base unchanged, Issue #35 `status:review` labels/state
unchanged, seven original PR #36 local commits intact, and original M3-06A
`MANIFEST.sha256`/report binding valid (all 27 entries, strict report validation
exit 0 at original `ce9d47f`).

A temporary detached candidate worktree was created from original head
`ce9d47f...`; latest main `20ef7e...` was merged using an ordinary merge commit:

- Merge Commit `e30770043113aa71b769aa1b34543669f9cc92fc`
- Parents in order: `ce9d47f81367a69256dcfd887de7f2589bbba764`,
  `20ef7e177e1242ff036e9f958f35487ba41b4cdc`
- Strategy `ort`, **no conflicts**; no rebase/squash/cherry-pick; no original
  commit rewritten.
- Latest main and original PR #36 head are both ancestors (exit 0).
- Diff vs latest main is **exactly** the original PR #36 36-path delta
  (`git diff --name-status` equality exit 0): only A1–A6 production/tests,
  M3-06A docs and historical M3-06A evidence/artifacts.
- All M3-05 authority/observation paths are unchanged vs main
  (`evidence/scope_diff_check.log`); no M3-05 REWORK-01–05 fix was reverted.
- Detailed merge/diff audit: `integration_diff.md`; safety proof:
  `evidence/scope_diff_check.log`.

## Phase 2 A1–A6 compatibility revalidation

| Item | Retained change | Candidate result |
|---|---|---|
| A1 | PositionTracker `float64` timestamps; thresholds/params unchanged | 1 passed (`evidence/a1_position_tracker.log`) |
| A2 | `tag_location` stores `orientation.to_euler()`; no SpatialMemory migration | 180/90/-90/0 tests: 4 passed (`evidence/a2_tag_location_heading.log`); full navigation 18 passed + 3 baseline LCM failures |
| A3 | Agent MCP HTTP `Connection: close`; no retry/provider/auth changes | MCP client unit 20 passed (`evidence/a3_mcp_client_unit.log`); latest MCP authority/tests all pass |
| A4/A5 | Test-only clock pinning retained; no reconfigure runtime API | Selected 3 tests 3 passed ×3 runs; full `test_topic_video.py` 17 passed |
| A6 | Consecutive-frame interval `min(a+b) >= 0.3s` retained with fps/extra/order assertions | Direct rate test 1 passed ×5 runs |

M3-05 compatibility: REWORK-01 39, MCP/Capability 59, REWORK-02 32, REWORK-03 9,
REWORK-04 11, REWORK-05 5 all pass; M3-05.2 85 and lifecycle integration 110
pass. Matrix/details: `compatibility_matrix.md`.

## Phase 3 regression and deduplicated counts

All official baseline suites and original M3-06A specialized tests were re-run
on the candidate. Results:

| Check | Result | Log |
|---|---|---|
| M3-05.2 suite | 85 passed | `evidence/regression/m3_05_2_85_tests.log` |
| REWORK-01 | 39 passed | `evidence/regression/rework_01_39_tests.log` |
| MCP/Capability | 59 passed | `evidence/regression/mcp_capability_59_tests.log` |
| REWORK-02 | 32 passed | `evidence/regression/rework_02_32_tests.log` |
| REWORK-03 | 9 passed | `evidence/regression/rework_03_9_tests.log` |
| REWORK-04 | 11 passed | `evidence/regression/rework_04_11_tests.log` |
| REWORK-05 | 5 passed | `evidence/regression/rework_05_5_tests.log` |
| Lifecycle integration | 110 passed | `evidence/regression/lifecycle_integration_110_tests.log` |
| Original M3-06A combined regression | 110 passed | `evidence/regression/m3_06a_combined_110_tests.log` |
| A1 / A2 heading / A3 / A4-A5 / A6 | 1 / 4 / 20 / 3+17 / 5×1 passed | `evidence/a1...`, `a2...`, `a3...`, `a4_a5...`, `a6...` |
| Chromium CDP ×3 | 1 passed each | `evidence/regression/cdp_run_1..3.log` |
| Ruff changed files (excluding baseline agent.py RUF001) | All checks passed | `evidence/static/ruff_changed_excluding_agent.log` |
| Scoped Mypy touched production files | Success, 3 source files | `evidence/static/mypy_scoped.log` |

Collect-only deduplication (`evidence/regression/dedup_collect_only.log`):
**192** unique Native VLN baseline tests; **252** unique collected tests total
including all M3-06A specialized selections (**60** additional unique tests);
**249** pass and **3** are pre-existing LCM-environment failures. Combined 110
runs are overlapping subsets and add no unique tests.

Baseline environmental checks (separate, not regressions):

- Full `test_navigation.py`: candidate 18 passed/3 failed; New Frozen Base
  `20ef7e17` baseline 14 passed/3 failed with the same three test names
  (`test_stop_movement`, `test_start_exploration`,
  `test_go_to_semantic_location`) failing on LCM handler thread startup. The 4
  new A2 yaw tests pass; no new failure introduced.
- Ruff `agent.py`: same 2 pre-existing `RUF001` findings on candidate (lines
  1097) and baseline (lines 1094); all other changed Python files pass.
- Scoped Mypy on the 3 changed production files: clean on candidate and
  baseline.

## Evidence, historical preservation, and Phase 5

The historical M3-06A canonical `execution_report.json` was renamed
content-identically to
`artifacts/vln_m3/m3_06a_upstream_bugfix_backport/m3_06a_execution_report.json`
(SHA256 `1aa2b3b9398a6917f0fab702cfffeb027a9bd8d533eb66995c366e9f5b7c5149`).
Original manifest bytes (`cc6b5634...`) and all other historical evidence bytes
are unchanged; original report internal `head_sha=31c7fcd...` binding remains
unchanged; manifest path relationship is recorded in `integration_diff.md` and
`evidence/historical_manifest_after_rename.log`. This new archive contains the
single canonical `execution_report.json`.

**Phase 5 remote updates were not executed** (no push, no PR #36 base change,
no Issue #35 label change, no CI trigger) pending explicit user authorization.

- Evidence manifest: `MANIFEST.sha256`.
- Final status: `LOCAL_VALIDATED_AWAITING_AUTHORIZATION`.
- PR #36 MERGE = NOT_AUTHORIZED; PR #34 already merged, no re-merge performed.
- V2 DEFAULT = OFF; REAL_ROBOT_EXECUTION = NOT_PERFORMED.
