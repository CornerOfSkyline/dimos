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

"""M2-03-GATE P2: parameter and budget validation.

Seven required coverage areas (task §4):
1. required-parameter checks (a move_to without coordinates never validates)
2. primitive type checks (a string coordinate is a routing error)
3. finite/range checks (NaN, inf, absurd coordinates/degrees rejected)
4. per-candidate argument validation (each candidate's OWN signature)
5. an ungrounded target cannot produce an unvalidated coordinate motion call
6. illegal LLM-proposed budgets never enter a valid MissionPlan
7. malformed LLM proposals degrade safely (no exception, template used)

All pure-library: zero motion side effects, no MCP entry point (the
module has none — asserted structurally).
"""

from __future__ import annotations

from typing import Any

import pytest

from dimos.navigation.experimental.mission_planner import (
    MissionPlanner,
    SkillCapabilityTable,
    SkillSelector,
    Subtask,
    SubtaskState,
)

# -- 1. required parameters ------------------------------------------------------


def test_move_to_requires_coordinates() -> None:
    """A move_to call without x/y never validates (pre-GATE: passed —
    only unknown names were checked)."""
    table = SkillCapabilityTable()
    ok, err = table.validate_call("move_to", {})
    assert not ok
    assert "missing" in err and "x" in err
    ok, err = table.validate_call("move_to", {"x": 1.0})  # y missing
    assert not ok and "y" in err


def test_vln_requires_instruction() -> None:
    ok, err = SkillCapabilityTable().validate_call("active_vln", {})
    assert not ok and "instruction" in err


def test_optional_none_args_pass() -> None:
    """Explicit None for optional params (move_to degrees/relative) is
    the real signature's default — passes."""
    ok, _ = SkillCapabilityTable().validate_call(
        "move_to", {"x": 1.0, "y": 2.0, "degrees": None, "relative": None})
    assert ok


# -- 2. primitive types -----------------------------------------------------------


def test_string_coordinate_rejected() -> None:
    ok, err = SkillCapabilityTable().validate_call(
        "move_to", {"x": "1.0", "y": 2.0})
    assert not ok and "float" in err and "str" in err


def test_bool_where_float_rejected() -> None:
    ok, _ = SkillCapabilityTable().validate_call(
        "move_to", {"x": True, "y": 2.0})
    assert not ok


def test_relative_must_be_bool() -> None:
    ok, _ = SkillCapabilityTable().validate_call(
        "move_to", {"x": 1.0, "y": 2.0, "relative": "yes"})
    assert not ok
    ok, _ = SkillCapabilityTable().validate_call(
        "move_to", {"x": 1.0, "y": 2.0, "relative": True})
    assert ok


def test_look_out_for_takes_a_list() -> None:
    ok, _ = SkillCapabilityTable().validate_call(
        "look_out_for", {"description_of_things": "person"})
    assert not ok
    ok, _ = SkillCapabilityTable().validate_call(
        "look_out_for", {"description_of_things": ["person"]})
    assert ok


# -- 3. finite / range ------------------------------------------------------------


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf"), 1e9])
def test_nonfinite_or_absurd_coordinates_rejected(bad: float) -> None:
    ok, _ = SkillCapabilityTable().validate_call(
        "move_to", {"x": bad, "y": 0.0})
    assert not ok


def test_degree_range_enforced() -> None:
    ok, _ = SkillCapabilityTable().validate_call(
        "move_to", {"x": 0.0, "y": 0.0, "degrees": 720.0})
    assert not ok
    ok, _ = SkillCapabilityTable().validate_call(
        "move_to", {"x": 0.0, "y": 0.0, "degrees": 90.0})
    assert ok


# -- 4. per-candidate validation ----------------------------------------------------


def test_each_candidate_validated_against_its_own_signature() -> None:
    """A subtask with two candidates: the args validate for one and not
    the other — the selector only routes to the one whose OWN signature
    they fit (pre-GATE validated against the primary only)."""
    sel = SkillSelector()
    st = Subtask(
        subtask_id="st-1", goal="go",
        # navigate_with_text takes 'query'; the args are move_to-shaped:
        candidates=["navigate_with_text", "move_to"],
        args={"x": 1.0, "y": 2.0},
        success_criterion="pose at target",
    )
    skill, _reason = sel.select(st, grounded=True)
    assert skill == "move_to"  # navigate_with_text rejected: x/y not its args


def test_wrong_args_for_all_candidates_refuses_to_route() -> None:
    sel = SkillSelector()
    st = Subtask(
        subtask_id="st-1", goal="go",
        candidates=["navigate_with_text"],  # wants 'query'
        args={"x": 1.0, "y": 2.0},
        success_criterion="c",
    )
    skill, reason = sel.select(st, grounded=True)
    # RC: no candidate accepts these args -> the observe/clarify fallback
    # (an empty-string route was a no-op the caller could mistake for
    # 'no opinion'; the fallback is an executable, safe answer)
    assert skill == "observe"
    assert "no executable route" in reason


