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
from dimos.msgs.nav_msgs.OccupancyGrid import CostValues, OccupancyGrid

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
    UNVERIFIABLE = "UNVERIFIABLE"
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
    # Optional wall-clock deadline for the enclosing task.  Adapters must
    # not publish a new nonzero command after it; zero/stop remains allowed.
    deadline_monotonic: float | None = None


@dataclass
class VlnActionResult:
    status: ExecutionStatus
    commanded_action: dict[str, Any]
    run_id: str = ""
    turn_id: int = 0
    action_id: int = 0
    action_index: int = 0
    executed_action: dict[str, Any] | None = None
    start_pose: dict[str, float] | None = None
    end_pose: dict[str, float] | None = None
    target_pose: dict[str, float] | None = None
    position_error_m: float | None = None
    lateral_offset_m: float | None = None
    # M2-02-GATE: the action-level displacement actually achieved, projected
    # on the action's INITIAL heading (signed — a backward drift is negative).
    # This is ACTION-scoped odom truth, never "task goal progress": free-form
    # route instructions carry no goal coordinate to measure against.
    forward_progress_m: float | None = None
    heading_error_deg: float | None = None
    heading_drift_deg: float | None = None
    goal_position_error_m: float | None = None
    # M2-02-GATE: how much closer this action's END got to THIS action's own
    # target point (start-to-target minus end-to-target; negative = ended
    # farther away, e.g. a pure lateral excursion). Action-scoped; the
    # distance-to-TASK-goal change is not computable (no goal coordinates).
    goal_distance_delta_m: float | None = None
    duration_s: float = 0.0
    blocked: bool = False
    cancelled: bool = False
    safety_status: SafetyStatus = SafetyStatus.NO_DATA
    safety_verified: bool = False
    failure_reason: str | None = None
    outcome_reason: str | None = None
    # Additive diagnostics used by the opt-in Isaac single-axis executor.
    # Legacy MuJoCo/_pd_drive callers leave this None; no control behavior
    # reads it.
    diagnostics: dict[str, Any] | None = None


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
        self._streak_run_id: str | None = None  # the run the streak belongs to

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
        # A grid in a different frame cannot be trusted for the robot's own
        # path (the frames may be arbitrarily offset) — unverifiable, never
        # a silent pass.
        if str(grid.frame_id) != str(getattr(start, "frame_id", "world")):
            return SafetyStatus.UNVERIFIABLE, (
                f"costmap frame {grid.frame_id!r} != odom frame "
                f"{getattr(start, 'frame_id', None)!r}"
            )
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
                value = grid.cell_value(Vector3(x, y, 0.0))
                if value >= _OCCUPIED_THRESHOLD:
                    return SafetyStatus.REJECTED, f"occupied cell on segment near ({x:.2f}, {y:.2f})"
                if value == CostValues.UNKNOWN:
                    # UNKNOWN covers out-of-map too (cell_value returns
                    # UNKNOWN beyond the edges): unverifiable, never clear.
                    return SafetyStatus.UNVERIFIABLE, (
                        f"unknown cell on segment near ({x:.2f}, {y:.2f})"
                    )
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
        result = VlnActionResult(
            status=ExecutionStatus.EXECUTION_ERROR,
            commanded_action=commanded,
            run_id=req.run_id,
            turn_id=req.turn_id,
            action_id=req.action_id,
            action_index=req.action_index,
        )
        # The streak is per-run: a new run_id on the same cached adapter
        # (M2-01 leaked the previous run's blocked streak into it) resets it.
        if self._streak_run_id != req.run_id:
            self._streak_run_id = req.run_id
            self._blocked_streak = 0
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
        if safety in (SafetyStatus.NO_DATA, SafetyStatus.STALE, SafetyStatus.UNVERIFIABLE):
            if str(self._cfg.stale_policy) == "refuse":
                result.status = ExecutionStatus.SAFETY_REJECTED
                result.failure_reason = f"conservative refuse policy: {reason}"
                result.safety_verified = False
                result.duration_s = time.time() - t0
                return result
            # proceed_unverified (default): explicitly NOT a safety claim —
            # the action runs, the result says it was not verified.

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

        # 5) measurement (odom truth, projected onto the INITIAL heading —
        # the M2-01 code projected onto the END heading, mis-reporting a
        # lateral excursion as forward progress). Forward/lateral are the
        # world displacement decomposed on the start axis; the heading
        # error stays the requested-turn-minus-achieved for turns.
        if end is not None and result.start_pose is not None and result.end_pose is not None:
            b, a = result.start_pose, result.end_pose
            dx, dy = a["x"] - b["x"], a["y"] - b["y"]
            yaw0 = math.radians(b["yaw_deg"])
            fwd = dx * math.cos(yaw0) + dy * math.sin(yaw0)
            lateral = -dx * math.sin(yaw0) + dy * math.cos(yaw0)
            heading = a["yaw_deg"] - b["yaw_deg"]
            heading = (heading + 180.0) % 360.0 - 180.0
            result.heading_drift_deg = round(heading, 2)
            # M2-02-GATE: the achieved action-level forward displacement
            # (initial-heading projection, signed) — the feedback's
            # progress_delta_m floors this at zero; never task progress.
            result.forward_progress_m = round(fwd, 4)
            if turn_only:
                result.heading_error_deg = round(degrees - heading, 2)
                result.position_error_m = round(math.hypot(dx, dy), 4)  # turn drift
                result.lateral_offset_m = round(lateral, 4)
            else:
                result.position_error_m = round(forward_m - fwd, 4)
                result.lateral_offset_m = round(lateral, 4)
            if result.target_pose is not None:
                tgt = result.target_pose
                end_dist = math.hypot(tgt["x"] - a["x"], tgt["y"] - a["y"])
                result.goal_position_error_m = round(end_dist, 4)
                start_dist = math.hypot(tgt["x"] - b["x"], tgt["y"] - b["y"])
                result.goal_distance_delta_m = round(start_dist - end_dist, 4)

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


