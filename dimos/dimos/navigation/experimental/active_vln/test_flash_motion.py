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

"""Offline tests for M3-04A action chunks, collision sweeps and tracking."""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from dimos.navigation.experimental.active_vln.flash_motion import (
    ActionChunkCompiler,
    ActionChunkError,
    CapabilityProfile,
    ExecutionMode,
    FlashReferenceExecutor,
    GridCollisionMap,
    Pose2D,
    TrajectoryPlanner,
    TrajectoryTracker,
    compile_policy_result,
    wrap_rad,
)
from dimos.navigation.experimental.active_vln.policy_adapter import (
    PolicyAction,
    PolicyResult,
)
from dimos.navigation.experimental.vln_execution_adapter import ExecutionStatus


def _a(action_id: int, magnitude: float, unit: str) -> dict[str, Any]:
    return {"action_id": action_id, "magnitude": magnitude, "unit": unit}


def _map(*, obstacle: tuple[int, int] | None = None,
         unknown: tuple[int, int] | None = None,
         shape: tuple[int, int] = (100, 100)) -> GridCollisionMap:
    support = np.ones(shape, dtype=np.uint8)
    obs = np.zeros(shape, dtype=np.uint8)
    if obstacle is not None:
        obs[obstacle] = 1
    if unknown is not None:
        support[unknown] = 0
    return GridCollisionMap(obs, support, (-2.5, -2.5), 0.05,
                            (-0.15, 0.15, -0.15, 0.15))


class _Surface:
    def __init__(self, pose: Pose2D, collision_map: GridCollisionMap) -> None:
        self.pose = pose
        self.collision_map = collision_map
        self.captures = 0
        self.capture_ids: list[str] = []

    def get_pose(self) -> Pose2D:
        return self.pose

    def set_pose(self, pose: Pose2D) -> None:
        self.pose = pose

    def render_capture(self) -> dict[str, Any]:
        self.captures += 1
        capture_id = f"capture-{self.captures}"
        self.capture_ids.append(capture_id)
        return {"capture_id": capture_id, "seq": self.captures}


def _request(action_id: int, magnitude: float, unit: str):
    return SimpleNamespace(
        run_id="m3-04a-test", turn_id=1, action_index=0,
        action_id=action_id, action_magnitude=magnitude,
        action_unit=unit)


class TestCompiler:
    def test_forward_turn_forward_uses_actual_initial_pose(self) -> None:
        compiler = ActionChunkCompiler()
        chunk = compiler.compile(
            [_a(1, 25.0, "cm"), _a(2, 45.0, "deg"),
             _a(1, 50.0, "cm")],
            Pose2D(1.0, 2.0, 0.0))
        assert chunk.final_pose.x == pytest.approx(1.0 + 0.25 + 0.5 * math.cos(
            math.pi / 4))
        assert chunk.final_pose.y == pytest.approx(2.0 + 0.5 * math.sin(
            math.pi / 4))
        assert chunk.final_pose.yaw == pytest.approx(math.pi / 4)
        assert len(chunk.raw_actions) == 3
        assert len(chunk.actions) == 3
        assert chunk.observation_nodes == [a.end_pose for a in chunk.actions]

    def test_stop_preserves_later_raw_actions_but_skips_them(self) -> None:
        chunk = ActionChunkCompiler().compile(
            [_a(1, 25.0, "cm"), _a(0, 0.0, "none"),
             _a(2, 15.0, "deg")],
            Pose2D(0.0, 0.0, 0.0))
        assert chunk.stopped is True
        assert [a.skip_reason for a in chunk.actions] == [
            None, None, "action_after_stop"]
        assert chunk.actions[2].skipped_after_stop is True
        assert chunk.actions[2].reference_poses == []
        assert chunk.final_pose.x == pytest.approx(0.25)

    def test_turn_is_in_place(self) -> None:
        chunk = ActionChunkCompiler().compile(
            [_a(3, 45.0, "deg")], Pose2D(0.2, -0.3, 0.0))
        action = chunk.actions[0]
        assert action.end_pose.x == pytest.approx(0.2)
        assert action.end_pose.y == pytest.approx(-0.3)
        assert action.end_pose.yaw == pytest.approx(-math.pi / 4)
        assert all(p.x == pytest.approx(0.2)
                   and p.y == pytest.approx(-0.3)
                   for p in action.reference_poses)

    def test_yaw_wrap_crosses_pi(self) -> None:
        chunk = ActionChunkCompiler().compile(
            [_a(2, 45.0, "deg")], Pose2D(0.0, 0.0, math.radians(179.0)))
        assert chunk.final_pose.yaw == pytest.approx(
            wrap_rad(math.radians(179.0) + math.pi / 4))

    def test_empty_chunk(self) -> None:
        chunk = ActionChunkCompiler().compile([], Pose2D(1.0, 2.0, 0.3))
        assert chunk.empty is True
        assert chunk.actions == []
        assert chunk.final_pose == Pose2D(1.0, 2.0, 0.3)

    def test_invalid_action_is_rejected(self) -> None:
        with pytest.raises(ActionChunkError):
            ActionChunkCompiler().compile(
                [_a(1, 30.0, "cm")], Pose2D(0.0, 0.0, 0.0))

    def test_policy_result_convenience_keeps_raw_actions(self) -> None:
        result = PolicyResult(
            run_id="r", turn_id=3, model={}, observation=None,
            raw_response="move forward 25 cm", actions=[
                PolicyAction(1, "forward", 25.0, "cm")],
            terminal=False, terminal_intent="CONTINUE", status="OK",
            reason=None, inference_latency_ms=1.0, request={}, image=None)
        chunk = compile_policy_result(result, Pose2D(0.0, 0.0, 0.0))
        assert chunk.raw_actions[0]["action_type"] == "forward"


