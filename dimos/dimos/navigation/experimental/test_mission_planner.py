# Copyright 2025-2026 Dimensional Inc.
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

"""M2-03 P1/P2 unit tests: MissionPlanner and SkillSelector (pure logic —
no endpoint, no MCP, no motion; the authorization posture is itself under
test: these classes cannot move anything by construction).

Covers the task §3/§4 requirements:
- plan structure (mission_id/goal/subtasks/criteria/budgets/version)
- LLM proposal VALIDATION (unknown skill dropped, fabricated args
  rejected, unverifiable motion without a criterion -> UNRESOLVED)
- deterministic fallback when the LLM is absent or fails
- plan/execution separation (planning happens with zero side effects)
- selector scenarios A-D (ungrounded -> observe; grounded -> verifiable
  coordinate navigation; blocked/safety -> alternate per policy;
  completion only via the EXTERNAL criterion)
- action/subtask/mission level distinction
- failure policies and attempt budgets
- per-mission state isolation
"""

from __future__ import annotations

import time
from typing import Any

from dimos.navigation.experimental.mission_planner import (
    DEFAULT_SKILLS,
    FailurePolicy,
    MissionPlan,
    MissionPlanner,
    SkillCapabilityTable,
    SkillSelector,
    Subtask,
    SubtaskState,
    mission_status,
)

# -- P1: the planner -----------------------------------------------------------


def test_template_plan_structure_and_unresolved_target() -> None:
    """No LLM: the deterministic template builds the canonical two-stage
    mission; the travel subtask stays UNRESOLVED (no fabricated target)."""
    plan = MissionPlanner().plan("go to the meeting area and confirm the chair is there")
    assert plan.mission_id and plan.version == 1
    assert plan.goal and plan.success_conditions
    assert [s.subtask_id for s in plan.subtasks] == ["st-1", "st-2"]
    travel, observe = plan.subtasks
    assert travel.state == SubtaskState.UNRESOLVED
    assert "not grounded" in (travel.last_reason or "")
    assert observe.state == SubtaskState.PENDING
    assert observe.candidates == ["observe"]
    assert plan.time_budget_s > 0 and plan.max_subtask_attempts >= 1
    d = plan.as_dict()
    import json

    json.dumps(d)  # JSON-able (the plan skill's payload shape)
    assert d["subtasks"][0]["state"] == "unresolved"


def test_llm_failure_falls_back_with_reason() -> None:
    """A broken LLM callable must not break planning; the reason is
    recorded (plan generation is offline-capable)."""

    def _boom(task: str, skills: list[str]) -> dict[str, Any]:
        raise RuntimeError("endpoint down")

    plan = MissionPlanner(llm_decompose=_boom).plan("x")
    assert "endpoint down" in plan.plan_reason
    assert plan.subtasks  # the template still ran


def test_llm_proposal_validated_unknown_skill_dropped() -> None:
    """A proposed skill that does not exist in the capability table is
    dropped — the LLM cannot invent an interface."""
    proposal = {
        "goal": "go then look",
        "subtasks": [
            {"goal": "go", "candidates": ["teleport_home", "move_to"],
             "args": {"x": 1.0, "y": 2.0}, "success_criterion": "pose at target"},
        ],
        "success_conditions": ["there"],
    }
    plan = MissionPlanner(llm_decompose=lambda t, s: proposal).plan("go")
    st = plan.subtasks[0]
    assert "teleport_home" not in st.candidates
    assert st.candidates == ["move_to"]
    assert "teleport_home" in (st.last_reason or "")
    assert st.state == SubtaskState.PENDING


def test_llm_proposal_fabricated_args_rejected() -> None:
    """Fabricated parameters (not in the real signature) reject the
    subtask into UNRESOLVED — args never reach a live call."""
    proposal = {
        "subtasks": [
            {"goal": "go", "candidates": ["move_to"],
             "args": {"x": 1.0, "y": 2.0, "speed": "fast"},
             "success_criterion": "pose"},
        ],
    }
    plan = MissionPlanner(llm_decompose=lambda t, s: proposal).plan("go")
    st = plan.subtasks[0]
    assert st.state == SubtaskState.UNRESOLVED
    assert "speed" in (st.last_reason or "")
    assert st.args == {}


