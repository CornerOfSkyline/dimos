#!/usr/bin/env python3
"""M3-04E Isaac Sim reference-motion service (local, no model).

Loads the VLNVerse kujiale USD, builds the height-clipped occupancy map,
and exposes a tiny newline-JSON Unix-socket service:
  get_pose / set_pose / capture / shutdown

It performs no model request and no autonomous motion.  The DimOS-side
closed-loop runner owns the ActionChunkCompiler and reference executor and
drives this surface pose by pose.

Run with the local Isaac Sim 5.1 Python environment.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import sys
import time

from isaaclab.app import AppLauncher


def _yaw(q: tuple[float, float, float, float]) -> float:
    w, x, y, z = q
    return math.atan2(2.0 * (w * z + x * y),
                      1.0 - 2.0 * (y * y + z * z))


def _send(conn: socket.socket, payload: dict) -> None:
    conn.sendall((json.dumps(payload, allow_nan=False) + "\n").encode())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scene", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--width", type=int, default=256)
    parser.add_argument("--height", type=int, default=256)
    parser.add_argument("--focal", type=float, default=18.0)
    parser.add_argument("--aperture", type=float, default=36.0)
    parser.add_argument("--camera-height", type=float, default=1.25)
    parser.add_argument("--camera-quat-wxyz", nargs=4, type=float,
                        default=[0.5, 0.5, -0.5, -0.5])
    parser.add_argument("--resolution", type=float, default=0.02)
    AppLauncher.add_app_launcher_args(parser)
    args = parser.parse_args()
    args.headless = True
    args.enable_cameras = True
    args.device = "cuda:0"
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    captures = out / "captures"
    captures.mkdir(parents=True, exist_ok=True)
    scene = Path(args.scene).resolve()
    if not scene.exists():
        raise SystemExit(f"scene missing: {scene}")
    if os.path.exists(args.socket):
        os.unlink(args.socket)

    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app
    conn: socket.socket | None = None
    server: socket.socket | None = None
    try:
        import numpy as np
        import omni.replicator.core as rep
        import omni.usd
        from PIL import Image
        from pxr import Gf, UsdGeom

        omni.usd.get_context().open_stage(str(scene))
        for _ in range(40):
            simulation_app.update()
        stage = omni.usd.get_context().get_stage()
        bbox_cache = UsdGeom.BBoxCache(
            0, [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
        bbox_range = bbox_cache.ComputeWorldBound(
            stage.GetPseudoRoot()).ComputeAlignedRange()

        sys.path.insert(0, "/home/zjf/workspace/dimos_ws-m3-04e/dimos")
        from dimos.simulation.isaac_go2.usd_collision import USDOccupancyMap

        map_started = time.time()
        occupancy = USDOccupancyMap.from_stage(
            stage,
            "/World/__M3_04E_NO_ROBOT__",
            floor_z=0.0,
            body_top=0.50,
            footprint=(-0.35, 0.35, -0.20, 0.20),
            output=out / "map",
            generation=1,
            resolution=args.resolution,
        )
        map_seconds = time.time() - map_started
        map_npz = out / "map" / "collision_map_1.npz"
        map_meta = out / "map" / "collision_map_1.json"

        base_path = "/World/M3_04E_Base"
        base = UsdGeom.Xform.Define(stage, base_path)
        base_xform = UsdGeom.Xformable(base)
        translate_op = base_xform.AddTranslateOp()
        orient_op = base_xform.AddOrientOp()
        translate_op.Set(Gf.Vec3d(0.0, 0.0, 0.0))
        orient_op.Set(Gf.Quatf(1.0, Gf.Vec3f(0.0, 0.0, 0.0)))
        camera_path = f"{base_path}/camera"
        camera = UsdGeom.Camera.Define(stage, camera_path)
        camera.CreateFocalLengthAttr(args.focal)
        camera.CreateHorizontalApertureAttr(args.aperture)
        camera.CreateVerticalApertureAttr(args.aperture * 0.75)
        camera.CreateClippingRangeAttr(Gf.Vec2f(0.05, 1000.0))
        cam_xform = UsdGeom.Xformable(camera)
        cam_xform.AddTranslateOp().Set(
            Gf.Vec3d(0.0, 0.0, args.camera_height))
        cam_xform.AddOrientOp().Set(Gf.Quatf(
            args.camera_quat_wxyz[0],
            Gf.Vec3f(*args.camera_quat_wxyz[1:])))
        simulation_app.update()
        render_product = rep.create.render_product(
            camera_path, (args.width, args.height))
        rgb = rep.AnnotatorRegistry.get_annotator("rgb")
        rgb.attach(render_product)
        for _ in range(20):
            simulation_app.update()

        state = {"x": 0.0, "y": 0.0, "yaw": 0.0}
        sequence = {"n": 0}

        def set_pose(x: float, y: float, yaw: float) -> None:
            state["x"], state["y"], state["yaw"] = float(x), float(y), float(yaw)
            translate_op.Set(Gf.Vec3d(state["x"], state["y"], 0.0))
            orient_op.Set(Gf.Quatf(
                math.cos(state["yaw"] / 2.0),
                Gf.Vec3f(0.0, 0.0, math.sin(state["yaw"] / 2.0))))
            for _ in range(4):
                simulation_app.update()

        def capture() -> dict:
            for _ in range(6):
                simulation_app.update()
            data = rgb.get_data()
            if data is None:
                raise RuntimeError("renderer returned no RGB")
            arr = data[..., :3].astype("uint8")
            sequence["n"] += 1
            path = captures / f"cap_{sequence['n']:04d}.png"
            Image.fromarray(arr).save(path, format="PNG")
            raw = path.read_bytes()
            sha = hashlib.sha256(raw).hexdigest()
            return {
                "capture_id": f"{sequence['n']:04d}-{sha[:16]}",
                "sha256": sha,
                "path": str(path),
                "width": args.width,
                "height": args.height,
                "pose": {"x": state["x"], "y": state["y"],
                         "yaw": state["yaw"]},
                "captured_at": time.time(),
            }

        ready = {
            "ok": True,
            "socket": str(args.socket),
            "map_npz": str(map_npz),
            "map_meta": str(map_meta),
            "map_seconds": map_seconds,
            "occupancy_shape_yx": list(occupancy.obstacle.shape),
            "bbox": {"min": list(bbox_range.GetMin()),
                     "max": list(bbox_range.GetMax())},
            "camera": {"width": args.width, "height": args.height,
                       "focal_mm": args.focal,
                       "horizontal_aperture_mm": args.aperture,
                       "hfov_deg": math.degrees(
                           2.0 * math.atan(args.aperture / (2.0 * args.focal))),
                       "height_m": args.camera_height,
                       "local_quat_wxyz": list(args.camera_quat_wxyz)},
            "pid": os.getpid(),
            "ready_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        (out / "ready.json").write_text(json.dumps(ready, indent=1) + "\n")
        print("M3_04E_ISAAC_READY " + str(out / "ready.json"), flush=True)

        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(args.socket)
        server.listen(1)
        conn, _ = server.accept()
        buffer = b""
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buffer += chunk
            cmd = None
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                if not line.strip():
                    continue
                try:
                    request = json.loads(line.decode())
                    cmd = request.get("cmd")
                    if cmd == "get_pose":
                        _send(conn, {"ok": True, "pose": dict(state)})
                    elif cmd == "set_pose":
                        pose = request["pose"]
                        set_pose(pose["x"], pose["y"], pose["yaw"])
                        _send(conn, {"ok": True, "pose": dict(state)})
                    elif cmd == "capture":
                        _send(conn, {"ok": True, "capture": capture()})
                    elif cmd == "shutdown":
                        _send(conn, {"ok": True, "shutdown": True})
                        break
                    else:
                        _send(conn, {"ok": False, "error": f"unknown cmd {cmd}"})
                except Exception as exc:
                    try:
                        _send(conn, {"ok": False,
                                     "error": f"{type(exc).__name__}: {exc}"})
                    except Exception:
                        pass
            if cmd == "shutdown":
                break
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass
        try:
            if server is not None:
                server.close()
        except Exception:
            pass
        try:
            if os.path.exists(args.socket):
                os.unlink(args.socket)
        except Exception:
            pass
        simulation_app.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())