#!/usr/bin/env python3
"""Render a VLNVerse kujiale scene in local Isaac Sim (DimOS workspace).

Loads the scene USD, places a 256x256 / HFOV 90 camera at the task30 route
start pose (base pose * navigation_camera local pose), renders a frame,
and writes the image plus camera metadata.  No robot action or closed-loop
navigation is performed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import time

from isaaclab.app import AppLauncher


def quat_mul(a: tuple[float, float, float, float],
             b: tuple[float, float, float, float]
             ) -> tuple[float, float, float, float]:
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw)


def quat_rotate(q: tuple[float, float, float, float],
                v: tuple[float, float, float]
                ) -> tuple[float, float, float]:
    w, x, y, z = q
    vx, vy, vz = v
    cv = (y * vz - z * vy, z * vx - x * vz, x * vy - y * vx)
    ccv = (y * cv[2] - z * cv[1], z * cv[0] - x * cv[2],
           x * cv[1] - y * cv[0])
    return (vx + 2.0 * (w * cv[0] + ccv[0]),
            vy + 2.0 * (w * cv[1] + ccv[1]),
            vz + 2.0 * (w * cv[2] + ccv[2]))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--x", type=float, default=0.4786391573556119)
    parser.add_argument("--y", type=float, default=1.0675879109299586)
    parser.add_argument("--z", type=float, default=0.0)
    parser.add_argument("--base-quat-wxyz", nargs=4, type=float,
                        default=[0.038942512943110116, 0.0, 0.0,
                                 0.9992414526457936])
    parser.add_argument("--camera-local", nargs=3, type=float,
                        default=[0.0, 0.0, 1.25])
    parser.add_argument("--camera-quat-wxyz", nargs=4, type=float,
                        default=[0.5, 0.5, -0.5, -0.5])
    parser.add_argument("--width", type=int, default=256)
    parser.add_argument("--height", type=int, default=256)
    parser.add_argument("--focal", type=float, default=18.0)
    parser.add_argument("--aperture", type=float, default=36.0)
    parser.add_argument("--variant", choices=("compose", "base_only",
                                             "camera_only"),
                        default="compose")
    AppLauncher.add_app_launcher_args(parser)
    args = parser.parse_args()
    args.headless = True
    args.enable_cameras = True
    args.device = "cuda:0"
    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app
    try:
        import omni.replicator.core as rep
        import omni.usd
        from pxr import Gf, UsdGeom

        scene_path = Path(args.scene).resolve()
        if not scene_path.exists():
            raise SystemExit(f"scene missing: {scene_path}")
        omni.usd.get_context().open_stage(str(scene_path))
        for _ in range(30):
            simulation_app.update()
        base_q = tuple(args.base_quat_wxyz)
        cam_local = tuple(args.camera_local)
        cam_q = tuple(args.camera_quat_wxyz)
        if args.variant == "compose":
            offset = quat_rotate(base_q, cam_local)
            world_pos = (args.x + offset[0], args.y + offset[1],
                         args.z + offset[2])
            world_q = quat_mul(base_q, cam_q)
        elif args.variant == "base_only":
            world_pos = (args.x, args.y, args.z)
            world_q = base_q
        else:
            world_pos = cam_local
            world_q = cam_q
        stage = omni.usd.get_context().get_stage()
        camera_path = "/World/DimOSVLNVerseCamera"
        camera = UsdGeom.Camera.Define(stage, camera_path)
        camera.CreateFocalLengthAttr(args.focal)
        camera.CreateHorizontalApertureAttr(args.aperture)
        camera.CreateVerticalApertureAttr(args.aperture * 0.75)
        camera.CreateClippingRangeAttr(Gf.Vec2f(0.05, 1000.0))
        xform = UsdGeom.Xformable(camera)
        xform.AddTranslateOp().Set(Gf.Vec3d(*world_pos))
        xform.AddOrientOp().Set(Gf.Quatf(world_q[0],
                                        Gf.Vec3f(*world_q[1:])))
        simulation_app.update()
        render_product = rep.create.render_product(
            camera_path, (args.width, args.height))
        rgb = rep.AnnotatorRegistry.get_annotator("rgb")
        rgb.attach(render_product)
        for _ in range(30):
            simulation_app.update()
        data = rgb.get_data()
        if data is None:
            raise SystemExit("renderer returned no RGB")
        array = data[..., :3]
        from PIL import Image
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        image = Image.fromarray(array.astype("uint8"))
        image.save(out, format="PNG")
        raw = image.tobytes()
        meta = {
            "scene": str(scene_path),
            "variant": args.variant,
            "base_position": [args.x, args.y, args.z],
            "base_quat_wxyz": list(base_q),
            "camera_local_translate": list(cam_local),
            "camera_local_quat_wxyz": list(cam_q),
            "camera_world_position": list(world_pos),
            "camera_world_quat_wxyz": list(world_q),
            "width": args.width,
            "height": args.height,
            "focal_length": args.focal,
            "horizontal_aperture": args.aperture,
            "hfov_deg": math.degrees(2.0 * math.atan(
                args.aperture / (2.0 * args.focal))),
            "image_sha256": hashlib.sha256(raw).hexdigest(),
            "rendered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                         time.gmtime()),
        }
        out.with_suffix(".json").write_text(
            json.dumps(meta, indent=1) + "\n")
        print(json.dumps(meta, indent=1))
        rgb.detach()
        render_product.destroy()
    finally:
        simulation_app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