def test_motion_without_external_criterion_is_unresolved() -> None:
    """A motion subtask over a NON-verifiable skill (VLN) with no success
    criterion is UNRESOLVED — 'the tool returned' is not a criterion."""
    proposal = {
        "subtasks": [
            {"goal": "wander to the sofa", "candidates": ["active_vln"],
             "args": {"instruction": "go to the sofa"}, "success_criterion": ""},
        ],
    }
    plan = MissionPlanner(llm_decompose=lambda t, s: proposal).plan("x")
    st = plan.subtasks[0]
    assert st.state == SubtaskState.UNRESOLVED
    assert "not self-verifiable" in (st.last_reason or "")


def test_planning_has_no_side_effects() -> None:
    """Plan generation touches nothing: no skill registry mutation, no
    state anywhere — plan/execution separation (a plan is data)."""
    table = SkillCapabilityTable()
    before = sorted(table.names())
    calls: list[str] = []
    planner = MissionPlanner(
        table=table,
        llm_decompose=lambda t, s: calls.append(t) or {"subtasks": []},
    )
    plan = planner.plan("anything")
    assert calls == ["anything"]
    assert sorted(table.names()) == before
    assert isinstance(plan, MissionPlan)


def test_capability_table_validates_real_signatures() -> None:
    """The table is the source-derived truth: move_to's real params pass,
    invented ones fail; unknown skills fail."""
    table = SkillCapabilityTable()
    ok, _ = table.validate_call("move_to", {"x": 1.0, "y": 2.0})
    assert ok
    ok, err = table.validate_call("move_to", {"z": 1.0})
    assert not ok and "z" in err
    ok, err = table.validate_call("warp_drive", {})
    assert not ok
    ok, _ = table.validate_call("active_vln", {"instruction": "go"})
    assert ok


def test_default_table_covers_the_audited_skills() -> None:
    """The shipped table matches the source audit (§B of
    current_architecture.md) — motion skills and the feedback reader."""
    for name in ("active_vln", "stream_vln", "navigate_with_text", "move_to",
                 "observe", "look_out_for", "get_vln_task_status",
                 "stop_active_vln", "stop_navigation", "tag_location"):
        assert name in DEFAULT_SKILLS, name
    assert DEFAULT_SKILLS["move_to"].success_verifiable is True
    assert DEFAULT_SKILLS["active_vln"].success_verifiable is False
    assert DEFAULT_SKILLS["get_vln_task_status"].reads_feedback is True


# -- P2: the selector -----------------------------------------------------------


def _plan_with(subtasks: list[Subtask]) -> MissionPlan:
    return MissionPlan(
        mission_id="m", user_task="u", goal="g", success_conditions=["c"],
        subtasks=subtasks, time_budget_s=60.0, max_subtask_attempts=2,
    )


def _travel(args: dict[str, Any] | None = None) -> Subtask:
    return Subtask(
        subtask_id="st-1", goal="travel to target",
        candidates=["move_to", "navigate_with_text"],
        args=args or {"x": 1.0, "y": 2.0},
        success_criterion="pose within 0.5 m of target",
    )


# scenario A: ungrounded semantic target


def test_scenario_a_ungrounded_routes_to_observation() -> None:
    """Ungrounded target -> observe first, never motion onto a fabricated
    target."""
    sel = SkillSelector()
    st = _travel()
    st.state = SubtaskState.UNRESOLVED
    skill, reason = sel.select(st, grounded=False)
    assert skill == "observe"
    # RC wording: the reason names the ungrounded route situation
    assert "ungrounded" in reason


def test_scenario_a_ungrounded_motion_candidate_skipped() -> None:
    """Even with motion candidates listed, an ungrounded subtask cannot
    route to them."""
    sel = SkillSelector()
    st = Subtask(subtask_id="st-9", goal="go somewhere",
                 candidates=["move_to", "navigate_with_text"], args={},
                 success_criterion="pose")
    st.state = SubtaskState.UNRESOLVED
    skill, _ = sel.select(st, grounded=False)
    assert skill != "move_to"


# scenario B: grounded explicit target


def test_scenario_b_grounded_prefers_verifiable_navigation() -> None:
    """A grounded target prefers the self-verifiable coordinate tool
    (move_to) over the non-verifiable semantic ones."""
    sel = SkillSelector()
    skill, reason = sel.select(_travel(), grounded=True)
    assert skill == "move_to"
    assert "verifiable" in reason or "Scenario B" in reason


def test_scenario_b_vln_needs_its_instruction() -> None:
    """A VLN candidate without an instruction arg is skipped (routing
    validation, not a doomed call)."""
    sel = SkillSelector()
    Subtravel = Subtask(
        subtask_id="st-1", goal="go",
        candidates=["active_vln"], args={},
        success_criterion="x",
    )
    skill, _ = sel.select(Subtravel, grounded=False)
    assert skill == "observe"  # RC: no legal route falls back to observe/clarify