# -- M2-02: the task-supervision feedback + bounded recovery -------------------
#
# The feedback bridge and Recovery Supervisor live here (one module, no new
# framework): the skills build a VlnExecutionFeedback from each action's
# result, hand it to the runtime (the brain's read-only path: the
# get_vln_task_status JSON) and to tool_update (the cockpit's human text),
# and consult the RecoverySupervisor for the bounded-recovery disposition.
# The disposition is ADVICE to the skill loop — it never grants, moves, or
# authorizes anything (the M1 authorization layers stay the only gate).

from dataclasses import dataclass


@dataclass
class VlnExecutionFeedback:
    """The light supervision view of one executed action (the brain reads
    this via get_vln_task_status; the cockpit gets a human summary via
    tool_update). A projection of VlnActionResult + supervisor state —
    deliberately small and JSON-able."""

    run_id: str
    skill_name: str
    turn_id: int
    action_index: int
    execution_status: str
    safety_status: str
    progress_delta_m: float | None
    position_error_m: float | None
    heading_error_deg: float | None
    blocked_streak: int
    recommended_disposition: str
    timestamp: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "skill_name": self.skill_name,
            "turn_id": self.turn_id,
            "action_index": self.action_index,
            "execution_status": self.execution_status,
            "safety_status": self.safety_status,
            "progress_delta_m": self.progress_delta_m,
            "position_error_m": self.position_error_m,
            "heading_error_deg": self.heading_error_deg,
            "blocked_streak": self.blocked_streak,
            "recommended_disposition": self.recommended_disposition,
            "timestamp": self.timestamp,
        }


class Disposition(str, Enum):
    CONTINUE = "CONTINUE"
    REOBSERVE = "REOBSERVE"
    HALT_AND_REPORT = "HALT_AND_REPORT"
    CANCELLED = "CANCELLED"


@dataclass
class RecoveryConfig:
    # R3 budgets — config, not hardcoded; the VLN turn budget alone is NOT
    # the only limit (the task's explicit requirement).
    blocked_budget: int = 3
    """Consecutive BLOCKED/TIMEOUT actions before HALT_AND_REPORT."""
    safety_reject_budget: int = 3
    """Consecutive SAFETY_REJECTED actions before HALT_AND_REPORT (the
    pre-check itself is never disabled to achieve recovery — R4)."""
    no_progress_turn_budget: int = 5
    """Consecutive observations with no effective MOTION before
    HALT_AND_REPORT."""
    min_progress_m: float = 0.05
    """Net translation from the motion anchor below this is not translation
    progress."""
    min_turn_progress_deg: float = 15.0
    """Net rotation (deg, signed-accumulated since the anchor) that counts as
    rotation progress. 15° = the smallest VLN turn step, so one effective
    in-place turn step already registers. The ratchet needs this much NET
    rotation per registration — a left/right oscillation that keeps netting
    back to zero never advances it and stays bounded."""
    recovery_time_budget_s: float = 180.0
    """Wall seconds of recovery activity before HALT_AND_REPORT."""


