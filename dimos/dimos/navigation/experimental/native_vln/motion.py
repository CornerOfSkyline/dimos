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

"""Minimal SE(2) action compilation and map sweep checks for the native skill.

This is the subset of ``active_vln.flash_motion`` needed by the reference
backend: the frozen discrete action space, ideal SE(2) target poses, and the
oriented-footprint occupancy/support sweep.  It is simulator- and
model-independent.

Source: ``task/m3-04e2-live-agent-vln`` at
``dimos/navigation/experimental/active_vln/flash_motion.py`` (M3-04A),
reduced to the two classes the native integration actually uses.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

ACTION_STOP = 0
ACTION_FORWARD = 1
ACTION_LEFT = 2
ACTION_RIGHT = 3

FORWARD_CM = (25.0, 50.0, 75.0)
TURN_DEG = (15.0, 30.0, 45.0)


def wrap_rad(value: float) -> float:
    return (value + math.pi) % (2.0 * math.pi) - math.pi


@dataclass(frozen=True)
class Pose2D:
    """Planar SE(2) pose. ``yaw`` is radians, CCW positive."""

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
        return Pose2D(
            self.x + distance_m * math.cos(self.yaw),
            self.y + distance_m * math.sin(self.yaw),
            wrap_rad(self.yaw),
        )

    def rotated(self, delta_rad: float) -> Pose2D:
        return Pose2D(self.x, self.y, wrap_rad(self.yaw + delta_rad))


@dataclass(frozen=True)
class CompiledAction:
    action_id: int
    magnitude: float
    unit: str
    start_pose: Pose2D
    end_pose: Pose2D
    stop: bool = False


class ActionChunkError(ValueError):
    """A raw action is outside the frozen ActionVLN action space."""


def compile_action(action_id: int, magnitude: float, unit: str,
                   pose: Pose2D) -> CompiledAction:
    """Compile one frozen action to an ideal body-frame SE(2) target."""
    action_id = int(action_id)
    magnitude = float(magnitude)
    if action_id == ACTION_STOP:
        return CompiledAction(action_id, 0.0, "none", pose, pose, stop=True)
    if action_id == ACTION_FORWARD:
        if unit != "cm" or magnitude not in FORWARD_CM:
            raise ActionChunkError(
                f"unsupported forward action: {magnitude} {unit}")
        return CompiledAction(
            action_id, magnitude, unit, pose,
            pose.translated(magnitude / 100.0))
    if action_id in (ACTION_LEFT, ACTION_RIGHT):
        if unit != "deg" or magnitude not in TURN_DEG:
            raise ActionChunkError(
                f"unsupported turn action: {magnitude} {unit}")
        signed = magnitude if action_id == ACTION_LEFT else -magnitude
        return CompiledAction(
            action_id, magnitude, unit, pose,
            pose.rotated(math.radians(signed)))
    raise ActionChunkError(f"unknown action_id {action_id}")


class GridCollisionMap:
    """Occupancy/support grid with an oriented rectangular footprint sweep."""

    def __init__(self, obstacle: Any, support: Any,
                 origin: tuple[float, float], resolution: float,
                 footprint: tuple[float, float, float, float],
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

    def pose_reason(self, x: float, y: float, yaw: float,
                    margin: float | None = None) -> str | None:
        m = self.margin_m if margin is None else float(margin)
        xmin, xmax, ymin, ymax = self.footprint
        corners = [(xmin - m, ymin - m), (xmax + m, ymin - m),
                   (xmax + m, ymax + m), (xmin - m, ymax + m)]
        c, s = math.cos(yaw), math.sin(yaw)
        world = [(c * cx - s * cy + x, s * cx + c * cy + y)
                 for cx, cy in corners]
        xs = [point[0] for point in world]
        ys = [point[1] for point in world]
        col0 = math.floor((min(xs) - self.origin[0]) / self.resolution)
        col1 = math.floor((max(xs) - self.origin[0]) / self.resolution)
        row0 = math.floor((min(ys) - self.origin[1]) / self.resolution)
        row1 = math.floor((max(ys) - self.origin[1]) / self.resolution)
        height, width = self.obstacle.shape
        if col0 < 0 or row0 < 0 or col1 >= width or row1 >= height:
            return "map_out_of_bounds"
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
        for index in range(steps + 1):
            t = index / steps
            x = (1.0 - t) * start[0] + t * end[0]
            y = (1.0 - t) * start[1] + t * end[1]
            reason = self.pose_reason(x, y, yaw0 + t * delta)
            if reason:
                return reason
        return None
