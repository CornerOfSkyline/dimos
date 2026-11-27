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

"""M2-02-GATE phase 1: the `progress_delta_m` semantics.

The gate's question: for each crafted odom outcome, does the feedback's
`progress_delta_m` report the ACTION-LEVEL DISPLACEMENT PROGRESS (the forward
displacement the action actually achieved, initial-heading projection), and is
it never confused with:

- lateral displacement (lateral_offset_m carries that),
- path travel distance (NOT computable from start/end poses alone — the
  result honestly has no path; only net displacement),
- the change in distance to the ACTION's own target (goal_distance_delta_m
  carries that; there is NO task-goal coordinate for free-form route
  instructions, so nothing here may be named "task progress"),
- the action execution error (position_error_m carries that).

Correct semantics asserted per case (the pre-fix code fails the ones marked
RED — its formula `max(0, -position_error_m)` reports only the OVERSHOOT
amount, so an under-completing action reports 0.0 progress):
- under-completion 0.22/0.25   -> 0.22 (RED pre-fix: 0.0)
- with lateral 0.05            -> 0.22 (RED pre-fix: 0.0)
- overshoot 0.30/0.25          -> 0.30 (RED pre-fix: 0.05)
- no move / lateral-only / backward / pure turns -> 0.0 (coincidentally
  correct pre-fix — kept as recorded boundary cases, documented as such)
- turn-then-forward            -> the forward leg reports its own 0.25
"""

from __future__ import annotations

import threading
from typing import Any

import pytest

from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.navigation.experimental.active_vln.skill import (
    ActiveVlnConfig,
    ActiveVlnSkill,
)
from dimos.navigation.experimental.test_p1_feedback_gaps import (
    _FWD,
    _LEFT,
    _Cache,
    _free_grid,
    _pose,
)


def _gate_skill() -> ActiveVlnSkill:
    """A real ActiveVlnSkill instance (no Module deploy): a REAL runtime, the
    REAL _run_action/_execute_via_adapter/_publish_execution_feedback chain —
    only the drive edge is the crafted skill's scripted end pose."""
    skill = ActiveVlnSkill.__new__(ActiveVlnSkill)
    skill.config = ActiveVlnConfig(execution_mode="supervised",
                                   drive_hz=50.0, step_timeout=5.0)
    skill._running = threading.Event()
    skill._running.set()
    skill._latest_image = None  # not on this path
    skill.tele_cmd_vel = None
    skill.tools_opened: list[str] = []
    skill.tools_closed: list[str] = []
    skill.tool_updates: list[Any] = []
    skill.start_tool = lambda name: skill.tools_opened.append(name)  # type: ignore[method-assign]
    skill.stop_tool = lambda name: skill.tools_closed.append(name)  # type: ignore[method-assign]
    skill.tool_update = lambda name, msg: skill.tool_updates.append((name, msg))  # type: ignore[method-assign]
    skill._recovery_sup = None  # type: ignore[attr-defined]
    skill._vln_adapter = None  # type: ignore[attr-defined]
    skill._last_execution_result = None  # type: ignore[attr-defined]
    from dimos.navigation.experimental.vln_task import VlnTaskRuntime

    skill._runtime = VlnTaskRuntime("active_vln")
    return skill


