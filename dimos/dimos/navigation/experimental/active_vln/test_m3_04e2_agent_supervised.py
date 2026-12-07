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

"""M3-04E2 CPU-only tests: prefix-safe execution, feedback, supervisor,
Agent skill facade, offline supervised session and regressions."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from dimos.navigation.experimental.active_vln.execution_feedback import (
    ExecutionFeedback,
    feedback_schema,
)
from dimos.navigation.experimental.active_vln.flash_motion import (
    GridCollisionMap,
    Pose2D,
)
from dimos.navigation.experimental.active_vln.navigation_task_supervisor import (
    ADMITTED,
    EXECUTING,
    FAILED,
    GOAL_VERIFYING,
    NavigationTaskSupervisor,
    RECOVERING,
    REPLANNING,
    RUNNING,
    STOPPED,
    STOPPING,
    SUCCEEDED,
    SupervisorConfig,
    WAITING_FOR_OBSERVATION,
    WAITING_FOR_POLICY,
)
from dimos.navigation.experimental.active_vln.navigation_task_supervisor_skill import (
    NavigationTaskSupervisorSkill,
)
from dimos.navigation.experimental.active_vln.prefix_safe_execution import (
    PrefixSafeConfig,
    PrefixSafeReferenceExecutor,
)
from dimos.navigation.experimental.active_vln.supervised_vln_session import (
    SupervisedVlnSession,
)
from dimos.navigation.experimental.vln_task import VlnTaskRuntime

FWD25 = {"action_id": 1, "action_type": "forward",
         "magnitude": 25.0, "unit": "cm"}
FWD75 = {"action_id": 1, "action_type": "forward",
         "magnitude": 75.0, "unit": "cm"}
LEFT15 = {"action_id": 2, "action_type": "left",
          "magnitude": 15.0, "unit": "deg"}
STOP = {"action_id": 0, "action_type": "stop",
        "magnitude": 0.0, "unit": "none"}


def _root() -> Path:
    for parent in [Path(__file__).resolve(), *Path(__file__).resolve().parents]:
        if (parent / "artifacts" / "vln_m3").is_dir():
            return parent
    raise RuntimeError("repository root not found")


def _map() -> dict:
    path = (_root() / "artifacts/vln_m3/m3_04e_task30_closed_loop/"
            "runs/run_01/isaac/map/collision_map_1.npz")
    with np.load(path) as z:
        return {
            "obstacle": z["obstacle"], "support": z["support"],
            "origin": tuple(float(v) for v in z["origin"]),
            "resolution": float(z["resolution"]),
            "footprint": tuple(float(v) for v in z["footprint"]),
        }


def _grid() -> GridCollisionMap:
    m = _map()
    return GridCollisionMap(
        m["obstacle"], m["support"], m["origin"], m["resolution"],
        m["footprint"], margin_m=0.01)


def _start_pose() -> Pose2D:
    return Pose2D(1.9108590863137134, 2.091354079448702,
                  math.radians(175.4597))


class FakeSurface:
    def __init__(self, pose: Pose2D, *, stale_capture: bool = False) -> None:
        self.pose = pose
        self.grid = _grid()
        self.stale_capture = stale_capture
        self.seq = 0
        self.calls: list[str] = []

    def get_pose(self) -> Pose2D:
        return self.pose

    def set_pose(self, pose: Pose2D) -> None:
        self.calls.append("set_pose")
        self.pose = pose

    def render_capture(self) -> dict[str, Any]:
        self.calls.append("capture")
        self.seq += 1
        cid = "same" if self.stale_capture else f"cap-{self.seq}"
        return {"capture_id": cid, "sha256": cid, "path": ""}

    @property
    def collision_map(self) -> GridCollisionMap:
        return self.grid


def _run_prefix(actions: list[dict], *, surface: FakeSurface | None = None,
                freshness=None, max_primitives: int = 45):
    surface = surface or FakeSurface(_start_pose())
    executor = PrefixSafeReferenceExecutor(
        surface, config=PrefixSafeConfig(
            freshness=freshness, max_primitives=max_primitives))
    result = executor.execute(
        actions, run_id="r1", action_chunk_id="chunk-1",
        map_revision="map-1", observation_id="obs-1")
    return result, surface


def test_prefix_safe_forward_completed_turn_blocked_rest_skipped() -> None:
    result, surface = _run_prefix([FWD25, LEFT15, FWD25])
    assert result.status == "BLOCKED"
    assert result.physical_success is False
    assert result.mode == "FLASH_REFERENCE"
    assert len(result.requested_actions) == 3
    assert len(result.executed_actions) == 1
    assert result.executed_actions[0]["action_id"] == 1
    assert result.executed_actions[0]["magnitude"] == 25.0
    assert result.blocked_action is not None
    assert result.blocked_action["action_index"] == 1
    assert result.blocked_action["action"]["action_type"] == "left"
    assert result.blocked_action["reason"] == "occupied_footprint"
    assert len(result.skipped_actions) == 1
    assert result.skipped_actions[0]["magnitude"] == 25.0
    assert result.collision_reason == "occupied_footprint"
    assert result.stop_request is True
    assert result.measured_rest is False
    assert result.partial_completion is True
    assert result.chunk_completed is False
    assert abs(result.final_pose["x"] - 1.661644) < 1e-5
    assert abs(result.final_pose["y"] - 2.111144) < 1e-5
    assert abs(result.final_pose["yaw_deg"] - 175.4597) < 1e-3
    # No partial turn: the blocked turn did not change the yaw.
    assert abs(result.final_pose["yaw_deg"] -
               result.initial_pose["yaw_deg"]) < 1e-9
    assert surface.calls.count("set_pose") == 1


def test_m3_04e_original_chunk_fixture_regression() -> None:
    """The real M3-04E chunk_02 is the regression fixture."""
    import json
    chunk_path = (_root() / "artifacts/vln_m3/m3_04e_task30_closed_loop/"
                  "runs/run_01/actions/chunk_02.json")
    chunk = json.loads(chunk_path.read_text())
    actions = chunk["execution_actions"]
    assert [a["action_type"] for a in actions] == ["forward", "left",
                                                   "forward"]
    result, _ = _run_prefix(actions)
    assert result.status == "BLOCKED"
    assert len(result.executed_actions) == 1
    assert result.executed_actions[0]["magnitude"] == 25.0
    assert result.blocked_action["action_index"] == 1
    assert result.blocked_action["action"]["action_type"] == "left"
    assert result.blocked_action["reason"] == "occupied_footprint"
    assert len(result.skipped_actions) == 1
    assert result.skipped_actions[0]["magnitude"] == 25.0
    assert result.physical_success is False
    assert result.final_pose["yaw_deg"] == pytest.approx(
        result.initial_pose["yaw_deg"], abs=1e-9)


def test_prefix_safe_stop_action_completes_chunk() -> None:
    result, _ = _run_prefix([FWD25, STOP])
    assert result.status == "STOPPED"
    assert len(result.executed_actions) == 2
    assert result.blocked_action is None
    assert result.skipped_actions == []
    assert result.chunk_completed is True
    assert result.partial_completion is False
    assert result.stop_request is True
    assert result.stop_ack is None
    assert result.measured_rest is False
    assert result.physical_success is False


def test_prefix_safe_stale_map_aborts_before_motion() -> None:
    surface = FakeSurface(_start_pose())
    result, _ = _run_prefix(
        [FWD25, LEFT15, FWD25], surface=surface,
        freshness=lambda: ("map-2", "obs-1"))
    assert result.status == "STALE"
    assert result.executed_actions == []
    assert len(result.skipped_actions) == 3
    assert "stale_map" in (result.error or "")
    assert surface.calls.count("set_pose") == 0


def test_prefix_safe_stale_capture_rejected() -> None:
    surface = FakeSurface(_start_pose(), stale_capture=True)
    result, _ = _run_prefix([FWD25, FWD25], surface=surface)
    assert result.status == "STALE"
    assert len(result.executed_actions) == 1
    assert result.blocked_action is not None
    assert result.blocked_action["action_index"] == 1
    assert "capture" in (result.error or "")


def test_prefix_safe_cancel_and_deadline_before_motion() -> None:
    import threading
    import time
    surface = FakeSurface(_start_pose())
    executor = PrefixSafeReferenceExecutor(
        surface, config=PrefixSafeConfig())
    cancel = threading.Event()
    cancel.set()
    cancelled = executor.execute(
        [FWD25, LEFT15], run_id="r", action_chunk_id="c",
        map_revision="m", observation_id="o", cancel=cancel)
    assert cancelled.status == "CANCELLED"
    assert cancelled.executed_actions == []
    assert len(cancelled.skipped_actions) == 2
    assert cancelled.stop_request is True
    assert surface.calls.count("set_pose") == 0
    timed_out = executor.execute(
        [FWD25], run_id="r", action_chunk_id="c",
        map_revision="m", observation_id="o",
        deadline_monotonic=time.monotonic() - 1.0)
    assert timed_out.status == "TIMEOUT"
    assert timed_out.executed_actions == []
    assert timed_out.stop_request is True
    assert surface.calls.count("set_pose") == 0


def test_execution_feedback_partition_and_semantics() -> None:
    result, _ = _run_prefix([FWD25, LEFT15, FWD25])
    feedback = ExecutionFeedback.from_prefix_safe(result, task_id="task-1")
    assert feedback.requested_actions == result.requested_actions
    assert len(feedback.executed_actions) == 1
    assert feedback.blocked_action is not None
    assert len(feedback.skipped_actions) == 1
    assert feedback.partial_completion is True
    assert feedback.chunk_completed is False
    assert feedback.action_completed is False
    assert feedback.stop_request is True
    assert feedback.measured_rest is False
    assert feedback.physical_success is False
    assert feedback.stop_measured is False
    assert feedback.command_acknowledged is False
    assert feedback.completion_source == "measured_pose"
    data = feedback.as_dict()
    for field in ("task_id", "run_id", "action_chunk_id", "observation_id",
                  "map_revision", "initial_pose", "final_pose",
                  "requested_actions", "executed_actions", "blocked_action",
                  "skipped_actions", "execution_status", "collision_reason",
                  "stop_request", "stop_ack", "measured_rest",
                  "next_capture_id"):
        assert field in data
    schema = feedback_schema()
    assert "requested_actions" in schema["required"]
    assert schema["properties"]["physical_success"]["const"] is False


def _blocked_feedback(pose: dict[str, Any] | None = None,
                      *, action: dict[str, Any] | None = None,
                      collision: str = "occupied_footprint") -> dict[str, Any]:
    action = action or LEFT15
    return {
        "task_id": "task-1",
        "run_id": "run-1",
        "action_chunk_id": "chunk-1",
        "observation_id": "obs-1",
        "map_revision": "map-1",
        "initial_pose": {"x": 1.66, "y": 2.11, "yaw_deg": 175.46},
        "final_pose": pose or {"x": 1.66, "y": 2.11, "yaw_deg": 175.46},
        "requested_actions": [FWD25, action, FWD25],
        "executed_actions": [{**FWD25, "end_pose": {"x": 1.66, "y": 2.11}}],
        "blocked_action": {"action_index": 1, "action": action,
                           "reason": collision,
                           "pose": {"x": 1.66, "y": 2.11,
                                    "yaw_deg": 175.46}},
        "skipped_actions": [FWD25],
        "execution_status": "BLOCKED",
        "collision_reason": collision,
        "stop_request": True,
        "stop_ack": None,
        "measured_rest": False,
        "next_capture_id": "obs-2",
        "physical_success": False,
    }


def _completed_feedback(*, terminal: bool = False,
                        stop_ack: dict | None = None,
                        measured_rest: bool = False) -> dict[str, Any]:
    return {
        "task_id": "task-1",
        "run_id": "run-1",
        "action_chunk_id": "chunk-2",
        "observation_id": "obs-2",
        "map_revision": "map-1",
        "initial_pose": {"x": 1.66, "y": 2.11, "yaw_deg": 175.46},
        "final_pose": {"x": 1.41, "y": 2.13, "yaw_deg": 175.46},
        "requested_actions": [FWD25],
        "executed_actions": [{**FWD25,
                              "end_pose": {"x": 1.41, "y": 2.13}}],
        "blocked_action": None,
        "skipped_actions": [],
        "execution_status": "COMPLETED",
        "collision_reason": None,
        "stop_request": bool(stop_ack),
        "stop_ack": stop_ack,
        "measured_rest": measured_rest,
        "next_capture_id": "obs-3",
        "physical_success": False,
    }


def _drive_to_execution(sup: NavigationTaskSupervisor, *,
                        start: bool = True) -> None:
    if start:
        assert sup.start("walk to the couch").kind == "START_ACTIVE_VLN"
    assert sup.handle_event({"event": "VLN_STARTED",
                             "run_id": "run-1"}).kind == \
        "WAIT_FOR_OBSERVATION"
    assert sup.handle_event({"event": "OBSERVATION_READY",
                             "observation_id": "obs-1",
                             "map_revision": "map-1"}).kind == \
        "CALL_ACTIVE_VLN"
    directive = sup.handle_event({
        "event": "POLICY_DECISION",
        "observation_id": "obs-1", "map_revision": "map-1",
        "actions": [FWD25, LEFT15, FWD25], "terminal": False,
        "action_chunk_id": "chunk-1"})
    assert directive.kind == "EXECUTE_CHUNK"


def test_supervisor_state_flow_and_duplicate_start() -> None:
    sup = NavigationTaskSupervisor(SupervisorConfig())
    first = sup.start("go to the couch")
    assert first.kind == "START_ACTIVE_VLN"
    assert first.state == ADMITTED
    second = sup.start("another task")
    assert second.kind == "BUSY"
    _drive_to_execution(sup, start=False)
    assert sup.snapshot()["state"] == EXECUTING
    assert sup.snapshot()["turn_id"] == 1


def test_supervisor_first_block_reobserves_then_same_block_escalates() -> None:
    sup = NavigationTaskSupervisor(SupervisorConfig(
        blocked_budget=3, same_block_budget=2, recovery_budget=2))
    _drive_to_execution(sup)
    first = sup.handle_event({"event": "EXECUTION_FEEDBACK",
                              "feedback": _blocked_feedback()})
    assert first.kind == "WAIT_FOR_OBSERVATION"
    assert first.state == RECOVERING
    assert sup.snapshot()["blocked_streak"] == 1
    assert sup.snapshot()["recovery_count"] == 1
    assert sup.handle_event({"event": "OBSERVATION_READY",
                             "observation_id": "obs-2",
                             "map_revision": "map-1"}).kind == \
        "CALL_ACTIVE_VLN"
    sup.handle_event({"event": "POLICY_DECISION",
                      "observation_id": "obs-2", "map_revision": "map-1",
                      "actions": [FWD25, LEFT15], "terminal": False,
                      "action_chunk_id": "chunk-2"})
    second = sup.handle_event({"event": "EXECUTION_FEEDBACK",
                               "feedback": _blocked_feedback()})
    assert second.kind == "TASK_LEVEL_RECOVERY"
    assert second.state == REPLANNING
    assert sup.snapshot()["same_block_streak"] == 2
    # Re-observe and attempt again; the third same block exhausts recovery.
    sup.handle_event({"event": "OBSERVATION_READY",
                      "observation_id": "obs-3", "map_revision": "map-1"})
    sup.handle_event({"event": "POLICY_DECISION",
                      "observation_id": "obs-3", "map_revision": "map-1",
                      "actions": [FWD25, LEFT15], "terminal": False,
                      "action_chunk_id": "chunk-3"})
    third = sup.handle_event({"event": "EXECUTION_FEEDBACK",
                              "feedback": _blocked_feedback()})
    assert third.kind == "REPORT_FAILURE"
    assert third.state == FAILED
    assert "stop_directive" in third.payload
    assert sup.snapshot()["collision_free"] is False
    assert sup.snapshot()["motion_ok"] is False


def test_supervisor_user_stop_has_priority() -> None:
    sup = NavigationTaskSupervisor(SupervisorConfig())
    _drive_to_execution(sup)
    stop = sup.request_stop("USER_STOP")
    assert stop.kind == "STOP_ACTIVE_VLN"
    assert stop.state == STOPPING
    late = sup.handle_event({"event": "OBSERVATION_READY",
                             "observation_id": "late",
                             "map_revision": "map-1"})
    assert late.kind == "NONE"
    ack = sup.handle_event({"event": "STOP_ACK",
                            "stop_ack": {"status": "accepted"},
                            "measured_rest": False})
    assert ack.kind == "STOPPED"
    assert ack.state == STOPPED
    assert sup.snapshot()["measured_rest"] is False
    assert sup.snapshot()["success_report"] is None


def test_supervisor_timeout_budget() -> None:
    sup = NavigationTaskSupervisor(SupervisorConfig(timeout_budget=2))
    _drive_to_execution(sup)
    first = sup.handle_event({"event": "TIMEOUT"})
    assert first.kind == "WAIT_FOR_OBSERVATION"
    assert first.state == RECOVERING
    second = sup.handle_event({"event": "TIMEOUT"})
    assert second.kind == "REPORT_FAILURE"
    assert second.state == FAILED


def test_goal_verification_required_and_flags_separate() -> None:
    sup = NavigationTaskSupervisor(SupervisorConfig(
        verification_fail_budget=1))
    _drive_to_execution(sup)
    # Finish the first non-terminal chunk, get a new observation, then issue
    # a terminal policy decision.  A policy terminal/STOP alone must not be
    # success.
    first_done = sup.handle_event({"event": "EXECUTION_FEEDBACK",
                                   "feedback": _completed_feedback()})
    assert first_done.kind == "WAIT_FOR_OBSERVATION"
    sup.handle_event({"event": "OBSERVATION_READY",
                      "observation_id": "obs-2", "map_revision": "map-1"})
    terminal = sup.handle_event({"event": "POLICY_DECISION",
                                 "observation_id": "obs-2",
                                 "map_revision": "map-1",
                                 "actions": [FWD25], "terminal": True,
                                 "action_chunk_id": "chunk-stop"})
    assert terminal.kind == "EXECUTE_CHUNK"
    verify = sup.handle_event({"event": "EXECUTION_FEEDBACK",
                               "feedback": _completed_feedback(
                                   stop_ack={"status": "accepted"},
                                   measured_rest=True)})
    assert verify.kind == "VERIFY_GOAL"
    assert verify.state == GOAL_VERIFYING
    bad = sup.handle_event({"event": "GOAL_VERIFICATION",
                            "verification": {
                                "verified": False,
                                "verifier_id": "vision-check",
                                "evidence": {"frame": "obs-1"}}})
    assert bad.kind == "TASK_LEVEL_RECOVERY"
    assert bad.state == REPLANNING
    good = sup.handle_event({"event": "GOAL_VERIFICATION",
                             "verification": {
                                 "verified": True,
                                 "verifier_id": "vision-check",
                                 "evidence": {"frame": "obs-2"}}})
    assert good.kind == "REPORT_SUCCESS"
    assert good.state == SUCCEEDED
    report = sup.snapshot()["success_report"]
    assert report["agent_task_success"] is True
    assert report["vln_navigation_success"] is True
    assert report["motion_execution_success"] is True
    assert report["collision_free"] is True
    assert report["settled"] is True


def test_supervisor_rejects_event_out_of_state() -> None:
    sup = NavigationTaskSupervisor(SupervisorConfig())
    sup.start("task")
    rejected = sup.handle_event({"event": "POLICY_DECISION",
                                 "actions": [FWD25]})
    assert rejected.kind == "REJECT_EVENT"
    assert sup.snapshot()["state"] == ADMITTED


def test_runtime_snapshot_is_reused() -> None:
    runtime = VlnTaskRuntime("test_supervisor")
    sup = NavigationTaskSupervisor(SupervisorConfig(), runtime=runtime)
    _drive_to_execution(sup)
    snap = sup.snapshot()
    assert snap["runtime"] is not None
    assert snap["runtime"]["state"] == RUNNING
    assert snap["runtime"]["run_id"] == snap["task_id"]


def test_supervisor_skill_interface_and_mcp_metadata() -> None:
    skill = NavigationTaskSupervisorSkill()
    try:
        start = json.loads(skill.start_navigation_task("walk forward"))
        assert start["kind"] == "START_ACTIVE_VLN"
        task_id = start["task_id"]
        duplicate = json.loads(skill.start_navigation_task("again"))
        assert duplicate["kind"] == "BUSY"
        status = json.loads(skill.get_navigation_task_status(task_id))
        assert status["task_id"] == task_id
        started = json.loads(skill.report_navigation_event(
            task_id, "VLN_STARTED", json.dumps({"run_id": "run-1"})))
        assert started["kind"] == "WAIT_FOR_OBSERVATION"
        stop = json.loads(skill.stop_navigation_task(task_id))
        assert stop["kind"] == "STOP_ACTIVE_VLN"
        infos = skill.get_skills()
        names = {info.func_name for info in infos}
        assert {"start_navigation_task", "report_navigation_event",
                "get_navigation_task_status", "stop_navigation_task",
                "record_navigation_goal_verification"} <= names
        assert all(info.uses == () for info in infos)
        assert all(info.lifecycle == "instant" for info in infos)
    finally:
        skill.stop()


def test_blueprint_entry_exists() -> None:
    from dimos.robot.unitree.go2.blueprints.agentic.isaac_agent_supervised_vln import (
        isaac_agent_supervised_vln,
    )
    assert isaac_agent_supervised_vln is not None


class FakePolicy:
    def __init__(self) -> None:
        self.calls = 0
        self.feedback_seen: list[dict | None] = []
        self.observations: list[dict] = []

    def begin(self, instruction: str, run_id: str) -> None:
        self.instruction = instruction
        self.run_id = run_id

    def decide(self, observation: dict, feedback: dict | None) -> dict:
        self.calls += 1
        self.observations.append(observation)
        self.feedback_seen.append(feedback)
        if self.calls == 1:
            return {"actions": [FWD25, LEFT15, FWD25], "terminal": False,
                    "action_chunk_id": "chunk-1"}
        return {"actions": [FWD25], "terminal": True,
                "action_chunk_id": "chunk-2"}

    def cancel(self) -> None:
        pass


class FakeObserver:
    def __init__(self) -> None:
        self.index = 0

    def observe(self) -> dict:
        self.index += 1
        return {"observation_id": f"obs-{self.index}",
                "map_revision": "map-1"}


class FakeExecutor:
    def __init__(self) -> None:
        self.calls = 0

    def execute(self, actions: list[dict], *, run_id: str,
                action_chunk_id: str, observation_id: str,
                map_revision: str) -> ExecutionFeedback:
        self.calls += 1
        if self.calls == 1:
            return ExecutionFeedback(
                task_id="task-1", run_id=run_id,
                action_chunk_id=action_chunk_id,
                observation_id=observation_id, map_revision=map_revision,
                initial_pose={"x": 1.91, "y": 2.09, "yaw_deg": 175.46},
                final_pose={"x": 1.66, "y": 2.11, "yaw_deg": 175.46},
                requested_actions=[FWD25, LEFT15, FWD25],
                executed_actions=[FWD25],
                blocked_action={"action_index": 1, "action": LEFT15,
                                "reason": "occupied_footprint",
                                "pose": {"x": 1.66, "y": 2.11}},
                skipped_actions=[FWD25],
                execution_status="BLOCKED",
                collision_reason="occupied_footprint",
                stop_request=True, next_capture_id="obs-2",
                physical_success=False)
        return ExecutionFeedback(
            task_id="task-1", run_id=run_id,
            action_chunk_id=action_chunk_id,
            observation_id=observation_id, map_revision=map_revision,
            initial_pose={"x": 1.66, "y": 2.11, "yaw_deg": 175.46},
            final_pose={"x": 1.41, "y": 2.13, "yaw_deg": 175.46},
            requested_actions=[FWD25], executed_actions=[FWD25],
            blocked_action=None, skipped_actions=[],
            execution_status="COMPLETED",
            stop_request=True,
            stop_ack={"status": "accepted"},
            measured_rest=True, next_capture_id="obs-3",
            physical_success=False)


class FakeVerifier:
    def verify(self, snapshot: dict, observation: dict | None) -> dict:
        return {"verified": True, "verifier_id": "fake-vision",
                "evidence": {"goal_visible": True},
                "pose": snapshot.get("last_feedback", {}).get("final_pose")}


def test_offline_supervised_session_blocked_then_replan_success() -> None:
    policy = FakePolicy()
    observer = FakeObserver()
    executor = FakeExecutor()
    verifier = FakeVerifier()
    session = SupervisedVlnSession(
        policy, observer, executor, verifier,
        config=SupervisorConfig(blocked_budget=3, same_block_budget=2),
        max_steps=12)
    result = session.run("walk to the couch")
    assert result.status == "REPORT_SUCCESS"
    assert result.success_report is not None
    assert result.success_report["agent_task_success"] is True
    assert result.success_report["vln_navigation_success"] is True
    assert result.success_report["motion_execution_success"] is False
    assert result.success_report["collision_free"] is False
    assert result.success_report["settled"] is True
    assert policy.calls == 2
    assert policy.feedback_seen[0] is None
    assert policy.feedback_seen[1] is not None
    assert policy.feedback_seen[1]["execution_status"] == "BLOCKED"
    assert observer.index >= 2
    assert executor.calls == 2


def test_offline_session_user_stop_is_not_success() -> None:
    policy = FakePolicy()
    observer = FakeObserver()
    executor = FakeExecutor()
    verifier = FakeVerifier()
    session = SupervisedVlnSession(policy, observer, executor, verifier,
                                   max_steps=4)
    # Start, then stop before completing: direct supervisor request.
    directive = session.supervisor.start("walk")
    assert directive.kind == "START_ACTIVE_VLN"
    session.policy.begin("walk", "run")
    session.supervisor.handle_event({"event": "VLN_STARTED",
                                     "run_id": "run"})
    stop = session.supervisor.request_stop("USER_STOP")
    assert stop.kind == "STOP_ACTIVE_VLN"
    assert session.supervisor.snapshot()["state"] == STOPPING
    assert session.supervisor.snapshot()["success_report"] is None