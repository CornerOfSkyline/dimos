# Copyright 2026 Dimensional Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from collections.abc import Iterator
from pathlib import Path

import pytest

from dimos.memory.store.sqlite import SqliteStore
from dimos.utils.testing import replay as replay_module
from dimos.utils.testing.replay import MemoryReplayAdapter


@pytest.fixture
def replay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MemoryReplayAdapter[int]]:
    with SqliteStore(path=str(tmp_path / "recording.db")) as store:
        stream = store.stream("odom", int)
        for i, ts in enumerate([10.02, 10.0, 10.01]):
            stream.append(i, ts=ts)
        monkeypatch.setattr("dimos.utils.testing.replay._get_store", lambda _: store)
        yield MemoryReplayAdapter("recording/odom")


@pytest.fixture
def replay_store_cache() -> Iterator[None]:
    replay_module._close_all()
    try:
        yield
    finally:
        replay_module._close_all()
        assert replay_module._stores == {}


def _write_recording(path: Path, value: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with SqliteStore(path=str(path)) as store:
        store.stream("odom", int).append(value, ts=10.0)


def test_first_timestamp_uses_earliest_source_timestamp(replay: MemoryReplayAdapter[int]) -> None:
    assert replay.first_timestamp() == 10.0


def test_seek_uses_earliest_source_timestamp(replay: MemoryReplayAdapter[int]) -> None:
    assert list(replay.iterate_ts(seek=0.005)) == [(10.02, 0), (10.01, 2)]


def test_duration_uses_earliest_source_timestamp(replay: MemoryReplayAdapter[int]) -> None:
    assert list(replay.iterate_ts(duration=0.015)) == [(10.0, 1), (10.01, 2)]


def test_find_closest_seek_uses_earliest_source_timestamp(replay: MemoryReplayAdapter[int]) -> None:
    assert replay.find_closest_seek(0.005) == 0


def test_relative_recording_cache_is_scoped_to_working_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    replay_store_cache: None,
) -> None:
    project_a = tmp_path / "project_a"
    project_b = tmp_path / "project_b"
    db_a = project_a / "nested" / "recording.db"
    db_b = project_b / "nested" / "recording.db"
    _write_recording(db_a, 17)
    _write_recording(db_b, 23)

    monkeypatch.chdir(project_a / "nested")
    assert MemoryReplayAdapter("recording.db/odom").first() == 17

    monkeypatch.chdir(project_b / "nested")
    assert MemoryReplayAdapter("recording.db/odom").first() == 23

    # Original A's absolute path remains distinct from B's store.
    assert MemoryReplayAdapter(db_a / "odom").first() == 17


def test_cross_directory_nested_path_and_symlink_alias_read_correct_recording(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    replay_store_cache: None,
) -> None:
    project_a = tmp_path / "project_a"
    project_b = tmp_path / "project_b"
    db_a = project_a / "nested" / "recording.db"
    db_b = project_b / "nested" / "recording.db"
    _write_recording(db_a, 17)
    _write_recording(db_b, 23)

    monkeypatch.chdir(project_a)
    assert MemoryReplayAdapter("nested/recording.db/odom").first() == 17

    monkeypatch.chdir(project_b)
    assert MemoryReplayAdapter("nested/recording.db/odom").first() == 23

    monkeypatch.chdir(project_a)
    assert MemoryReplayAdapter("./nested/recording.db/odom").first() == 17

    alias = tmp_path / "project_alias"
    alias.symlink_to(project_a, target_is_directory=True)
    monkeypatch.chdir(tmp_path)
    assert MemoryReplayAdapter("project_alias/nested/recording.db/odom").first() == 17

    # Local SqliteStore remains WAL/writable; verify logical content, not bytes.
    replay_module._close_all()
    with SqliteStore(path=str(db_a), must_exist=True) as store:
        assert store.stream("odom", int).first().data == 17
    with SqliteStore(path=str(db_b), must_exist=True) as store:
        assert store.stream("odom", int).first().data == 23


def test_same_absolute_dataset_reuses_cached_store(
    tmp_path: Path,
    replay_store_cache: None,
) -> None:
    db = tmp_path / "nested" / "recording.db"
    _write_recording(db, 17)

    first = replay_module._get_store(str(db))
    second = replay_module._get_store(str(db))

    assert first is second
    assert list(replay_module._stores) == [str(db.absolute())]


def test_missing_absolute_database_fails_without_creating_files(
    tmp_path: Path,
    replay_store_cache: None,
) -> None:
    missing_parent = tmp_path / "missing_parent" / "nested"
    missing_db = missing_parent / "recording.db"

    with pytest.raises(FileNotFoundError):
        MemoryReplayAdapter(missing_db / "odom").first()

    assert not missing_parent.exists()
    assert not missing_db.exists()
    assert replay_module._stores == {}
