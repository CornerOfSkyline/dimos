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

"""CPU-only tests for the native VLN world, skill and blueprint."""

from __future__ import annotations

import json
import math
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np
from PIL import Image as PILImage
import pytest

from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.navigation.experimental.native_vln.reference_world import ReferenceWorld
from dimos.navigation.experimental.native_vln.skill import NativeVlnSkill


def _png(path: Path, value: int = 0) -> Path:
    PILImage.fromarray(
        np.full((8, 8, 3), value, dtype=np.uint8)).save(path)
    return path


def _fixture(tmp_path: Path, x: float = 1.0, y: float = 2.0) -> Path:
    image = _png(tmp_path / "frame.png")
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps({
        "initial_pose": {"x": x, "y": y, "yaw_rad": 0.0},
        "captures": [str(image)],
    }))
    return path


def _map_with_wall(tmp_path: Path) -> Path:
    """A 6 m x 6 m support grid with a wall at x≈1.2, y≈2.0."""
    obstacle = np.zeros((300, 300), dtype=bool)
    support = np.ones((300, 300), dtype=bool)
    obstacle[98:103, 58:63] = True
    path = tmp_path / "collision_map.npz"
    np.savez(path, obstacle=obstacle, support=support,
             origin=np.array([0.0, 0.0]), resolution=np.array(0.02),
             footprint=np.array([-0.05, 0.05, -0.05, 0.05]))
    return path


def _image() -> Image:
    return Image(data=np.zeros((8, 8, 3), dtype=np.uint8),
                 format=ImageFormat.RGB)


def _pose(x: float = 0.0, y: float = 0.0, yaw: float = 0.0) -> PoseStamped:
    return PoseStamped(
        position=Vector3(x, y, 0.0),
        orientation=Quaternion.from_euler(Vector3(0.0, 0.0, yaw)),
        frame_id="odom")


class FakeColorImage:
    """Minimal color_image stream with the production capture contract."""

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


class FakeWorld:
    def __init__(self) -> None:
        self.pose = {"x": 0.0, "y": 0.0, "yaw": 0.0}
        self.calls: list[tuple[Any, ...]] = []
        self.stops = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block = False
        self.block_action = False
        self.recovery_requests: list[str] = []
        self.recovery_execs: list[tuple[str, str, str]] = []
        self.revoked: list[str | None] = []
        self.color_image = FakeColorImage()
        self._capture_index = 0

    def _capture(
        self, run_id: str = "", turn_id: int = 0, action_index: int = 0
    ) -> dict[str, Any]:
        self._capture_index += 1
        ts = time.time()
        capture = {
            "capture_id": f"cap-{len(self.calls)}-{self._capture_index}",
            "captured_at": ts,
            "pose": dict(self.pose),
            "run_id": run_id,
            "turn_id": turn_id,
            "action_index": action_index,
        }
        image = _image()
        image.ts = ts
        self.color_image.publish(image)
        return capture

    def execute_action(self, action_id: int, magnitude: float, unit: str,
                       run_id: str = "", turn_id: int = 0,
                       action_index: int = 0) -> dict[str, Any]:
        self.calls.append((action_id, magnitude, unit, run_id, turn_id))
        self.entered.set()
        if self.block:
            self.release.wait(timeout=5.0)
        if self.block_action:
            self.block_action = False
            capture = self._capture(run_id, turn_id, action_index)
            return {
                "status": "BLOCKED",
                "collision_reason": "occupied_footprint",
                "run_id": run_id,
                "turn_id": turn_id,
                "action_index": action_index,
                "final_pose": {"x": self.pose["x"], "y": self.pose["y"],
                               "yaw_deg": math.degrees(self.pose["yaw"])},
                "capture": capture,
                "capture_id": capture["capture_id"],
                "physical_success": False,
            }
        if action_id == 1:
            self.pose["x"] += magnitude / 100.0
        elif action_id == 2:
            self.pose["yaw"] += math.radians(magnitude)
        elif action_id == 3:
            self.pose["yaw"] -= math.radians(magnitude)
        capture = self._capture(run_id, turn_id, action_index)
        return {
            "status": "COMPLETED",
            "run_id": run_id,
            "turn_id": turn_id,
            "action_index": action_index,
            "final_pose": {"x": self.pose["x"], "y": self.pose["y"],
                           "yaw_deg": math.degrees(self.pose["yaw"])},
            "capture": capture,
            "capture_id": capture["capture_id"],
            "physical_success": False,
        }

    def get_recovery_options(self, run_id: str) -> dict[str, Any]:
        self.recovery_requests.append(run_id)
        return {
            "supported": True,
            "run_id": run_id,
            "plan_id": f"fake-plan-{run_id}",
            "options": [{
                "option_id": "LR-01",
                "actions": [{"action_id": 1, "magnitude": 25.0, "unit": "cm"}],
            }],
            "safe_recovery_exists": True,
            "physical_success": False,
        }

    def execute_recovery_option(
        self, plan_id: str, option_id: str, run_id: str
    ) -> dict[str, Any]:
        self.recovery_execs.append((plan_id, option_id, run_id))
        self.pose["x"] += 0.1
        capture = self._capture(run_id, 0, 0)
        action_result = {
            "status": "COMPLETED",
            "run_id": run_id,
            "turn_id": 0,
            "action_index": 0,
            "final_pose": dict(self.pose),
            "capture": capture,
            "capture_id": capture["capture_id"],
            "physical_success": False,
        }
        return {
            "status": "COMPLETED",
            "plan_id": plan_id,
            "option_id": option_id,
            "run_id": run_id,
            "final_pose": dict(self.pose),
            "capture": capture,
            "capture_id": capture["capture_id"],
            "executed_actions": [action_result],
            "last_action_status": "COMPLETED",
            "physical_success": False,
        }

    def stop_reference(
        self, cleanup: bool = False, run_id: str | None = None
    ) -> dict[str, Any]:
        self.stops += 1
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
        return {"revoked": [run_id] if run_id else [], "physical_success": False}


