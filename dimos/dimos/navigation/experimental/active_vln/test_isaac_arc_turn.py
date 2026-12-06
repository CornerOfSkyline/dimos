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

"""Offline contract tests for the opt-in simulator-only arc-turn executor."""

from __future__ import annotations

import math
import threading
from types import SimpleNamespace
from typing import Any

from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.navigation.experimental.active_vln.isaac_arc_turn import (
    IsaacArcTurnConfig,
    IsaacArcTurnExecutor,
)
from dimos.navigation.experimental.vln_execution_adapter import (
    ExecutionStatus,
    VlnActionRequest,
)


class _ArcWorld:
    def __init__(self) -> None:
        self.x = 0.0
        self.y = 0.0
        self.yaw_deg = 0.0
        self.sim_time = 0.0
        self.wall_time = 1000.0
        self.commands: list[Any] = []
        self.acks: list[dict[str, Any]] = []
        self._seq = 0
        self._running = threading.Event()
        self._running.set()
        self.config = SimpleNamespace()
        self.tele_cmd_vel = SimpleNamespace(publish=self._publish)

    @property
    def _latest_odom(self) -> PoseStamped:
        yaw = math.radians(self.yaw_deg)
        return PoseStamped(
            ts=self.wall_time, frame_id="odom",
            position=[self.x, self.y, 0.25],
            orientation=[0.0, 0.0, math.sin(yaw / 2),
                         math.cos(yaw / 2)])

    def get_sim_time(self) -> float:
        return self.sim_time

    def get_status(self) -> dict[str, Any]:
        return {"ack_history": list(self.acks),
                "last_observed_rest": True}

    def clock(self) -> float:
        return self.wall_time

    def sleep(self, duration: float) -> None:
        self.wall_time += max(0.0, duration)

    def _publish(self, twist: Any) -> None:
        vx = float(twist.linear.x)
        wz = float(twist.angular.z)
        self.commands.append(twist)
        self.sim_time += 0.02
        self.yaw_deg += math.degrees(wz * 0.02)
        yaw = math.radians(self.yaw_deg)
        self.x += vx * 0.02 * math.cos(yaw)
        self.y += vx * 0.02 * math.sin(yaw)
        self._seq += 1
        self.acks.append({
            "command_id": f"arc-{self._seq}", "seq": self._seq,
            "status": "accepted", "reason": "",
            "receipt_wall_s": self.wall_time,
            "receipt_monotonic_ns": self._seq,
        })
        if len(self.acks) > 256:
            self.acks = self.acks[-256:]


def test_arc_turn_is_combined_and_reports_translation() -> None:
    world = _ArcWorld()
    executor = IsaacArcTurnExecutor(
        world, IsaacArcTurnConfig(), wall_clock=world.clock,
        wall_time=world.clock, sleep=world.sleep)
    request = VlnActionRequest(
        run_id="arc-test", turn_id=1, action_id=2, action_index=0,
        action_magnitude=45.0, action_unit="deg", skill=None)
    result = executor.execute(request)
    assert result.status == ExecutionStatus.COMPLETED
    assert result.heading_error_deg is not None
    assert abs(result.heading_error_deg) <= 3.0
    diag = result.diagnostics or {}
    assert diag["combined_axis_opt_in"] is True
    assert diag["arc_turn_pass"] is True
    assert diag["in_place_turn_validated"] is False
    assert diag["arc_translation_m"] > 0.0
    assert any(abs(float(c.linear.x)) > 0.0 for c in world.commands)
    assert any(abs(float(c.angular.z)) > 0.0 for c in world.commands)


def test_hybrid_dispatches_turns_to_arc_and_forward_to_single() -> None:
    from types import SimpleNamespace

    from dimos.navigation.experimental.active_vln.isaac_arc_turn import (
        HybridIsaacActionExecutor,
    )

    calls: list[tuple[str, int]] = []

    class _E:
        def __init__(self, name: str) -> None:
            self.name = name

        def execute(self, request: Any) -> Any:
            calls.append((self.name, request.action_id))
            return SimpleNamespace(status=ExecutionStatus.COMPLETED)

    hybrid = HybridIsaacActionExecutor(_E("single"), _E("arc"))
    hybrid.execute(VlnActionRequest(
        run_id="r", turn_id=1, action_id=1, action_index=0,
        action_magnitude=25.0, action_unit="cm", skill=None))
    hybrid.execute(VlnActionRequest(
        run_id="r", turn_id=1, action_id=2, action_index=0,
        action_magnitude=45.0, action_unit="deg", skill=None))
    assert calls == [("single", 1), ("arc", 2)]


def test_arc_turn_translation_bound_stops_the_arc() -> None:
    world = _ArcWorld()
    executor = IsaacArcTurnExecutor(
        world,
        IsaacArcTurnConfig(forward_v=0.20, max_translation_m=0.05),
        wall_clock=world.clock, wall_time=world.clock, sleep=world.sleep)
    request = VlnActionRequest(
        run_id="arc-test", turn_id=1, action_id=3, action_index=0,
        action_magnitude=45.0, action_unit="deg", skill=None)
    result = executor.execute(request)
    assert result.status == ExecutionStatus.BLOCKED
    assert result.outcome_reason == "arc_translation_exceeded"
    assert (result.diagnostics or {})["arc_translation_m"] > 0.05


def test_arc_requires_final_measured_rest() -> None:
    class _NoRestWorld(_ArcWorld):
        def get_status(self) -> dict[str, Any]:
            return {"ack_history": list(self.acks),
                    "last_observed_rest": False}

    world = _NoRestWorld()
    executor = IsaacArcTurnExecutor(
        world, IsaacArcTurnConfig(), wall_clock=world.clock,
        wall_time=world.clock, sleep=world.sleep)
    result = executor.execute(VlnActionRequest(
        run_id="arc-test", turn_id=1, action_id=2, action_index=0,
        action_magnitude=15.0, action_unit="deg", skill=None))
    assert result.status == ExecutionStatus.BLOCKED
    assert result.outcome_reason == "rest_not_confirmed"


def test_arc_requires_final_yaw_after_settle() -> None:
    class _DriftWorld(_ArcWorld):
        def __init__(self) -> None:
            super().__init__()
            self.drifted = False

        def _publish(self, twist: Any) -> None:
            super()._publish(twist)
            if (not self.drifted
                    and abs(float(twist.linear.x)) < 1e-9
                    and abs(float(twist.angular.z)) < 1e-9):
                self.yaw_deg += 10.0
                self.drifted = True

    world = _DriftWorld()
    executor = IsaacArcTurnExecutor(
        world, IsaacArcTurnConfig(), wall_clock=world.clock,
        wall_time=world.clock, sleep=world.sleep)
    result = executor.execute(VlnActionRequest(
        run_id="arc-test", turn_id=1, action_id=2, action_index=0,
        action_magnitude=15.0, action_unit="deg", skill=None))
    assert result.status == ExecutionStatus.BLOCKED
    assert result.outcome_reason == "final_yaw_not_confirmed"