def _run_case(skill: ActiveVlnSkill, start: PoseStamped,
              end: PoseStamped, action_id: int, magnitude: float,
              *, turn_id: int = 1, action_index: int = 0) -> dict[str, Any]:
    """start/end crafted poses -> one real supervised action -> feedback.

    The drive edge is the ONLY fake: the module-level _pd_drive monkeypatch
    teleports the REAL skill's _latest_odom to the crafted end pose (the
    adapter reads req.skill._latest_odom, and req.skill IS this real skill —
    an earlier draft moved a separate crafted object's odom and the adapter
    measured nothing; caught while reading the RED output)."""
    import dimos.navigation.experimental.active_vln.skill as _mod

    skill._latest_odom = start
    _orig = _mod._pd_drive
    _mod._pd_drive = (  # type: ignore[assignment]
        lambda *a, _s=skill, _e=end, **k: (setattr(_s, "_latest_odom", _e), True)[1]
    )
    try:
        handle = skill._runtime.begin("gate case", 50)
        assert handle is not None
        skill._runtime.mark_running(handle)
        skill._run_action(action_id, magnitude, handle,
                          turn_id=turn_id, action_index=action_index)
        skill._publish_execution_feedback(handle)
        snap = skill._runtime.snapshot(handle.run_id)
        handle.finish("COMPLETED", "GATE_CASE_DONE")  # settle: the next case may begin
    finally:
        _mod._pd_drive = _orig  # type: ignore[assignment]
    assert snap is not None and snap.last_feedback is not None
    return snap.last_feedback


@pytest.fixture()
def gate() -> ActiveVlnSkill:
    skill = _gate_skill()
    skill._vln_costmap_cache = _Cache(_free_grid(60))  # type: ignore[attr-defined]
    return skill


# -- the gate's crafted odom outcomes ----------------------------------------


def test_under_completion_reports_achieved_displacement(gate) -> None:
    """Request forward 0.25m, achieve 0.22m: action-level displacement
    progress is 0.22 (the RED pre-fix value: 0.0 — the old formula reported
    the overshoot, and an under-completing action reported none)."""
    skill = gate
    fb = _run_case(skill, _pose(0, 0, 0), _pose(0.22, 0, 0),
                   _FWD, 25.0, turn_id=1)
    assert fb["progress_delta_m"] == pytest.approx(0.22, abs=0.005), fb
    assert fb["position_error_m"] == pytest.approx(0.03, abs=0.005), fb


def test_under_completion_with_lateral(gate) -> None:
    """Achieve 0.22 forward AND 0.05 lateral: forward progress 0.22; the
    lateral excursion is lateral_offset_m, never forward progress."""
    skill = gate
    fb = _run_case(skill, _pose(0, 0, 0), _pose(0.22, 0.05, 0),
                   _FWD, 25.0, turn_id=2)
    assert fb["progress_delta_m"] == pytest.approx(0.22, abs=0.005), fb
    lr = skill._last_execution_result  # type: ignore[attr-defined]
    assert lr.lateral_offset_m == pytest.approx(0.05, abs=0.005)
    # start 0.25 from the target, end hypot(0.03, 0.05)=0.058 from it:
    # the action got 0.192 closer to its OWN target
    assert lr.goal_distance_delta_m == pytest.approx(0.192, abs=0.015), lr


def test_overshoot_reports_achieved_displacement(gate) -> None:
    """Request 0.25m, achieve 0.30m: progress is the achieved 0.30 (the RED
    pre-fix value: 0.05 — the old formula reported only the overshoot)."""
    skill = gate
    fb = _run_case(skill, _pose(0, 0, 0), _pose(0.30, 0, 0),
                   _FWD, 25.0, turn_id=3)
    assert fb["progress_delta_m"] == pytest.approx(0.30, abs=0.005), fb
    assert fb["position_error_m"] == pytest.approx(-0.05, abs=0.005), fb


def test_no_move_reports_zero(gate) -> None:
    """Request 0.25m, achieve nothing: progress 0. (Passes pre-fix too — the
    old formula's zero is coincidental; recorded as a boundary case.)"""
    skill = gate
    fb = _run_case(skill, _pose(0, 0, 0), _pose(0, 0, 0),
                   _FWD, 25.0, turn_id=4)
    assert fb["progress_delta_m"] == pytest.approx(0.0, abs=0.005), fb


