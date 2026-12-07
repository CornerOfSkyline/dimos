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

"""M3-04A: discrete VLN action blocks to reference/tracked local motion.

This module is deliberately independent of any simulator, model endpoint or
physical controller.  It implements four separable pieces:

* ``ActionChunkCompiler``: raw policy actions -> ideal SE(2) reference poses,
  observation nodes, STOP constraints.  Raw actions are never discarded.
* ``GridCollisionMap``: whole-footprint translation/rotation sweep checks on
  an occupancy/support grid (the same algorithm family as the in-house
  VLNVerse DogFlash CollisionMap, reimplemented without USD/cv2).
* ``TrajectoryPlanner``: local reference path with forward merging, optional
  forward+turn arcs, collision checks, and preserved observation nodes.
* ``TrajectoryTracker``: a small feedback mapper from a reference path and
  measured pose/velocity to legal ``vx``/``yaw_rate`` commands.

The FLASH executor is reference-only: it sets a reference pose and asks the
surface to render a new capture.  It never publishes ``cmd_vel`` and never
claims physical Go2 success.  Physical execution remains behind the existing
Native Backend / executor authority.

Source ideas: CornerOfSkyline/RLinf_VLNVerse_ActiveVLN DogFlashController and
DogCollisionMap; StreamVLN realworld goal/PID structure; NaVILA-Bench path
tracking.  See artifacts/vln_m3/m3_04a_motion_adaptation/reference/.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
import threading
import time
from typing import Any, Protocol

from dimos.navigation.experimental.active_vln.policy_adapter import (
    ACTION_FORWARD,
    ACTION_LEFT,
    ACTION_RIGHT,
    ACTION_STOP,
    PolicyAction,
    PolicyResult,
)
from dimos.navigation.experimental.vln_execution_adapter import (
    ExecutionStatus,
    SafetyStatus,
    VlnActionResult,
)

FORWARD_CM = (25.0, 50.0, 75.0)
TURN_DEG = (15.0, 30.0, 45.0)


def wrap_rad(value: float) -> float:
    return (value + math.pi) % (2.0 * math.pi) - math.pi


def wrap_deg(value: float) -> float:
    return (value + 180.0) % 360.0 - 180.0


@dataclass(frozen=True)
class Pose2D:
    """Planar SE(2) pose.  ``yaw`` is radians, CCW positive."""

    x: float
    y: float
    yaw: float

    def as_dict(self, *, degrees: bool = True) -> dict[str, float]:
        return {
            "x": round(self.x, 6),
            "y": round(self.y, 6),
            "yaw_deg": round(math.degrees(self.yaw), 4) if degrees
            else round(self.yaw, 6),
        }

    def translated(self, distance_m: float) -> Pose2D:
        return Pose2D(self.x + distance_m * math.cos(self.yaw),
                      self.y + distance_m * math.sin(self.yaw),
                      wrap_rad(self.yaw))

    def rotated(self, delta_rad: float) -> Pose2D:
        return Pose2D(self.x, self.y, wrap_rad(self.yaw + delta_rad))

    def distance_to(self, other: Pose2D) -> float:
        return math.hypot(other.x - self.x, other.y - self.y)

    def yaw_error_to(self, other: Pose2D) -> float:
        return wrap_rad(other.yaw - self.yaw)


class ExecutionMode(str, Enum):
    FLASH_REFERENCE = "FLASH_REFERENCE"
    PHYSICAL_PRIMITIVE = "PHYSICAL_PRIMITIVE"
    PHYSICAL_TRAJECTORY = "PHYSICAL_TRAJECTORY"


@dataclass(frozen=True)
class CapabilityProfile:
    """Conservative motion capability record; no unverified region is reliable."""

    forward_reliable: bool = True
    pure_yaw_reliable: bool = False
    combined_reliable: bool = False
    lateral_reliable: bool = False
    stop_reliable: bool = True
    source: str = "m3_03c_a1_a2"
    notes: tuple[str, ...] = (
        "A1 forward tracking ratio ~0.75 at 0.25 m/s",
        "A1/A2 pure yaw stalls near 28-30 deg in native Isaac Lab",
        "combined forward+yaw is partial, not a stable in-place turn",
        "lateral motion was not qualified",
    )

    @classmethod
    def from_m3_03c_summary(cls, summary: dict[str, Any]) -> CapabilityProfile:
        """Build a conservative profile from the saved A1/A2 summary."""
        a1 = summary.get("A1", {}) or {}
        cases = a1.get("cases", {}) or {}
        forward = cases.get("forward_0.25", {})
        ratio = (forward.get("tracking_ratio") or {}).get("vx")
        forward_ok = bool(ratio is not None and ratio >= 0.70)
        yaw_stalled = any(
            (value or {}).get("stall_wz_s", 0.0) > 0.5
            for key, value in cases.items() if key.startswith("yaw_"))
        return cls(
            forward_reliable=forward_ok,
            pure_yaw_reliable=False,
            combined_reliable=False,
            lateral_reliable=False,
            stop_reliable=True,
            source="m3_03c_a1_a2",
            notes=(f"forward ratio {ratio}", f"yaw stall observed={yaw_stalled}"),
        )


@dataclass
class CompiledAction:
    raw_action: dict[str, Any]
    action_index: int
    start_pose: Pose2D
    end_pose: Pose2D
    reference_poses: list[Pose2D]
    observation_node: bool = True
    stop: bool = False
    skipped_after_stop: bool = False
    skip_reason: str | None = None


@dataclass
class CompiledChunk:
    initial_pose: Pose2D
    actions: list[CompiledAction]
    raw_actions: list[dict[str, Any]]
    final_pose: Pose2D
    stopped: bool
    terminal: bool
    empty: bool = False

    @property
    def observation_nodes(self) -> list[Pose2D]:
        return [item.end_pose for item in self.actions if item.observation_node]


class ActionChunkError(ValueError):
    """A raw action block is outside the frozen action space."""


def _action_dict(action: PolicyAction | dict[str, Any]) -> dict[str, Any]:
    if isinstance(action, PolicyAction):
        return action.to_dict()
    return dict(action)


def _validate_action(raw: dict[str, Any]) -> tuple[str, float, float]:
    action_id = int(raw.get("action_id", raw.get("action", 0)))
    magnitude = float(raw.get("magnitude",
                              raw.get("action_magnitude", 0.0)))
    unit = str(raw.get("unit", raw.get("action_unit", "none")))
    if action_id == ACTION_STOP:
        return "stop", 0.0, 0.0
    if action_id == ACTION_FORWARD:
        if unit != "cm" or magnitude not in FORWARD_CM:
            raise ActionChunkError(
                f"unsupported forward action: {magnitude} {unit}")
        return "forward", magnitude / 100.0, 0.0
    if action_id in (ACTION_LEFT, ACTION_RIGHT):
        if unit != "deg" or magnitude not in TURN_DEG:
            raise ActionChunkError(
                f"unsupported turn action: {magnitude} {unit}")
        signed = magnitude if action_id == ACTION_LEFT else -magnitude
        return "turn", 0.0, signed
    raise ActionChunkError(f"unknown action_id {action_id}")


class ActionChunkCompiler:
    """Compile the frozen action block into ideal local SE(2) references."""

    def compile(self, actions: list[PolicyAction | dict[str, Any]],
                initial_pose: Pose2D, *,
                terminal_intent: bool = False) -> CompiledChunk:
        raw_actions = [_action_dict(action) for action in actions]
        pose = initial_pose
        compiled: list[CompiledAction] = []
        stopped = False
        for index, raw in enumerate(raw_actions):
            if stopped:
                compiled.append(CompiledAction(
                    raw_action=raw, action_index=index,
                    start_pose=pose, end_pose=pose,
                    reference_poses=[], observation_node=False,
                    skipped_after_stop=True,
                    skip_reason="action_after_stop"))
                continue
            kind, distance, turn_deg = _validate_action(raw)
            start = pose
            if kind == "stop":
                stopped = True
                compiled.append(CompiledAction(
                    raw_action=raw, action_index=index,
                    start_pose=start, end_pose=start,
                    reference_poses=[start], observation_node=True,
                    stop=True))
                continue
            if kind == "forward":
                end = start.translated(distance)
                steps = max(1, round(distance / 0.01))
                path = [start.translated(distance * i / steps)
                        for i in range(steps + 1)]
            else:
                end = start.rotated(math.radians(turn_deg))
                steps = max(1, round(abs(turn_deg) / 1.0))
                path = [start.rotated(math.radians(turn_deg) * i / steps)
                        for i in range(steps + 1)]
            compiled.append(CompiledAction(
                raw_action=raw, action_index=index,
                start_pose=start, end_pose=end,
                reference_poses=path))
            pose = end
        return CompiledChunk(
            initial_pose=initial_pose, actions=compiled,
            raw_actions=raw_actions, final_pose=pose,
            stopped=stopped, terminal=bool(terminal_intent),
            empty=not raw_actions)


class GridCollisionMap:
    """Occupancy/support grid with an oriented rectangular footprint sweep."""

    def __init__(self, obstacle: Any, support: Any, origin: tuple[float, float],
                 resolution: float, footprint: tuple[float, float, float, float],
                 margin_m: float = 0.01) -> None:
        self.obstacle = obstacle.astype(bool)
        self.support = support.astype(bool)
        if self.obstacle.shape != self.support.shape:
            raise ValueError("obstacle/support grids must have equal shape")
        self.origin = (float(origin[0]), float(origin[1]))
        self.resolution = float(resolution)
        self.footprint = tuple(float(value) for value in footprint)
        self.margin_m = float(margin_m)
        if self.resolution <= 0.0:
            raise ValueError("resolution must be positive")
        if not (len(self.footprint) == 4
                and self.footprint[0] < self.footprint[1]
                and self.footprint[2] < self.footprint[3]):
            raise ValueError("footprint must be (xmin,xmax,ymin,ymax)")

    def _cell_center(self, row: int, col: int) -> tuple[float, float]:
        return (self.origin[0] + (col + 0.5) * self.resolution,
                self.origin[1] + (row + 0.5) * self.resolution)

    def _cell_index(self, x: float, y: float) -> tuple[int, int]:
        return (math.floor((y - self.origin[1]) / self.resolution),
                math.floor((x - self.origin[0]) / self.resolution))

    def pose_reason(self, x: float, y: float, yaw: float,
                    margin: float | None = None) -> str | None:
        m = self.margin_m if margin is None else float(margin)
        xmin, xmax, ymin, ymax = self.footprint
        corners = [(xmin - m, ymin - m), (xmax + m, ymin - m),
                   (xmax + m, ymax + m), (xmin - m, ymax + m)]
        c, s = math.cos(yaw), math.sin(yaw)
        world = [(c * cx - s * cy + x, s * cx + c * cy + y)
                 for cx, cy in corners]
        xs = [p[0] for p in world]
        ys = [p[1] for p in world]
        col0 = math.floor((min(xs) - self.origin[0]) / self.resolution)
        col1 = math.floor((max(xs) - self.origin[0]) / self.resolution)
        row0 = math.floor((min(ys) - self.origin[1]) / self.resolution)
        row1 = math.floor((max(ys) - self.origin[1]) / self.resolution)
        height, width = self.obstacle.shape
        if col0 < 0 or row0 < 0 or col1 >= width or row1 >= height:
            return "map_out_of_bounds"
        c, s = math.cos(yaw), math.sin(yaw)
        for row in range(row0, row1 + 1):
            for col in range(col0, col1 + 1):
                px, py = self._cell_center(row, col)
                dx, dy = px - x, py - y
                lx = c * dx + s * dy
                ly = -s * dx + c * dy
                if not (xmin - m <= lx <= xmax + m
                        and ymin - m <= ly <= ymax + m):
                    continue
                if self.obstacle[row, col]:
                    return "occupied_footprint"
                if not self.support[row, col]:
                    return "unknown_or_no_floor"
        return None

    def swept_reason(self, start: tuple[float, float],
                     end: tuple[float, float], yaw0: float,
                     yaw1: float, *, step_m: float = 0.01) -> str | None:
        delta = wrap_rad(yaw1 - yaw0)
        radius = max(math.hypot(x, y)
                     for x in self.footprint[:2]
                     for y in self.footprint[2:])
        travel = math.hypot(end[0] - start[0], end[1] - start[1])
        steps = max(1, math.ceil((travel + abs(delta) * radius)
                                     / max(step_m, 1e-6)))
        for i in range(steps + 1):
            t = i / steps
            x = (1.0 - t) * start[0] + t * end[0]
            y = (1.0 - t) * start[1] + t * end[1]
            reason = self.pose_reason(x, y, yaw0 + t * delta)
            if reason:
                return reason
        return None


@dataclass
class TrajectorySegment:
    kind: str
    start: Pose2D
    end: Pose2D
    action_indices: list[int]
    reference_poses: list[Pose2D]

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "start": self.start.as_dict(),
            "end": self.end.as_dict(),
            "action_indices": list(self.action_indices),
            "reference_poses": [p.as_dict() for p in self.reference_poses],
        }


@dataclass
class TrajectoryPlan:
    compiled: CompiledChunk
    reference_poses: list[Pose2D]
    reference_path: list[Pose2D]
    observation_nodes: list[Pose2D]
    final_pose: Pose2D
    stop_required: bool
    segments: list[TrajectorySegment] = field(default_factory=list)
    blocked_reason: str | None = None
    collision_checks: list[dict[str, Any]] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return self.blocked_reason is not None

    def as_dict(self) -> dict[str, Any]:
        return {
            "initial_pose": self.compiled.initial_pose.as_dict(),
            "final_pose": self.final_pose.as_dict(),
            "reference_poses": [p.as_dict() for p in self.reference_poses],
            "observation_nodes": [p.as_dict() for p in self.observation_nodes],
            "stop_required": self.stop_required,
            "blocked_reason": self.blocked_reason,
            "collision_checks": self.collision_checks,
            "segments": [segment.as_dict() for segment in self.segments],
            "raw_actions": self.compiled.raw_actions,
            "actions": [{
                "raw": item.raw_action,
                "start": item.start_pose.as_dict(),
                "end": item.end_pose.as_dict(),
                "stop": item.stop,
                "skipped_after_stop": item.skipped_after_stop,
            } for item in self.compiled.actions],
        }


class TrajectoryPlanner:
    """Local planner: merge forward runs, keep pure turns in place."""

    def __init__(self, curve_step_m: float = 0.02) -> None:
        self.curve_step_m = float(curve_step_m)

    def plan(self, compiled: CompiledChunk,
             collision_map: GridCollisionMap | None = None,
             *, allow_curves: bool = True) -> TrajectoryPlan:
        _ = allow_curves
        poses: list[Pose2D] = [compiled.initial_pose]
        nodes: list[Pose2D] = []
        segments: list[TrajectorySegment] = []
        checks: list[dict[str, Any]] = []
        blocked_reason: str | None = None
        for item in compiled.actions:
            if item.skipped_after_stop:
                continue
            if item.stop:
                nodes.append(item.end_pose)
                continue
            kind = ("forward"
                    if abs(item.end_pose.distance_to(item.start_pose)) > 1e-9
                    else "turn")
            if (segments and segments[-1].kind == "forward"
                    and kind == "forward"
                    and abs(wrap_rad(segments[-1].end.yaw
                                     - item.start_pose.yaw)) < 1e-9):
                segment = segments[-1]
                segment.end = item.end_pose
                segment.action_indices.append(item.action_index)
                segment.reference_poses.extend(item.reference_poses[1:])
                segment_poses = item.reference_poses[1:] or [item.end_pose]
            else:
                segment = TrajectorySegment(
                    kind=kind, start=item.start_pose, end=item.end_pose,
                    action_indices=[item.action_index],
                    reference_poses=list(item.reference_poses))
                segments.append(segment)
                segment_poses = item.reference_poses[1:] or [item.end_pose]
            for pose in segment_poses:
                if collision_map is not None:
                    previous = poses[-1]
                    reason = collision_map.swept_reason(
                        (previous.x, previous.y), (pose.x, pose.y),
                        previous.yaw, pose.yaw)
                    checks.append({
                        "action_index": item.action_index,
                        "start": previous.as_dict(),
                        "end": pose.as_dict(),
                        "reason": reason,
                    })
                    if reason is not None:
                        blocked_reason = reason
                        break
                poses.append(pose)
            if blocked_reason is not None:
                break
            nodes.append(item.end_pose)
        return TrajectoryPlan(
            compiled=compiled, reference_poses=poses[1:],
            reference_path=poses, observation_nodes=nodes,
            final_pose=poses[-1] if poses else compiled.initial_pose,
            stop_required=compiled.stopped or compiled.terminal,
            segments=segments, blocked_reason=blocked_reason,
            collision_checks=checks)


@dataclass
class TrackerCommand:
    vx: float
    yaw_rate: float
    combined: bool
    status: str
    position_error_m: float
    yaw_error_rad: float
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "vx": round(self.vx, 6),
            "yaw_rate": round(self.yaw_rate, 6),
            "combined": self.combined,
            "status": self.status,
            "position_error_m": round(self.position_error_m, 5),
            "yaw_error_rad": round(self.yaw_error_rad, 5),
            "reason": self.reason,
        }


class TrajectoryTracker:
    """Minimal feedback tracker, not an MPC or a gait controller."""

    def __init__(self, *, max_v: float = 0.25, max_w: float = 0.25,
                 kp_pos: float = 1.0, kp_yaw: float = 1.5,
                 done_m: float = 0.03, done_deg: float = 2.0,
                 allow_combined_axis: bool = False) -> None:
        self.max_v = min(float(max_v), 0.5)
        self.max_w = min(float(max_w), 0.5)
        self.kp_pos = float(kp_pos)
        self.kp_yaw = float(kp_yaw)
        self.done_m = float(done_m)
        self.done_rad = math.radians(float(done_deg))
        self.allow_combined_axis = bool(allow_combined_axis)

    def step(self, current: Pose2D, target: Pose2D,
             current_velocity: tuple[float, float, float] = (0.0, 0.0, 0.0),
             remaining_s: float | None = None, *,
             stop_requested: bool = False) -> TrackerCommand:
        dx = target.x - current.x
        dy = target.y - current.y
        distance = math.hypot(dx, dy)
        yaw_error = wrap_rad(target.yaw - current.yaw)
        if stop_requested:
            return TrackerCommand(0.0, 0.0, False, "STOPPED", distance,
                                  yaw_error, "stop_requested")
        if remaining_s is not None and remaining_s <= 0.0:
            return TrackerCommand(0.0, 0.0, False, "TIMEOUT", distance,
                                  yaw_error, "task_deadline")
        if distance <= self.done_m and abs(yaw_error) <= self.done_rad:
            return TrackerCommand(0.0, 0.0, False, "COMPLETED", distance,
                                  yaw_error)
        if distance <= self.done_m:
            vx = 0.0
        else:
            desired_v = min(self.max_v, self.kp_pos * distance)
            # Preserve the current body heading: command vx along body +x
            # while yaw tracking turns toward the target.
            vx = max(0.0, desired_v)
        wz = max(-self.max_w, min(self.max_w,
                                  self.kp_yaw * yaw_error))
        combined = vx > 0.0 and abs(wz) > 1e-9
        if combined and not self.allow_combined_axis:
            # Single-axis fallback: turn in place first, then move.
            if abs(yaw_error) > self.done_rad * 2.0:
                vx = 0.0
                combined = False
            else:
                wz = 0.0
                combined = False
        return TrackerCommand(vx, wz, combined, "TRACKING", distance,
                              yaw_error)


class ReferenceMotionSurface(Protocol):
    """A simulator-only kinematic surface; never a physical cmd_vel sink."""

    def get_pose(self) -> Pose2D: ...
    def set_pose(self, pose: Pose2D) -> None: ...
    def render_capture(self) -> dict[str, Any] | None: ...
    @property
    def collision_map(self) -> GridCollisionMap | None: ...


class FlashReferenceExecutor:
    """Reference-only discrete action executor with full sweep checks."""

    def __init__(self, surface: ReferenceMotionSurface,
                 *, mode: ExecutionMode = ExecutionMode.FLASH_REFERENCE,
                 collision_map: GridCollisionMap | None = None) -> None:
        if mode is not ExecutionMode.FLASH_REFERENCE:
            raise ValueError("FlashReferenceExecutor is reference-only")
        self._surface = surface
        self._mode = mode
        self._collision = collision_map
        self._compiler = ActionChunkCompiler()
        self._lock = threading.Lock()
        self._last_capture_id: str | None = None

    def execute(self, request: Any) -> VlnActionResult:
        with self._lock:
            start = self._surface.get_pose()
            raw = {
                "action_id": int(request.action_id),
                "action_magnitude": float(request.action_magnitude),
                "action_unit": str(request.action_unit),
            }
            result = VlnActionResult(
                status=ExecutionStatus.EXECUTION_ERROR,
                commanded_action=raw, run_id=getattr(request, "run_id", ""),
                turn_id=getattr(request, "turn_id", 0),
                action_id=raw["action_id"],
                action_index=getattr(request, "action_index", 0),
                start_pose=start.as_dict())
            try:
                compiled = self._compiler.compile([raw], start)
                item = compiled.actions[0]
                result.target_pose = item.end_pose.as_dict()
                if item.stop:
                    capture = self._surface.render_capture()
                    if not isinstance(capture, dict) or not capture.get(
                            "capture_id"):
                        result.status = ExecutionStatus.EXECUTION_ERROR
                        result.failure_reason = "reference capture was not rendered"
                        result.outcome_reason = "capture_missing"
                        return result
                    capture_id = str(capture["capture_id"])
                    if capture_id == self._last_capture_id:
                        result.status = ExecutionStatus.EXECUTION_ERROR
                        result.failure_reason = (
                            "stopped reference capture ID did not change")
                        result.outcome_reason = "stale_capture"
                        return result
                    self._last_capture_id = capture_id
                    result.status = ExecutionStatus.COMPLETED
                    result.outcome_reason = "stop_reference"
                    result.end_pose = start.as_dict()
                    result.diagnostics = {
                        "engine": "flash_reference",
                        "physical_success": False,
                        "capture": capture,
                        "mode": self._mode.value,
                    }
                    return result
                collision_map = (self._collision
                                 if self._collision is not None
                                 else self._surface.collision_map)
                if collision_map is None:
                    result.status = ExecutionStatus.BLOCKED
                    result.safety_status = SafetyStatus.UNVERIFIABLE
                    result.failure_reason = "no collision map"
                    result.outcome_reason = "collision_unverified"
                    return result
                reason = collision_map.swept_reason(
                    (start.x, start.y), (item.end_pose.x, item.end_pose.y),
                    start.yaw, item.end_pose.yaw)
                if reason is not None:
                    result.status = ExecutionStatus.BLOCKED
                    result.safety_status = SafetyStatus.REJECTED
                    result.blocked = True
                    result.failure_reason = reason
                    result.outcome_reason = "collision"
                    result.end_pose = start.as_dict()
                    result.diagnostics = {
                        "engine": "flash_reference",
                        "physical_success": False,
                        "collision_reason": reason,
                        "mode": self._mode.value,
                    }
                    return result
                self._surface.set_pose(item.end_pose)
                capture = self._surface.render_capture()
                if not isinstance(capture, dict) or not capture.get(
                        "capture_id"):
                    result.status = ExecutionStatus.EXECUTION_ERROR
                    result.failure_reason = "reference capture was not rendered"
                    result.outcome_reason = "capture_missing"
                    return result
                capture_id = str(capture["capture_id"])
                if capture_id == self._last_capture_id:
                    result.status = ExecutionStatus.EXECUTION_ERROR
                    result.failure_reason = "reference capture ID did not change"
                    result.outcome_reason = "stale_capture"
                    return result
                self._last_capture_id = capture_id
                end = self._surface.get_pose()
                result.status = ExecutionStatus.COMPLETED
                result.safety_status = SafetyStatus.VERIFIED_CLEAR
                result.safety_verified = True
                result.end_pose = end.as_dict()
                result.position_error_m = end.distance_to(item.end_pose)
                result.heading_error_deg = math.degrees(
                    end.yaw_error_to(item.end_pose))
                result.heading_drift_deg = math.degrees(
                    wrap_rad(end.yaw - start.yaw))
                result.diagnostics = {
                    "engine": "flash_reference",
                    "physical_success": False,
                    "reference_only": True,
                    "mode": self._mode.value,
                    "capture": capture,
                    "sweep": "verified_clear",
                }
                return result
            except Exception as exc:
                result.status = ExecutionStatus.EXECUTION_ERROR
                result.failure_reason = f"flash_reference: {type(exc).__name__}: {exc}"
                result.outcome_reason = "execution_error"
                return result


class TrajectoryExecutionResult:
    """Per-chunk outcome; never marks a whole chunk complete without checks."""

    def __init__(self, plan: TrajectoryPlan, mode: ExecutionMode) -> None:
        self.plan = plan
        self.mode = mode
        self.status = "PLANNED"
        self.actual_poses: list[Pose2D] = []
        self.action_results: list[dict[str, Any]] = []
        self.stop_observed = False
        self.rest_observed = False
        self.final_pose: Pose2D | None = None
        self.reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "status": self.status,
            "reason": self.reason,
            "plan": self.plan.as_dict(),
            "actual_poses": [p.as_dict() for p in self.actual_poses],
            "action_results": self.action_results,
            "stop_observed": self.stop_observed,
            "rest_observed": self.rest_observed,
            "final_pose": (self.final_pose.as_dict()
                           if self.final_pose is not None else None),
        }


def compile_policy_result(result: PolicyResult,
                          initial_pose: Pose2D) -> CompiledChunk:
    """Convenience compiler for the existing policy result type."""
    return ActionChunkCompiler().compile(
        result.actions, initial_pose,
        terminal_intent=bool(result.terminal))


def timestamp() -> float:
    return time.time()


def _action_result_dict(result: VlnActionResult) -> dict[str, Any]:
    return {
        "status": result.status.value,
        "action_id": result.action_id,
        "action_index": result.action_index,
        "start_pose": result.start_pose,
        "target_pose": result.target_pose,
        "end_pose": result.end_pose,
        "failure_reason": result.failure_reason,
        "outcome_reason": result.outcome_reason,
        "safety_status": result.safety_status.value,
        "safety_verified": result.safety_verified,
        "position_error_m": result.position_error_m,
        "heading_error_deg": result.heading_error_deg,
        "diagnostics": result.diagnostics,
    }


def _action_request(raw: dict[str, Any], turn_id: int = 1,
                    index: int = 0, run_id: str = "") -> Any:
    return SimpleRequest(
        run_id=run_id, turn_id=turn_id, action_index=index,
        action_id=int(raw.get("action_id", 0)),
        action_magnitude=float(raw.get("magnitude",
                                       raw.get("action_magnitude", 0.0))),
        action_unit=str(raw.get("unit", raw.get("action_unit", "none"))))


class SimpleRequest:
    """Small request object for the reference executor's action surface."""

    def __init__(self, *, run_id: str, turn_id: int, action_index: int,
                 action_id: int, action_magnitude: float,
                 action_unit: str) -> None:
        self.run_id = run_id
        self.turn_id = turn_id
        self.action_index = action_index
        self.action_id = action_id
        self.action_magnitude = action_magnitude
        self.action_unit = action_unit


