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

"""M3-04E2: opt-in Agent skill facade for the navigation supervisor.

This is an instant, advice-only skill: it owns the supervisor state machine
and returns explicit directives.  It does NOT own CAP_MOVEMENT and does not
publish motion.  The Agent follows its directives by calling the EXISTING
`active_vln` / `get_vln_task_status` / `stop_active_vln` tools; the existing
Motion Executor remains the only motion authority.
"""

from __future__ import annotations

import json
from typing import Any

from dimos.agents.annotation import skill
from dimos.core.module import Module, ModuleConfig
from dimos.navigation.experimental.active_vln.navigation_task_supervisor import (
    NavigationTaskSupervisor,
    SupervisorConfig,
)


class NavigationSupervisorConfig(ModuleConfig):
    max_turns: int = 12
    blocked_budget: int = 3
    same_block_budget: int = 2
    timeout_budget: int = 2
    stale_budget: int = 2
    recovery_budget: int = 2
    task_timeout_s: float = 180.0


class NavigationTaskSupervisorSkill(Module):
    """Agent-facing tool surface; no streams, no motion authority."""

    config: NavigationSupervisorConfig

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        cfg = SupervisorConfig(
            max_turns=int(self.config.max_turns),
            blocked_budget=int(self.config.blocked_budget),
            same_block_budget=int(self.config.same_block_budget),
            timeout_budget=int(self.config.timeout_budget),
            stale_budget=int(self.config.stale_budget),
            recovery_budget=int(self.config.recovery_budget),
            task_timeout_s=float(self.config.task_timeout_s),
        )
        self._supervisor = NavigationTaskSupervisor(cfg)

    @skill
    def start_navigation_task(self, instruction: str) -> str:
        """Create a supervised navigation task and return its first directive.

        The Agent must follow a START_ACTIVE_VLN directive by calling the
        existing active_vln skill with the returned instruction.  This tool
        never moves the robot.
        """
        directive = self._supervisor.start(instruction)
        return json.dumps(directive.as_dict(), sort_keys=True)

    @skill
    def report_navigation_event(self, task_id: str, event_type: str,
                                payload_json: str = "{}") -> str:
        """Record a structured Agent/VLN/executor event and get the next directive."""
        snapshot = self._supervisor.snapshot()
        if snapshot.get("task_id") != task_id:
            return json.dumps({"error": "task_id_mismatch",
                               "active_task_id": snapshot.get("task_id")})
        try:
            payload = json.loads(payload_json) if payload_json else {}
        except Exception as exc:
            return json.dumps({"error": f"invalid_payload_json: {exc}"})
        if not isinstance(payload, dict):
            payload = {"value": payload}
        payload["event"] = event_type
        directive = self._supervisor.handle_event(payload)
        return json.dumps(directive.as_dict(), sort_keys=True)

    @skill
    def get_navigation_task_status(self, task_id: str | None = None) -> str:
        """Return the supervisor snapshot (state, recovery counters, feedback)."""
        snapshot = self._supervisor.snapshot()
        if task_id is not None and snapshot.get("task_id") != task_id:
            return json.dumps({"error": "task_id_mismatch",
                               "active_task_id": snapshot.get("task_id")})
        if snapshot.get("task_id") is None:
            return json.dumps({"error": "no_navigation_task"})
        return json.dumps(snapshot, sort_keys=True)

    @skill
    def record_navigation_goal_verification(self, task_id: str,
                                            verification_json: str) -> str:
        """Record an INDEPENDENT goal-verifier result (never a policy string)."""
        snapshot = self._supervisor.snapshot()
        if snapshot.get("task_id") != task_id:
            return json.dumps({"error": "task_id_mismatch",
                               "active_task_id": snapshot.get("task_id")})
        try:
            verification = json.loads(verification_json)
        except Exception as exc:
            return json.dumps({"error": f"invalid_verification_json: {exc}"})
        directive = self._supervisor.handle_event({
            "event": "GOAL_VERIFICATION",
            "verification": verification,
        })
        return json.dumps(directive.as_dict(), sort_keys=True)

    @skill
    def stop_navigation_task(self, task_id: str | None = None) -> str:
        """User STOP: highest priority; returns a STOP_ACTIVE_VLN directive."""
        snapshot = self._supervisor.snapshot()
        if task_id is not None and snapshot.get("task_id") != task_id:
            return json.dumps({"error": "task_id_mismatch",
                               "active_task_id": snapshot.get("task_id")})
        directive = self._supervisor.request_stop("USER_STOP")
        return json.dumps(directive.as_dict(), sort_keys=True)


navigation_task_supervisor_skill = NavigationTaskSupervisorSkill.blueprint()