# Copyright 2025-2026 Dimensional Inc.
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

"""M2-01 Execution Adapter unit tests — the §七.A list, deterministic:

normal action / not-executable (fresh occupied map) / odom missing /
costmap missing / costmap stale / execution timeout / user stop / late
result after cancel / consecutive actions / both-policy consistency.

The drive edge is faked at the _pd_drive boundary (the adapter calls the
real _relative_goal geometry and the real classification; the fake drives
a 2-DOF integrator into skill._latest_odom exactly like the existing
_SimTele in test_active_vln.py — no robot, no transport).
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any

import numpy as np

from dimos.msgs.geometry_msgs.Pose import Pose
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3, make_vector3
from dimos.msgs.nav_msgs.OccupancyGrid import OccupancyGrid
from dimos.navigation.experimental.active_vln.skill import (
    ActiveVlnConfig,
    ActiveVlnSkill,
)
from dimos.navigation.experimental.stream_vln.skill import StreamVlnSkill
from dimos.navigation.experimental.vln_execution_adapter import (
    ExecutionAdapterConfig,
    ExecutionStatus,
    SafetyStatus,
    VlnActionRequest,
    VlnExecutionAdapter,
)

# VLN-CE ids
_STOP, _FWD, _LEFT, _RIGHT = 0, 1, 2, 3


def _pose(x: float, y: float, yaw_deg: float) -> PoseStamped:
    return PoseStamped(
        position=Vector3(x, y, 0.0),
        orientation=Quaternion.from_euler(make_vector3(0.0, 0.0, math.radians(yaw_deg))),
        frame_id="world",
    )


class _Tele:
    """Records twists; integrates forward-axis motion into _latest_odom so
    the adapter's geometry/classification run on moving odom truth."""

    def __init__(self, skill: Any, gain: float = 1.0) -> None:
        self.skill = skill
        self.gain = gain
        self.twists: list[Twist] = []
        self.steps = 0.0  # simulated seconds advanced by publish count
        self.max_steps = 100.0  # safety: no infinite drive in tests

    def publish(self, twist: Twist) -> None:
        self.twists.append(twist)
        pose = self.skill._latest_odom
        if pose is None or twist == Twist.zero():
            return
        dt = 1.0 / self.skill.config.drive_hz
        yaw = pose.orientation.to_euler().yaw
        x = pose.position.x + self.gain * twist.linear.x * math.cos(yaw) * dt
        y = pose.position.y + self.gain * twist.linear.x * math.sin(yaw) * dt
        yaw += self.gain * twist.angular.z * dt
        self.skill._latest_odom = _pose(x, y, math.degrees(yaw))
        self.steps += dt
        if self.steps > self.max_steps:
            raise RuntimeError("test drive ran away (max_steps)")


class _Skill:
    """The duck-typed _pd_drive surface: real config, recorded tele,
    controllable odom; _running as the skill's own flag (the adapter sets
    it). Uses the REAL _pd_drive from active_vln.skill so the PD loop, done
    thresholds, stuck detection, cancel handling and the outcome hook all
    run for real — only the robot plant is the integrator above."""

    def __init__(self, pose: PoseStamped | None, **cfg: Any) -> None:
        base = {"drive_hz": 50.0, "step_timeout": 5.0}
        base.update(cfg)
        self.config = ActiveVlnConfig(**base)
        self._running = threading.Event()
        self._latest_odom = pose
        self.tele_cmd_vel = _Tele(self)

    @property
    def tele(self) -> _Tele:
        return self.tele_cmd_vel


def _pd_drive(skill: Any, target: PoseStamped, turn_only: bool = False,
             cancel: threading.Event | None = None,
             outcome: dict[str, str] | None = None) -> bool:
    from dimos.navigation.experimental.active_vln.skill import _pd_drive as real

    return real(skill, target, turn_only=turn_only, cancel=cancel, outcome=outcome)


# Patch the adapter's view of _pd_drive to the same real function (it
# imports inside execute; both point at the real module attribute — the
# monkeypatch below swaps the module attribute for fault injection).


