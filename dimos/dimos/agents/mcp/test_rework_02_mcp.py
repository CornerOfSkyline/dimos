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

"""M3-05-REWORK-02 RR1/RR2 actual MCP integration tests."""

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
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.navigation.experimental.native_vln.reference_world import ReferenceWorld
from dimos.navigation.experimental.native_vln.skill import NativeVlnSkill


def _image(ts: float | None = None) -> Image:
    image = Image(data=np.zeros((8, 8, 3), dtype=np.uint8), format=ImageFormat.RGB)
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


class _LifecycleWorld:
    """Reference-world shaped fixture supporting RR1/RR2 lifecycle races."""

    def __init__(self) -> None:
        self.pose = {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}
        self.calls: list[tuple[Any, ...]] = []
        self.stops = 0
        self.stop_cleanup_args: list[bool] = []
        self.stop_run_ids: list[str | None] = []
        self.revoked: list[str | None] = []
        self.revoked_event = threading.Event()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block = True
        self._capture_index = 0
        self.color_image = _FakeStream()

    def arm(self, *, block: bool = True) -> None:
        self.block = block
        self.entered.clear()
        self.release.clear()

    def _capture(
        self, run_id: str, turn_id: int, action_index: int
    ) -> dict[str, Any]:
        self._capture_index += 1
        ts = time.time()
        capture = {
            "capture_id": f"mcp02-cap-{self._capture_index}",
            "captured_at": ts,
            "pose": dict(self.pose),
            "run_id": run_id,
            "turn_id": turn_id,
            "action_index": action_index,
        }
        image = _image(ts)
        self.color_image.publish(image)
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
            self.release.wait(timeout=5.0)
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
            "measured_rest": False,
            "measured_rest_status": "NOT_APPLICABLE",
            "physical_success": False,
        }

    def revoke_recovery(self, run_id: str | None = None) -> dict[str, Any]:
        self.revoked.append(run_id)
        self.revoked_event.set()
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
    app.state.cap_acquire_timeout = 0.5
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
    image: bool = True,
    odom: bool = True,
) -> NativeVlnSkill:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=5,
        observation_settle_s=0.0,
        stop_timeout_s=2.0,
        observation_timeout_s=0.5,
    )
    skill.reference_world = world  # type: ignore[assignment]
    skill._mcp_server = _RegistryCapabilityServer(app.state.cap_registry)  # type: ignore[assignment]
    if image:
        skill._on_color_image(_image())
    if odom:
        skill._latest_odom = _pose()
    if image:
        world.color_image.subscribe(skill._on_color_image)
    iterator = iter(answers)
    skill._chat = lambda client, messages: next(iterator)  # type: ignore[method-assign]
    return skill


def _wire_mcp(skill: NativeVlnSkill) -> tuple[list[Any], dict[str, _RecordingRpc]]:
    infos = skill.get_skills()
    app.state.skills_by_name = {info.func_name: info for info in infos}
    rpc_calls = {
        info.func_name: _RecordingRpc(getattr(skill, info.func_name))
        for info in infos
    }
    app.state.rpc_calls = rpc_calls
    return infos, rpc_calls


def _call(
    infos: list[Any],
    rpc_calls: dict[str, _RecordingRpc],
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


def _assert_duplicate_flow(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    stop_name: str,
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _LifecycleWorld()
    skill = _make_skill(
        world,
        ["move forward 25cm", "move forward 25cm", "move forward 25cm"],
    )
    infos, rpc_calls = _wire_mcp(skill)
    try:
        first = _call(infos, rpc_calls, tool_name, {"instruction": "first"})
        assert "Started" in _text(first), _text(first)
        assert world.entered.wait(timeout=2.0)
        assert len(rpc_calls[tool_name].calls) == 1
        first_token = rpc_calls[tool_name].calls[0][1]["_mcp_context"]["acquire_token"]
        assert mcp_state.holder_token(CAP_MOVEMENT) == first_token

        duplicate = _call(infos, rpc_calls, tool_name, {"instruction": "duplicate"})
        duplicate_text = _text(duplicate)
        assert "Started" not in duplicate_text, duplicate_text
        # Rejected duplicate must not invoke the skill or install another token.
        assert len(rpc_calls[tool_name].calls) == 1, rpc_calls[tool_name].calls
        assert mcp_state.holder_token(CAP_MOVEMENT) == first_token
        assert mcp_state.holds(CAP_MOVEMENT, first_token) is True

        stopped_resp = _call(infos, rpc_calls, stop_name, {})
        stopped = _json_text(stopped_resp)
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True, stopped
        assert stopped["motion_authority_release_status"] == "confirmed", stopped
        assert stopped["physical_rest"] == "NOT_APPLICABLE"
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)
        first_status = json.loads(skill.get_vln_status())
        assert first_status["state"] == "CANCELLED", first_status

        world.arm(block=True)
        second = _call(infos, rpc_calls, tool_name, {"instruction": "second"})
        assert "Started" in _text(second), _text(second)
        assert world.entered.wait(timeout=2.0)
        assert len(rpc_calls[tool_name].calls) == 2
        second_token = rpc_calls[tool_name].calls[1][1]["_mcp_context"]["acquire_token"]
        assert second_token != first_token
        assert mcp_state.holder_token(CAP_MOVEMENT) == second_token
        stopped2 = _json_text(_call(infos, rpc_calls, stop_name, {}))
        assert stopped2["status"] == "STOPPED", stopped2
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)
    finally:
        world.release.set()
        skill.stop()


