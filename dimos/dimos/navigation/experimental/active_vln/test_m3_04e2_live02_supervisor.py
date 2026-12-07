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

"""M3-04E2-LIVE-02 Supervisor integration tests (CPU only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dimos.navigation.experimental.active_vln.reference_navigation_task_supervisor_skill import (
    ReferenceNavigationTaskSupervisorSkill,
)
from dimos.navigation.experimental.active_vln.test_m3_04e2_live02_reference_primitives import (
    _skill,
)


def _make(tmp_path: Path) -> tuple[ReferenceNavigationTaskSupervisorSkill, Any]:
    skill, runtime = _skill(tmp_path)
    supervisor = ReferenceNavigationTaskSupervisorSkill(
        max_turns=12,
        recovery_budget=2,
        task_timeout_s=900.0,
    )
    supervisor.reference_skill = skill
    return supervisor, runtime


@pytest.fixture
def make(tmp_path: Path):
    created: list[tuple[ReferenceNavigationTaskSupervisorSkill, Any]] = []

    def factory():
        pair = _make(tmp_path)
        created.append(pair)
        return pair

    yield factory
    for supervisor, _runtime in created:
        try:
            supervisor.reference_skill.stop()
        except Exception:
            pass
        try:
            supervisor.stop()
        except Exception:
            pass


def test_full_blocked_recovery_verify_and_stop(make) -> None:
    supervisor, _runtime = make()
    started = json.loads(supervisor.start_reference_navigation(
        "Walk forward and turn left."))
    assert started["status"] == "STARTED"
    task_id = started["task_id"]
    assert started["observation"]["observation_id"]
    first = json.loads(supervisor.advance_reference_navigation(task_id))
    assert first["status"] == "BLOCKED"
    assert first["feedback"]["partial_completion"] is True
    assert first["feedback"]["physical_success"] is False
    assert first["needs_recovery"] is True
    assert first["next_tool"] == "recover_reference_navigation"
    reference = supervisor.reference_skill
    assert reference._sessions[task_id].budget.snapshot()["used"] == 1
    blocked_again = json.loads(
        supervisor.advance_reference_navigation(task_id))
    assert blocked_again["error"] == "recovery_required"
    assert reference._sessions[task_id].budget.snapshot()["used"] == 1
    bad_recovery = json.loads(supervisor.recover_reference_navigation(
        task_id, "go to x=1.4 y=2.0"))
    assert bad_recovery["error"] == "recovery_failed"
    recovery = json.loads(supervisor.recover_reference_navigation(
        task_id,
        "continue straight through the corridor toward the living room"))
    assert recovery["status"] == "RECOVERING"
    assert recovery["next_tool"] == "advance_reference_navigation"
    second = json.loads(supervisor.advance_reference_navigation(task_id))
    assert second["status"] == "STOPPED"
    assert second["feedback"]["physical_success"] is False
    assert second["next_tool"] == "verify_reference_goal"
    verification = json.loads(
        supervisor.verify_reference_goal(task_id))
    assert verification["verification"]["verified"] is True
    assert verification["verification"]["model_stop_observed"] is True
    assert verification["directive"]["kind"] == "REPORT_SUCCESS"
    stopped = json.loads(supervisor.stop_reference_navigation(task_id))
    assert stopped["status"] == "STOPPED"
    assert stopped["stop"]["ack"]["measured_rest"] is False
    assert stopped["stop"]["ack"]["measured_rest_status"] == "NOT_APPLICABLE"
    terminal = json.loads(
        supervisor.advance_reference_navigation(task_id))
    assert terminal["error"] == "task_terminal"
    again = json.loads(supervisor.start_reference_navigation(
        "Walk forward and turn left."))
    assert again["error"] == "episode_already_created"


def test_agent_cannot_self_verify_success(make) -> None:
    supervisor, _runtime = make()
    started = json.loads(supervisor.start_reference_navigation(
        "Walk forward."))
    task_id = started["task_id"]
    # Early verification is not a success event even if the geometry happens
    # to be close; the supervisor rejects it outside GOAL_VERIFYING.
    early = json.loads(supervisor.verify_reference_goal(task_id))
    assert early["directive"]["kind"] == "REJECT_EVENT"
    assert "REPORT_SUCCESS" not in json.dumps(early)
    # The old Agent-authored verification tool is not exposed.
    assert not hasattr(supervisor, "record_navigation_goal_verification")
    assert not hasattr(supervisor, "report_navigation_event")
    assert not hasattr(supervisor, "start_navigation_task")
    assert not hasattr(supervisor, "reference_vln_execute")


def test_public_tools_are_only_the_high_level_surface() -> None:
    expected = {
        "observe_reference_navigation",
        "start_reference_navigation",
        "advance_reference_navigation",
        "recover_reference_navigation",
        "get_reference_navigation_status",
        "verify_reference_goal",
        "stop_reference_navigation",
    }
    exposed = {
        name for name in dir(ReferenceNavigationTaskSupervisorSkill)
        if getattr(getattr(ReferenceNavigationTaskSupervisorSkill, name),
                   "__skill__", False)
    }
    assert exposed == expected
    assert list(getattr(
        ReferenceNavigationTaskSupervisorSkill.advance_reference_navigation,
        "__skill_uses__", ())) == ["movement"]
    assert getattr(
        ReferenceNavigationTaskSupervisorSkill.advance_reference_navigation,
        "__skill_lifecycle__", "instant") == "instant"


def test_emergency_cancel_is_independent_and_final(make) -> None:
    supervisor, _runtime = make()
    started = json.loads(supervisor.start_reference_navigation(
        "Walk forward."))
    task_id = started["task_id"]
    cancelled = supervisor.cancel_reference_navigation("TEST_EXTERNAL_STOP")
    assert cancelled["cancelled"] is True
    assert cancelled["task_id"] == task_id
    # External cancel does not require an Agent LLM request.
    assert supervisor.reference_skill._sessions[task_id].stopped is True
    stopped = json.loads(supervisor.stop_reference_navigation(task_id))
    assert stopped["status"] == "STOPPED"


def test_restarting_does_not_reset_reference_budget(make) -> None:
    supervisor, _runtime = make()
    started = json.loads(supervisor.start_reference_navigation(
        "Walk forward."))
    task_id = started["task_id"]
    reference = supervisor.reference_skill
    session = reference._sessions[task_id]
    session.budget.try_acquire()
    assert session.budget.snapshot()["used"] == 1
    second = reference.create_episode("Walk forward.", "new-task")
    assert second["error"] == "episode_already_created"
    assert reference._sessions[task_id].budget.snapshot()["used"] == 1