class FlashReferenceChunkExecutor:
    """Execute a full action block in reference mode, never by cmd_vel."""

    def __init__(self, executor: FlashReferenceExecutor) -> None:
        self._executor = executor
        self._compiler = ActionChunkCompiler()
        self._planner = TrajectoryPlanner()

    def execute(self, actions: list[PolicyAction | dict[str, Any]], *,
                run_id: str = "", terminal_intent: bool = False,
                ) -> TrajectoryExecutionResult:
        surface = self._executor._surface  # same package-owned reference path
        start = surface.get_pose()
        compiled = self._compiler.compile(actions, start,
                                          terminal_intent=terminal_intent)
        collision_map = (self._executor._collision
                         if self._executor._collision is not None
                         else surface.collision_map)
        plan = self._planner.plan(compiled, collision_map)
        out = TrajectoryExecutionResult(
            plan, ExecutionMode.FLASH_REFERENCE)
        if plan.blocked:
            out.status = "BLOCKED"
            out.reason = plan.blocked_reason
            out.final_pose = start
            return out
        out.status = "COMPLETED"
        for item in compiled.actions:
            if item.skipped_after_stop:
                out.action_results.append({
                    "raw": item.raw_action, "status": "SKIPPED",
                    "reason": item.skip_reason})
                continue
            raw = item.raw_action
            request = _action_request(raw, turn_id=1,
                                      index=item.action_index, run_id=run_id)
            result = self._executor.execute(request)
            out.action_results.append(_action_result_dict(result))
            if result.status != ExecutionStatus.COMPLETED:
                out.status = "PARTIAL" if out.actual_poses else "BLOCKED"
                out.reason = result.failure_reason or result.outcome_reason
                break
            out.actual_poses.append(surface.get_pose())
            if item.stop:
                out.stop_observed = True
        out.final_pose = surface.get_pose()
        if out.status == "COMPLETED":
            if out.final_pose.distance_to(plan.final_pose) > 1e-4 or abs(
                    out.final_pose.yaw_error_to(plan.final_pose)) > 1e-5:
                out.status = "PARTIAL"
                out.reason = "reference_final_pose_mismatch"
            if plan.stop_required and not out.stop_observed:
                out.status = "PARTIAL"
                out.reason = "stop_not_reached"
        # Reference mode has no physical rest measurement.  It must never
        # claim rest from a set_world_pose operation.
        out.rest_observed = False
        return out


