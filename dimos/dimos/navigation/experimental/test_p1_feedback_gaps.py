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

"""M2-02 phase 1: reproduce the M2-01 feedback-credibility gaps BEFORE the
fix, per the evidence-first rule. Each test asserts the CORRECT behavior —
at the M2-01 baseline HEAD each fails (the pre-fix log is the evidence), and
the fixes turn them green.

Gaps under test (from the task §三):
1. Costmap wiring: the skills never declare a global_costmap In port —
   the adapter's getattr(self, "global_costmap", None) is always None in
   a real skill, so the supervised pre-check NEVER sees the stack's live
   map (the M2-01 live runs only worked because the demo driver
   subscribed on its own — recorded in the M2-01 report as a known gap).
2. Safety semantics: UNKNOWN (-1) cells and out-of-map samples fall
   through `>= 50` as "free" — an unverifiable path is silently
   VERIFIED_CLEAR; a frame mismatch is never checked.
3. Measurement: forward progress projects the world displacement onto the
   END heading (should be the INITIAL heading), and lateral offset / goal
   error are never reported.
4. Correlation: results carry no run/turn/action identity and the
   blocked-streak counter leaks across runs on the cached adapter.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any

import numpy as np

from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3, make_vector3
from dimos.msgs.nav_msgs.OccupancyGrid import CostValues, OccupancyGrid
from dimos.navigation.experimental.active_vln.skill import (
    ActiveVlnConfig,
    ActiveVlnSkill,
)
from dimos.navigation.experimental.vln_execution_adapter import (
    ExecutionAdapterConfig,
    ExecutionStatus,
    SafetyStatus,
    VlnActionRequest,
    VlnExecutionAdapter,
)

_FWD = 1
_LEFT = 2


def _pose(x: float, y: float, yaw_deg: float) -> PoseStamped:
    return PoseStamped(
        position=Vector3(x, y, 0.0),
        orientation=Quaternion.from_euler(make_vector3(0.0, 0.0, math.radians(yaw_deg))),
        frame_id="world",
    )


class _Tele:
    """A crafted-pose drive: _pd_drive is replaced on the module so the
    adapter's measurement runs against an EXACT end pose (deterministic,
    no plant simulation needed for the projection semantics)."""

    def __init__(self, skill: Any) -> None:
        self.skill = skill
        self.twists: list[Twist] = []
        self.end_pose: PoseStamped | None = None

    def publish(self, twist: Twist) -> None:
        self.twists.append(twist)


class _CraftedSkill:
    """The adapter's duck-typed surface with a scripted drive outcome."""

    def __init__(self, start: PoseStamped, end: PoseStamped | None = None) -> None:
        self.config = ActiveVlnConfig(drive_hz=50.0, step_timeout=5.0)
        self._running = threading.Event()
        self._running.set()
        self._latest_odom = start
        self.tele_cmd_vel = _Tele(self)
        self._end = end

    def move_to_end(self) -> None:
        if self._end is not None:
            self._latest_odom = self._end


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


def _grid(cells: np.ndarray, res: float = 0.05,
          origin: tuple[float, float] = (-1.5, -1.5)) -> OccupancyGrid:
    return OccupancyGrid(
        grid=cells.astype(np.int8), resolution=res,
        origin=PoseStamped(position=Vector3(origin[0], origin[1], 0.0)).pose
        if False else None or _origin_pose(origin),
        frame_id="world", ts=time.time(),
    )


def _origin_pose(origin: tuple[float, float]):
    from dimos.msgs.geometry_msgs.Pose import Pose

    return Pose(position=Vector3(origin[0], origin[1], 0.0))


def _free_grid(size: int = 60) -> OccupancyGrid:
    return _grid(np.zeros((size, size)))


def _req(skill: Any, aid: int, mag: float, unit: str, run_id: str = "r1",
         turn_id: int = 1, idx: int = 0,
         cancel: threading.Event | None = None) -> VlnActionRequest:
    return VlnActionRequest(run_id=run_id, turn_id=turn_id, action_id=aid,
                            action_index=idx, action_magnitude=mag,
                            action_unit=unit, skill=skill, cancel=cancel)


# -- P1-A: the skills must actually receive the stack's costmap -------------------


def test_p1a_skills_declare_the_costmap_in_port() -> None:
    """The supervised pre-check is only trustworthy if the REAL skill can
    receive global_costmap. Both skill classes must declare the In port
    (autoconnect wires it by name+type to CostMapper in the agentic
    stacks); without it, getattr(self, "global_costmap", None) is always
    None and every live pre-check degrades to NO_DATA silently."""
    import dimos.navigation.experimental.stream_vln.skill as stream_mod

    # In[T] is a descriptor whose class-level entry is None until the
    # module is deployed — the declaration lives in __dict__ membership and
    # in __annotations__ (both must be present).
    assert "global_costmap" in ActiveVlnSkill.__dict__, (
        "ActiveVlnSkill declares no global_costmap In port"
    )
    assert "global_costmap" in ActiveVlnSkill.__annotations__
    assert "global_costmap" in stream_mod.StreamVlnSkill.__dict__, (
        "StreamVlnSkill declares no global_costmap In port"
    )
    assert "global_costmap" in stream_mod.StreamVlnSkill.__annotations__