def test_rr1_duplicate_navigate_keeps_original_token_and_recovers(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _assert_duplicate_flow(
        mcp_state, monkeypatch, "navigate_with_vln", "stop_vln"
    )


def test_rr1_active_vln_alias_duplicate_token_and_stop(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _assert_duplicate_flow(mcp_state, monkeypatch, "active_vln", "stop_active_vln")


@pytest.mark.parametrize("missing", ["image", "odom"])
def test_rr1_missing_pre_start_sensor_releases_token_without_run(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
    missing: str,
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _LifecycleWorld()
    skill = _make_skill(
        world,
        ["move forward 25cm", "move forward 25cm"],
        image=missing != "image",
        odom=missing != "odom",
    )
    infos, rpc_calls = _wire_mcp(skill)
    try:
        failed = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "first"})
        assert "Started" not in _text(failed), _text(failed)
        assert mcp_state.snapshot() == {}
        assert skill._runtime.snapshot() is None

        if missing == "image":
            skill._on_color_image(_image())
        else:
            skill._latest_odom = _pose()
        world.arm(block=True)
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "second"})
        assert "Started" in _text(started), _text(started)
        assert world.entered.wait(timeout=2.0)
        assert mcp_state.holder_token(CAP_MOVEMENT) is not None
        stopped = _json_text(_call(infos, rpc_calls, "stop_vln", {}))
        assert stopped["status"] == "STOPPED", stopped
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)
    finally:
        world.release.set()
        skill.stop()


def test_rr1_initialization_exception_rolls_back_handle_and_token(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _LifecycleWorld()
    skill = _make_skill(world, ["move forward 25cm", "move forward 25cm"])
    infos, rpc_calls = _wire_mcp(skill)
    original_start_tool = skill.start_tool

    def boom(name: str) -> None:
        raise RuntimeError("init boom")

    skill.start_tool = boom  # type: ignore[method-assign]
    try:
        failed = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "first"})
        assert failed["result"].get("isError") is True, failed
        assert mcp_state.snapshot() == {}
        assert skill._runtime.current_run_id() is None
        assert skill._running.is_set() is False

        skill.start_tool = original_start_tool  # type: ignore[method-assign]
        world.arm(block=True)
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "second"})
        assert "Started" in _text(started), _text(started)
        assert world.entered.wait(timeout=2.0)
        stopped = _json_text(_call(infos, rpc_calls, "stop_vln", {}))
        assert stopped["status"] == "STOPPED", stopped
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)
    finally:
        world.release.set()
        skill.stop()


