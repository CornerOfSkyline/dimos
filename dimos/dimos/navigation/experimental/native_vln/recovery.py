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

"""Deterministic local recovery planning on the reference collision map.

The planner never sees the episode goal, expert path or stored actions.  It
only evaluates body-frame action candidates against the same GridCollisionMap
and footprint used by the PrefixSafe executor.  The Agent selects one option
by ID; it cannot submit arbitrary x/y/yaw, speeds or action lists.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from dimos.navigation.experimental.native_vln.motion import (
    GridCollisionMap,
    Pose2D,
    wrap_rad,
)


FRAME = "REFERENCE_MAP_ASSISTED"
MAP_ASSIST = "REFERENCE_MAP_ASSISTED"
MAX_RECOVERY_ACTIONS = 2
MAX_CLEARANCE_M = 1.5

_FORWARD = (25.0, 50.0, 75.0)
_TURNS = (("right", 15.0), ("left", 15.0),
          ("right", 30.0), ("left", 30.0),
          ("right", 45.0), ("left", 45.0))


def _action(action_id: int, action_type: str, magnitude: float,
            unit: str) -> dict[str, Any]:
    return {"action_id": action_id, "action_type": action_type,
            "magnitude": float(magnitude), "unit": unit}


def _apply(pose: Pose2D, action: dict[str, Any]) -> Pose2D:
    if action["action_type"] == "forward":
        distance = float(action["magnitude"]) / 100.0
        return Pose2D(pose.x + distance * math.cos(pose.yaw),
                      pose.y + distance * math.sin(pose.yaw), pose.yaw)
    delta = math.radians(float(action["magnitude"]))
    if action["action_type"] == "right":
        delta = -delta
    return Pose2D(pose.x, pose.y, wrap_rad(pose.yaw + delta))


@dataclass
class LocalRecoveryOption:
    option_id: str
    actions: list[dict[str, Any]]
    start_pose: dict[str, Any]
    end_pose: dict[str, Any]
    description: str
    action_count: int
    execution_kind: str = "AGENT_LOCAL_RECOVERY"
    safety: str = "SAFE_ON_REFERENCE_MAP"

    def as_dict(self) -> dict[str, Any]:
        return {
            "option_id": self.option_id,
            "actions": list(self.actions),
            "action_count": self.action_count,
            "start_pose": self.start_pose,
            "end_pose": self.end_pose,
            "description": self.description,
            "execution_kind": self.execution_kind,
            "safety": self.safety,
            "source": FRAME,
            "physical_success": False,
        }


@dataclass
class LocalRecoveryPlan:
    plan_id: str
    run_id: str
    world_id: str
    created_at: float
    observation_id: str
    map_revision: str
    pose: dict[str, Any]
    options: list[LocalRecoveryOption] = field(default_factory=list)
    local_environment: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "run_id": self.run_id,
            "world_id": self.world_id,
            "created_at": self.created_at,
            "observation_id": self.observation_id,
            "map_revision": self.map_revision,
            "pose": self.pose,
            "options": [o.as_dict() for o in self.options],
            "local_environment": self.local_environment,
            "safe_recovery_exists": bool(self.options),
            "frame": FRAME,
            "map_assist": MAP_ASSIST,
            "not_online_perception": True,
            "physical_success": False,
        }


class LocalRecoveryPlanner:
    """Generate only deterministic, map-checked body-frame recovery options."""

    def __init__(self, *, max_actions: int = MAX_RECOVERY_ACTIONS,
                 clearance_step_m: float = 0.05) -> None:
        self.max_actions = int(max_actions)
        self.clearance_step_m = float(clearance_step_m)

    def _safe(self, grid: GridCollisionMap, pose: Pose2D,
              actions: list[dict[str, Any]]) -> tuple[bool, str | None,
                                                      Pose2D]:
        current = pose
        for action in actions:
            if action["action_type"] == "forward":
                end = _apply(current, action)
                reason = grid.swept_reason(
                    (current.x, current.y), (end.x, end.y),
                    current.yaw, end.yaw)
            else:
                end = _apply(current, action)
                reason = grid.swept_reason(
                    (current.x, current.y), (end.x, end.y),
                    current.yaw, end.yaw)
            if reason is not None:
                return False, reason, current
            current = end
        return True, None, current

    def _clearance(self, grid: GridCollisionMap, pose: Pose2D,
                   bearing_deg: float) -> dict[str, Any]:
        angle = pose.yaw + math.radians(bearing_deg)
        free = 0.0
        reason = None
        distance = 0.0
        while distance < MAX_CLEARANCE_M:
            distance = min(MAX_CLEARANCE_M,
                           distance + self.clearance_step_m)
            x = pose.x + distance * math.cos(angle)
            y = pose.y + distance * math.sin(angle)
            reason = grid.pose_reason(x, y, angle)
            if reason is not None:
                break
            free = distance
        return {
            "bearing_deg": float(bearing_deg),
            "clearance_m": round(free, 3),
            "blocked_at_m": (round(distance, 3)
                             if reason is not None and free < MAX_CLEARANCE_M
                             else None),
            "reason": reason,
            "frame": "ROBOT_BODY",
        }

    def _local_environment(self, grid: GridCollisionMap,
                           pose: Pose2D) -> dict[str, Any]:
        sectors = [self._clearance(grid, pose, bearing)
                   for bearing in range(-180, 180, 30)]
        # Order sectors from front through left/right for a stable body-frame
        # presentation.  Positive bearings are to the robot's left.
        return {
            "frame": "ROBOT_BODY",
            "map_assist": MAP_ASSIST,
            "not_online_perception": True,
            "pose": pose.as_dict(),
            "footprint": list(grid.footprint),
            "resolution_m": grid.resolution,
            "margin_m": grid.margin_m,
            "sectors": sectors,
            "note": ("Clearance is computed on the static reference collision "
                     "map in the robot body frame; it is not live perception."),
        }

    def plan(self, grid: GridCollisionMap, pose: Pose2D, *,
             plan_id: str, run_id: str, world_id: str, created_at: float,
             observation_id: str, map_revision: str) -> LocalRecoveryPlan:
        options: list[LocalRecoveryOption] = []
        counter = 0

        def add(actions: list[dict[str, Any]], description: str) -> None:
            nonlocal counter
            if not actions or len(actions) > self.max_actions:
                return
            safe, reason, end = self._safe(grid, pose, actions)
            if not safe:
                return
            counter += 1
            options.append(LocalRecoveryOption(
                option_id=f"LR-{counter:02d}",
                actions=actions,
                start_pose=pose.as_dict(),
                end_pose=end.as_dict(),
                description=description,
                action_count=len(actions),
            ))

        # Two-action turn+forward candidates first: they change the blocked
        # straight line while keeping the recovery bounded to two primitives.
        for direction, deg in _TURNS:
            turn = _action(2 if direction == "left" else 3, direction,
                           deg, "deg")
            for forward_cm in _FORWARD:
                forward = _action(1, "forward", forward_cm, "cm")
                add([turn, forward],
                    f"turn {direction} {deg:g} degrees, then move forward "
                    f"{forward_cm:g}cm")
        # Single-action candidates are still valid bounded recoveries.
        for forward_cm in _FORWARD:
            add([_action(1, "forward", forward_cm, "cm")],
                f"move forward {forward_cm:g}cm")
        for direction, deg in _TURNS:
            add([_action(2 if direction == "left" else 3, direction,
                         deg, "deg")],
                f"turn {direction} {deg:g} degrees in place")

        return LocalRecoveryPlan(
            plan_id=plan_id,
            run_id=run_id,
            world_id=world_id,
            created_at=created_at,
            observation_id=observation_id,
            map_revision=map_revision,
            pose=pose.as_dict(),
            options=options,
            local_environment=self._local_environment(grid, pose),
        )