def test_p1a2_real_skill_start_subscribes_the_cache() -> None:
    """start() must wire the live grid into the adapter's cache — a real
    port declared but never subscribed is the same NO_DATA hole. (The
    skill's start() is exercised with a stub In-port observable; the live
    end-to-end receipt is proven by the MuJoCo executor run.)"""
    from reactivex.subject import ReplaySubject

    skill = ActiveVlnSkill.__new__(ActiveVlnSkill)
    skill._running = threading.Event()
    skill._runtime = None
    disposed: list[Any] = []
    skill.register_disposable = lambda d: disposed.append(d)  # type: ignore[method-assign]
    subject = ReplaySubject()
    subject.transport = object()  # a live port: the wiring must subscribe  # type: ignore[attr-defined]
    skill.global_costmap = subject  # type: ignore[assignment]
    skill.config = ActiveVlnConfig(execution_mode="supervised")
    # The REAL wiring code path start() calls (start() itself needs the
    # full Module machinery — color_image transports etc. — which a __new__
    # instance does not have; _wire_costmap_cache is the exact body start
    # runs for this port).
    ActiveVlnSkill._wire_costmap_cache(skill)
    # a grid pushed on the live port must land in the adapter cache
    subject.on_next(_free_grid())
    cache = skill._adapter_costmap()
    latest = cache.latest(time.time())
    assert latest is not None, "the cache never received the pushed grid"
    grid = latest[0]
    assert grid is not None and grid.resolution == 0.05


# -- P1-B: unknown / out-of-map / frame-mismatch are NOT verified-clear ----------