def _wait_idle(skill: NativeVlnSkill, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = skill._runtime.snapshot()
        state = snapshot.state if snapshot is not None else None
        if state not in ("RUNNING", "STOPPING") and not skill._running.is_set():
            break
        time.sleep(0.01)
    snapshot = skill._runtime.snapshot()
    assert snapshot is not None
    assert snapshot.state not in ("RUNNING", "STOPPING"), (
        "VLN background task did not finish")
    assert not skill._running.is_set(), (
        "VLN background thread did not exit")


def _skill(world: FakeWorld, answers: list[str]) -> NativeVlnSkill:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1", model="fake",
        motion_backend="reference", max_turns=5, observation_settle_s=0.0)
    skill.reference_world = world  # type: ignore[assignment]
    skill._latest_image = _image()
    skill._latest_image.ts = time.time() - 1.0
    skill._latest_odom = _pose()
    # The real module subscribes to ReferenceWorld.color_image in start();
    # keep the same path in this direct-unit harness so capture-freshness is
    # exercised rather than bypassed.
    if hasattr(world, "color_image"):
        world.color_image.subscribe(skill._on_color_image)
    iterator = iter(answers)
    skill._chat = lambda client, messages: next(iterator)  # type: ignore[method-assign]
    return skill


def test_world_publishes_rgb_before_any_navigation_task(tmp_path: Path) -> None:
    world = ReferenceWorld(offline_fixture=str(_fixture(tmp_path)),
                           capture_hz=50.0, image_width=8, image_height=8)
    frames: list[Image] = []
    world.color_image.subscribe(frames.append)
    world.start()
    try:
        deadline = time.monotonic() + 2.0
        while len(frames) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(frames) >= 2, "no continuous RGB stream before a task"
        status = world.get_world_status()
        assert status["sensors"]["color_image"] is True
        assert status["sensors"]["lidar"] is False
        assert status["physical_success"] is False
        # No VLN task was created by the world.
        assert status["capture_index"] >= 2
    finally:
        world.stop()


def test_world_blocks_wall_and_keeps_pose(tmp_path: Path) -> None:
    world = ReferenceWorld(
        offline_fixture=str(_fixture(tmp_path)),
        map_npz=str(_map_with_wall(tmp_path)),
        capture_hz=50.0, image_width=8, image_height=8)
    world.start()
    try:
        start = world.get_pose()
        result = world.execute_action(1, 25.0, "cm")
        assert result["status"] == "BLOCKED"
        assert result["collision_reason"] in (
            "occupied_footprint", "unknown_or_no_floor")
        after = world.get_pose()
        assert (after["x"], after["y"]) == (start["x"], start["y"])
        assert result["physical_success"] is False
        assert result["capture_id"]
    finally:
        world.stop()


