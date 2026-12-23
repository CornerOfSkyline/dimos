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

"""M3-05-REWORK-03 A/B/C actual MCP authority and lifecycle tests."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np
from PIL import Image as PILImage
import pytest

from dimos.agents.capabilities import CAP_MOVEMENT, CapabilityRegistry
from dimos.agents.mcp import tool_stream
from dimos.agents.mcp.mcp_server import (
    _fan_out_to_sse_queues,
    app,
    handle_request,
)
from dimos.core.module import SkillInfo
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.navigation.experimental.native_vln.reference_world import ReferenceWorld
from dimos.navigation.experimental.native_vln.skill import NativeVlnSkill


def _image(ts: float | None = None) -> Image:
    image = Image(data=np.zeros((8, 6, 3), dtype=np.uint8), format=ImageFormat.RGB)
    image.ts = time.time() - 1.0 if ts is None else ts
    return image


def _pose() -> PoseStamped:
    return PoseStamped(
        position=Vector3(0.0, 0.0, 0.0),
        orientation=Quaternion.from_euler(Vector3(0.0, 0.0, 0.0)),
        frame_id="odom",
    )


class _FakeStream:
    def __init__(self) -> None:
        self._subs: list[Any] = []

    def subscribe(self, callback: Any) -> Any:
        self._subs.append(callback)

        def unsubscribe() -> None:
            if callback in self._subs:
                self._subs.remove(callback)

        return unsubscribe

    def publish(self, image: Image) -> None:
        for callback in list(self._subs):
            callback(image)


class _SyncTransport:
    def __init__(self, topic: str) -> None:
        self.topic = topic

    def start(self) -> None:
        pass

    def publish(self, frame: dict[str, Any]) -> None:
        _fan_out_to_sse_queues(frame)

    def stop(self) -> None:
        pass


class _BlockingWorld:
    def __init__(self) -> None:
        self.pose = {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}
        self.calls: list[tuple[Any, ...]] = []
        self.stops = 0
        self.stop_cleanup_args: list[bool] = []
        self.stop_run_ids: list[str | None] = []
        self.revoked: list[str | None] = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block = False
        self._capture_index = 0
        self.color_image = _FakeStream()

    def arm(self, *, block: bool) -> None:
        self.block = block
        self.entered.clear()
        self.release.clear()

    def _capture(
        self, run_id: str, turn_id: int, action_index: int
    ) -> dict[str, Any]:
        self._capture_index += 1
        ts = time.time()
        capture = {
            "capture_id": f"rw03-cap-{self._capture_index}",
            "captured_at": ts,
            "pose": dict(self.pose),
            "run_id": run_id,
            "turn_id": turn_id,
            "action_index": action_index,
        }
        self.color_image.publish(_image(ts))
        return capture

    def execute_action(
        self,
        action_id: int,
        magnitude: float,
        unit: str,
        run_id: str = "",
        turn_id: int = 0,
        action_index: int = 0,
    ) -> dict[str, Any]:
        self.calls.append((action_id, magnitude, unit, run_id, turn_id))
        self.entered.set()
        if self.block:
            self.release.wait(timeout=float(getattr(self, "wait_timeout", 5.0)))
        if action_id == 1:
            self.pose["x"] += magnitude / 100.0
        capture = self._capture(run_id, turn_id, action_index)
        return {
            "status": "COMPLETED",
            "run_id": run_id,
            "turn_id": turn_id,
            "action_index": action_index,
            "final_pose": dict(self.pose),
            "capture": capture,
            "capture_id": capture["capture_id"],
            "physical_success": False,
        }

    def stop_reference(
        self, cleanup: bool = False, run_id: str | None = None
    ) -> dict[str, Any]:
        self.stops += 1
        self.stop_cleanup_args.append(cleanup)
        self.stop_run_ids.append(run_id)
        self.release.set()
        return {
            "stop_requested": True,
            "stop_ack": {"status": "reference_stop_recorded"},
            "physical_success": False,
        }

    def revoke_recovery(self, run_id: str | None = None) -> dict[str, Any]:
        self.revoked.append(run_id)
        return {
            "revoked": [run_id] if run_id else [],
            "physical_success": False,
        }


class _RegistryCapabilityServer:
    def __init__(self, registry: CapabilityRegistry) -> None:
        self.registry = registry

    def capability_held_by_token(self, capability: str, token: str) -> bool:
        return self.registry.holds(capability, token)

    def commit_background_capability(self, capability: str, token: str) -> bool:
        return self.registry.commit(capability, token)

    def release_capability_token(self, capability: str, token: str) -> bool:
        if not self.registry.holds(capability, token):
            return False
        return capability in self.registry.release_by_token(token)


class _RecordingRpc:
    def __init__(self, fn: Any) -> None:
        self.fn = fn
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append((args, kwargs))
        return self.fn(*args, **kwargs)


class _StateSnapshot:
    def __init__(self) -> None:
        self.attrs = {
            name: getattr(app.state, name, None)
            for name in (
                "cap_registry",
                "skills_by_name",
                "rpc_calls",
                "cap_acquire_timeout",
                "event_loop",
                "sse_queues",
            )
        }

    def restore(self) -> None:
        for name, value in self.attrs.items():
            setattr(app.state, name, value)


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


def _make_skill(
    world: Any,
    answers: list[str],
    *,
    stop_timeout_s: float = 2.0,
) -> NativeVlnSkill:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=5,
        observation_settle_s=0.0,
        observation_timeout_s=0.5,
        stop_timeout_s=stop_timeout_s,
    )
    skill.reference_world = world  # type: ignore[assignment]
    skill._mcp_server = _RegistryCapabilityServer(app.state.cap_registry)  # type: ignore[assignment]
    skill._on_color_image(_image())
    skill._latest_odom = _pose()
    world.color_image.subscribe(skill._on_color_image)
    iterator = iter(answers)
    skill._chat = lambda client, messages: next(iterator)  # type: ignore[method-assign]
    return skill


def _wire_mcp(skill: NativeVlnSkill) -> tuple[list[Any], dict[str, _RecordingRpc]]:
    infos = list(skill.get_skills())
    app.state.skills_by_name = {info.func_name: info for info in infos}
    rpc_calls = {
        info.func_name: _RecordingRpc(getattr(skill, info.func_name))
        for info in infos
    }
    app.state.rpc_calls = rpc_calls
    return infos, rpc_calls


def _call(
    infos: list[Any],
    rpc_calls: dict[str, Any],
    name: str,
    arguments: dict[str, Any] | None = None,
    req_id: int = 1,
) -> dict[str, Any]:
    response = asyncio.run(handle_request(
        {
            "method": "tools/call",
            "id": req_id,
            "params": {"name": name, "arguments": arguments or {}},
        },
        infos,
        rpc_calls,
    ))
    assert response is not None
    return response


def _text(response: dict[str, Any]) -> str:
    result = response.get("result") or {}
    content = result.get("content") or []
    if not content:
        return json.dumps(response)
    return str(content[0].get("text", ""))


def _json_text(response: dict[str, Any]) -> dict[str, Any]:
    value = json.loads(_text(response))
    assert isinstance(value, dict)
    return value


def _wait_idle(skill: NativeVlnSkill, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = skill._runtime.snapshot()
        state = snapshot.state if snapshot is not None else None
        if state not in ("RUNNING", "STOPPING") and not skill._running.is_set():
            return
        time.sleep(0.01)
    raise AssertionError("VLN task did not become idle")


def _wait_until(predicate: Any, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition not reached")


def _reference_fixture(tmp_path: Path, *, with_map: bool) -> tuple[Path, Path | None]:
    image = tmp_path / "frame.png"
    PILImage.fromarray(np.zeros((8, 6, 3), dtype=np.uint8)).save(image)
    fixture = tmp_path / "fixture.json"
    fixture.write_text(json.dumps({
        "initial_pose": {"x": 1.0, "y": 2.0, "yaw_rad": 0.0},
        "captures": [str(image)],
    }))
    if not with_map:
        return fixture, None
    obstacle = np.zeros((300, 300), dtype=bool)
    support = np.ones((300, 300), dtype=bool)
    obstacle[98:103, 58:63] = True
    map_path = tmp_path / "collision_map.npz"
    np.savez(
        map_path,
        obstacle=obstacle,
        support=support,
        origin=np.array([0.0, 0.0]),
        resolution=np.array(0.02),
        footprint=np.array([-0.05, 0.05, -0.05, 0.05]),
    )
    return fixture, map_path


def _add_other_motion_skill(
    infos: list[Any],
    rpc_calls: dict[str, Any],
    calls: list[str],
) -> None:
    def other_motion() -> str:
        calls.append("moved")
        return "OTHER_MOTION_MOVED"

    info = SkillInfo(
        class_name="OtherMotion",
        func_name="other_motion",
        args_schema=json.dumps({"type": "object", "properties": {}}),
        uses=(CAP_MOVEMENT,),
        lifecycle="instant",
    )
    infos.append(info)
    app.state.skills_by_name[info.func_name] = info
    rpc_calls[info.func_name] = _RecordingRpc(other_motion)


# ---------------------------------------------------------------------------
# A — exclusive motion authority for instant recovery
# ---------------------------------------------------------------------------


def test_a_duplicate_recovery_preserves_token_blocks_motion_and_stop_releases(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    skill = _make_skill(world, ["move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    third_calls: list[str] = []
    _add_other_motion_skill(infos, rpc_calls, third_calls)
    recovery_thread: threading.Thread | None = None
    stop_thread: threading.Thread | None = None
    release_action = threading.Event()
    release_revoke = threading.Event()
    try:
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

        real_execute = world.execute_action
        action_entered = threading.Event()
        action_count = 0

        def gated_execute(*args: Any, **kwargs: Any) -> dict[str, Any]:
            nonlocal action_count
            action_count += 1
            if action_count == 1:
                action_entered.set()
                assert release_action.wait(timeout=5.0)
            return real_execute(*args, **kwargs)

        real_revoke = world.revoke_recovery
        revoked_calls: list[str | None] = []
        revoked_event = threading.Event()

        def tracking_revoke(run_id_arg: str | None = None) -> dict[str, Any]:
            revoked_calls.append(run_id_arg)
            revoked_event.set()
            return real_revoke(run_id_arg)

        world.execute_action = gated_execute  # type: ignore[method-assign]
        world.revoke_recovery = tracking_revoke  # type: ignore[method-assign]
        world.stop_reference = lambda cleanup=False, run_id=None: {  # type: ignore[method-assign]
            "stop_requested": True,
            "stop_ack": {"status": "reference_stop_recorded"},
            "physical_success": False,
        }

        recovery_response: dict[str, Any] = {}

        def run_recovery() -> None:
            recovery_response["value"] = _call(
                infos,
                rpc_calls,
                "execute_vln_recovery_option",
                {
                    "option_id": option["option_id"],
                    "plan_id": options["plan_id"],
                    "run_id": run_id,
                },
                req_id=501,
            )

        recovery_thread = threading.Thread(target=run_recovery, daemon=True)
        recovery_thread.start()
        assert action_entered.wait(timeout=3.0)
        assert len(rpc_calls["execute_vln_recovery_option"].calls) == 1
        t1 = rpc_calls["execute_vln_recovery_option"].calls[0][1][
            "_mcp_context"
        ]["acquire_token"]
        assert mcp_state.holder_token(CAP_MOVEMENT) == t1

        duplicate = _call(
            infos,
            rpc_calls,
            "execute_vln_recovery_option",
            {
                "option_id": option["option_id"],
                "plan_id": options["plan_id"],
                "run_id": run_id,
            },
            req_id=502,
        )
        assert "Started" not in _text(duplicate), _text(duplicate)
        assert len(rpc_calls["execute_vln_recovery_option"].calls) == 1, (
            rpc_calls["execute_vln_recovery_option"].calls
        )
        assert mcp_state.holder_token(CAP_MOVEMENT) == t1
        assert mcp_state.holds(CAP_MOVEMENT, t1) is True

        other = _call(infos, rpc_calls, "other_motion", {}, req_id=503)
        assert third_calls == [], third_calls
        assert mcp_state.holder_token(CAP_MOVEMENT) == t1
        assert "OTHER_MOTION_MOVED" not in _text(other), _text(other)

        stop_response: dict[str, Any] = {}

        def run_stop() -> None:
            stop_response["value"] = _call(
                infos, rpc_calls, "stop_vln", {}, req_id=504
            )

        stop_thread = threading.Thread(target=run_stop, daemon=True)
        stop_thread.start()
        assert revoked_event.wait(timeout=3.0)
        assert mcp_state.holds(CAP_MOVEMENT, t1) is True
        assert action_count == 1
        release_action.set()
        recovery_thread.join(timeout=5.0)
        stop_thread.join(timeout=5.0)
        assert not recovery_thread.is_alive() and not stop_thread.is_alive()

        assert action_count == 1, action_count
        assert run_id in revoked_calls, revoked_calls
        recovery = _json_text(recovery_response["value"])
        assert recovery["status"] == "RECOVERY_REVOKED", recovery
        assert len(recovery["executed_actions"]) == 1, recovery
        stop = _json_text(stop_response["value"])
        assert stop["status"] == "STOPPED", stop
        assert stop["motion_authority_released"] is True, stop
        assert stop["motion_authority_release_status"] == "confirmed", stop
        assert mcp_state.holds(CAP_MOVEMENT, t1) is False
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)

        # A new task can start normally after the exact original token release.
        fresh = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "new"})
        assert "Started" in _text(fresh), _text(fresh)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
    finally:
        release_action.set()
        release_revoke.set()
        if recovery_thread is not None:
            recovery_thread.join(timeout=2.0)
        if stop_thread is not None:
            stop_thread.join(timeout=2.0)
        try:
            world.stop()
        finally:
            skill.stop()


# ---------------------------------------------------------------------------
# B — committed authority survives RPC response loss; rollback cases
# ---------------------------------------------------------------------------


def test_b1_pre_commit_initialization_failure_releases_own_token_no_task(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _BlockingWorld()
    skill = _make_skill(world, ["stop", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    original_start_tool = skill.start_tool
    skill.start_tool = lambda name: (_ for _ in ()).throw(RuntimeError("init fail"))  # type: ignore[method-assign]
    try:
        response = _call(
            infos, rpc_calls, "navigate_with_vln", {"instruction": "one"}, req_id=511
        )
        assert response["result"].get("isError") is True, response
        assert mcp_state.snapshot() == {}
        assert skill._runtime.current_run_id() is None
        assert skill._running.is_set() is False

        skill.start_tool = original_start_tool  # type: ignore[method-assign]
        world.arm(block=False)
        ok = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "two"}, req_id=512)
        assert "Started" in _text(ok), _text(ok)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
    finally:
        skill.stop()


def test_b2_post_commit_pre_thread_rollback_releases_exact_token(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _BlockingWorld()
    skill = _make_skill(world, ["stop"])
    infos, rpc_calls = _wire_mcp(skill)
    original_mark = skill._runtime.mark_running
    calls = 0

    def flaky_mark_running(handle: Any) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("pre-thread rollback injection")
        return original_mark(handle)

    skill._runtime.mark_running = flaky_mark_running  # type: ignore[method-assign]
    try:
        response = _call(
            infos, rpc_calls, "navigate_with_vln", {"instruction": "one"}, req_id=521
        )
        assert response["result"].get("isError") is True, response
        assert mcp_state.snapshot() == {}
        assert skill._runtime.current_run_id() is None
        assert skill._running.is_set() is False
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "FAILED", status
        assert status["termination_reason"] == "EXECUTION_ERROR", status

        world.arm(block=False)
        ok = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "two"}, req_id=522)
        assert "Started" in _text(ok), _text(ok)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
    finally:
        skill._runtime.mark_running = original_mark  # type: ignore[method-assign]
        skill.stop()


def test_b3_post_commit_rpc_response_loss_preserves_token_until_stop(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _BlockingWorld()
    world.arm(block=True)
    skill = _make_skill(world, ["move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    third_calls: list[str] = []
    _add_other_motion_skill(infos, rpc_calls, third_calls)

    def lost_response(
        instruction: str, _mcp_context: dict[str, Any] | None = None
    ) -> str:
        result = skill.navigate_with_vln(instruction, _mcp_context=_mcp_context)
        assert "Started" in result, result
        raise TimeoutError("simulated RPC response loss after commit")

    rpc_calls["navigate_with_vln"] = _RecordingRpc(lost_response)
    try:
        response = _call(
            infos, rpc_calls, "navigate_with_vln", {"instruction": "walk"}, req_id=531
        )
        assert response["result"].get("isError") is True, response
        assert "may still be running" in _text(response).lower(), _text(response)
        assert world.entered.wait(timeout=2.0)
        t1 = rpc_calls["navigate_with_vln"].calls[0][1]["_mcp_context"][
            "acquire_token"
        ]
        assert mcp_state.holder_token(CAP_MOVEMENT) == t1
        assert mcp_state.holds(CAP_MOVEMENT, t1) is True

        other = _call(infos, rpc_calls, "other_motion", {}, req_id=532)
        assert third_calls == [], third_calls
        assert mcp_state.holder_token(CAP_MOVEMENT) == t1
        assert "OTHER_MOTION_MOVED" not in _text(other), _text(other)

        stopped = _json_text(_call(infos, rpc_calls, "stop_vln", {}, req_id=533))
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)

        # No automatic restart was issued.
        assert len(rpc_calls["navigate_with_vln"].calls) == 1
        assert json.loads(skill.get_vln_status())["state"] == "CANCELLED"
    finally:
        world.release.set()
        skill.stop()


def test_b4_stale_rpc_exception_does_not_release_new_holder(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _BlockingWorld()
    skill = _make_skill(world, ["stop", "move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    inner_rpcs = dict(rpc_calls)
    inner_rpcs["navigate_with_vln"] = _RecordingRpc(skill.navigate_with_vln)
    new_token_holder: dict[str, str] = {}

    def replacement_then_loss(
        instruction: str, _mcp_context: dict[str, Any] | None = None
    ) -> str:
        started = skill.navigate_with_vln(instruction, _mcp_context=_mcp_context)
        assert "Started" in started, started
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
        world.arm(block=True)
        inner = _call(
            infos, inner_rpcs, "navigate_with_vln", {"instruction": "new"}, req_id=541
        )
        assert "Started" in _text(inner), _text(inner)
        new_token = mcp_state.holder_token(CAP_MOVEMENT)
        assert new_token
        new_token_holder["token"] = new_token
        raise TimeoutError("old response lost after replacement holder")

    rpc_calls["navigate_with_vln"] = _RecordingRpc(replacement_then_loss)
    try:
        response = _call(
            infos, rpc_calls, "navigate_with_vln", {"instruction": "old"}, req_id=540
        )
        assert response["result"].get("isError") is True, response
        assert world.entered.wait(timeout=2.0)
        new_token = new_token_holder.get("token")
        assert new_token
        assert mcp_state.holder_token(CAP_MOVEMENT) == new_token
        assert mcp_state.holds(CAP_MOVEMENT, new_token) is True

        stopped = _json_text(_call(infos, rpc_calls, "stop_vln", {}, req_id=542))
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)
    finally:
        world.release.set()
        skill.stop()


# ---------------------------------------------------------------------------
# C — backend stop side-effect lifecycle isolation
# ---------------------------------------------------------------------------


def test_c_active_stale_stop_barrier_blocks_new_admission_and_backend_effect(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    fixture, _ = _reference_fixture(tmp_path, with_map=False)
    world = ReferenceWorld(
        offline_fixture=str(fixture),
        capture_hz=0.1,
        image_width=8,
        image_height=6,
    )
    world.start()
    skill = _make_skill(
        world,
        ["move forward 25cm", "stop", "move forward 25cm", "stop"],
        stop_timeout_s=2.0,
    )
    infos, rpc_calls = _wire_mcp(skill)
    tele_calls: list[Twist] = []
    original_publish = skill.tele_cmd_vel.publish

    def recording_publish(twist: Twist) -> None:
        tele_calls.append(twist)
        original_publish(twist)

    skill.tele_cmd_vel.publish = recording_publish  # type: ignore[method-assign]

    real_execute = world.execute_action
    old_entered = threading.Event()
    release_old = threading.Event()
    new_entered = threading.Event()
    release_new = threading.Event()
    action_count = 0

    def gated_execute(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal action_count
        action_count += 1
        if action_count == 1:
            old_entered.set()
            assert release_old.wait(timeout=5.0)
        elif action_count == 2:
            new_entered.set()
            assert release_new.wait(timeout=5.0)
        return real_execute(*args, **kwargs)

    real_revoke = world.revoke_recovery
    revoke_entered = threading.Event()
    release_revoke = threading.Event()
    revoked_entries: list[str | None] = []

    def blocking_revoke(run_id_arg: str | None = None) -> dict[str, Any]:
        revoked_entries.append(run_id_arg)
        revoke_entered.set()
        assert release_revoke.wait(timeout=5.0)
        return real_revoke(run_id_arg)

    real_stop_reference = world.stop_reference
    stop_reference_calls: list[tuple[bool, str | None]] = []

    def recording_stop_reference(
        cleanup: bool = False, run_id: str | None = None
    ) -> dict[str, Any]:
        stop_reference_calls.append((cleanup, run_id))
        return real_stop_reference(cleanup=cleanup, run_id=run_id)

    world.execute_action = gated_execute  # type: ignore[method-assign]
    world.revoke_recovery = blocking_revoke  # type: ignore[method-assign]
    world.stop_reference = recording_stop_reference  # type: ignore[method-assign]
    stop_thread: threading.Thread | None = None
    try:
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "old"}, req_id=601)
        assert "Started" in _text(started), _text(started)
        assert old_entered.wait(timeout=2.0)
        old_run = json.loads(skill.get_vln_status())["run_id"]
        old_token = mcp_state.holder_token(CAP_MOVEMENT)
        assert old_token

        stop_response: dict[str, Any] = {}

        def run_stop() -> None:
            stop_response["value"] = _call(infos, rpc_calls, "stop_vln", {}, req_id=602)

        stop_thread = threading.Thread(target=run_stop, daemon=True)
        stop_thread.start()
        assert revoke_entered.wait(timeout=2.0)

        # Let the old task terminate naturally while the stop is inside revoke.
        release_old.set()
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)

        attempt = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "early"}, req_id=603)
        assert "Started" not in _text(attempt), _text(attempt)
        assert mcp_state.snapshot() == {}

        tele_before = len(tele_calls)
        stops_before = list(stop_reference_calls)
        revoke_before = list(revoked_entries)
        release_revoke.set()
        stop_thread.join(timeout=5.0)
        assert not stop_thread.is_alive()
        assert len(tele_calls) == tele_before, "stale stop published zero velocity"
        assert stop_reference_calls == stops_before, stop_reference_calls
        assert revoked_entries == revoke_before, revoked_entries
        stop = _json_text(stop_response["value"])
        assert stop["status"] != "STOPPED", stop

        # The stale stop must not have cleaned up a newer task's tool stream.
        fresh = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "new"}, req_id=604)
        assert "Started" in _text(fresh), _text(fresh)
        assert new_entered.wait(timeout=2.0)
        new_token = mcp_state.holder_token(CAP_MOVEMENT)
        assert new_token and new_token != old_token
        assert mcp_state.holds(CAP_MOVEMENT, new_token) is True
        assert revoked_entries == revoke_before
        release_new.set()
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
        assert json.loads(skill.get_vln_status())["state"] == "COMPLETED"
        assert set(revoked_entries) == {old_run}, revoked_entries
    finally:
        release_old.set()
        release_new.set()
        release_revoke.set()
        if stop_thread is not None:
            stop_thread.join(timeout=2.0)
        try:
            world.stop()
        finally:
            skill.stop()


def test_c_recovery_stale_stop_barrier_skips_backend_and_revoke_new(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    skill = _make_skill(world, ["move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    recovery_thread: threading.Thread | None = None
    stop_thread: threading.Thread | None = None
    release_action = threading.Event()
    release_revoke = threading.Event()
    try:
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "blocked"}, req_id=611)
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
        option = options["options"][0]

        real_execute = world.execute_action
        action_entered = threading.Event()

        def gated_execute(*args: Any, **kwargs: Any) -> dict[str, Any]:
            action_entered.set()
            assert release_action.wait(timeout=5.0)
            return real_execute(*args, **kwargs)

        real_revoke = world.revoke_recovery
        revoke_entered = threading.Event()
        revoked_entries: list[str | None] = []

        def blocking_revoke(run_id_arg: str | None = None) -> dict[str, Any]:
            revoked_entries.append(run_id_arg)
            revoke_entered.set()
            assert release_revoke.wait(timeout=5.0)
            return real_revoke(run_id_arg)

        real_stop_reference = world.stop_reference
        stop_reference_calls: list[tuple[bool, str | None]] = []

        def recording_stop_reference(
            cleanup: bool = False, run_id: str | None = None
        ) -> dict[str, Any]:
            stop_reference_calls.append((cleanup, run_id))
            return real_stop_reference(cleanup=cleanup, run_id=run_id)

        world.execute_action = gated_execute  # type: ignore[method-assign]
        world.revoke_recovery = blocking_revoke  # type: ignore[method-assign]
        world.stop_reference = recording_stop_reference  # type: ignore[method-assign]
        recovery_response: dict[str, Any] = {}

        def run_recovery() -> None:
            recovery_response["value"] = _call(
                infos,
                rpc_calls,
                "execute_vln_recovery_option",
                {
                    "option_id": option["option_id"],
                    "plan_id": options["plan_id"],
                    "run_id": run_id,
                },
                req_id=612,
            )

        recovery_thread = threading.Thread(target=run_recovery, daemon=True)
        recovery_thread.start()
        assert action_entered.wait(timeout=2.0)
        stop_response: dict[str, Any] = {}

        def run_stop() -> None:
            stop_response["value"] = _call(infos, rpc_calls, "stop_vln", {}, req_id=613)

        stop_thread = threading.Thread(target=run_stop, daemon=True)
        stop_thread.start()
        assert revoke_entered.wait(timeout=2.0)

        # Old recovery finishes naturally before the stop's revoke resumes.
        release_action.set()
        recovery_thread.join(timeout=5.0)
        assert not recovery_thread.is_alive()
        recovery = _json_text(recovery_response["value"])
        assert recovery["status"] == "COMPLETED", recovery
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)

        attempt = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "early"}, req_id=614)
        assert "Started" not in _text(attempt), _text(attempt)
        assert mcp_state.snapshot() == {}

        stops_before = list(stop_reference_calls)
        release_revoke.set()
        stop_thread.join(timeout=5.0)
        assert not stop_thread.is_alive()
        assert stop_reference_calls == stops_before, stop_reference_calls
        assert set(revoked_entries) == {run_id}, revoked_entries
        stop = _json_text(stop_response["value"])
        assert stop["status"] != "STOPPED", stop

        fresh = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "new"}, req_id=615)
        assert "Started" in _text(fresh), _text(fresh)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
        new_status = json.loads(skill.get_vln_status())
        assert new_status["state"] == "COMPLETED", new_status
        assert new_status["run_id"] != run_id
        assert set(revoked_entries) == {run_id}, revoked_entries
    finally:
        release_action.set()
        release_revoke.set()
        if recovery_thread is not None:
            recovery_thread.join(timeout=2.0)
        if stop_thread is not None:
            stop_thread.join(timeout=2.0)
        try:
            world.stop()
        finally:
            skill.stop()


def test_c_planner_stale_stop_does_not_cancel_new_goal(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import dimos.navigation.experimental.active_vln.skill as active_mod

    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))

    class _Nav:
        def __init__(self) -> None:
            self.calls = 0

        def cancel_goal(self) -> bool:
            self.calls += 1
            return True

    class _RevokeBlocker:
        def __init__(self) -> None:
            self.revoked: list[str | None] = []
            self.entered = threading.Event()
            self.release = threading.Event()

        def revoke_recovery(self, run_id: str | None = None) -> dict[str, Any]:
            self.revoked.append(run_id)
            self.entered.set()
            assert self.release.wait(timeout=5.0)
            return {"revoked": [run_id] if run_id else [], "physical_success": False}

    blocker = _RevokeBlocker()
    nav = _Nav()
    drive_entered = threading.Event()
    release_drive = threading.Event()
    drive_calls = 0

    def fake_drive(*args: Any, **kwargs: Any) -> bool:
        nonlocal drive_calls
        drive_calls += 1
        if drive_calls == 1:
            drive_entered.set()
            assert release_drive.wait(timeout=5.0)
        return True

    monkeypatch.setattr(active_mod, "_pd_drive", fake_drive)
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="planner_pd",
        max_turns=5,
        observation_settle_s=0.0,
        stop_timeout_s=2.0,
    )
    skill.reference_world = blocker  # type: ignore[assignment]
    skill._navigation = nav  # type: ignore[assignment]
    skill._mcp_server = _RegistryCapabilityServer(app.state.cap_registry)  # type: ignore[assignment]
    skill._on_color_image(_image())
    skill._latest_odom = _pose()
    iterator = iter(["move forward 25cm", "stop", "stop", "stop"])
    skill._chat = lambda client, messages: next(iterator)  # type: ignore[method-assign]
    infos, rpc_calls = _wire_mcp(skill)
    tele_calls: list[Twist] = []
    original_publish = skill.tele_cmd_vel.publish

    def recording_publish(twist: Twist) -> None:
        tele_calls.append(twist)
        original_publish(twist)

    skill.tele_cmd_vel.publish = recording_publish  # type: ignore[method-assign]
    stop_thread: threading.Thread | None = None
    try:
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "old"}, req_id=621)
        assert "Started" in _text(started), _text(started)
        assert drive_entered.wait(timeout=2.0)
        old_run = json.loads(skill.get_vln_status())["run_id"]
        stop_response: dict[str, Any] = {}

        def run_stop() -> None:
            stop_response["value"] = _call(infos, rpc_calls, "stop_vln", {}, req_id=622)

        stop_thread = threading.Thread(target=run_stop, daemon=True)
        stop_thread.start()
        assert blocker.entered.wait(timeout=2.0)

        release_drive.set()
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)

        attempt = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "early"}, req_id=623)
        assert "Started" not in _text(attempt), _text(attempt)
        assert mcp_state.snapshot() == {}

        cancel_before = nav.calls
        tele_before = len(tele_calls)
        blocker.release.set()
        stop_thread.join(timeout=5.0)
        assert not stop_thread.is_alive()
        assert nav.calls == cancel_before, "stale stop invoked planner cancel_goal"
        assert len(tele_calls) == tele_before, "stale stop published zero velocity"
        assert set(blocker.revoked) == {old_run}, blocker.revoked
        stop = _json_text(stop_response["value"])
        assert stop["status"] != "STOPPED", stop

        fresh = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "new"}, req_id=624)
        assert "Started" in _text(fresh), _text(fresh)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
        assert json.loads(skill.get_vln_status())["state"] == "COMPLETED"
        assert nav.calls == cancel_before + 1, nav.calls
    finally:
        release_drive.set()
        blocker.release.set()
        if stop_thread is not None:
            stop_thread.join(timeout=2.0)
        skill.stop()


def test_c_exact_target_stop_rejects_unscoped_typeerror_fallback(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))

    class _LegacyStopWorld(_BlockingWorld):
        def stop_reference(self, cleanup: bool = False) -> dict[str, Any]:  # type: ignore[override]
            self.stops += 1
            self.stop_cleanup_args.append(cleanup)
            self.release.set()
            return {
                "stop_requested": True,
                "stop_ack": {"status": "reference_stop_recorded"},
                "physical_success": False,
            }

    world = _LegacyStopWorld()
    world.wait_timeout = 0.2  # type: ignore[attr-defined]
    world.arm(block=True)
    skill = _make_skill(world, ["move forward 25cm", "stop"], stop_timeout_s=0.05)
    infos, rpc_calls = _wire_mcp(skill)
    try:
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "old"}, req_id=631)
        assert "Started" in _text(started), _text(started)
        assert world.entered.wait(timeout=2.0)
        stopped = _json_text(_call(infos, rpc_calls, "stop_vln", {}, req_id=632))
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["backend_stop_requested"] is False
        assert stopped["backend_stop_error"] == "reference_stop_run_id_unsupported"
        assert False not in world.stop_cleanup_args, (
            "explicit exact-target stop fell back to unscoped stop: "
            f"{world.stop_cleanup_args}"
        )
    finally:
        world.release.set()
        try:
            _wait_idle(skill)
        finally:
            skill.stop()
