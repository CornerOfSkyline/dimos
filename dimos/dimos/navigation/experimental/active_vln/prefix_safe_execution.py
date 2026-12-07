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

"""M3-04E2: opt-in prefix-safe FLASH_REFERENCE action-chunk execution.

This is a NEW executor, separate from the default
``FlashReferenceChunkExecutor``.  It executes one complete primitive at a
time, re-checking the current pose/map/footprint and requiring a new capture
after each motion.  On the first blocked primitive it stops, captures a new
observation, preserves the executed prefix + blocked action + not-executed
suffix, and returns structured feedback for the Agent/supervisor.

It never executes a partial primitive (including a partial turn), never
skips a blocked primitive, and never changes the default executor or the
existing safety gates.  FLASH_REFERENCE is reference-only:
``physical_success`` is always false.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import threading
import time
from typing import Any, Callable

from dimos.navigation.experimental.active_vln.flash_motion import (
    ActionChunkCompiler,
    FlashReferenceExecutor,
    Pose2D,
    ReferenceMotionSurface,
    SimpleRequest,
)
from dimos.navigation.experimental.vln_execution_adapter import ExecutionStatus


@dataclass
class PrefixSafeConfig:
    max_primitives: int = 45
    """Whole primitives this chunk may execute; no silent truncation."""
    stop_callback: Callable[[], dict[str, Any]] | None = None
    """Optional authorized stop adapter.  It returns stop evidence; the
    executor never publishes low-level motion itself."""
    freshness: Callable[[], tuple[str, str]] | None = None
    """Optional (map_revision, observation_id) currentness probe."""
    require_new_capture_after_motion: bool = True


@dataclass
class PrefixSafeResult:
    status: str
    run_id: str = ""
    action_chunk_id: str = ""
    map_revision: str = ""
    observation_id: str = ""
    initial_pose: dict[str, Any] | None = None
    final_pose: dict[str, Any] | None = None
    requested_actions: list[dict[str, Any]] = field(default_factory=list)
    executed_actions: list[dict[str, Any]] = field(default_factory=list)
    blocked_action: dict[str, Any] | None = None
    skipped_actions: list[dict[str, Any]] = field(default_factory=list)
    collision_reason: str | None = None
    stop_request: bool = False
    stop_ack: dict[str, Any] | None = None
    measured_rest: bool = False
    next_capture_id: str | None = None
    physical_success: bool = False
    mode: str = "FLASH_REFERENCE"
    action_results: list[dict[str, Any]] = field(default_factory=list)
    command_acknowledged: bool = False
    completion_source: str = "measured_pose"
    error: str | None = None

    @property
    def partial_completion(self) -> bool:
        return bool(self.executed_actions) and (
            self.blocked_action is not None
            or bool(self.skipped_actions)
            or self.status in ("PARTIAL_COMPLETED", "BLOCKED", "TIMEOUT",
                               "STALE", "EXECUTION_ERROR"))

    @property
    def chunk_completed(self) -> bool:
        return (self.status in ("COMPLETED", "STOPPED")
                and self.blocked_action is None
                and not self.skipped_actions
                and len(self.executed_actions) ==
                len(self.requested_actions))

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "run_id": self.run_id,
            "action_chunk_id": self.action_chunk_id,
            "map_revision": self.map_revision,
            "observation_id": self.observation_id,
            "initial_pose": self.initial_pose,
            "final_pose": self.final_pose,
            "requested_actions": self.requested_actions,
            "executed_actions": self.executed_actions,
            "blocked_action": self.blocked_action,
            "skipped_actions": self.skipped_actions,
            "collision_reason": self.collision_reason,
            "stop_request": self.stop_request,
            "stop_ack": self.stop_ack,
            "measured_rest": self.measured_rest,
            "next_capture_id": self.next_capture_id,
            "physical_success": False,
            "mode": self.mode,
            "action_results": self.action_results,
            "command_acknowledged": self.command_acknowledged,
            "completion_source": self.completion_source,
            "error": self.error,
            "partial_completion": self.partial_completion,
            "chunk_completed": self.chunk_completed,
        }


class PrefixSafeReferenceExecutor:
    """One complete primitive at a time; explicit opt-in reference mode."""

    def __init__(self, surface: ReferenceMotionSurface, *,
                 config: PrefixSafeConfig | None = None) -> None:
        self._surface = surface
        self._config = config or PrefixSafeConfig()
        self._executor = FlashReferenceExecutor(surface)
        self._compiler = ActionChunkCompiler()

    def _freshness_current(self, map_revision: str,
                           observation_id: str) -> tuple[bool, str | None]:
        if self._config.freshness is None:
            return True, None
        try:
            current_map, current_obs = self._config.freshness()
        except Exception as exc:
            return False, f"freshness_probe_failed: {exc}"
        if str(current_map) != str(map_revision):
            return False, (f"stale_map: current {current_map!r} != "
                           f"expected {map_revision!r}")
        if str(current_obs) != str(observation_id):
            return False, (f"stale_observation: current {current_obs!r} != "
                           f"expected {observation_id!r}")
        return True, None

    def _request_stop(self) -> tuple[dict[str, Any] | None, bool, str | None]:
        if self._config.stop_callback is None:
            return None, False, None
        try:
            ack = self._config.stop_callback()
        except Exception as exc:
            return None, False, f"stop_callback_failed: {exc}"
        measured = bool(isinstance(ack, dict)
                        and ack.get("measured_rest") is True)
        return (ack if isinstance(ack, dict) else None), measured, None

    def _blocked_capture(self) -> tuple[dict[str, Any] | None,
                                        str | None]:
        try:
            capture = self._surface.render_capture()
        except Exception as exc:
            return None, f"blocked_capture_failed: {exc}"
        if not isinstance(capture, dict) or not capture.get("capture_id"):
            return None, "blocked_capture_missing"
        return capture, None

    def execute(self, actions: list[Any], *, run_id: str = "",
                action_chunk_id: str = "", map_revision: str = "",
                observation_id: str = "", turn_id: int = 1,
                cancel: threading.Event | None = None,
                deadline_monotonic: float | None = None,
                ) -> PrefixSafeResult:
        raw_actions = [
            action.to_dict() if hasattr(action, "to_dict") else dict(action)
            for action in actions]
        start = self._surface.get_pose()
        result = PrefixSafeResult(
            status="EXECUTION_ERROR",
            run_id=run_id,
            action_chunk_id=action_chunk_id,
            map_revision=map_revision,
            observation_id=observation_id,
            initial_pose=start.as_dict(),
            final_pose=start.as_dict(),
            requested_actions=raw_actions,
        )
        current_observation = observation_id
        pose = start
        last_capture_id: str | None = None

        if len(raw_actions) > self._config.max_primitives:
            result.status = "EXECUTION_ERROR"
            result.error = "primitive_budget_exceeded"
            result.skipped_actions = raw_actions
            return result

        for index, raw in enumerate(raw_actions):
            if cancel is not None and cancel.is_set():
                result.status = "CANCELLED"
                result.skipped_actions = raw_actions[index:]
                result.stop_request = True
                result.stop_ack, result.measured_rest, error = \
                    self._request_stop()
                if error:
                    result.error = error
                capture, cap_error = self._blocked_capture()
                if capture:
                    result.next_capture_id = capture.get("capture_id")
                if cap_error and result.error is None:
                    result.error = cap_error
                result.final_pose = pose.as_dict()
                return result
            if (deadline_monotonic is not None
                    and time.monotonic() >= deadline_monotonic):
                result.status = "TIMEOUT"
                result.skipped_actions = raw_actions[index:]
                result.stop_request = True
                result.stop_ack, result.measured_rest, error = \
                    self._request_stop()
                if error:
                    result.error = error
                capture, cap_error = self._blocked_capture()
                if capture:
                    result.next_capture_id = capture.get("capture_id")
                if cap_error and result.error is None:
                    result.error = cap_error
                result.final_pose = pose.as_dict()
                return result
            fresh, fresh_error = self._freshness_current(
                map_revision, current_observation)
            if not fresh:
                result.status = "STALE"
                result.error = fresh_error
                result.skipped_actions = raw_actions[index:]
                result.stop_request = True
                result.stop_ack, result.measured_rest, error = \
                    self._request_stop()
                if error and result.error is None:
                    result.error = error
                capture, cap_error = self._blocked_capture()
                if capture:
                    result.next_capture_id = capture.get("capture_id")
                if cap_error and result.error is None:
                    result.error = cap_error
                result.final_pose = pose.as_dict()
                return result

            try:
                compiled = self._compiler.compile([raw], pose)
            except Exception as exc:
                result.status = "EXECUTION_ERROR"
                result.error = f"{type(exc).__name__}: {exc}"
                result.blocked_action = {
                    "action_index": index,
                    "action": raw,
                    "reason": "invalid_action",
                    "pose": pose.as_dict(),
                }
                result.skipped_actions = raw_actions[index + 1:]
                result.stop_request = True
                result.stop_ack, result.measured_rest, error = \
                    self._request_stop()
                if error and result.error is None:
                    result.error = error
                result.final_pose = pose.as_dict()
                return result

            item = compiled.actions[0]
            request = SimpleRequest(
                run_id=run_id, turn_id=turn_id, action_index=index,
                action_id=int(raw.get("action_id", 0)),
                action_magnitude=float(raw.get("magnitude", 0.0)),
                action_unit=str(raw.get("unit", "none")))
            action_result = self._executor.execute(request)
            result.action_results.append({
                "action_index": index,
                "action": raw,
                "status": action_result.status.value,
                "failure_reason": action_result.failure_reason,
                "outcome_reason": action_result.outcome_reason,
                "start_pose": action_result.start_pose,
                "target_pose": action_result.target_pose,
                "end_pose": action_result.end_pose,
                "capture": ((action_result.diagnostics or {}).get("capture")
                            if isinstance(action_result.diagnostics, dict)
                            else None),
            })
            if action_result.status == ExecutionStatus.COMPLETED:
                pose = self._surface.get_pose()
                capture = (action_result.diagnostics or {}).get("capture", {})
                capture_id = capture.get("capture_id")
                if (self._config.require_new_capture_after_motion
                        and capture_id == last_capture_id):
                    result.status = "STALE"
                    result.error = "capture_unchanged_after_motion"
                    result.blocked_action = {
                        "action_index": index,
                        "action": raw,
                        "reason": "stale_capture",
                        "pose": pose.as_dict(),
                    }
                    result.skipped_actions = raw_actions[index + 1:]
                    result.stop_request = True
                    result.stop_ack, result.measured_rest, error = \
                        self._request_stop()
                    if error and result.error is None:
                        result.error = error
                    result.final_pose = pose.as_dict()
                    return result
                last_capture_id = capture_id
                current_observation = str(capture_id or current_observation)
                result.executed_actions.append({
                    **raw,
                    "action_index": index,
                    "end_pose": pose.as_dict(),
                    "capture_id": capture_id,
                    "sha256": capture.get("sha256"),
                })
                result.next_capture_id = capture_id
                result.final_pose = pose.as_dict()
                if item.stop:
                    result.status = "STOPPED"
                    result.stop_request = True
                    result.stop_ack, result.measured_rest, error = \
                        self._request_stop()
                    if error and result.error is None:
                        result.error = error
                    result.skipped_actions = raw_actions[index + 1:]
                    return result
                continue

            # A complete primitive failed.  Never execute a partial action.
            if action_result.status == ExecutionStatus.CANCELLED:
                result.status = "CANCELLED"
            elif action_result.status == ExecutionStatus.TIMEOUT:
                result.status = "TIMEOUT"
            elif action_result.status == ExecutionStatus.SAFETY_REJECTED:
                result.status = "BLOCKED"
            elif action_result.status == ExecutionStatus.BLOCKED:
                result.status = "BLOCKED"
            else:
                if action_result.outcome_reason == "stale_capture":
                    result.status = "STALE"
                else:
                    result.status = "EXECUTION_ERROR"
            result.error = (action_result.failure_reason
                            or action_result.outcome_reason)
            result.blocked_action = {
                "action_index": index,
                "action": raw,
                "reason": (action_result.failure_reason
                           or action_result.outcome_reason
                           or result.status.lower()),
                "pose": pose.as_dict(),
            }
            result.collision_reason = (
                action_result.failure_reason
                if result.status == "BLOCKED" else None)
            result.skipped_actions = raw_actions[index + 1:]
            result.stop_request = True
            result.stop_ack, result.measured_rest, error = \
                self._request_stop()
            if error and result.error is None:
                result.error = error
            capture, cap_error = self._blocked_capture()
            if capture:
                result.next_capture_id = capture.get("capture_id")
            if cap_error and result.error is None:
                result.error = cap_error
            result.final_pose = self._surface.get_pose().as_dict()
            return result

        if result.status not in ("STOPPED",):
            result.status = "COMPLETED"
        result.final_pose = self._surface.get_pose().as_dict()
        return result