class TestCollisionMap:
    def test_free_pose_and_obstacle(self) -> None:
        grid = _map(obstacle=(50, 50))  # world (0.0, 0.0) cell
        assert grid.pose_reason(0.0, 0.0, 0.0) == "occupied_footprint"
        assert grid.pose_reason(1.0, 0.0, 0.0) is None

    def test_swept_translation_rejects_intermediate_obstacle(self) -> None:
        grid = _map(obstacle=(50, 50))
        assert grid.swept_reason((1.0, 0.0), (-1.0, 0.0), 0.0, 0.0) == \
            "occupied_footprint"
        assert grid.pose_reason(1.0, 0.0, 0.0) is None

    def test_swept_rotation_checks_full_footprint(self) -> None:
        # Cell just outside the unrotated rectangle but inside the rotated
        # swept footprint near 45 degrees.
        grid = _map(obstacle=(50, 53))
        reason = grid.swept_reason((0.0, 0.0), (0.0, 0.0), 0.0,
                                   math.pi / 4)
        assert reason == "occupied_footprint"

    def test_out_of_bounds_and_unknown_support(self) -> None:
        grid = _map(unknown=(60, 60))
        assert grid.pose_reason(10.0, 0.0, 0.0) == "map_out_of_bounds"
        assert grid.pose_reason(0.5, 0.5, 0.0) == "unknown_or_no_floor"


