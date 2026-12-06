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

"""World occupancy from height-clipped USD geometry (reference-only).

This is an independent reimplementation of the DogCollisionMap idea used by
the in-house VLNVerse fork.  It is used only by the simulator reference
surface; it is not a physical safety claim.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np


def _clip_height(poly: np.ndarray, height: float, above: bool) -> np.ndarray:
    result = []
    for a, b in zip(poly, np.roll(poly, -1, axis=0), strict=False):
        ina = a[2] >= height if above else a[2] <= height
        inb = b[2] >= height if above else b[2] <= height
        if ina:
            result.append(a)
        if ina != inb:
            result.append(a + (b - a) * ((height - a[2]) / (b[2] - a[2])))
    return np.asarray(result)


def _world_points(points: Any, prim: Any, cache: Any) -> np.ndarray:
    transform = np.array(cache.GetLocalToWorldTransform(prim))
    return np.asarray(points, dtype=float) @ transform[:3, :3] \
        + transform[3, :3]


def _mesh_triangles(prim: Any, cache: Any) -> np.ndarray | None:
    from pxr import UsdGeom

    mesh = UsdGeom.Mesh(prim)
    pts = np.asarray(mesh.GetPointsAttr().Get(), dtype=float)
    if not len(pts):
        return None
    faces = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
    if not len(counts) or counts.max() < 3:
        return None
    offsets = np.r_[0, np.cumsum(counts)[:-1]]
    tri = []
    for k in range(1, int(counts.max()) - 1):
        starts = offsets[counts > k + 1]
        tri.append(np.stack([faces[starts], faces[starts + k],
                             faces[starts + k + 1]], axis=1))
    if not tri:
        return None
    pts = _world_points(pts, prim, cache)
    return pts[np.concatenate(tri)]


def _cube_triangles(prim: Any, cache: Any) -> np.ndarray:
    from pxr import UsdGeom

    cube = UsdGeom.Cube(prim)
    size = cube.GetSizeAttr().Get()
    half = 0.5 * (2.0 if size is None else float(size))
    corners = np.array([
        [-half, -half, -half], [half, -half, -half],
        [half, half, -half], [-half, half, -half],
        [-half, -half, half], [half, -half, half],
        [half, half, half], [-half, half, half],
    ], dtype=float)
    quads = ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
             (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))
    faces = []
    for a, b, c, d in quads:
        faces.append([a, b, c])
        faces.append([a, c, d])
    world = _world_points(corners, prim, cache)
    return world[np.asarray(faces)]


def _plane_triangles(prim: Any, cache: Any) -> np.ndarray:
    from pxr import UsdGeom

    plane = UsdGeom.Plane(prim)
    axis = str(plane.GetAxisAttr().Get() or "Z")
    width = float(plane.GetWidthAttr().Get() or 2.0)
    length = float(plane.GetLengthAttr().Get() or 2.0)
    half_w, half_l = 0.5 * width, 0.5 * length
    if axis == "X":
        quad = [(0.0, -half_w, -half_l), (0.0, half_w, -half_l),
                (0.0, half_w, half_l), (0.0, -half_w, half_l)]
    elif axis == "Y":
        quad = [(-half_w, 0.0, -half_l), (half_w, 0.0, -half_l),
                (half_w, 0.0, half_l), (-half_w, 0.0, half_l)]
    else:
        quad = [(-half_w, -half_l, 0.0), (half_w, -half_l, 0.0),
                (half_w, half_l, 0.0), (-half_w, half_l, 0.0)]
    world = _world_points(np.asarray(quad), prim, cache)
    return world[np.asarray([[0, 1, 2], [0, 2, 3]])]


class USDOccupancyMap:
    """[y,x] obstacle/support grid with oriented rectangular footprint checks."""

    def __init__(self, obstacle: np.ndarray, support: np.ndarray,
                 origin: tuple[float, float], resolution: float,
                 footprint: tuple[float, float, float, float],
                 margin_m: float = 0.01) -> None:
        self.obstacle = obstacle.astype(bool)
        self.support = support.astype(bool)
        self.origin = (float(origin[0]), float(origin[1]))
        self.resolution = float(resolution)
        self.footprint = tuple(float(value) for value in footprint)
        self.margin_m = float(margin_m)

    @classmethod
    def from_stage(cls, stage: Any, robot_path: str, *, floor_z: float,
                   body_top: float, footprint: tuple[float, float, float, float],
                   output: Path, generation: int,
                   resolution: float = 0.02) -> USDOccupancyMap:
        import cv2
        from pxr import Usd, UsdGeom

        cache = UsdGeom.XformCache(Usd.TimeCode.Default())
        obstacles: list[np.ndarray] = []
        floors: list[np.ndarray] = []
        type_counts: dict[str, int] = {}
        meshes = cubes = planes = 0
        triangles = 0
        for prim in stage.Traverse():
            if str(prim.GetPath()).startswith(robot_path):
                continue
            type_name = prim.GetTypeName()
            if type_name:
                type_counts[type_name] = type_counts.get(type_name, 0) + 1
            if not (prim.IsA(UsdGeom.Mesh) or prim.IsA(UsdGeom.Cube)
                    or prim.IsA(UsdGeom.Plane)):
                continue
            if UsdGeom.Imageable(prim).ComputeVisibility() == \
                    UsdGeom.Tokens.invisible:
                continue
            if prim.IsA(UsdGeom.Mesh):
                tri = _mesh_triangles(prim, cache)
                meshes += int(tri is not None)
            elif prim.IsA(UsdGeom.Cube):
                tri = _cube_triangles(prim, cache)
                cubes += 1
            else:
                tri = _plane_triangles(prim, cache)
                planes += 1
            if tri is None or not len(tri):
                continue
            triangles += len(tri)
            for target, lo, hi in (
                    (obstacles, floor_z + 0.06, floor_z + body_top + 0.05),
                    (floors, floor_z - 0.08, floor_z + 0.04)):
                z = tri[:, :, 2]
                selected = tri[(z.max(1) >= lo) & (z.min(1) <= hi)]
                full = selected[
                    (selected[:, :, 2].min(1) >= lo)
                    & (selected[:, :, 2].max(1) <= hi)]
                target.extend(full[:, :, :2])
                boundary = selected[
                    ~((selected[:, :, 2].min(1) >= lo)
                      & (selected[:, :, 2].max(1) <= hi))]
                for t in boundary:
                    p = _clip_height(t, lo, True)
                    if len(p) >= 3:
                        p = _clip_height(p, hi, False)
                    if len(p) >= 3:
                        target.append(p[:, :2])
        if not floors or not obstacles:
            output.mkdir(parents=True, exist_ok=True)
            (output / f"collision_map_{generation}_geometry.json").write_text(
                json.dumps({
                    "robot_path": robot_path,
                    "support_polygons": len(floors),
                    "obstacle_polygons": len(obstacles),
                    "mesh_prims": meshes, "cube_prims": cubes,
                    "plane_prims": planes, "triangles": triangles,
                    "prim_types": dict(sorted(type_counts.items())),
                }, indent=2) + "\n")
            raise RuntimeError("missing support/obstacle geometry")
        bounds = np.concatenate(obstacles)
        origin = np.floor((bounds.min(0) - 1.0) / resolution) * resolution
        shape = np.ceil((bounds.max(0) + 1.0 - origin) / resolution
                        ).astype(int)[::-1] + 1
        if np.prod(shape) > 16_000_000:
            raise RuntimeError(f"unexpected map extent {shape}")
        obs = np.zeros(shape, np.uint8)
        support = np.zeros(shape, np.uint8)
        for polys, arr in ((obstacles, obs), (floors, support)):
            for poly in polys:
                p = np.rint((poly - origin) / resolution).astype(np.int32)
                cv2.fillConvexPoly(arr, p, 1)
        output.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(output / f"collision_map_{generation}.npz",
                            obstacle=obs, support=support,
                            origin=origin, resolution=resolution,
                            footprint=footprint)
        cv2.imwrite(str(output / f"collision_map_{generation}.png"),
                    np.where(obs, 0, np.where(support, 255, 100)).astype(
                        np.uint8))
        (output / f"collision_map_{generation}.json").write_text(json.dumps({
            "source": "height-clipped USD triangles",
            "shape_yx": shape.tolist(), "origin_xy": origin.tolist(),
            "resolution_m": resolution,
            "height_obstacle": [floor_z + 0.06, floor_z + body_top + 0.05],
            "height_support": [floor_z - 0.08, floor_z + 0.04],
            "self_excluded": robot_path,
            "mesh_count": meshes, "cube_count": cubes,
            "plane_count": planes, "triangles": triangles,
            "obstacle_pixels": int(obs.sum()),
            "support_pixels": int(support.sum()),
            "hash": hashlib.sha256(obs.tobytes() + support.tobytes()).hexdigest(),
            "generation": generation,
        }, indent=2))
        return cls(obs, support, (float(origin[0]), float(origin[1])),
                   resolution, footprint)

    def _cell_center(self, row: int, col: int) -> tuple[float, float]:
        return (self.origin[0] + (col + 0.5) * self.resolution,
                self.origin[1] + (row + 0.5) * self.resolution)

    def pose_reason(self, x: float, y: float, yaw: float,
                    margin: float | None = None) -> str | None:
        m = self.margin_m if margin is None else float(margin)
        xmin, xmax, ymin, ymax = self.footprint
        c, s = math.cos(yaw), math.sin(yaw)
        corners = [(xmin - m, ymin - m), (xmax + m, ymin - m),
                   (xmax + m, ymax + m), (xmin - m, ymax + m)]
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
        delta = (yaw1 - yaw0 + math.pi) % (2.0 * math.pi) - math.pi
        radius = max(math.hypot(x, y) for x in self.footprint[:2]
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