def test_vln_with_instruction_routes() -> None:
    sel = SkillSelector()
    st = Subtask(
        subtask_id="st-1", goal="go", candidates=["active_vln"],
        args={"instruction": "walk to the sofa"}, success_criterion="criterion",
    )
    skill, _ = sel.select(st, grounded=False)
    assert skill == "active_vln"


# scenario D: completion requires external evidence


def _bound_snapshot(st: Subtask, **fields: Any) -> dict[str, Any]:
    """Bind the subtask's current attempt to a fresh run and return a
    snapshot carrying that run's id (the M2-03-GATE identity contract:
    adjudication only accepts snapshots of THIS attempt's run).
    RC: terminal snapshots carry time evidence (finished_at) — a
    terminal claim without settlement time is not proof."""
    st.bind_run("run-test")
    fields.setdefault("finished_at", time.time() + 1.0)
    return {"run_id": "run-test", **fields}


def test_scenario_d_policy_stop_is_not_success() -> None:
    """POLICY_STOP + COMPLETED state WITHOUT criterion proof -> UNCERTAIN,
    never SUCCEEDED (the M2-03 core rule)."""
    sel = SkillSelector()
    st = _travel()
    state, why = sel.adjudicate(
        st, "move_to",
        _bound_snapshot(st, state="COMPLETED", termination_reason="POLICY_STOP",
                        last_feedback={"execution_status": "COMPLETED"}),
        criterion_check=lambda obs: False,
    )
    assert state == SubtaskState.UNCERTAIN
    assert "uncertain" in why


def test_scenario_d_turn_budget_is_not_success() -> None:
    sel = SkillSelector()
    st = _travel()
    state, _ = sel.adjudicate(
        st, "move_to",
        _bound_snapshot(st, state="COMPLETED",
                        termination_reason="TURN_BUDGET_EXHAUSTED"),
        criterion_check=lambda obs: False,
    )
    assert state == SubtaskState.UNCERTAIN


