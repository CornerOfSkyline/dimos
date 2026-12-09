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

"""Reference Isaac world as an ordinary DimOS simulation module.

The module owns the simulation lifecycle, not a VLN task.  On ``start`` it
connects to the M3-04E Isaac reference Unix socket (or a CPU fixture), then
continuously publishes the current RGB frame, ``odom`` pose, ``camera_info``
and the odom->base_link transform.  No episode is created and the robot pose
is never reset by a navigation task.

Actions are compiled to ideal SE(2) targets and swept against the reference
collision map before the pose is applied.  This is **FLASH_REFERENCE** only:
``physical_success`` is always false, and no ``cmd_vel``/Native Backend path
exists here.

Unsupported by this backend and deliberately not published: LiDAR, depth,
contacts, costmaps, and a physical controller/measured rest.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import socket
import threading
import time
from typing import Any, Protocol

import numpy as np

from dimos.core.core import rpc
from dimos.core.module import Module, ModuleConfig
from dimos.core.stream import Out
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Transform import Transform
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.sensor_msgs.CameraInfo import CameraInfo
from dimos.msgs.sensor_msgs.Image import Image
from dimos.msgs.tf2_msgs.TFMessage import TFMessage
from dimos.navigation.experimental.native_vln.motion import (
    ActionChunkError,
    GridCollisionMap,
    Pose2D,
    compile_action,
)
from dimos.navigation.experimental.native_vln.recovery import (
    LocalRecoveryPlanner,
)
from dimos.spec.utils import Spec
from dimos.utils.logging_config import setup_logger

logger = setup_logger()


class ReferenceWorldSpec(Spec, Protocol):
    """RPC surface consumed by the native VLN skill."""

    def get_pose(self) -> dict[str, Any]: ...
    def capture_now(self) -> dict[str, Any]: ...
    def execute_action(self, action_id: int, magnitude: float, unit: str,
                       run_id: str = "", turn_id: int = 0,
                       action_index: int = 0) -> dict[str, Any]: ...
    def get_recovery_options(self, run_id: str = "") -> dict[str, Any]: ...
    def execute_recovery_option(self, option_id: str,
                                run_id: str = "") -> dict[str, Any]: ...
    def stop_reference(self) -> dict[str, Any]: ...
    def get_world_status(self) -> dict[str, Any]: ...


class ReferenceWorldConfig(ModuleConfig):
    socket_path: str = ""
    offline_fixture: str = ""
    """Optional CPU fixture: {"initial_pose": {...}, "captures": [png...]}."""
    map_npz: str = ""
    initial_pose_json: str = ""
    """Environment start pose, applied once at startup, never by a task."""
    capture_hz: float = 2.0
    capture_timeout_s: float = 30.0
    image_width: int = 256
    image_height: int = 256
    focal_mm: float = 18.0
    aperture_mm: float = 36.0
    camera_height_m: float = 1.25
    collision_margin_m: float = 0.01


class ReferenceWorld(Module):
    """Continuous reference RGB/pose source plus map-checked reference motion."""

    config: ReferenceWorldConfig
    color_image: Out[Image]
    odom: Out[PoseStamped]
    camera_info: Out[CameraInfo]
    tf: Out[TFMessage]

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._lock = threading.RLock()
        self._sock: socket.socket | None = None
        self._buffer = b""
        self._fixture: dict[str, Any] | None = None
        self._fixture_index = 0
        self._pose = Pose2D(0.0, 0.0, 0.0)
        self._capture_index = 0
        self._last_capture: dict[str, Any] | None = None
        self._stopped = False
        self._stop_event = threading.Event()
        self._capture_thread: threading.Thread | None = None
        self._collision_map: GridCollisionMap | None = None
        self._map_identity: dict[str, Any] = {}
        self._recovery_planner = LocalRecoveryPlanner(max_actions=2)

    # -- lifecycle -----------------------------------------------------------

    @rpc
    def start(self) -> None:
        super().start()
        self._load_map()
        if self.config.offline_fixture:
            self._fixture = json.loads(
                Path(self.config.offline_fixture).read_text())
            pose = self._fixture.get("initial_pose") or {}
            self._pose = Pose2D(
                float(pose.get("x", 0.0)),
                float(pose.get("y", 0.0)),
                float(pose.get("yaw_rad", pose.get("yaw", 0.0))))
        else:
            if not self.config.socket_path:
                raise RuntimeError(
                    "ReferenceWorld requires socket_path or offline_fixture")
            self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._sock.settimeout(float(self.config.capture_timeout_s))
            self._sock.connect(self.config.socket_path)

        initial = self._initial_pose()
        if initial is not None:
            self._apply_pose(initial)

        self._stopped = False
        self._stop_event.clear()
        self._publish_state(self._capture_once())
        self._capture_thread = threading.Thread(
            target=self._capture_loop, name="reference-world-capture",
            daemon=True)
        self._capture_thread.start()

    @rpc
    def stop(self) -> None:
        self._stop_event.set()
        if self._capture_thread is not None:
            self._capture_thread.join(timeout=3.0)
            self._capture_thread = None
        with self._lock:
            self._stopped = True
            self._sock = None
        super().stop()

    def _initial_pose(self) -> Pose2D | None:
        raw = self.config.initial_pose_json.strip()
        if not raw:
            return None
        payload = json.loads(raw)
        return Pose2D(
            float(payload["x"]), float(payload["y"]),
            float(payload.get("yaw_rad", payload.get("yaw", 0.0))))

    def _load_map(self) -> None:
        if not self.config.map_npz:
            return
        path = Path(self.config.map_npz)
        if not path.exists():
            raise RuntimeError(f"reference collision map missing: {path}")
        with np.load(path) as data:
            shape = [int(value) for value in data["obstacle"].shape]
            self._collision_map = GridCollisionMap(
                data["obstacle"], data["support"],
                tuple(float(value) for value in data["origin"]),
                float(data["resolution"]),
                tuple(float(value) for value in data["footprint"]),
                margin_m=self.config.collision_margin_m)
            origin = [float(value) for value in data["origin"]]
            resolution = float(data["resolution"])
            footprint = [float(value) for value in data["footprint"]]
        self._map_identity = {
            "map_npz": str(path),
            "map_npz_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "origin_xy": origin,
            "resolution_m": resolution,
            "footprint": footprint,
            "shape_yx": shape,
        }

    # -- service transport ---------------------------------------------------

    def _rpc(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._sock is None:
                raise RuntimeError("reference service is not connected")
            self._sock.sendall((json.dumps(payload) + "\n").encode())
            while b"\n" not in self._buffer:
                chunk = self._sock.recv(65536)
                if not chunk:
                    raise RuntimeError("reference service closed")
                self._buffer += chunk
            line, self._buffer = self._buffer.split(b"\n", 1)
            response = json.loads(line)
            if not response.get("ok"):
                raise RuntimeError(
                    f"reference service error: {response.get('error')}")
            return response

    def _apply_pose(self, pose: Pose2D) -> None:
        with self._lock:
            self._pose = pose
            if self._fixture is None:
                self._rpc({"cmd": "set_pose",
                           "pose": {"x": pose.x, "y": pose.y,
                                    "yaw": pose.yaw}})

    # -- capture / publication ----------------------------------------------

    def _capture_once(self) -> dict[str, Any]:
        with self._lock:
            if self._stopped:
                raise RuntimeError("reference world is stopped")
            if self._fixture is not None:
                images = list(self._fixture.get("captures") or [])
                if not images:
                    raise RuntimeError("reference fixture has no captures")
                path = Path(images[min(self._fixture_index,
                                       len(images) - 1)])
                self._fixture_index += 1
                capture = {
                    "capture_id": f"fixture-cap-{self._fixture_index}",
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "path": str(path),
                    "pose": self._pose.as_dict(degrees=False),
                    "width": int(self.config.image_width),
                    "height": int(self.config.image_height),
                    "captured_at": time.time(),
                }
            else:
                capture = dict(self._rpc({"cmd": "capture"})["capture"])
                pose = capture.get("pose") or {}
                if "x" in pose:
                    self._pose = Pose2D(
                        float(pose["x"]), float(pose["y"]),
                        float(pose.get("yaw", pose.get("yaw_rad", 0.0))))
            self._capture_index += 1
            capture.setdefault("capture_id",
                               f"reference-{self._capture_index:04d}")
            capture.setdefault("captured_at", time.time())
            self._last_capture = capture
            return capture

    def _publish_image(self, capture: dict[str, Any]) -> None:
        path = capture.get("path")
        if not path:
            return
        try:
            image = Image.from_file(path)
        except Exception:
            logger.exception("failed to load reference capture", path=path)
            return
        image.ts = float(capture.get("captured_at", time.time()))
        image.frame_id = "camera_optical"
        self.color_image.publish(image)

    def _publish_pose(self) -> None:
        now = time.time()
        pose = self._pose
        quat = Quaternion.from_euler(Vector3(0.0, 0.0, pose.yaw))
        stamped = PoseStamped(
            position=Vector3(pose.x, pose.y, 0.0),
            orientation=quat,
            frame_id="odom",
            ts=now)
        self.odom.publish(stamped)
        base = Transform(
            translation=Vector3(pose.x, pose.y, 0.0),
            rotation=quat,
            frame_id="odom",
            child_frame_id="base_link",
            ts=now)
        camera = Transform(
            translation=Vector3(0.0, 0.0, self.config.camera_height_m),
            rotation=Quaternion(-0.5, 0.5, -0.5, 0.5),
            frame_id="base_link",
            child_frame_id="camera_optical",
            ts=now)
        self.tf.publish(TFMessage(base, camera))

    def _publish_camera_info(self) -> None:
        width = int(self.config.image_width)
        height = int(self.config.image_height)
        focal_px = (self.config.focal_mm / self.config.aperture_mm) * width
        cx, cy = width / 2.0, height / 2.0
        self.camera_info.publish(CameraInfo(
            height=height, width=width, frame_id="camera_optical",
            K=[focal_px, 0.0, cx, 0.0, focal_px, cy, 0.0, 0.0, 1.0],
            P=[focal_px, 0.0, cx, 0.0, 0.0, focal_px, cy, 0.0,
               0.0, 0.0, 1.0, 0.0]))

    def _publish_state(self, capture: dict[str, Any]) -> None:
        self._publish_image(capture)
        self._publish_pose()
        self._publish_camera_info()

    def _capture_loop(self) -> None:
        period = 1.0 / max(0.1, float(self.config.capture_hz))
        while not self._stop_event.wait(period):
            try:
                capture = self._capture_once()
                self._publish_state(capture)
            except Exception:
                logger.exception("reference continuous capture failed")
                self._stop_event.wait(1.0)

    # -- RPC surface ---------------------------------------------------------

    @rpc
    def get_pose(self) -> dict[str, Any]:
        with self._lock:
            return {
                "x": self._pose.x,
                "y": self._pose.y,
                "yaw": self._pose.yaw,
                "yaw_rad": self._pose.yaw,
                "frame_id": "odom",
            }

    @rpc
    def capture_now(self) -> dict[str, Any]:
        capture = self._capture_once()
        self._publish_state(capture)
        return capture

    @rpc
    def get_recovery_options(self, run_id: str = "") -> dict[str, Any]:
        """Deterministic body-frame options on the static reference map.

        The planner never sees the instruction, goal, expert path or past
        actions. It only enumerates bounded primitive sequences and sweeps
        the same footprint used by ``execute_action``.
        """
        with self._lock:
            if self._collision_map is None:
                return {
                    "supported": False,
                    "reason": "reference_collision_map_unavailable",
                    "options": [],
                    "run_id": run_id,
                    "physical_success": False,
                }
            capture = self._last_capture or self._capture_once()
            observation_id = str(capture.get("capture_id") or "")
            map_revision = str(
                self._map_identity.get("map_npz_sha256") or "")
            plan = self._recovery_planner.plan(
                self._collision_map, self._pose,
                observation_id=observation_id,
                map_revision=map_revision)
            return {
                "supported": True,
                **plan.as_dict(),
                "run_id": run_id,
                "pose": self._pose.as_dict(degrees=False),
                "instruction_used": False,
                "goal_used": False,
                "physical_success": False,
            }

    @rpc
    def execute_recovery_option(self, option_id: str,
                                run_id: str = "") -> dict[str, Any]:
        """Execute exactly one currently-valid recovery option.

        The option is regenerated at the current pose and re-swept before any
        motion. An unknown/stale id is rejected; no arbitrary action list,
        coordinate, speed or heading is accepted.
        """
        with self._lock:
            options = self.get_recovery_options(run_id=run_id)
            if not options.get("supported"):
                return {**options, "status": "UNSUPPORTED"}
            chosen = next(
                (option for option in options.get("options") or []
                 if option.get("option_id") == option_id), None)
            if chosen is None:
                return {
                    "supported": True,
                    "status": "STALE_OR_UNKNOWN_OPTION",
                    "option_id": option_id,
                    "options": options.get("options") or [],
                    "run_id": run_id,
                    "execution_kind": "AGENT_LOCAL_RECOVERY",
                    "physical_success": False,
                }
            executed: list[dict[str, Any]] = []
            blocked: dict[str, Any] | None = None
            for index, action in enumerate(chosen.get("actions") or []):
                result = self.execute_action(
                    int(action["action_id"]), float(action["magnitude"]),
                    str(action["unit"]), run_id=run_id, turn_id=0,
                    action_index=index)
                executed.append(result)
                if result.get("status") != "COMPLETED":
                    blocked = result
                    break
            final_capture = self._last_capture or {}
            if blocked is None:
                status = "COMPLETED"
            elif all(item.get("status") == "BLOCKED" for item in executed):
                status = "BLOCKED"
            else:
                status = "PARTIAL"
            return {
                "supported": True,
                "status": status,
                "option_id": option_id,
                "run_id": run_id,
                "option": chosen,
                "executed_actions": executed,
                "blocked_action": blocked,
                "initial_pose": chosen.get("start_pose"),
                "final_pose": self._pose.as_dict(degrees=False),
                "execution_kind": "AGENT_LOCAL_RECOVERY",
                "observation_id": final_capture.get("capture_id"),
                "capture_id": final_capture.get("capture_id"),
                "capture": final_capture,
                "collision_reason": (blocked or {}).get("collision_reason"),
                "map_assist": "REFERENCE_MAP_ASSISTED",
                "not_online_perception": True,
                "physical_success": False,
                "mode": "FLASH_REFERENCE",
            }

    @rpc
    def execute_action(self, action_id: int, magnitude: float, unit: str,
                       run_id: str = "", turn_id: int = 0,
                       action_index: int = 0) -> dict[str, Any]:
        with self._lock:
            if self._stopped:
                return self._result(
                    "STOPPED", None, None, "reference_world_stopped",
                    None, run_id, turn_id, action_index)
            start = self._pose
            try:
                compiled = compile_action(action_id, magnitude, unit, start)
            except ActionChunkError as exc:
                return self._result(
                    "EXECUTION_ERROR", None, None, str(exc), None,
                    run_id, turn_id, action_index)
            if compiled.stop:
                capture = self._capture_once()
                self._publish_state(capture)
                return self._result(
                    "STOPPED", start, start, None, capture, run_id,
                    turn_id, action_index,
                    stop_ack={"status": "reference_stop_recorded",
                              "measured_rest": False,
                              "measured_rest_status": "NOT_APPLICABLE"})
            reason = None
            if self._collision_map is not None:
                reason = self._collision_map.swept_reason(
                    (start.x, start.y), (compiled.end_pose.x,
                                         compiled.end_pose.y),
                    start.yaw, compiled.end_pose.yaw)
            if reason is not None:
                capture = self._capture_once()
                self._publish_state(capture)
                return self._result(
                    "BLOCKED", start, start, reason, capture, run_id,
                    turn_id, action_index)
            self._apply_pose(compiled.end_pose)
            capture = self._capture_once()
            self._publish_state(capture)
            return self._result(
                "COMPLETED", start, compiled.end_pose, None, capture,
                run_id, turn_id, action_index)

    def _result(self, status: str, start: Pose2D | None,
                end: Pose2D | None, reason: str | None,
                capture: dict[str, Any] | None, run_id: str,
                turn_id: int, action_index: int,
                stop_ack: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "status": status,
            "run_id": run_id,
            "turn_id": turn_id,
            "action_index": action_index,
            "initial_pose": start.as_dict() if start else None,
            "final_pose": end.as_dict() if end else None,
            "collision_reason": reason,
            "capture": capture,
            "capture_id": (capture or {}).get("capture_id"),
            "stop_ack": stop_ack,
            "measured_rest": False,
            "physical_success": False,
            "mode": "FLASH_REFERENCE",
            "completion_source": "reference_pose",
            "unsupported": ["lidar", "depth", "contacts", "costmap",
                            "physical_rest"],
        }

    @rpc
    def stop_reference(self) -> dict[str, Any]:
        return {
            "stop_requested": True,
            "stop_ack": {"status": "reference_stop_recorded"},
            "measured_rest": False,
            "measured_rest_status": "NOT_APPLICABLE",
            "physical_success": False,
            "mode": "FLASH_REFERENCE",
        }

    @rpc
    def get_world_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "pose": self._pose.as_dict(degrees=False),
                "capture_index": self._capture_index,
                "last_capture_id": (self._last_capture or {}).get(
                    "capture_id"),
                "capture_hz": self.config.capture_hz,
                "physical_success": False,
                "mode": "FLASH_REFERENCE",
                "map": dict(self._map_identity),
                "sensors": {
                    "color_image": True,
                    "odom": True,
                    "camera_info": True,
                    "lidar": False,
                    "depth": False,
                    "contacts": False,
                    "costmap": False,
                },
            }


reference_world = ReferenceWorld.blueprint()
