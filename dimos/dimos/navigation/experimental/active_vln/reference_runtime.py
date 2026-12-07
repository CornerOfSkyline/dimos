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

"""Reference-only kujiale runtime for the M3-04E2 reference Agent.

Two modes:

* live: connect to the existing M3-04E local Isaac reference Unix socket
  (set_pose/get_pose/capture) and publish the returned RGB on
  ``reference_image``;
* offline_fixture: no socket, no GPU, deterministic poses/captures for
  CPU-only Agent/MCP integration tests.

The runtime never publishes cmd_vel and never touches the Native Backend.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import socket
import threading
from typing import Any, Protocol

from dimos.core.core import rpc
from dimos.core.module import Module, ModuleConfig
from dimos.core.stream import Out
from dimos.msgs.sensor_msgs.Image import Image
from dimos.spec.utils import Spec


class ReferenceVlnRuntimeSpec(Spec, Protocol):
    def reset(self, initial_pose: dict[str, Any] | None = None
              ) -> dict[str, Any]: ...
    def get_pose(self) -> dict[str, Any]: ...
    def set_pose(self, x: float, y: float, yaw: float) -> dict[str, Any]: ...
    def capture(self) -> dict[str, Any]: ...
    def stop_reference(self) -> dict[str, Any]: ...
    def get_status(self) -> dict[str, Any]: ...


class ReferenceVlnRuntimeConfig(ModuleConfig):
    offline_fixture: str | None = None
    socket_path: str = ""
    map_npz: str = ""
    episode_identity_path: str = ""
    capture_timeout_s: float = 30.0


class ReferenceVlnRuntime(Module):
    """Reference scene state + RGB stream; no physical motion path."""

    config: ReferenceVlnRuntimeConfig
    color_image: Out[Image]

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._lock = threading.RLock()
        self._sock: socket.socket | None = None
        self._buffer = b""
        self._x = 0.0
        self._y = 0.0
        self._yaw = 0.0
        self._capture_index = 0
        self._fixture: dict[str, Any] | None = None
        self._stopped = False

    # -- lifecycle -----------------------------------------------------------

    @rpc
    def start(self) -> None:
        super().start()
        if self.config.offline_fixture:
            self._fixture = json.loads(
                Path(self.config.offline_fixture).read_text())
            pose = self._fixture.get("initial_pose") or {}
            self._x = float(pose.get("x", 0.0))
            self._y = float(pose.get("y", 0.0))
            self._yaw = float(pose.get("yaw_rad", 0.0))
            return
        if not self.config.socket_path:
            raise RuntimeError("reference runtime requires socket_path")
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.settimeout(float(self.config.capture_timeout_s))
        self._sock.connect(self.config.socket_path)

    @rpc
    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            self._sock = None
        super().stop()

    def _rpc(self, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._sock is None:
                raise RuntimeError("reference runtime is not connected")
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

    # -- reference surface ---------------------------------------------------

    @rpc
    def reset(self, initial_pose: dict[str, Any] | None = None
              ) -> dict[str, Any]:
        with self._lock:
            if initial_pose:
                self._x = float(initial_pose.get("x", 0.0))
                self._y = float(initial_pose.get("y", 0.0))
                self._yaw = float(initial_pose.get("yaw_rad",
                                                   initial_pose.get("yaw", 0.0)))
            elif self._fixture:
                pose = self._fixture.get("initial_pose") or {}
                self._x = float(pose.get("x", 0.0))
                self._y = float(pose.get("y", 0.0))
                self._yaw = float(pose.get("yaw_rad", 0.0))
            self._capture_index = 0
            self._stopped = False
            if self._fixture is None:
                self._rpc({"cmd": "set_pose", "pose": {
                    "x": self._x, "y": self._y, "yaw": self._yaw}})
            return self.get_pose()

    @rpc
    def get_pose(self) -> dict[str, Any]:
        with self._lock:
            if self._fixture is None and self._sock is not None:
                pose = self._rpc({"cmd": "get_pose"})["pose"]
                return dict(pose)
            return {"x": self._x, "y": self._y, "yaw": self._yaw,
                    "yaw_rad": self._yaw}

    @rpc
    def set_pose(self, x: float, y: float, yaw: float) -> dict[str, Any]:
        with self._lock:
            self._x, self._y, self._yaw = float(x), float(y), float(yaw)
            if self._fixture is None:
                self._rpc({"cmd": "set_pose", "pose": {
                    "x": self._x, "y": self._y, "yaw": self._yaw}})
            return self.get_pose()

    @rpc
    def capture(self) -> dict[str, Any]:
        with self._lock:
            if self._stopped:
                raise RuntimeError("reference runtime is stopped")
            if self._fixture is not None:
                images = list(self._fixture.get("captures") or [])
                if not images:
                    raise RuntimeError("reference fixture has no captures")
                path = Path(images[min(self._capture_index,
                                       len(images) - 1)])
                self._capture_index += 1
                capture_id = f"fixture-cap-{self._capture_index}"
                sha = __import__("hashlib").sha256(
                    path.read_bytes()).hexdigest()
                result = {
                    "capture_id": capture_id,
                    "sha256": sha,
                    "path": str(path),
                    "pose": {"x": self._x, "y": self._y,
                             "yaw": self._yaw},
                }
            else:
                result = dict(self._rpc({"cmd": "capture"})["capture"])
                pose = result.get("pose") or {}
                if "x" in pose:
                    self._x, self._y = float(pose["x"]), float(pose["y"])
                if "yaw" in pose:
                    self._yaw = float(pose["yaw"])
            try:
                image = Image.from_file(result["path"])
                self.color_image.publish(image)
            except Exception:
                pass
            return result

    @rpc
    def stop_reference(self) -> dict[str, Any]:
        with self._lock:
            self._stopped = True
            return {
                "stop_requested": True,
                "stop_ack": {"status": "reference_stop_recorded"},
                "measured_rest": "NOT_APPLICABLE",
                "physical_success": False,
            }

    @rpc
    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "mode": ("offline_fixture" if self._fixture is not None
                         else "live_socket"),
                "pose": {"x": self._x, "y": self._y, "yaw": self._yaw},
                "capture_index": self._capture_index,
                "stopped": self._stopped,
                "physical_success": False,
            }

reference_runtime = ReferenceVlnRuntime.blueprint()