def test_rr1_concurrent_duplicate_start_preserves_winner_token(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _LifecycleWorld()
    skill = _make_skill(world, ["move forward 25cm", "move forward 25cm"])
    infos, rpc_calls = _wire_mcp(skill)

    first_in_rpc = threading.Event()
    second_rpc = threading.Event()
    first_started = threading.Event()
    release_first = threading.Event()
    second_done = threading.Event()
    lock = threading.Lock()
    tokens: dict[int, str] = {}
    call_count = 0

    def gated_navigate(
        instruction: str, _mcp_context: dict[str, Any] | None = None
    ) -> str:
        nonlocal call_count
        with lock:
            call_count += 1
            index = call_count
            tokens[index] = str((_mcp_context or {}).get("acquire_token"))
        if index == 1:
            first_in_rpc.set()
            assert release_first.wait(timeout=5.0)
            try:
                return skill.navigate_with_vln(
                    instruction, _mcp_context=_mcp_context
                )
            finally:
                first_started.set()
        second_rpc.set()
        assert first_started.wait(timeout=5.0)
        return skill.navigate_with_vln(instruction, _mcp_context=_mcp_context)

    rpc_calls["navigate_with_vln"] = _RecordingRpc(gated_navigate)
    responses: dict[str, dict[str, Any]] = {}

    def call_one(label: str) -> None:
        responses[label] = _call(
            infos, rpc_calls, "navigate_with_vln", {"instruction": label}, req_id=hash(label) & 0xFFFF
        )
        if label == "second":
            second_done.set()

    t1 = threading.Thread(target=call_one, args=("first",), daemon=True)
    t2 = threading.Thread(target=call_one, args=("second",), daemon=True)
    try:
        t1.start()
        assert first_in_rpc.wait(timeout=2.0)
        t2.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not (
            second_rpc.is_set() or second_done.is_set()
        ):
            time.sleep(0.01)
        release_first.set()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        assert not t1.is_alive() and not t2.is_alive()
        texts = {label: _text(resp) for label, resp in responses.items()}
        started_labels = [label for label, text in texts.items() if "Started" in text]
        assert len(started_labels) == 1, texts
        assert world.entered.wait(timeout=2.0)
        assert call_count == 1, f"duplicate reached skill: {call_count}"
        assert len(rpc_calls["navigate_with_vln"].calls) == 1
        assert mcp_state.holder_token(CAP_MOVEMENT) == tokens[1]
        stopped = _json_text(_call(infos, rpc_calls, "stop_vln", {}))
        assert stopped["status"] == "STOPPED", stopped
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)
    finally:
        release_first.set()
        world.release.set()
        skill.stop()


# ---------------------------------------------------------------------------
# RR2 — actual MCP recovery stop path and lifecycle binding
# ---------------------------------------------------------------------------


def _reference_fixture(tmp_path: Path) -> tuple[Path, Path]:
    image = tmp_path / "frame.png"
    PILImage.fromarray(np.zeros((8, 8, 3), dtype=np.uint8)).save(image)
    fixture = tmp_path / "fixture.json"
    fixture.write_text(json.dumps({
        "initial_pose": {"x": 1.0, "y": 2.0, "yaw_rad": 0.0},
        "captures": [str(image)],
    }))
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


def _prepare_blocked_recovery(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, ...]:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    fixture, map_path = _reference_fixture(tmp_path)
    world = ReferenceWorld(
        offline_fixture=str(fixture),
        map_npz=str(map_path),
        capture_hz=0.1,
        image_width=8,
        image_height=8,
    )
    world.start()
    skill = _make_skill(world, ["move forward 25cm"])
    infos, rpc_calls = _wire_mcp(skill)
    started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "blocked"})
    assert "Started" in _text(started), _text(started)
    _wait_idle(skill)
    status = json.loads(skill.get_vln_status())
    assert status["state"] == "FAILED", status
    assert status["termination_reason"] == "BLOCKED", status
    run_id = status["run_id"]
    _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
    options_resp = _call(infos, rpc_calls, "get_vln_recovery_options", {"run_id": run_id})
    options = _json_text(options_resp)
    assert options.get("supported") is True, options
    option = next(
        (item for item in options["options"] if len(item["actions"]) >= 2),
        None,
    )
    assert option is not None, options
    return world, skill, infos, rpc_calls, run_id, options, option


def _valid_stop_ack() -> dict[str, Any]:
    return {
        "stop_requested": True,
        "stop_ack": {"status": "reference_stop_recorded"},
        "measured_rest": False,
        "measured_rest_status": "NOT_APPLICABLE",
        "physical_success": False,
    }