class TestPlanner:
    def test_consecutive_forwards_merge_but_keep_observation_nodes(self) -> None:
        chunk = ActionChunkCompiler().compile(
            [_a(1, 25.0, "cm"), _a(1, 25.0, "cm")],
            Pose2D(0.0, 0.0, 0.0))
        plan = TrajectoryPlanner().plan(chunk)
        assert len(plan.segments) == 1
        assert plan.segments[0].kind == "forward"
        assert plan.segments[0].action_indices == [0, 1]
        assert plan.final_pose.x == pytest.approx(0.5)
        assert len(plan.observation_nodes) == 2

    def test_pure_turn_never_adds_translation(self) -> None:
        chunk = ActionChunkCompiler().compile(
            [_a(2, 45.0, "deg")], Pose2D(0.0, 0.0, 0.0))
        plan = TrajectoryPlanner().plan(chunk)
        assert plan.segments[0].kind == "turn"
        assert all(p.x == pytest.approx(0.0) and p.y == pytest.approx(0.0)
                   for p in plan.reference_path)

    def test_forward_turn_forward_keeps_all_segments(self) -> None:
        chunk = ActionChunkCompiler().compile(
            [_a(1, 50.0, "cm"), _a(2, 45.0, "deg"),
             _a(1, 50.0, "cm")], Pose2D(0.0, 0.0, 0.0))
        plan = TrajectoryPlanner().plan(chunk)
        assert [s.kind for s in plan.segments] == ["forward", "turn", "forward"]
        assert len(plan.observation_nodes) == 3

    def test_blocked_candidate_is_not_executed(self) -> None:
        chunk = ActionChunkCompiler().compile(
            [_a(1, 50.0, "cm")], Pose2D(0.0, 0.0, 0.0))
        plan = TrajectoryPlanner().plan(chunk, _map(obstacle=(50, 50)))
        assert plan.blocked is True
        assert plan.blocked_reason == "occupied_footprint"
        assert plan.final_pose.x < 0.5

    def test_stop_constraint_is_preserved(self) -> None:
        chunk = ActionChunkCompiler().compile(
            [_a(1, 25.0, "cm"), _a(0, 0.0, "none"),
             _a(2, 45.0, "deg")], Pose2D(0.0, 0.0, 0.0))
        plan = TrajectoryPlanner().plan(chunk)
        assert plan.stop_required is True
        assert [s.kind for s in plan.segments] == ["forward"]


class TestTracker:
    def test_pure_turn_is_zero_linear_and_positive_yaw(self) -> None:
        tracker = TrajectoryTracker()
        command = tracker.step(Pose2D(0.0, 0.0, 0.0),
                               Pose2D(0.0, 0.0, math.radians(45.0)))
        assert command.vx == pytest.approx(0.0)
        assert command.yaw_rate > 0.0
        assert command.combined is False

    def test_combined_is_only_emitted_when_allowed(self) -> None:
        current = Pose2D(0.0, 0.0, 0.0)
        target = Pose2D(0.5, 0.5, 0.4)
        no_combo = TrajectoryTracker(allow_combined_axis=False).step(
            current, target)
        combo = TrajectoryTracker(allow_combined_axis=True).step(
            current, target)
        assert no_combo.combined is False
        assert combo.combined is True
        assert abs(combo.vx) <= 0.25
        assert abs(combo.yaw_rate) <= 0.25

    def test_deadline_and_completion(self) -> None:
        tracker = TrajectoryTracker()
        timeout = tracker.step(Pose2D(0.0, 0.0, 0.0),
                               Pose2D(1.0, 0.0, 0.0), remaining_s=0.0)
        assert timeout.status == "TIMEOUT"
        assert timeout.vx == 0.0
        done = tracker.step(Pose2D(0.0, 0.0, 0.0),
                            Pose2D(0.0, 0.0, 0.0))
        assert done.status == "COMPLETED"

    def test_stop_request_overrides_motion(self) -> None:
        command = TrajectoryTracker().step(
            Pose2D(0.0, 0.0, 0.0), Pose2D(1.0, 0.0, 0.0),
            stop_requested=True)
        assert command.status == "STOPPED"
        assert command.vx == 0.0 and command.yaw_rate == 0.0


