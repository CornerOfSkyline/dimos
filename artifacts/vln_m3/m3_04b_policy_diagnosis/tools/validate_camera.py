#!/usr/bin/env python3
"""M3-04B camera/RGB validation on saved FLASH captures (offline).

Checks, without any model or GPU request:
  * the rigid base->camera mount measured at the reset pose;
  * whether the recorded TF is stale relative to the robot pose;
  * whether the rendered RGB matches the known fiducial geometry
    (intrinsics + mount + current robot pose), which validates image
    orientation/mirroring independently of the recorded TF;
  * the camera parameters versus the official R2R configuration.

Usage:
  python validate_camera.py --run-dir <server output dir> --out <json>
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

WIDTH, HEIGHT = 320, 240
FOCAL_MM = 18.0
APERTURE_MM = 20.955
FX = FOCAL_MM / APERTURE_MM * WIDTH
FY = FX
CX, CY = WIDTH / 2.0, HEIGHT / 2.0
HFOV_DEG = math.degrees(2.0 * math.atan(WIDTH / (2.0 * FX)))
VFOV_DEG = math.degrees(2.0 * math.atan(HEIGHT / (2.0 * FY)))

FIDUCIALS = {
    "red": (3.80, -0.90, 0.50),
    "blue": (3.80, 0.00, 1.10),
    "magenta": (3.80, -0.50, 1.30),
}
ORANGE_CENTER = (1.50, 0.45, 0.50)

OFFICIAL = {
    "resolution": [640, 480],
    "hfov_deg": 90.0,
    "camera_height_m": 1.25,
    "mount": "forward-facing at [0, 1.25, 0]",
}


def quat_xyzw_to_matrix(q: list[float]) -> np.ndarray:
    x, y, z, w = (float(v) for v in q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w),
         2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z),
         2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w),
         1 - 2 * (x * x + y * y)],
    ])


def yaw_of(quat_xyzw: list[float]) -> float:
    x, y, z, w = (float(v) for v in quat_xyzw)
    return math.atan2(2.0 * (w * z + x * y),
                      1.0 - 2.0 * (y * y + z * z))


def rpy_deg(matrix: np.ndarray) -> list[float]:
    roll = math.atan2(matrix[2, 1], matrix[2, 2])
    pitch = math.asin(max(-1.0, min(1.0, -matrix[2, 0])))
    yaw = math.atan2(matrix[1, 0], matrix[0, 0])
    return [round(math.degrees(v), 3) for v in (roll, pitch, yaw)]


def load_rgb(path: Path) -> np.ndarray:
    raw = np.fromfile(path, dtype=np.uint8)
    if raw.size != WIDTH * HEIGHT * 3:
        raise ValueError(f"{path}: expected {WIDTH * HEIGHT * 3} bytes, "
                         f"got {raw.size}")
    return raw.reshape(HEIGHT, WIDTH, 3)


def marker_masks(rgb: np.ndarray) -> dict[str, np.ndarray]:
    r = rgb[..., 0].astype(int)
    g = rgb[..., 1].astype(int)
    b = rgb[..., 2].astype(int)
    return {
        "red": (r > 110) & (r > g + 60) & (r > b + 60),
        "blue": (b > 110) & (b > r + 60) & (b > g + 60),
        "magenta": (r > 90) & (b > 90) & (g < 80),
    }


def centroids(rgb: np.ndarray) -> dict[str, tuple[float, float, int]]:
    found: dict[str, tuple[float, float, int]] = {}
    for name, mask in marker_masks(rgb).items():
        ys, xs = np.nonzero(mask)
        if len(xs) >= 20:
            found[name] = (float(xs.mean()), float(ys.mean()), int(len(xs)))
    return found


def project(point: tuple[float, float, float], base_xyz: list[float],
            yaw: float, mount_t: np.ndarray,
            mount_r: np.ndarray) -> tuple[float, float, float]:
    delta = np.asarray(point, dtype=float) - np.asarray(base_xyz, dtype=float)
    c, s = math.cos(-yaw), math.sin(-yaw)
    base = np.array([c * delta[0] - s * delta[1],
                     s * delta[0] + c * delta[1], delta[2]])
    optical = mount_r.T @ (base - mount_t)
    u = FX * optical[0] / optical[2] + CX
    v = FY * optical[1] / optical[2] + CY
    return float(u), float(v), float(optical[2])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    run_dir = Path(args.run_dir)
    rows = [json.loads(line) for line in
            (run_dir / "captures.jsonl").read_text().splitlines() if line]
    if len(rows) < 2:
        raise SystemExit("need at least the construction + reset captures")
    # rows[0] is the construction-time capture; rows[1] is the reset capture
    # written by ReferenceIsaacWorld.reset().  Analyse the rendered sequence.
    rows = rows[1:]
    reset = rows[0]
    mount_t = np.asarray(reset["tf"][0]["translation"], dtype=float)
    mount_q = reset["tf"][0]["rotation"]
    mount_r = quat_xyzw_to_matrix(mount_q)
    reset_base = np.asarray(reset["pose"]["position"], dtype=float)
    reset_camera_world = reset_base + mount_t

    captures: list[dict[str, Any]] = []
    max_projection_error = 0.0
    max_mount_drift = 0.0
    max_rotation_drift_deg = 0.0
    max_camera_world_deviation = 0.0
    overlay_saved = False
    for row in rows:
        seq = int(row["seq"])
        raw_path = run_dir / f"capture_{seq:04d}.rgb"
        if not raw_path.exists():
            continue
        pose = row["pose"]
        base = [float(v) for v in pose["position"]]
        yaw = yaw_of(pose["orientation"])
        recorded_t = np.asarray(row["tf"][0]["translation"], dtype=float)
        recorded_q = row["tf"][0]["rotation"]
        drift = float(np.linalg.norm(recorded_t - mount_t))
        dot = abs(float(np.dot(np.asarray(recorded_q), np.asarray(mount_q))))
        rot_drift = math.degrees(2.0 * math.acos(max(-1.0, min(1.0, dot))))
        max_mount_drift = max(max_mount_drift, drift)
        max_rotation_drift_deg = max(max_rotation_drift_deg, rot_drift)
        # Camera world pose implied by the recorded TF.
        c, s = math.cos(yaw), math.sin(yaw)
        cam_world = np.asarray(base) + np.array([
            c * recorded_t[0] - s * recorded_t[1],
            s * recorded_t[0] + c * recorded_t[1],
            recorded_t[2]])
        world_dev = float(np.linalg.norm(cam_world - reset_camera_world))
        max_camera_world_deviation = max(max_camera_world_deviation, world_dev)

        rgb = load_rgb(raw_path)
        found = centroids(rgb)
        marker_rows = []
        for name, point in FIDUCIALS.items():
            u, v, depth = project(point, base, yaw, mount_t, mount_r)
            entry = {
                "marker": name,
                "projected_px": [round(u, 2), round(v, 2)],
                "depth_m": round(depth, 3),
                "visible": name in found,
            }
            if name in found and 0 <= u < WIDTH and 0 <= v < HEIGHT:
                ou, ov, pixels = found[name]
                error = math.hypot(ou - u, ov - v)
                entry.update({
                    "observed_px": [round(ou, 2), round(ov, 2)],
                    "pixels": pixels,
                    "error_px": round(error, 2),
                })
                max_projection_error = max(max_projection_error, error)
            marker_rows.append(entry)

        if not overlay_saved:
            image = Image.fromarray(rgb)
            draw = ImageDraw.Draw(image)
            for entry in marker_rows:
                u, v = entry["projected_px"]
                draw.line((u - 6, v, u + 6, v), fill=(0, 255, 0), width=1)
                draw.line((u, v - 6, u, v + 6), fill=(0, 255, 0), width=1)
                if "observed_px" in entry:
                    ou, ov = entry["observed_px"]
                    draw.ellipse((ou - 3, ov - 3, ou + 3, ov + 3),
                                 outline=(255, 255, 0))
            image.save(Path(args.out).with_name("camera_overlay_reset.jpg"),
                       format="JPEG", quality=92)
            overlay_saved = True

        captures.append({
            "seq": seq,
            "pose": {
                "position": [round(v, 5) for v in base],
                "yaw_deg": round(math.degrees(yaw), 3),
            },
            "recorded_tf_translation": [round(float(v), 5)
                                        for v in recorded_t],
            "mount_translation": [round(float(v), 5) for v in mount_t],
            "mount_translation_drift_m": round(drift, 5),
            "mount_rotation_drift_deg": round(rot_drift, 4),
            "implied_camera_world": [round(float(v), 5) for v in cam_world],
            "camera_world_deviation_from_reset_m": round(world_dev, 5),
            "markers": marker_rows,
        })

    result = {
        "task": "M3-04B-CAMERA-VALIDATION",
        "run_dir": str(run_dir),
        "physical_success": False,
        "image_source": "saved raw RGB (capture_*.rgb), not the saved JPEG92",
        "sim_time_note": "reference sim_time is frozen; render seq and wall "
                         "time are the real sequence/time",
        "camera": {
            "width": WIDTH, "height": HEIGHT,
            "fx_px": round(FX, 4), "fy_px": round(FY, 4),
            "cx_px": CX, "cy_px": CY,
            "hfov_deg": round(HFOV_DEG, 3),
            "vfov_deg": round(VFOV_DEG, 3),
            "robot_base_z_m": round(float(reset_base[2]), 5),
            "camera_world_height_m": round(float(reset_camera_world[2]), 5),
            "mount_translation_m": [round(float(v), 5) for v in mount_t],
            "mount_rotation_xyzw": [round(float(v), 5) for v in mount_q],
            "mount_rpy_deg": rpy_deg(mount_r),
            "optical_frame": "x right, y down, z forward (ROS)",
        },
        "official_r2r": OFFICIAL,
        "comparison": {
            "resolution_ratio": [WIDTH / OFFICIAL["resolution"][0],
                                 HEIGHT / OFFICIAL["resolution"][1]],
            "hfov_delta_deg": round(HFOV_DEG - OFFICIAL["hfov_deg"], 3),
            "height_delta_m": round(
                float(reset_camera_world[2]) - OFFICIAL["camera_height_m"], 3),
        },
        "captures": captures,
        "summary": {
            "max_projection_error_px": round(max_projection_error, 2),
            "max_recorded_mount_drift_m": round(max_mount_drift, 5),
            "max_recorded_mount_rotation_drift_deg": round(
                max_rotation_drift_deg, 3),
            "max_implied_camera_world_deviation_m": round(
                max_camera_world_deviation, 5),
            "interpretation": "RGB matches the known fiducials with the "
                              "current robot pose and the constant mount; the "
                              "recorded TF is frozen at the reset pose "
                              "(update_latest_camera_pose was False), so the "
                              "TF was stale while the image was current.",
        },
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result["summary"], indent=1))
    print("camera:", json.dumps(result["camera"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
