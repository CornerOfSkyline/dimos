# M3-06B-B1 — Local Gap Analysis

- Frozen Base: `main @ 850111f24d9751480ef7f52080945a5cc7f67167`
- Upstream reference: `dimensionalOS/dimos#5987`, merge
  `0e5306a45c1c3d3af69a4fbfb862ef1f5e6fb4ba`
- Implementation SHA: `4e6727458740ae21bb381ae53ff8490294c7b60b`
- Scope: `dimos/dimos/utils/testing/replay.py` and
  `dimos/dimos/utils/testing/test_memory_replay_adapter.py` only.

## Confirmed local defect

At frozen Base:

- `replay.py:54-63` `_resolve_db_path(dataset)` returns `Path(dataset)` as-is
  when it is absolute or `p.exists()`. A relative dataset such as
  `nested/recording.db` remains relative.
- `replay.py:66-74` `_get_store()` used `key = str(db_path)` and opened
  `SqliteStore(path=key, must_exist=True)`. The process-global `_stores` cache
  therefore keyed both `project_a/nested/recording.db` and
  `project_b/nested/recording.db` under the same relative key
  `recording.db` after a working-directory change, returning the first
  directory's recording.
- `MemoryReplayAdapter.__init__` used `str(name).split("/", 1)`, which only
  supports a single slash in `<dataset>/<stream>`. It cannot parse nested
  relative or absolute dataset paths (`nested/recording.db/odom` or
  `/abs/recording.db/odom`) required by the B1 acceptance cases. Upstream's
  pre-split and #5987 reference code already uses `rsplit("/", 1)`. This local
  one-line delimiter adaptation is required for R2/R4 and preserves all
  existing one-slash names and dataset resolution.

## Path, cache, and write assessment

- **Absolute key:** `_get_store()` now computes
  `key = str(_resolve_db_path(dataset).absolute())` and passes the same `key`
  to `SqliteStore(path=key, must_exist=True)`. The `_resolve_db_path` policy,
  `must_exist=True`, `store.start()`, `_stores` sharing, and `_close_all`
  lifecycle are unchanged.
- **Cross-directory:** switching cwd between project_a and project_b with the
  same relative dataset name now yields distinct absolute keys and distinct
  stores/values (17 vs 23).
- **Aliases/symlinks:** `./` alias and directory symlink paths open the same
  logical database and return the correct sentinel. No `.resolve()` strategy
  or symlink policy was added; all aliases are not required to share one cache
  connection.
- **Cache sharing:** the same absolute path reuses the exact cached
  `SqliteStore` object; different absolute paths do not collide.
- **Missing absolute path:** `must_exist=True` raises `FileNotFoundError`
  before any database or parent directory is created; failed opens do not enter
  `_stores`.
- **WAL/write limitation:** local `SqliteStore` has no `read_only` API and
  still opens WAL/writable connections via `memory/utils/sqlite.py:61-73`.
  This task verifies logical sentinel content remains 17/23 after replay; it
  does not claim byte-level read-only replay or modify Store/WAL/persistence
  behavior.

## RED/GREEN evidence

- RED on frozen Base original production code (`evidence/red/replay_red.log`):
  - `test_relative_recording_cache_is_scoped_to_working_directory` failed with
    real wrong cache hit: `assert 17 == 23`.
  - Nested/absolute path tests additionally exposed the local `split` parser
    limitation (`sqlite3.OperationalError`); no artificial assertion failure
    was injected.
- GREEN on implementation `4e67274` (`evidence/green/replay_green.log`):
  **8 passed** — original 4 timestamp/seek tests plus 4 new deterministic tests
  covering R1–R7.
- Existing tests were retained unchanged; all test databases are temporary
  `tmp_path` databases, and the cache fixture calls `_close_all()` before and
  after each new test.
