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

"""M3-05-REWORK-01 formal regression tests for R1, R2, R3, R4 and R6."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np
from PIL import Image as PILImage
import pytest

from dimos.agents.capabilities import CapabilityRegistry
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.navigation.experimental.native_vln.reference_world import ReferenceWorld
from dimos.navigation.experimental.native_vln.skill import (
    NativeVlnSkill,
    ReferenceObservationUnavailable,
)


def _image() -> Image:
    return Image(data=np.zeros((8, 8, 3), dtype=np.uint8), format=ImageFormat.RGB)


def _pose(x: float = 0.0, y: float = 0.0, yaw: float = 0.0) -> PoseStamped:
    return PoseStamped(
        position=Vector3(x, y, 0.0),
        orientation=Quaternion.from_euler(Vector3(0.0, 0.0, yaw)),
        frame_id="odom",
    )


def _fixture(tmp_path: Path, x: float = 1.0, y: float = 2.0) -> Path:
    image = tmp_path / "frame.png"
    PILImage.fromarray(np.full((8, 8, 3), 0, dtype=np.uint8)).save(image)
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps({
        "initial_pose": {"x": x, "y": y, "yaw_rad": 0.0},
        "captures": [str(image)],
    }))
    return path


def _map_with_wall(tmp_path: Path) -> Path:
    obstacle = np.zeros((300, 300), dtype=bool)
    support = np.ones((300, 300), dtype=bool)
    obstacle[98:103, 58:63] = True
    path = tmp_path / "collision_map.npz"
    np.savez(
        path,
        obstacle=obstacle,
        support=support,
        origin=np.array([0.0, 0.0]),
        resolution=np.array(0.02),
        footprint=np.array([-0.05, 0.05, -0.05, 0.05]),
    )
    return path


def _world(tmp_path: Path, *, capture_hz: float = 50.0) -> ReferenceWorld:
    world = ReferenceWorld(
        offline_fixture=str(_fixture(tmp_path)),
        map_npz=str(_map_with_wall(tmp_path)),
        capture_hz=capture_hz,
        image_width=8,
        image_height=8,
    )
    world.start()
    return world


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


class ReworkWorld:
    """ReferenceWorld-shaped fixture with explicit capture evidence."""

    def __init__(self) -> None:
        self.pose = {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}
        self.calls: list[tuple[Any, ...]] = []
        self.stops = 0
        self.stop_cleanup_args: list[bool] = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block = False
        self.block_action = False
        self.stop_ack = True
        self.stop_raises = False
        self.release_on_stop = True
        self.recovery_requests: list[str] = []
        self.recovery_execs: list[tuple[str, str, str]] = []
        self.revoked: list[str | None] = []
        self.color_image = _FakeStream()
        self._capture_index = 0

    def _capture(
        self, run_id: str = "", turn_id: int = 0, action_index: int = 0
    ) -> dict[str, Any]:
        self._capture_index += 1
        ts = time.time()
        capture = {
            "capture_id": f"rw-cap-{self._capture_index}",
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
        if self.block_action:
            self.block_action = False
            capture = self._capture(run_id, turn_id, action_index)
            return {
                "status": "BLOCKED",
                "collision_reason": "occupied_footprint",
                "run_id": run_id,
                "turn_id": turn_id,
                "action_index": action_index,
                "final_pose": dict(self.pose),
                "capture": capture,
                "capture_id": capture["capture_id"],
                "physical_success": False,
            }
        if action_id == 1:
            self.pose["x"] += magnitude / 100.0
        elif action_id == 2:
            self.pose["yaw_deg"] += magnitude
        elif action_id == 3:
            self.pose["yaw_deg"] -= magnitude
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
        if self.stop_raises:
            if self.release_on_stop:
                self.release.set()
            raise RuntimeError("backend stop failed")
        if self.release_on_stop:
            self.release.set()
        if not self.stop_ack:
            return {
                "stop_requested": False,
                "stop_ack": {"status": "not_recorded"},
                "measured_rest": False,
                "measured_rest_status": "NOT_APPLICABLE",
                "physical_success": False,
            }
        return {
            "stop_requested": True,
            "stop_ack": {"status": "reference_stop_recorded"},
            "measured_rest": False,
            "measured_rest_status": "NOT_APPLICABLE",
            "physical_success": False,
        }

    def get_recovery_options(self, run_id: str) -> dict[str, Any]:
        self.recovery_requests.append(run_id)
        return {
            "supported": True,
            "run_id": run_id,
            "plan_id": f"plan-{run_id}",
            "world_id": "test-world",
            "observation_id": "rw-cap-plan",
            "map_revision": "map-sha",
            "created_at": time.time(),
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

    def revoke_recovery(self, run_id: str | None = None) -> dict[str, Any]:
        self.revoked.append(run_id)
        return {
            "revoked": [run_id] if run_id else [],
            "physical_success": False,
        }


class FakeCapabilityServer:
    def __init__(self, *, held: set[str] | None = None) -> None:
        self.held = set(held or set())
        self.queries: list[tuple[str, str]] = []
        self._lock = threading.Lock()

    def capability_held_by_token(self, capability: str, token: str) -> bool:
        with self._lock:
            self.queries.append((capability, token))
            return token in self.held

    def release(self, token: str) -> None:
        with self._lock:
            self.held.discard(token)


def _skill(
    world: ReworkWorld,
    answers: list[str],
    *,
    cap_server: FakeCapabilityServer | None = None,
    **config: Any,
) -> NativeVlnSkill:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=5,
        observation_settle_s=0.0,
        **config,
    )
    skill.reference_world = world  # type: ignore[assignment]
    if cap_server is not None:
        skill._mcp_server = cap_server  # type: ignore[assignment]
    skill._latest_image = _image()
    skill._latest_image.ts = time.time() - 1.0
    skill._latest_odom = _pose()
    world.color_image.subscribe(skill._on_color_image)
    iterator = iter(answers)
    skill._chat = lambda client, messages: next(iterator)  # type: ignore[method-assign]
    return skill


def _wait_idle(skill: NativeVlnSkill, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = skill._runtime.snapshot()
        state = snapshot.state if snapshot is not None else None
        if state not in ("RUNNING", "STOPPING") and not skill._running.is_set():
            return
        time.sleep(0.01)
    raise AssertionError("VLN background task did not finish")


# ---------------------------------------------------------------------------
# R1 — recovery observation identity
# ---------------------------------------------------------------------------


def test_r1_stale_observation_rejected_after_capture_change(tmp_path: Path) -> None:
    world = _world(tmp_path)
    try:
        with world._lock:
            options = world.get_recovery_options("blocked-run")
        first = options["options"][0]
        # A new capture changes the world observation identity.
        world.capture_now()
        stale = world.execute_recovery_option(
            options["plan_id"], first["option_id"], "blocked-run"
        )
        assert stale["status"] == "STALE_OBSERVATION", stale
        assert stale["physical_success"] is False
        assert world.get_pose()["x"] == pytest.approx(1.0)
    finally:
        world.stop()


def test_r1_missing_observation_rejected(tmp_path: Path) -> None:
    world = _world(tmp_path)
    try:
        with world._lock:
            options = world.get_recovery_options("blocked-run")
            first = options["options"][0]
            world._last_capture = None
            result = world.execute_recovery_option(
                options["plan_id"], first["option_id"], "blocked-run"
            )
        assert result["status"] == "OBSERVATION_UNAVAILABLE", result
        assert world.get_pose()["x"] == pytest.approx(1.0)
    finally:
        world.stop()


def test_r1_new_plan_invalidates_old_plan_id(tmp_path: Path) -> None:
    world = _world(tmp_path)
    try:
        with world._lock:
            options = world.get_recovery_options("blocked-run")
            first = options["options"][0]
        world.capture_now()
        with world._lock:
            fresh = world.get_recovery_options("blocked-run")
        assert fresh["plan_id"] != options["plan_id"]
        old = world.execute_recovery_option(
            options["plan_id"], first["option_id"], "blocked-run"
        )
        assert old["status"] in (
            "STALE_OR_UNKNOWN_PLAN", "STALE_OBSERVATION"
        ), old
        # The fresh plan is valid for the current observation, not consumed by
        # the rejected old plan.
        with world._lock:
            fresh_first = fresh["options"][0]
            executed = world.execute_recovery_option(
                fresh["plan_id"], fresh_first["option_id"], "blocked-run"
            )
        assert executed["status"] in ("COMPLETED", "PARTIAL"), executed
    finally:
        world.stop()


def test_r1_fresh_plan_success_with_continuous_capture(tmp_path: Path) -> None:
    world = _world(tmp_path, capture_hz=50.0)
    try:
        # Hold the world lock only for the controlled plan->execute handshake;
        # the background capture loop stays running before and after.
        before = world.get_world_status()["capture_index"]
        with world._lock:
            options = world.get_recovery_options("blocked-run")
            first = options["options"][0]
            executed = world.execute_recovery_option(
                options["plan_id"], first["option_id"], "blocked-run"
            )
        assert executed["status"] in ("COMPLETED", "PARTIAL"), executed
        deadline = time.monotonic() + 2.0
        while world.get_world_status()["capture_index"] <= before and (
            time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert world.get_world_status()["capture_index"] > before
        assert world.get_world_status()["capture_hz"] == 50.0
    finally:
        world.stop()


# ---------------------------------------------------------------------------
# R2 — explicit stop revokes recovery authorization
# ---------------------------------------------------------------------------


def test_r2_explicit_stop_revokes_blocked_recovery_skill_layer() -> None:
    world = ReworkWorld()
    world.block_action = True
    skill = _skill(world, ["move forward 25cm", "stop"])
    try:
        skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "FAILED"
        assert status["termination_reason"] == "BLOCKED"
        options = json.loads(skill.get_vln_recovery_options(status["run_id"]))
        assert options.get("supported") is True

        stopped = json.loads(skill.stop_vln())
        assert stopped["status"] == "NO_ACTIVE_TASK", stopped

        rejected = json.loads(skill.execute_vln_recovery_option(
            options["options"][0]["option_id"],
            options["plan_id"],
            status["run_id"],
        ))
        assert rejected.get("status") != "COMPLETED", rejected
        assert world.recovery_execs == []
        assert status["run_id"] in world.revoked
    finally:
        skill.stop()


def test_r2_explicit_stop_prevents_reissuance_skill_layer() -> None:
    world = ReworkWorld()
    world.block_action = True
    skill = _skill(world, ["move forward 25cm", "stop"])
    try:
        skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        first = json.loads(skill.get_vln_recovery_options(status["run_id"]))
        assert first.get("supported") is True

        skill.stop_vln()
        again = json.loads(skill.get_vln_recovery_options(status["run_id"]))
        assert again.get("error") == "recovery_revoked", again
        assert "plan_id" not in again and "options" not in again
    finally:
        skill.stop()


def test_r2_world_stop_reference_revokes_plan_and_reissue(tmp_path: Path) -> None:
    world = _world(tmp_path)
    try:
        with world._lock:
            options = world.get_recovery_options("blocked-run")
            first = options["options"][0]
            world.stop_reference()
            result = world.execute_recovery_option(
                options["plan_id"], first["option_id"], "blocked-run"
            )
            again = world.get_recovery_options("blocked-run")
        assert result["status"] == "RECOVERY_REVOKED", result
        assert again.get("supported") is False, again
        assert again.get("reason") == "recovery_revoked", again
        assert world.get_pose()["x"] == pytest.approx(1.0)
    finally:
        world.stop()


def test_r2_backend_cleanup_preserves_blocked_recovery(tmp_path: Path) -> None:
    world = _world(tmp_path)
    try:
        with world._lock:
            options = world.get_recovery_options("blocked-run")
            first = options["options"][0]
            world.stop_reference(cleanup=True)
            executed = world.execute_recovery_option(
                options["plan_id"], first["option_id"], "blocked-run"
            )
        assert executed["status"] in ("COMPLETED", "PARTIAL"), executed
    finally:
        world.stop()


def test_r2_explicit_stop_does_not_block_new_task() -> None:
    world = ReworkWorld()
    world.block_action = True
    skill = _skill(
        world,
        ["move forward 25cm", "stop", "move forward 25cm", "stop"],
    )
    try:
        skill.navigate_with_vln("first")
        _wait_idle(skill)
        first_status = json.loads(skill.get_vln_status())
        assert first_status["termination_reason"] == "BLOCKED"
        skill.stop_vln()

        skill.navigate_with_vln("second")
        _wait_idle(skill)
        second_status = json.loads(skill.get_vln_status())
        assert second_status["run_id"] != first_status["run_id"]
        assert second_status["state"] == "COMPLETED", second_status
    finally:
        skill.stop()


def test_r2_stop_during_recovery_prevents_unauthorized_new_actions(
    tmp_path: Path,
) -> None:
    world = _world(tmp_path)
    entered = threading.Event()
    proceed = threading.Event()
    real_execute_action = world.execute_action
    action_calls: list[int] = []

    def controlled_execute_action(*args: Any, **kwargs: Any) -> dict[str, Any]:
        action_calls.append(1)
        entered.set()
        assert proceed.wait(timeout=3.0)
        return real_execute_action(*args, **kwargs)

    world.execute_action = controlled_execute_action  # type: ignore[method-assign]
    try:
        result_holder: list[dict[str, Any]] = []

        def run_execute() -> None:
            # Keep plan fetch + execute atomic with respect to passive capture
            # ticks so the action reaches the stop-vs-consumption barrier.
            with world._lock:
                options = world.get_recovery_options("blocked-run")
                first = options["options"][0]
                result_holder.append(world.execute_recovery_option(
                    options["plan_id"], first["option_id"], "blocked-run"
                ))

        worker = threading.Thread(target=run_execute, daemon=True)
        worker.start()
        assert entered.wait(timeout=2.0)
        revoked = threading.Event()

        def run_stop() -> None:
            world.revoke_recovery("blocked-run")
            revoked.set()

        stopper = threading.Thread(target=run_stop, daemon=True)
        stopper.start()
        assert revoked.wait(timeout=2.0)
        proceed.set()
        worker.join(timeout=5.0)
        stopper.join(timeout=5.0)
        assert not worker.is_alive()
        assert result_holder
        assert result_holder[0].get("status") != "COMPLETED", result_holder[0]
        # The in-flight action may have completed once, but no second action
        # may run after the stop revocation.
        assert len(action_calls) == 1
    finally:
        proceed.set()
        world.stop()


# ---------------------------------------------------------------------------
# R3/R4 — truthful stop acknowledgement and token-scoped release proof
# ---------------------------------------------------------------------------


def test_r3_backend_ack_false_returns_not_confirmed() -> None:
    world = ReworkWorld()
    world.block = True
    world.stop_ack = False
    cap = FakeCapabilityServer(held={"tok-1"})
    skill = _skill(
        world,
        ["move forward 25cm", "stop"],
        cap_server=cap,
        stop_timeout_s=0.1,
    )
    try:
        skill.navigate_with_vln(
            "walk", _mcp_context={"acquire_token": "tok-1", "meta": {}}
        )
        assert world.entered.wait(timeout=2.0)
        stopped = json.loads(skill.stop_vln())
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["backend_stop_requested"] is True
        assert stopped["backend_stop_ack"] is False
        assert stopped["background_loop_exited"] is True
        assert stopped["motion_authority_released"] is False
        assert "ack" not in stopped.get("note", "").lower() or (
            "not acknowledged" in stopped.get("note", "").lower()
        )
    finally:
        world.release.set()
        skill.stop()


def test_r3_backend_stop_exception_returns_not_confirmed() -> None:
    world = ReworkWorld()
    world.block = True
    world.stop_raises = True
    skill = _skill(world, ["move forward 25cm", "stop"])
    try:
        skill.navigate_with_vln("walk")
        assert world.entered.wait(timeout=2.0)
        stopped = json.loads(skill.stop_vln())
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["backend_stop_requested"] is False
        assert stopped["backend_stop_ack"] is False
        assert stopped["motion_authority_released"] is False
    finally:
        world.release.set()
        skill.stop()


def test_r3_background_loop_timeout_returns_not_confirmed() -> None:
    world = ReworkWorld()
    world.block = True
    world.release_on_stop = False
    skill = _skill(
        world,
        ["move forward 25cm", "stop"],
        stop_timeout_s=0.1,
    )
    try:
        skill.navigate_with_vln("walk")
        assert world.entered.wait(timeout=2.0)
        stopped = json.loads(skill.stop_vln())
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["background_loop_exited"] is False
        assert stopped["motion_authority_released"] is False
        assert stopped["background_thread_alive"] is True
    finally:
        world.release.set()
        skill.stop()


def test_r3_normal_stop_confirmed_and_repeat_is_idle() -> None:
    world = ReworkWorld()
    world.block = True
    cap = FakeCapabilityServer(held={"tok-1"})
    world.release_on_stop = True
    original_stop = world.stop_reference

    def stop_and_release(
        cleanup: bool = False, run_id: str | None = None
    ) -> dict[str, Any]:
        cap.release("tok-1")
        return original_stop(cleanup=cleanup, run_id=run_id)

    world.stop_reference = stop_and_release  # type: ignore[method-assign]
    skill = _skill(world, ["move forward 25cm", "stop"], cap_server=cap)
    try:
        skill.navigate_with_vln(
            "walk", _mcp_context={"acquire_token": "tok-1", "meta": {}}
        )
        assert world.entered.wait(timeout=2.0)
        stopped = json.loads(skill.stop_vln())
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["cancel_requested"] is True
        assert stopped["backend_stop_requested"] is True
        assert stopped["backend_stop_ack"] is True
        assert stopped["background_loop_exited"] is True
        assert stopped["motion_authority_released"] is True
        assert stopped["motion_authority_release_status"] == "confirmed"
        assert stopped["physical_rest"] == "NOT_APPLICABLE"
        repeated = json.loads(skill.stop_vln())
        assert repeated["status"] == "NO_ACTIVE_TASK", repeated
        assert repeated["motion_authority_released"] is not True
    finally:
        world.release.set()
        skill.stop()


def test_r3_no_active_task_stop_does_not_claim_release() -> None:
    world = ReworkWorld()
    skill = _skill(world, ["stop"])
    try:
        stopped = json.loads(skill.stop_vln())
        assert stopped["status"] == "NO_ACTIVE_TASK", stopped
        assert stopped["motion_authority_released"] is not True
        assert stopped["background_loop_exited"] is True
    finally:
        skill.stop()


def test_r4_direct_fixture_stop_does_not_claim_unverifiable_release() -> None:
    world = ReworkWorld()
    world.block = True
    skill = _skill(world, ["move forward 25cm", "stop"])
    try:
        skill.navigate_with_vln("walk")  # direct call: no acquire_token
        assert world.entered.wait(timeout=2.0)
        stopped = json.loads(skill.stop_vln())
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["motion_authority_released"] is False
        assert stopped["motion_authority_release_status"] in (
            "unknown", "not_confirmed"
        )
    finally:
        world.release.set()
        skill.stop()


def test_r4_stop_not_confirmed_when_holder_token_still_held() -> None:
    world = ReworkWorld()
    world.block = True
    cap = FakeCapabilityServer(held={"tok-1"})  # stop frame never releases it
    skill = _skill(
        world,
        ["move forward 25cm", "stop"],
        cap_server=cap,
        stop_timeout_s=0.1,
    )
    try:
        skill.navigate_with_vln(
            "walk", _mcp_context={"acquire_token": "tok-1", "meta": {}}
        )
        assert world.entered.wait(timeout=2.0)
        stopped = json.loads(skill.stop_vln())
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["motion_authority_released"] is False
        assert stopped["motion_authority_release_status"] == "not_released"
    finally:
        world.release.set()
        skill.stop()


def test_r4_stop_waits_for_confirmed_release_when_frame_delayed() -> None:
    world = ReworkWorld()
    world.block = True
    cap = FakeCapabilityServer(held={"tok-1"})
    timer: threading.Timer | None = None

    def schedule_release(
        cleanup: bool = False, run_id: str | None = None
    ) -> dict[str, Any]:
        nonlocal timer
        world.release.set()
        timer = threading.Timer(0.05, cap.release, args=("tok-1",))
        timer.start()
        return {
            "stop_requested": True,
            "stop_ack": {"status": "reference_stop_recorded"},
            "measured_rest": False,
            "measured_rest_status": "NOT_APPLICABLE",
            "physical_success": False,
        }

    world.stop_reference = schedule_release  # type: ignore[method-assign]
    skill = _skill(
        world,
        ["move forward 25cm", "stop"],
        cap_server=cap,
        stop_timeout_s=1.0,
    )
    try:
        skill.navigate_with_vln(
            "walk", _mcp_context={"acquire_token": "tok-1", "meta": {}}
        )
        assert world.entered.wait(timeout=2.0)
        stopped = json.loads(skill.stop_vln())
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True
        assert stopped["motion_authority_release_status"] == "confirmed"
    finally:
        if timer is not None:
            timer.cancel()
        world.release.set()
        skill.stop()


def test_r4_capability_registry_token_scoped_state() -> None:
    registry = CapabilityRegistry()
    assert registry.acquire(["movement"], tool_name="navigate_with_vln", token="tok-a") is None
    assert registry.holds("movement", "tok-a") is True
    assert registry.holds("movement", "tok-old") is False
    # Same-tool takeover replaces the token; old token cannot release the new one.
    assert registry.acquire(["movement"], tool_name="navigate_with_vln", token="tok-b") is None
    assert registry.release_by_token("tok-a") == []
    assert registry.holds("movement", "tok-b") is True
    assert registry.release_by_token("tok-b") == ["movement"]
    assert registry.holds("movement", "tok-b") is False
    assert registry.release_by_token("tok-b") == []


# ---------------------------------------------------------------------------
# R6 — observation fail-closed
# ---------------------------------------------------------------------------


def test_r6_capture_none_fails_closed() -> None:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=2,
        observation_timeout_s=0.05,
    )
    skill._latest_image = _image()
    skill._latest_image.ts = 0.0
    try:
        with pytest.raises(ReferenceObservationUnavailable):
            skill._require_fresh_observation({"status": "PARTIAL", "capture": None})
    finally:
        skill.stop()


def test_r6_missing_timestamp_fails_closed() -> None:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=2,
        observation_timeout_s=0.05,
    )
    skill._latest_image = _image()
    skill._latest_image.ts = time.time()
    try:
        with pytest.raises(ReferenceObservationUnavailable):
            skill._require_fresh_observation(
                {"status": "COMPLETED", "capture": {"capture_id": "cap-no-ts"}}
            )
    finally:
        skill.stop()


@pytest.mark.parametrize("bad_ts", [float("nan"), float("inf"), -1.0, "not-a-number", True])
def test_r6_invalid_timestamp_fails_closed(bad_ts: Any) -> None:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=2,
        observation_timeout_s=0.05,
    )
    skill._latest_image = _image()
    skill._latest_image.ts = time.time()
    try:
        with pytest.raises(ReferenceObservationUnavailable):
            skill._require_fresh_observation({
                "status": "COMPLETED",
                "capture": {"capture_id": "cap-bad-ts", "captured_at": bad_ts},
            })
    finally:
        skill.stop()


def test_r6_preaction_frame_only_times_out() -> None:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=2,
        observation_timeout_s=0.05,
    )
    skill._latest_image = _image()
    skill._latest_image.ts = 100.0
    try:
        with pytest.raises(ReferenceObservationUnavailable):
            skill._require_fresh_observation({
                "status": "COMPLETED",
                "capture": {"capture_id": "cap-new", "captured_at": 101.0},
            })
    finally:
        skill.stop()


def test_r6_valid_new_frame_passes() -> None:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=2,
        observation_timeout_s=0.05,
    )
    skill._latest_image = _image()
    skill._latest_image.ts = 200.0
    try:
        skill._require_fresh_observation({
            "status": "COMPLETED",
            "capture": {"capture_id": "cap-ok", "captured_at": 199.0},
        })
    finally:
        skill.stop()


def test_r6_partial_capture_failure_terminates_run_without_next_inference(
    tmp_path: Path,
) -> None:
    world = ReworkWorld()
    # Simulate motion applied then capture failure: status PARTIAL, capture None.
    def partial_execute(*args: Any, **kwargs: Any) -> dict[str, Any]:
        world.calls.append(args)
        world.entered.set()
        world.pose["x"] += 0.25
        return {
            "status": "PARTIAL",
            "final_pose": dict(world.pose),
            "capture": None,
            "capture_id": None,
            "error": "capture_failed: RuntimeError: no frame",
            "physical_success": False,
        }

    world.execute_action = partial_execute  # type: ignore[method-assign]
    skill = _skill(world, ["move forward 25cm", "move forward 25cm"])
    inference_calls = 0
    original_chat = skill._chat

    def counting_chat(client: Any, messages: Any) -> str:
        nonlocal inference_calls
        inference_calls += 1
        return original_chat(client, messages)

    skill._chat = counting_chat  # type: ignore[method-assign]
    try:
        skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "FAILED", status
        assert status["termination_reason"] == "SENSOR_UNAVAILABLE", status
        assert inference_calls == 1
        assert len(world.calls) == 1
        # The achieved motion is preserved, not rewritten as not executed.
        assert world.pose["x"] == pytest.approx(0.25)
    finally:
        skill.stop()


def test_r6_recovery_partial_final_capture_failure_not_stale_success(
    tmp_path: Path,
) -> None:
    world = _world(tmp_path)
    try:
        with world._lock:
            options = world.get_recovery_options("blocked-run")
            first = options["options"][0]

        original_capture = world._capture_once
        calls = {"n": 0}

        def failing_capture() -> dict[str, Any]:
            calls["n"] += 1
            raise RuntimeError("post-motion capture failed")

        world._capture_once = failing_capture  # type: ignore[method-assign]
        try:
            with world._lock:
                result = world.execute_recovery_option(
                    options["plan_id"], first["option_id"], "blocked-run"
                )
        finally:
            world._capture_once = original_capture  # type: ignore[method-assign]
        assert result["status"] == "PARTIAL", result
        assert result["capture"] is None, result
        assert result["capture_id"] is None, result
        assert result["final_pose"] != options["pose"]
        assert result.get("error")
    finally:
        world.stop()


def test_r1_continuous_capture_invalidates_existing_plan(tmp_path: Path) -> None:
    world = _world(tmp_path, capture_hz=50.0)
    try:
        with world._lock:
            options = world.get_recovery_options("blocked-run")
        plan_observation = options["observation_id"]
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            latest = world.get_world_status()["last_capture_id"]
            if latest != plan_observation:
                break
            time.sleep(0.01)
        else:
            raise AssertionError("continuous capture did not advance observation identity")
        first = options["options"][0]
        stale = world.execute_recovery_option(
            options["plan_id"], first["option_id"], "blocked-run"
        )
        assert stale["status"] == "STALE_OBSERVATION", stale
        assert stale["current_observation_id"] != plan_observation
    finally:
        world.stop()


def test_duplicate_start_is_refused_while_task_active() -> None:
    world = ReworkWorld()
    world.block = True
    skill = _skill(world, ["move forward 25cm", "stop"])
    try:
        first = skill.navigate_with_vln("first")
        assert world.entered.wait(timeout=2.0)
        second = skill.navigate_with_vln("second")
        assert "already in progress" in second, second
        assert len(world.calls) == 1
        skill.stop_vln()
        world.release.set()
        _wait_idle(skill)
        assert first.startswith("Started navigate_with_vln")
    finally:
        world.release.set()
        skill.stop()


def test_r6_capture_metadata_present_but_frame_never_published_fails_run() -> None:
    world = ReworkWorld()

    def execute_without_publish(*args: Any, **kwargs: Any) -> dict[str, Any]:
        world.calls.append(args)
        world.entered.set()
        world.pose["x"] += 0.25
        # Valid-shaped capture metadata, but deliberately no color_image frame
        # is published: the skill must time out and terminate the run.
        capture = {
            "capture_id": "cap-never-published",
            "captured_at": time.time(),
            "pose": dict(world.pose),
        }
        return {
            "status": "COMPLETED",
            "final_pose": dict(world.pose),
            "capture": capture,
            "capture_id": capture["capture_id"],
            "physical_success": False,
        }

    world.execute_action = execute_without_publish  # type: ignore[method-assign]
    skill = _skill(
        world,
        ["move forward 25cm", "stop"],
        observation_timeout_s=0.05,
    )
    calls = 0
    original_chat = skill._chat

    def counting_chat(client: Any, messages: Any) -> str:
        nonlocal calls
        calls += 1
        return original_chat(client, messages)

    skill._chat = counting_chat  # type: ignore[method-assign]
    try:
        skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "FAILED", status
        assert status["termination_reason"] == "SENSOR_UNAVAILABLE", status
        assert calls == 1
        assert len(world.calls) == 1
        assert world.pose["x"] == pytest.approx(0.25)
    finally:
        skill.stop()


def test_r6_recovery_skill_partial_final_capture_failure_returns_error() -> None:
    world = ReworkWorld()
    world.block_action = True
    skill = _skill(world, ["move forward 25cm", "stop"])
    try:
        skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        options = json.loads(skill.get_vln_recovery_options(status["run_id"]))
        assert options.get("supported") is True

        def partial_recovery(plan_id: str, option_id: str, run_id: str) -> dict[str, Any]:
            world.recovery_execs.append((plan_id, option_id, run_id))
            world.pose["x"] += 0.25
            return {
                "status": "PARTIAL",
                "plan_id": plan_id,
                "option_id": option_id,
                "run_id": run_id,
                "final_pose": dict(world.pose),
                "capture": None,
                "capture_id": None,
                "error": "capture_failed: post-motion capture missing",
                "physical_success": False,
            }

        world.execute_recovery_option = partial_recovery  # type: ignore[method-assign]
        result = json.loads(skill.execute_vln_recovery_option(
            options["options"][0]["option_id"],
            options["plan_id"],
            status["run_id"],
        ))
        assert result.get("error") == "observation_not_fresh", result
        assert result.get("status") == "OBSERVATION_UNAVAILABLE", result
        assert result["result"]["status"] == "PARTIAL"
        assert result["result"]["capture"] is None
        assert world.pose["x"] == pytest.approx(0.25)
    finally:
        skill.stop()
