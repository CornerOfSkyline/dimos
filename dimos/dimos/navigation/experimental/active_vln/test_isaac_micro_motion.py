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

"""Offline contract tests for the P2 Isaac single-axis executor."""

from __future__ import annotations

import math
import threading
import time
from types import SimpleNamespace
from typing import Any

from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.navigation.experimental.active_vln.isaac_activevln_loop import (
    PolicyActionExecutor,
)
from dimos.navigation.experimental.active_vln.isaac_micro_motion import (
    IsaacMotionConfig,
    IsaacSingleAxisExecutor,
)
from dimos.navigation.experimental.vln_execution_adapter import (
    ExecutionStatus,
    VlnActionRequest,
)
from dimos.simulation.isaac_go2 import protocol


class _FakeWorld:
    """A tiny kinematic plant that enforces the Isaac command contract."""

    def __init__(self, yaw_deg: float = 0.0) -> None:
        self.x = 0.0
        self.y = 0.0
        self.yaw_deg = yaw_deg
        self.sim_time = 0.0
        self.wall_time = 1000.0
        self.commands: list[Any] = []
        self.acks: list[dict[str, Any]] = []
        self._seq = 0
        self._running = threading.Event()
        self._running.set()
        self.config = SimpleNamespace()
        self.tele_cmd_vel = SimpleNamespace(publish=self._publish)
        self.violations: list[str] = []

    @property
    def _latest_odom(self) -> PoseStamped:
        yaw_rad = math.radians(self.yaw_deg)
        return PoseStamped(
            ts=self.wall_time,
            frame_id="odom",
            position=[self.x, self.y, 0.25],
            orientation=[0.0, 0.0, math.sin(yaw_rad / 2),
                         math.cos(yaw_rad / 2)],
        )

    def get_sim_time(self) -> float:
        return self.sim_time

    def get_status(self) -> dict[str, Any]:
        return {"ack_history": list(self.acks),
                "last_observed_rest": True}

    def _publish(self, twist: Any) -> None:
        vx, vy, wz = (float(twist.linear.x), float(twist.linear.y),
                      float(twist.angular.z))
        nonzero = [v for v in (vx, vy, wz) if abs(v) > 1e-9]
        if len(nonzero) > 1:
            self.violations.append(f"combined {vx},{vy},{wz}")
        for value in (vx, vy, wz):
            if abs(value) > protocol.MAX_ABS_VEL + 1e-9:
                self.violations.append(f"over cap {value}")
        self.commands.append(twist)
        # Plant advances 20 ms of sim time per command, and wall time is
        # advanced by the executor's sleep (below) to model RTF ~0.2.
        self.sim_time += 0.02
        self.yaw_deg += math.degrees(wz * 0.02)
        yaw = math.radians(self.yaw_deg)
        self.x += vx * 0.02 * math.cos(yaw)
        self.y += vx * 0.02 * math.sin(yaw)
        self._seq += 1
        command_id = f"cmd-test-{self._seq}"
        self.acks.append({
            "command_id": command_id,
            "seq": self._seq,
            "status": "accepted",
            "reason": "",
            "receipt_wall_s": self.wall_time,
            "receipt_monotonic_ns": self._seq,
        })
        self.acks.append({
            "command_id": command_id,
            "seq": self._seq,
            "status": "applied",
            "reason": "",
            "receipt_wall_s": self.wall_time,
            "receipt_monotonic_ns": self._seq,
        })
        if len(self.acks) > 256:
            self.acks = self.acks[-256:]

    def clock(self) -> float:
        return self.wall_time

    def sleep(self, duration: float) -> None:
        self.wall_time += max(0.0, duration)


def _request(action_id: int, magnitude: float, unit: str) -> VlnActionRequest:
    return VlnActionRequest(
        run_id="p2-test", turn_id=1, action_id=action_id,
        action_index=0, action_magnitude=magnitude, action_unit=unit,
        skill=None)


def _run(world: _FakeWorld, action_id: int, magnitude: float,
         unit: str, **cfg: Any):
    config = IsaacMotionConfig(**cfg)
    executor = IsaacSingleAxisExecutor(
        world, config, wall_clock=world.clock, wall_time=world.clock,
        sleep=world.sleep)  # type: ignore[arg-type]
    return executor.execute(_request(action_id, magnitude, unit))


