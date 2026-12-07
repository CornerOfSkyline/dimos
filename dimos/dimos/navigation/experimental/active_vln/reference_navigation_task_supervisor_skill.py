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

"""Reference-only Supervisor Skill for the native Agent blueprint.

M3-04E2's `NavigationTaskSupervisorSkill` is left untouched.  This subclass
adds a read-only bridge to the Reference ActiveVLN Skill: when the Agent
reports a POLICY_DECISION / EXECUTION_FEEDBACK / OBSERVATION_READY /
GOAL_VERIFICATION event without a payload, the supervisor reads the
authoritative structured state from the reference skill instead of parsing
natural-language logs.  The state machine and safety gates are inherited
unchanged.
"""

from __future__ import annotations

import json
from typing import Any

from dimos.agents.annotation import skill
from dimos.navigation.experimental.active_vln.navigation_task_supervisor_skill import (
    NavigationTaskSupervisorSkill,
)
from dimos.navigation.experimental.active_vln.reference_active_vln_skill import (
    ReferenceActiveVlnSkillSpec,
)


class ReferenceNavigationTaskSupervisorSkill(NavigationTaskSupervisorSkill):
    reference_skill: ReferenceActiveVlnSkillSpec | None = None

    @skill
    def report_navigation_event(self, task_id: str = "",
                                event_type: str = "",
                                payload_json: str = "{}") -> str:
        """Record a structured event and return the next supervisor directive."""
        snapshot = self._supervisor.snapshot()
        active = snapshot.get("task_id")
        if task_id and active != task_id:
            return json.dumps({"error": "task_id_mismatch",
                               "active_task_id": active})
        try:
            payload = json.loads(payload_json) if payload_json else {}
        except Exception as exc:
            return json.dumps({"error": f"invalid_payload_json: {exc}"})
        if not isinstance(payload, dict):
            payload = {"value": payload}
        event = str(event_type).upper()
        if event == "OBSERVATION_READY" and not payload.get(
                "observation_id"):
            if self.reference_skill is not None:
                payload.update(
                    self.reference_skill.get_current_observation())
        if event == "POLICY_DECISION" and not payload.get("actions"):
            if self.reference_skill is None:
                return json.dumps({"error": "reference_skill_unavailable"})
            payload.update(self.reference_skill.get_last_decision())
        if event == "EXECUTION_FEEDBACK" and not payload.get("feedback") \
                and "execution_status" not in payload:
            if self.reference_skill is None:
                return json.dumps({"error": "reference_skill_unavailable"})
            payload["feedback"] = self.reference_skill.get_last_feedback()
        if event == "GOAL_VERIFICATION" and not payload.get("verification") \
                and "verified" not in payload:
            if self.reference_skill is None:
                return json.dumps({"error": "reference_skill_unavailable"})
            payload["verification"] = \
                self.reference_skill.get_last_verification()
        payload["event"] = event or "UNKNOWN"
        directive = self._supervisor.handle_event(payload)
        return json.dumps(directive.as_dict(), sort_keys=True)


reference_navigation_task_supervisor_skill = (
    ReferenceNavigationTaskSupervisorSkill.blueprint())