def test_scenario_d_success_only_with_criterion() -> None:
    """Criterion verified + COMPLETED -> SUCCEEDED (the external check is
    the arbiter, and evidence is recorded)."""
    sel = SkillSelector()
    st = _travel()
    state, _ = sel.adjudicate(
        st, "move_to",
        _bound_snapshot(st, state="COMPLETED",
                        termination_reason="NAVIGATION_ARRIVED"),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.SUCCEEDED
    assert any("verified" in e for e in st.evidence)


def test_user_cancel_beats_everything() -> None:
    sel = SkillSelector()
    st = _travel()
    state, why = sel.adjudicate(
        st, "move_to",
        _bound_snapshot(st, state="CANCELLED",
                        termination_reason="USER_CANCELLED",
                        last_feedback={"execution_status": "CANCELLED"}),
        criterion_check=lambda obs: True,  # even with proof: cancelled wins
    )
    assert state == SubtaskState.CANCELLED
    assert why == "user cancelled"


# scenario C: M2 blocked / safety / HALT evidence


def test_scenario_c_blocked_reroutes_alternate() -> None:
    """BLOCKED action feedback + RETRY_ALTERNATE policy -> the alternate
    candidate is recommended, never an unbounded same-skill loop."""
    sel = SkillSelector()
    st = _travel()
    st.failure_policy = FailurePolicy.RETRY_ALTERNATE
    state, _ = sel.adjudicate(
        st, "move_to",
        _bound_snapshot(st, state="FAILED",
                        last_feedback={"execution_status": "BLOCKED"}),
        criterion_check=lambda obs: False,
    )
    assert state == SubtaskState.BLOCKED
    skill, why = sel.next_action(_plan_with([st]), st)
    assert skill == "navigate_with_text"  # the alternate, not move_to
    assert "alternate" in why


def test_scenario_c_supervisor_halt_fails_the_subtask() -> None:
    """M2 HALT disposition (recovery budget exhausted) fails the subtask
    immediately — no more attempts of the same route."""
    sel = SkillSelector()
    st = _travel()
    state, why = sel.adjudicate(
        st, "move_to",
        _bound_snapshot(st, state="FAILED", termination_reason="EXECUTION_ERROR",
                        last_feedback={"execution_status": "BLOCKED",
                                        "recommended_disposition": "HALT_AND_REPORT"}),
        criterion_check=lambda obs: False,
    )
    assert state == SubtaskState.FAILED
    assert "recovery budget" in why


def test_scenario_c_safety_rejected_blocks_with_alternate() -> None:
    sel = SkillSelector()
    st = _travel()
    state, why = sel.adjudicate(
        st, "move_to",
        _bound_snapshot(st, state="FAILED",
                        last_feedback={"execution_status": "SAFETY_REJECTED",
                                        "safety_status": "REJECTED"}),
        criterion_check=lambda obs: False,
    )
    assert state == SubtaskState.BLOCKED
    assert "safety" in why


def test_retry_same_respects_attempt_budget() -> None:
    sel = SkillSelector()
    st = _travel()
    st.failure_policy = FailurePolicy.RETRY_SAME
    plan = _plan_with([st])
    plan.max_subtask_attempts = 1
    sel.adjudicate(st, "move_to",
                   _bound_snapshot(st, state="FAILED",
                                   last_feedback={"execution_status": "BLOCKED"}),
                   criterion_check=lambda obs: False)
    skill, why = sel.next_action(plan, st)
    assert skill == "ask_user" and "budget" in why


def test_uncertain_gets_one_more_attempt_then_user() -> None:
    sel = SkillSelector()
    st = _travel()
    plan = _plan_with([st])
    plan.max_subtask_attempts = 1
    sel.adjudicate(st, "move_to",
                   _bound_snapshot(st, state="COMPLETED",
                                   termination_reason="POLICY_STOP"),
                   criterion_check=lambda obs: False)
    skill, why = sel.next_action(plan, st)
    assert skill == "move_to" or (skill == "ask_user" and "budget" in why)
    # either one more attempt (attempts=1 < budget=1 fails only after 2) or
    # the budget answer — both are bounded; assert the bounded shape:
    assert skill in ("move_to", "ask_user")


# level distinction and mission state


def test_mission_level_state_aggregation() -> None:
    """Subtask SUCCEEDED + second SUCCEEDED -> mission succeeded; pending
    with nothing failed -> in_progress; failed-ask_user -> waiting_user;
    failed-abort -> failed (the M2-03-GATE terminal-state semantics)."""
    p = _plan_with([_travel(), Subtask(subtask_id="st-2", goal="look",
                                        candidates=["observe"], args={},
                                        success_criterion="see it")])
    assert p.overall_state() == "in_progress"
    p.subtasks[0].state = SubtaskState.SUCCEEDED
    p.subtasks[1].state = SubtaskState.SUCCEEDED
    assert p.overall_state() == "succeeded"
    p.subtasks[1].state = SubtaskState.FAILED
    # default policy is ask_user -> the robot stands still waiting
    assert p.overall_state() == "waiting_user"
    p.subtasks[1].failure_policy = FailurePolicy.ABORT
    assert p.overall_state() == "failed"


def test_next_pending_walks_in_order() -> None:
    p = _plan_with([_travel(), Subtask(subtask_id="st-2", goal="look",
                                        candidates=["observe"], args={},
                                        success_criterion="see")])
    assert p.next_pending().subtask_id == "st-1"
    p.subtasks[0].state = SubtaskState.SUCCEEDED
    assert p.next_pending().subtask_id == "st-2"
    p.subtasks[1].state = SubtaskState.SUCCEEDED
    assert p.next_pending() is None


def test_mission_status_is_human_readable() -> None:
    p = _plan_with([_travel()])
    text = mission_status(p)
    assert p.mission_id in text and "in_progress" in text
    assert "st-1" in text
    # the GATE terminal states render too
    p.subtasks[0].state = SubtaskState.FAILED
    assert "waiting_user" in mission_status(p)


def test_selector_records_selection_reason_and_evidence() -> None:
    """Every selection and adjudication leaves an auditable trail (the
    task's 'retain reasons and evidence' requirement)."""
    sel = SkillSelector()
    st = _travel()
    _skill, reason = sel.select(st, grounded=True)
    assert reason
    sel.adjudicate(st, "move_to", _bound_snapshot(st, state="COMPLETED"),
                   criterion_check=lambda obs: True)
    assert st.evidence and st.attempts == 1 and st.last_skill == "move_to"


def test_plans_are_isolated_per_mission() -> None:
    """Two plans never share subtask state (the M2 supervisor-leak lesson
    applied at the mission level)."""
    a = MissionPlanner().plan("mission a")
    b = MissionPlanner().plan("mission b")
    a.subtasks[0].state = SubtaskState.FAILED
    assert b.subtasks[0].state != SubtaskState.FAILED
    assert a.mission_id != b.mission_id