class TestFlashExecutor:
    def test_reference_forward_moves_exactly_and_renders_new_capture(self) -> None:
        surface = _Surface(Pose2D(0.0, 0.0, 0.0), _map())
        executor = FlashReferenceExecutor(surface)
        result = executor.execute(_request(1, 25.0, "cm"))
        assert result.status == ExecutionStatus.COMPLETED
        assert result.safety_verified is True
        assert surface.pose.x == pytest.approx(0.25)
        assert surface.pose.y == pytest.approx(0.0)
        assert surface.capture_ids == ["capture-1"]
        assert result.diagnostics["reference_only"] is True
        assert result.diagnostics["physical_success"] is False

    def test_reference_turn_is_in_place(self) -> None:
        surface = _Surface(Pose2D(0.4, -0.2, 0.0), _map())
        result = FlashReferenceExecutor(surface).execute(
            _request(2, 45.0, "deg"))
        assert result.status == ExecutionStatus.COMPLETED
        assert surface.pose.x == pytest.approx(0.4)
        assert surface.pose.y == pytest.approx(-0.2)
        assert surface.pose.yaw == pytest.approx(math.pi / 4)

    def test_blocked_reference_does_not_move_or_render(self) -> None:
        surface = _Surface(Pose2D(1.0, 0.0, 0.0),
                           _map(obstacle=(50, 50)))
        result = FlashReferenceExecutor(surface).execute(
            _request(1, 75.0, "cm"))
        # 1.0 -> 1.75 is clear; obstacle is at 0.0.  Use a direct target
        # obstacle by starting at 0.5 and moving left-to-right through 0.
        assert result.status == ExecutionStatus.COMPLETED
        blocked_surface = _Surface(Pose2D(0.5, 0.0, math.pi),
                                   _map(obstacle=(50, 50)))
        blocked = FlashReferenceExecutor(blocked_surface).execute(
            _request(1, 75.0, "cm"))
        assert blocked.status == ExecutionStatus.BLOCKED
        assert blocked.outcome_reason == "collision"
        assert blocked_surface.pose == Pose2D(0.5, 0.0, math.pi)
        assert blocked_surface.captures == 0

    def test_missing_map_is_unverified(self) -> None:
        surface = _Surface(Pose2D(0.0, 0.0, 0.0), None)  # type: ignore[arg-type]
        result = FlashReferenceExecutor(surface).execute(
            _request(1, 25.0, "cm"))
        assert result.status == ExecutionStatus.BLOCKED
        assert result.outcome_reason == "collision_unverified"

    def test_stop_renders_and_does_not_move(self) -> None:
        surface = _Surface(Pose2D(0.3, 0.2, 0.1), _map())
        result = FlashReferenceExecutor(surface).execute(
            _request(0, 0.0, "none"))
        assert result.status == ExecutionStatus.COMPLETED
        assert surface.pose == Pose2D(0.3, 0.2, 0.1)
        assert surface.captures == 1

    def test_flash_executor_rejects_physical_modes(self) -> None:
        with pytest.raises(ValueError):
            FlashReferenceExecutor(_Surface(Pose2D(0, 0, 0), _map()),
                                   mode=ExecutionMode.PHYSICAL_PRIMITIVE)


def test_capability_profile_from_summary_is_conservative() -> None:
    summary = {"A1": {"cases": {
        "forward_0.25": {"tracking_ratio": {"vx": 0.75}},
        "yaw_left_0.25": {"stall_wz_s": 2.0},
    }}}
    profile = CapabilityProfile.from_m3_03c_summary(summary)
    assert profile.forward_reliable is True
    assert profile.pure_yaw_reliable is False
    assert profile.combined_reliable is False
    assert profile.lateral_reliable is False


