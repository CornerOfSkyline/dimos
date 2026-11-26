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

"""M2-02-GATE phase 2: the RecoverySupervisor's no-progress detection.

The gate's six distinctions, each asserted as the CORRECT behavior (the
pre-fix code fails the two RED cases — its no-progress check is
position-only and per-turn, so:

- RED-1: a legitimate stretch of EFFECTIVE in-place turns (each really
  rotating 45°, 2cm drift) accumulates no-progress (per-turn displacement
  0.02 < 0.05) and HALTs after the budget — reasonable turning must not be
  read as stuck;
- RED-2: a slow net creep (0.04m per turn, real net translation 0.24m over
  6 turns) also accumulates (per-turn 0.04 < 0.05) and HALTs — net motion
  is progress.

Cases the pre-fix code already gets right (kept as regression guards):
- same-direction repeats with NO effective motion -> bounded HALT;
- left/right turn oscillation with net-zero pose -> bounded HALT;
- blocked-then-turn-elsewhere recovers (blocked streak resets, no HALT);
- turn-then-forward routes never HALT.

Semantics fixed by this gate: the supervisor measures MOTION progress
(net translation from an anchor, or a net-rotation ratchet since the
anchor) — never TASK progress (no task-goal coordinates exist for
free-form route instructions; that distinction is documented, not
guessed).
"""

from __future__ import annotations

from typing import Any

from dimos.navigation.experimental.vln_execution_adapter import (
    Disposition,
    ExecutionStatus,
    RecoveryConfig,
    RecoverySupervisor,
    VlnActionResult,
)


def _completed(turn_id: int, end_pose: dict[str, Any]) -> VlnActionResult:
    return VlnActionResult(
        status=ExecutionStatus.COMPLETED,
        commanded_action={"action_id": 1, "action_magnitude": 25.0, "action_unit": "cm"},
        run_id="gate",
        turn_id=turn_id,
        action_id=1,
        action_index=0,
        end_pose=end_pose,
    )


def _blocked(turn_id: int, end_pose: dict[str, Any]) -> VlnActionResult:
    return VlnActionResult(
        status=ExecutionStatus.BLOCKED,
        commanded_action={"action_id": 1, "action_magnitude": 50.0, "action_unit": "cm"},
        run_id="gate",
        turn_id=turn_id,
        action_id=1,
        action_index=0,
        end_pose=end_pose,
        blocked=True,
        failure_reason="pd_drive: stuck",
    )


# -- RED-1: effective in-place turns must not accumulate no-progress --------


def test_consecutive_effective_turns_do_not_halt() -> None:
    """Seven consecutive EFFECTIVE 45° in-place turns (2cm drift each — the
    policy is looking around / reorienting, each turn really rotates): no
    HALT. The pre-fix code HALTs at the 6th (per-turn displacement 0.02 <
    0.05 six times in a row)."""
    sup = RecoverySupervisor()
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    d = None
    for i in range(1, 8):
        yaw = i * 45.0
        pose = {"x": 0.02 * i, "y": 0.0, "yaw_deg": yaw}
        d = sup.observe(_completed(i, pose), end_pose=pose)
    assert d is not None and d != Disposition.HALT_AND_REPORT, (
        f"legitimate turn-only stretch halted: {sup.halt_reason()}"
    )


def test_single_15deg_turn_steps_are_progress() -> None:
    """The smallest VLN turn step (15°) is an effective turn: with a budget
    of 1, three consecutive effective 15° turns must not HALT (the pre-fix
    code HALTs on the second — displacement 0.01 < 0.05 twice)."""
    sup = RecoverySupervisor(RecoveryConfig(no_progress_turn_budget=1))
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    d = None
    for i in range(1, 4):
        pose = {"x": 0.01 * i, "y": 0.0, "yaw_deg": i * 15.0}
        d = sup.observe(_completed(i, pose), end_pose=pose)
    assert d is not None and d != Disposition.HALT_AND_REPORT, (
        f"effective 15° turns halted: {sup.halt_reason()}"
    )


# -- RED-2: slow net creep is progress ---------------------------------------


def test_slow_net_creep_is_progress() -> None:
    """Each turn nets only 0.04m (< min_progress_m) but the run CREEPS a
    real 0.24m over 6 turns: net motion is progress — no HALT. The pre-fix
    code measures per-turn displacement only and HALTs at the 5th."""
    sup = RecoverySupervisor()
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    d = None
    for i in range(1, 7):
        pose = {"x": 0.04 * i, "y": 0.0, "yaw_deg": 0.0}
        d = sup.observe(_completed(i, pose), end_pose=pose)
    assert d is not None and d != Disposition.HALT_AND_REPORT, (
        f"slow net creep halted: {sup.halt_reason()}"
    )


# -- regression guards: the bounded side must stay bounded --------------------


def test_same_direction_no_motion_still_halts() -> None:
    """Case 3 — repeated actions, COMPLETED, with NO effective motion (no
    translation, no rotation): bounded HALT at the budget."""
    sup = RecoverySupervisor(RecoveryConfig(no_progress_turn_budget=3))
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    d = None
    for i in range(1, 5):
        pose = {"x": 0.0, "y": 0.0, "yaw_deg": 0.0}
        d = sup.observe(_completed(i, pose), end_pose=pose)
    assert d == Disposition.HALT_AND_REPORT
    assert "no-progress" in sup.halt_reason() or "no effective motion" in sup.halt_reason()


