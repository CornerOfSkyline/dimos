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

"""Actual MCP tools/call + CapabilityRegistry integration tests for M3-05 rework."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

import numpy as np
import pytest

from dimos.agents.capabilities import CapabilityRegistry
from dimos.agents.mcp import tool_stream
from dimos.agents.mcp.mcp_server import (
    _fan_out_to_sse_queues,
    app,
    handle_request,
)
from dimos.core.module import SkillInfo
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.navigation.experimental.native_vln.skill import NativeVlnSkill


class _FakeTransport:
    frames: list[dict[str, Any]] = []

    def __init__(self, topic: str) -> None:
        self.topic = topic

    def start(self) -> None:
        pass

    def publish(self, frame: dict[str, Any]) -> None:
        _FakeTransport.frames.append(frame)
        _fan_out_to_sse_queues(frame)

    def stop(self) -> None:
        pass


class _FakeStream:
    def __init__(self) -> None:
        self._subs: list[Any] = []

    def subscribe(self, callback: Any) -> Any:
        self._subs.append(callback)
        return lambda: self._subs.remove(callback) if callback in self._subs else None

    def publish(self, image: Image) -> None:
        for callback in list(self._subs):
            callback(image)


class _MCPWorld:
    def __init__(self) -> None:
        self.pose = {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}
        self.entered = threading.Event()
        self.release = threading.Event()
        self.stops = 0
        self.stop_cleanup_args: list[bool] = []
        self._cap = 0
        self.color_image = _FakeStream()

    def _capture(
        self, run_id: str = "", turn_id: int = 0, action_index: int = 0
    ) -> dict[str, Any]:
        self._cap += 1
        ts = time.time()
        capture = {
            "capture_id": f"mcp-cap-{self._cap}",
            "captured_at": ts,
            "pose": dict(self.pose),
            "run_id": run_id,
            "turn_id": turn_id,
            "action_index": action_index,
        }
        image = Image(data=np.zeros((8, 8, 3), dtype=np.uint8), format=ImageFormat.RGB)
        image.ts = ts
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
        self.entered.set()
        self.release.wait(timeout=5.0)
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
        self.release.set()
        return {
            "stop_requested": True,
            "stop_ack": {"status": "reference_stop_recorded"},
            "measured_rest": False,
            "measured_rest_status": "NOT_APPLICABLE",
            "physical_success": False,
        }

    def revoke_recovery(self, run_id: str | None = None) -> dict[str, Any]:
        return {"revoked": [run_id] if run_id else [], "physical_success": False}


class _RegistryCapabilityServer:
    def __init__(self, registry: CapabilityRegistry) -> None:
        self.registry = registry

    def capability_held_by_token(self, capability: str, token: str) -> bool:
        return self.registry.holds(capability, token)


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
    _FakeTransport.frames = []
    try:
        yield app.state.cap_registry
    finally:
        snapshot.restore()


def _skills(names: list[tuple[str, str]]) -> list[SkillInfo]:
    return [
        SkillInfo(
            class_name="TestSkills",
            func_name=name,
            args_schema=json.dumps({"type": "object", "properties": {}}),
            uses=("movement",),
            lifecycle=lifecycle,
        )
        for name, lifecycle in names
    ]


def test_r5_mcp_stop_preemption_executes_stop_once_and_preserves_result(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tool_stream, "make_transport", lambda topic: _FakeTransport(topic)
    )
    world = _MCPWorld()
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=5,
        observation_settle_s=0.0,
    )
    skill.reference_world = world  # type: ignore[assignment]
    skill._mcp_server = _RegistryCapabilityServer(mcp_state)  # type: ignore[assignment]
    skill._latest_image = Image(
        data=np.zeros((8, 8, 3), dtype=np.uint8), format=ImageFormat.RGB
    )
    skill._latest_image.ts = time.time() - 1.0
    skill._latest_odom = PoseStamped(
        position=Vector3(0.0, 0.0, 0.0),
        orientation=Quaternion.from_euler(Vector3(0.0, 0.0, 0.0)),
        frame_id="odom",
    )
    world.color_image.subscribe(skill._on_color_image)
    skill._chat = lambda client, messages: "move forward 25cm"  # type: ignore[method-assign]

    skills = _skills([
        ("navigate_with_vln", "background"),
        ("stop_vln", "instant"),
    ])
    app.state.skills_by_name = {s.func_name: s for s in skills}
    navigate_rpc = _RecordingRpc(skill.navigate_with_vln)
    stop_rpc = _RecordingRpc(skill.stop_vln)
    rpc_calls = {"navigate_with_vln": navigate_rpc, "stop_vln": stop_rpc}
    app.state.rpc_calls = rpc_calls
    try:
        started = asyncio.run(handle_request(
            {
                "method": "tools/call",
                "id": 1,
                "params": {
                    "name": "navigate_with_vln",
                    "arguments": {"instruction": "walk"},
                    "_meta": {"progressToken": "pt-nav"},
                },
            },
            skills,
            rpc_calls,
        ))
        assert started is not None
        assert world.entered.wait(timeout=2.0)
        assert mcp_state.snapshot() == {"movement": "navigate_with_vln"}
        holder_token = navigate_rpc.calls[0][1]["_mcp_context"]["acquire_token"]
        assert holder_token

        stopped_response = asyncio.run(handle_request(
            {
                "method": "tools/call",
                "id": 2,
                "params": {
                    "name": "stop_vln",
                    "arguments": {},
                    "_meta": {"progressToken": "pt-stop"},
                },
            },
            skills,
            rpc_calls,
        ))
        assert stopped_response is not None
        # Exactly one logical stop invocation across preemption + delivery.
        assert len(stop_rpc.calls) == 1, stop_rpc.calls
        assert stop_rpc.calls[0][1]["_mcp_context"]["target_acquire_token"] == holder_token
        raw_text = stopped_response["result"]["content"][0]["text"]
        stopped = json.loads(raw_text)
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["backend_stop_requested"] is True
        assert stopped["backend_stop_ack"] is True
        assert stopped["background_loop_exited"] is True
        assert stopped["motion_authority_released"] is True
        assert stopped["motion_authority_release_status"] == "confirmed"
        assert stopped["physical_rest"] == "NOT_APPLICABLE"
        assert mcp_state.snapshot() == {}
        assert world.stops >= 1
        assert world.stop_cleanup_args[0] is False
        # No extra stop is issued by the second (normal) dispatch path.
        assert len(stop_rpc.calls) == 1
    finally:
        world.release.set()
        skill.stop()


def test_r5_different_holder_and_requested_stop_tool_each_run_once(
    mcp_state: CapabilityRegistry,
) -> None:
    registry = mcp_state
    assert registry.acquire(
        ["movement"], tool_name="follow_person", token="holder-fp"
    ) is None
    skills = _skills([
        ("follow_person", "background"),
        ("stop_following", "instant"),
        ("stop_navigation", "instant"),
    ])
    app.state.skills_by_name = {s.func_name: s for s in skills}

    stop_following_calls: list[Any] = []
    stop_navigation_calls: list[Any] = []

    def stop_following(*args: Any, **kwargs: Any) -> str:
        stop_following_calls.append((args, kwargs))
        registry.release_by_token("holder-fp")
        return "FOLLOW_STOPPED"

    def stop_navigation(*args: Any, **kwargs: Any) -> str:
        stop_navigation_calls.append((args, kwargs))
        return "NAV_STOPPED"

    rpc_calls = {
        "stop_following": stop_following,
        "stop_navigation": stop_navigation,
    }
    app.state.rpc_calls = rpc_calls
    response = asyncio.run(handle_request(
        {
            "method": "tools/call",
            "id": 3,
            "params": {"name": "stop_navigation", "arguments": {}},
        },
        skills,
        rpc_calls,
    ))
    assert response is not None
    assert response["result"]["content"][0]["text"] == "NAV_STOPPED"
    assert len(stop_following_calls) == 1
    assert len(stop_navigation_calls) == 1
    assert registry.snapshot() == {}


def test_r5_stop_target_token_mismatch_does_not_stop_new_task() -> None:
    world = _MCPWorld()
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=5,
        observation_settle_s=0.0,
    )
    skill.reference_world = world  # type: ignore[assignment]
    skill._latest_image = Image(
        data=np.zeros((8, 8, 3), dtype=np.uint8), format=ImageFormat.RGB
    )
    skill._latest_image.ts = time.time() - 1.0
    skill._latest_odom = PoseStamped(
        position=Vector3(0.0, 0.0, 0.0),
        orientation=Quaternion.from_euler(Vector3(0.0, 0.0, 0.0)),
        frame_id="odom",
    )
    world.color_image.subscribe(skill._on_color_image)
    skill._chat = lambda client, messages: "move forward 25cm"  # type: ignore[method-assign]
    try:
        skill.navigate_with_vln(
            "new task", _mcp_context={"acquire_token": "tok-new", "meta": {}}
        )
        assert world.entered.wait(timeout=2.0)
        result = json.loads(skill.stop_vln(
            _mcp_context={
                "meta": {},
                "target_acquire_token": "tok-old",
            }
        ))
        assert result["status"] == "STOP_TARGET_MISMATCH", result
        assert result["motion_authority_released"] is False
        assert world.stops == 0
        assert skill._running.is_set() is True
    finally:
        world.release.set()
        skill.stop()


def test_r4_tool_stopped_frame_is_exact_token_scoped(
    mcp_state: CapabilityRegistry,
) -> None:
    registry = mcp_state
    assert registry.acquire(
        ["movement"], tool_name="navigate_with_vln", token="tok-1"
    ) is None
    assert registry.holds("movement", "tok-1") is True
    # Missing/wrong/old token must not release the current holder.
    for token in ("wrong", "tok-old", ""):
        _fan_out_to_sse_queues({
            "jsonrpc": "2.0",
            "method": tool_stream.TOOL_STREAM_STOPPED_METHOD,
            "params": {"tool_name": "navigate_with_vln", "token": token},
        })
        assert registry.holds("movement", "tok-1") is True
    # New same-tool invocation replaces the token; old stop frame is stale.
    assert registry.acquire(
        ["movement"], tool_name="navigate_with_vln", token="tok-2"
    ) is None
    _fan_out_to_sse_queues({
        "jsonrpc": "2.0",
        "method": tool_stream.TOOL_STREAM_STOPPED_METHOD,
        "params": {"tool_name": "navigate_with_vln", "token": "tok-1"},
    })
    assert registry.holds("movement", "tok-2") is True
    # Exact current token releases; duplicate frame is idempotent.
    frame = {
        "jsonrpc": "2.0",
        "method": tool_stream.TOOL_STREAM_STOPPED_METHOD,
        "params": {"tool_name": "navigate_with_vln", "token": "tok-2"},
    }
    _fan_out_to_sse_queues(frame)
    assert registry.holds("movement", "tok-2") is False
    _fan_out_to_sse_queues(frame)
    assert registry.holds("movement", "tok-2") is False
    assert registry.snapshot() == {}


def test_r5_preempt_skips_when_original_holder_token_was_replaced(
    mcp_state: CapabilityRegistry,
) -> None:
    from dimos.agents.mcp.mcp_server import _preempt_capability_holders

    registry = mcp_state
    assert registry.acquire(
        ["movement"], tool_name="navigate_with_vln", token="tok-a"
    ) is None
    assert registry.acquire(
        ["movement"], tool_name="navigate_with_vln", token="tok-b"
    ) is None
    called: list[tuple[Any, ...]] = []
    skills = _skills([
        ("navigate_with_vln", "background"),
        ("stop_vln", "instant"),
    ])
    app.state.skills_by_name = {s.func_name: s for s in skills}
    app.state.rpc_calls = {
        "stop_vln": lambda *args, **kwargs: called.append((args, kwargs)) or "STOPPED",
    }
    outcome = asyncio.run(_preempt_capability_holders(
        "stop_vln", "navigate_with_vln", "movement", "tok-a"
    ))
    assert outcome.executed is False
    assert outcome.released is True
    assert called == []
    assert registry.holds("movement", "tok-b") is True
    assert registry.holds("movement", "tok-a") is False