def test_two_tasks_continue_from_actual_pose(tmp_path: Path) -> None:
    world = ReferenceWorld(offline_fixture=str(_fixture(tmp_path)),
                           capture_hz=50.0, image_width=8, image_height=8)
    world.start()
    try:
        skill = _skill(world, ["move forward 25cm", "stop",
                               "turn left 15 degrees", "stop"])
        try:
            assert "Started navigate_with_vln" in skill.navigate_with_vln(
                "first route")
            _wait_idle(skill)
            first_pose = world.get_pose()
            assert first_pose["x"] == pytest.approx(1.25)

            assert "Started navigate_with_vln" in skill.navigate_with_vln(
                "second route")
            _wait_idle(skill)
            # The second task started from the pose left by the first task;
            # the skill never resets the world.
            second_pose = world.get_pose()
            assert second_pose["x"] == pytest.approx(1.25)
            assert second_pose["yaw_rad"] == pytest.approx(math.radians(15.0))
            snapshots = json.loads(skill.get_vln_status())
            assert snapshots["state"] == "COMPLETED"
        finally:
            skill.stop()
    finally:
        world.stop()


def test_stop_vln_cancels_background_task() -> None:
    class _CapabilityState:
        def __init__(self) -> None:
            self.held = "tok-stop-1"

        def capability_held_by_token(self, capability: str, token: str) -> bool:
            return self.held == token

    world = FakeWorld()
    world.block = True
    cap = _CapabilityState()
    original_stop = world.stop_reference

    def stop_and_release(
        cleanup: bool = False, run_id: str | None = None
    ) -> dict[str, Any]:
        cap.held = ""
        return original_stop(cleanup=cleanup, run_id=run_id)

    world.stop_reference = stop_and_release  # type: ignore[method-assign]
    skill = _skill(world, ["move forward 25cm", "stop"])
    skill._mcp_server = cap  # type: ignore[assignment]
    try:
        skill.navigate_with_vln(
            "walk", _mcp_context={"acquire_token": "tok-stop-1", "meta": {}}
        )
        assert world.entered.wait(timeout=2.0)
        stopped = json.loads(skill.stop_vln())
        world.release.set()
        _wait_idle(skill)
        assert stopped["status"] == "STOPPED"
        assert stopped["motion_authority_released"] is True
        assert world.stops >= 1
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "CANCELLED"
        assert status["termination_reason"] == "USER_CANCELLED"
        recovery = json.loads(
            skill.get_vln_recovery_options(status["run_id"]))
        assert recovery["error"] == "recovery_not_authorized"
    finally:
        world.release.set()
        skill.stop()


def test_blueprint_has_native_stack_and_continuous_stream() -> None:
    from dimos.core.coordination.blueprint_config.parser import (
        BlueprintConfigParser,
    )
    from dimos.core.coordination.module_coordinator import resolve_module_refs
    from dimos.robot.unitree.go2.blueprints.agentic.native_vln_reference import (
        native_vln_reference,
    )

    atoms = {atom.name: atom for atom in native_vln_reference.blueprints}
    assert {"referenceworld", "observeskill", "nativevlnskill",
            "mcpserver", "agent"} <= set(atoms)
    streams = {stream.name for atom in atoms.values()
               for stream in atom.streams}
    assert {"color_image", "odom"} <= streams
    assert "cmd_vel" not in streams
    refs = resolve_module_refs(native_vln_reference)
    assert refs[("nativevlnskill", "reference_world")] == "referenceworld"
    BlueprintConfigParser(native_vln_reference).parse(
        environ={}, overrides={})

    public = {
        name for name in dir(NativeVlnSkill)
        if getattr(getattr(NativeVlnSkill, name), "__skill__", False)
    }
    assert {"navigate_with_vln", "get_vln_status", "stop_vln"} <= public
    assert getattr(
        NativeVlnSkill.navigate_with_vln, "__skill_lifecycle__",
        "instant") == "background"
    from dimos.agents.mcp.mcp_server import _HOLDER_STOP_TOOLS
    assert _HOLDER_STOP_TOOLS["navigate_with_vln"] == "stop_vln"
    agent = atoms["agent"]
    assert agent.kwargs["max_retries"] == 0
    assert "base_url" in agent.kwargs
    assert "api_key" in agent.kwargs


