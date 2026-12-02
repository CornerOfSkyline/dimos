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

"""Dimos-side Isaac Go2 connection (simulation-only, versioned contract).

Publishes the same stream types the Go2/Habitat connections publish so the
existing skills and adapters keep working unchanged:

    color_image  Out[Image]        odom  Out[PoseStamped]
    tf           Out[TFMessage]    camera_info Out[CameraInfo]
    cmd_vel      In[Twist]

The connection never steps the simulation, never imports Isaac, never
accepts ground truth, and never falls back to a physical robot. Nonzero
commands are refused locally unless finite, bounded to the qualified
single-axis envelope, covered by a live session and backed by a fresh
observation; zero/stop commands stay available at all times.
"""

from __future__ import annotations

from collections.abc import Callable
import math
import threading
import time
from typing import Any

from reactivex.disposable import Disposable

from dimos.core.core import rpc
from dimos.core.module import Module, ModuleConfig
from dimos.core.stream import In, Out
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Transform import Transform
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.sensor_msgs.CameraInfo import CameraInfo
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.msgs.tf2_msgs.TFMessage import TFMessage
from dimos.simulation.isaac_go2 import protocol
from dimos.simulation.isaac_go2.transport import TransportError, UnixSocketClient


class IsaacGo2ConnectionError(RuntimeError):
    """The client-side contract was violated (fail closed)."""