def test_p1b_unknown_cells_are_not_verified_clear() -> None:
    """A path crossing UNKNOWN (-1) cells must never come back
    VERIFIED_CLEAR: unverifiable sample → UNVERIFIABLE, routed through the
    configured stale_policy (never a silent safety pass)."""
    cells = np.zeros((60, 60))
    # the unknown patch sits ON the +x path from (0,0) toward (0.5, 0):
    # samples cover cols 30..40 (x 0..0.5) and rows 27..33 (y ±0.15 margin)
    for col in range(30, 40):
        for row in range(27, 34):
            cells[row, col] = CostValues.UNKNOWN
    skill = _CraftedSkill(_pose(0.0, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(_grid(cells)), config=ExecutionAdapterConfig())
    res = adapter.execute(_req(skill, _FWD, 50.0, "cm"))
    assert res.safety_status != SafetyStatus.VERIFIED_CLEAR, (
        "an UNKNOWN path segment was silently verified clear"
    )
    assert res.safety_status == SafetyStatus.UNVERIFIABLE, res.safety_status


def test_p1b2_out_of_map_target_is_not_verified_clear() -> None:
    """A target beyond the map edge: cell_value returns UNKNOWN out of
    bounds — must be UNVERIFIABLE, not VERIFIED_CLEAR."""
    skill = _CraftedSkill(_pose(0.0, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(_free_grid(size=10)), config=ExecutionAdapterConfig())
    # 10 cells * 0.05 = 0.5 m map: a 2 m forward action leaves the map
    res = adapter.execute(_req(skill, _FWD, 200.0, "cm"))
    assert res.safety_status == SafetyStatus.UNVERIFIABLE, res.safety_status


def test_p1b3_unverifiable_follows_the_refuse_policy() -> None:
    """The explicit stale_policy governs unverifiable segments: refuse mode
    must SAFETY_REJECT (no silent upgrade), proceed mode must run with
    safety_verified=False."""
    cells = np.zeros((60, 60))
    cells[27:34, 30:40] = CostValues.UNKNOWN
    for policy, expect_status in (
        ("proceed_unverified", ExecutionStatus.COMPLETED),
        ("refuse", ExecutionStatus.SAFETY_REJECTED),
    ):
        skill = _CraftedSkill(_pose(0.0, 0.0, 0.0), end=_pose(0.2, 0.0, 0.0))
        adapter = VlnExecutionAdapter(
            _Cache(_grid(cells)),
            config=ExecutionAdapterConfig(stale_policy=policy),
        )
        # replace the real drive with the crafted end pose
        import dimos.navigation.experimental.active_vln.skill as _mod

        _orig = _mod._pd_drive
        _mod._pd_drive = lambda *a, _s=skill, **k: (_s.move_to_end(), True)[1]  # type: ignore[assignment]  # type: ignore[assignment]
        try:
            res = adapter.execute(_req(skill, _FWD, 50.0, "cm"))
        finally:
            _mod._pd_drive = _orig  # type: ignore[assignment]
        assert res.status == expect_status, (policy, res.status)
        assert res.safety_verified is False


def test_p1b4_frame_mismatch_is_not_verified_clear() -> None:
    """A grid whose frame_id disagrees with the robot's odom frame cannot
    be trusted for the robot's own path: UNVERIFIABLE (the two frames may
    be arbitrarily offset)."""
    grid = _free_grid()
    grid.frame_id = "some_other_frame"
    skill = _CraftedSkill(_pose(0.0, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(grid), config=ExecutionAdapterConfig())
    res = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    assert res.safety_status == SafetyStatus.UNVERIFIABLE, res.safety_status


# -- P1-C: measurement projects onto the INITIAL heading ------------------------


def test_p1c_forward_projects_onto_initial_heading() -> None:
    """Start (0,0,0°), end (0.25, 0.25, 90°) on a 25 cm forward request:
    forward-along-initial = 0.25 (not 0 — the M2-01 code projected onto the
    END heading and reported ~0); lateral = +0.25; heading drift = +90°."""
    skill = _CraftedSkill(_pose(0.0, 0.0, 0.0), end=_pose(0.25, 0.25, 90.0))
    adapter = VlnExecutionAdapter(_Cache(_free_grid()), config=ExecutionAdapterConfig())
    import dimos.navigation.experimental.active_vln.skill as _mod

    _orig = _mod._pd_drive
    _mod._pd_drive = lambda *a, _s=skill, **k: (_s.move_to_end(), True)[1]  # type: ignore[assignment]  # type: ignore[assignment]
    try:
        res = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    finally:
        _mod._pd_drive = _orig  # type: ignore[assignment]
    assert res.status == ExecutionStatus.COMPLETED
    assert res.position_error_m is not None
    assert abs(res.position_error_m - (0.25 - 0.25)) < 0.01, res.position_error_m
    assert res.lateral_offset_m is not None and abs(res.lateral_offset_m - 0.25) < 0.01
    assert res.heading_drift_deg is not None and abs(res.heading_drift_deg - 90.0) < 0.5


def test_p1c2_goal_position_error_reported() -> None:
    """The end pose's distance to the requested target (the target is
    0.25 m ahead of start) must be reported as goal_position_error_m."""
    skill = _CraftedSkill(_pose(0.0, 0.0, 0.0), end=_pose(0.10, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(_free_grid()), config=ExecutionAdapterConfig())
    import dimos.navigation.experimental.active_vln.skill as _mod

    _orig = _mod._pd_drive
    _mod._pd_drive = lambda *a, _s=skill, **k: (_s.move_to_end(), True)[1]  # type: ignore[assignment]  # type: ignore[assignment]
    try:
        res = adapter.execute(_req(skill, _FWD, 25.0, "cm"))
    finally:
        _mod._pd_drive = _orig  # type: ignore[assignment]
    assert res.goal_position_error_m is not None
    assert abs(res.goal_position_error_m - 0.15) < 0.01, res.goal_position_error_m


# -- P1-D: correlation identity + no cross-run streak leak ------------------------


def test_p1d_result_carries_correlation_identity() -> None:
    skill = _CraftedSkill(_pose(0.0, 0.0, 0.0), end=_pose(0.25, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(_free_grid()), config=ExecutionAdapterConfig())
    import dimos.navigation.experimental.active_vln.skill as _mod

    _orig = _mod._pd_drive
    _mod._pd_drive = lambda *a, _s=skill, **k: (_s.move_to_end(), True)[1]  # type: ignore[assignment]  # type: ignore[assignment]
    try:
        res = adapter.execute(_req(skill, _FWD, 25.0, "cm", run_id="run-7",
                                   turn_id=3, idx=2))
    finally:
        _mod._pd_drive = _orig  # type: ignore[assignment]
    assert res.run_id == "run-7"
    assert res.turn_id == 3
    assert res.action_index == 2
    assert res.action_id == _FWD
    assert res.cancelled is False


def test_p1d2_streak_does_not_leak_across_runs() -> None:
    """The adapter is cached per skill: run A ends with two BLOCKED actions,
    run B starts fresh — its first result must not carry run A's streak."""
    skill = _CraftedSkill(_pose(0.0, 0.0, 0.0))
    adapter = VlnExecutionAdapter(_Cache(_free_grid()),
                                  config=ExecutionAdapterConfig(blocked_streak_limit=2))
    import dimos.navigation.experimental.active_vln.skill as _mod

    _orig = _mod._pd_drive

    def _frozen(*a: Any, **k: Any) -> bool:
        return False  # every drive fails as blocked/stuck-like

    _mod._pd_drive = _frozen  # type: ignore[assignment]
    try:
        adapter.execute(_req(skill, _FWD, 25.0, "cm", run_id="run-a", turn_id=1))
        r2 = adapter.execute(_req(skill, _FWD, 25.0, "cm", run_id="run-a", turn_id=1))
        assert "streak 2" in (r2.failure_reason or ""), "streak must accumulate within a run"
        # a NEW run on the SAME cached adapter must start from zero:
        rb = adapter.execute(_req(skill, _FWD, 25.0, "cm", run_id="run-b", turn_id=1))
        assert "streak" not in (rb.failure_reason or ""), (
            f"the previous run's streak leaked into the new run: {rb.failure_reason}"
        )
    finally:
        _mod._pd_drive = _orig  # type: ignore[assignment]