def test_reference_blocked_ends_task_and_releases_motion() -> None:
    world = FakeWorld()
    world.block_action = True
    skill = _skill(world, ["move forward 25cm", "stop"])
    try:
        assert "Started navigate_with_vln" in skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "FAILED"
        assert status["termination_reason"] == "BLOCKED"
        assert status["last_feedback"]["status"] == "BLOCKED"
        assert status["last_feedback"]["collision_reason"] == "occupied_footprint"
        assert not skill._running.is_set()
        options = json.loads(skill.get_vln_recovery_options(status["run_id"]))
        assert options["supported"] is True
        assert options["run_id"] == status["run_id"]
        assert options["plan_id"]
        repeated = json.loads(
            skill.get_vln_recovery_options(status["run_id"]))
        assert repeated["plan_id"] == options["plan_id"]
    finally:
        skill.stop()


def test_world_recovery_options_are_bounded_and_map_checked(
    tmp_path: Path,
) -> None:
    world = ReferenceWorld(
        offline_fixture=str(_fixture(tmp_path)),
        map_npz=str(_map_with_wall(tmp_path)),
        capture_hz=50.0, image_width=8, image_height=8)
    world.start()
    try:
        world._lock.acquire()
        options = world.get_recovery_options("run-1")
        assert options["supported"] is True
        assert options["goal_used"] is False
        assert options["instruction_used"] is False
        assert options["safe_recovery_exists"] is True
        assert options["plan_id"]
        first = options["options"][0]
        assert first["option_id"].startswith("LR-")
        assert 1 <= len(first["actions"]) <= 2

        # Repeated reads at the same pose return the same immutable plan.
        repeated = world.get_recovery_options("run-1")
        assert repeated["plan_id"] == options["plan_id"]

        wrong_run = world.execute_recovery_option(
            options["plan_id"], first["option_id"], "different-run")
        assert wrong_run["status"] == "RUN_ID_MISMATCH"

        # A pose change invalidates the exact plan; the old option ID is not
        # reinterpreted as the first option of a newly generated plan.
        world.execute_action(2, 15.0, "deg", run_id="external")
        stale = world.execute_recovery_option(
            options["plan_id"], first["option_id"], "run-1")
        assert stale["status"] == "STALE_POSE"

        fresh = world.get_recovery_options("run-1")
        assert fresh["plan_id"] != options["plan_id"]
        invalid = world.execute_recovery_option(
            fresh["plan_id"], "LR-999", "run-1")
        assert invalid["status"] == "STALE_OR_UNKNOWN_OPTION"

        chosen = fresh["options"][0]
        start = world.get_pose()
        executed = world.execute_recovery_option(
            fresh["plan_id"], chosen["option_id"], "run-1")
        assert executed["status"] in ("COMPLETED", "PARTIAL")
        assert executed["execution_kind"] == "AGENT_LOCAL_RECOVERY"
        assert executed["capture_id"]
        assert executed["plan_id"] == fresh["plan_id"]
        assert executed["physical_success"] is False
        assert (
            executed["final_pose"]["x"], executed["final_pose"]["y"]
        ) != (start["x"], start["y"]) or abs(
            executed["final_pose"]["yaw_deg"] - start["yaw"]
        ) > 1e-3

        repeated_execution = world.execute_recovery_option(
            fresh["plan_id"], chosen["option_id"], "run-1")
        assert repeated_execution["status"] == "RECOVERY_ALREADY_CONSUMED"
        after_consumption = world.get_recovery_options("run-1")
        assert after_consumption["reason"] == "recovery_already_consumed"
    finally:
        try:
            world._lock.release()
        except RuntimeError:
            pass
        world.stop()


