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

"""The VLN Execution Adapter (M2-01): the "cerebellum" interface between
the VLN policies' semantic micro-actions and the robot's motion layer.

Position in the architecture (see artifacts/vln_m2/m2_01/design.md):

    VLN policy -> [Execution Adapter] -> _pd_drive (tele_cmd_vel)
                        |
                        +-> global_costmap feasibility pre-check
                        +-> structured per-action result

Honesty rules baked into the API (interface_spec.md §6):
* No obstacle claim is ever made without a VERIFIED fresh-costmap check:
  ``safety_verified`` is True only on VERIFIED_CLEAR / REJECTED.
* Missing or stale safety data follows an explicit conservative policy
  (proceed_unverified by default — the result says so; refuse mode for
  stricter environments). V0 (the legacy path) never claimed avoidance
  either; the adapter only makes the claim *checkable*.
* No internal retry loops: a failed action is reported as BLOCKED/TIMEOUT
  and the policy's next observation turn IS the recovery, bounded by the
  run's turn budget (M1 runtime untouched — action-level statuses never
  leak into the task state machine).
* Runs inside the skill's already-held CAP_MOVEMENT and publishes only on
  the skill's existing tele_cmd_vel: no new motion channel, no dual command.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
import threading
import time
from typing import Any, Protocol

from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.nav_msgs.OccupancyGrid import OccupancyGrid

# The planner's own obstacle threshold (gradient.py: obstacle_threshold=50).
_OCCUPIED_THRESHOLD = 50


class ExecutionStatus(str, Enum):
    """Action-level execution result — deliberately distinct from the M1
    task-level states (CREATED/RUNNING/…), per design.md §4."""

    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"
    SAFETY_REJECTED = "SAFETY_REJECTED"
    EXECUTION_ERROR = "EXECUTION_ERROR"


class SafetyStatus(str, Enum):
    NO_DATA = "NO_DATA"
    STALE = "STALE"
    VERIFIED_CLEAR = "VERIFIED_CLEAR"
    REJECTED = "REJECTED"


@dataclass
class VlnActionRequest:
    run_id: str
    turn_id: int
    action_id: int  # 0 stop, 1 forward, 2 left, 3 right (VLN-CE)
    action_index: int
    action_magnitude: float  # cm for forward, deg for turns
    action_unit: str  # "cm" | "deg" | "none"
    skill: Any  # duck-typed _pd_drive surface: _latest_odom/tele_cmd_vel/config/_running
    cancel: threading.Event | None = None


@dataclass
class VlnActionResult:
    status: ExecutionStatus
    commanded_action: dict[str, Any]
    executed_action: dict[str, Any] | None = None
    start_pose: dict[str, float] | None = None
    end_pose: dict[str, float] | None = None
    target_pose: dict[str, float] | None = None
    position_error_m: float | None = None
    heading_error_deg: float | None = None
    duration_s: float = 0.0
    blocked: bool = False
    cancelled: bool = False
    safety_status: SafetyStatus = SafetyStatus.NO_DATA
    safety_verified: bool = False
    failure_reason: str | None = None
    outcome_reason: str | None = None


class CostmapCache(Protocol):
    """latest(now) -> (grid, content_age_s, arrival_age_s) | None."""

    def latest(self, now: float) -> tuple[OccupancyGrid, float, float] | None: ...


@dataclass
class ExecutionAdapterConfig:
    costmap_max_age_s: float = 3.0
    stale_policy: str = "proceed_unverified"  # or "refuse"
    safety_margin_m: float = 0.15
    blocked_streak_limit: int = 3


def _pose_dict(pose: PoseStamped | None) -> dict[str, float] | None:
    if pose is None:
        return None
    yaw = pose.orientation.to_euler().yaw
    return {
        "x": pose.position.x,
        "y": pose.position.y,
        "yaw_deg": math.degrees(yaw),
    }


def _angle_delta(a: float, b: float) -> float:
    return (a - b + 180.0) % 360.0 - 180.0


class VlnExecutionAdapter:
    """Shared by active_vln and stream_vln (policy-agnostic).

    execute(request) -> VlnActionResult. Never raises for motion reasons:
    internal errors land as EXECUTION_ERROR with a reason, so a broken
    adapter can never wedge the policy loop.
    """

    def __init__(self, costmap: CostmapCache, *, config: Any) -> None:
        self._costmap = costmap
        self._cfg = config
        self._blocked_streak = 0

    # -- safety pre-check --------------------------------------------------

    def _safety_check(self, start: PoseStamped, target: PoseStamped,
                      turn_only: bool) -> tuple[SafetyStatus, str | None]:
        """Feasibility of the action segment against the latest costmap.

        VERIFIED_* only with fresh data; honest NO_DATA/STALE otherwise.
        Conservative both ways: an occupied cell on the segment rejects the
        action outright; missing data never upgrades to a safety claim.
        """
        latest = None
        try:
            latest = self._costmap.latest(time.time())
        except Exception:
            latest = None
        if latest is None:
            return SafetyStatus.NO_DATA, "no costmap available"
        grid, content_age_s, _arrival = latest
        if content_age_s > float(self._cfg.costmap_max_age_s):
            return SafetyStatus.STALE, f"costmap age {content_age_s:.1f}s > max {self._cfg.costmap_max_age_s}s"
        # Fresh: sample the segment (forward) or the turn disc.
        margin = float(self._cfg.safety_margin_m)
        try:
            n = max(2, int(math.hypot(target.position.x - start.position.x,
                                      target.position.y - start.position.y) / 0.05) + 1)
            samples: list[tuple[float, float]] = []
            if turn_only:
                # the robot's rotation footprint around its center
                for i in range(12):
                    ang = 2 * math.pi * i / 12
                    samples.append((start.position.x + (0.25 + margin) * math.cos(ang),
                                     start.position.y + (0.25 + margin) * math.sin(ang)))
                samples.append((start.position.x, start.position.y))
            else:
                for i in range(n):
                    t = i / (n - 1)
                    x = start.position.x + t * (target.position.x - start.position.x)
                    y = start.position.y + t * (target.position.y - start.position.y)
                    # perpendicular inflation: sample a left/right offset point too
                    samples.append((x, y))
                    dx = target.position.x - start.position.x
                    dy = target.position.y - start.position.y
                    length = math.hypot(dx, dy) or 1.0
                    px, py = -dy / length, dx / length
                    samples.append((x + px * margin, y + py * margin))
                    samples.append((x - px * margin, y - py * margin))
                # endpoints inflated radially
                for cx, cy in ((start.position.x, start.position.y),
                               (target.position.x, target.position.y)):
                    for ang in (0.0, math.pi / 2, math.pi, 3 * math.pi / 2):
                        samples.append((cx + margin * math.cos(ang), cy + margin * math.sin(ang)))
            for x, y in samples:
                if grid.cell_value(Vector3(x, y, 0.0)) >= _OCCUPIED_THRESHOLD:
                    return SafetyStatus.REJECTED, f"occupied cell on segment near ({x:.2f}, {y:.2f})"
            return SafetyStatus.VERIFIED_CLEAR, None
        except Exception as e:
            # A broken check is never a safety pass.
            return SafetyStatus.NO_DATA, f"safety check error: {e}"

    # -- main entry --------------------------------------------------------

    def execute(self, req: VlnActionRequest) -> VlnActionResult:
        commanded = {
            "action_id": req.action_id,
            "action_magnitude": req.action_magnitude,
            "action_unit": req.action_unit,
        }
        t0 = time.time()
        result = VlnActionResult(status=ExecutionStatus.EXECUTION_ERROR, commanded_action=commanded)
        try:
            return self._execute_inner(req, result, t0)
        except Exception as e:  # the adapter must never wedge the policy loop
            result.duration_s = time.time() - t0
            result.failure_reason = f"adapter error: {type(e).__name__}: {e}"
            return result

    def _execute_inner(self, req: VlnActionRequest, result: VlnActionResult, t0: float) -> VlnActionResult:
        skill = req.skill
        # 1) cancellation before anything moves
        if req.cancel is not None and req.cancel.is_set():
            result.status = ExecutionStatus.CANCELLED
            result.cancelled = True
            result.failure_reason = "cancelled before start"
            result.duration_s = time.time() - t0
            return result

        pose = getattr(skill, "_latest_odom", None)
        result.start_pose = _pose_dict(pose)
        if pose is None:
            result.status = ExecutionStatus.EXECUTION_ERROR
            result.failure_reason = "no odometry"
            result.duration_s = time.time() - t0
            return result

        # 2) semantic action -> local target (the same _relative_goal the
        # skills use in V0 — identical geometry, no behavior change).
        from dimos.navigation.experimental.active_vln.skill import _pd_drive, _relative_goal

        if req.action_unit == "cm":
            forward_m = req.action_magnitude / 100.0
            degrees = 0.0
        elif req.action_unit == "deg":
            forward_m = 0.0
            degrees = req.action_magnitude if req.action_id == 2 else -abs(req.action_magnitude)
        else:  # "none" (stop): nothing to execute
            result.status = ExecutionStatus.COMPLETED
            result.failure_reason = None
            result.executed_action = {**result.commanded_action, "skipped": "stop action"}
            result.safety_status = SafetyStatus.NO_DATA
            result.duration_s = time.time() - t0
            return result
        turn_only = forward_m == 0.0
        target = _relative_goal(pose, forward_m, degrees)
        result.target_pose = _pose_dict(target)

        # 3) safety pre-check (honest: VERIFIED only on fresh data)
        safety, reason = self._safety_check(pose, target, turn_only)
        result.safety_status = safety
        result.safety_verified = safety in (SafetyStatus.VERIFIED_CLEAR, SafetyStatus.REJECTED)
        if safety == SafetyStatus.REJECTED:
            result.status = ExecutionStatus.SAFETY_REJECTED
            result.failure_reason = reason
            result.duration_s = time.time() - t0
            self._blocked_streak = 0  # a refusal is not an execution block
            return result
        if safety in (SafetyStatus.NO_DATA, SafetyStatus.STALE):
            if str(self._cfg.stale_policy) == "refuse":
                result.status = ExecutionStatus.SAFETY_REJECTED
                result.failure_reason = f"conservative refuse policy: {reason}"
                result.safety_verified = False
                result.duration_s = time.time() - t0
                return result
            # proceed_unverified (default): explicitly NOT a safety claim.

        # 4) execute via the same PD drive the legacy path uses (V0 inside)
        result.executed_action = dict(result.commanded_action)
        outcome: dict[str, str] = {}
        running = getattr(skill, "_running", None)
        if running is not None:
            running.set()
        cancel = req.cancel
        done = _pd_drive(skill, target, turn_only=turn_only, cancel=cancel, outcome=outcome)
        result.outcome_reason = outcome.get("reason")
        end = getattr(skill, "_latest_odom", None)
        result.end_pose = _pose_dict(end)
        result.duration_s = time.time() - t0

        # 5) measurement: requested vs executed (odom truth)
        if end is not None and result.start_pose is not None and result.end_pose is not None:
            b, a = result.start_pose, result.end_pose
            moved = math.hypot(a["x"] - b["x"], a["y"] - b["y"])
            heading = a["yaw_deg"] - b["yaw_deg"]
            heading = (heading + 180.0) % 360.0 - 180.0
            if turn_only:
                result.heading_error_deg = round(degrees - heading, 2)
                result.position_error_m = round(moved, 4)  # drift during turn
            else:
                fwd = moved * math.cos(math.radians(heading))
                result.position_error_m = round(forward_m - fwd, 4)
                result.heading_error_deg = round(heading, 2)  # drift during fwd

        # 6) classification from the PD outcome (the observation hook)
        cancelled = bool(cancel is not None and cancel.is_set())
        result.cancelled = cancelled
        reason_map = {
            "done": ExecutionStatus.COMPLETED,
            "stuck": ExecutionStatus.BLOCKED,
            "timeout": ExecutionStatus.TIMEOUT,
            "odom_lost": ExecutionStatus.EXECUTION_ERROR,
            "cancelled": ExecutionStatus.CANCELLED,
        }
        if done:
            result.status = ExecutionStatus.COMPLETED
            self._blocked_streak = 0
        else:
            key = outcome.get("reason") or ("cancelled" if cancelled else "timeout")
            result.status = reason_map.get(key, ExecutionStatus.EXECUTION_ERROR)
            result.failure_reason = f"pd_drive: {key}"
            if result.status in (ExecutionStatus.BLOCKED, ExecutionStatus.TIMEOUT):
                self._blocked_streak += 1
                result.blocked = result.status == ExecutionStatus.BLOCKED
        if done and result.status == ExecutionStatus.COMPLETED:
            if result.outcome_reason is None:
                result.outcome_reason = "done"
        # bounded recovery: the streak is reported, never looped on here —
        # the policy's next observation turn is the recovery and the run's
        # turn budget bounds it (design.md §4). The streak only informs.
        if self._blocked_streak >= int(self._cfg.blocked_streak_limit):
            result.failure_reason = (result.failure_reason or "") + (
                f"; consecutive blocked/timeout streak {self._blocked_streak} >= "
                f"{int(self._cfg.blocked_streak_limit)} — recovery budget exceeded, report to brain"
            )
        return result
