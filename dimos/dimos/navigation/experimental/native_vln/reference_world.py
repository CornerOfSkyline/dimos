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
import math
from pathlib import Path
import socket
import threading
import time
from typing import Any, Protocol, cast
import uuid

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
    wrap_rad,
)
from dimos.navigation.experimental.native_vln.recovery import (
    LocalRecoveryPlan,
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
    def get_recovery_options(self, run_id: str) -> dict[str, Any]: ...
    def execute_recovery_option(self, plan_id: str, option_id: str,
                                run_id: str) -> dict[str, Any]: ...
    def revoke_recovery(self, run_id: str | None = None) -> dict[str, Any]: ...
    def stop_reference(
        self, cleanup: bool = False, run_id: str | None = None
    ) -> dict[str, Any]: ...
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
    recovery_pose_tolerance_m: float = 0.005
    recovery_yaw_tolerance_deg: float = 0.5
    """Pose match tolerance for a recovery plan (1/4 map cell, 0.5 deg)."""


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
        self._recovery_plans: dict[str, tuple[LocalRecoveryPlan, float]] = {}
        self._recovery_plan_by_run: dict[str, str] = {}
        self._recovery_consumed_runs: dict[str, float] = {}
        # Explicit-stop revocation is tracked under its own lock so a stop
        # request can mark a run revoked without waiting for an in-flight
        # motion sequence to release self._lock. The action loop checks this
        # marker between primitives.
        self._recovery_revoke_lock = threading.Lock()
        self._recovery_known_runs: set[str] = set()
        self._recovery_revoked_runs: set[str] = set()
        self._world_id = uuid.uuid4().hex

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
            origin = [float(value) for value in data["origin"]]
            footprint = [float(value) for value in data["footprint"]]
            origin_tuple = (origin[0], origin[1])
            footprint_tuple = (
                footprint[0], footprint[1], footprint[2], footprint[3],
            )
            self._collision_map = GridCollisionMap(
                data["obstacle"], data["support"],
                origin_tuple,
                float(data["resolution"]),
                footprint_tuple,
                margin_m=self.config.collision_margin_m)
            resolution = float(data["resolution"])
        self._map_identity = {
            "map_npz": str(path),
            "map_npz_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "origin_xy": origin,
            "resolution_m": resolution,
            "footprint": footprint,
            "shape_yx": shape,
        }

    # -- service transport ---------------------------------------------------

    def _reference_rpc(self, payload: dict[str, Any]) -> dict[str, Any]:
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
            response = cast("dict[str, Any]", json.loads(line))
            if not response.get("ok"):
                raise RuntimeError(
                    f"reference service error: {response.get('error')}")
            return response

    def _apply_pose(self, pose: Pose2D) -> Pose2D:
        """Apply and return the pose the service actually reports.

        The requested target is not trusted as the achieved pose: the
        service's response is used when present, otherwise a get_pose
        read-back is required.
        """
        with self._lock:
            if self._fixture is not None:
                self._pose = pose
                return pose
            response = self._reference_rpc({"cmd": "set_pose",
                                  "pose": {"x": pose.x, "y": pose.y,
                                           "yaw": pose.yaw}})
            actual = response.get("pose")
            if not isinstance(actual, dict):
                actual = self._reference_rpc({"cmd": "get_pose"}).get("pose")
            if not isinstance(actual, dict):
                raise RuntimeError("reference service did not return pose")
            yaw_value = actual.get("yaw", actual.get("yaw_rad", 0.0))
            self._pose = Pose2D(
                float(actual["x"]), float(actual["y"]),
                float(yaw_value if yaw_value is not None else 0.0))
            return self._pose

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
                raw_capture = self._reference_rpc({"cmd": "capture"})["capture"]
                capture = dict(cast("dict[str, Any]", raw_capture))
                raw_pose = capture.get("pose")
                pose: dict[str, Any] = (
                    cast("dict[str, Any]", raw_pose)
                    if isinstance(raw_pose, dict) else {}
                )
                if "x" in pose:
                    yaw_value = pose.get("yaw", pose.get("yaw_rad", 0.0))
                    self._pose = Pose2D(
                        float(pose["x"]), float(pose["y"]),
                        float(yaw_value if yaw_value is not None else 0.0))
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

    def _capture_for_action(
        self, run_id: str, turn_id: int, action_index: int
    ) -> dict[str, Any]:
        """Capture, stamp action identity, then publish the post-action state."""
        capture = self._capture_once()
        capture["run_id"] = run_id
        capture["turn_id"] = int(turn_id)
        capture["action_index"] = int(action_index)
        self._publish_state(capture)
        return capture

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

    def _current_observation_id_locked(self) -> str:
        """Capture identity of the latest world observation (caller holds lock)."""
        capture = self._last_capture
        if not isinstance(capture, dict):
            return ""
        return str(capture.get("capture_id") or "").strip()

    def _is_recovery_revoked(self, run_id: str) -> bool:
        if not run_id:
            return False
        with self._recovery_revoke_lock:
            return run_id in self._recovery_revoked_runs

    def _mark_recovery_revoked(self, run_id: str) -> None:
        if not run_id:
            return
        with self._recovery_revoke_lock:
            self._recovery_known_runs.add(run_id)
            self._recovery_revoked_runs.add(run_id)

    def _drop_recovery_plan_for_run_locked(self, run_id: str) -> None:
        plan_id = self._recovery_plan_by_run.get(run_id)
        if plan_id:
            self._drop_recovery_plan(plan_id)

    @rpc
    def revoke_recovery(self, run_id: str | None = None) -> dict[str, Any]:
        """Explicitly revoke recovery authorization for one or all known runs.

        Idempotent; marks the run(s) before returning and never grants a new
        plan. Backend stop calls used for normal BLOCKED-run cleanup pass
        cleanup=True to stop_reference instead of calling this method.
        """
        with self._recovery_revoke_lock:
            if run_id:
                run_ids = {run_id}
                self._recovery_known_runs.add(run_id)
            else:
                run_ids = set(self._recovery_known_runs)
            self._recovery_revoked_runs.update(run_ids)
        return {
            "revoked": sorted(run_ids),
            "physical_success": False,
        }

    def _drop_recovery_plan(self, plan_id: str) -> None:
        entry = self._recovery_plans.pop(plan_id, None)
        if entry is not None:
            run_id = entry[0].run_id
            if self._recovery_plan_by_run.get(run_id) == plan_id:
                self._recovery_plan_by_run.pop(run_id, None)

    def _prune_recovery_plans(self) -> None:
        now = time.monotonic()
        for plan_id, (_, created_at) in list(self._recovery_plans.items()):
            if now - created_at > 60.0:
                self._drop_recovery_plan(plan_id)
        for run_id, consumed_at in list(self._recovery_consumed_runs.items()):
            if now - consumed_at > 3600.0:
                self._recovery_consumed_runs.pop(run_id, None)
        while len(self._recovery_plans) > 32:
            oldest = min(
                self._recovery_plans,
                key=lambda key: self._recovery_plans[key][1])
            self._drop_recovery_plan(oldest)

    def _recovery_plan_pose_matches(self, plan: LocalRecoveryPlan) -> bool:
        planned = plan.pose
        dx = self._pose.x - float(planned["x"])
        dy = self._pose.y - float(planned["y"])
        planned_yaw = math.radians(float(planned["yaw_deg"]))
        dyaw = abs(wrap_rad(self._pose.yaw - planned_yaw))
        return (
            math.hypot(dx, dy) <= self.config.recovery_pose_tolerance_m
            and dyaw <= math.radians(
                self.config.recovery_yaw_tolerance_deg)
        )

    @rpc
    def get_recovery_options(self, run_id: str) -> dict[str, Any]:
        """Return one short-lived, pose-bound plan for a blocked VLN run."""
        with self._lock:
            if not run_id:
                return {
                    "supported": False,
                    "reason": "run_id_required",
                    "options": [],
                    "physical_success": False,
                }
            if self._stopped:
                return {
                    "supported": False,
                    "reason": "reference_world_stopped",
                    "options": [],
                    "run_id": run_id,
                    "physical_success": False,
                }
            if self._collision_map is None:
                return {
                    "supported": False,
                    "reason": "reference_collision_map_unavailable",
                    "options": [],
                    "run_id": run_id,
                    "physical_success": False,
                }
            if self._is_recovery_revoked(run_id):
                return {
                    "supported": False,
                    "reason": "recovery_revoked",
                    "options": [],
                    "run_id": run_id,
                    "physical_success": False,
                }
            self._prune_recovery_plans()
            if run_id in self._recovery_consumed_runs:
                return {
                    "supported": False,
                    "reason": "recovery_already_consumed",
                    "options": [],
                    "run_id": run_id,
                    "physical_success": False,
                }
            observation_id = self._current_observation_id_locked()
            if not observation_id:
                return {
                    "supported": False,
                    "reason": "observation_unavailable",
                    "options": [],
                    "run_id": run_id,
                    "physical_success": False,
                }

            existing_id = self._recovery_plan_by_run.get(run_id)
            existing = self._recovery_plans.get(existing_id or "")
            if existing is not None:
                existing_plan = existing[0]
                if (
                    existing_plan.map_revision
                    == self._map_identity.get("map_npz_sha256", "")
                    and self._recovery_plan_pose_matches(existing_plan)
                    and existing_plan.observation_id == observation_id
                ):
                    return {
                        "supported": True,
                        **existing_plan.as_dict(),
                        "pose": self._pose.as_dict(degrees=False),
                        "instruction_used": False,
                        "goal_used": False,
                        "physical_success": False,
                    }
                self._drop_recovery_plan(existing_id or "")

            map_revision = str(
                self._map_identity.get("map_npz_sha256") or "")
            with self._recovery_revoke_lock:
                self._recovery_known_runs.add(run_id)
                if run_id in self._recovery_revoked_runs:
                    return {
                        "supported": False,
                        "reason": "recovery_revoked",
                        "options": [],
                        "run_id": run_id,
                        "physical_success": False,
                    }
            plan = self._recovery_planner.plan(
                self._collision_map,
                self._pose,
                plan_id=uuid.uuid4().hex,
                run_id=run_id,
                world_id=self._world_id,
                created_at=time.time(),
                observation_id=observation_id,
                map_revision=map_revision,
            )
            self._recovery_plans[plan.plan_id] = (plan, time.monotonic())
            self._recovery_plan_by_run[run_id] = plan.plan_id
            self._prune_recovery_plans()
            return {
                "supported": True,
                **plan.as_dict(),
                "pose": self._pose.as_dict(degrees=False),
                "instruction_used": False,
                "goal_used": False,
                "physical_success": False,
            }

    @rpc
    def execute_recovery_option(
        self, plan_id: str, option_id: str, run_id: str
    ) -> dict[str, Any]:
        """Execute only the exact, unexpired plan issued for this blocked run.

        A plan is bound to its run, map revision and start pose. It is consumed
        before motion begins; a retry requires a new VLN run. Each primitive is
        still swept by execute_action immediately before its pose is applied.
        """
        with self._lock:
            if not plan_id or not option_id or not run_id:
                return {
                    "supported": False,
                    "status": "INVALID_REQUEST",
                    "reason": "plan_id_option_id_and_run_id_required",
                    "physical_success": False,
                }
            if self._is_recovery_revoked(run_id):
                return {
                    "supported": False,
                    "status": "RECOVERY_REVOKED",
                    "reason": "recovery_revoked",
                    "plan_id": plan_id,
                    "run_id": run_id,
                    "physical_success": False,
                }
            self._prune_recovery_plans()
            if self._stopped:
                return {
                    "supported": False,
                    "status": "REFERENCE_WORLD_STOPPED",
                    "run_id": run_id,
                    "physical_success": False,
                }
            if run_id in self._recovery_consumed_runs:
                return {
                    "supported": True,
                    "status": "RECOVERY_ALREADY_CONSUMED",
                    "plan_id": plan_id,
                    "run_id": run_id,
                    "physical_success": False,
                }
            entry = self._recovery_plans.get(plan_id)
            if entry is None:
                return {
                    "supported": True,
                    "status": "STALE_OR_UNKNOWN_PLAN",
                    "plan_id": plan_id,
                    "run_id": run_id,
                    "physical_success": False,
                }
            plan = entry[0]
            if plan.run_id != run_id:
                return {
                    "supported": True,
                    "status": "RUN_ID_MISMATCH",
                    "plan_id": plan_id,
                    "run_id": run_id,
                    "physical_success": False,
                }
            current_map_revision = str(
                self._map_identity.get("map_npz_sha256") or "")
            if plan.map_revision != current_map_revision:
                self._drop_recovery_plan(plan_id)
                return {
                    "supported": True,
                    "status": "MAP_REVISION_CHANGED",
                    "plan_id": plan_id,
                    "run_id": run_id,
                    "physical_success": False,
                }
            if not self._recovery_plan_pose_matches(plan):
                self._drop_recovery_plan(plan_id)
                return {
                    "supported": True,
                    "status": "STALE_POSE",
                    "plan_id": plan_id,
                    "run_id": run_id,
                    "current_pose": self._pose.as_dict(degrees=False),
                    "planned_pose": plan.pose,
                    "physical_success": False,
                }
            current_observation_id = self._current_observation_id_locked()
            if not current_observation_id:
                self._drop_recovery_plan(plan_id)
                return {
                    "supported": True,
                    "status": "OBSERVATION_UNAVAILABLE",
                    "reason": "observation_unavailable",
                    "plan_id": plan_id,
                    "run_id": run_id,
                    "planned_observation_id": plan.observation_id,
                    "physical_success": False,
                }
            if not plan.observation_id or plan.observation_id != current_observation_id:
                self._drop_recovery_plan(plan_id)
                return {
                    "supported": True,
                    "status": "STALE_OBSERVATION",
                    "reason": "observation_changed",
                    "plan_id": plan_id,
                    "run_id": run_id,
                    "planned_observation_id": plan.observation_id,
                    "current_observation_id": current_observation_id,
                    "physical_success": False,
                }
            chosen = next(
                (option for option in plan.options
                 if option.option_id == option_id),
                None,
            )
            if chosen is None:
                return {
                    "supported": True,
                    "status": "STALE_OR_UNKNOWN_OPTION",
                    "plan_id": plan_id,
                    "option_id": option_id,
                    "run_id": run_id,
                    "physical_success": False,
                }

            with self._recovery_revoke_lock:
                if run_id in self._recovery_revoked_runs:
                    return {
                        "supported": False,
                        "status": "RECOVERY_REVOKED",
                        "reason": "recovery_revoked",
                        "plan_id": plan_id,
                        "run_id": run_id,
                        "physical_success": False,
                    }
                self._drop_recovery_plan(plan_id)
                self._recovery_consumed_runs[run_id] = time.monotonic()
            executed: list[dict[str, Any]] = []
            blocked: dict[str, Any] | None = None
            revoked_mid_run = False
            for index, action in enumerate(chosen.actions):
                if self._is_recovery_revoked(run_id):
                    revoked_mid_run = True
                    break
                result = self.execute_action(
                    int(action["action_id"]),
                    float(action["magnitude"]),
                    str(action["unit"]),
                    run_id=run_id,
                    turn_id=0,
                    action_index=index,
                )
                executed.append(result)
                if result.get("status") != "COMPLETED":
                    blocked = result
                    break
            # The aggregate observation must be the last relevant action's
            # actual capture (or its absence), never a stale _last_capture.
            last_result = executed[-1] if executed else None
            final_capture = last_result.get("capture") if last_result else None
            final_capture_id = (
                final_capture.get("capture_id")
                if isinstance(final_capture, dict)
                else None
            )
            if revoked_mid_run:
                status = "RECOVERY_REVOKED"
            elif blocked is None:
                status = "COMPLETED"
            elif all(item.get("status") == "BLOCKED" for item in executed):
                status = "BLOCKED"
            else:
                status = "PARTIAL"
            return {
                "supported": True,
                "status": status,
                "plan_id": plan_id,
                "option_id": option_id,
                "run_id": run_id,
                "option": chosen.as_dict(),
                "executed_actions": executed,
                "blocked_action": blocked,
                "last_action_status": (
                    last_result.get("status") if last_result else None
                ),
                "initial_pose": chosen.start_pose,
                "final_pose": self._pose.as_dict(degrees=False),
                "execution_kind": "AGENT_LOCAL_RECOVERY",
                "observation_id": final_capture_id,
                "capture_id": final_capture_id,
                "capture": final_capture,
                "error": (
                    "explicit stop revoked recovery"
                    if revoked_mid_run
                    else (blocked or {}).get("error")
                ),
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
                capture = self._capture_for_action(
                    run_id, turn_id, action_index
                )
                return self._result(
                    "STOPPED", start, start, None, capture, run_id,
                    turn_id, action_index,
                    stop_ack={"status": "reference_stop_recorded",
                              "measured_rest": False,
                              "measured_rest_status": "NOT_APPLICABLE"})
            if self._collision_map is None and self._fixture is None:
                return self._result(
                    "EXECUTION_ERROR", start, start,
                    "reference_collision_map_unavailable", None, run_id,
                    turn_id, action_index)
            reason = None
            if self._collision_map is not None:
                reason = self._collision_map.swept_reason(
                    (start.x, start.y), (compiled.end_pose.x,
                                         compiled.end_pose.y),
                    start.yaw, compiled.end_pose.yaw)
            if reason is not None:
                try:
                    capture = self._capture_for_action(
                        run_id, turn_id, action_index
                    )
                except Exception as exc:
                    logger.exception("blocked reference capture failed")
                    return self._result(
                        "BLOCKED", start, start, reason, None, run_id,
                        turn_id, action_index,
                        error=f"capture_failed: {type(exc).__name__}: {exc}")
                return self._result(
                    "BLOCKED", start, start, reason, capture, run_id,
                    turn_id, action_index)
            try:
                actual = self._apply_pose(compiled.end_pose)
            except Exception as exc:
                logger.exception("reference set_pose failed")
                return self._result(
                    "EXECUTION_ERROR", start, self._pose,
                    f"set_pose_failed: {type(exc).__name__}: {exc}", None,
                    run_id, turn_id, action_index,
                    requested_pose=compiled.end_pose)
            try:
                capture = self._capture_for_action(
                    run_id, turn_id, action_index
                )
            except Exception as exc:
                logger.exception("reference capture after motion failed")
                return self._result(
                    "PARTIAL", start, actual, None, None,
                    run_id, turn_id, action_index,
                    error=f"capture_failed: {type(exc).__name__}: {exc}",
                    requested_pose=compiled.end_pose)
            return self._result(
                "COMPLETED", start, actual, None, capture,
                run_id, turn_id, action_index,
                requested_pose=compiled.end_pose)

    def _result(self, status: str, start: Pose2D | None,
                end: Pose2D | None, reason: str | None,
                capture: dict[str, Any] | None, run_id: str,
                turn_id: int, action_index: int,
                stop_ack: dict[str, Any] | None = None,
                *, error: str | None = None,
                requested_pose: Pose2D | None = None) -> dict[str, Any]:
        return {
            "status": status,
            "run_id": run_id,
            "turn_id": turn_id,
            "action_index": action_index,
            "initial_pose": start.as_dict() if start else None,
            "final_pose": end.as_dict() if end else None,
            "requested_pose": (requested_pose.as_dict()
                               if requested_pose else None),
            "collision_reason": reason,
            "error": error,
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
    def stop_reference(
        self, cleanup: bool = False, run_id: str | None = None
    ) -> dict[str, Any]:
        if not cleanup:
            # Public/explicit stop revokes recovery authorization for the exact
            # targeted run when known (never a newer run); legacy direct calls
            # without run_id still revoke all known recovery runs. Normal
            # background task-end cleanup (cleanup=True) must not revoke a
            # legitimate BLOCKED run's recovery.
            self.revoke_recovery(run_id)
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