class RecoverySupervisor:
    """The bounded-recovery policy (M2-02 §五, R1-R6) for ONE run.

    Pure decision logic: observe(result) -> disposition. It never starts
    MCP tools, never replans, never touches CAP_MOVEMENT, and never
    retries anything by itself — the skill loop owns all motion, and
    every disposition is advice inside the ORIGINAL user authorization
    (a skill switch that would need new authorization is reported, not
    taken; see the design doc's authorization boundary).
    """

    def __init__(self, config: RecoveryConfig | None = None) -> None:
        self._cfg = config or RecoveryConfig()
        # The latest disposition observe() returned (the feedback bridge and
        # the skill loops read it; CONTINUE before the first observation).
        self.last_disposition: Any = Disposition.CONTINUE
        self._run_started_monotonic: float | None = None
        self._blocked_streak = 0
        self._safety_streak = 0
        self._no_progress_turns = 0
        # M2-02-GATE motion-progress state: a translation anchor (moved only
        # on registered translation progress) plus a net-rotation ratchet
        # since that anchor. The pre-GATE check was position-only per turn,
        # so a legitimate stretch of effective in-place turns (or a slow net
        # creep) accumulated no-progress and HALTed; a drifting oscillation
        # could also escape. Motion progress = net translation from the
        # anchor, or net rotation advancing the ratchet. This is MOTION
        # progress only — the supervisor has no task-goal coordinates and
        # never claims task progress.
        self._anchor: tuple[float, float, float] | None = None  # x, y, yaw_deg
        self._last_yaw: float | None = None
        self._rot_since_anchor: float = 0.0
        self._rot_watermark: float = 0.0
        # M2-02-REWORK-01: the HALT cause is FROZEN at the moment the
        # supervisor first returns HALT_AND_REPORT (kind + message). After
        # that, counters may keep changing — the reason must not. This is
        # what halt_reason() reports; it never guesses from counters.
        self._halt_kind: str | None = None
        self._halt_detail: str | None = None

    # -- per-run lifecycle ---------------------------------------------------

    def begin_run(self, start_pose: dict[str, Any] | None) -> None:
        """Reset every counter at the run's start (a supervisor is per-run;
        no cross-run leakage — the adapter's own streak reset mirrors this)."""
        self._run_started_monotonic = time.monotonic()
        self._blocked_streak = 0
        self._safety_streak = 0
        self._no_progress_turns = 0
        if start_pose is not None:
            yaw = float(start_pose.get("yaw_deg", 0.0))
            self._anchor = (float(start_pose.get("x", 0.0)),
                            float(start_pose.get("y", 0.0)), yaw)
            self._last_yaw = yaw
        else:
            self._anchor = None
            self._last_yaw = None
        self._rot_since_anchor = 0.0
        self._rot_watermark = 0.0
        self._halt_kind = None
        self._halt_detail = None
        # REWORK-01 round 2 (R1): a new run's disposition state starts at
        # CONTINUE — a stale HALT/CANCELLED must not leak into the next run.
        self.last_disposition = Disposition.CONTINUE

    def blocked_streak(self) -> int:
        return self._blocked_streak

    # -- the policy ------------------------------------------------------------

    def observe(self, result: VlnActionResult, end_pose: dict[str, Any] | None) -> Disposition:
        """Fold one action result into the budgets; return the disposition
        the skill loop should follow (advice, never authority)."""
        if result.cancelled:
            # R6: user stop — recovery ends immediately; no re-arm here.
            return Disposition.CANCELLED
        status = result.status
        if status == ExecutionStatus.COMPLETED:
            self._blocked_streak = 0
            self._safety_streak = 0
            disposition = Disposition.CONTINUE
        elif status == ExecutionStatus.SAFETY_REJECTED:
            # R4: drop the action (already done — nothing moved), the rest
            # of the batch is the loop's to drop, re-observe; budget'd.
            self._safety_streak += 1
            disposition = Disposition.REOBSERVE
        elif status in (ExecutionStatus.BLOCKED, ExecutionStatus.TIMEOUT):
            # R2: single blocked — the loop already breaks to re-observe.
            self._blocked_streak += 1
            disposition = Disposition.REOBSERVE
        else:
            # EXECUTION_ERROR: not a recovery condition — report upward
            # immediately (odom loss etc. is the loop's/handler's domain).
            # REWORK-01: freeze the exact cause (the original failure
            # reason), so halt_reason() cannot later guess a budget.
            if self._halt_kind is None:
                self._halt_kind = "execution_error"
                self._halt_detail = (result.failure_reason
                                    or result.outcome_reason
                                    or "unspecified execution error")
            disposition = Disposition.HALT_AND_REPORT

        # M2-02-GATE motion-progress bookkeeping (R3's "no effective change"
        # trigger), on COMPLETED observations only — blocked/safety-rejected
        # actions have their own budgets. Translation progress moves the
        # anchor; rotation progress advances the ratchet without moving it,
        # so a left/right oscillation that nets back to zero never advances
        # the ratchet and stays bounded, while a legitimate stretch of
        # effective in-place turns keeps registering.
        if status == ExecutionStatus.COMPLETED and end_pose is not None:
            x, y = float(end_pose.get("x", 0.0)), float(end_pose.get("y", 0.0))
            yaw = float(end_pose.get("yaw_deg", 0.0))
            if self._anchor is None:
                # No run-start pose (no odom at begin_run): adopt this pose
                # as the anchor without judging it — there is no baseline.
                self._anchor = (x, y, yaw)
                self._last_yaw = yaw
            else:
                if self._last_yaw is not None:
                    self._rot_since_anchor += _angle_delta(yaw, self._last_yaw)
                self._last_yaw = yaw
                ax, ay, _ayaw = self._anchor
                moved = math.hypot(x - ax, y - ay)
                if moved >= self._cfg.min_progress_m:
                    # net translation from the anchor: motion progress —
                    # move the anchor, reset the ratchet and the counter.
                    self._anchor = (x, y, yaw)
                    self._rot_since_anchor = 0.0
                    self._rot_watermark = 0.0
                    self._no_progress_turns = 0
                elif abs(self._rot_since_anchor) >= (
                    self._rot_watermark + self._cfg.min_turn_progress_deg
                ):
                    # net rotation since the anchor advanced by at least one
                    # effective turn step: motion progress (no anchor move —
                    # oscillation must still be able to net back to zero).
                    self._rot_watermark = abs(self._rot_since_anchor)
                    self._no_progress_turns = 0
                else:
                    # neither net translation nor net rotation: dawdling or
                    # oscillating in place — bounded by the budget.
                    self._no_progress_turns += 1

        # Budgets (R3/R4): exceed → HALT_AND_REPORT. The skill loop turns
        # this into a terminal task state with the reason; the supervisor
        # itself never moves the robot nor starts any tool.
        if self._blocked_streak >= self._cfg.blocked_budget:
            if self._halt_kind is None:
                self._halt_kind = "blocked_budget"
                self._halt_detail = (
                    f"recovery budget exhausted: {self._blocked_streak} "
                    f"consecutive blocked/timed-out actions "
                    f"(limit {self._cfg.blocked_budget})")
            return Disposition.HALT_AND_REPORT
        if self._safety_streak >= self._cfg.safety_reject_budget:
            if self._halt_kind is None:
                self._halt_kind = "safety_budget"
                self._halt_detail = (
                    f"recovery budget exhausted: {self._safety_streak} "
                    f"consecutive safety rejections "
                    f"(limit {self._cfg.safety_reject_budget})")
            return Disposition.HALT_AND_REPORT
        if self._no_progress_turns >= self._cfg.no_progress_turn_budget:
            if self._halt_kind is None:
                self._halt_kind = "no_progress_budget"
                self._halt_detail = (
                    f"recovery budget exhausted: {self._no_progress_turns} "
                    f"consecutive observations with no effective motion "
                    f"(<{self._cfg.min_progress_m}m net translation and "
                    f"<{self._cfg.min_turn_progress_deg}° net rotation; "
                    f"limit {self._cfg.no_progress_turn_budget})")
            return Disposition.HALT_AND_REPORT
        if self.time_budget_exceeded():
            self.note_time_budget_halt()
            return Disposition.HALT_AND_REPORT
        return disposition

    def halt_reason(self) -> str:
        """The FROZEN cause of the HALT (set when the disposition was first
        returned). REWORK-01: never inferred from counters afterwards, so an
        EXECUTION_ERROR can no longer be reported as a budget exhaustion."""
        if self._halt_kind == "execution_error":
            return f"execution error: {self._halt_detail or 'unspecified'}"
        if self._halt_detail:
            return self._halt_detail
        if self._halt_kind == "time_budget":
            return (f"recovery time budget "
                    f"{self._cfg.recovery_time_budget_s}s exhausted")
        return "recovery supervisor halted the run (reason not recorded)"

    def time_budget_exceeded(self, now: float | None = None) -> bool:
        """Pure query: has the run exceeded the recovery time budget?
        Monotonic-clock comparison only; no state changes, no motion."""
        if self._run_started_monotonic is None:
            return False
        t = time.monotonic() if now is None else float(now)
        return (t - self._run_started_monotonic) > float(
            self._cfg.recovery_time_budget_s)

    def note_time_budget_halt(self) -> None:
        """Freeze a time-budget HALT (used by the pre-dispatch check when
        the loop stops BEFORE dispatching another action)."""
        if self._halt_kind is None:
            self._halt_kind = "time_budget"
            self._halt_detail = (
                f"recovery time budget {self._cfg.recovery_time_budget_s}s "
                "exhausted")