def test_canonical_native_blueprint_reuses_agentic_stack() -> None:
    from dimos.agents.agent import Agent
    from dimos.agents.mcp.mcp_server import McpServer
    from dimos.navigation.experimental.native_vln.skill import NativeVlnSkill
    from dimos.robot.unitree.go2.blueprints.agentic.native_vln_reference import (
        native_vln_reference,
    )
    from dimos.robot.unitree.go2.blueprints.agentic.unitree_go2_agentic_activevln import (
        unitree_go2_agentic_vln,
    )
    from dimos.robot.unitree.go2.blueprints.agentic.unitree_go2_agentic_native import (
        unitree_go2_agentic_native,
    )

    atoms = {atom.name: atom for atom in unitree_go2_agentic_native.blueprints}
    modules = [atom.module for atom in atoms.values()]
    assert modules.count(Agent) == 1
    assert modules.count(McpServer) == 1
    assert NativeVlnSkill in modules
    assert atoms["nativevlnskill"].kwargs["motion_backend"] == "planner_pd"
    assert "referenceworld" not in atoms
    assert "spatialmemory" in atoms
    assert "navigationskillcontainer" in atoms
    assert atoms["observeskill"].kwargs["encode_image"] is True

    # Default real-robot blueprint is unchanged.
    default_modules = {atom.module for atom in unitree_go2_agentic_vln.blueprints}
    assert NativeVlnSkill not in default_modules

    # The reference composition still wires the world.
    ref_atoms = {atom.name: atom for atom in native_vln_reference.blueprints}
    assert "referenceworld" in ref_atoms

    # The standalone module blueprint is registered and defaults to the
    # planner path (ReferenceWorld is not required for a standalone run).
    from dimos.robot.all_blueprints import all_blueprints

    assert "native-vln-skill" in all_blueprints
    assert "unitree-go2-agentic-native" in all_blueprints


def test_recovery_options_refuse_to_share_motion_with_active_vln() -> None:
    world = FakeWorld()
    world.block = True
    skill = _skill(world, ["move forward 25cm", "stop"])
    try:
        assert "Started navigate_with_vln" in skill.navigate_with_vln("walk")
        assert world.entered.wait(timeout=2.0)
        run_id = skill._runtime.snapshot().run_id
        result = json.loads(skill.get_vln_recovery_options(run_id))
        assert result["error"] == "vln_task_active"
        assert "stop_vln" in result["note"]
    finally:
        skill.stop_vln()
        world.release.set()
        skill.stop()


def test_planner_backend_reports_recovery_unsupported() -> None:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1", model="fake",
        motion_backend="planner_pd", max_turns=2)
    try:
        result = json.loads(skill.get_vln_recovery_options("unused"))
        assert result["supported"] is False
        assert result["reason"] == "recovery_requires_reference_collision_map"
    finally:
        skill.stop()


def test_recovery_rejected_after_completed_or_superseded_run() -> None:
    world = FakeWorld()
    skill = _skill(world, ["stop", "move forward 25cm", "stop"])
    try:
        skill.navigate_with_vln("first route")
        _wait_idle(skill)
        completed = json.loads(skill.get_vln_status())
        assert completed["state"] == "COMPLETED"
        rejected = json.loads(
            skill.get_vln_recovery_options(completed["run_id"]))
        assert rejected["error"] == "recovery_not_authorized"

        # A later run supersedes the first run's recovery eligibility even if
        # the caller still knows its run_id.
        world.block_action = True
        skill.navigate_with_vln("second route")
        _wait_idle(skill)
        blocked = json.loads(skill.get_vln_status())
        assert blocked["termination_reason"] == "BLOCKED"
        skill.navigate_with_vln("third route")
        _wait_idle(skill)
        stale = json.loads(
            skill.get_vln_recovery_options(blocked["run_id"]))
        assert stale["error"] == "stale_vln_run"
    finally:
        skill.stop()