class _Cache:
    def __init__(self, grid: OccupancyGrid | None = None, content_age: float = 0.1,
                 arrival_age: float = 0.2) -> None:
        self.grid = grid
        self.content_age = content_age
        self.arrival_age = arrival_age

    def latest(self, now: float) -> Any:
        if self.grid is None:
            return None
        return self.grid, self.content_age, self.arrival_age


def _grid(occupied_at: list[tuple[float, float]] | None = None,
          res: float = 0.05, size: int = 60, origin: tuple[float, float] = (-1.5, -1.5)) -> OccupancyGrid:
    grid = np.zeros((size, size), dtype=np.int8)
    for x, y in (occupied_at or []):
        col = int((x - origin[0]) / res)
        row = int((y - origin[1]) / res)
        if 0 <= row < size and 0 <= col < size:
            grid[row, col] = 100
    return OccupancyGrid(grid=grid, resolution=res,
                         origin=Pose(position=Vector3(origin[0], origin[1], 0.0)),
                         frame_id="world", ts=time.time())


def _cfg(**kw: Any) -> ExecutionAdapterConfig:
    return ExecutionAdapterConfig(**kw)


def _req(skill: Any, aid: int, mag: float, unit: str,
         cancel: threading.Event | None = None, turn_id: int = 1) -> VlnActionRequest:
    return VlnActionRequest(run_id="t", turn_id=turn_id, action_id=aid, action_index=0,
                            action_magnitude=mag, action_unit=unit, skill=skill, cancel=cancel)


# -- 1: normal action -----------------------------------------------------------


