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

"""Opt-in simulator-only combined-axis arc-turn diagnostic executor.

This executor is intentionally separate from `IsaacSingleAxisExecutor` and is
only usable with an explicit connection/server combined-axis opt-in.  It
commands a small forward velocity together with a yaw rate, measures the
attached translation, and never claims an arc as an in-place turn.

Default protocol and server behavior remains single-axis; nothing here is
enabled unless both ends negotiated `combined_axis`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
import math
import time
from typing import Any, Protocol

from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.navigation.experimental.vln_execution_adapter import (
    ExecutionStatus,
    VlnActionRequest,
    VlnActionResult,
)
from dimos.simulation.isaac_go2 import protocol as isaac_protocol

_TURN_DEG = (15.0, 30.0, 45.0)


class ArcTurnSurface(Protocol):
    config: Any
    _latest_odom: Any
    tele_cmd_vel: Any

    def get_sim_time(self) -> float | None: ...

    def get_status(self) -> dict[str, Any] | None: ...


@dataclass
class IsaacArcTurnConfig:
    forward_v: float = 0.05
    max_w: float = 0.25
    min_w: float = 0.08
    kp_yaw: float = 2.0
    done_deg: float = 2.0
    control_hz: float = 10.0
    max_wall_timeout_s: float = 60.0
    max_translation_m: float = 0.60
    stuck_sim_s: float = 1.5
    turn_segment_deg: float = 15.0
    turn_segment_rest_timeout_s: float = 8.0
    final_rest_timeout_s: float = 5.0
    require_rest: bool = True

    def validate(self) -> None:
        if not (0.0 < self.forward_v <= 0.20):
            raise ValueError("arc forward_v must be in (0, 0.20]")
        if not (0.0 < self.max_w <= isaac_protocol.MAX_ABS_VEL):
            raise ValueError("arc max_w exceeds the Isaac per-axis cap")
        if not (0.0 < self.min_w <= self.max_w):
            raise ValueError("arc min_w must be <= max_w")
        if self.control_hz <= 0.0 or self.max_wall_timeout_s <= 0.0:
            raise ValueError("arc timing config must be positive")
        if self.final_rest_timeout_s <= 0.0:
            raise ValueError("arc final rest timeout must be positive")
        if self.turn_segment_deg <= 0.0:
            raise ValueError("arc turn segment must be positive")


@dataclass(frozen=True)
class _Pose:
    x: float
    y: float
    yaw_deg: float


def _pose(pose: Any) -> _Pose | None:
    if pose is None:
        return None
    try:
        return _Pose(
            float(pose.position.x), float(pose.position.y),
            math.degrees(float(pose.orientation.to_euler().yaw)))
    except Exception:
        return None


def _wrap(value: float) -> float:
    return (value + 180.0) % 360.0 - 180.0


class IsaacArcTurnExecutor:
    """Combined vx+wz turn; simulator-only and explicitly opted in."""

    def __init__(self, surface: ArcTurnSurface,
                 config: IsaacArcTurnConfig | None = None,
                 *, wall_clock: Callable[[], float] = time.monotonic,
                 wall_time: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._surface = surface
        self._cfg = config or IsaacArcTurnConfig()
        self._cfg.validate()
        self._wall_clock = wall_clock
        self._wall_time = wall_time
        self._sleep = sleep

    def _status(self) -> dict[str, Any] | None:
        getter = getattr(self._surface, "get_status", None)
        try:
            value = getter() if getter is not None else None
        except Exception:
            value = None
        return value if isinstance(value, dict) else None

    def _sim(self) -> float | None:
        getter = getattr(self._surface, "get_sim_time", None)
        try:
            value = getter() if getter is not None else None
        except Exception:
            value = None
        return None if value is None else float(value)

    def _rest_confirmed(self) -> bool:
        status = self._status()
        return bool(status is not None
                    and status.get("last_observed_rest") is True)

    def _publish(self, vx: float, wz: float,
                 diagnostics: dict[str, Any]) -> None:
        if not (math.isfinite(vx) and math.isfinite(wz)):
            raise ValueError("non-finite arc command")
        if abs(vx) > 0.20 or abs(wz) > isaac_protocol.MAX_ABS_VEL:
            raise ValueError("arc command exceeds the per-axis cap")
        twist = Twist(linear=Vector3(vx, 0.0, 0.0),
                      angular=Vector3(0.0, 0.0, wz))
        diagnostics["attempts"].append({
            "wall_time_s": self._wall_time(),
            "sim_time_s": self._sim(),
            "vx": vx, "vy": 0.0, "yaw_rate": wz,
            "combined_axis_opt_in": True,
        })
        diagnostics.setdefault("first_nonzero_wall", self._wall_time())
        self._surface.tele_cmd_vel.publish(twist)
        status = self._status()
        if status is not None:
            for ack in status.get("ack_history", []) or []:
                key = (ack.get("command_id"), ack.get("status"),
                       ack.get("receipt_monotonic_ns"))
                if key in diagnostics["_ack_keys"]:
                    continue
                diagnostics["_ack_keys"].add(key)
                diagnostics["acks"].append(ack)
                if ack.get("status") in ("accepted", "applied"):
                    diagnostics["acknowledged"] = True

    def execute(self, req: VlnActionRequest) -> VlnActionResult:
        t0 = self._wall_time()
        result = VlnActionResult(
            status=ExecutionStatus.EXECUTION_ERROR,
            commanded_action={
                "action_id": req.action_id,
                "action_magnitude": req.action_magnitude,
                "action_unit": req.action_unit,
            },
            run_id=req.run_id, turn_id=req.turn_id,
            action_id=req.action_id, action_index=req.action_index,
        )
        diagnostics: dict[str, Any] = {
            "engine": "isaac_arc_turn_v1",
            "combined_axis_opt_in": True,
            "config": asdict(self._cfg),
            "attempts": [], "acks": [], "_ack_keys": set(),
            "acknowledged": False, "errors": [],
            "start_sim_time_s": None, "end_sim_time_s": None,
        }
        result.diagnostics = diagnostics
        try:
            self._run(req, result, diagnostics, t0)
        except Exception as exc:
            result.status = ExecutionStatus.EXECUTION_ERROR
            result.failure_reason = f"arc_executor: {type(exc).__name__}: {exc}"
            result.outcome_reason = "execution_error"
            diagnostics["errors"].append(result.failure_reason)
            try:
                self._surface.tele_cmd_vel.publish(Twist.zero())
            except Exception:
                pass
        finally:
            result.duration_s = self._wall_time() - t0
            diagnostics["duration_s"] = result.duration_s
            diagnostics["end_sim_time_s"] = self._sim()
            diagnostics["attempts"] = diagnostics["attempts"][-300:]
            diagnostics["acks"] = diagnostics["acks"][-200:]
            diagnostics.pop("_ack_keys", None)
            end = _pose(getattr(self._surface, "_latest_odom", None))
            if end is not None:
                result.end_pose = {"x": end.x, "y": end.y,
                                   "yaw_deg": end.yaw_deg}
                start = result.start_pose
                if start is not None:
                    fwd, lateral = self._project(start, end)
                    result.forward_progress_m = round(fwd, 4)
                    result.lateral_offset_m = round(lateral, 4)
                    result.heading_drift_deg = round(_wrap(
                        end.yaw_deg - start["yaw_deg"]), 2)
                    result.position_error_m = round(
                        abs(result.heading_error_deg or 0.0), 2)
                    diagnostics["arc_translation_m"] = round(
                        math.hypot(end.x - start["x"], end.y - start["y"]), 4)
        return result

    @staticmethod
    def _project(start: dict[str, Any], end: _Pose) -> tuple[float, float]:
        dx = end.x - float(start["x"])
        dy = end.y - float(start["y"])
        yaw = math.radians(float(start["yaw_deg"]))
        return (dx * math.cos(yaw) + dy * math.sin(yaw),
                -dx * math.sin(yaw) + dy * math.cos(yaw))

    def _run(self, req: VlnActionRequest, result: VlnActionResult,
             diagnostics: dict[str, Any], t0: float) -> None:
        if req.cancel is not None and req.cancel.is_set():
            result.status = ExecutionStatus.CANCELLED
            result.cancelled = True
            result.failure_reason = "cancelled before start"
            result.outcome_reason = "cancelled"
            return
        start = _pose(getattr(self._surface, "_latest_odom", None))
        if start is None:
            result.failure_reason = "no odometry"
            result.outcome_reason = "odom_lost"
            return
        result.start_pose = {"x": start.x, "y": start.y,
                             "yaw_deg": start.yaw_deg}
        if req.action_id not in (2, 3) or req.action_unit != "deg" or \
                float(req.action_magnitude) not in _TURN_DEG:
            result.failure_reason = "unsupported arc-turn action"
            result.outcome_reason = "action_rejected"
            return
        signed = (float(req.action_magnitude) if req.action_id == 2
                  else -float(req.action_magnitude))
        direction = 1.0 if signed >= 0 else -1.0
        segment_count = max(1, math.ceil(
            abs(signed) / self._cfg.turn_segment_deg))
        segment_index = 0
        segment_target = start.yaw_deg + direction * min(
            self._cfg.turn_segment_deg, abs(signed))
        diagnostics["start_sim_time_s"] = self._sim()
        start_wall = self._wall_clock()
        deadline = start_wall + self._cfg.max_wall_timeout_s
        if req.deadline_monotonic is not None:
            deadline = min(deadline, float(req.deadline_monotonic))
        last_progress_yaw = start.yaw_deg
        last_progress_time = self._sim()
        path_length = 0.0
        last_path_pose = start
        diagnostics["path_length_m"] = 0.0
        while True:
            if req.cancel is not None and req.cancel.is_set():
                self._surface.tele_cmd_vel.publish(Twist.zero())
                result.status = ExecutionStatus.CANCELLED
                result.cancelled = True
                result.failure_reason = "cancelled"
                result.outcome_reason = "cancelled"
                return
            now = self._wall_clock()
            if now >= deadline:
                self._surface.tele_cmd_vel.publish(Twist.zero())
                result.status = ExecutionStatus.TIMEOUT
                result.failure_reason = "arc-turn wall timeout"
                result.outcome_reason = "timeout"
                return
            pose = _pose(getattr(self._surface, "_latest_odom", None))
            if pose is None:
                self._surface.tele_cmd_vel.publish(Twist.zero())
                result.failure_reason = "odometry lost during arc turn"
                result.outcome_reason = "odom_lost"
                return
            path_length += math.hypot(pose.x - last_path_pose.x,
                                      pose.y - last_path_pose.y)
            last_path_pose = pose
            diagnostics["path_length_m"] = round(path_length, 4)
            error = _wrap(segment_target - pose.yaw_deg)
            if abs(error) <= self._cfg.done_deg:
                self._surface.tele_cmd_vel.publish(Twist.zero())
                if segment_index + 1 >= segment_count:
                    # Finish by measuring the settled pose.  A completed yaw
                    # command is not enough: the final angle must still be
                    # within tolerance, the translation must stay within the
                    # predeclared bound, and measured rest must be confirmed.
                    settle_deadline = min(
                        self._wall_clock() + self._cfg.final_rest_timeout_s,
                        deadline)
                    rest_confirmed = False
                    while self._wall_clock() < settle_deadline:
                        if self._rest_confirmed():
                            rest_confirmed = True
                            break
                        self._sleep(1.0 / self._cfg.control_hz)
                    settled = _pose(getattr(
                        self._surface, "_latest_odom", None)) or pose
                    final_yaw_error = _wrap(
                        start.yaw_deg + signed - settled.yaw_deg)
                    final_translation = math.hypot(
                        settled.x - start.x, settled.y - start.y)
                    diagnostics["final_yaw_error_deg"] = round(
                        final_yaw_error, 3)
                    diagnostics["final_rest_confirmed"] = rest_confirmed
                    diagnostics["arc_translation_m"] = round(
                        final_translation, 4)
                    if self._cfg.require_rest and not rest_confirmed:
                        result.status = ExecutionStatus.BLOCKED
                        result.failure_reason = (
                            "final arc rest was not confirmed")
                        result.outcome_reason = "rest_not_confirmed"
                        return
                    if abs(final_yaw_error) > self._cfg.done_deg:
                        result.status = ExecutionStatus.BLOCKED
                        result.failure_reason = (
                            f"final arc yaw error {final_yaw_error:.2f} deg "
                            f"exceeds {self._cfg.done_deg:.2f} deg")
                        result.outcome_reason = "final_yaw_not_confirmed"
                        return
                    if final_translation > self._cfg.max_translation_m:
                        result.status = ExecutionStatus.BLOCKED
                        result.failure_reason = (
                            f"final arc translation {final_translation:.3f} m "
                            f"exceeds {self._cfg.max_translation_m:.3f} m")
                        result.outcome_reason = "arc_translation_exceeded"
                        return
                    result.status = ExecutionStatus.COMPLETED
                    result.outcome_reason = "arc_turn_done"
                    result.heading_error_deg = round(final_yaw_error, 2)
                    result.heading_drift_deg = round(_wrap(
                        settled.yaw_deg - start.yaw_deg), 2)
                    diagnostics["in_place_turn_validated"] = False
                    diagnostics["arc_turn_pass"] = True
                    return
                # Confirm measured rest before the next 15-degree segment;
                # a fixed sleep is not enough for this diagnostic.
                rest_deadline = min(
                    now + self._cfg.turn_segment_rest_timeout_s, deadline)
                rest_ok = False
                while self._wall_clock() < rest_deadline:
                    st = self._status()
                    if st is not None and st.get("last_observed_rest") is True:
                        rest_ok = True
                        break
                    self._sleep(1.0 / self._cfg.control_hz)
                if not rest_ok:
                    result.status = ExecutionStatus.BLOCKED
                    result.failure_reason = "arc segment rest not confirmed"
                    result.outcome_reason = "rest_not_confirmed"
                    return
                segment_index += 1
                segment_target = _wrap(start.yaw_deg + direction * min(
                    self._cfg.turn_segment_deg * (segment_index + 1),
                    abs(signed)))
                last_progress_yaw = pose.yaw_deg
                last_progress_time = self._sim()
                diagnostics["arc_segments_completed"] = segment_index
                continue
            pre_translation = math.hypot(pose.x - start.x, pose.y - start.y)
            if pre_translation > self._cfg.max_translation_m:
                self._surface.tele_cmd_vel.publish(Twist.zero())
                result.status = ExecutionStatus.BLOCKED
                result.failure_reason = (
                    f"arc translation {pre_translation:.3f} m exceeds "
                    f"{self._cfg.max_translation_m:.3f} m before command")
                result.outcome_reason = "arc_translation_exceeded"
                diagnostics["arc_translation_m"] = round(pre_translation, 4)
                return
            vx = self._cfg.forward_v
            wz = max(-self._cfg.max_w, min(self._cfg.max_w,
                                           self._cfg.kp_yaw *
                                           math.radians(error)))
            if abs(wz) < self._cfg.min_w:
                wz = math.copysign(self._cfg.min_w, wz)
            self._publish(vx, wz, diagnostics)
            now_sim = self._sim()
            if (not diagnostics["acknowledged"]
                    and self._wall_time() -
                    float(diagnostics.get("first_nonzero_wall", now)) > 1.0):
                self._surface.tele_cmd_vel.publish(Twist.zero())
                result.status = ExecutionStatus.EXECUTION_ERROR
                result.failure_reason = "no accepted/applied arc command ACK"
                result.outcome_reason = "command_not_accepted"
                return
            if abs(_wrap(pose.yaw_deg - last_progress_yaw)) >= 2.0:
                last_progress_yaw = pose.yaw_deg
                last_progress_time = now_sim
            elif now_sim is not None and last_progress_time is not None and \
                    now_sim - last_progress_time > self._cfg.stuck_sim_s:
                self._surface.tele_cmd_vel.publish(Twist.zero())
                result.status = ExecutionStatus.BLOCKED
                result.failure_reason = "arc-turn: no measured yaw progress"
                result.outcome_reason = "stuck"
                return
            translation = math.hypot(pose.x - start.x, pose.y - start.y)
            if translation > self._cfg.max_translation_m:
                self._surface.tele_cmd_vel.publish(Twist.zero())
                result.status = ExecutionStatus.BLOCKED
                result.failure_reason = (
                    f"arc translation {translation:.3f} m exceeds "
                    f"{self._cfg.max_translation_m:.3f} m")
                result.outcome_reason = "arc_translation_exceeded"
                diagnostics["arc_translation_m"] = round(translation, 4)
                return
            self._sleep(max(0.0, 1.0 / self._cfg.control_hz -
                            (self._wall_clock() - now)))


class HybridIsaacActionExecutor:
    """Use single-axis forward/stop and opt-in combined-axis turns.

    This is the P2-CONTINUE D wiring: every command still passes the same
    connection/server authority, TTL, watchdog and per-axis caps.  Turn
    results explicitly carry `in_place_turn_validated=False`.
    """

    def __init__(self, single_axis: Any, arc: IsaacArcTurnExecutor) -> None:
        self._single = single_axis
        self._arc = arc

    def execute(self, request: VlnActionRequest) -> VlnActionResult:
        if int(request.action_id) in (2, 3) and \
                float(request.action_magnitude) > 15.0:
            return self._arc.execute(request)
        return self._single.execute(request)
