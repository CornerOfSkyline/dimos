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

"""Native Isaac Lab backend for the Isaac Go2 server (M3-01C-02-REWORK-01).

Sole physical execution authority:

* ingress threads (socket reader / single command worker / watchdog) only
  update a bounded plain-Python command mailbox via ``apply()`` / ``stop()``;
* the bound physics-owner thread (Kit main thread) performs every Isaac tensor
  write, the final authorization/generation/TTL/terminal check, policy
  inference and exactly one ``env.step`` per ``advance()``;
* a command staged by an ingress thread is committed at the *execution
  boundary* under the backend lock.  A stop/cancel that wins the lock clears
  the mailbox first, so a late nonzero command can never be committed;
* target velocity (last committed command) and measured velocity (fresh Isaac
  root telemetry) are separate fields; ``observed_rest`` only becomes true
  after a declared sim-time settle window of fresh measured telemetry with a
  zero target;
* per-control-step telemetry (pose, measured twist, joint state, requested and
  applied commands, sim/wall clocks) is recorded for the acceptance evidence.

Any environment, policy, termination or camera-capture failure faults the
backend; there is no automatic reset and no synthetic success.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import math
import threading
import time
from typing import Any

import numpy as np
import torch

from dimos.simulation.isaac_go2 import protocol
from dimos.simulation.isaac_go2.server import BackendError


class NativeEnvError(BackendError):
    """The native Isaac environment or policy failed."""


@dataclass
class _PendingCommand:
    """Bounded plain command state written by ingress threads only."""

    vx: float
    vy: float
    yaw_rate: float
    command_id: str
    seq: int
    session_epoch: int
    generation: int
    deadline: float | None
    receipt: float | None
    should_abort: Callable[[], bool] | None
    staged_wall: float
    staged_sim: float


def _quat_mul(a: tuple[float, float, float, float],
              b: tuple[float, float, float, float],
              ) -> tuple[float, float, float, float]:
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return (
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
    )


def _quat_inv(q: tuple[float, float, float, float],
              ) -> tuple[float, float, float, float]:
    w, x, y, z = q
    norm = w * w + x * x + y * y + z * z
    if norm <= 1e-12:
        return (1.0, 0.0, 0.0, 0.0)
    return (w / norm, -x / norm, -y / norm, -z / norm)


def _quat_rotate(q: tuple[float, float, float, float],
                 v: tuple[float, float, float],
                 ) -> tuple[float, float, float]:
    w, x, y, z = q
    vx, vy, vz = v
    # v' = v + 2w(q_vec x v) + 2 q_vec x (q_vec x v)
    cv = (y * vz - z * vy, z * vx - x * vz, x * vy - y * vx)
    ccv = (y * cv[2] - z * cv[1], z * cv[0] - x * cv[2],
           x * cv[1] - y * cv[0])
    return (vx + 2.0 * (w * cv[0] + ccv[0]),
            vy + 2.0 * (w * cv[1] + ccv[1]),
            vz + 2.0 * (w * cv[2] + ccv[2]))


class NativeIsaacBackend:
    """Isaac Lab backend exposing the server's model-independent contract."""

    kind = "isaac"
    simulated = True
    deferred_commit = True
    cooperative = True
    requires_fresh_rgb = True

    def __init__(self, env: Any, policy: Any, command_term: Any, robot: Any,
                 camera: Any, *, rgb_width: int, rgb_height: int,
                 calibration: dict[str, Any] | None = None,
                 demo_camera: Any | None = None,
                 demo_frame_callback: Callable[[np.ndarray, float, float],
                                               None] | None = None,
                 demo_every: int = 5,
                 capture_stale_s: float = 0.061,
                 rest_window_s: float = 0.5,
                 rest_linear_mps: float = 0.02,
                 rest_angular_radps: float = 0.05,
                 device: str = "cuda:0") -> None:
        self.env = env
        self.policy = policy
        self.command_term = command_term
        self.robot = robot
        self.camera = camera
        self.demo_camera = demo_camera
        self.demo_frame_callback = demo_frame_callback
        self.demo_every = max(int(demo_every), 1)
        self.device = device
        self.pose = (0.0, 0.0, 0.0)  # x, y, yaw (planar projection)
        self.position = (0.0, 0.0, 0.0)
        self.orientation_wxyz = (1.0, 0.0, 0.0, 0.0)
        self.velocity = (0.0, 0.0, 0.0)  # measured vx, vy, yaw_rate
        self.measured_twist_body = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        self.command_target = (0.0, 0.0, 0.0)  # last physically committed
        self.sim_time_s = 0.0
        self.zero_dispatches = 0
        self.nonzero_dispatches = 0
        self.nonzero_effect_times: list[float] = []
        self.nonzero_effect_sim_times: list[float] = []
        self.faulted = False
        self.fault_error: str | None = None
        self.rgb_width = int(rgb_width)
        self.rgb_height = int(rgb_height)
        self.step_records: list[dict[str, Any]] = []
        self.step_index = 0
        self._calibration = dict(calibration) if calibration else None
        self._calibration_source = ("fixture" if calibration
                                    else "isaac_camera_data")
        self._obs: dict[str, Any] | None = None
        self._rgb: bytes | None = None
        self._rgb_sha256: str | None = None
        self._capture_wall_s: float | None = None
        self._capture_sim_s: float | None = None
        self._capture_seq = 0
        self._capture_failures = 0
        self._camera_tf: list[dict[str, Any]] = []
        self._camera_mount: dict[str, Any] = {}
        self._mount_locked = False
        self._pending: _PendingCommand | None = None
        self._stop_pending = False
        self.stop_requests = 0
        self.zero_commit_stop_request = 0
        self.last_zero_commit_wall: float | None = None
        self.last_zero_commit_sim: float | None = None
        self._commit_events: list[dict[str, Any]] = []
        self._last_requested = (0.0, 0.0, 0.0)
        self._last_applied = (0.0, 0.0, 0.0)
        self._last_commit_status = "idle"
        self._last_commit_ok = True
        self._last_commit_event: dict[str, Any] | None = None
        self._step_commit_event: dict[str, Any] | None = None
        # P2-CONTINUE diagnostics: the command term value the policy input
        # observation is generated from, plus the policy action. Additive
        # telemetry only; no control path reads these fields.
        self._last_policy_commands: list[float] | None = None
        self._last_policy_observation: list[float] | None = None
        self._last_policy_actions: list[float] | None = None
        self._last_command_time_left_s: float | None = None
        self._last_command_standing: bool | None = None
        self._step_new_commit = False
        self._rest_since_sim: float | None = None
        self.rest_window_s = float(rest_window_s)
        self.rest_linear_mps = float(rest_linear_mps)
        self.rest_angular_radps = float(rest_angular_radps)
        self.capture_stale_s = float(capture_stale_s)
        self._owner_thread: int | None = None
        self._lock = threading.RLock()
        self._demo_frames = 0
        self._demo_step = 0
        self._demo_failures = 0

    # -- ownership / lifecycle ----------------------------------------

    def bind_owner_thread(self) -> None:
        """Bind physics stepping to the current (server simulation) thread."""
        self._owner_thread = threading.get_ident()

    def _assert_owner(self) -> None:
        if (self._owner_thread is not None
                and threading.get_ident() != self._owner_thread):
            raise NativeEnvError(
                "physics effect called outside the sole physics-owner thread")

    def reset(self) -> dict[str, Any]:
        self._assert_owner()
        with self._lock:
            try:
                obs, _ = self.env.reset()
            except Exception as exc:
                self._fault(f"reset failed: {exc}")
                raise NativeEnvError(str(exc)) from exc
            self._write_target(0.0, 0.0, 0.0)
            self.command_target = (0.0, 0.0, 0.0)
            self._pending = None
            self._stop_pending = False
            self._rest_since_sim = None
            self._commit_events.clear()
            self._last_commit_event = None
            self._step_commit_event = None
            self._step_new_commit = False
            self._obs = obs
            self._last_policy_observation = None
            self._update_state()
            self._refresh_calibration()
            self._update_camera_tf()
            self._capture_front()
            self._capture_demo()
            return obs

    # -- command path (ingress threads: plain state only) -------------

    def apply(self, vx: float, vy: float, yaw_rate: float,
              should_abort: Callable[[], bool] | None = None, *,
              command_id: str = "", seq: int = 0,
              session_epoch: int = 0, generation: int = 0,
              deadline: float | None = None,
              receipt: float | None = None) -> None:
        """Stage one command; never touches an Isaac tensor.

        The staged command is committed by ``advance()`` on the physics-owner
        thread after the final abort/deadline check.  A newer command replaces
        (and reports) an uncommitted older one.
        """
        with self._lock:
            if self.faulted:
                raise NativeEnvError(self.fault_error or "native backend faulted")
            if self._pending is not None:
                old = self._pending
                self._commit_events.append(self._event_payload(
                    status="rejected", reason="superseded", pending=old,
                    requested=(old.vx, old.vy, old.yaw_rate),
                    applied=None, new_commit=False))
            self._pending = _PendingCommand(
                vx=float(vx), vy=float(vy), yaw_rate=float(yaw_rate),
                command_id=command_id, seq=int(seq),
                session_epoch=int(session_epoch),
                generation=int(generation), deadline=deadline,
                receipt=receipt, should_abort=should_abort,
                staged_wall=time.monotonic(), staged_sim=self.sim_time_s)

    def stop(self) -> None:
        """Stage a zero target; close any accepted-but-uncommitted command.

        The discarded command keeps its identity and receives exactly one
        terminal ``rejected`` (``stopped_before_commit``) event.  The zero
        target itself is committed by the physics owner on the next step.
        """
        with self._lock:
            pending, self._pending = self._pending, None
            self.stop_requests += 1
            if pending is not None:
                self._commit_events.append(self._event_payload(
                    status="rejected", reason="stopped_before_commit",
                    pending=pending,
                    requested=(pending.vx, pending.vy, pending.yaw_rate),
                    applied=None, new_commit=False))
            self._stop_pending = True
            self._rest_since_sim = None

    @property
    def pending_present(self) -> bool:
        with self._lock:
            return self._pending is not None

    def zero_snapshot(self) -> dict[str, Any]:
        """Backend state needed by zero confirmation, under one backend lock.

        The server core calls this *before* taking its ``state_lock`` so the
        documented lock order (backend lock -> state lock) is never inverted.
        """
        with self._lock:
            return {
                "command_target": tuple(self.command_target),
                "pending_present": self._pending is not None,
                "zero_commit_stop_request": int(
                    self.zero_commit_stop_request),
                "stop_requests": int(self.stop_requests),
                "sim_time_s": float(self.sim_time_s),
                "faulted": bool(self.faulted),
            }

    # -- sole physics step (Isaac API effects only here) --------------

    def advance(self, dt: float) -> float:
        self._assert_owner()
        with self._lock:
            if self.faulted:
                raise NativeEnvError(self.fault_error or "native backend faulted")
            if self._obs is None:
                raise NativeEnvError("advance() before reset()")
            requested, applied, status, ok = self._commit_locked()
            self._last_requested = requested
            self._last_applied = applied
            self._last_commit_status = status
            self._last_commit_ok = ok
        try:
            # Refresh the observation so the committed command is seen by this
            # policy step (no one-step command lag).
            self._obs = self.env.observation_manager.compute()
            # Record the complete actor observation exactly as the policy
            # receives it.  This is additive telemetry; it lets the native
            # and DimOS runs compare the full 48-value vector instead of only
            # the velocity_commands slice.
            try:
                policy_obs = self._obs.get("policy")
                self._last_policy_observation = (
                    _row(policy_obs) if policy_obs is not None else None)
            except Exception:
                self._last_policy_observation = None
            # Record the command term the policy observation is generated
            # from, before the policy acts.  This distinguishes the actual
            # policy input from an ACK or a backend target.
            try:
                self._last_policy_commands = _row(
                    self.command_term.command)
            except Exception:
                self._last_policy_commands = None
            try:
                self._last_command_time_left_s = float(
                    self.env.command_manager.time_left[0])
            except Exception:
                self._last_command_time_left_s = None
            try:
                self._last_command_standing = bool(
                    self.command_term.is_standing_env[0])
            except Exception:
                self._last_command_standing = None
            with torch.inference_mode():
                actions = self.policy(self._obs["policy"])
                self._last_policy_actions = _row(actions)
                obs, _reward, terminated, truncated, _extras = self.env.step(actions)
        except Exception as exc:
            self._fault(f"native step failed: {exc}")
            raise NativeEnvError(str(exc)) from exc
        if bool(terminated.any()) or bool(truncated.any()):
            self._fault("episode terminated/truncated")
            raise NativeEnvError("episode terminated/truncated")
        self._obs = obs
        with self._lock:
            self._update_state()
            self._capture_front()
            self._capture_demo()
            self._append_step_record()
        return self.sim_time_s

    def _commit_locked(self) -> tuple[tuple[float, float, float],
                                      tuple[float, float, float],
                                      str, bool]:
        """Atomic execution-boundary commit; caller holds ``_lock``.

        A pending stop always wins: a command staged before a cancel is
        discarded (with exactly one terminal rejected event) and a command
        staged after a cancel (core rejection normally prevents this) is still
        not allowed to commit.  Every physical write produces one step-level
        commit event with identity and sim/wall/monotonic timestamps.
        """
        self._step_new_commit = False
        self._step_commit_event = None
        pending, self._pending = self._pending, None
        if self._stop_pending:
            self._stop_pending = False
            requested = ((pending.vx, pending.vy, pending.yaw_rate)
                         if pending is not None else (0.0, 0.0, 0.0))
            self._write_target(0.0, 0.0, 0.0)
            self._record_zero_commit(
                reason=("stopped_before_commit" if pending is not None
                        else "stop_zero"),
                pending=pending, requested=requested)
            if pending is not None:
                self._commit_events.append(self._event_payload(
                    status="rejected", reason="stopped_before_commit",
                    pending=pending, requested=requested, applied=None,
                    new_commit=False))
            return requested, (0.0, 0.0, 0.0), "stopped_before_commit", False
        if pending is None:
            return (0.0, 0.0, 0.0), self.command_target, "idle", True
        requested = (pending.vx, pending.vy, pending.yaw_rate)
        abort = False
        reason = "aborted_before_commit"
        if pending.should_abort is not None:
            try:
                abort = bool(pending.should_abort())
            except Exception as exc:
                self._fault(f"commit validation failed: {exc}")
                raise NativeEnvError(f"commit validation failed: {exc}") from exc
        # The core's should_abort() closure owns the TTL/lease/generation/
        # terminal check in the receiver's clock domain; re-checking the raw
        # deadline here with time.monotonic() would mix clock domains.
        if not abort and pending.deadline is not None and pending.should_abort is None:
            if time.monotonic() > pending.deadline:
                abort = True
                reason = "expired_before_commit"
        if abort:
            self._write_target(0.0, 0.0, 0.0)
            self._record_zero_commit(reason=reason, pending=pending,
                                     requested=requested)
            self._commit_events.append(self._event_payload(
                status="rejected", reason=reason, pending=pending,
                requested=requested, applied=None, new_commit=False))
            return requested, (0.0, 0.0, 0.0), reason, False
        self._write_target(*requested)
        self.command_target = requested
        applied = requested
        if requested == (0.0, 0.0, 0.0):
            self.zero_dispatches += 1
            self._rest_since_sim = self.sim_time_s
        else:
            self.nonzero_dispatches += 1
            self.nonzero_effect_times.append(time.monotonic())
            self.nonzero_effect_sim_times.append(self.sim_time_s)
            self._rest_since_sim = None
        event = self._event_payload(
            status="applied", reason="", pending=pending,
            requested=requested, applied=applied, new_commit=True)
        self._record_step_commit(event)
        self._commit_events.append(event)
        return requested, applied, "applied", True

    def _event_payload(self, *, status: str, reason: str,
                       pending: _PendingCommand | None,
                       requested: tuple[float, float, float],
                       applied: tuple[float, float, float] | None,
                       new_commit: bool) -> dict[str, Any]:
        """One terminal/commit event with full identity and clocks."""
        return {
            "status": status, "reason": reason,
            "command_id": pending.command_id if pending is not None else "",
            "seq": pending.seq if pending is not None else 0,
            "session_epoch": (pending.session_epoch
                              if pending is not None else 0),
            "generation": pending.generation if pending is not None else 0,
            "requested_command": list(requested),
            "applied_command": (list(applied) if applied is not None else None),
            "deadline": pending.deadline if pending is not None else None,
            "receipt": pending.receipt if pending is not None else None,
            "commit_sim_time_s": float(self.sim_time_s),
            "commit_wall_s": time.time(),
            "commit_monotonic_s": time.monotonic(),
            "new_commit": bool(new_commit),
        }

    def _record_step_commit(self, event: dict[str, Any]) -> None:
        self._step_new_commit = True
        self._step_commit_event = event
        self._last_commit_event = event
        self._last_commit_status = event["status"]
        self._last_commit_ok = event["status"] == "applied"

    def _record_zero_commit(self, *, reason: str,
                            pending: _PendingCommand | None,
                            requested: tuple[float, float, float]) -> None:
        self.command_target = (0.0, 0.0, 0.0)
        self.zero_commit_stop_request = self.stop_requests
        self.last_zero_commit_wall = time.monotonic()
        self.last_zero_commit_sim = self.sim_time_s
        self.zero_dispatches += 1
        self._rest_since_sim = self.sim_time_s
        event = self._event_payload(
            status="zero_committed", reason=reason, pending=pending,
            requested=requested, applied=(0.0, 0.0, 0.0), new_commit=True)
        self._record_step_commit(event)

    def _write_target(self, vx: float, vy: float, yaw_rate: float) -> None:
        """Isaac tensor write; only called on the physics-owner thread."""
        self._assert_owner()
        command = self.command_term.vel_command_b
        command[:, 0] = float(vx)
        command[:, 1] = float(vy)
        command[:, 2] = float(yaw_rate)

    # -- observation helpers ------------------------------------------

    def rgb_mode(self) -> dict[str, Any]:
        return {"width": self.rgb_width, "height": self.rgb_height,
                "encoding": "raw_rgb8"}

    def calibration(self) -> dict[str, Any]:
        if self._calibration is None:
            self._refresh_calibration()
        assert self._calibration is not None
        return dict(self._calibration)

    @property
    def calibration_source(self) -> str:
        return self._calibration_source

    @property
    def capture_ready(self) -> bool:
        """At least one actual front frame has been captured."""
        with self._lock:
            return self._rgb is not None

    @property
    def capture_failures(self) -> int:
        with self._lock:
            return self._capture_failures

    @property
    def demo_frame_count(self) -> int:
        with self._lock:
            return self._demo_frames

    @property
    def demo_failures(self) -> int:
        with self._lock:
            return self._demo_failures

    def rgb_frame(self) -> bytes | None:
        snapshot = self.rgb_snapshot()
        return None if snapshot is None else snapshot["raw"]

    def rgb_snapshot(self) -> dict[str, Any] | None:
        """Latest front-camera frame with its actual capture identity."""
        with self._lock:
            if self._rgb is None or self._capture_sim_s is None:
                return None
            age = max(self.sim_time_s - self._capture_sim_s, 0.0)
            if age > self.capture_stale_s:
                return None
            return {
                "raw": self._rgb,
                "width": self.rgb_width,
                "height": self.rgb_height,
                "seq": self._capture_seq,
                "sha256": self._rgb_sha256,
                "capture_wall_s": self._capture_wall_s,
                "capture_sim_s": self._capture_sim_s,
                "stale_s": age,
            }

    def camera_tf(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._camera_tf]

    def camera_mount(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._camera_mount)

    @property
    def observed_rest(self) -> bool:
        with self._lock:
            return self._observed_rest_locked()

    def _observed_rest_locked(self) -> bool:
        if self.faulted or self._pending is not None or self._stop_pending:
            return False
        if any(value != 0.0 for value in self.command_target):
            return False
        if self._rgb is None or self._capture_sim_s is None:
            return False
        if self.sim_time_s - self._capture_sim_s > self.capture_stale_s:
            return False
        if self._rest_since_sim is None:
            return False
        return (self.sim_time_s - self._rest_since_sim) >= self.rest_window_s

    def take_commit_events(self) -> list[dict[str, Any]]:
        with self._lock:
            events, self._commit_events = self._commit_events, []
            return events

    # -- capture / state ----------------------------------------------

    def _capture_front(self) -> None:
        output = getattr(getattr(self.camera, "data", None), "output", None)
        rgb = output.get("rgb") if isinstance(output, dict) else None
        if rgb is None:
            self._capture_failures += 1
            return
        array = rgb[0, ..., :3].detach().cpu().numpy().astype(np.uint8)
        if array.shape[:2] != (self.rgb_height, self.rgb_width):
            raise NativeEnvError(
                f"front camera frame {array.shape[:2]} does not match "
                f"{self.rgb_width}x{self.rgb_height}")
        self._rgb = array.tobytes()
        self._rgb_sha256 = hashlib.sha256(self._rgb).hexdigest()
        self._capture_seq += 1
        self._capture_wall_s = time.time()
        self._capture_sim_s = self.sim_time_s
        if self._calibration is None:
            self._refresh_calibration()

    def _capture_demo(self) -> None:
        if self.demo_camera is None or self.demo_frame_callback is None:
            return
        self._demo_step += 1
        if self._demo_step % self.demo_every != 0:
            return
        output = getattr(getattr(self.demo_camera, "data", None), "output", None)
        rgb = output.get("rgb") if isinstance(output, dict) else None
        if rgb is None:
            self._demo_failures += 1
            return
        array = rgb[0, ..., :3].detach().cpu().numpy().astype(np.uint8)
        try:
            self.demo_frame_callback(array, self.sim_time_s, time.time())
            self._demo_frames += 1
        except Exception:
            self._demo_failures += 1

    def _refresh_calibration(self) -> None:
        data = getattr(self.camera, "data", None)
        matrices = getattr(data, "intrinsic_matrices", None)
        if matrices is None:
            raise NativeEnvError(
                "Isaac camera did not expose intrinsic_matrices; refusing to "
                "publish hand-entered calibration")
        matrix = matrices[0].detach().cpu().numpy()
        fx, fy = float(matrix[0, 0]), float(matrix[1, 1])
        cx, cy = float(matrix[0, 2]), float(matrix[1, 2])
        if not all(math.isfinite(value) for value in (fx, fy, cx, cy)):
            raise NativeEnvError("Isaac camera intrinsics are not finite")
        calibration = protocol.make_calibration(
            self.rgb_width, self.rgb_height, fx=fx, fy=fy, cx=cx, cy=cy)
        calibration["K"] = [float(value) for value in matrix.reshape(-1)]
        calibration["P"] = [fx, 0.0, cx, 0.0,
                            0.0, fy, cy, 0.0,
                            0.0, 0.0, 1.0, 0.0]
        self._calibration = calibration
        self._calibration_source = "isaac_camera_data"

    def _update_camera_tf(self) -> None:
        """Freeze base_link -> front_camera_optical from Isaac world poses.

        The mount is mechanically fixed.  Sampling camera and root poses at
        different points of a moving step would add a fake per-step drift, so
        the first valid stationary sample is captured once and reused.
        """
        if self._mount_locked:
            return
        try:
            cam_pos = self.camera.data.pos_w[0].detach().cpu().numpy()
            cam_quat_t = self.camera.data.quat_w_ros[0].detach().cpu().numpy()
            base_pos = self.robot.data.root_pos_w[0].detach().cpu().numpy()
            base_quat_t = self.robot.data.root_quat_w[0].detach().cpu().numpy()
        except Exception as exc:
            raise NativeEnvError(
                f"cannot read actual camera/robot pose for TF: {exc}") from exc
        if not (np.all(np.isfinite(cam_pos)) and np.any(cam_pos)
                and np.all(np.isfinite(base_pos)) and np.any(base_pos)):
            return  # sensor pose not initialized yet; defer to the next step
        cam_quat = tuple(float(v) for v in cam_quat_t)
        base_quat = tuple(float(v) for v in base_quat_t)
        inv_base = _quat_inv(base_quat)
        offset = _quat_rotate(inv_base, tuple(float(v) for v in
                                             (cam_pos - base_pos)))
        rel_quat = _quat_mul(inv_base, cam_quat)
        axis_base = _quat_rotate(rel_quat, (0.0, 0.0, 1.0))
        if (math.sqrt(sum(v * v for v in offset)) > 2.0
                or axis_base[0] < 0.5):
            return  # implausible sample; do not publish a fake mount
        self._camera_tf = [{
            "frame_id": "base_link",
            "child_frame_id": "front_camera_optical",
            "translation": list(offset),
            "rotation": [rel_quat[1], rel_quat[2], rel_quat[3], rel_quat[0]],
            "ts": self.sim_time_s,
        }]
        self._camera_mount = {
            "translation_base": list(offset),
            "rotation_wxyz_base": list(rel_quat),
            "optical_axis_base": list(axis_base),
            "source": "isaac_camera_world_pose_frozen",
            "sim_time_s": self.sim_time_s,
        }
        self._mount_locked = True

    def _update_state(self) -> None:
        pos = self.robot.data.root_pos_w[0]
        quat = self.robot.data.root_quat_w[0]
        w, x, y, z = (float(quat[0]), float(quat[1]), float(quat[2]),
                      float(quat[3]))
        yaw = math.atan2(2.0 * (w * z + x * y),
                         1.0 - 2.0 * (y * y + z * z))
        lin = self.robot.data.root_lin_vel_b[0]
        ang = self.robot.data.root_ang_vel_b[0]
        self.position = (float(pos[0]), float(pos[1]), float(pos[2]))
        self.orientation_wxyz = (w, x, y, z)
        self.pose = (self.position[0], self.position[1], yaw)
        self.measured_twist_body = (float(lin[0]), float(lin[1]), float(lin[2]),
                                    float(ang[0]), float(ang[1]), float(ang[2]))
        self.velocity = (float(lin[0]), float(lin[1]), float(ang[2]))
        self.sim_time_s = float(self.env.sim.current_time)
        if not any(value != 0.0 for value in self.command_target):
            if self._rest_since_sim is None:
                self._rest_since_sim = self.sim_time_s
            if (abs(self.velocity[0]) > self.rest_linear_mps
                    or abs(self.velocity[1]) > self.rest_linear_mps
                    or abs(self.velocity[2]) > self.rest_angular_radps):
                self._rest_since_sim = self.sim_time_s
        self._update_camera_tf()

    def _body_contact(self, body_name: str) -> bool | None:
        """Measured contact flag for one body, if the asset exposes it."""
        names = list(getattr(self.robot, "body_names", []) or [])
        forces = _vector(self.robot.data, "net_contact_forces")
        if body_name not in names or forces is None:
            return None
        index = names.index(body_name)
        if len(forces) < (index + 1) * 3:
            return None
        vector = forces[index * 3:(index + 1) * 3]
        return math.sqrt(sum(value * value for value in vector)) > 1.0

    def _append_step_record(self) -> None:
        joints = _vector(self.robot.data, "joint_pos")
        joint_vel = _vector(self.robot.data, "joint_vel")
        try:
            joint_target = _row(
                self.env.action_manager.get_term(
                    "joint_pos").processed_actions)
        except Exception:
            joint_target = None
        event = self._step_commit_event
        self.step_records.append({
            "step_index": self.step_index,
            "sim_time_s": self.sim_time_s,
            "wall_time_s": time.time(),
            "wall_monotonic_s": time.monotonic(),
            "position": list(self.position),
            "orientation_wxyz": list(self.orientation_wxyz),
            "yaw": self.pose[2],
            "height_m": float(self.position[2]),
            "roll_rad": _roll_pitch(self.orientation_wxyz)[0],
            "pitch_rad": _roll_pitch(self.orientation_wxyz)[1],
            "measured_twist_body": list(self.measured_twist_body),
            "measured_velocity_planar": list(self.velocity),
            "joint_positions": joints,
            "joint_position_target": joint_target,
            "joint_velocities": joint_vel,
            "joint_names": list(getattr(self.robot, "joint_names", []) or []),
            "requested_command": list(self._last_requested),
            "applied_command": list(self._last_applied),
            "commit_status": self._last_commit_status,
            "new_commit": bool(self._step_new_commit),
            "commit_event": event,
            "last_commit_event": self._last_commit_event,
            "commit_command_id": event["command_id"] if event else None,
            "commit_seq": event["seq"] if event else None,
            "commit_session_epoch": (event["session_epoch"] if event
                                     else None),
            "commit_generation": event["generation"] if event else None,
            "commit_sim_time_s": (event["commit_sim_time_s"] if event
                                  else None),
            "commit_wall_time_s": (event["commit_wall_s"] if event else None),
            "commit_monotonic_s": (event["commit_monotonic_s"] if event
                                   else None),
            "commit_reason": event["reason"] if event else None,
            "observed_rest": self._observed_rest_locked(),
            "camera_seq": self._capture_seq,
            "camera_capture_wall_s": self._capture_wall_s,
            "camera_capture_sim_s": self._capture_sim_s,
            "camera_sha256": self._rgb_sha256,
            "policy_velocity_commands": self._last_policy_commands,
            "policy_observation": self._last_policy_observation,
            "policy_observation_dim": (
                len(self._last_policy_observation)
                if self._last_policy_observation is not None else None),
            "backend_command_target": list(self.command_target),
            "command_term_time_left_s": self._last_command_time_left_s,
            "command_term_standing": self._last_command_standing,
            "policy_actions": self._last_policy_actions,
            "foot_contact_forces": (
                _vector(self.robot.data, "net_contact_forces")
                or _vector(self.robot.data, "contact_forces")),
            "base_contact": self._body_contact("base"),
        })
        self.step_index += 1
        self._step_commit_event = None
        self._step_new_commit = False

    def write_step_records(self, path: str) -> int:
        import json
        with open(path, "w", encoding="utf-8") as handle:
            for record in self.step_records:
                handle.write(json.dumps(record) + "\n")
        return len(self.step_records)

    def _fault(self, message: str) -> None:
        with self._lock:
            pending, self._pending = self._pending, None
            self.faulted = True
            self.fault_error = message
            if pending is not None:
                self._commit_events.append(self._event_payload(
                    status="rejected", reason="backend_faulted",
                    pending=pending,
                    requested=(pending.vx, pending.vy, pending.yaw_rate),
                    applied=None, new_commit=False))


def _row(value: Any) -> list[float] | None:
    """Flatten the first batch row of a tensor/array for JSON telemetry."""
    try:
        array = value[0].detach().cpu().reshape(-1).numpy()
    except Exception:
        return None
    return [float(item) for item in array]


def _roll_pitch(quat_wxyz: tuple[float, float, float, float]) -> tuple[float, float]:
    w, x, y, z = quat_wxyz
    roll = math.atan2(2.0 * (w * x + y * z),
                      1.0 - 2.0 * (x * x + y * y))
    pitch = math.asin(max(-1.0, min(1.0,
        2.0 * (w * y - z * x))))
    return float(roll), float(pitch)


def _vector(data: Any, name: str) -> list[float] | None:
    value = getattr(data, name, None)
    if value is None:
        return None
    try:
        array = value[0].detach().cpu().reshape(-1).numpy()
    except Exception:
        return None
    return [float(item) for item in array]