def test_mock_model_agent_dialogue_observe_vln_recovery_and_resume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise the complete native tool sequence with the offline MockModel."""
    from types import SimpleNamespace

    from langchain.agents import create_agent
    from langchain_core.messages import AIMessage, HumanMessage
    from langchain_core.tools import tool

    from dimos.agents.testing.mock_model import MockModel
    import dimos.navigation.experimental.vln_task as vln_task_module

    world = FakeWorld()
    world.block_action = True
    native_skill = _skill(world, ["move forward 25cm", "stop"])
    run_ids = iter(["blocked-run", "resumed-run", "extra-run-1", "extra-run-2"])
    calls: list[str] = []

    @tool
    def observe() -> str:
        """Return the current first-person frame."""
        calls.append("observe")
        return "mock RGB frame"

    @tool
    def navigate_with_vln(instruction: str) -> str:
        """Start a complete VLN task and wait for its offline fixture to settle."""
        with monkeypatch.context() as patch:
            patch.setattr(
                vln_task_module.uuid,
                "uuid4",
                lambda: SimpleNamespace(hex=next(run_ids)),
            )
            result = native_skill.navigate_with_vln(instruction)
        _wait_idle(native_skill)
        calls.append("navigate_with_vln")
        return result

    @tool
    def get_vln_status(run_id: str) -> str:
        """Read a specific VLN run's terminal status."""
        calls.append("get_vln_status")
        return native_skill.get_vln_status(run_id)

    @tool
    def get_vln_recovery_options(run_id: str) -> str:
        """Request the map-checked recovery plan for a blocked run."""
        calls.append("get_vln_recovery_options")
        return native_skill.get_vln_recovery_options(run_id)

    @tool
    def execute_vln_recovery_option(
        option_id: str, plan_id: str, run_id: str
    ) -> str:
        """Execute one exact option from the returned plan."""
        calls.append("execute_vln_recovery_option")
        return native_skill.execute_vln_recovery_option(
            option_id, plan_id, run_id
        )

    def tool_response(name: str, args: dict[str, Any], call_id: str) -> AIMessage:
        return AIMessage(
            content="",
            tool_calls=[{"name": name, "args": args, "id": call_id}],
        )

    model = MockModel(responses=[
        tool_response("observe", {}, "call-1"),
        tool_response("navigate_with_vln", {"instruction": "walk to the door"}, "call-2"),
        tool_response("get_vln_status", {"run_id": "blocked-run"}, "call-3"),
        tool_response("get_vln_recovery_options", {"run_id": "blocked-run"}, "call-4"),
        tool_response(
            "execute_vln_recovery_option",
            {
                "option_id": "LR-01",
                "plan_id": "fake-plan-blocked-run",
                "run_id": "blocked-run",
            },
            "call-5",
        ),
        tool_response("observe", {}, "call-6"),
        tool_response("navigate_with_vln", {"instruction": "continue to the door"}, "call-7"),
        AIMessage(content="The reference route is complete."),
    ])
    agent = create_agent(
        model=model,
        tools=[
            observe,
            navigate_with_vln,
            get_vln_status,
            get_vln_recovery_options,
            execute_vln_recovery_option,
        ],
        system_prompt=(
            "Use observe, navigate, status, and the exact recovery plan returned "
            "by the tools. Never invent a plan or claim physical success."
        ),
    )
    try:
        result = agent.invoke({
            "messages": [HumanMessage(content="Navigate to the door safely.")]
        })
        assert calls == [
            "observe",
            "navigate_with_vln",
            "get_vln_status",
            "get_vln_recovery_options",
            "execute_vln_recovery_option",
            "observe",
            "navigate_with_vln",
        ]
        assert world.recovery_requests == ["blocked-run"]
        assert world.recovery_execs == [
            ("fake-plan-blocked-run", "LR-01", "blocked-run")
        ]
        assert "complete" in result["messages"][-1].content.lower()
        assert json.loads(native_skill.get_vln_status())["state"] == "COMPLETED"
    finally:
        native_skill.stop()


def test_no_collision_map_refuses_nonzero_motion(tmp_path: Path) -> None:
    world = ReferenceWorld(offline_fixture=str(_fixture(tmp_path)),
                           capture_hz=50.0, image_width=8, image_height=8)
    world.start()
    try:
        world._fixture = None  # simulate a live world with no map loaded
        result = world.execute_action(1, 25.0, "cm")
        assert result["status"] == "EXECUTION_ERROR"
        assert result["collision_reason"] == (
            "reference_collision_map_unavailable")
        assert (world.get_pose()["x"], world.get_pose()["y"]) == (1.0, 2.0)
    finally:
        world.stop()