# -- 5. ungrounded target -> no coordinate motion ------------------------------------


def test_ungrounded_target_yields_no_coordinate_motion_call() -> None:
    """An UNRESOLVED (ungrounded) travel subtask with move_to first in
    candidates: no motion route — observe (or nothing) is recommended;
    the plan never carries an unvalidated coordinate call for it."""
    sel = SkillSelector()
    st = Subtask(
        subtask_id="st-1", goal="go",
        candidates=["move_to"],
        args={"x": 1.0, "y": 2.0},  # coordinates that were never grounded
        success_criterion="c",
    )
    st.state = SubtaskState.UNRESOLVED
    skill, _ = sel.select(st, grounded=False)
    assert skill != "move_to"


def test_planner_unresolved_subtask_keeps_args_empty() -> None:
    """The planner's validation drops args for a rejected subtask — an
    ungrounded target never leaves a live-looking coordinate call behind
    (pre-GATE already did this for signature failures; locked now)."""
    proposal = {
        "subtasks": [
            {"goal": "go", "candidates": ["move_to"],
             "args": {"x": 5.0, "y": float("nan")},  # nonfinite -> rejected
             "success_criterion": "pose"},
        ],
    }
    plan = MissionPlanner(llm_decompose=lambda t, s: proposal).plan("x")
    st = plan.subtasks[0]
    assert st.state == SubtaskState.UNRESOLVED
    assert st.args == {}


# -- 6. illegal budgets never enter a valid plan ---------------------------------------


@pytest.mark.parametrize("bad", [-5.0, 0.0, 1e12, "soon", None])
def test_illegal_time_budgets_fall_back_to_default(bad: Any) -> None:
    proposal = {"subtasks": [], "time_budget_s": bad}
    plan = MissionPlanner(llm_decompose=lambda t, s: proposal).plan("x")
    assert plan.time_budget_s == 600.0  # the safe default, not the proposal


@pytest.mark.parametrize("bad", [0, -3, 99, "many", 2.7])
def test_illegal_attempt_budgets_fall_back_to_default(bad: Any) -> None:
    proposal = {"subtasks": [], "max_subtask_attempts": bad}
    plan = MissionPlanner(llm_decompose=lambda t, s: proposal).plan("x")
    assert plan.max_subtask_attempts == 2


def test_legal_budgets_are_kept() -> None:
    proposal = {"subtasks": [], "time_budget_s": 120.0, "max_subtask_attempts": 3}
    plan = MissionPlanner(llm_decompose=lambda t, s: proposal).plan("x")
    assert plan.time_budget_s == 120.0
    assert plan.max_subtask_attempts == 3


# -- 7. malformed proposals degrade safely -----------------------------------------------


@pytest.mark.parametrize("garbage", [
    "a string proposal",
    42,
    ["list", "of", "things"],
    {"subtasks": "not-a-list"},
    {"subtasks": [{"goal": "x"}, "not-a-dict"]},
])
def test_malformed_proposal_degrades_to_template(garbage: Any) -> None:
    """A malformed proposal NEVER raises; the deterministic template is
    used and the degradation reason is recorded."""
    plan = MissionPlanner(llm_decompose=lambda t, s: garbage).plan("go there")
    assert plan.subtasks  # the template ran
    assert "failed" in plan.plan_reason or "malformed" in plan.plan_reason
    # the template's own shape is intact:
    assert plan.subtasks[0].state == SubtaskState.UNRESOLVED


def test_none_proposal_uses_template_silently() -> None:
    plan = MissionPlanner(llm_decompose=lambda t, s: None).plan("x")
    assert plan.subtasks and "template" in plan.plan_reason


# -- purity (no MCP entry, no motion surface) ----------------------------------------------


def test_module_has_no_mcp_or_motion_surface() -> None:
    """Structural: the planner module exposes no MCP client, no request
    call, no velocity publish — the purity contract of the library."""
    import ast

    import dimos.navigation.experimental.mission_planner as m

    tree = ast.parse(open(m.__file__, encoding="utf-8").read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            node.value = ""  # blank docstrings/comments text
    code = ast.dump(tree)
    for banned in ("mcp", "requests", "tele_cmd_vel", "publish",
                   "CAP_MOVEMENT", "RpcCall", "call_tool", "tools/call"):
        assert banned not in code, f"planner module touches {banned}"


def test_planning_stays_side_effect_free_with_validation() -> None:
    """The hardened validation changes nothing about purity: planning
    mutates no table, no shared state (the GATE purity re-check)."""
    table = SkillCapabilityTable()
    names_before = sorted(table.names())
    planner = MissionPlanner(table=table, llm_decompose=lambda t, s: {
        "subtasks": [{"goal": "g", "candidates": ["move_to"],
                      "args": {"x": float("nan"), "y": 1.0},
                      "success_criterion": "c"}],
        "time_budget_s": -1,
    })
    planner.plan("anything")
    assert sorted(table.names()) == names_before