class IsaacGo2ClientCore:
    """Deterministic client state machine (transport-agnostic, thread-free)."""

    def __init__(self, send: Callable[[dict], None],
                 freshness_s: float = 1.0) -> None:
        self._send = send
        self.freshness_s = float(freshness_s)
        self.session_epoch: int | None = None
        self.capabilities: dict[str, bool] = {}
        self.seq = 0
        self.connected = False
        self.terminal = False
        self.last_ack: dict | None = None
        self.last_watchdog: dict | None = None
        self.errors: list[dict] = []
        self.observations = 0
        self.dropped_observations = 0
        self.last_observation_seq = -1
        self.last_fresh_wall: float | None = None

    # -- handshake / inbound -------------------------------------------

    def hello(self) -> None:
        self._send(protocol.hello())

    def on_frame(self, frame: dict, now: float | None = None) -> dict | None:
        """Apply one inbound frame; returns an observation event or None."""
        kind = frame.get("type")
        if kind == "welcome":
            epoch, caps, terminal, reason = protocol.validate_welcome(frame)
            if self.session_epoch is not None and epoch < self.session_epoch:
                raise IsaacGo2ConnectionError("stale welcome epoch")
            self.session_epoch = epoch
            self.capabilities = caps
            self.connected = True
            self.terminal = bool(terminal)
            if self.terminal:
                self.errors.append({"code": "bad_state",
                                    "detail": f"terminal_latched:{reason}"})
            return None
        if kind == "ack":
            ack = protocol.validate_ack(frame)
            self._require_epoch(ack["session_epoch"])
            self.last_ack = ack
            reason = ack.get("reason") or ""
            if ack["status"] == "rejected" and reason.startswith("terminal_latched"):
                self.terminal = True
            return None
        if kind == "watchdog":
            wd = protocol.validate_watchdog(frame)
            self._require_epoch(wd["session_epoch"])
            self.last_watchdog = wd
            return None
        if kind == "error":
            err = protocol.validate_error(frame)
            self.errors.append(err)
            if err["code"] in ("bad_version", "bad_state"):
                self.connected = False
            return None
        if kind == "observation":
            return self._observation(frame, now)
        raise IsaacGo2ConnectionError(f"unexpected message type {kind!r}")

    def _require_epoch(self, epoch: int) -> None:
        if self.session_epoch is None or epoch != self.session_epoch:
            raise IsaacGo2ConnectionError(f"inbound frame epoch {epoch} != session "
                                   f"{self.session_epoch}")

    def _observation(self, frame: dict, now: float | None) -> dict:
        self._require_epoch(int(frame.get("session_epoch", -1)))
        now = time.time() if now is None else now
        seq = frame.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int):
            raise IsaacGo2ConnectionError("observation.seq must be an integer")
        if seq <= self.last_observation_seq:
            self.dropped_observations += 1
            return {"type": "observation", "stale": True,
                    "reason": "out_of_order"}
        self.last_observation_seq = seq
        wall = protocol.as_float("wall_time_s", frame.get("wall_time_s"))
        age = max(now - wall, 0.0)
        health = frame.get("health", {})
        if not isinstance(health, dict):
            raise IsaacGo2ConnectionError("observation.health must be an object")
        fresh = bool(health.get("fresh", True))
        pose = protocol.validate_pose(frame.get("pose"))
        rgb = None
        if "rgb" in frame:
            if not self.capabilities.get("rgb"):
                raise IsaacGo2ConnectionError("observation carries rgb but capability is unsupported")
            rgb = protocol.validate_image(frame["rgb"], "rgb")
        calibration = None
        if "calibration" in frame:
            if not self.capabilities.get("calibration"):
                raise IsaacGo2ConnectionError(
                    "observation carries calibration but capability is unsupported")
            calibration = protocol.validate_calibration(frame["calibration"])
        tf = frame.get("tf", [])
        if tf and not self.capabilities.get("tf"):
            raise IsaacGo2ConnectionError("observation carries tf but capability is unsupported")
        self.observations += 1
        if not fresh or age > self.freshness_s:
            self.dropped_observations += 1
            return {"type": "observation", "stale": True, "age": age,
                    "reason": "stale" if not fresh else "stale_age"}
        self.last_fresh_wall = now
        return {"type": "observation", "stale": False, "age": age,
                "pose": pose, "rgb": rgb, "calibration": calibration,
                "tf": tf, "sim_time_s": frame.get("sim_time_s"),
                "observed_rest": bool(health.get("observed_rest", False))}

    # -- outbound ------------------------------------------------------

    def link_lost(self) -> None:
        """The transport died: no further command may leave this client."""
        self.connected = False

    def send_velocity(self, vx: float, vy: float, yaw_rate: float,
                      ttl_s: float = 0.25, now: float | None = None) -> str:
        if not self.connected or self.session_epoch is None:
            raise IsaacGo2ConnectionError("cannot command before welcome (not ready)")
        if self.terminal:
            raise IsaacGo2ConnectionError("terminal latch: explicit rearm required")
        values = {"vx": vx, "vy": vy, "yaw_rate": yaw_rate}
        for name, value in values.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) \
                    or not math.isfinite(float(value)):
                raise IsaacGo2ConnectionError(f"{name} must be finite")
            if abs(float(value)) > protocol.MAX_ABS_VEL:
                raise IsaacGo2ConnectionError(f"{name} exceeds the ±{protocol.MAX_ABS_VEL} envelope")
        if sum(1 for v in values.values() if v != 0.0) > 1:
            raise IsaacGo2ConnectionError("combined-axis command is not qualified")
        nonzero = any(v != 0.0 for v in values.values())
        now = time.time() if now is None else now
        if nonzero and (self.last_fresh_wall is None
                        or now - self.last_fresh_wall > self.freshness_s):
            raise IsaacGo2ConnectionError("no fresh observation; nonzero command refused")
        self.seq += 1
        command_id = f"cmd-{self.session_epoch}-{self.seq}"
        self._send(protocol.command(
            session_epoch=self.session_epoch, command_id=command_id,
            seq=self.seq, vx=float(vx), vy=float(vy),
            yaw_rate=float(yaw_rate), ttl_s=float(ttl_s)))
        return command_id

    def send_stop(self) -> str:
        if not self.connected or self.session_epoch is None:
            raise IsaacGo2ConnectionError("cannot stop before welcome")
        self.seq += 1
        command_id = f"stop-{self.session_epoch}-{self.seq}"
        self._send(protocol.stop_command(
            session_epoch=self.session_epoch, command_id=command_id,
            seq=self.seq))
        return command_id

    def status(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "session_epoch": self.session_epoch,
            "capabilities": dict(self.capabilities),
            "terminal": self.terminal,
            "last_ack": self.last_ack,
            "last_watchdog": self.last_watchdog,
            "errors": list(self.errors),
            "observations": self.observations,
            "dropped_observations": self.dropped_observations,
            "last_fresh_wall": self.last_fresh_wall,
        }


class IsaacGo2ConnectionConfig(ModuleConfig):
    endpoint: str = "unix:///tmp/dimos_isaac_go2.sock"
    ttl_s: float = 0.25
    freshness_s: float = 1.0
    connect_timeout_s: float = 3.0


