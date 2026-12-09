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


class FakeWorld:
    def __init__(self) -> None:
        self.pose = {"x": 0.0, "y": 0.0, "yaw": 0.0}
        self.calls: list[tuple[Any, ...]] = []
        self.stops = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block = False

    def execute_action(self, action_id: int, magnitude: float, unit: str,
                       run_id: str = "", turn_id: int = 0,
                       action_index: int = 0) -> dict[str, Any]:
        self.calls.append((action_id, magnitude, unit, run_id, turn_id))
        self.entered.set()
        if self.block:
            self.release.wait(timeout=5.0)
        if action_id == 1:
            self.pose["x"] += magnitude / 100.0
        elif action_id == 2:
            self.pose["yaw"] += math.radians(magnitude)
        elif action_id == 3:
            self.pose["yaw"] -= math.radians(magnitude)
        return {
            "status": "COMPLETED",
            "final_pose": {"x": self.pose["x"], "y": self.pose["y"],
                           "yaw_deg": math.degrees(self.pose["yaw"])},
            "capture_id": f"cap-{len(self.calls)}",
        }

    def stop_reference(self) -> dict[str, Any]:
        self.stops += 1
        self.release.set()
        return {"stop_requested": True}


def _wait_idle(skill: NativeVlnSkill, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = skill._runtime.snapshot()
        state = snapshot.state if snapshot is not None else None
        if state not in ("RUNNING", "STOPPING"):
            break
        time.sleep(0.01)
    snapshot = skill._runtime.snapshot()
    assert snapshot is not None
    assert snapshot.state not in ("RUNNING", "STOPPING"), (
        "VLN background task did not finish")


def _skill(world: FakeWorld, answers: list[str]) -> NativeVlnSkill:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1", model="fake",
        motion_backend="reference", max_turns=5, observation_settle_s=0.0)
    skill.reference_world = world  # type: ignore[assignment]
    skill._latest_image = _image()
    skill._latest_odom = _pose()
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
    world = FakeWorld()
    world.block = True
    skill = _skill(world, ["move forward 25cm", "stop"])
    try:
        skill.navigate_with_vln("walk")
        assert world.entered.wait(timeout=2.0)
        skill.stop_vln()
        world.release.set()
        _wait_idle(skill)
        assert world.stops >= 1
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "CANCELLED"
        assert status["termination_reason"] == "USER_CANCELLED"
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
