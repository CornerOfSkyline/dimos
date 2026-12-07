#!/usr/bin/env python3
"""Shared offline loaders for the M3-04E1 forensics (CPU only).

Reads the immutable M3-04E evidence snapshot at base commit 1300492.  It
never writes into `artifacts/vln_m3/m3_04e_task30_closed_loop/`.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = REPO_ROOT / "artifacts/vln_m3/m3_04e_task30_closed_loop"
OUT = REPO_ROOT / "artifacts/vln_m3/m3_04e1_forensics"
BASE_COMMIT = "13004920e61f7509ace04ce7cc2c1b51213529de"


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(Path(path).read_bytes())


def load_json(path: Path) -> Any:
    return json.loads(Path(path).read_text())


def load_map(run: str = "run_01") -> dict[str, Any]:
    base = EVIDENCE / "runs" / run / "isaac" / "map"
    with np.load(base / "collision_map_1.npz") as data:
        return {
            "path": str(base / "collision_map_1.npz"),
            "sha256": sha256_file(base / "collision_map_1.npz"),
            "obstacle": data["obstacle"],
            "support": data["support"],
            "origin": tuple(float(v) for v in data["origin"]),
            "resolution": float(data["resolution"]),
            "footprint": tuple(float(v) for v in data["footprint"]),
            "meta": load_json(base / "collision_map_1.json"),
        }


def load_chunk(index: int = 2, run: str = "run_01") -> dict[str, Any]:
    return load_json(EVIDENCE / "runs" / run / "actions" /
                     f"chunk_{index:02d}.json")


def load_episode() -> dict[str, Any]:
    return load_json(EVIDENCE / "episode_identity.json")


def load_trajectory(run: str = "run_01") -> dict[str, Any]:
    return load_json(EVIDENCE / "runs" / run / "trajectory" /
                     "trajectory.json")


def load_metrics(run: str = "run_01") -> dict[str, Any]:
    return load_json(EVIDENCE / "runs" / run / "trajectory" /
                     "metrics.json")


def load_status(run: str = "run_01") -> dict[str, Any]:
    return load_json(EVIDENCE / "runs" / run / "M3_04E_STATUS.json")


def load_stored_sample() -> dict[str, Any]:
    return load_json(
        REPO_ROOT / "artifacts/vln_m3/m3_04d_task30/reference/"
                    "fine__kujiale_0047_6_1.json")


def cell_center(origin: tuple[float, float], resolution: float,
                row: int, col: int) -> tuple[float, float]:
    return (origin[0] + (col + 0.5) * resolution,
            origin[1] + (row + 0.5) * resolution)


def footprint_corners(x: float, y: float, yaw: float,
                      footprint: tuple[float, float, float, float],
                      margin: float) -> list[tuple[float, float]]:
    xmin, xmax, ymin, ymax = footprint
    local = [(xmin - margin, ymin - margin),
             (xmax + margin, ymin - margin),
             (xmax + margin, ymax + margin),
             (xmin - margin, ymax + margin)]
    c, s = math.cos(yaw), math.sin(yaw)
    return [(c * cx - s * cy + x, s * cx + c * cy + y) for cx, cy in local]


def cells_in_footprint(
        obstacle: np.ndarray, support: np.ndarray,
        origin: tuple[float, float], resolution: float,
        footprint: tuple[float, float, float, float],
        x: float, y: float, yaw: float,
        margin: float = 0.01) -> dict[str, Any]:
    """Replicate GridCollisionMap.pose_reason cell enumeration."""
    xmin, xmax, ymin, ymax = footprint
    corners = footprint_corners(x, y, yaw, footprint, margin)
    col0 = math.floor((min(p[0] for p in corners) - origin[0]) /
                      resolution)
    col1 = math.floor((max(p[0] for p in corners) - origin[0]) /
                      resolution)
    row0 = math.floor((min(p[1] for p in corners) - origin[1]) /
                      resolution)
    row1 = math.floor((max(p[1] for p in corners) - origin[1]) /
                      resolution)
    height, width = obstacle.shape
    occupied: list[dict[str, Any]] = []
    unsupported: list[dict[str, Any]] = []
    c, s = math.cos(yaw), math.sin(yaw)
    for row in range(row0, row1 + 1):
        for col in range(col0, col1 + 1):
            px, py = cell_center(origin, resolution, row, col)
            dx, dy = px - x, py - y
            lx = c * dx + s * dy
            ly = -s * dx + c * dy
            if not (xmin - margin <= lx <= xmax + margin
                    and ymin - margin <= ly <= ymax + margin):
                continue
            record = {
                "row": row, "col": col,
                "world_xy": [px, py],
                "local_xy": [lx, ly],
            }
            if obstacle[row, col]:
                occupied.append(record)
            if not support[row, col]:
                unsupported.append(record)
    reason = None
    if col0 < 0 or row0 < 0 or col1 >= width or row1 >= height:
        reason = "map_out_of_bounds"
    elif occupied:
        reason = "occupied_footprint"
    elif unsupported:
        reason = "unknown_or_no_floor"
    return {
        "reason": reason,
        "occupied_cells": occupied,
        "unsupported_cells": unsupported,
        "bbox_cells": [col0, col1, row0, row1],
        "footprint_corners_world": corners,
    }


def first_blocked_yaw(
        obstacle: np.ndarray, support: np.ndarray,
        origin: tuple[float, float], resolution: float,
        footprint: tuple[float, float, float, float],
        x: float, y: float, yaw_start: float,
        delta_deg: float, *, margin: float = 0.01,
        step_deg: float = 0.01) -> dict[str, Any] | None:
    steps = int(round(abs(delta_deg) / step_deg))
    sign = 1.0 if delta_deg >= 0 else -1.0
    for index in range(steps + 1):
        yaw = ((yaw_start + sign * math.radians(index * step_deg)
                + math.pi) % (2.0 * math.pi) - math.pi)
        result = cells_in_footprint(
            obstacle, support, origin, resolution, footprint,
            x, y, yaw, margin)
        if result["reason"] is not None:
            return {
                "step_deg": index * step_deg,
                "yaw_rad": yaw,
                "yaw_deg": math.degrees(yaw),
                "reason": result["reason"],
                "cells": result["occupied_cells"] +
                         result["unsupported_cells"],
            }
    return None


def sweep_union_cells(
        obstacle: np.ndarray, support: np.ndarray,
        origin: tuple[float, float], resolution: float,
        footprint: tuple[float, float, float, float],
        x: float, y: float, yaw_start: float, delta_deg: float,
        *, margin: float = 0.01, step_deg: float = 0.01
        ) -> list[tuple[int, int]]:
    steps = int(round(abs(delta_deg) / step_deg))
    sign = 1.0 if delta_deg >= 0 else -1.0
    cells: set[tuple[int, int]] = set()
    for index in range(steps + 1):
        yaw = ((yaw_start + sign * math.radians(index * step_deg)
                + math.pi) % (2.0 * math.pi) - math.pi)
        result = cells_in_footprint(
            obstacle, support, origin, resolution, footprint,
            x, y, yaw, margin)
        for cell in result["occupied_cells"]:
            cells.add((cell["row"], cell["col"]))
    return sorted(cells)


def decode_data_url(url: str) -> bytes:
    if not url.startswith("data:"):
        raise ValueError("not a data URL")
    _, payload = url.split(",", 1)
    return base64.b64decode(payload)


def request_images(request_path: Path) -> list[dict[str, Any]]:
    body = load_json(request_path)
    images = []
    for message_index, message in enumerate(body.get("messages", [])):
        for part in message.get("content", []):
            if part.get("type") == "image_url":
                raw = decode_data_url(part["image_url"]["url"])
                images.append({
                    "message_index": message_index,
                    "role": message["role"],
                    "bytes": len(raw),
                    "sha256": sha256_bytes(raw),
                    "raw": raw,
                })
    return images


def png_info(raw: bytes) -> dict[str, Any]:
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as image:
        image = image.convert("RGB")
        arr = np.asarray(image)
        return {
            "size_wh": [image.width, image.height],
            "mode": "RGB",
            "format": "PNG",
            "mean_rgb": [float(v) for v in arr.reshape(-1, 3).mean(0)],
            "std_rgb": [float(v) for v in arr.reshape(-1, 3).std(0)],
        }


def json_default(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"not serializable: {type(value)}")


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, default=json_default)
                    + "\n")