def test_turn_oscillation_halts_bounded() -> None:
    """Case 4 — left/right turn oscillation, net-zero pose (45° each way,
    2cm wobble): bounded HALT. The fix reads this through the net-rotation
    ratchet: the first 45° registers, the swings back never advance it."""
    sup = RecoverySupervisor(RecoveryConfig(no_progress_turn_budget=3))
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    d = None
    yaw = 0.0
    for i in range(1, 9):
        yaw += 45.0 if i % 2 == 1 else -45.0
        pose = {"x": 0.02 if i % 2 else 0.0, "y": 0.0, "yaw_deg": yaw}
        d = sup.observe(_completed(i, pose), end_pose=pose)
    assert d == Disposition.HALT_AND_REPORT, "net-zero oscillation must stay bounded"


def test_oscillation_with_drift_ratchet_not_defeated() -> None:
    """Oscillation whose heading nets a 3° drift per swing: the ratchet needs
    min_turn_progress_deg of NET rotation per registration, so a 3°-per-pair
    ratchet never registers — still bounded HALT."""
    sup = RecoverySupervisor(RecoveryConfig(no_progress_turn_budget=3))
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    d = None
    yaw = 0.0
    for i in range(1, 9):
        yaw += 48.0 if i % 2 == 1 else -45.0  # +3° net per pair
        pose = {"x": 0.01, "y": 0.0, "yaw_deg": yaw}
        d = sup.observe(_completed(i, pose), end_pose=pose)
    assert d == Disposition.HALT_AND_REPORT


# -- case 5: blocked, then elsewhere ------------------------------------------


def test_blocked_then_turn_elsewhere_recovers() -> None:
    """Case 5 — a blocked forward, then an effective turn to try another
    direction: the turn is motion progress (no no-progress accumulation),
    the blocked streak resets on the COMPLETED turn, no HALT."""
    sup = RecoverySupervisor(RecoveryConfig(blocked_budget=2))
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    d1 = sup.observe(_blocked(1, {"x": 0.05, "y": 0.0, "yaw_deg": 0.0}),
                     end_pose={"x": 0.05, "y": 0.0, "yaw_deg": 0.0})
    assert d1 == Disposition.REOBSERVE
    d2 = sup.observe(_completed(2, {"x": 0.06, "y": 0.0, "yaw_deg": 45.0}),
                     end_pose={"x": 0.06, "y": 0.0, "yaw_deg": 45.0})
    assert d2 == Disposition.CONTINUE
    assert sup.blocked_streak() == 0


def test_turn_then_forward_route_never_halts() -> None:
    """A realistic mixed route — turn 45°, blocked forward, turn 45° again,
    forward completes — never HALTs at any point."""
    sup = RecoverySupervisor(RecoveryConfig(blocked_budget=2,
                                            no_progress_turn_budget=3))
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    seq = [
        _completed(1, {"x": 0.02, "y": 0.0, "yaw_deg": 45.0}),
        _blocked(2, {"x": 0.05, "y": 0.0, "yaw_deg": 45.0}),
        _completed(3, {"x": 0.04, "y": 0.0, "yaw_deg": 90.0}),
        _completed(4, {"x": 0.30, "y": 0.0, "yaw_deg": 90.0}),
    ]
    for res in seq:
        d = sup.observe(res, end_pose=res.end_pose)
        assert d != Disposition.HALT_AND_REPORT, sup.halt_reason()


# -- per-run reset of the new motion state ------------------------------------


def test_motion_state_resets_per_run() -> None:
    """Run A drives the no-progress counter to the edge; begin_run resets
    the anchor/rotation ratchet too — run B starts clean (no leak)."""
    sup = RecoverySupervisor(RecoveryConfig(no_progress_turn_budget=3))
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    yaw = 0.0
    for i in range(1, 4):  # three no-progress observations
        yaw += 45.0 if i % 2 == 1 else -45.0
        pose = {"x": 0.0, "y": 0.0, "yaw_deg": yaw}
        sup.observe(_completed(i, pose), end_pose=pose)
    # a fresh run: the first effective turn must read as progress again
    sup.begin_run({"x": 5.0, "y": 5.0, "yaw_deg": 0.0})
    d = sup.observe(_completed(1, {"x": 5.02, "y": 5.0, "yaw_deg": 45.0}),
                    end_pose={"x": 5.02, "y": 5.0, "yaw_deg": 45.0})
    assert d == Disposition.CONTINUE
    assert sup.halt_reason()  # the old counter is not consulted post-reset


# -- the honest boundary: motion progress is NOT task progress ----------------


def test_motion_progress_never_claims_task_progress() -> None:
    """The supervisor's progress notion is MOTION (net translation /
    rotation) — it has no task-goal coordinates and never reads or claims
    any. A translation that would move AWAY from any hypothetical goal is
    still (honest) motion progress: recorded as such, not as task success."""
    sup = RecoverySupervisor(RecoveryConfig(no_progress_turn_budget=1))
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    # a "backward" net displacement is motion progress, not task regression
    d = sup.observe(_completed(1, {"x": -0.30, "y": 0.0, "yaw_deg": 0.0}),
                    end_pose={"x": -0.30, "y": 0.0, "yaw_deg": 0.0})
    assert d == Disposition.CONTINUE