class IsaacGo2Connection(Module):
    """Simulation-only Dimos connection to the Isaac Go2 server process."""

    config: IsaacGo2ConnectionConfig

    color_image: Out[Image]
    odom: Out[PoseStamped]
    tf: Out[TFMessage]
    camera_info: Out[CameraInfo]
    cmd_vel: In[Twist]

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._client: UnixSocketClient | None = None
        self._core: IsaacGo2ClientCore | None = None
        self._thread: threading.Thread | None = None
        self._running = threading.Event()

    @rpc
    def start(self) -> None:
        # Connect before the Module lifecycle: a refused endpoint leaves no
        # half-started module behind, and an off-contract endpoint fails here.
        self._client = UnixSocketClient(self.config.endpoint,
                                        self.config.connect_timeout_s)
        self._core = IsaacGo2ClientCore(self._client.send,
                                        self.config.freshness_s)
        try:
            self._core.hello()
            welcome = self._client.recv(self.config.connect_timeout_s)
            if welcome is None:
                raise IsaacGo2ConnectionError("no welcome within connect timeout")
            self._core.on_frame(welcome)
        except Exception:
            self._client.close()
            self._client = None
            self._core = None
            raise
        super().start()
        try:
            self.register_disposable(
                Disposable(self.cmd_vel.subscribe(self._on_cmd_vel)))
            self._running.set()
            self._thread = threading.Thread(target=self._reader, daemon=True)
            self._thread.start()
        except Exception:
            self._running.clear()
            if self._thread is not None:
                self._thread.join(timeout=1.0)
            assert self._client is not None
            self._client.close()
            self._core.link_lost()  # type: ignore[union-attr]
            super().stop()
            raise

    def _reader(self) -> None:
        assert self._client is not None and self._core is not None
        while self._running.is_set():
            try:
                frame = self._client.recv(0.2)
            except TransportError:
                self._core.link_lost()
                break
            if frame is None:
                continue
            try:
                event = self._core.on_frame(frame)
            except (IsaacGo2ConnectionError, protocol.ProtocolError):
                self._core.link_lost()
                break
            if event is not None:
                self._publish_observation(event)

    def _publish_observation(self, event: dict) -> None:
        if event.get("stale"):
            return
        pose = event["pose"]
        self.odom.publish(PoseStamped(
            ts=pose["sim_time_s"], frame_id=pose["frame_id"],
            position=pose["position"], orientation=pose["orientation"]))
        if event.get("tf"):
            transforms = []
            for link in event["tf"]:
                transforms.append(Transform(
                    translation=Vector3(*link["translation"]),
                    rotation=Quaternion(*link["rotation"]),
                    frame_id=link["frame_id"],
                    child_frame_id=link["child_frame_id"],
                    ts=link["ts"]))
            if transforms:
                self.tf.publish(TFMessage(*transforms))
        rgb = event.get("rgb")
        if rgb is not None:
            import numpy as np
            array = np.frombuffer(rgb["raw"], dtype=np.uint8).reshape(
                rgb["height"], rgb["width"], rgb["channels"])
            self.color_image.publish(Image.from_numpy(
                array, format=ImageFormat.RGB, ts=pose["sim_time_s"],
                frame_id=pose["frame_id"]))
        calibration = event.get("calibration")
        if calibration is not None:
            self.camera_info.publish(CameraInfo(
                height=calibration["height"], width=calibration["width"],
                distortion_model=calibration["distortion_model"],
                D=list(calibration["D"]), K=list(calibration["K"]),
                R=list(calibration["R"]), P=list(calibration["P"]),
                frame_id="front_camera", ts=pose["sim_time_s"]))

    def _on_cmd_vel(self, twist: Twist) -> None:
        if self._core is None:
            return
        try:
            self._core.send_velocity(
                float(twist.linear.x), float(twist.linear.y),
                float(twist.angular.z), self.config.ttl_s)
        except (IsaacGo2ConnectionError, TransportError):
            # Fail closed: out-of-contract commands are dropped, never dispatched.
            return

    @rpc
    def stop(self) -> None:
        self._running.clear()
        if self._core is not None and self._core.connected:
            try:
                self._core.send_stop()
            except (IsaacGo2ConnectionError, TransportError):
                pass
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        if self._client is not None:
            self._client.close()
        if self._core is not None:
            self._core.link_lost()
        super().stop()

    @rpc
    def status(self) -> dict[str, Any]:
        return self._core.status() if self._core is not None else {"connected": False}