def test_capture_failure_after_motion_preserves_partial_pose(
    tmp_path: Path,
) -> None:
    world = ReferenceWorld(offline_fixture=str(_fixture(tmp_path)),
                           capture_hz=50.0, image_width=8, image_height=8)
    world.start()
    try:
        world._fixture = {"captures": []}  # capture now raises
        result = world.execute_action(1, 25.0, "cm")
        assert result["status"] == "PARTIAL"
        assert result["final_pose"]["x"] == pytest.approx(1.25)
        assert "capture_failed" in (result["error"] or "")
    finally:
        world.stop()


def test_recovery_plan_identity_and_one_shot_consumption(
    tmp_path: Path,
) -> None:
    world = ReferenceWorld(
        offline_fixture=str(_fixture(tmp_path)),
        map_npz=str(_map_with_wall(tmp_path)),
        capture_hz=50.0, image_width=8, image_height=8)
    world.start()
    try:
        world._lock.acquire()
        options = world.get_recovery_options("blocked-run")
        assert options["run_id"] == "blocked-run"
        assert options["plan_id"]
        assert options["world_id"]
        assert options["created_at"] > 0
        first = options["options"][0]
        executed = world.execute_recovery_option(
            options["plan_id"], first["option_id"], "blocked-run")
        assert executed["status"] in ("COMPLETED", "PARTIAL")
        repeat = world.execute_recovery_option(
            options["plan_id"], first["option_id"], "blocked-run")
        assert repeat["status"] == "RECOVERY_ALREADY_CONSUMED"
    finally:
        try:
            world._lock.release()
        except RuntimeError:
            pass
        world.stop()


def test_recovery_plan_is_stale_after_pose_change(tmp_path: Path) -> None:
    world = ReferenceWorld(
        offline_fixture=str(_fixture(tmp_path)),
        map_npz=str(_map_with_wall(tmp_path)),
        capture_hz=50.0, image_width=8, image_height=8)
    world.start()
    try:
        world._lock.acquire()
        options = world.get_recovery_options("blocked-run")
        world._pose = type(world._pose)(  # deterministic pose drift
            world._pose.x + 0.5, world._pose.y, world._pose.yaw)
        stale = world.execute_recovery_option(
            options["plan_id"], options["options"][0]["option_id"],
            "blocked-run")
        assert stale["status"] == "STALE_POSE"
    finally:
        try:
            world._lock.release()
        except RuntimeError:
            pass
        world.stop()


def test_fresh_observation_is_required_after_action() -> None:
    from dimos.navigation.experimental.native_vln.skill import (
        ReferenceObservationUnavailable,
    )

    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1", model="fake",
        motion_backend="reference", max_turns=2,
        observation_timeout_s=0.05)
    skill._latest_image = _image()
    skill._latest_image.ts = 0.0
    try:
        with pytest.raises(ReferenceObservationUnavailable):
            skill._require_fresh_observation({
                "capture": {"capture_id": "future-cap",
                            "captured_at": time.time() + 10.0}})
    finally:
        skill.stop()


def test_recovery_requires_a_known_blocked_run() -> None:
    skill = _skill(FakeWorld(), ["stop"])
    try:
        unknown = json.loads(skill.get_vln_recovery_options("unknown-run"))
        assert unknown["error"] == "unknown_vln_run"
        assert json.loads(skill.get_vln_recovery_options())["error"] == (
            "run_id_required")
    finally:
        skill.stop()


def test_planner_pd_backend_does_not_require_reference_world(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import dimos.navigation.experimental.active_vln.skill as active_mod

    calls: list[tuple[Any, ...]] = []

    def fake_drive(*args: Any, **kwargs: Any) -> bool:
        calls.append(args)
        return True

    monkeypatch.setattr(active_mod, "_pd_drive", fake_drive)
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1", model="fake",
        motion_backend="planner_pd", max_turns=2, observation_settle_s=0.0)
    skill._latest_image = _image()
    skill._latest_odom = _pose(1.0, 2.0, 0.0)
    answers = iter(["move forward 25cm", "stop"])
    skill._chat = lambda client, messages: next(answers)  # type: ignore[method-assign]
    try:
        assert "Started navigate_with_vln" in skill.navigate_with_vln("walk")
        _wait_idle(skill)
        assert calls, "planner_pd backend did not use the native PD path"
        assert json.loads(skill.get_vln_status())["state"] == "COMPLETED"
    finally:
        skill.stop()