class PhysicalTrajectoryExecutor:
    """Minimal feedback tracker over an existing legal command publisher.

    This class is simulator/robot-path agnostic.  The caller supplies the
    existing command publisher (which must retain TTL, watchdog, lease,
    generation and authority), pose getter and measured-velocity getter.
    It does not bypass Native Backend safety.
    """

    def __init__(self, publish: Any, get_pose: Any,
                 get_velocity: Any, *,
                 allow_combined_axis: bool = False,
                 max_v: float = 0.25, max_w: float = 0.25,
                 control_hz: float = 10.0,
                 wall_clock: Any = time.monotonic,
                 sleep: Any = time.sleep) -> None:
        self._publish = publish
        self._get_pose = get_pose
        self._get_velocity = get_velocity
        self._tracker = TrajectoryTracker(
            max_v=max_v, max_w=max_w,
            allow_combined_axis=allow_combined_axis)
        self._period = 1.0 / max(1.0, float(control_hz))
        self._clock = wall_clock
        self._sleep = sleep

    def _publish_command(self, vx: float, wz: float) -> None:
        self._publish(vx, wz)

    def execute(self, plan: TrajectoryPlan, *, cancel: Any = None,
                deadline_monotonic: float | None = None,
                stop_requested: bool = False) -> TrajectoryExecutionResult:
        out = TrajectoryExecutionResult(
            plan, ExecutionMode.PHYSICAL_TRAJECTORY)
        if plan.blocked:
            out.status = "BLOCKED"
            out.reason = plan.blocked_reason
            return out
        targets = plan.reference_path[1:]
        if not targets:
            out.status = "COMPLETED"
            out.final_pose = self._get_pose()
            return out
        index = 0
        while index < len(targets):
            if cancel is not None and cancel.is_set():
                self._publish_command(0.0, 0.0)
                out.status = "CANCELLED"
                out.reason = "cancelled"
                return out
            if stop_requested:
                self._publish_command(0.0, 0.0)
                out.status = "STOPPED"
                out.reason = "stop_requested"
                out.stop_observed = True
                return out
            if deadline_monotonic is not None and self._clock() >= deadline_monotonic:
                self._publish_command(0.0, 0.0)
                out.status = "TIMEOUT"
                out.reason = "task_deadline"
                return out
            pose = self._get_pose()
            target = targets[index]
            velocity = self._get_velocity()
            command = self._tracker.step(
                pose, target, velocity,
                remaining_s=(None if deadline_monotonic is None
                             else deadline_monotonic - self._clock()))
            out.actual_poses.append(pose)
            if command.status == "COMPLETED":
                index += 1
                continue
            if command.status in ("TIMEOUT", "STOPPED"):
                self._publish_command(0.0, 0.0)
                out.status = command.status
                out.reason = command.reason
                return out
            self._publish_command(command.vx, command.yaw_rate)
            out.action_results.append({
                "index": index, "target": target.as_dict(),
                "command": command.as_dict(),
            })
            self._sleep(self._period)
        self._publish_command(0.0, 0.0)
        final = self._get_pose()
        out.final_pose = final
        if final.distance_to(plan.final_pose) <= self._tracker.done_m and abs(
                final.yaw_error_to(plan.final_pose)) <= self._tracker.done_rad:
            out.status = "COMPLETED"
            out.stop_observed = plan.stop_required
        else:
            out.status = "PARTIAL"
            out.reason = "final_pose_tolerance"
        out.rest_observed = False
        return out
