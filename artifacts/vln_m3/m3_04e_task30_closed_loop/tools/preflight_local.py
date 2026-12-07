#!/usr/bin/env python3
"""M3-04E local preflight: load kujiale USD, build map, render start view.

No model request, no action execution.  Run with the local Isaac Sim 5.1
Python environment:
  OMNI_KIT_ACCEPT_EULA=YES CUDA_VISIBLE_DEVICES=0 \
    /home/zjf/miniforge3/envs/vln_isaac51/bin/python \
    artifacts/vln_m3/m3_04e_task30_closed_loop/tools/preflight_local.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import time

from isaaclab.app import AppLauncher


def quat_wxyz_to_yaw(q: tuple[float, float, float, float]) -> float:
    w, x, y, z = q
    return math.atan2(2.0 * (w * z + x * y),
                      1.0 - 2.0 * (y * y + z * z))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--x", type=float, default=2.904351234436035)
    parser.add_argument("--y", type=float, default=2.0773706436157227)
    parser.add_argument("--yaw-wxyz", nargs=4, type=float,
                        default=[-0.09115181118249893, 0.0, 0.0,
                                 0.9958370327949524])
    parser.add_argument("--camera-local", nargs=3, type=float,
                        default=[0.0, 0.0, 1.25])
    parser.add_argument("--camera-quat-wxyz", nargs=4, type=float,
                        default=[0.5, 0.5, -0.5, -0.5])
    parser.add_argument("--width", type=int, default=256)
    parser.add_argument("--height", type=int, default=256)
    parser.add_argument("--focal", type=float, default=18.0)
    parser.add_argument("--aperture", type=float, default=36.0)
    parser.add_argument("--resolution", type=float, default=0.05)
    AppLauncher.add_app_launcher_args(parser)
    args = parser.parse_args()
    args.headless = True
    args.enable_cameras = True
    args.device = "cuda:0"

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    started = time.time()
    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app
    try:
        import numpy as np
        import omni.replicator.core as rep
        import omni.usd
        from PIL import Image
        from pxr import Gf, UsdGeom

        scene = Path(args.scene).resolve()
        if not scene.exists():
            raise SystemExit(f"scene missing: {scene}")
        omni.usd.get_context().open_stage(str(scene))
        for _ in range(40):
            simulation_app.update()
        stage = omni.usd.get_context().get_stage()
        bbox_cache = UsdGeom.BBoxCache(
            0, [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
        world_bbox = bbox_cache.ComputeWorldBound(stage.GetPseudoRoot())
        bbox_range = world_bbox.ComputeAlignedRange()
        bbox = {
            "min": list(bbox_range.GetMin()),
            "max": list(bbox_range.GetMax()),
            "size": list(bbox_range.GetSize()),
        }

        # Occupancy map from the same USD geometry used by the reference
        # executor.  The robot path is intentionally a non-existent prim:
        # this scene contains no Go2 body.
        sys.path.insert(0, "/home/zjf/workspace/dimos_ws-m3-04e/dimos")
        from dimos.simulation.isaac_go2.usd_collision import USDOccupancyMap

        map_started = time.time()
        occupancy = USDOccupancyMap.from_stage(
            stage,
            "/World/__M3_04E_NO_ROBOT__",
            floor_z=0.0,
            body_top=0.50,
            footprint=(-0.35, 0.35, -0.20, 0.20),
            output=out / "collision",
            generation=0,
            resolution=args.resolution,
        )
        map_seconds = time.time() - map_started

        yaw = quat_wxyz_to_yaw(tuple(args.yaw_wxyz))
        stage = omni.usd.get_context().get_stage()
        base_path = "/World/M3_04E_Base"
        base = UsdGeom.Xform.Define(stage, base_path)
        base_xform = UsdGeom.Xformable(base)
        base_xform.AddTranslateOp().Set(Gf.Vec3d(args.x, args.y, 0.0))
        base_xform.AddOrientOp().Set(Gf.Quatf(
            math.cos(yaw / 2.0), Gf.Vec3f(0.0, 0.0, math.sin(yaw / 2.0))))
        camera_path = f"{base_path}/camera"
        camera = UsdGeom.Camera.Define(stage, camera_path)
        camera.CreateFocalLengthAttr(args.focal)
        camera.CreateHorizontalApertureAttr(args.aperture)
        camera.CreateVerticalApertureAttr(args.aperture * 0.75)
        camera.CreateClippingRangeAttr(Gf.Vec2f(0.05, 1000.0))
        cam_xform = UsdGeom.Xformable(camera)
        cam_xform.AddTranslateOp().Set(Gf.Vec3d(*args.camera_local))
        cam_xform.AddOrientOp().Set(Gf.Quatf(
            args.camera_quat_wxyz[0], Gf.Vec3f(*args.camera_quat_wxyz[1:])))
        simulation_app.update()
        render_product = rep.create.render_product(
            camera_path, (args.width, args.height))
        rgb = rep.AnnotatorRegistry.get_annotator("rgb")
        rgb.attach(render_product)
        for _ in range(40):
            simulation_app.update()
        data = rgb.get_data()
        if data is None:
            raise SystemExit("renderer returned no RGB")
        array = data[..., :3].astype("uint8")
        image_path = out / "initial_rgb.png"
        Image.fromarray(array).save(image_path, format="PNG")
        raw = image_path.read_bytes()
        xform_cache = UsdGeom.XformCache()
        cam_world = xform_cache.GetLocalToWorldTransform(
            stage.GetPrimAtPath(camera_path))
        cam_t = cam_world.ExtractTranslation()
        cam_q = cam_world.ExtractRotationQuat()
        collision_reason = occupancy.pose_reason(args.x, args.y, yaw)
        meta = {
            "scene": str(scene),
            "scene_bytes": scene.stat().st_size,
            "bbox": bbox,
            "base_position": [args.x, args.y, 0.0],
            "base_quat_wxyz": list(args.yaw_wxyz),
            "base_yaw_deg": math.degrees(yaw),
            "camera_local_translate": list(args.camera_local),
            "camera_local_quat_wxyz": list(args.camera_quat_wxyz),
            "camera_world_translation": [float(v) for v in cam_t],
            "camera_world_quat_wxyz": [float(cam_q.GetReal()),
                                      *[float(v) for v in cam_q.GetImaginary()]],
            "width": args.width,
            "height": args.height,
            "focal_length_mm": args.focal,
            "horizontal_aperture_mm": args.aperture,
            "hfov_deg": math.degrees(2.0 * math.atan(
                args.aperture / (2.0 * args.focal))),
            "initial_pose_collision": collision_reason,
            "occupancy": {
                "shape_yx": list(occupancy.obstacle.shape),
                "origin_xy": list(occupancy.origin),
                "resolution_m": occupancy.resolution,
                "obstacle_pixels": int(occupancy.obstacle.sum()),
                "support_pixels": int(occupancy.support.sum()),
                "map_seconds": map_seconds,
            },
            "image_sha256": hashlib.sha256(raw).hexdigest(),
            "image_bytes": len(raw),
            "total_seconds": time.time() - started,
            "rendered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        (out / "preflight.json").write_text(json.dumps(meta, indent=1) + "\n")
        print(json.dumps(meta, indent=1))
        rgb.detach()
        render_product.destroy()
    finally:
        simulation_app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())