def test_forward_is_single_axis_and_completes_with_tolerance() -> None:
    world = _FakeWorld()
    result = _run(world, 1, 25.0, "cm")
    assert result.status == ExecutionStatus.COMPLETED
    assert world.violations == []
    forward = [c for c in world.commands
               if abs(float(c.linear.x)) > 1e-9]
    assert forward
    assert all(abs(float(c.angular.z)) < 1e-9 for c in forward)
    assert abs((result.forward_progress_m or 0.0) - 0.25) <= 0.05
    assert abs(result.position_error_m or 1.0) <= 0.05


def test_turn_is_angular_only_and_completes_with_tolerance() -> None:
    world = _FakeWorld()
    result = _run(world, 2, 15.0, "deg")
    assert result.status == ExecutionStatus.COMPLETED
    assert world.violations == []
    assert world.commands
    assert all(abs(float(c.linear.x)) < 1e-9 for c in world.commands
               if abs(float(c.angular.z)) > 1e-9)
    assert all(abs(float(c.linear.y)) < 1e-9 for c in world.commands)
    assert abs((result.heading_drift_deg or 0.0) - 15.0) <= 3.0


def test_large_turn_is_segmented_without_combined_commands() -> None:
    world = _FakeWorld()
    result = _run(world, 2, 45.0, "deg")
    assert result.status == ExecutionStatus.COMPLETED
    assert world.violations == []
    assert abs((result.heading_drift_deg or 0.0) - 45.0) <= 3.0
    assert any(abs(float(c.angular.z)) > 1e-9 for c in world.commands)
    assert all(abs(float(c.linear.x)) < 1e-9
               for c in world.commands
               if abs(float(c.angular.z)) > 1e-9)
    phases = {a["phase"] for a in (result.diagnostics or {}).get(
        "attempts", [])}
    assert "TURN_PAUSE" in phases


def test_forward_aligns_without_a_combined_command() -> None:
    class _DriftWorld(_FakeWorld):
        def __init__(self, yaw_deg: float = 0.0) -> None:
            super().__init__(yaw_deg=yaw_deg)
            self.drifted = False

        def _publish(self, twist: Any) -> None:
            super()._publish(twist)
            if abs(float(twist.linear.x)) > 1e-9 and not self.drifted:
                # One finite plant disturbance during the first forward
                # phase; the next phase must be a pure in-place correction.
                self.yaw_deg += 8.0
                self.drifted = True

    world = _DriftWorld(yaw_deg=10.0)
    result = _run(world, 1, 25.0, "cm")
    assert result.status == ExecutionStatus.COMPLETED
    assert world.violations == []
    # Once the plant drifts, the executor must use a pure turn phase and a
    # pure forward phase; it may have moved forward before the drift.
    motion = [c for c in world.commands
              if abs(float(c.linear.x)) > 1e-9
              or abs(float(c.angular.z)) > 1e-9]
    assert any(abs(float(c.linear.x)) > 1e-9 for c in motion)
    assert any(abs(float(c.angular.z)) > 1e-9 for c in motion)
    assert all(float(c.linear.x) == 0.0 or float(c.angular.z) == 0.0
               for c in motion)


def test_stuck_action_is_bounded_not_infinite() -> None:
    class _StillWorld(_FakeWorld):
        def _publish(self, twist: Any) -> None:
            super()._publish(twist)
            # Reset the pose: commanded but never moving.
            self.x = 0.0
            self.y = 0.0
            self.yaw_deg = 0.0

    world = _StillWorld()
    result = _run(world, 1, 25.0, "cm", stuck_sim_s=0.3,
                  min_wall_timeout_s=2.0, max_wall_timeout_s=3.0)
    assert result.status in (ExecutionStatus.BLOCKED,
                             ExecutionStatus.TIMEOUT)
    assert result.status != ExecutionStatus.COMPLETED
    assert world.violations == []