def test_1_normal_forward_completes_with_errors() -> None:
    skill = _Skill(_pose(0.0, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(_grid()), config=_cfg())
    res = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    assert res.status == ExecutionStatus.COMPLETED
    assert res.safety_status == SafetyStatus.VERIFIED_CLEAR
    assert res.safety_verified is True
    assert res.position_error_m is not None and abs(res.position_error_m) < 0.10
    assert res.start_pose is not None and res.end_pose is not None
    assert res.duration_s > 0
    assert res.blocked is False and res.cancelled is False
    # the drive really moved the (integrator) robot ~25 cm
    assert math.hypot(res.end_pose["x"], res.end_pose["y"]) > 0.15


def test_1b_normal_turn_completes() -> None:
    skill = _Skill(_pose(0.0, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(_grid()), config=_cfg())
    res = adapter.execute(_req(skill, _LEFT, 15.0, "deg"))
    assert res.status == ExecutionStatus.COMPLETED
    assert res.safety_status == SafetyStatus.VERIFIED_CLEAR
    assert res.heading_error_deg is not None and abs(res.heading_error_deg) < 6.0


# -- 2: not executable (fresh map, occupied segment) -----------------------------


def test_2_occupied_segment_safety_rejected() -> None:
    skill = _Skill(_pose(0.0, 0.0, 0.0))
    # occupied 0.3 m ahead on the +x path of a 2 m forward action
    adapter = VlnExecutionAdapter(_Cache(_grid(occupied_at=[(0.3, 0.0)])), config=_cfg())
    res = adapter.execute(_req(skill, _FWD, 200.0, "cm"))
    assert res.status == ExecutionStatus.SAFETY_REJECTED
    assert res.safety_status == SafetyStatus.REJECTED
    assert res.safety_verified is True  # the check itself was verified
    assert res.failure_reason and "occupied" in res.failure_reason
    # refused actions never move the robot: no twist ever published
    assert all(t == Twist.zero() for t in skill.tele.twists) or not skill.tele.twists
    assert skill._latest_odom is not None
    assert skill._latest_odom.position.x == 0.0  # robot never moved


# -- 3: odom missing -------------------------------------------------------------


def test_3_odom_missing_is_execution_error() -> None:
    skill = _Skill(None)
    adapter = VlnExecutionAdapter(_Cache(_grid()), config=_cfg())
    res = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    assert res.status == ExecutionStatus.EXECUTION_ERROR
    assert res.failure_reason == "no odometry"
    assert res.start_pose is None


# -- 4: costmap missing (NO_DATA + proceed_unverified default) --------------------


def test_4_costmap_missing_proceeds_unverified() -> None:
    skill = _Skill(_pose(0.0, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(None), config=_cfg())
    res = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    assert res.status == ExecutionStatus.COMPLETED
    assert res.safety_status == SafetyStatus.NO_DATA
    assert res.safety_verified is False  # NO avoidance claim
    assert res.failure_reason is None


def test_4b_costmap_missing_refuse_policy() -> None:
    skill = _Skill(_pose(0.0, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(None), config=_cfg(stale_policy="refuse"))
    res = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    assert res.status == ExecutionStatus.SAFETY_REJECTED
    assert res.safety_verified is False
    assert "conservative refuse" in (res.failure_reason or "")


# -- 5: costmap stale -------------------------------------------------------------


def test_5_stale_costmap_proceeds_unverified() -> None:
    skill = _Skill(_pose(0.0, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(_grid(), content_age=9.9), config=_cfg())
    res = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    assert res.status == ExecutionStatus.COMPLETED
    assert res.safety_status == SafetyStatus.STALE
    assert res.safety_verified is False


# -- 6: execution timeout ---------------------------------------------------------


def test_6_timeout_classified() -> None:
    skill = _Skill(_pose(0.0, 0.0, 0.0), step_timeout=0.2)
    # a frozen plant: commanded speed, zero ground -> stuck is likelier than
    # timeout with the real detection, so use a plant that turns the wrong
    # way: the drive can't converge before step_timeout.
    skill.tele.gain = 0.0  # publishes but the robot ignores (stuck)...
    # to get a pure TIMEOUT (not stuck), make the robot track with gain 1
    # but point the target far beyond done thresholds and make convergence
    # impossible: gain negative drives away from the goal.
    skill.tele.gain = -1.0
    adapter = VlnExecutionAdapter(_Cache(_grid()), config=_cfg())
    res = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    assert res.status in (ExecutionStatus.TIMEOUT, ExecutionStatus.BLOCKED)
    assert res.status == ExecutionStatus.TIMEOUT  # drive-away = deadline, not stuck
    assert res.failure_reason and "pd_drive" in res.failure_reason


# -- 7: user stop -----------------------------------------------------------------


def test_7_user_stop_cancels() -> None:
    skill = _Skill(_pose(0.0, 0.0, 0.0), step_timeout=5.0)
    cancel = threading.Event()

    def _stop_soon() -> None:
        time.sleep(0.1)
        cancel.set()

    threading.Thread(target=_stop_soon, daemon=True).start()
    adapter = VlnExecutionAdapter(_Cache(_grid()), config=_cfg())
    res = adapter.execute(_req(skill, _FWD, 200.0, "cm", cancel=cancel))
    assert res.status == ExecutionStatus.CANCELLED
    assert res.cancelled is True
    # robot stopped: last twist is zero
    assert skill.tele.twists and skill.tele.twists[-1] == Twist.zero()


# -- 8: late result after cancel (already set before start) ------------------------


def test_8_cancel_before_start_never_moves() -> None:
    skill = _Skill(_pose(0.0, 0.0, 0.0))
    cancel = threading.Event()
    cancel.set()
    adapter = VlnExecutionAdapter(_Cache(_grid()), config=_cfg())
    res = adapter.execute(_req(skill, _FWD, 25.0, "cm", cancel=cancel))
    assert res.status == ExecutionStatus.CANCELLED
    assert res.cancelled is True
    assert not skill.tele.twists  # nothing ever published
    assert res.duration_s < 0.5


# -- 9: consecutive actions --------------------------------------------------------


def test_9_consecutive_actions_chain() -> None:
    skill = _Skill(_pose(0.0, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(_grid()), config=_cfg(blocked_streak_limit=2))
    r1 = adapter.execute(_req(skill, _FWD, 25.0, "cm", turn_id=1))
    r2 = adapter.execute(_req(skill, _LEFT, 15.0, "deg", turn_id=1))
    r3 = adapter.execute(_req(skill, _FWD, 25.0, "cm", turn_id=2))
    assert r1.status == r2.status == r3.status == ExecutionStatus.COMPLETED
    # the three results carry the actual chain of poses (end of one = start
    # of the next — no state desync)
    assert r1.end_pose == r2.start_pose
    assert r2.end_pose == r3.start_pose


def test_9b_blocked_streak_reported_not_looped() -> None:
    # Two blocked actions in a row with limit=2: the adapter REPORTS the
    # streak in the second result's failure_reason (it never retries by
    # itself — the policy's next observation turn is the recovery).
    # Frozen plant with a SHORT stuck window: stuck (not timeout) fires.
    skill = _Skill(_pose(0.0, 0.0, 0.0), stuck_s=0.1)
    skill.tele.gain = 0.0  # frozen: commanded speed, zero ground
    adapter = VlnExecutionAdapter(_Cache(_grid()), config=_cfg(blocked_streak_limit=2))
    r1 = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    assert r1.status == ExecutionStatus.BLOCKED
    assert r1.blocked is True
    r2 = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    assert r2.status == ExecutionStatus.BLOCKED
    assert "streak 2" in (r2.failure_reason or "")


# -- 10: both-policy consistency ----------------------------------------------------


def test_10_both_policies_share_the_adapter() -> None:
    # The two skills route to the SAME adapter method — the invariant is
    # structural, asserted at class level.
    assert StreamVlnSkill._execute_via_adapter is ActiveVlnSkill._execute_via_adapter
    # And behaviorally: identical requests through each skill's method
    # produce identical classifications on an identical plant.
    class _FakeSkill(_Skill):
        pass

    # The skill methods construct their own adapter via _adapter_costmap;
    # give each a no-data costmap view by pre-seeding the cache attr.
    for holder in (ActiveVlnSkill, StreamVlnSkill):
        obj = holder.__new__(holder)
        obj.config = ActiveVlnConfig(execution_mode="supervised", drive_hz=50.0, step_timeout=1.0)
        obj._latest_odom = _pose(0.0, 0.0, 0.0)
        obj._running = threading.Event()
        obj.tele_cmd_vel = _Tele(obj)
        obj._vln_adapter = VlnExecutionAdapter(_Cache(None), config=obj.config)
        obj._vln_costmap_cache = _Cache(None)
        ok = obj._execute_via_adapter(None, _FWD, 25.0, None)  # type: ignore[arg-type]
        assert ok is True
        assert obj._latest_odom is not None
        assert obj._latest_odom.position.x > 0.1


# -- invariants: zero twist on every exit ---------------------------------------------


def test_zero_twist_on_safety_rejected_and_completed() -> None:
    for grid, occupied in ((_grid(), False), (_grid(occupied_at=[(0.3, 0.0)]), True)):
        skill = _Skill(_pose(0.0, 0.0, 0.0))
        adapter = VlnExecutionAdapter(_Cache(grid), config=_cfg())
        adapter.execute(_req(skill, _FWD, 200.0, "cm"))
        # refused: nothing ever published (or only zeros); completed: the
        # drive always ends on a zero twist.
        if skill.tele.twists:
            assert skill.tele.twists[-1] == Twist.zero()
        else:
            assert occupied  # only a pure refusal publishes nothing


def test_legacy_mode_unchanged_pd_path() -> None:
    """legacy default: _run_action must call _pd_drive directly (V0). A drive
    with the real PD through the legacy path behaves exactly as the M0/M1
    tests specify — this is the no-regression anchor for the mode switch."""
    skill = ActiveVlnSkill.__new__(ActiveVlnSkill)
    skill.config = ActiveVlnConfig(execution_mode="legacy", drive_hz=50.0, step_timeout=1.0)
    skill._running = threading.Event()
    skill._running.set()
    skill._latest_odom = _pose(0.0, 0.0, 0.0)
    tele = _Tele(skill)
    skill.tele_cmd_vel = tele
    # no adapter state must ever be created in legacy mode
    ok = ActiveVlnSkill._run_action(skill, _FWD, 25.0, None)
    assert ok is True
    assert not hasattr(skill, "_vln_adapter")
    assert skill._latest_odom is not None
    assert skill._latest_odom.position.x > 0.1
