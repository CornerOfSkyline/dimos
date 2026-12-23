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

"""M3-05-REWORK-02 RR2-B/RR3/RR4 tests."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np
from PIL import Image as PILImage
import pytest

from dimos.agents import annotation  # noqa: F401  (skill context import side effect)
from dimos.agents.mcp import tool_stream
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.navigation.experimental.native_vln.reference_world import ReferenceWorld
from dimos.navigation.experimental.native_vln.skill import NativeVlnSkill


class _NoopTransport:
    def __init__(self, topic: str) -> None:
        self.topic = topic

    def start(self) -> None:
        pass

    def publish(self, frame: dict[str, Any]) -> None:
        pass

    def stop(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _noop_tool_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        tool_stream, "make_transport", lambda topic: _NoopTransport(topic)
    )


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


def _wait_idle(skill: NativeVlnSkill, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = skill._runtime.snapshot()
        state = snapshot.state if snapshot is not None else None
        if state not in ("RUNNING", "STOPPING") and not skill._running.is_set():
            return
        time.sleep(0.01)
    raise AssertionError("VLN task did not become idle")


# ---------------------------------------------------------------------------
# RR2-B — lifecycle binding tests
# ---------------------------------------------------------------------------


class _LifecycleRaceWorld:
    def __init__(self) -> None:
        self.pose = {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}
        self.calls: list[tuple[Any, ...]] = []
        self.block_action = True
        self.stop_ack = True
        self.revoked: list[str | None] = []
        self.color_image = _FakeStream()
        self._capture_index = 0

    def _capture(
        self, run_id: str, turn_id: int, action_index: int
    ) -> dict[str, Any]:
        self._capture_index += 1
        ts = time.time()
        capture = {
            "capture_id": f"race-cap-{self._capture_index}",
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


def _race_skill(world: _LifecycleRaceWorld, answers: list[str]) -> NativeVlnSkill:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=5,
        observation_settle_s=0.0,
        stop_timeout_s=1.0,
    )
    skill.reference_world = world  # type: ignore[assignment]
    skill._on_color_image(_image())
    skill._latest_odom = _pose()
    world.color_image.subscribe(skill._on_color_image)
    iterator = iter(answers)
    skill._chat = lambda client, messages: next(iterator)  # type: ignore[method-assign]
    return skill


def test_rr2_idle_stop_target_does_not_revoke_newly_started_task(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _LifecycleRaceWorld()
    skill = _race_skill(world, ["move forward 25cm", "stop"])
    try:
        assert "Started" in skill.navigate_with_vln("old")
        _wait_idle(skill)
        old_status = json.loads(skill.get_vln_status())
        assert old_status["termination_reason"] == "BLOCKED"
        old_run = old_status["run_id"]

        capture_event = threading.Event()
        proceed = threading.Event()
        captured_args: list[tuple[Any, ...]] = []
        original = skill._revoke_recovery_for_explicit_stop

        def gated(*args: Any, **kwargs: Any) -> None:
            captured_args.append(args)
            capture_event.set()
            assert proceed.wait(timeout=5.0)
            return original(*args, **kwargs)

        skill._revoke_recovery_for_explicit_stop = gated  # type: ignore[method-assign]
        result: dict[str, Any] = {}

        def run_stop() -> None:
            result["value"] = skill.stop_vln()

        stopper = threading.Thread(target=run_stop, daemon=True)
        stopper.start()
        assert capture_event.wait(timeout=2.0)
        # The old stop captured its target identity before this new task starts.
        new_started = skill.navigate_with_vln("new")
        assert "Started" in new_started, new_started
        _wait_idle(skill)
        new_status = json.loads(skill.get_vln_status())
        new_run = new_status["run_id"]
        assert new_run != old_run
        proceed.set()
        stopper.join(timeout=5.0)
        assert not stopper.is_alive()
        assert old_run in world.revoked, world.revoked
        assert new_run not in world.revoked, world.revoked
        assert new_run not in skill._revoked_recovery_runs
    finally:
        try:
            skill._revoke_recovery_for_explicit_stop = (  # type: ignore[method-assign]
                original  # type: ignore[possibly-undefined]
            )
        except UnboundLocalError:
            pass
        skill.stop()


# ---------------------------------------------------------------------------
# RR3 — strict backend acknowledgement
# ---------------------------------------------------------------------------


class _CapabilityServer:
    def __init__(self, held: str | None = None) -> None:
        self.held = held

    def capability_held_by_token(self, capability: str, token: str) -> bool:
        return self.held == token

    def release(self, token: str) -> None:
        if self.held == token:
            self.held = None


class _StopWorld:
    def __init__(
        self,
        stop_result: dict[str, Any] | None = None,
        stop_raises: Exception | None = None,
    ) -> None:
        self.pose = {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}
        self.calls: list[tuple[Any, ...]] = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self.stop_result = stop_result
        self.stop_raises = stop_raises
        self.stops = 0
        self.stop_cleanup_args: list[bool] = []
        self.stop_run_ids: list[str | None] = []
        self.revoked: list[str | None] = []
        self.on_stop: Any = None
        self.color_image = _FakeStream()
        self._capture_index = 0

    def _capture(
        self, run_id: str, turn_id: int, action_index: int
    ) -> dict[str, Any]:
        self._capture_index += 1
        ts = time.time()
        capture = {
            "capture_id": f"stop-cap-{self._capture_index}",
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
        self.stop_run_ids.append(run_id)
        self.release.set()
        if self.on_stop is not None:
            self.on_stop()
        if self.stop_raises is not None:
            raise self.stop_raises
        if self.stop_result is not None:
            return self.stop_result
        return {
            "stop_requested": True,
            "stop_ack": {"status": "reference_stop_recorded"},
            "measured_rest": False,
            "measured_rest_status": "NOT_APPLICABLE",
            "physical_success": False,
        }

    def revoke_recovery(self, run_id: str | None = None) -> dict[str, Any]:
        self.revoked.append(run_id)
        return {
            "revoked": [run_id] if run_id else [],
            "physical_success": False,
        }


def _stop_skill(
    world: _StopWorld | None,
    cap: _CapabilityServer | None,
    *,
    token: str = "tok-rr3",
    answers: list[str] | None = None,
) -> NativeVlnSkill:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=5,
        observation_settle_s=0.0,
        stop_timeout_s=0.2,
    )
    if world is not None:
        skill.reference_world = world  # type: ignore[assignment]
        world.color_image.subscribe(skill._on_color_image)
    if cap is not None:
        skill._mcp_server = cap  # type: ignore[assignment]
    skill._on_color_image(_image())
    skill._latest_odom = _pose()
    iterator = iter(answers or ["move forward 25cm", "stop"])
    skill._chat = lambda client, messages: next(iterator)  # type: ignore[method-assign]
    return skill


def _start_blocked(skill: NativeVlnSkill, world: _StopWorld, token: str) -> None:
    started = skill.navigate_with_vln(
        "walk", _mcp_context={"acquire_token": token, "meta": {}}
    )
    assert "Started" in started, started
    assert world.entered.wait(timeout=2.0)


def _stop_via_skill(skill: NativeVlnSkill) -> dict[str, Any]:
    value = json.loads(skill.stop_vln())
    assert isinstance(value, dict)
    return value


def test_rr3_reference_request_true_ack_false_not_confirmed() -> None:
    world = _StopWorld(stop_result={
        "stop_requested": True,
        "stop_ack": False,
        "measured_rest": False,
        "measured_rest_status": "NOT_APPLICABLE",
        "physical_success": False,
    })
    cap = _CapabilityServer("tok-rr3")
    world.on_stop = lambda: cap.release("tok-rr3")
    skill = _stop_skill(world, cap)
    try:
        _start_blocked(skill, world, "tok-rr3")
        stopped = _stop_via_skill(skill)
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["backend_stop_requested"] is True
        assert stopped["backend_stop_ack"] is False, stopped
    finally:
        world.release.set()
        skill.stop()


def test_rr3_reference_missing_ack_not_confirmed() -> None:
    world = _StopWorld(stop_result={"stop_requested": True})
    cap = _CapabilityServer("tok-rr3")
    world.on_stop = lambda: cap.release("tok-rr3")
    skill = _stop_skill(world, cap)
    try:
        _start_blocked(skill, world, "tok-rr3")
        stopped = _stop_via_skill(skill)
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["backend_stop_ack"] is False, stopped
    finally:
        world.release.set()
        skill.stop()


@pytest.mark.parametrize(
    "bad_ack",
    [None, False, "reference_stop_recorded", {}, {"status": "wrong"}],
)
def test_rr3_reference_malformed_ack_not_confirmed(bad_ack: Any) -> None:
    world = _StopWorld(stop_result={
        "stop_requested": True,
        "stop_ack": bad_ack,
    })
    cap = _CapabilityServer("tok-rr3")
    world.on_stop = lambda: cap.release("tok-rr3")
    skill = _stop_skill(world, cap)
    try:
        _start_blocked(skill, world, "tok-rr3")
        stopped = _stop_via_skill(skill)
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["backend_stop_ack"] is False, stopped
    finally:
        world.release.set()
        skill.stop()


def test_rr3_reference_valid_ack_confirms_stop() -> None:
    world = _StopWorld()
    cap = _CapabilityServer("tok-rr3")
    world.on_stop = lambda: cap.release("tok-rr3")
    skill = _stop_skill(world, cap)
    try:
        _start_blocked(skill, world, "tok-rr3")
        stopped = _stop_via_skill(skill)
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["backend_stop_requested"] is True
        assert stopped["backend_stop_ack"] is True
        assert stopped["motion_authority_released"] is True
        assert stopped["physical_rest"] == "NOT_APPLICABLE"
    finally:
        world.release.set()
        skill.stop()


class _FakeNavigation:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls = 0
        self.release: threading.Event | None = None

    def cancel_goal(self) -> Any:
        self.calls += 1
        if self.release is not None:
            self.release.set()
        return self.result


def _planner_skill(
    cancel_result: Any, monkeypatch: pytest.MonkeyPatch
) -> tuple[NativeVlnSkill, _FakeNavigation, threading.Event]:
    import dimos.navigation.experimental.active_vln.skill as active_mod

    entered = threading.Event()
    release = threading.Event()

    def fake_drive(*args: Any, **kwargs: Any) -> bool:
        entered.set()
        release.wait(timeout=5.0)
        return True

    monkeypatch.setattr(active_mod, "_pd_drive", fake_drive)
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="planner_pd",
        max_turns=5,
        observation_settle_s=0.0,
        stop_timeout_s=0.2,
    )
    nav = _FakeNavigation(cancel_result)
    nav.release = release
    skill._navigation = nav  # type: ignore[assignment]
    skill._on_color_image(_image())
    skill._latest_odom = _pose()
    iterator = iter(["move forward 25cm", "stop"])
    skill._chat = lambda client, messages: next(iterator)  # type: ignore[method-assign]
    return skill, nav, entered


def test_rr3_planner_cancel_goal_false_not_confirmed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    skill, nav, entered = _planner_skill(False, monkeypatch)
    try:
        assert "Started" in skill.navigate_with_vln("walk")
        assert entered.wait(timeout=2.0)
        stopped = _stop_via_skill(skill)
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["backend_stop_requested"] is True
        assert stopped["backend_stop_ack"] is False, stopped
        _wait_idle(skill)
    finally:
        if nav.release is not None:
            nav.release.set()
        skill.stop()


def test_rr3_planner_cancel_goal_true_acknowledged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    skill, nav, entered = _planner_skill(True, monkeypatch)
    cap = _CapabilityServer("tok-planner")
    skill._mcp_server = cap  # type: ignore[assignment]
    original_cancel = nav.cancel_goal

    def cancel_and_release() -> Any:
        outcome = original_cancel()
        cap.release("tok-planner")
        return outcome

    nav.cancel_goal = cancel_and_release  # type: ignore[method-assign]
    try:
        assert "Started" in skill.navigate_with_vln(
            "walk", _mcp_context={"acquire_token": "tok-planner", "meta": {}}
        )
        assert entered.wait(timeout=2.0)
        stopped = _stop_via_skill(skill)
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["backend_stop_requested"] is True
        assert stopped["backend_stop_ack"] is True, stopped
        assert stopped["motion_authority_released"] is True
        assert stopped["physical_rest"] == "NOT_MEASURED"
        _wait_idle(skill)
    finally:
        if nav.release is not None:
            nav.release.set()
        skill.stop()


def test_rr3_backend_unavailable_reported() -> None:
    world = _StopWorld()
    skill = _stop_skill(world, None)
    try:
        _start_blocked(skill, world, "tok-rr3")
        skill.reference_world = None  # type: ignore[assignment]
        stopped = _stop_via_skill(skill)
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["backend_stop_requested"] is False, stopped
        assert stopped["backend_stop_ack"] is False, stopped
        assert "unavailable" in stopped["note"].lower(), stopped
        world.release.set()
        _wait_idle(skill)
    finally:
        world.release.set()
        skill.stop()


def test_rr3_backend_exception_reported_truthfully() -> None:
    world = _StopWorld(stop_raises=RuntimeError("backend stop failed"))
    cap = _CapabilityServer("tok-rr3")
    world.on_stop = lambda: cap.release("tok-rr3")
    skill = _stop_skill(world, cap)
    try:
        _start_blocked(skill, world, "tok-rr3")
        stopped = _stop_via_skill(skill)
        assert stopped["status"] == "STOP_REQUESTED_NOT_CONFIRMED", stopped
        assert stopped["backend_stop_requested"] is False
        assert stopped["backend_stop_ack"] is False
        assert "backend stop failed" in stopped["note"].lower(), stopped
        _wait_idle(skill)
    finally:
        world.release.set()
        skill.stop()


# ---------------------------------------------------------------------------
# RR4 — action-associated observation freshness
# ---------------------------------------------------------------------------


class _ObservationWorld:
    def __init__(self, scripts: list[dict[str, Any]]) -> None:
        self.pose = {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}
        self.scripts = scripts
        self.calls: list[tuple[Any, ...]] = []
        self.color_image = _FakeStream()
        self.last_capture: dict[str, Any] | None = None
        self.stop_ack = True

    def execute_action(
        self,
        action_id: int,
        magnitude: float,
        unit: str,
        run_id: str = "",
        turn_id: int = 0,
        action_index: int = 0,
    ) -> dict[str, Any]:
        self.calls.append((action_id, magnitude, unit, run_id, turn_id, action_index))
        script = self.scripts[min(len(self.calls) - 1, len(self.scripts) - 1)]
        if action_id == 1:
            self.pose["x"] += magnitude / 100.0
        elif action_id == 2:
            self.pose["yaw_deg"] += magnitude
        elif action_id == 3:
            self.pose["yaw_deg"] -= magnitude
        if script.get("reuse_last_capture"):
            capture = dict(self.last_capture or {})
            capture["run_id"] = run_id
            capture["turn_id"] = turn_id
            capture["action_index"] = action_index
        else:
            ts = script.get("ts")
            if ts == "now":
                ts = time.time()
            ts = float(ts if ts is not None else time.time())
            capture = {
                "capture_id": script.get("capture_id", f"obs-cap-{len(self.calls)}"),
                "captured_at": ts,
                "pose": dict(self.pose),
                "run_id": run_id,
                "turn_id": turn_id,
                "action_index": action_index,
            }
            if script.get("publish", False):
                self.color_image.publish(_image(ts))
        if script.get("wrong_identity"):
            capture["run_id"] = "some-other-run"
        self.last_capture = capture
        return {
            "status": "COMPLETED",
            "run_id": run_id,
            "turn_id": turn_id,
            "action_index": action_index,
            "final_pose": dict(self.pose),
            "capture": capture,
            "capture_id": capture.get("capture_id"),
            "physical_success": False,
        }

    def stop_reference(
        self, cleanup: bool = False, run_id: str | None = None
    ) -> dict[str, Any]:
        return {
            "stop_requested": True,
            "stop_ack": {"status": "reference_stop_recorded"},
            "physical_success": False,
        }

    def revoke_recovery(self, run_id: str | None = None) -> dict[str, Any]:
        return {
            "revoked": [run_id] if run_id else [],
            "physical_success": False,
        }


def _observation_skill(
    world: _ObservationWorld,
    answers: list[str],
    *,
    initial_ts: float,
    observation_timeout_s: float = 0.05,
) -> tuple[NativeVlnSkill, dict[str, int]]:
    skill = NativeVlnSkill(
        base_url="http://127.0.0.1:1/v1",
        model="fake",
        motion_backend="reference",
        max_turns=5,
        observation_settle_s=0.0,
        observation_timeout_s=observation_timeout_s,
        stop_timeout_s=0.2,
    )
    skill.reference_world = world  # type: ignore[assignment]
    skill._on_color_image(_image(initial_ts))
    skill._latest_odom = _pose()
    world.color_image.subscribe(skill._on_color_image)
    iterator = iter(answers)
    counts = {"inference": 0}

    def chat(client: Any, messages: Any) -> str:
        counts["inference"] += 1
        return next(iterator)

    skill._chat = chat  # type: ignore[method-assign]
    return skill, counts


def test_rr4_same_old_image_timestamp_capture_rejected() -> None:
    world = _ObservationWorld([
        {"publish": False, "ts": 100.0, "capture_id": "old-same-ts"},
    ])
    skill, counts = _observation_skill(
        world, ["move forward 25cm", "stop"], initial_ts=100.0
    )
    try:
        assert "Started" in skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "FAILED", status
        assert status["termination_reason"] == "SENSOR_UNAVAILABLE", status
        assert counts["inference"] == 1, counts
        assert len(world.calls) == 1, world.calls
        assert world.pose["x"] == pytest.approx(0.25)
    finally:
        skill.stop()


def test_rr4_capture_older_than_action_start_rejected() -> None:
    world = _ObservationWorld([
        {"publish": False, "ts": 150.0, "capture_id": "older-than-start"},
    ])
    skill, counts = _observation_skill(
        world, ["move forward 25cm", "stop"], initial_ts=200.0
    )
    try:
        assert "Started" in skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "FAILED", status
        assert status["termination_reason"] == "SENSOR_UNAVAILABLE", status
        assert counts["inference"] == 1, counts
        assert len(world.calls) == 1, world.calls
        assert world.pose["x"] == pytest.approx(0.25)
    finally:
        skill.stop()


def test_rr4_reused_old_capture_id_without_new_frame_rejected() -> None:
    world = _ObservationWorld([
        {"publish": True, "ts": "now", "capture_id": "cap-first"},
        {"publish": False, "reuse_last_capture": True},
    ])
    skill, counts = _observation_skill(
        world,
        ["move forward 25cm, turn left 15 degrees", "stop"],
        initial_ts=time.time() - 1.0,
    )
    try:
        assert "Started" in skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "FAILED", status
        assert status["termination_reason"] == "SENSOR_UNAVAILABLE", status
        assert counts["inference"] == 1, counts
        assert len(world.calls) == 2, world.calls
        assert world.pose["x"] == pytest.approx(0.25)
        assert world.pose["yaw_deg"] == pytest.approx(15.0)
    finally:
        skill.stop()


def test_rr4_capture_metadata_without_published_frame_times_out() -> None:
    world = _ObservationWorld([
        {"publish": False, "ts": "now", "capture_id": "never-published"},
    ])
    skill, counts = _observation_skill(
        world, ["move forward 25cm", "stop"], initial_ts=time.time() - 1.0
    )
    try:
        assert "Started" in skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "FAILED", status
        assert status["termination_reason"] == "SENSOR_UNAVAILABLE", status
        assert counts["inference"] == 1, counts
        assert len(world.calls) == 1, world.calls
        assert world.pose["x"] == pytest.approx(0.25)
    finally:
        skill.stop()


def test_rr4_genuine_post_action_frame_passes() -> None:
    world = _ObservationWorld([
        {"publish": True, "ts": "now", "capture_id": "fresh-post-action"},
    ])
    skill, counts = _observation_skill(
        world, ["move forward 25cm", "stop"], initial_ts=time.time() - 1.0
    )
    try:
        assert "Started" in skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "COMPLETED", status
        assert counts["inference"] == 2, counts
        assert len(world.calls) == 1, world.calls
        assert status["last_feedback"]["capture_id"] == "fresh-post-action"
        assert world.pose["x"] == pytest.approx(0.25)
    finally:
        skill.stop()


def test_rr4_action_identity_mismatch_rejected() -> None:
    world = _ObservationWorld([
        {
            "publish": True,
            "ts": "now",
            "capture_id": "wrong-action-identity",
            "wrong_identity": True,
        },
    ])
    skill, counts = _observation_skill(
        world, ["move forward 25cm", "stop"], initial_ts=time.time() - 1.0
    )
    try:
        assert "Started" in skill.navigate_with_vln("walk")
        _wait_idle(skill)
        status = json.loads(skill.get_vln_status())
        assert status["state"] == "FAILED", status
        assert status["termination_reason"] == "SENSOR_UNAVAILABLE", status
        assert counts["inference"] == 1, counts
        assert len(world.calls) == 1, world.calls
    finally:
        skill.stop()


def test_rr4_recovery_final_capture_failure_preserves_partial_evidence(
    tmp_path: Path,
) -> None:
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
    world = ReferenceWorld(
        offline_fixture=str(fixture),
        map_npz=str(map_path),
        capture_hz=0.1,
        image_width=8,
        image_height=8,
    )
    world.start()
    try:
        with world._lock:
            options = world.get_recovery_options("blocked-run")
            option = next(
                item for item in options["options"] if len(item["actions"]) >= 2
            )
        original_capture = world._capture_once

        def fail_final_capture() -> dict[str, Any]:
            raise RuntimeError("post-motion capture failed")

        world._capture_once = fail_final_capture  # type: ignore[method-assign]
        try:
            with world._lock:
                result = world.execute_recovery_option(
                    options["plan_id"], option["option_id"], "blocked-run"
                )
        finally:
            world._capture_once = original_capture  # type: ignore[method-assign]
        assert result["status"] == "PARTIAL", result
        assert result["last_action_status"] == "PARTIAL", result
        assert result["capture"] is None
        assert result["capture_id"] is None
        assert "capture_failed" in (result["error"] or ""), result
        assert len(result["executed_actions"]) == 1
        assert result["executed_actions"][0]["status"] == "PARTIAL"
        assert result["final_pose"] != options["pose"]
    finally:
        world.stop()
