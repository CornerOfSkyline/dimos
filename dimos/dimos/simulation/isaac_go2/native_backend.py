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

"""Native Isaac Lab backend for the Isaac Go2 server (M3-01C-02).

Sole physics ownership: only the server's simulation thread calls
``advance()``; the server's single command worker calls ``apply()``. The
backend does not step physics from ``apply``. A cooperative ``should_abort``
check is performed before the command buffer is mutated. Any environment or
policy exception faults the backend and is reported as a backend failure.
"""

from __future__ import annotations

from collections.abc import Callable
import math
import threading
import time
from typing import Any

import numpy as np
import torch

from dimos.simulation.isaac_go2.server import BackendAbortedError, BackendError


class NativeEnvError(BackendError):
    """The native Isaac environment or policy failed."""


class NativeIsaacBackend:
    """Isaac Lab backend exposing the server's model-independent contract."""

    kind = "isaac"
    simulated = True

    def __init__(self, env: Any, policy: Any, command_term: Any, robot: Any,
                 camera: Any, *, rgb_width: int, rgb_height: int,
                 calibration: dict[str, Any], device: str = "cuda:0") -> None:
        self.env = env
        self.policy = policy
        self.command_term = command_term
        self.robot = robot
        self.camera = camera
        self.device = device
        self.pose = (0.0, 0.0, 0.0)  # x, y, yaw
        self.velocity = (0.0, 0.0, 0.0)  # vx, vy, yaw_rate (base frame)
        self.sim_time_s = 0.0
        self.zero_dispatches = 0
        self.nonzero_dispatches = 0
        self.nonzero_effect_times: list[float] = []
        self.faulted = False
        self.fault_error: str | None = None
        self.rgb_width = int(rgb_width)
        self.rgb_height = int(rgb_height)
        self._calibration = dict(calibration)
        self._obs: dict[str, Any] | None = None
        self._rgb: bytes | None = None
        self._owner_thread: int | None = None
        self._lock = threading.RLock()

    # -- ownership / lifecycle ----------------------------------------

    def bind_owner_thread(self) -> None:
        """Bind physics stepping to the current (server simulation) thread."""
        self._owner_thread = threading.get_ident()

    def _assert_owner(self) -> None:
        if (self._owner_thread is not None
                and threading.get_ident() != self._owner_thread):
            raise NativeEnvError(
                "advance() called outside the sole physics-owner thread")

    def reset(self) -> dict[str, Any]:
        self._assert_owner()
        with self._lock:
            try:
                obs, _ = self.env.reset()
            except Exception as exc:
                self._fault(f"reset failed: {exc}")
                raise NativeEnvError(str(exc)) from exc
            self._obs = obs
            self._update_state()
            self._capture_rgb()
            return obs

    # -- command path (server command worker, never steps physics) ----

    def apply(self, vx: float, vy: float, yaw_rate: float,
              should_abort: Callable[[], bool] | None = None) -> None:
        with self._lock:
            if self.faulted:
                raise NativeEnvError(self.fault_error or "native backend faulted")
            if should_abort is not None and should_abort():
                raise BackendAbortedError("command was revoked before mutation")
            command = self.command_term.vel_command_b
            command[:, 0] = float(vx)
            command[:, 1] = float(vy)
            command[:, 2] = float(yaw_rate)
            self.velocity = (float(vx), float(vy), float(yaw_rate))
            if vx == 0.0 and vy == 0.0 and yaw_rate == 0.0:
                self.zero_dispatches += 1
            else:
                self.nonzero_dispatches += 1
                self.nonzero_effect_times.append(time.monotonic())

    def stop(self) -> None:
        # Always allowed: zero the command buffer even after a fault.
        with self._lock:
            command = self.command_term.vel_command_b
            command[:, 0] = 0.0
            command[:, 1] = 0.0
            command[:, 2] = 0.0
            self.velocity = (0.0, 0.0, 0.0)
            self.zero_dispatches += 1

    # -- sole physics step --------------------------------------------

    def advance(self, dt: float) -> float:
        self._assert_owner()
        with self._lock:
            if self.faulted:
                raise NativeEnvError(self.fault_error or "native backend faulted")
            if self._obs is None:
                raise NativeEnvError("advance() before reset()")
            try:
                # Refresh the observation so the command written by apply()
                # is seen by this policy step (no one-step command lag).
                self._obs = self.env.observation_manager.compute()
                with torch.inference_mode():
                    actions = self.policy(self._obs["policy"])
                    obs, _reward, terminated, truncated, _extras = self.env.step(actions)
            except Exception as exc:
                self._fault(f"native step failed: {exc}")
                raise NativeEnvError(str(exc)) from exc
            if bool(terminated.any()) or bool(truncated.any()):
                self._fault("episode terminated/truncated")
                raise NativeEnvError("episode terminated/truncated")
            self._obs = obs
            self._update_state()
            self._capture_rgb()
            return self.sim_time_s

    # -- observation helpers ------------------------------------------

    def rgb_mode(self) -> dict[str, Any]:
        return {"width": self.rgb_width, "height": self.rgb_height,
                "encoding": "raw_rgb8"}

    def calibration(self) -> dict[str, Any]:
        return dict(self._calibration)

    def rgb_frame(self) -> bytes | None:
        return self._rgb

    def _capture_rgb(self) -> None:
        output = getattr(getattr(self.camera, "data", None), "output", None)
        rgb = output.get("rgb") if isinstance(output, dict) else None
        if rgb is None:
            return
        array = rgb[0, ..., :3].detach().cpu().numpy().astype(np.uint8)
        if array.shape[:2] != (self.rgb_height, self.rgb_width):
            raise NativeEnvError(
                f"camera frame {array.shape[:2]} does not match "
                f"{self.rgb_width}x{self.rgb_height}")
        self._rgb = array.tobytes()

    def _update_state(self) -> None:
        pos = self.robot.data.root_pos_w[0]
        quat = self.robot.data.root_quat_w[0]
        w, x, y, z = (float(quat[0]), float(quat[1]), float(quat[2]),
                      float(quat[3]))
        yaw = math.atan2(2.0 * (w * z + x * y),
                         1.0 - 2.0 * (y * y + z * z))
        lin = self.robot.data.root_lin_vel_b[0]
        ang = self.robot.data.root_ang_vel_b[0]
        self.pose = (float(pos[0]), float(pos[1]), yaw)
        self.velocity = (float(lin[0]), float(lin[1]), float(ang[2]))
        self.sim_time_s = float(self.env.sim.current_time)

    def _fault(self, message: str) -> None:
        self.faulted = True
        self.fault_error = message