def test_rr2_mcp_stop_during_recovery_revokes_without_early_release(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, skill, infos, rpc_calls, run_id, options, option = _prepare_blocked_recovery(
        tmp_path, mcp_state, monkeypatch
    )
    real_execute_action = world.execute_action
    action_calls = 0
    first_entered = threading.Event()
    release_first = threading.Event()

    def blocking_execute_action(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal action_calls
        action_calls += 1
        if action_calls == 1:
            first_entered.set()
            assert release_first.wait(timeout=5.0)
        return real_execute_action(*args, **kwargs)

    real_revoke = world.revoke_recovery
    revoked_calls: list[str | None] = []
    revoked_event = threading.Event()

    def tracking_revoke(run_id_arg: str | None = None) -> dict[str, Any]:
        revoked_calls.append(run_id_arg)
        revoked_event.set()
        return real_revoke(run_id_arg)

    world.execute_action = blocking_execute_action  # type: ignore[method-assign]
    world.revoke_recovery = tracking_revoke  # type: ignore[method-assign]
    world.stop_reference = lambda cleanup=False, run_id=None: {  # type: ignore[method-assign]
        **_valid_stop_ack(),
    }
    recovery_response: dict[str, Any] = {}
    stop_response: dict[str, Any] = {}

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
            req_id=401,
        )

    def run_stop() -> None:
        stop_response["value"] = _call(
            infos, rpc_calls, "stop_vln", {}, req_id=402
        )

    recovery_thread = threading.Thread(target=run_recovery, daemon=True)
    recovery_thread.start()
    try:
        assert first_entered.wait(timeout=2.0)
        recovery_token = rpc_calls["execute_vln_recovery_option"].calls[0][1][
            "_mcp_context"
        ]["acquire_token"]
        assert mcp_state.holds(CAP_MOVEMENT, recovery_token) is True

        stop_thread = threading.Thread(target=run_stop, daemon=True)
        stop_thread.start()
        revoked_before_release = revoked_event.wait(timeout=2.0)
        # The in-flight primitive is still executing: permission must remain held.
        assert mcp_state.holds(CAP_MOVEMENT, recovery_token) is True
        assert action_calls == 1
        release_first.set()
        recovery_thread.join(timeout=5.0)
        stop_thread.join(timeout=5.0)
        assert not recovery_thread.is_alive() and not stop_thread.is_alive()

        assert revoked_before_release, f"revocation waited for completion: {revoked_calls}"
        assert action_calls == 1, f"second primitive ran: {action_calls}"
        assert run_id in revoked_calls, revoked_calls
        recovery = _json_text(recovery_response["value"])
        assert recovery["status"] == "RECOVERY_REVOKED", recovery
        assert len(recovery["executed_actions"]) == 1, recovery
        assert recovery["executed_actions"][0]["status"] == "COMPLETED"
        stop = _json_text(stop_response["value"])
        assert stop["status"] == "STOPPED", stop
        assert stop["motion_authority_released"] is True, stop
        assert stop["motion_authority_release_status"] == "confirmed", stop
        assert stop["physical_rest"] == "NOT_APPLICABLE"
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
    finally:
        release_first.set()
        try:
            world.stop()
        finally:
            skill.stop()


def test_rr2_mcp_stop_before_recovery_consumption_prevents_any_action(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world, skill, infos, rpc_calls, run_id, options, option = _prepare_blocked_recovery(
        tmp_path, mcp_state, monkeypatch
    )
    entered = threading.Event()
    release = threading.Event()
    real_execute_option = world.execute_recovery_option
    action_calls = 0
    real_execute_action = world.execute_action

    def counting_execute_action(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal action_calls
        action_calls += 1
        return real_execute_action(*args, **kwargs)

    def gated_execute_option(*args: Any, **kwargs: Any) -> dict[str, Any]:
        entered.set()
        assert release.wait(timeout=5.0)
        return real_execute_option(*args, **kwargs)

    real_revoke = world.revoke_recovery
    revoked_event = threading.Event()

    def tracking_revoke(run_id_arg: str | None = None) -> dict[str, Any]:
        revoked_event.set()
        return real_revoke(run_id_arg)

    world.execute_action = counting_execute_action  # type: ignore[method-assign]
    world.execute_recovery_option = gated_execute_option  # type: ignore[method-assign]
    world.revoke_recovery = tracking_revoke  # type: ignore[method-assign]
    world.stop_reference = lambda cleanup=False, run_id=None: {  # type: ignore[method-assign]
        **_valid_stop_ack(),
    }
    recovery_response: dict[str, Any] = {}
    stop_response: dict[str, Any] = {}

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
            req_id=411,
        )

    def run_stop() -> None:
        stop_response["value"] = _call(
            infos, rpc_calls, "stop_vln", {}, req_id=412
        )

    recovery_thread = threading.Thread(target=run_recovery, daemon=True)
    recovery_thread.start()
    try:
        assert entered.wait(timeout=2.0)
        stop_thread = threading.Thread(target=run_stop, daemon=True)
        stop_thread.start()
        revoked_before_release = revoked_event.wait(timeout=2.0)
        release.set()
        recovery_thread.join(timeout=5.0)
        stop_thread.join(timeout=5.0)
        assert not recovery_thread.is_alive() and not stop_thread.is_alive()
        assert revoked_before_release
        recovery = _json_text(recovery_response["value"])
        assert recovery["status"] == "RECOVERY_REVOKED", recovery
        assert action_calls == 0, action_calls
        stop = _json_text(stop_response["value"])
        assert stop["status"] == "STOPPED", stop
        assert stop["motion_authority_released"] is True, stop
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
    finally:
        release.set()
        try:
            world.stop()
        finally:
            skill.stop()


def test_rr2_terminal_commit_with_pending_teardown_blocks_new_start(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _LifecycleWorld()
    skill = _make_skill(world, ["stop", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    terminal_committed = threading.Event()
    cleanup_gate = threading.Event()
    run_calls = 0
    lock = threading.Lock()
    original_run = skill._run

    def gated_run(instruction: str, handle: Any) -> str:
        nonlocal run_calls
        with lock:
            run_calls += 1
            index = run_calls
        handle.finish("COMPLETED", "POLICY_STOP")
        if index == 1:
            terminal_committed.set()
            assert cleanup_gate.wait(timeout=5.0)
        return "done"

    skill._run = gated_run  # type: ignore[method-assign]
    try:
        first = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "one"})
        assert "Started" in _text(first), _text(first)
        assert terminal_committed.wait(timeout=2.0)
        assert json.loads(skill.get_vln_status())["state"] == "COMPLETED"
        holder = mcp_state.holder_token(CAP_MOVEMENT)
        assert holder
        assert mcp_state.holds(CAP_MOVEMENT, holder) is True

        blocked = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "two"})
        assert "Started" not in _text(blocked), _text(blocked)
        assert len(rpc_calls["navigate_with_vln"].calls) == 1
        assert mcp_state.holder_token(CAP_MOVEMENT) == holder
        direct = skill.navigate_with_vln("three")
        assert "Started" not in direct, direct
        assert skill._running.is_set() is True

        cleanup_gate.set()
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
        skill._run = original_run  # type: ignore[method-assign]
        world.arm(block=False)
        # The fake _run no longer finishes the handle, so restore a normal
        # completion path by letting the second task answer stop via _chat.
        second = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "four"})
        assert "Started" in _text(second), _text(second)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
    finally:
        cleanup_gate.set()
        world.release.set()
        skill.stop()


