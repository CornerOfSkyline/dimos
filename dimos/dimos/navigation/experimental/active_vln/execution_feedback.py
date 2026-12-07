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

"""M3-04E2: structured execution feedback contract.

The Agent/supervisor consumes this object, never a natural-language action
log.  The contract deliberately separates:

* command acceptance from action completion (``executed_actions`` and the
  per-action results, not an ACK boolean);
* stop request from measured rest (``stop_request`` / ``stop_ack`` /
  ``measured_rest``);
* a partially executed chunk from a completed chunk
  (``partial_completion`` / ``chunk_completed``);
* requested, executed, blocked and skipped actions.

FLASH_REFERENCE feedback always carries ``physical_success=false``; it is a
reference-motion result, not a physical Go2 success claim.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import time
from typing import Any


EXECUTION_STATUSES = (
    "COMPLETED",
    "PARTIAL_COMPLETED",
    "BLOCKED",
    "STOPPED",
    "CANCELLED",
    "TIMEOUT",
    "STALE",
    "EXECUTION_ERROR",
)


@dataclass
class ExecutionFeedback:
    task_id: str
    run_id: str
    action_chunk_id: str
    observation_id: str
    map_revision: str
    initial_pose: dict[str, Any] | None
    final_pose: dict[str, Any] | None
    requested_actions: list[dict[str, Any]]
    executed_actions: list[dict[str, Any]]
    blocked_action: dict[str, Any] | None
    skipped_actions: list[dict[str, Any]]
    execution_status: str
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
    timestamp: str = field(default_factory=lambda: time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def __post_init__(self) -> None:
        if self.execution_status not in EXECUTION_STATUSES:
            raise ValueError(
                f"unknown execution_status {self.execution_status!r}")
        def key(action: dict[str, Any]) -> tuple[Any, ...]:
            return (
                action.get("action_id"),
                action.get("magnitude", action.get("action_magnitude")),
                action.get("unit", action.get("action_unit")),
            )

        requested = [key(a) for a in self.requested_actions]
        executed = [key(a) for a in self.executed_actions]
        if not set(executed).issubset(set(requested)):
            raise ValueError("executed action is not in requested_actions")
        blocked_action = (self.blocked_action.get("action")
                          if isinstance(self.blocked_action, dict)
                          and "action" in self.blocked_action
                          else self.blocked_action)
        blocked = key(blocked_action) if isinstance(blocked_action, dict) else None
        if blocked is not None and blocked not in requested:
            raise ValueError("blocked action is not in requested_actions")
        skipped = [key(a) for a in self.skipped_actions]
        if not set(skipped).issubset(set(requested)):
            raise ValueError("skipped action is not in requested_actions")
        if blocked is not None and blocked in executed:
            raise ValueError("a blocked action cannot also be executed")

    @property
    def partial_completion(self) -> bool:
        return bool(self.executed_actions) and (
            self.blocked_action is not None
            or bool(self.skipped_actions)
            or self.execution_status in
            ("PARTIAL_COMPLETED", "BLOCKED", "TIMEOUT", "STALE",
             "EXECUTION_ERROR"))

    @property
    def chunk_completed(self) -> bool:
        return (self.execution_status in ("COMPLETED", "STOPPED")
                and self.blocked_action is None
                and not self.skipped_actions
                and len(self.executed_actions) == len(self.requested_actions))

    @property
    def action_completed(self) -> bool:
        return self.chunk_completed

    @property
    def stop_measured(self) -> bool:
        return bool(self.measured_rest)

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "run_id": self.run_id,
            "action_chunk_id": self.action_chunk_id,
            "observation_id": self.observation_id,
            "map_revision": self.map_revision,
            "initial_pose": self.initial_pose,
            "final_pose": self.final_pose,
            "requested_actions": self.requested_actions,
            "executed_actions": self.executed_actions,
            "blocked_action": self.blocked_action,
            "skipped_actions": self.skipped_actions,
            "execution_status": self.execution_status,
            "collision_reason": self.collision_reason,
            "stop_request": self.stop_request,
            "stop_ack": self.stop_ack,
            "measured_rest": self.measured_rest,
            "next_capture_id": self.next_capture_id,
            "physical_success": self.physical_success,
            "mode": self.mode,
            "action_results": self.action_results,
            "command_acknowledged": self.command_acknowledged,
            "completion_source": self.completion_source,
            "error": self.error,
            "timestamp": self.timestamp,
            "partial_completion": self.partial_completion,
            "chunk_completed": self.chunk_completed,
        }

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), sort_keys=True)

    @classmethod
    def from_prefix_safe(cls, result: Any, *, task_id: str,
                         run_id: str | None = None) -> ExecutionFeedback:
        """Build the contract from a PrefixSafeResult (duck-typed)."""
        data = result.as_dict() if hasattr(result, "as_dict") else dict(result)
        stop_ack = data.get("stop_ack")
        return cls(
            task_id=task_id,
            run_id=run_id or str(data.get("run_id") or ""),
            action_chunk_id=str(data.get("action_chunk_id") or ""),
            observation_id=str(data.get("observation_id") or ""),
            map_revision=str(data.get("map_revision") or ""),
            initial_pose=data.get("initial_pose"),
            final_pose=data.get("final_pose"),
            requested_actions=list(data.get("requested_actions") or []),
            executed_actions=list(data.get("executed_actions") or []),
            blocked_action=data.get("blocked_action"),
            skipped_actions=list(data.get("skipped_actions") or []),
            execution_status=str(data.get("status") or "EXECUTION_ERROR"),
            collision_reason=data.get("collision_reason"),
            stop_request=bool(data.get("stop_request", False)),
            stop_ack=stop_ack,
            measured_rest=bool(data.get("measured_rest", False)),
            next_capture_id=data.get("next_capture_id"),
            physical_success=False,
            mode="FLASH_REFERENCE",
            action_results=list(data.get("action_results") or []),
            command_acknowledged=bool(
                data.get("command_acknowledged", False)),
            completion_source=str(
                data.get("completion_source") or "measured_pose"),
            error=data.get("error"),
        )


def feedback_schema() -> dict[str, Any]:
    """The JSON schema shipped as EXECUTION_FEEDBACK_SCHEMA.json."""
    action = {
        "type": "object",
        "required": ["action_id", "magnitude", "unit"],
        "properties": {
            "action_id": {"type": "integer"},
            "action_type": {"type": "string"},
            "magnitude": {"type": "number"},
            "unit": {"type": "string"},
        },
        "additionalProperties": True,
    }
    pose = {"type": ["object", "null"], "additionalProperties": True}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://dimos.local/vln/execution_feedback.schema.json",
        "title": "ExecutionFeedback",
        "type": "object",
        "required": [
            "task_id", "run_id", "action_chunk_id", "observation_id",
            "map_revision", "initial_pose", "final_pose",
            "requested_actions", "executed_actions", "blocked_action",
            "skipped_actions", "execution_status", "collision_reason",
            "stop_request", "stop_ack", "measured_rest",
            "next_capture_id", "physical_success",
        ],
        "properties": {
            "task_id": {"type": "string"},
            "run_id": {"type": "string"},
            "action_chunk_id": {"type": "string"},
            "observation_id": {"type": "string"},
            "map_revision": {"type": "string"},
            "initial_pose": pose,
            "final_pose": pose,
            "requested_actions": {"type": "array", "items": action},
            "executed_actions": {"type": "array", "items": action},
            "blocked_action": {
                "oneOf": [
                    {"type": "null"},
                    {"type": "object", "required": [
                        "action_index", "action", "reason", "pose"],
                     "properties": {
                         "action_index": {"type": "integer"},
                         "action": action,
                         "reason": {"type": "string"},
                         "pose": pose,
                     }},
                ]},
            "skipped_actions": {"type": "array", "items": action},
            "execution_status": {"enum": list(EXECUTION_STATUSES)},
            "collision_reason": {"type": ["string", "null"]},
            "stop_request": {"type": "boolean"},
            "stop_ack": {"type": ["object", "null"]},
            "measured_rest": {"type": "boolean"},
            "next_capture_id": {"type": ["string", "null"]},
            "physical_success": {"const": False},
            "mode": {"type": "string"},
            "action_results": {"type": "array", "items": {
                "type": "object", "additionalProperties": True}},
            "command_acknowledged": {"type": "boolean"},
            "completion_source": {"type": "string"},
            "error": {"type": ["string", "null"]},
            "timestamp": {"type": "string"},
            "partial_completion": {"type": "boolean"},
            "chunk_completed": {"type": "boolean"},
        },
        "additionalProperties": True,
        "description": (
            "A command ACK is not action completion; a stop request is not "
            "measured rest; partial completion is not whole-chunk completion. "
            "FLASH_REFERENCE feedback always has physical_success=false."
        ),
    }