def test_past_task_deadline_publishes_only_zero() -> None:
    world = _FakeWorld()
    executor = IsaacSingleAxisExecutor(
        world, IsaacMotionConfig(), wall_clock=world.clock,
        wall_time=world.clock, sleep=world.sleep)
    request = _request(1, 25.0, "cm")
    request.deadline_monotonic = world.clock() - 1.0
    result = executor.execute(request)
    assert result.status == ExecutionStatus.TIMEOUT
    assert world.commands and all(c.is_zero() for c in world.commands)


def test_missing_ack_is_reported_as_execution_error() -> None:
    class _NoAckWorld(_FakeWorld):
        def get_status(self) -> dict[str, Any]:
            return {"ack_history": []}

    world = _NoAckWorld()
    result = _run(world, 1, 25.0, "cm", ack_grace_s=0.1)
    assert result.status == ExecutionStatus.EXECUTION_ERROR
    assert "ACK" in (result.failure_reason or "")
    assert world.violations == []


def test_stop_publishes_zero_and_completes() -> None:
    world = _FakeWorld()
    result = _run(world, 0, 0.0, "none")
    assert result.status == ExecutionStatus.COMPLETED
    assert world.commands
    assert all(c.is_zero() for c in world.commands)


def test_policy_action_executor_uses_isaac_executor() -> None:
    class _Executor:
        def __init__(self) -> None:
            self.requests: list[VlnActionRequest] = []

        def execute(self, request: VlnActionRequest) -> Any:
            self.requests.append(request)
            return SimpleNamespace(status=ExecutionStatus.COMPLETED)

    executor = _Executor()
    surface = SimpleNamespace()
    action_executor = PolicyActionExecutor(executor, surface)  # type: ignore[arg-type]
    from dimos.navigation.experimental.active_vln.policy_adapter import (
        PolicyAction,
    )
    action_executor.execute(PolicyAction(1, "forward", 25.0, "cm"),
                            run_id="r", turn_id=1, action_index=0)
    assert executor.requests[0].action_unit == "cm"
    assert executor.requests[0].action_magnitude == 25.0


def test_p1_legacy_pd_drive_would_emit_an_illegal_turn() -> None:
    """RED evidence for the P1 root cause, without executing the robot."""
    from dimos.navigation.experimental.active_vln.skill import _pd_drive

    published: list[Any] = []
    pose = _FakeWorld()._latest_odom
    skill = SimpleNamespace(
        config=SimpleNamespace(
            done_deg=3.0, done_m=0.05, kp_trans=3.0, kd_trans=0.5,
            kp_yaw=3.0, kd_yaw=0.5, max_v=0.25, max_w=0.6,
            drive_hz=50.0, step_timeout=0.15, stuck_m=0.03, stuck_s=2.0),
        _latest_odom=pose,
        _running=threading.Event(),
        tele_cmd_vel=SimpleNamespace(publish=published.append),
    )
    skill._running.set()
    target_yaw = math.radians(45.0)
    target = PoseStamped(
        ts=time.time(), frame_id="odom",
        position=[0.0, 0.0, 0.25],
        orientation=[0.0, 0.0, math.sin(target_yaw / 2),
                     math.cos(target_yaw / 2)])
    outcome: dict[str, str] = {}
    _pd_drive(skill, target, turn_only=True, outcome=outcome)
    assert published
    assert any(abs(float(t.angular.z)) > protocol.MAX_ABS_VEL
               for t in published)


def test_external_task_deadline_is_never_extended_by_rtf_recalculation() -> None:
    """The executor may adjust its own budget, never the task deadline."""
    world = _FakeWorld()
    config = IsaacMotionConfig(min_wall_timeout_s=30.0,
                               max_wall_timeout_s=35.0)
    executor = IsaacSingleAxisExecutor(
        world, config, wall_clock=world.clock, wall_time=world.clock,
        sleep=world.sleep)  # type: ignore[arg-type]
    start = world.clock()
    request = _request(1, 75.0, "cm")
    request.deadline_monotonic = start + 0.35
    result = executor.execute(request)
    assert result.status == ExecutionStatus.TIMEOUT
    attempts = (result.diagnostics or {}).get("attempts", [])
    assert attempts
    nonzero = [a for a in attempts
               if a.get("vx") or a.get("vy") or a.get("yaw_rate")]
    assert nonzero
    assert max(a["monotonic_s"] for a in nonzero) <= start + 0.36
