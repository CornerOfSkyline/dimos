# M3-06B-B1-REPLAY-INTEGRITY Execution Report

## Identification

- **Task ID:** M3-06B-B1-REPLAY-INTEGRITY
- **Issue:** #37 — https://github.com/CornerOfSkyline/dimos/issues/37
- **Repository:** `CornerOfSkyline/dimos`
- **Base branch:** `main`
- **Frozen Base SHA:** `850111f24d9751480ef7f52080945a5cc7f67167`
- **Upstream reference:** `dimensionalOS/dimos#5987`, merge
  `0e5306a45c1c3d3af69a4fbfb862ef1f5e6fb4ba`
- **Branch:** `task/m3-06b-b1-replay-integrity`
- **Implementation SHA:** `4e6727458740ae21bb381ae53ff8490294c7b60b`
- **Evidence SHA (`head_sha` in JSON):** `728bc9b893e2ad4e7db116626a3dca69f97017e4`
- **Final PR head:** trailing report-binding commit on top of the evidence SHA
  (only files in this task evidence directory change)
- **Execution status:** `REVIEW_READY`
- **Merge authorization:** NOT AUTHORIZED

## Implementation

Frozen production code in `dimos/dimos/utils/testing/replay.py`:

- `_get_store()` now computes `key = str(_resolve_db_path(dataset).absolute())`
  and uses the same absolute `key` for `_stores` lookup and
  `SqliteStore(path=key, must_exist=True)`. Existing dataset resolution,
  `must_exist=True`, `store.start()`, `_stores` sharing and `_close_all()`
  lifecycle are preserved.
- `MemoryReplayAdapter.__init__` uses `rsplit("/", 1)` (matching upstream
  pre-split/#5987 reference) so absolute/nested dataset paths required by
  R2/R4 are parsed correctly; existing one-slash dataset names are unchanged.
- No `read_only` API, SQLite Store/WAL/persistence change, `.resolve()`
  strategy, symlink policy, or other upstream feature was added.

## RED/GREEN and R1–R7 acceptance

- **RED on frozen Base original production code** (`evidence/red/replay_red.log`):
  `test_relative_recording_cache_is_scoped_to_working_directory` failed with a
  real wrong cache hit: `assert 17 == 23`; nested/absolute path tests also
  exposed the frozen `split("/", 1)` parser limitation. Overall **3 failed,
  5 passed** (no artificial assertion failure).
- **GREEN** (`evidence/green/replay_green.log`): **8 passed** — original 4
  timestamp/seek tests plus 4 new deterministic tests.

| Case | Result | Evidence |
|---|---|---|
| R1 two directories same relative path isolated (17 vs 23) | PASS | `test_relative_recording_cache_is_scoped_to_working_directory` |
| R2 A → B → original A absolute path (17/23/17) | PASS | same test |
| R3 same absolute path reuses cached Store | PASS | `test_same_absolute_dataset_reuses_cached_store` |
| R4 symlink and path aliases read correct data (no shared-connection requirement) | PASS | `test_cross_directory_nested_path_and_symlink_alias_read_correct_recording` |
| R5 nonexistent absolute path fails without creating DB/parents | PASS | `test_missing_absolute_database_fails_without_creating_files` |
| R6 original Replay/Seek/Duration tests retained/pass | PASS | original 4 tests in same file |
| R7 temporary DBs only and cache/connection cleanup | PASS | `replay_store_cache` fixture `_close_all` before/after |

Local `SqliteStore` remains WAL/writable (no `read_only` API); tests verify
logical sentinel content unchanged (17/23), not byte-level read-only replay.

## Regression and static results

| Check | Result | Log |
|---|---|---|
| Replay adapter full file | 8 passed | `evidence/green/replay_green.log` |
| Related Memory/Replay selected tests | 88 passed, 272 deselected | `evidence/regression/memory_replay_related.log` |
| M3-05.2 frozen suite | 85 passed | `evidence/regression/m3_05_2_85_tests.log` |
| REWORK-01 frozen suite | 39 passed | `evidence/regression/rework_01_39_tests.log` |
| MCP/Capability frozen suite | 59 passed | `evidence/regression/mcp_capability_59_tests.log` |
| REWORK-02 frozen suite | 32 passed | `evidence/regression/rework_02_32_tests.log` |
| REWORK-03 frozen suite | 9 passed | `evidence/regression/rework_03_9_tests.log` |
| REWORK-04 frozen suite | 11 passed | `evidence/regression/rework_04_11_tests.log` |
| REWORK-05 frozen suite | 5 passed | `evidence/regression/rework_05_5_tests.log` |
| Lifecycle integration | 110 passed | `evidence/regression/lifecycle_integration_110.log` |
| M3-06A A1 position tracker | 1 passed | `evidence/regression/m3_06a_a1_position_tracker.log` |
| M3-06A A2 heading | 4 passed | `evidence/regression/m3_06a_a2_heading.log` |
| M3-06A A2 full navigation | 18 passed, 3 pre-existing LCM failures | `evidence/regression/m3_06a_a2_full_navigation_lcm_env.log` |
| M3-06A A3 MCP client unit | 20 passed | `evidence/regression/m3_06a_a3_mcp_client_unit.log` |
| M3-06A A4/A5 selected ×3 | 3 passed each run | `evidence/regression/m3_06a_a4_a5_selected_run_1..3.log` |
| M3-06A A4/A5 full topic video | 17 passed | `evidence/regression/m3_06a_a4_a5_full_topic_video.log` |
| M3-06A A6 direct rate ×5 | 1 passed each run | `evidence/regression/m3_06a_a6_direct_rate_run_1..5.log` |
| M3-06A combined regression | 110 passed | `evidence/regression/m3_06a_combined_110.log` |
| Real Chromium CDP ×3 | 1 passed each | `evidence/regression/cdp_run_1..3.log` |
| Ruff changed files | All checks passed | `evidence/static/ruff.log` |
| Scoped Mypy replay.py | Success, 1 source file | `evidence/static/mypy.log` |

### Deduplicated collect-only statistics

`evidence/regression/dedup_collect_only.log` records exact node-ID union:

- Frozen M3-05 + M3-06A baseline S1–S14 union: **252 unique tests**
  (historical baseline: 249 passed, 3 pre-existing LCM failures).
- New B1 test file: **8 unique tests** (8 new vs frozen baseline).
- Required frozen baseline + new B1 tests union: **260 unique tests**
  (257 passed, 3 pre-existing LCM failures).
- Related Memory/Replay selected S16: 88 tests (8 overlap with new file, 80
  additional unique), all passing; all executed suites union: **340 unique
  tests** (337 pass, 3 pre-existing LCM failures).
- Full `test_navigation.py` failure names match the frozen M3-06A baseline:
  `test_stop_movement`, `test_start_exploration`,
  `test_go_to_semantic_location` (LCM handler thread startup); no new
  regression.

## Scope compliance and limitations

- Modified production/test files are exactly `dimos/dimos/utils/testing/replay.py`
  and `dimos/dimos/utils/testing/test_memory_replay_adapter.py`.
- No B2–B6 work, user primary-worktree changes, PR #34/#36 or Issue #35
  changes, upstream sync, package migration, dependency install, simulation,
  inference, V2/RLInf, real robot, history rewrite, or merge was performed.
- Limitation: local SqliteStore has no `read_only` API and remains WAL/writable;
  upstream #5987's read-only test hunk is not applicable locally. Logical
  sentinel content is verified unchanged; no byte-level read-only claim.
- PR merge remains NOT AUTHORIZED pending independent Gate Review.
- Evidence manifest: `MANIFEST.sha256`.
