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

"""Opt-in Isaac single-axis micro-action executor (M3-02DE-P2).

Why this module exists
----------------------
The legacy `_pd_drive` is the accepted MuJoCo controller and is deliberately
left byte-for-byte unchanged.  It publishes linear.x and angular.z together
on every cycle.  That is legal on the MuJoCo transport, but the Isaac Go2
protocol (`dimos.isaac_go2/0.3.1`) accepts *single-axis* commands only and
caps every axis at ``MAX_ABS_VEL`` (0.5).  The P1 run used the legacy
controller with ``max_w=0.6`` and therefore never sent a legal turning
command; its forward commands were mostly rejected as combined-axis
commands before they reached the server.

This executor is the minimal, opt-in Isaac implementation:

* FORWARD: heading is corrected in bounded in-place turn phases; the
  forward phase publishes linear.x only (angular.z is exactly zero).
* TURN_LEFT / TURN_RIGHT: angular.z only (linear.x and linear.y are zero).
* STOP: zero twist.
* Every command is pre-validated against the same single-axis and
  ``MAX_ABS_VEL`` contract as the protocol; nothing is widened.
* Motion is judged from actual odometry, not from an ACK.
* Wall-clock safety is bounded; simulation time (when the surface exposes
  it) is used for progress/stuck decisions.  No watchdog/TTL/lease is
  disabled.

The module does not create a new motion channel: it publishes through the
surface's existing ``tele_cmd_vel`` publisher, which the existing
`IsaacGo2Connection` consumes as its ``cmd_vel`` input.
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

_EPS = 1e-9
_FORWARD_CM = (25.0, 50.0, 75.0)
_TURN_DEG = (15.0, 30.0, 45.0)


class IsaacMotionSurface(Protocol):
    """The small surface shared with the existing ActiveVLN runner.

    ``get_sim_time`` and ``get_status`` are optional; when present they are
    used for sim-clock progress and ACK diagnostics.  They never authorize
    motion.
    """

    config: Any
    _latest_odom: Any
    _running: Any
    tele_cmd_vel: Any


@dataclass
class IsaacMotionConfig:
    """Conservative defaults for the real Isaac Go2.

    ``max_v``/``max_w`` are capped at ``protocol.MAX_ABS_VEL``; a caller
    cannot widen the protocol through this config.
    """

    max_v: float = 0.25
    max_w: float = 0.25
    kp_trans: float = 2.0
    kp_yaw: float = 2.0
    min_v: float = 0.20
    min_w: float = 0.15
    done_m: float = 0.03
    done_deg: float = 2.0
    turn_segment_deg: float = 15.0
    turn_segment_done_deg: float = 1.5
    turn_segment_pause_sim_s: float = 0.5
    turn_segment_pause_wall_s: float = 1.5
    turn_segment_require_rest: bool = True
    turn_segment_rest_timeout_sim_s: float = 3.0
    turn_segment_rest_timeout_wall_s: float = 8.0
    heading_tolerance_deg: float = 5.0
    max_heading_correction_deg: float = 30.0
    control_hz: float = 10.0
    command_ttl_s: float = 0.5
    expected_rtf: float = 0.20
    min_wall_timeout_s: float = 10.0
    max_wall_timeout_s: float = 35.0
    wall_timeout_margin_s: float = 3.0
    sim_timeout_factor: float = 2.5
    sim_timeout_margin_s: float = 2.0
    stuck_sim_s: float = 1.5
    stuck_wall_s: float = 4.0
    stuck_m: float = 0.01
    stuck_deg: float = 2.0
    ack_grace_s: float = 1.0
    require_ack: bool = True

    def validate(self) -> None:
        for name in ("max_v", "max_w"):
            value = float(getattr(self, name))
            if not math.isfinite(value) or value <= 0.0:
                raise ValueError(f"{name} must be finite and positive")
            if value > isaac_protocol.MAX_ABS_VEL + _EPS:
                raise ValueError(
                    f"{name}={value} exceeds the Isaac protocol cap "
                    f"{isaac_protocol.MAX_ABS_VEL}; refusing to widen it")
        if self.control_hz <= 0.0:
            raise ValueError("control_hz must be positive")
        if self.command_ttl_s < isaac_protocol.MIN_TTL_S or \
                self.command_ttl_s > isaac_protocol.MAX_TTL_S:
            raise ValueError(
                f"command_ttl_s must be within "
                f"[{isaac_protocol.MIN_TTL_S}, {isaac_protocol.MAX_TTL_S}]")
        if self.done_m <= 0.0 or self.done_deg <= 0.0:
            raise ValueError("done thresholds must be positive")
        if self.turn_segment_deg <= 0.0 or                 self.turn_segment_done_deg <= 0.0:
            raise ValueError("turn segment thresholds must be positive")


@dataclass(frozen=True)
class _Pose2D:
    x: float
    y: float
    yaw_deg: float


def _wrap_deg(value: float) -> float:
    return (value + 180.0) % 360.0 - 180.0


def _pose_snapshot(pose: Any) -> _Pose2D | None:
    if pose is None:
        return None
    try:
        return _Pose2D(
            x=float(pose.position.x),
            y=float(pose.position.y),
            yaw_deg=math.degrees(float(pose.orientation.to_euler().yaw)),
        )
    except Exception:
        return None


def _project_forward(start: _Pose2D, current: _Pose2D) -> tuple[float, float]:
    """Return (forward progress on the start heading, signed lateral offset)."""
    dx = current.x - start.x
    dy = current.y - start.y
    yaw = math.radians(start.yaw_deg)
    return (
        dx * math.cos(yaw) + dy * math.sin(yaw),
        -dx * math.sin(yaw) + dy * math.cos(yaw),
    )


class IsaacSingleAxisExecutor:
    """Execute one strict ActiveVLN micro-action on the Isaac connection.

    The object is intentionally independent from `_pd_drive`: the legacy
    MuJoCo path keeps its behavior, while this opt-in path satisfies the
    Isaac protocol's single-axis contract.
    """

    def __init__(
        self,
        surface: IsaacMotionSurface,
        config: IsaacMotionConfig | None = None,
        *,
        wall_clock: Callable[[], float] = time.monotonic,
        wall_time: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._surface = surface
        self._cfg = config or IsaacMotionConfig()
        self._cfg.validate()
        self._wall_clock = wall_clock
        self._wall_time = wall_time
        self._sleep = sleep

    # -- command validation / publication ---------------------------------

    def _validate_command(self, vx: float, vy: float, wz: float) -> tuple[float, float, float]:
        """Clamp to the configured bounds and enforce Isaac's single axis."""
        if not all(math.isfinite(v) for v in (vx, vy, wz)):
            raise ValueError("non-finite velocity command")
        vx = max(-self._cfg.max_v, min(self._cfg.max_v, float(vx)))
        vy = max(-self._cfg.max_v, min(self._cfg.max_v, float(vy)))
        wz = max(-self._cfg.max_w, min(self._cfg.max_w, float(wz)))
        if abs(vx) < _EPS:
            vx = 0.0
        if abs(vy) < _EPS:
            vy = 0.0
        if abs(wz) < _EPS:
            wz = 0.0
        nonzero = sum(1 for value in (vx, vy, wz) if value != 0.0)
        if nonzero > 1:
            raise ValueError(
                f"Issac single-axis contract violated: {(vx, vy, wz)}")
        for name, value in (("vx", vx), ("vy", vy), ("wz", wz)):
            if abs(value) > isaac_protocol.MAX_ABS_VEL + _EPS:
                raise ValueError(
                    f"{name}={value} exceeds Isaac protocol cap "
                    f"{isaac_protocol.MAX_ABS_VEL}")
        return vx, vy, wz

    def _publish(self, vx: float, vy: float, wz: float, *, phase: str,
                 diagnostics: dict[str, Any]) -> None:
        vx, vy, wz = self._validate_command(vx, vy, wz)
        twist = Twist(
            linear=Vector3(vx, 0.0, 0.0),
            angular=Vector3(0.0, 0.0, wz),
        )
        attempt = {
            "wall_time_s": self._wall_time(),
            "monotonic_s": self._wall_clock(),
            "sim_time_s": self._sim_time(),
            "phase": phase,
            "vx": vx,
            "vy": vy,
            "yaw_rate": wz,
            "single_axis": True,
        }
        diagnostics["attempts"].append(attempt)
        if vx != 0.0 or vy != 0.0 or wz != 0.0:
            diagnostics["nonzero_attempts"] += 1
            if diagnostics["first_nonzero_monotonic"] is None:
                diagnostics["first_nonzero_monotonic"] = self._wall_clock()
        self._surface.tele_cmd_vel.publish(twist)
        self._poll_acks(diagnostics)

    def _publish_zero(self, diagnostics: dict[str, Any], *,
                      phase: str = "STOP") -> None:
        try:
            self._publish(0.0, 0.0, 0.0, phase=phase, diagnostics=diagnostics)
        except Exception as exc:
            diagnostics.setdefault("errors", []).append(
                f"zero_publish_failed: {type(exc).__name__}: {exc}")

    def _sim_time(self) -> float | None:
        getter = getattr(self._surface, "get_sim_time", None)
        if getter is None:
            return None
        try:
            value = getter()
            return None if value is None else float(value)
        except Exception:
            return None

    def _status(self) -> dict[str, Any] | None:
        getter = getattr(self._surface, "get_status", None)
        if getter is None:
            return None
        try:
            value = getter()
            return value if isinstance(value, dict) else None
        except Exception:
            return None

    def _poll_acks(self, diagnostics: dict[str, Any]) -> None:
        status = self._status()
        if status is None:
            return
        seen = diagnostics["_seen_ack_keys"]
        for ack in status.get("ack_history", []) or []:
            if not isinstance(ack, dict):
                continue
            key = (
                str(ack.get("command_id")),
                str(ack.get("status")),
                ack.get("seq"),
                ack.get("receipt_monotonic_ns"),
            )
            if key in seen:
                continue
            seen.add(key)
            item = {
                "command_id": ack.get("command_id"),
                "seq": ack.get("seq"),
                "status": ack.get("status"),
                "reason": ack.get("reason"),
                "receipt_wall_s": ack.get("receipt_wall_s"),
                "receipt_monotonic_ns": ack.get("receipt_monotonic_ns"),
            }
            diagnostics["acks"].append(item)
            if item["status"] in ("accepted", "applied"):
                diagnostics["acknowledged"] = True

    # -- action helpers ----------------------------------------------------

    @staticmethod
    def _parse_action(req: VlnActionRequest) -> tuple[str, float, float]:
        """Return (kind, forward_m, signed_turn_deg)."""
        action_id = int(req.action_id)
        magnitude = float(req.action_magnitude)
        if action_id == 0 or req.action_unit == "none":
            return "stop", 0.0, 0.0
        if action_id == 1:
            if req.action_unit != "cm" or magnitude not in _FORWARD_CM:
                raise ValueError(
                    f"unsupported forward action: {magnitude} {req.action_unit}")
            return "forward", magnitude / 100.0, 0.0
        if action_id in (2, 3):
            if req.action_unit != "deg" or magnitude not in _TURN_DEG:
                raise ValueError(
                    f"unsupported turn action: {magnitude} {req.action_unit}")
            signed = magnitude if action_id == 2 else -magnitude
            return "turn", 0.0, signed
        raise ValueError(f"unknown action_id {action_id}")

    def _wall_budget(self, expected_sim_s: float, rtf: float) -> float:
        raw = (expected_sim_s + 1.5) / max(rtf, 0.08) + \
            self._cfg.wall_timeout_margin_s
        return max(self._cfg.min_wall_timeout_s,
                   min(self._cfg.max_wall_timeout_s, raw))

    # -- public entry point ------------------------------------------------

    def execute(self, req: VlnActionRequest) -> VlnActionResult:
        t0 = self._wall_time()
        result = VlnActionResult(
            status=ExecutionStatus.EXECUTION_ERROR,
            commanded_action={
                "action_id": req.action_id,
                "action_magnitude": req.action_magnitude,
                "action_unit": req.action_unit,
            },
            run_id=req.run_id,
            turn_id=req.turn_id,
            action_id=req.action_id,
            action_index=req.action_index,
        )
        diagnostics: dict[str, Any] = {
            "engine": "isaac_single_axis_v1",
            "config": asdict(self._cfg),
            "attempts": [],
            "acks": [],
            "phases": [],
            "nonzero_attempts": 0,
            "acknowledged": False,
            "first_nonzero_monotonic": None,
            "errors": [],
            "_seen_ack_keys": set(),
            "sim_clock_used": False,
            "wall_clock_used": True,
        }
        result.diagnostics = diagnostics
        try:
            self._run(req, result, diagnostics, t0)
        except Exception as exc:  # never wedge the policy loop
            result.status = ExecutionStatus.EXECUTION_ERROR
            result.failure_reason = f"isaac_executor: {type(exc).__name__}: {exc}"
            result.outcome_reason = "execution_error"
            diagnostics["errors"].append(result.failure_reason)
            try:
                self._publish_zero(diagnostics)
            except Exception:
                pass
        finally:
            duration = self._wall_time() - t0
            result.duration_s = duration
            diagnostics["duration_s"] = duration
            diagnostics["end_sim_time_s"] = self._sim_time()
            diagnostics["attempts"] = diagnostics["attempts"][-400:]
            diagnostics["acks"] = diagnostics["acks"][-200:]
            diagnostics.pop("_seen_ack_keys", None)
            pose = _pose_snapshot(getattr(self._surface, "_latest_odom", None))
            if pose is not None:
                result.end_pose = {
                    "x": pose.x, "y": pose.y, "yaw_deg": pose.yaw_deg}
            self._fill_final_measurements(result)
        return result

    def _run(self, req: VlnActionRequest, result: VlnActionResult,
             diagnostics: dict[str, Any], t0: float) -> None:
        if req.cancel is not None and req.cancel.is_set():
            result.status = ExecutionStatus.CANCELLED
            result.cancelled = True
            result.failure_reason = "cancelled before start"
            result.outcome_reason = "cancelled"
            self._publish_zero(diagnostics)
            return

        start = _pose_snapshot(getattr(self._surface, "_latest_odom", None))
        if start is None:
            result.status = ExecutionStatus.EXECUTION_ERROR
            result.failure_reason = "no odometry"
            result.outcome_reason = "odom_lost"
            self._publish_zero(diagnostics)
            return
        result.start_pose = {"x": start.x, "y": start.y,
                             "yaw_deg": start.yaw_deg}

        kind, distance_m, signed_turn_deg = self._parse_action(req)
        if kind == "stop":
            self._publish_zero(diagnostics, phase="STOP")
            result.status = ExecutionStatus.COMPLETED
            result.outcome_reason = "done"
            result.executed_action = {**result.commanded_action,
                                      "isaac_single_axis": True}
            result.duration_s = self._wall_time() - t0
            self._fill_measurements(result, start, start, kind, distance_m,
                                    signed_turn_deg)
            return

        target_yaw = _wrap_deg(start.yaw_deg +
                               (signed_turn_deg if kind == "turn" else 0.0))
        target_turn = signed_turn_deg if kind == "turn" else 0.0
        turn_segments = (max(1, math.ceil(
            abs(signed_turn_deg) / self._cfg.turn_segment_deg))
            if kind == "turn" else 0)
        turn_pause_total = max(0, turn_segments - 1) * \
            self._cfg.turn_segment_pause_sim_s
        expected_sim = (abs(signed_turn_deg) / 57.29577951308232
                        / self._cfg.max_w + 1.2 + turn_pause_total
                        if kind == "turn"
                        else distance_m / self._cfg.max_v + 1.2)
        start_mono = self._wall_clock()
        start_sim = self._sim_time()
        diagnostics["start_sim_time_s"] = start_sim
        diagnostics["expected_sim_s"] = expected_sim
        external_deadline = (float(req.deadline_monotonic)
                             if req.deadline_monotonic is not None else None)
        deadline = start_mono + self._wall_budget(expected_sim,
                                                  self._cfg.expected_rtf)
        if external_deadline is not None:
            deadline = min(deadline, external_deadline)
        diagnostics["deadline_monotonic"] = deadline
        diagnostics["external_deadline_monotonic"] = external_deadline
        sim_deadline = (start_sim + expected_sim *
                        self._cfg.sim_timeout_factor +
                        self._cfg.sim_timeout_margin_s
                        if start_sim is not None else None)

        sign = 1.0 if signed_turn_deg >= 0 else -1.0
        turn_seg_index = 0
        turn_seg_target_yaw = _wrap_deg(
            start.yaw_deg + sign * min(self._cfg.turn_segment_deg,
                                       abs(signed_turn_deg)))
        turn_pause_until_sim: float | None = None
        turn_pause_until_wall: float | None = None
        turn_pause_started_sim: float | None = None
        turn_pause_started_wall: float | None = None
        phase = "TURN" if kind == "turn" else "FORWARD"
        last_progress_value: float | None = None
        last_progress_sim = start_sim
        last_progress_wall = start_mono
        last_phase = None
        sim_clock_used = start_sim is not None
        diagnostics["sim_clock_used"] = bool(sim_clock_used)
        result.executed_action = {**result.commanded_action,
                                  "isaac_single_axis": True}

        while True:
            if req.cancel is not None and req.cancel.is_set():
                self._publish_zero(diagnostics, phase="CANCEL")
                result.status = ExecutionStatus.CANCELLED
                result.cancelled = True
                result.failure_reason = "cancelled"
                result.outcome_reason = "cancelled"
                return
            now_mono = self._wall_clock()
            if now_mono >= deadline:
                self._publish_zero(diagnostics, phase="TIMEOUT")
                result.status = ExecutionStatus.TIMEOUT
                result.failure_reason = "isaac wall-clock action timeout"
                result.outcome_reason = "timeout"
                return
            now_sim = self._sim_time()
            if now_sim is not None:
                sim_clock_used = True
                if sim_deadline is not None and now_sim >= sim_deadline:
                    self._publish_zero(diagnostics, phase="TIMEOUT")
                    result.status = ExecutionStatus.TIMEOUT
                    result.failure_reason = "isaac simulation-time action timeout"
                    result.outcome_reason = "timeout"
                    return
                elapsed_wall = now_mono - start_mono
                if elapsed_wall > 0.2:
                    rtf = max(0.0, (now_sim - start_sim) / elapsed_wall)
                    if rtf > 0.0:
                        recalculated = start_mono + self._wall_budget(
                            expected_sim, rtf)
                        recalculated = min(
                            recalculated,
                            start_mono + self._cfg.max_wall_timeout_s)
                        # An RTF recalculation may extend the executor's
                        # internal budget, but it may never extend the
                        # external task deadline handed in by the loop.
                        if external_deadline is not None:
                            recalculated = min(recalculated,
                                               external_deadline)
                        deadline = max(deadline, recalculated)
                        diagnostics["deadline_monotonic"] = deadline

            pose = _pose_snapshot(getattr(self._surface, "_latest_odom", None))
            if pose is None:
                self._publish_zero(diagnostics, phase="ODOM_LOST")
                result.status = ExecutionStatus.EXECUTION_ERROR
                result.failure_reason = "odometry lost during action"
                result.outcome_reason = "odom_lost"
                return
            fwd, lateral = _project_forward(start, pose)
            yaw_from_start = _wrap_deg(pose.yaw_deg - start.yaw_deg)
            yaw_error = _wrap_deg(target_yaw - pose.yaw_deg)
            turn_remaining = _wrap_deg(target_turn - yaw_from_start)

            if kind == "turn" and (turn_pause_until_sim is not None
                                   or turn_pause_until_wall is not None):
                self._publish_zero(diagnostics, phase="TURN_PAUSE")
                pause_time_done = (
                    now_sim is not None and now_sim >= turn_pause_until_sim
                ) if turn_pause_until_sim is not None else (
                    now_mono >= (turn_pause_until_wall or now_mono))
                status = self._status()
                rest_ok = (not self._cfg.turn_segment_require_rest or
                           bool(status and status.get("last_observed_rest")))
                if pause_time_done and rest_ok:
                    diagnostics["segment_rest_confirmed"] = (
                        diagnostics.get("segment_rest_confirmed", 0) + 1)
                    turn_pause_until_sim = None
                    turn_pause_until_wall = None
                    turn_pause_started_sim = None
                    turn_pause_started_wall = None
                    turn_seg_index += 1
                    turn_seg_target_yaw = _wrap_deg(
                        start.yaw_deg + sign * min(
                            self._cfg.turn_segment_deg *
                            (turn_seg_index + 1),
                            abs(signed_turn_deg)))
                    last_progress_value = None
                else:
                    if self._cfg.turn_segment_require_rest:
                        rest_sim = (now_sim - turn_pause_started_sim
                                    if now_sim is not None and
                                    turn_pause_started_sim is not None
                                    else None)
                        rest_wall = now_mono - (turn_pause_started_wall
                                                or now_mono)
                        if ((rest_sim is not None and
                             rest_sim > self._cfg.turn_segment_rest_timeout_sim_s)
                                or rest_wall >
                                self._cfg.turn_segment_rest_timeout_wall_s):
                            self._publish_zero(
                                diagnostics, phase="REST_TIMEOUT")
                            result.status = ExecutionStatus.BLOCKED
                            result.failure_reason = (
                                "segment rest was not confirmed")
                            result.outcome_reason = "rest_not_confirmed"
                            return
                    self._sleep(1.0 / self._cfg.control_hz)
                    continue

            # heading alignment phases are bounded; a forward action must not
            # spin forever chasing a heading the plant cannot hold.
            if kind == "forward" and phase == "FORWARD" and \
                    abs(yaw_error) > self._cfg.heading_tolerance_deg:
                self._publish_zero(diagnostics, phase="ALIGN_STOP")
                phase = "ALIGN"
                last_progress_value = None
            if kind == "forward" and phase == "ALIGN" and \
                    abs(yaw_error) > self._cfg.max_heading_correction_deg:
                self._publish_zero(diagnostics, phase="HEADING_ABORT")
                result.status = ExecutionStatus.EXECUTION_ERROR
                result.failure_reason = (
                    f"heading error {yaw_error:.1f} deg exceeds "
                    f"{self._cfg.max_heading_correction_deg:.1f} deg")
                result.outcome_reason = "heading_error"
                return

            if phase != last_phase:
                diagnostics["phases"].append(
                    {"phase": phase, "wall_time_s": self._wall_time(),
                     "sim_time_s": now_sim})
                last_phase = phase

            if kind == "turn":
                if abs(turn_remaining) <= self._cfg.done_deg:
                    self._publish_zero(diagnostics, phase="DONE")
                    result.status = ExecutionStatus.COMPLETED
                    result.outcome_reason = "done"
                    return
                seg_error = _wrap_deg(turn_seg_target_yaw - pose.yaw_deg)
                if abs(seg_error) <= self._cfg.turn_segment_done_deg:
                    self._publish_zero(diagnostics, phase="TURN_SEGMENT_DONE")
                    if turn_seg_index + 1 >= turn_segments:
                        result.status = ExecutionStatus.COMPLETED
                        result.outcome_reason = "done"
                        return
                    turn_pause_started_sim = now_sim
                    turn_pause_started_wall = now_mono
                    if now_sim is not None:
                        turn_pause_until_sim = (
                            now_sim + self._cfg.turn_segment_pause_sim_s)
                        turn_pause_until_wall = None
                    else:
                        turn_pause_until_sim = None
                        turn_pause_until_wall = (
                            now_mono + self._cfg.turn_segment_pause_wall_s)
                    self._sleep(1.0 / self._cfg.control_hz)
                    continue
                wz = self._turn_command(
                    seg_error, self._cfg.turn_segment_done_deg)
                self._publish(0.0, 0.0, wz, phase="TURN",
                              diagnostics=diagnostics)
                progress = yaw_from_start
            elif phase == "ALIGN":
                if abs(yaw_error) <= self._cfg.done_deg:
                    self._publish_zero(diagnostics, phase="ALIGN_DONE")
                    phase = "FORWARD"
                    last_progress_value = None
                    continue
                wz = self._turn_command(yaw_error)
                self._publish(0.0, 0.0, wz, phase="ALIGN",
                              diagnostics=diagnostics)
                progress = yaw_from_start
            else:  # FORWARD
                if fwd >= distance_m - self._cfg.done_m:
                    self._publish_zero(diagnostics, phase="DONE")
                    result.status = ExecutionStatus.COMPLETED
                    result.outcome_reason = "done"
                    return
                vx = max(self._cfg.min_v,
                         min(self._cfg.max_v,
                             self._cfg.kp_trans * (distance_m - fwd)))
                self._publish(vx, 0.0, 0.0, phase="FORWARD",
                              diagnostics=diagnostics)
                progress = fwd

            if not self._check_ack(diagnostics, now_mono):
                self._publish_zero(diagnostics, phase="ACK_FAIL")
                result.status = ExecutionStatus.EXECUTION_ERROR
                result.failure_reason = "no accepted/applied command ACK"
                result.outcome_reason = "command_not_accepted"
                return

            # sim-clock progress/stuck; fall back to wall only if the surface
            # has no sim clock at all.
            clock_now = now_sim if sim_clock_used else now_mono
            if clock_now is not None:
                if last_progress_value is None:
                    last_progress_value = progress
                    last_progress_sim = clock_now
                    last_progress_wall = now_mono
                else:
                    is_forward = phase == "FORWARD" and kind == "forward"
                    moved = abs(progress - last_progress_value)
                    threshold = (self._cfg.stuck_m if is_forward
                                 else self._cfg.stuck_deg)
                    if moved >= threshold:
                        last_progress_value = progress
                        last_progress_sim = clock_now
                        last_progress_wall = now_mono
                    else:
                        age = (clock_now - last_progress_sim
                               if sim_clock_used
                               else now_mono - last_progress_wall)
                        stuck_limit = (self._cfg.stuck_sim_s
                                       if sim_clock_used
                                       else self._cfg.stuck_wall_s)
                        if age > stuck_limit:
                            self._publish_zero(diagnostics, phase="STUCK")
                            result.status = ExecutionStatus.BLOCKED
                            result.failure_reason = (
                                "isaac single-axis: no measured progress "
                                f"for {age:.2f}s")
                            result.outcome_reason = "stuck"
                            return
            self._sleep(max(0.0, 1.0 / self._cfg.control_hz -
                            (self._wall_clock() - now_mono)))

    def _turn_command(self, error_deg: float,
                      deadband_deg: float | None = None) -> float:
        deadband = (self._cfg.done_deg if deadband_deg is None
                    else deadband_deg)
        if abs(error_deg) <= deadband:
            return 0.0
        value = self._cfg.kp_yaw * math.radians(error_deg)
        if abs(value) < self._cfg.min_w:
            value = math.copysign(self._cfg.min_w, value)
        return max(-self._cfg.max_w, min(self._cfg.max_w, value))

    def _check_ack(self, diagnostics: dict[str, Any],
                   now_mono: float) -> bool:
        if not self._cfg.require_ack:
            return True
        self._poll_acks(diagnostics)
        if diagnostics["nonzero_attempts"] == 0:
            return True
        if diagnostics["acknowledged"]:
            return True
        first = diagnostics["first_nonzero_monotonic"]
        if first is None:
            return True
        return now_mono - first <= self._cfg.ack_grace_s

    def _fill_measurements(self, result: VlnActionResult,
                           start: _Pose2D, end: _Pose2D,
                           kind: str, distance_m: float,
                           signed_turn_deg: float) -> None:
        fwd, lateral = _project_forward(start, end)
        heading = _wrap_deg(end.yaw_deg - start.yaw_deg)
        result.forward_progress_m = round(fwd, 4)
        result.lateral_offset_m = round(lateral, 4)
        result.heading_drift_deg = round(heading, 2)
        if kind == "turn":
            result.heading_error_deg = round(signed_turn_deg - heading, 2)
            result.position_error_m = round(math.hypot(
                end.x - start.x, end.y - start.y), 4)
        else:
            result.position_error_m = round(distance_m - fwd, 4)

    def _fill_final_measurements(self, result: VlnActionResult) -> None:
        # start_pose was filled in _run; rebuild the frozen snapshot from it.
        if result.start_pose is None:
            return
        start = _Pose2D(
            x=float(result.start_pose["x"]),
            y=float(result.start_pose["y"]),
            yaw_deg=float(result.start_pose["yaw_deg"]),
        )
        end = _pose_snapshot(getattr(self._surface, "_latest_odom", None))
        if end is None:
            return
        result.end_pose = {"x": end.x, "y": end.y, "yaw_deg": end.yaw_deg}
        kind, distance_m, signed_turn_deg = self._parse_action(
            _ActionView(result.commanded_action))
        self._fill_measurements(result, start, end, kind, distance_m,
                                signed_turn_deg)


@dataclass(frozen=True)
class _ActionView:
    """Minimal request shape used only to re-measure a finished result."""

    commanded_action: dict[str, Any]

    @property
    def action_id(self) -> int:
        return int(self.commanded_action.get("action_id", 0))

    @property
    def action_magnitude(self) -> float:
        return float(self.commanded_action.get("action_magnitude", 0.0))

    @property
    def action_unit(self) -> str:
        return str(self.commanded_action.get("action_unit", "none"))
