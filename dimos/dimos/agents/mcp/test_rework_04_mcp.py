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

"""M3-05-REWORK-04 atomic motion authority finalization tests."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
from typing import Any

import pytest

from dimos.agents.capabilities import CAP_MOVEMENT, CapabilityRegistry
from dimos.agents.mcp import tool_stream
from dimos.agents.mcp.mcp_server import app, handle_request
from dimos.agents.mcp.test_rework_03_mcp import (
    _add_other_motion_skill,
    _BlockingWorld,
    _call,
    _json_text,
    _make_skill,
    _RecordingRpc,
    _reference_fixture,
    _StateSnapshot,
    _SyncTransport,
    _text,
    _wait_idle,
    _wait_until,
    _wire_mcp,
)
from dimos.navigation.experimental.native_vln.reference_world import ReferenceWorld


@pytest.fixture
def mcp_state():
    snapshot = _StateSnapshot()
    app.state.cap_registry = CapabilityRegistry()
    app.state.skills_by_name = {}
    app.state.rpc_calls = {}
    app.state.cap_acquire_timeout = 0.1
    app.state.event_loop = None
    if not hasattr(app.state, "sse_queues"):
        app.state.sse_queues = []
    try:
        yield app.state.cap_registry
    finally:
        snapshot.restore()


def _prepare_blocked_recovery(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
    answers: list[str] | None = None,
) -> tuple[Any, ...]:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    fixture, map_path = _reference_fixture(tmp_path, with_map=True)
    world = ReferenceWorld(
        offline_fixture=str(fixture),
        map_npz=str(map_path),
        capture_hz=0.1,
        image_width=8,
        image_height=6,
    )
    world.start()
    skill = _make_skill(world, answers or ["move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "blocked"})
    assert "Started" in _text(started), _text(started)
    _wait_idle(skill)
    status = json.loads(skill.get_vln_status())
    assert status["termination_reason"] == "BLOCKED", status
    run_id = status["run_id"]
    _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
    options = _json_text(_call(
        infos, rpc_calls, "get_vln_recovery_options", {"run_id": run_id}
    ))
    assert options.get("supported") is True, options
    option = next(
        item for item in options["options"] if len(item["actions"]) >= 2
    )
    return world, skill, infos, rpc_calls, run_id, options, option


class _CommitAbortRaceRegistry(CapabilityRegistry):
    """Actual registry with deterministic gates around commit vs abort."""

    def __init__(self) -> None:
        super().__init__()
        self.race_enabled = True
        self.observed_false = threading.Event()
        self.abort_entered = threading.Event()
        self.allow_worker_commit = threading.Event()
        self.commit_done = threading.Event()
        self._handled = False
        self._race_lock = threading.Lock()

    def _first(self) -> bool:
        with self._race_lock:
            if self._handled:
                return False
            self._handled = True
            return True

    def is_committed(self, capability: str, token: str) -> bool:
        result = super().is_committed(capability, token)
        if self.race_enabled and result is False and self._first():
            self.observed_false.set()
            self.allow_worker_commit.set()
            assert self.commit_done.wait(timeout=5.0)
        return result

    def abort_if_uncommitted(self, capability: str, token: str) -> bool:
        if self.race_enabled and self._first():
            self.abort_entered.set()
            self.allow_worker_commit.set()
            assert self.commit_done.wait(timeout=5.0)
        return super().abort_if_uncommitted(capability, token)


async def _wait_thread_event(event: threading.Event, timeout: float) -> bool:
    loop = asyncio.get_running_loop()
    future: asyncio.Future[bool] = loop.create_future()

    def waiter() -> None:
        got = event.wait(timeout)
        if not loop.is_closed():
            loop.call_soon_threadsafe(
                lambda: None if future.done() else future.set_result(got)
            )

    threading.Thread(target=waiter, daemon=True).start()
    return await future


def _async_cancel_handler(
    request: dict[str, Any],
    infos: list[Any],
    rpc_calls: dict[str, Any],
    started_event: threading.Event,
) -> bool:
    """Run handle_request as a task and cancel it after started_event."""

    async def run() -> bool:
        task = asyncio.create_task(handle_request(request, infos, rpc_calls))
        got_started = await _wait_thread_event(started_event, 3.0)
        assert got_started, "worker did not reach the deterministic barrier"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return task.cancelled()

    loop = asyncio.new_event_loop()
    executor = ThreadPoolExecutor(max_workers=4)
    loop.set_default_executor(executor)
    try:
        return loop.run_until_complete(run())
    finally:
        executor.shutdown(wait=False)
        loop.close()


# ---------------------------------------------------------------------------
# F1 — commit wins / abort race (atomic finalization)
# ---------------------------------------------------------------------------


def test_f1_commit_wins_abort_race_preserves_worker_token(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    registry = _CommitAbortRaceRegistry()
    app.state.cap_registry = registry
    world = _BlockingWorld()
    world.arm(block=True)
    skill = _make_skill(world, ["move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    other_calls: list[str] = []
    _add_other_motion_skill(infos, rpc_calls, other_calls)

    precommit = threading.Event()
    worker_done = threading.Event()
    worker_result: dict[str, Any] = {}
    tokens: dict[str, str] = {}
    original_commit = skill._commit_background_capability

    def gated_commit(token: str | None) -> bool:
        precommit.set()
        assert registry.allow_worker_commit.wait(timeout=5.0)
        result = original_commit(token)
        registry.commit_done.set()
        return result

    skill._commit_background_capability = gated_commit  # type: ignore[method-assign]

    def racing_rpc(
        instruction: str, _mcp_context: dict[str, Any] | None = None
    ) -> str:
        tokens["token"] = str((_mcp_context or {}).get("acquire_token"))

        def run_worker() -> None:
            try:
                worker_result["value"] = skill.navigate_with_vln(
                    instruction, _mcp_context=_mcp_context
                )
            except BaseException as exc:
                worker_result["error"] = exc
            finally:
                worker_done.set()

        t = threading.Thread(target=run_worker, daemon=True)
        t.start()
        assert precommit.wait(timeout=2.0)
        raise TimeoutError("simulated RPC timeout while worker commits")

    rpc_calls["navigate_with_vln"] = _RecordingRpc(racing_rpc)
    try:
        response = _call(
            infos, rpc_calls, "navigate_with_vln", {"instruction": "walk"}, req_id=701
        )
        assert response["result"].get("isError") is True, response
        assert worker_done.wait(timeout=2.0)
        assert "error" not in worker_result, worker_result
        assert "Started" in str(worker_result.get("value")), worker_result
        assert world.entered.wait(timeout=2.0)
        token = tokens["token"]
        # Commit won the atomic race: handler abort must not release it.
        assert registry.holder_token(CAP_MOVEMENT) == token
        assert registry.holds(CAP_MOVEMENT, token) is True
        assert "may still be running" in _text(response).lower(), _text(response)

        other = _call(infos, rpc_calls, "other_motion", {}, req_id=702)
        assert other_calls == [], other_calls
        assert registry.holder_token(CAP_MOVEMENT) == token
        assert "OTHER_MOTION_MOVED" not in _text(other), _text(other)

        stopped = _json_text(_call(infos, rpc_calls, "stop_vln", {}, req_id=703))
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True
        assert registry.snapshot() == {}
        _wait_idle(skill)
    finally:
        registry.allow_worker_commit.set()
        registry.commit_done.set()
        world.release.set()
        skill.stop()


# ---------------------------------------------------------------------------
# F2 — abort wins / late commit rejected
# ---------------------------------------------------------------------------


def test_f2_registry_abort_wins_late_commit_fails_atomic() -> None:
    registry = CapabilityRegistry()
    assert registry.acquire(
        ["movement"],
        tool_name="job",
        token="T1",
        allow_same_tool_takeover=False,
        committed=False,
    ) is None
    assert registry.abort_if_uncommitted("movement", "T1") is True
    assert registry.snapshot() == {}
    # Late commit must fail after abort, and repeat abort/release are harmless.
    assert registry.commit("movement", "T1") is False
    assert registry.release_by_token("T1") == []
    assert registry.abort_if_uncommitted("movement", "T1") is False

    # Commit first: abort must not release the committed exact token.
    assert registry.acquire(
        ["movement"],
        tool_name="job",
        token="T2",
        allow_same_tool_takeover=False,
        committed=False,
    ) is None
    assert registry.commit("movement", "T2") is True
    assert registry.commit("movement", "T2") is True  # idempotent
    assert registry.abort_if_uncommitted("movement", "T2") is False
    assert registry.holds("movement", "T2") is True
    assert registry.release_by_token("T2") == ["movement"]
    assert registry.abort_if_uncommitted("movement", "T2") is False


def test_f2_mcp_abort_wins_late_worker_commit_no_motion_and_next_starts(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _BlockingWorld()
    world.arm(block=False)
    skill = _make_skill(world, ["stop", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    precommit = threading.Event()
    allow_commit = threading.Event()
    worker_done = threading.Event()
    worker_result: dict[str, Any] = {}
    original_commit = skill._commit_background_capability

    def gated_commit(token: str | None) -> bool:
        precommit.set()
        assert allow_commit.wait(timeout=5.0)
        return original_commit(token)

    skill._commit_background_capability = gated_commit  # type: ignore[method-assign]

    def racing_rpc(
        instruction: str, _mcp_context: dict[str, Any] | None = None
    ) -> str:
        def run_worker() -> None:
            try:
                worker_result["value"] = skill.navigate_with_vln(
                    instruction, _mcp_context=_mcp_context
                )
            except BaseException as exc:
                worker_result["error"] = exc
            finally:
                worker_done.set()

        t = threading.Thread(target=run_worker, daemon=True)
        t.start()
        assert precommit.wait(timeout=2.0)
        raise TimeoutError("simulated timeout before commit")

    rpc_calls["navigate_with_vln"] = _RecordingRpc(racing_rpc)
    try:
        response = _call(
            infos, rpc_calls, "navigate_with_vln", {"instruction": "walk"}, req_id=711
        )
        assert response["result"].get("isError") is True, response
        # Handler atomic abort won before the worker could commit.
        assert mcp_state.snapshot() == {}
        allow_commit.set()
        assert worker_done.wait(timeout=2.0)
        assert "error" not in worker_result, worker_result
        assert "cannot start" in str(worker_result["value"]).lower(), worker_result
        assert world.calls == [], world.calls
        assert skill._runtime.current_run_id() is None
        assert mcp_state.snapshot() == {}

        # A later legitimate new task starts normally.
        rpc_calls["navigate_with_vln"] = _RecordingRpc(skill.navigate_with_vln)
        world.arm(block=False)
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "next"}, req_id=712)
        assert "Started" in _text(started), _text(started)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
    finally:
        allow_commit.set()
        world.release.set()
        skill.stop()


# ---------------------------------------------------------------------------
# F3 / F4 — caller cancellation of background MCP handler
# ---------------------------------------------------------------------------


def test_f3_committed_background_rpc_cancellation_preserves_token(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _BlockingWorld()
    world.arm(block=True)
    skill = _make_skill(world, ["move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    other_calls: list[str] = []
    _add_other_motion_skill(infos, rpc_calls, other_calls)
    rpc_started = threading.Event()
    release_rpc = threading.Event()
    tokens: dict[str, str] = {}

    def slow_rpc(
        instruction: str, _mcp_context: dict[str, Any] | None = None
    ) -> str:
        tokens["token"] = str((_mcp_context or {}).get("acquire_token"))
        result = skill.navigate_with_vln(instruction, _mcp_context=_mcp_context)
        assert "Started" in result, result
        rpc_started.set()
        assert release_rpc.wait(timeout=5.0)
        return result

    rpc_calls["navigate_with_vln"] = _RecordingRpc(slow_rpc)
    try:
        request = {
            "method": "tools/call",
            "id": 721,
            "params": {"name": "navigate_with_vln", "arguments": {"instruction": "walk"}},
        }
        assert _async_cancel_handler(request, infos, rpc_calls, rpc_started) is True
        release_rpc.set()
        assert world.entered.wait(timeout=2.0)
        token = tokens["token"]
        # Caller cancellation must not steal worker-owned committed authority.
        assert mcp_state.holder_token(CAP_MOVEMENT) == token
        assert mcp_state.holds(CAP_MOVEMENT, token) is True

        other = _call(infos, rpc_calls, "other_motion", {}, req_id=722)
        assert other_calls == [], other_calls
        assert "OTHER_MOTION_MOVED" not in _text(other), _text(other)
        assert mcp_state.holder_token(CAP_MOVEMENT) == token

        stopped = _json_text(_call(infos, rpc_calls, "stop_vln", {}, req_id=723))
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)
    finally:
        release_rpc.set()
        world.release.set()
        skill.stop()


def test_f4_uncommitted_background_rpc_cancellation_aborts_provisional(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _BlockingWorld()
    world.arm(block=True)
    skill = _make_skill(world, ["stop", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    precommit = threading.Event()
    allow_commit = threading.Event()
    rpc_started = threading.Event()
    release_rpc = threading.Event()
    worker_done = threading.Event()
    worker_result: dict[str, Any] = {}
    original_commit = skill._commit_background_capability

    def gated_commit(token: str | None) -> bool:
        precommit.set()
        assert allow_commit.wait(timeout=5.0)
        return original_commit(token)

    skill._commit_background_capability = gated_commit  # type: ignore[method-assign]

    def slow_rpc(
        instruction: str, _mcp_context: dict[str, Any] | None = None
    ) -> str:
        def run_worker() -> None:
            try:
                worker_result["value"] = skill.navigate_with_vln(
                    instruction, _mcp_context=_mcp_context
                )
            except BaseException as exc:
                worker_result["error"] = exc
            finally:
                worker_done.set()

        t = threading.Thread(target=run_worker, daemon=True)
        t.start()
        assert precommit.wait(timeout=2.0)
        rpc_started.set()
        assert release_rpc.wait(timeout=5.0)
        raise TimeoutError("cancelled before worker commit")

    rpc_calls["navigate_with_vln"] = _RecordingRpc(slow_rpc)
    try:
        request = {
            "method": "tools/call",
            "id": 731,
            "params": {"name": "navigate_with_vln", "arguments": {"instruction": "walk"}},
        }
        assert _async_cancel_handler(request, infos, rpc_calls, rpc_started) is True
        # Provisional reservation was atomically aborted on cancellation.
        assert mcp_state.snapshot() == {}
        allow_commit.set()
        release_rpc.set()
        assert worker_done.wait(timeout=2.0)
        assert "error" not in worker_result, worker_result
        assert "cannot start" in str(worker_result["value"]).lower(), worker_result
        assert world.calls == [], world.calls
        assert mcp_state.snapshot() == {}
        assert skill._runtime.current_run_id() is None

        rpc_calls["navigate_with_vln"] = _RecordingRpc(skill.navigate_with_vln)
        world.arm(block=False)
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "fresh"}, req_id=732)
        assert "Started" in _text(started), _text(started)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
    finally:
        allow_commit.set()
        release_rpc.set()
        world.release.set()
        skill.stop()


# ---------------------------------------------------------------------------
# F5 / F6 / F10 — instant recovery under RPC timeout/cancellation
# ---------------------------------------------------------------------------


def test_f5_instant_recovery_rpc_timeout_preserves_token_until_actual_completion(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, skill, infos, rpc_calls, run_id, options, option = _prepare_blocked_recovery(
        tmp_path, mcp_state, monkeypatch
    )
    other_calls: list[str] = []
    _add_other_motion_skill(infos, rpc_calls, other_calls)
    real_execute = world.execute_action
    action_entered = threading.Event()
    release_action = threading.Event()
    action_calls = 0

    def gated_execute(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal action_calls
        action_calls += 1
        if action_calls == 1:
            action_entered.set()
            assert release_action.wait(timeout=5.0)
        return real_execute(*args, **kwargs)

    world.execute_action = gated_execute  # type: ignore[method-assign]
    tokens: dict[str, str] = {}
    worker_result: dict[str, Any] = {}
    worker_done = threading.Event()

    def timing_out_recovery(
        option_id: str,
        plan_id: str,
        run_id: str,
        _mcp_context: dict[str, Any] | None = None,
    ) -> str:
        tokens["token"] = str((_mcp_context or {}).get("acquire_token"))

        def run_worker() -> None:
            try:
                worker_result["value"] = skill.execute_vln_recovery_option(
                    option_id,
                    plan_id,
                    run_id,
                    _mcp_context=_mcp_context,
                )
            except BaseException as exc:
                worker_result["error"] = exc
            finally:
                worker_done.set()

        t = threading.Thread(target=run_worker, daemon=True)
        t.start()
        assert action_entered.wait(timeout=3.0)
        raise TimeoutError("simulated recovery RPC timeout while recovery runs")

    rpc_calls["execute_vln_recovery_option"] = _RecordingRpc(timing_out_recovery)
    try:
        response = _call(
            infos,
            rpc_calls,
            "execute_vln_recovery_option",
            {
                "option_id": option["option_id"],
                "plan_id": options["plan_id"],
                "run_id": run_id,
            },
            req_id=741,
        )
        assert response["result"].get("isError") is True, response
        token = tokens["token"]
        # Committed recovery authority must survive the RPC timeout.
        assert mcp_state.holder_token(CAP_MOVEMENT) == token
        assert mcp_state.holds(CAP_MOVEMENT, token) is True
        assert "may still be running" in _text(response).lower(), _text(response)
        assert action_calls == 1

        other = _call(infos, rpc_calls, "other_motion", {}, req_id=742)
        assert other_calls == [], other_calls
        assert "OTHER_MOTION_MOVED" not in _text(other), _text(other)
        assert mcp_state.holder_token(CAP_MOVEMENT) == token

        release_action.set()
        assert worker_done.wait(timeout=5.0)
        assert "error" not in worker_result, worker_result
        recovery = json.loads(str(worker_result["value"]))
        assert recovery["status"] in ("COMPLETED", "PARTIAL"), recovery
        assert action_calls == 2, action_calls
        assert mcp_state.snapshot() == {}
    finally:
        release_action.set()
        worker_done.wait(timeout=2.0)
        try:
            world.stop()
        finally:
            skill.stop()


def test_f6_instant_recovery_rpc_cancellation_preserves_token_until_stop(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, skill, infos, rpc_calls, run_id, options, option = _prepare_blocked_recovery(
        tmp_path, mcp_state, monkeypatch
    )
    other_calls: list[str] = []
    _add_other_motion_skill(infos, rpc_calls, other_calls)
    real_execute = world.execute_action
    action_entered = threading.Event()
    release_action = threading.Event()
    action_calls = 0

    def gated_execute(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal action_calls
        action_calls += 1
        if action_calls == 1:
            action_entered.set()
            assert release_action.wait(timeout=5.0)
        return real_execute(*args, **kwargs)

    real_revoke = world.revoke_recovery
    revoked_event = threading.Event()
    revoked_entries: list[str | None] = []

    def tracking_revoke(run_id_arg: str | None = None) -> dict[str, Any]:
        revoked_entries.append(run_id_arg)
        revoked_event.set()
        return real_revoke(run_id_arg)

    world.execute_action = gated_execute  # type: ignore[method-assign]
    world.revoke_recovery = tracking_revoke  # type: ignore[method-assign]
    tokens: dict[str, str] = {}
    worker_result: dict[str, Any] = {}
    worker_done = threading.Event()
    rpc_started = threading.Event()
    release_rpc = threading.Event()
    stop_thread: threading.Thread | None = None

    def cancellable_recovery(
        option_id: str,
        plan_id: str,
        run_id: str,
        _mcp_context: dict[str, Any] | None = None,
    ) -> str:
        tokens["token"] = str((_mcp_context or {}).get("acquire_token"))

        def run_worker() -> None:
            try:
                worker_result["value"] = skill.execute_vln_recovery_option(
                    option_id,
                    plan_id,
                    run_id,
                    _mcp_context=_mcp_context,
                )
            except BaseException as exc:
                worker_result["error"] = exc
            finally:
                worker_done.set()

        t = threading.Thread(target=run_worker, daemon=True)
        t.start()
        assert action_entered.wait(timeout=3.0)
        rpc_started.set()
        assert release_rpc.wait(timeout=5.0)
        assert worker_done.wait(timeout=5.0)
        if "error" in worker_result:
            raise worker_result["error"]
        return str(worker_result["value"])

    rpc_calls["execute_vln_recovery_option"] = _RecordingRpc(cancellable_recovery)
    request = {
        "method": "tools/call",
        "id": 751,
        "params": {
            "name": "execute_vln_recovery_option",
            "arguments": {
                "option_id": option["option_id"],
                "plan_id": options["plan_id"],
                "run_id": run_id,
            },
        },
    }
    try:
        assert _async_cancel_handler(request, infos, rpc_calls, rpc_started) is True
        release_rpc.set()
        token = tokens["token"]
        assert mcp_state.holder_token(CAP_MOVEMENT) == token
        assert mcp_state.holds(CAP_MOVEMENT, token) is True
        assert action_calls == 1

        other = _call(infos, rpc_calls, "other_motion", {}, req_id=752)
        assert other_calls == [], other_calls
        assert "OTHER_MOTION_MOVED" not in _text(other), _text(other)
        assert mcp_state.holder_token(CAP_MOVEMENT) == token

        stop_response: dict[str, Any] = {}

        def run_stop() -> None:
            stop_response["value"] = _call(
                infos, rpc_calls, "stop_vln", {}, req_id=753
            )

        stop_thread = threading.Thread(target=run_stop, daemon=True)
        stop_thread.start()
        assert revoked_event.wait(timeout=2.0)
        assert mcp_state.holds(CAP_MOVEMENT, token) is True
        release_action.set()
        stop_thread.join(timeout=5.0)
        assert not stop_thread.is_alive()
        assert worker_done.wait(timeout=5.0)
        assert "error" not in worker_result, worker_result
        recovery = json.loads(str(worker_result["value"]))
        assert recovery["status"] == "RECOVERY_REVOKED", recovery
        assert len(recovery["executed_actions"]) == 1, recovery
        assert action_calls == 1
        stopped = _json_text(stop_response["value"])
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True
        assert stopped["motion_authority_release_status"] == "confirmed"
        assert mcp_state.snapshot() == {}
        assert set(revoked_entries) == {run_id}, revoked_entries
    finally:
        release_action.set()
        release_rpc.set()
        worker_done.wait(timeout=2.0)
        if stop_thread is not None:
            stop_thread.join(timeout=2.0)
        try:
            world.stop()
        finally:
            skill.stop()


def test_f10_stop_during_uncertain_recovery_timeout_revokes_and_releases(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, skill, infos, rpc_calls, run_id, options, option = _prepare_blocked_recovery(
        tmp_path, mcp_state, monkeypatch
    )
    real_execute = world.execute_action
    action_entered = threading.Event()
    release_action = threading.Event()
    action_calls = 0

    def gated_execute(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal action_calls
        action_calls += 1
        if action_calls == 1:
            action_entered.set()
            assert release_action.wait(timeout=5.0)
        return real_execute(*args, **kwargs)

    real_revoke = world.revoke_recovery
    revoked_event = threading.Event()
    revoked_entries: list[str | None] = []

    def tracking_revoke(run_id_arg: str | None = None) -> dict[str, Any]:
        revoked_entries.append(run_id_arg)
        revoked_event.set()
        return real_revoke(run_id_arg)

    world.execute_action = gated_execute  # type: ignore[method-assign]
    world.revoke_recovery = tracking_revoke  # type: ignore[method-assign]
    tokens: dict[str, str] = {}
    worker_result: dict[str, Any] = {}
    worker_done = threading.Event()
    stop_thread: threading.Thread | None = None

    def timing_out_recovery(
        option_id: str,
        plan_id: str,
        run_id: str,
        _mcp_context: dict[str, Any] | None = None,
    ) -> str:
        tokens["token"] = str((_mcp_context or {}).get("acquire_token"))

        def run_worker() -> None:
            try:
                worker_result["value"] = skill.execute_vln_recovery_option(
                    option_id,
                    plan_id,
                    run_id,
                    _mcp_context=_mcp_context,
                )
            except BaseException as exc:
                worker_result["error"] = exc
            finally:
                worker_done.set()

        t = threading.Thread(target=run_worker, daemon=True)
        t.start()
        assert action_entered.wait(timeout=3.0)
        raise TimeoutError("simulated recovery RPC timeout before stop")

    rpc_calls["execute_vln_recovery_option"] = _RecordingRpc(timing_out_recovery)
    try:
        response = _call(
            infos,
            rpc_calls,
            "execute_vln_recovery_option",
            {
                "option_id": option["option_id"],
                "plan_id": options["plan_id"],
                "run_id": run_id,
            },
            req_id=761,
        )
        assert response["result"].get("isError") is True, response
        token = tokens["token"]
        assert mcp_state.holder_token(CAP_MOVEMENT) == token
        assert mcp_state.holds(CAP_MOVEMENT, token) is True

        stop_response: dict[str, Any] = {}

        def run_stop() -> None:
            stop_response["value"] = _call(
                infos, rpc_calls, "stop_vln", {}, req_id=762
            )

        stop_thread = threading.Thread(target=run_stop, daemon=True)
        stop_thread.start()
        assert revoked_event.wait(timeout=2.0)
        assert mcp_state.holds(CAP_MOVEMENT, token) is True
        release_action.set()
        stop_thread.join(timeout=5.0)
        assert not stop_thread.is_alive()
        assert worker_done.wait(timeout=5.0)
        assert "error" not in worker_result, worker_result
        recovery = json.loads(str(worker_result["value"]))
        assert recovery["status"] == "RECOVERY_REVOKED", recovery
        assert len(recovery["executed_actions"]) == 1, recovery
        assert action_calls == 1
        stopped = _json_text(stop_response["value"])
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True
        assert stopped["motion_authority_release_status"] == "confirmed"
        assert mcp_state.snapshot() == {}
        assert set(revoked_entries) == {run_id}, revoked_entries
    finally:
        release_action.set()
        worker_done.wait(timeout=2.0)
        if stop_thread is not None:
            stop_thread.join(timeout=2.0)
        try:
            world.stop()
        finally:
            skill.stop()


# ---------------------------------------------------------------------------
# F7 / F8 / F9 — normal completion, stale cleanup, competing motion
# ---------------------------------------------------------------------------


def test_f7_normal_background_and_recovery_completion_release_exact_token(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _BlockingWorld()
    world.arm(block=False)
    skill = _make_skill(world, ["stop"])
    infos, rpc_calls = _wire_mcp(skill)
    try:
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "one"}, req_id=771)
        assert "Started" in _text(started), _text(started)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
        bg_token = rpc_calls["navigate_with_vln"].calls[0][1]["_mcp_context"][
            "acquire_token"
        ]
        assert mcp_state.holds(CAP_MOVEMENT, bg_token) is False
        assert json.loads(skill.get_vln_status())["state"] == "COMPLETED"
    finally:
        world.release.set()
        skill.stop()

    world2, skill2, infos2, rpc_calls2, _, options2, option2 = _prepare_blocked_recovery(
        tmp_path, mcp_state, monkeypatch
    )
    try:
        result = _json_text(_call(
            infos2,
            rpc_calls2,
            "execute_vln_recovery_option",
            {
                "option_id": option2["option_id"],
                "plan_id": options2["plan_id"],
                "run_id": options2["run_id"],
            },
            req_id=772,
        ))
        assert result["status"] in ("COMPLETED", "PARTIAL"), result
        assert mcp_state.snapshot() == {}
        if rpc_calls2["execute_vln_recovery_option"].calls:
            rec_token = rpc_calls2["execute_vln_recovery_option"].calls[0][1][
                "_mcp_context"
            ]["acquire_token"]
            assert mcp_state.holds(CAP_MOVEMENT, rec_token) is False
    finally:
        try:
            world2.stop()
        finally:
            skill2.stop()


def test_f8_old_token_cleanup_cannot_release_new_token(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _BlockingWorld()
    world.arm(block=False)
    skill = _make_skill(world, ["stop", "move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    inner_rpcs = dict(rpc_calls)
    inner_rpcs["navigate_with_vln"] = _RecordingRpc(skill.navigate_with_vln)
    other_calls: list[str] = []
    _add_other_motion_skill(infos, inner_rpcs, other_calls)
    tokens: dict[str, str] = {}

    def old_rpc_then_new_holder(
        instruction: str, _mcp_context: dict[str, Any] | None = None
    ) -> str:
        tokens["old"] = str((_mcp_context or {}).get("acquire_token"))
        started = skill.navigate_with_vln(instruction, _mcp_context=_mcp_context)
        assert "Started" in started, started
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
        world.arm(block=True)
        inner = _call(
            infos,
            inner_rpcs,
            "navigate_with_vln",
            {"instruction": "new"},
            req_id=781,
        )
        assert "Started" in _text(inner), _text(inner)
        new_token = mcp_state.holder_token(CAP_MOVEMENT)
        assert new_token and new_token != tokens["old"]
        tokens["new"] = new_token
        raise TimeoutError("late failure of old RPC after new holder exists")

    rpc_calls["navigate_with_vln"] = _RecordingRpc(old_rpc_then_new_holder)
    try:
        response = _call(
            infos, rpc_calls, "navigate_with_vln", {"instruction": "old"}, req_id=780
        )
        assert response["result"].get("isError") is True, response
        assert world.entered.wait(timeout=2.0)
        assert mcp_state.holder_token(CAP_MOVEMENT) == tokens["new"]
        assert mcp_state.holds(CAP_MOVEMENT, tokens["new"]) is True
        other = _call(infos, inner_rpcs, "other_motion", {}, req_id=782)
        assert other_calls == [], other_calls
        assert "OTHER_MOTION_MOVED" not in _text(other), _text(other)
        stopped = _json_text(_call(infos, inner_rpcs, "stop_vln", {}, req_id=783))
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)
    finally:
        world.release.set()
        skill.stop()


def test_f9_competing_motion_request_rejected_while_authority_held(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _BlockingWorld()
    world.arm(block=True)
    skill = _make_skill(world, ["move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    other_calls: list[str] = []
    _add_other_motion_skill(infos, rpc_calls, other_calls)
    try:
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "walk"}, req_id=791)
        assert "Started" in _text(started), _text(started)
        assert world.entered.wait(timeout=2.0)
        token = mcp_state.holder_token(CAP_MOVEMENT)
        assert token
        other = _call(infos, rpc_calls, "other_motion", {}, req_id=792)
        assert other_calls == [], other_calls
        assert "OTHER_MOTION_MOVED" not in _text(other), _text(other)
        assert mcp_state.holder_token(CAP_MOVEMENT) == token
        stopped = _json_text(_call(infos, rpc_calls, "stop_vln", {}, req_id=793))
        assert stopped["status"] == "STOPPED", stopped
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)
    finally:
        world.release.set()
        skill.stop()