def test_rr2_delayed_tool_stopped_frame_cannot_release_or_corrupt_new_task(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    frames: list[dict[str, Any]] = []
    deferred = {"on": True}

    class _DeferredTransport:
        def __init__(self, topic: str) -> None:
            self.topic = topic

        def start(self) -> None:
            pass

        def publish(self, frame: dict[str, Any]) -> None:
            frames.append(frame)
            if not deferred["on"]:
                _fan_out_to_sse_queues(frame)

        def stop(self) -> None:
            pass

    monkeypatch.setattr(
        tool_stream, "make_transport", lambda topic: _DeferredTransport(topic)
    )
    world = _LifecycleWorld()
    world.block = False
    skill = _make_skill(world, ["stop", "move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    try:
        first = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "old"})
        assert "Started" in _text(first), _text(first)
        _wait_idle(skill)
        assert json.loads(skill.get_vln_status())["state"] == "COMPLETED"
        old_token = rpc_calls["navigate_with_vln"].calls[0][1]["_mcp_context"][
            "acquire_token"
        ]
        _wait_until(
            lambda: any(
                frame.get("method") == tool_stream.TOOL_STREAM_STOPPED_METHOD
                for frame in frames
            ),
            timeout=2.0,
        )
        # The stop frame is delayed: capability authoritatively still belongs to
        # the old token, so a new MCP start must not take over or begin.
        assert mcp_state.holds(CAP_MOVEMENT, old_token) is True
        blocked = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "new"})
        assert "Started" not in _text(blocked), _text(blocked)
        assert mcp_state.holds(CAP_MOVEMENT, old_token) is True
        assert len(rpc_calls["navigate_with_vln"].calls) == 1

        # Deliver the delayed old stop frame; only the exact old hold releases.
        old_stop_frames = [
            frame for frame in frames
            if frame.get("method") == tool_stream.TOOL_STREAM_STOPPED_METHOD
        ]
        for frame in old_stop_frames:
            _fan_out_to_sse_queues(frame)
        assert mcp_state.snapshot() == {}
        deferred["on"] = False
        world.arm(block=True)
        second = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "new2"})
        assert "Started" in _text(second), _text(second)
        assert world.entered.wait(timeout=2.0)
        assert len(rpc_calls["navigate_with_vln"].calls) == 2
        new_token = rpc_calls["navigate_with_vln"].calls[1][1]["_mcp_context"][
            "acquire_token"
        ]
        assert new_token != old_token
        assert mcp_state.holder_token(CAP_MOVEMENT) == new_token
        # A late duplicate of the old stop frame must not release the new token.
        for frame in old_stop_frames:
            _fan_out_to_sse_queues(frame)
        assert mcp_state.holder_token(CAP_MOVEMENT) == new_token
        stopped = _json_text(_call(infos, rpc_calls, "stop_vln", {}))
        assert stopped["status"] == "STOPPED", stopped
        assert mcp_state.snapshot() == {}
        _wait_idle(skill)
    finally:
        world.release.set()
        skill.stop()