class _KinWorld:
    """Tiny deterministic kinematic publisher for the tracker tests."""

    def __init__(self) -> None:
        self.pose = Pose2D(0.0, 0.0, 0.0)
        self.commands: list[tuple[float, float]] = []
        self.now = 0.0

    def publish(self, vx: float, yaw_rate: float) -> None:
        self.commands.append((vx, yaw_rate))
        self.pose = Pose2D(
            self.pose.x + vx * 0.1 * math.cos(self.pose.yaw),
            self.pose.y + vx * 0.1 * math.sin(self.pose.yaw),
            wrap_rad(self.pose.yaw + yaw_rate * 0.1))
        self.now += 0.1

    def get_pose(self) -> Pose2D:
        return self.pose

    def get_velocity(self) -> tuple[float, float, float]:
        return (0.0, 0.0, 0.0)

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class TestChunkAndPhysicalExecutor:
    def test_flash_chunk_renders_each_action_and_observes_stop(self) -> None:
        from dimos.navigation.experimental.active_vln.flash_motion import (
            FlashReferenceChunkExecutor,
        )

        surface = _Surface(Pose2D(0.0, 0.0, 0.0), _map())
        executor = FlashReferenceExecutor(surface)
        chunk_executor = FlashReferenceChunkExecutor(executor)
        result = chunk_executor.execute([
            _a(1, 25.0, "cm"), _a(2, 45.0, "deg"),
            _a(1, 25.0, "cm"), _a(0, 0.0, "none"),
        ], run_id="chunk")
        assert result.status == "COMPLETED"
        assert result.stop_observed is True
        assert result.rest_observed is False
        assert surface.captures == 4
        assert result.final_pose.yaw == pytest.approx(math.pi / 4)
        assert len(result.action_results) == 4

    def test_flash_chunk_blocked_does_not_render_or_move(self) -> None:
        from dimos.navigation.experimental.active_vln.flash_motion import (
            FlashReferenceChunkExecutor,
        )

        surface = _Surface(Pose2D(0.0, 0.0, 0.0),
                           _map(obstacle=(50, 50)))
        result = FlashReferenceChunkExecutor(
            FlashReferenceExecutor(surface)).execute(
                [_a(1, 75.0, "cm")])
        assert result.status == "BLOCKED"
        assert surface.captures == 0
        assert surface.pose == Pose2D(0.0, 0.0, 0.0)

    def test_physical_trajectory_tracks_forward_and_stops(self) -> None:
        from dimos.navigation.experimental.active_vln.flash_motion import (
            PhysicalTrajectoryExecutor,
        )

        world = _KinWorld()
        chunk = ActionChunkCompiler().compile(
            [_a(1, 50.0, "cm")], Pose2D(0.0, 0.0, 0.0))
        plan = TrajectoryPlanner().plan(chunk)
        executor = PhysicalTrajectoryExecutor(
            world.publish, world.get_pose, world.get_velocity,
            control_hz=10.0, wall_clock=world.clock, sleep=world.sleep)
        result = executor.execute(plan)
        assert result.status == "COMPLETED"
        assert result.final_pose.x == pytest.approx(0.5, abs=0.06)
        assert world.commands[-1] == (0.0, 0.0)

    def test_physical_pure_turn_never_publishes_linear(self) -> None:
        from dimos.navigation.experimental.active_vln.flash_motion import (
            PhysicalTrajectoryExecutor,
        )

        world = _KinWorld()
        chunk = ActionChunkCompiler().compile(
            [_a(2, 45.0, "deg")], Pose2D(0.0, 0.0, 0.0))
        plan = TrajectoryPlanner().plan(chunk)
        result = PhysicalTrajectoryExecutor(
            world.publish, world.get_pose, world.get_velocity,
            control_hz=10.0, wall_clock=world.clock, sleep=world.sleep,
        ).execute(plan)
        assert result.status == "COMPLETED"
        moving = [vx for vx, _ in world.commands if vx != 0.0]
        assert moving == []
        assert result.final_pose.yaw == pytest.approx(math.pi / 4, abs=0.1)

    def test_physical_deadline_publishes_zero(self) -> None:
        from dimos.navigation.experimental.active_vln.flash_motion import (
            PhysicalTrajectoryExecutor,
        )

        world = _KinWorld()
        chunk = ActionChunkCompiler().compile(
            [_a(1, 75.0, "cm")], Pose2D(0.0, 0.0, 0.0))
        plan = TrajectoryPlanner().plan(chunk)
        result = PhysicalTrajectoryExecutor(
            world.publish, world.get_pose, world.get_velocity,
            control_hz=10.0, wall_clock=world.clock, sleep=world.sleep,
        ).execute(plan, deadline_monotonic=-1.0)
        assert result.status == "TIMEOUT"
        assert world.commands[-1] == (0.0, 0.0)


def test_usd_occupancy_map_uses_full_sweep_contract() -> None:
    from dimos.simulation.isaac_go2.usd_collision import USDOccupancyMap

    obs = np.zeros((100, 100), dtype=np.uint8)
    support = np.ones((100, 100), dtype=np.uint8)
    obs[50, 50] = 1
    grid = USDOccupancyMap(obs, support, (-2.5, -2.5), 0.05,
                           (-0.15, 0.15, -0.15, 0.15))
    assert grid.pose_reason(1.0, 0.0, 0.0) is None
    assert grid.swept_reason((1.0, 0.0), (-1.0, 0.0), 0.0, 0.0) == \
        "occupied_footprint"
    assert grid.pose_reason(10.0, 0.0, 0.0) == "map_out_of_bounds"
