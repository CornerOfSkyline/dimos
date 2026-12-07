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

"""Reference-only Isaac Go2 surface and local socket server.

The Go2 is a kinematic reference body in the real M3-03 room scene.  It does
not run the PPO, does not receive cmd_vel and cannot use the physical motion
authority.  Every accepted action sets a planar root pose, renders the front
camera, and returns the exact new capture.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import threading
import time
from typing import Any

import numpy as np

from dimos.simulation.isaac_go2 import protocol
from dimos.simulation.isaac_go2.usd_collision import USDOccupancyMap

#: Known room markers used only for diagnostic projection/evaluation.  They
#: are never included in the model prompt or request.
DIAG_TARGETS: dict[str, tuple[float, float, float]] = {
    "orange": (1.50, 0.45, 0.50),
    "red": (3.80, -0.90, 0.50),
    "blue": (3.80, 0.00, 1.10),
    "magenta": (3.80, -0.50, 1.30),
}


def _quat_xyzw_matrix(quat: list[float]) -> np.ndarray:
    x, y, z, w = (float(v) for v in quat)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])

FORWARD_CM = (25.0, 50.0, 75.0)
TURN_DEG = (15.0, 30.0, 45.0)


def _wrap(value: float) -> float:
    return (value + math.pi) % (2.0 * math.pi) - math.pi


class ReferenceIsaacWorld:
    """Kinematic Go2 reference body with an actual Isaac camera."""

    def __init__(self, env: Any, robot: Any, camera: Any, *,
                 robot_path: str, output: Path,
                 footprint: tuple[float, float, float, float] = (
                     -0.35, 0.35, -0.20, 0.20),
                 body_top: float = 0.50) -> None:
        self.env = env
        self.robot = robot
        self.camera = camera
        self.robot_path = robot_path
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.footprint = footprint
        self.body_top = float(body_top)
        self.initial_z = 0.4
        self._seq = 0
        self._lock = threading.RLock()
        self._last_capture: dict[str, Any] | None = None
        self._map: USDOccupancyMap | None = None
        self._mount_tf: dict[str, list[float]] | None = None
        self._sim_time = 0.0
        self.reset()

    # -- kinematics -----------------------------------------------------

    def _pose(self) -> tuple[float, float, float, float]:
        pos = self.robot.data.root_pos_w[0].detach().cpu().numpy()
        quat = self.robot.data.root_quat_w[0].detach().cpu().numpy()
        w, x, y, z = (float(quat[0]), float(quat[1]), float(quat[2]),
                      float(quat[3]))
        yaw = math.atan2(2.0 * (w * z + x * y),
                         1.0 - 2.0 * (y * y + z * z))
        return float(pos[0]), float(pos[1]), float(pos[2]), yaw

    def _set_pose(self, x: float, y: float, yaw: float,
                  z: float | None = None) -> None:
        import torch

        z = self.initial_z if z is None else float(z)
        quat = (math.cos(yaw / 2.0), 0.0, 0.0, math.sin(yaw / 2.0))
        pose = torch.tensor([[x, y, z, *quat]], dtype=torch.float32,
                            device=self.env.device)
        try:
            self.robot.write_root_pose_to_sim(pose)
            self.robot.write_root_velocity_to_sim(torch.zeros(
                (1, 6), dtype=torch.float32, device=self.env.device))
        except Exception:
            # Fallback for a kinematic XForm-style reference body.
            self.robot.set_world_pose(position=[x, y, z],
                                      orientation=list(quat))
        try:
            self.env.sim.forward()
            self.env.scene.update(self.env.physics_dt)
            self.env.sim.render()
            self.camera.update(self.camera.cfg.update_period,
                               force_recompute=True)
        except Exception:
            pass
        self._sim_time = float(self.env.sim.current_time)

    def _diagnostic_calibration(self, width: int, height: int, fx: float,
                                fy: float, cx: float, cy: float
                                ) -> dict[str, Any]:
        calibration = protocol.make_calibration(
            width, height, fx=fx, fy=fy, cx=cx, cy=cy)
        calibration["K"] = [fx, 0.0, cx, 0.0, fy, cy, 0.0, 0.0, 1.0]
        calibration["P"] = [fx, 0.0, cx, 0.0, 0.0, fy, cy, 0.0,
                            0.0, 0.0, 1.0, 0.0]
        calibration["source"] = "diagnostic_usd_focal_length"
        return calibration

    def _usd_camera_world(self) -> dict[str, Any]:
        import omni.usd
        from pxr import UsdGeom

        stage = omni.usd.get_context().get_stage()
        prim = stage.GetPrimAtPath(f"{self.robot_path}/base/front_camera")
        if prim is None or not prim.IsValid():
            raise RuntimeError("front camera prim missing")
        cache = UsdGeom.XformCache()
        transform = cache.GetLocalToWorldTransform(prim)
        translation = transform.ExtractTranslation()
        quat = transform.ExtractRotationQuat()
        return {
            "translation": [float(translation[0]), float(translation[1]),
                            float(translation[2])],
            "rotation_wxyz": [float(quat.GetReal()),
                              *[float(v) for v in quat.GetImaginary()]],
            "source": "UsdGeom.XformCache camera prim",
        }

    def _project_target(self, point: tuple[float, float, float],
                        fx: float, fy: float, cx: float, cy: float
                        ) -> dict[str, Any]:
        if self._mount_tf is None:
            raise RuntimeError("rigid mount not available")
        base = self._pose()
        mount_t = np.asarray(self._mount_tf["translation"], dtype=float)
        mount_r = _quat_xyzw_matrix(self._mount_tf["rotation"])
        delta = np.asarray(point, dtype=float) - np.asarray(base[:3],
                                                            dtype=float)
        c, s = math.cos(-base[3]), math.sin(-base[3])
        base_frame = np.array([c * delta[0] - s * delta[1],
                               s * delta[0] + c * delta[1], delta[2]])
        optical = mount_r.T @ (base_frame - mount_t)
        if optical[2] <= 1e-9:
            return {"u": None, "v": None, "depth_m": float(optical[2]),
                    "bearing_deg": None, "visible": False}
        u = fx * optical[0] / optical[2] + cx
        v = fy * optical[1] / optical[2] + cy
        width, height = int(self.camera.cfg.width), int(self.camera.cfg.height)
        return {
            "u": float(u), "v": float(v),
            "depth_m": float(optical[2]),
            "bearing_deg": math.degrees(math.atan2(optical[0], optical[2])),
            "elevation_deg": math.degrees(math.atan2(optical[1], optical[2])),
            "visible": bool(0.0 <= u < width and 0.0 <= v < height),
        }

    def diagnostic_capture(self, *, height_m: float, hfov_deg: float,
                           yaw_deg: float = 0.0) -> dict[str, Any]:
        """Render a diagnostic view without executing a robot action.

        The camera focal length and the robot base height are changed only
        in this reference instance.  The published rigid mount is kept; the
        raw sensor TF, the USD camera world transform, and the fiducial
        projection are all returned so the caller can check freshness
        instead of trusting the pinned mount alone.
        """
        with self._lock:
            if self._mount_tf is None:
                raise RuntimeError("rigid mount not available")
            import omni.usd
            from pxr import UsdGeom

            stage = omni.usd.get_context().get_stage()
            prim = stage.GetPrimAtPath(
                f"{self.robot_path}/base/front_camera")
            if prim is None or not prim.IsValid():
                raise RuntimeError("front camera prim missing")
            camera_prim = UsdGeom.Camera(prim)
            aperture = camera_prim.GetHorizontalApertureAttr().Get()
            aperture = 20.955 if aperture is None else float(aperture)
            width = float(self.camera.cfg.width)
            height = float(self.camera.cfg.height)
            fx = (width / 2.0) / math.tan(math.radians(hfov_deg) / 2.0)
            focal = fx / width * aperture
            camera_prim.GetFocalLengthAttr().Set(focal)
            mount_z = float(self._mount_tf["translation"][2])
            base_z = float(height_m) - mount_z
            self._set_pose(0.0, 0.0, math.radians(float(yaw_deg)),
                           z=base_z)
            self.env.sim.render()
            self.camera.update(self.camera.cfg.update_period,
                               force_recompute=True)
            fx = focal / aperture * width
            fy = fx
            cx = width / 2.0
            cy = height / 2.0
            calibration = self._diagnostic_calibration(
                int(width), int(height), fx, fy, cx, cy)
            projections = {
                name: self._project_target(point, fx, fy, cx, cy)
                for name, point in DIAG_TARGETS.items()
            }
            capture = self.capture(calibration=calibration)
            diagnostics = {
                "requested": {
                    "height_m": float(height_m),
                    "hfov_deg": float(hfov_deg),
                    "yaw_deg": float(yaw_deg),
                },
                "base_z_m": base_z,
                "mount_z_m": mount_z,
                "focal_length_mm": focal,
                "horizontal_aperture_mm": aperture,
                "intrinsics": {"fx": fx, "fy": fy, "cx": cx, "cy": cy,
                               "width": int(width), "height": int(height)},
                "sensor_tf": self._sensor_relative_tf(),
                "rigid_tf": self._camera_tf()[0],
                "usd_camera_world": self._usd_camera_world(),
                "projections": projections,
                "render_seq": capture["render_seq"],
                "render_wall_time_s": capture["render_wall_time_s"],
                "sim_time_s": capture["sim_time_s"],
                "sim_time_frozen": True,
            }
            return {"capture": capture, "diagnostics": diagnostics}

    def reset(self) -> dict[str, Any]:
        with self._lock:
            self.env.reset()
            self._seq = 0
            self._map = None
            self.initial_z = float(
                self.robot.data.root_pos_w[0, 2].detach().cpu())
            try:
                self.robot.set_simulate_physics(False)
            except Exception:
                pass
            self._set_pose(0.0, 0.0, 0.0)
            self._mount_tf = None
            try:
                raw_mount = self._sensor_relative_tf()
                self._mount_tf = {
                    "translation": list(raw_mount["translation"]),
                    "rotation": list(raw_mount["rotation"]),
                }
            except Exception:
                self._mount_tf = None
            try:
                stage = __import__("omni.usd", fromlist=["get_context"]
                                   ).get_context().get_stage()
                self._map = USDOccupancyMap.from_stage(
                    stage, self.robot_path, floor_z=0.0,
                    body_top=self.body_top, footprint=self.footprint,
                    output=self.output, generation=1)
            except Exception as exc:
                (self.output / "collision_map_error.txt").write_text(
                    f"{type(exc).__name__}: {exc}\n")
                self._map = None
            return self.capture()

    def _camera_calibration(self) -> dict[str, Any]:
        matrices = self.camera.data.intrinsic_matrices
        matrix = matrices[0].detach().cpu().numpy()
        fx, fy = float(matrix[0, 0]), float(matrix[1, 1])
        cx, cy = float(matrix[0, 2]), float(matrix[1, 2])
        width = int(self.camera.data.output["rgb"].shape[2])
        height = int(self.camera.data.output["rgb"].shape[1])
        calibration = protocol.make_calibration(
            width, height, fx=fx, fy=fy, cx=cx, cy=cy)
        calibration["K"] = [float(value) for value in matrix.reshape(-1)]
        calibration["P"] = [fx, 0.0, cx, 0.0, 0.0, fy, cy, 0.0,
                            0.0, 0.0, 1.0, 0.0]
        return calibration

    def _sensor_relative_tf(self) -> dict[str, Any]:
        cam_pos = self.camera.data.pos_w[0].detach().cpu().numpy()
        cam_quat = self.camera.data.quat_w_ros[0].detach().cpu().numpy()
        base_pos = self.robot.data.root_pos_w[0].detach().cpu().numpy()
        base_quat = self.robot.data.root_quat_w[0].detach().cpu().numpy()
        # Relative base -> camera, using the same convention as NativeBackend.
        def qmul(a, b):
            aw, ax, ay, az = a
            bw, bx, by, bz = b
            return (aw * bw - ax * bx - ay * by - az * bz,
                    aw * bx + ax * bw + ay * bz - az * by,
                    aw * by - ax * bz + ay * bw + az * bx,
                    aw * bz + ax * by - ay * bx + az * bw)
        def qinv(q):
            w, x, y, z = q
            return (w, -x, -y, -z)
        def qrot(q, v):
            w, x, y, z = q
            vx, vy, vz = v
            cv = (y * vz - z * vy, z * vx - x * vz, x * vy - y * vx)
            ccv = (y * cv[2] - z * cv[1], z * cv[0] - x * cv[2],
                   x * cv[1] - y * cv[0])
            return (vx + 2.0 * (w * cv[0] + ccv[0]),
                    vy + 2.0 * (w * cv[1] + ccv[1]),
                    vz + 2.0 * (w * cv[2] + ccv[2]))
        inv_base = qinv(tuple(float(v) for v in base_quat))
        offset = qrot(inv_base, tuple(float(v) for v in cam_pos - base_pos))
        rel = qmul(inv_base, tuple(float(v) for v in cam_quat))
        return {
            "frame_id": "base_link", "child_frame_id": "front_camera_optical",
            "translation": [float(v) for v in offset],
            "rotation": [float(rel[1]), float(rel[2]), float(rel[3]),
                         float(rel[0])],
            "ts": self._sim_time,
        }

    def _camera_tf(self) -> list[dict[str, Any]]:
        # The camera is rigidly mounted to Robot/base.  IsaacLab's camera
        # pose buffer is only updated when update_latest_camera_pose=True;
        # the reference server now sets it, but the published extrinsic is
        # also pinned to the mount measured at the reset pose so a stale
        # sensor buffer can never rotate/translate the reported TF.
        if self._mount_tf is None:
            return [self._sensor_relative_tf()]
        return [{
            "frame_id": "base_link", "child_frame_id": "front_camera_optical",
            "translation": list(self._mount_tf["translation"]),
            "rotation": list(self._mount_tf["rotation"]),
            "ts": self._sim_time,
        }]

    def capture(self, calibration: dict[str, Any] | None = None
                ) -> dict[str, Any]:
        with self._lock:
            # Pull the camera data after rendering the current pose.  The
            # sensor update in _set_pose happens before its render, so without
            # this second render+update the RGB frame is one action stale.
            try:
                self.env.sim.render()
                self.camera.update(self.camera.cfg.update_period,
                               force_recompute=True)
            except Exception:
                pass
            output = getattr(getattr(self.camera, "data", None), "output", None)
            rgb = output.get("rgb") if isinstance(output, dict) else None
            if rgb is None:
                raise RuntimeError("camera did not expose RGB output")
            array = rgb[0, ..., :3].detach().cpu().numpy().astype(np.uint8)
            raw = np.ascontiguousarray(array).tobytes()
            width = int(array.shape[1])
            height = int(array.shape[0])
            now_wall = time.time()
            sha = hashlib.sha256(raw).hexdigest()
            self._seq += 1
            capture = {
                "seq": self._seq,
                "capture_id": f"flash-{self._seq}-{now_wall:.6f}-{sha[:16]}",
                "wall_time_s": now_wall,
                "sim_time_s": self._sim_time,
                "width": width,
                "height": height,
                "channels": 3,
                "image_sha256": sha,
                "image_b64": base64.b64encode(raw).decode("ascii"),
                "pose": self._pose_dict(),
                "tf": self._camera_tf(),
                "tf_source": "rigid_mount_reset",
                "sensor_tf": self._sensor_relative_tf(),
                "render_seq": self._seq,
                "render_wall_time_s": now_wall,
                "sim_time_frozen": True,
                "calibration": (calibration if calibration is not None
                                else self._camera_calibration()),
                "collision_map_ready": self._map is not None,
            }
            self._last_capture = capture
            path = self.output / f"capture_{self._seq:04d}.rgb"
            path.write_bytes(raw)
            try:
                from PIL import Image
                Image.fromarray(array).save(
                    path.with_suffix(".jpg"), format="JPEG", quality=92)
                capture["frame"] = str(path.with_suffix(".jpg"))
            except Exception:
                capture["frame"] = str(path)
            (self.output / "captures.jsonl").open("a").write(
                json.dumps({k: v for k, v in capture.items()
                            if k not in ("image_b64", "calibration")}) + "\n")
            return capture

    def _pose_dict(self) -> dict[str, Any]:
        x, y, z, yaw = self._pose()
        return {
            "frame_id": "odom", "child_frame_id": "base_link",
            "position": [x, y, z],
            "orientation": [0.0, 0.0, math.sin(yaw / 2.0),
                            math.cos(yaw / 2.0)],
            "sim_time_s": self._sim_time,
        }

    def action(self, action_id: int, magnitude: float,
               unit: str) -> dict[str, Any]:
        with self._lock:
            start = self._pose()
            if action_id == 0:
                return {"status": "stop", "collision": False,
                        "action_id": 0, "requested": None,
                        "actual": self._pose_dict(),
                        "capture": self.capture()}
            if action_id == 1:
                if unit != "cm" or magnitude not in FORWARD_CM:
                    raise ValueError(f"unsupported forward {magnitude} {unit}")
                target = (start[0] + magnitude / 100.0 * math.cos(start[3]),
                          start[1] + magnitude / 100.0 * math.sin(start[3]),
                          start[3])
            elif action_id in (2, 3):
                if unit != "deg" or magnitude not in TURN_DEG:
                    raise ValueError(f"unsupported turn {magnitude} {unit}")
                signed = magnitude if action_id == 2 else -magnitude
                target = (start[0], start[1],
                          _wrap(start[3] + math.radians(signed)))
            else:
                raise ValueError(f"unknown action {action_id}")
            reason = None
            if self._map is None:
                reason = "no_valid_collision_map"
            else:
                reason = self._map.swept_reason(
                    (start[0], start[1]), (target[0], target[1]),
                    start[3], target[2])
            if reason is None:
                self._set_pose(*target)
                status = "applied"
            else:
                status = "blocked"
            return {
                "status": status, "collision": reason is not None,
                "collision_reason": reason, "action_id": action_id,
                "requested": {"x": target[0], "y": target[1],
                              "yaw": target[2]},
                "actual": self._pose_dict(), "capture": self.capture(),
                "physical_success": False,
            }

    # -- socket server --------------------------------------------------

    def serve(self, endpoint: str, stop_event: threading.Event) -> None:
        path = endpoint[len("unix://"):] if endpoint.startswith("unix://") \
            else endpoint
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(path)
        server.listen(1)
        server.settimeout(0.5)
        (self.output / "reference_server.json").write_text(json.dumps({
            "endpoint": endpoint, "mode": "FLASH_REFERENCE",
            "physical_success": False, "robot_path": self.robot_path,
            "footprint": list(self.footprint), "body_top": self.body_top,
            "initial_pose": self._pose_dict(),
            "collision_map_ready": self._map is not None,
        }, indent=2))
        try:
            conn = None
            while not stop_event.is_set():
                try:
                    conn, _ = server.accept()
                    break
                except TimeoutError:
                    continue
            if conn is None:
                return
            with conn:
                buffer = b""
                while not stop_event.is_set():
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    buffer += chunk
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        if not line.strip():
                            continue
                        request = json.loads(line)
                        kind = request.get("cmd")
                        if kind == "reset":
                            response = {"ok": True, "capture": self.reset()}
                        elif kind == "action":
                            response = {"ok": True, **self.action(
                                int(request["action_id"]),
                                float(request["magnitude"]),
                                str(request["unit"]))}
                        elif kind == "diag_capture":
                            try:
                                response = {"ok": True,
                                            **self.diagnostic_capture(
                                                height_m=float(
                                                    request["height_m"]),
                                                hfov_deg=float(
                                                    request["hfov_deg"]),
                                                yaw_deg=float(
                                                    request.get("yaw_deg",
                                                                0.0)))}
                            except Exception as exc:
                                response = {
                                    "ok": False,
                                    "error": f"{type(exc).__name__}: {exc}"}
                        elif kind == "close":
                            response = {"ok": True}
                            conn.sendall(
                                (json.dumps(response) + "\n").encode())
                            return
                        else:
                            response = {"ok": False,
                                        "error": f"unknown cmd {kind}"}
                        conn.sendall((json.dumps(response) + "\n").encode())
        finally:
            server.close()
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