def test_rr2_completed_old_task_allows_normal_next_mcp_task(
    mcp_state: CapabilityRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tool_stream, "make_transport", lambda topic: _SyncTransport(topic))
    world = _LifecycleWorld()
    world.block = False
    skill = _make_skill(world, ["stop", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    try:
        first = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "one"})
        assert "Started" in _text(first), _text(first)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
        first_status = json.loads(skill.get_vln_status())
        assert first_status["state"] == "COMPLETED", first_status

        second = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "two"})
        assert "Started" in _text(second), _text(second)
        _wait_idle(skill)
        _wait_until(lambda: mcp_state.snapshot() == {}, timeout=2.0)
        second_status = json.loads(skill.get_vln_status())
        assert second_status["state"] == "COMPLETED", second_status
        assert second_status["run_id"] != first_status["run_id"]
    finally:
        world.release.set()
        skill.stop()


def test_rr2_recovery_planning_requires_actual_capability_release(
    tmp_path: Path,
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frames: list[dict[str, Any]] = []
    deferred = {"on": True}

    class _DeferredTransport:
        def __init__(self, topic: str) -> None:
            self.topic = topic

        def start(self) -> None:
            pass

        def publish(self, frame: dict[str, Any]) -> None:
            frames.append(frame)
            if not deferred["on"]:
                _fan_out_to_sse_queues(frame)

        def stop(self) -> None:
            pass

    monkeypatch.setattr(
        tool_stream, "make_transport", lambda topic: _DeferredTransport(topic)
    )
    fixture, map_path = _reference_fixture(tmp_path)
    world = ReferenceWorld(
        offline_fixture=str(fixture),
        map_npz=str(map_path),
        capture_hz=0.1,
        image_width=8,
        image_height=8,
    )
    world.start()
    skill = _make_skill(world, ["move forward 25cm"])
    infos, rpc_calls = _wire_mcp(skill)
    try:
        started = _call(infos, rpc_calls, "navigate_with_vln", {"instruction": "blocked"})
        assert "Started" in _text(started), _text(started)
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["termination_reason"] == "BLOCKED", status
        run_id = status["run_id"]
        token = rpc_calls["navigate_with_vln"].calls[0][1]["_mcp_context"][
            "acquire_token"
        ]
        _wait_until(
            lambda: any(
                frame.get("method") == tool_stream.TOOL_STREAM_STOPPED_METHOD
                for frame in frames
            ),
            timeout=2.0,
        )
        assert skill._running.is_set() is False
        assert mcp_state.holds(CAP_MOVEMENT, token) is True
        rejected = _json_text(_call(
            infos, rpc_calls, "get_vln_recovery_options", {"run_id": run_id}
        ))
        assert rejected.get("error") == "recovery_not_ready", rejected
        assert rejected.get("capability_release_status") == "capability_still_held"
        assert rejected.get("supported") is not True

        old_stop_frames = [
            frame for frame in frames
            if frame.get("method") == tool_stream.TOOL_STREAM_STOPPED_METHOD
        ]
        for frame in old_stop_frames:
            _fan_out_to_sse_queues(frame)
        assert mcp_state.snapshot() == {}
        deferred["on"] = False
        ready = _json_text(_call(
            infos, rpc_calls, "get_vln_recovery_options", {"run_id": run_id}
        ))
        assert ready.get("supported") is True, ready
    finally:
        try:
            world.stop()
        finally:
            skill.stop()