def test_lateral_only_is_not_forward_progress(gate) -> None:
    """Pure lateral excursion: forward progress 0; lateral_offset_m = 0.25;
    goal_distance_delta shows the action got no closer to its own target."""
    skill = gate
    fb = _run_case(skill, _pose(0, 0, 0), _pose(0, 0.25, 0),
                   _FWD, 25.0, turn_id=5)
    assert fb["progress_delta_m"] == pytest.approx(0.0, abs=0.005), fb
    lr = skill._last_execution_result  # type: ignore[attr-defined]
    assert lr.lateral_offset_m == pytest.approx(0.25, abs=0.005)
    # pure lateral excursion: the action got FARTHER from its own target
    # (start 0.25 away, end hypot(0.25, 0.25)=0.354 away -> -0.104)
    assert lr.goal_distance_delta_m == pytest.approx(-0.104, abs=0.01), lr


def test_backward_is_not_forward_progress(gate) -> None:
    """The robot ends 0.20m BEHIND the start: forward progress floored at 0
    (a negative achieved displacement is not progress)."""
    skill = gate
    fb = _run_case(skill, _pose(0, 0, 0), _pose(-0.20, 0, 0),
                   _FWD, 25.0, turn_id=6)
    assert fb["progress_delta_m"] == pytest.approx(0.0, abs=0.005), fb
    lr = skill._last_execution_result  # type: ignore[attr-defined]
    assert lr.forward_progress_m == pytest.approx(-0.20, abs=0.005)  # signed


@pytest.mark.parametrize("deg", [15.0, 45.0, 90.0])
def test_pure_in_place_turns_report_zero_displacement(gate, deg: float) -> None:
    """Effective in-place turns 15/45/90°: displacement progress 0 (rotation
    is real MOTION progress — the supervisor's domain — but not DISPLACEMENT
    progress); heading_error_deg carries the rotation."""
    skill = gate
    fb = _run_case(skill, _pose(0, 0, 0), _pose(0, 0, deg),
                   _LEFT, deg, turn_id=7)
    assert fb["progress_delta_m"] == pytest.approx(0.0, abs=0.005), fb
    assert fb["heading_error_deg"] == pytest.approx(0.0, abs=0.01), fb


def test_turn_with_backward_drift_floors_at_zero(gate) -> None:
    """A turn whose drift is backwards (-0.03m): floored at 0."""
    skill = gate
    fb = _run_case(skill, _pose(0, 0, 0), _pose(-0.03, 0, 45.0),
                   _LEFT, 45.0, turn_id=8)
    assert fb["progress_delta_m"] == pytest.approx(0.0, abs=0.005), fb


def test_turn_then_forward_reports_each_leg(gate) -> None:
    """[turn left 90, forward 25cm]: the turn reports 0 displacement; the
    forward leg — measured in ITS OWN initial frame (facing +y after the
    turn) — reports 0.25. Per-action, never a batch blend."""
    skill = gate
    fb1 = _run_case(skill, _pose(0, 0, 0), _pose(0, 0, 90.0),
                    _LEFT, 90.0, turn_id=9, action_index=0)
    assert fb1["progress_delta_m"] == pytest.approx(0.0, abs=0.005), fb1
    fb2 = _run_case(skill, _pose(0, 0, 90.0), _pose(0, 0.25, 90.0),
                    _FWD, 25.0, turn_id=9, action_index=1)
    assert fb2["progress_delta_m"] == pytest.approx(0.25, abs=0.005), fb2


def test_goal_distance_delta_distinguishes_target_change(gate) -> None:
    """The change in distance to the action's OWN target is a separate,
    explicitly action-scoped number (start-to-target minus end-to-target) —
    never named or treated as task-goal progress (no task goal exists)."""
    skill = gate
    _run_case(skill, _pose(0, 0, 0), _pose(0.18, 0, 0),
              _FWD, 25.0, turn_id=10)
    lr = skill._last_execution_result  # type: ignore[attr-defined]
    # start was 0.25 from target; end is 0.07 from it -> got 0.18 closer
    assert lr.goal_distance_delta_m == pytest.approx(0.18, abs=0.01), lr
    assert lr.goal_position_error_m == pytest.approx(0.07, abs=0.01), lr
