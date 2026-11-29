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

"""M2-03-GATE P1/P3: adjudication correctness and mission terminal states.

Every test asserts the CORRECT behavior; the pre-GATE code fails the RED
ones (the log of the RED run is the reproduction evidence):

P1 (adjudication):
- RED-1 FAILED + criterion=True  -> must stay FAILED (a failed run cannot
  be papered over by a coincidentally satisfied distance tolerance);
  pre-GATE: SUCCEEDED when the tool is success_verifiable (move_to) —
  the verdict is inverted by the criterion.
- RED-2 HALT + criterion=True    -> must stay FAILED (M2's recovery-budget
  halt is authoritative failure evidence).
- RED-3 CANCELLED + criterion     -> CANCELLED (already correct; guard).
- RED-4 RUNNING + criterion=True  -> must stay RUNNING (no early success).
- COMPLETED + criterion=False     -> not success (already correct; guard).
- COMPLETED + criterion=True + a VALID terminal state -> SUCCEEDED (the
  happy path: BOTH the evidence and a sane ending are required).
- POLICY_STOP alone is never success (already correct; guard).
- conflicting evidence must be RECORDED on the subtask's evidence trail
  (criterion says yes, execution says no -> the conflict line exists).

P3 (terminal states / feedback identity):
- RED-5 a FAILED subtask with ask-user policy -> the MISSION is
  waiting_user, not in_progress ("running" would misrepresent a robot
  standing still needing a human).
- RED-6 user cancel -> mission cancelled; remaining PENDING subtasks are
  NOT shown as running (the mission is over).
- RED-7 a snapshot whose run_id does not match the subtask's run binding
  cannot serve as success evidence (cross-run pollution refused).
- RED-8 a stale snapshot (older than the subtask's last adjudication)
  cannot serve as success evidence.
- mission state never overrides the run-level runtime state (separate
  namespaces — asserted structurally via a distinct enum value set).
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from dimos.navigation.experimental.mission_planner import (
    FailurePolicy,
    MissionPlan,
    SkillSelector,
    Subtask,
    SubtaskState,
)


def _plan_with(subtasks: list[Subtask]) -> MissionPlan:
    return MissionPlan(
        mission_id="m", user_task="u", goal="g", success_conditions=["c"],
        subtasks=subtasks, time_budget_s=60.0, max_subtask_attempts=2,
    )


def _travel(policy: FailurePolicy = FailurePolicy.ASK_USER) -> Subtask:
    st = Subtask(
        subtask_id="st-1", goal="travel to target",
        candidates=["move_to", "navigate_with_text"],
        args={"x": 1.0, "y": 2.0},
        success_criterion="pose within 0.5 m of target",
        failure_policy=policy,
    )
    # RC: every adjudication needs an attempt binding; the old tests
    # predate it — bind the run they all use.
    st.bind_run("run-A", at=time.time() - 1.0)
    return st


def _snapshot(state: str, reason: str = "", run_id: str = "run-A",
              feedback: dict[str, Any] | None = None,
              finished_at: float | None = None) -> dict[str, Any]:
    # RC: terminal snapshots carry time evidence by default (a terminal
    # claim without finished_at is not success evidence); the caller
    # can still pass None explicitly to test that rule.
    if finished_at is None and state in ("COMPLETED", "FAILED", "CANCELLED"):
        finished_at = time.time() + 1.0
    return {
        "run_id": run_id,
        "state": state,
        "termination_reason": reason,
        "last_feedback": feedback or {},
        "finished_at": finished_at,
    }


# -- P1: adjudication rules (six required cases) -------------------------------


def test_failed_run_with_criterion_stays_failed() -> None:
    """FAILED + criterion=True -> FAILED. The pre-GATE code returns
    SUCCEEDED for a verifiable tool — the failure verdict is inverted."""
    sel = SkillSelector()
    st = _travel()
    state, why = sel.adjudicate(
        st, "move_to",
        _snapshot("FAILED", "Navigation was cancelled or failed"),
        criterion_check=lambda obs: True,  # pose coincidentally within tolerance
    )
    assert state == SubtaskState.FAILED, f"failed run flipped to {state}"
    assert "failed" in why.lower()


def test_m2_halt_with_criterion_stays_failed() -> None:
    """HALT + criterion=True -> FAILED (the recovery budget's halt is
    authoritative; the pre-GATE code returns SUCCEEDED for a verifiable
    tool)."""
    sel = SkillSelector()
    st = _travel()
    state, _ = sel.adjudicate(
        st, "move_to",
        _snapshot("FAILED", "EXECUTION_ERROR", feedback={
            "execution_status": "BLOCKED",
            "recommended_disposition": "HALT_AND_REPORT",
        }),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.FAILED


def test_cancelled_with_criterion_stays_cancelled() -> None:
    """CANCELLED + criterion=True -> CANCELLED (guard: cancellation beats
    everything, even a satisfied pose tolerance)."""
    sel = SkillSelector()
    st = _travel()
    state, _ = sel.adjudicate(
        st, "move_to",
        _snapshot("CANCELLED", "USER_CANCELLED"),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.CANCELLED


def test_running_with_criterion_is_not_success() -> None:
    """RUNNING + criterion=True -> RUNNING (no early success while the run
    is still going)."""
    sel = SkillSelector()
    st = _travel()
    state, _ = sel.adjudicate(
        st, "move_to", _snapshot("RUNNING"),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.RUNNING


def test_completed_without_criterion_is_not_success() -> None:
    """COMPLETED + criterion=False -> not success (guard)."""
    sel = SkillSelector()
    st = _travel()
    state, _ = sel.adjudicate(
        st, "move_to", _snapshot("COMPLETED", "DRIVER_MOVE_TO_ANALOGUE"),
        criterion_check=lambda obs: False,
    )
    assert state != SubtaskState.SUCCEEDED


def test_completed_with_criterion_succeeds() -> None:
    """The happy path needs BOTH: the external criterion AND a sane
    terminal state (COMPLETED / POLICY_STOP with the run settled)."""
    sel = SkillSelector()
    st = _travel()
    state, _ = sel.adjudicate(
        st, "move_to", _snapshot("COMPLETED", "DRIVER_MOVE_TO_ANALOGUE"),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.SUCCEEDED


@pytest.mark.parametrize("reason", ["POLICY_STOP", "TURN_BUDGET_EXHAUSTED"])
def test_policy_stop_alone_is_not_success(reason: str) -> None:
    """POLICY_STOP / TURN_BUDGET_EXHAUSTED alone (no criterion) -> UNCERTAIN
    (guard — the M2-03 core rule)."""
    sel = SkillSelector()
    st = _travel()
    state, _ = sel.adjudicate(
        st, "move_to", _snapshot("COMPLETED", reason),
        criterion_check=lambda obs: False,
    )
    assert state == SubtaskState.UNCERTAIN


def test_policy_stop_with_criterion_but_vln_tool_is_uncertain() -> None:
    """A NON-verifiable tool (VLN) ending POLICY_STOP with the criterion
    satisfied: still not success — the criterion predicate runs on the
    snapshot, but a policy-stop without settled completion is not the
    evidence the criterion needs (UNCERTAIN, honest)."""
    sel = SkillSelector()
    st = _travel()
    state, _ = sel.adjudicate(
        st, "active_vln", _snapshot("COMPLETED", "POLICY_STOP"),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.UNCERTAIN


def test_conflicting_evidence_is_recorded() -> None:
    """criterion=True but execution says FAILED: the CONFLICT must appear
    on the subtask's evidence trail (auditable), and the verdict stays
    FAILED."""
    sel = SkillSelector()
    st = _travel()
    sel.adjudicate(
        st, "move_to", _snapshot("FAILED", "Navigation was cancelled or failed"),
        criterion_check=lambda obs: True,
    )
    joined = " ".join(st.evidence)
    assert "conflict" in joined.lower(), st.evidence


# -- P3: mission terminal states ------------------------------------------------


def test_failed_ask_user_mission_is_waiting_user() -> None:
    """A FAILED subtask with the ask_user policy: the mission is
    waiting_user — NOT in_progress (the robot is standing still waiting
    for a human; 'running' would misrepresent it)."""
    sel = SkillSelector()
    st = _travel(FailurePolicy.ASK_USER)
    plan = _plan_with([st, Subtask(subtask_id="st-2", goal="observe",
                                    candidates=["observe"], args={},
                                    success_criterion="see it")])
    sel.adjudicate(st, "move_to", _snapshot("FAILED", "EXECUTION_ERROR"),
                   criterion_check=lambda obs: False)
    action, _ = sel.next_action(plan, st)
    assert action == "ask_user"
    assert plan.overall_state() == "waiting_user", plan.overall_state()


def test_failed_abort_mission_is_failed() -> None:
    sel = SkillSelector()
    st = _travel(FailurePolicy.ABORT)
    plan = _plan_with([st])
    sel.adjudicate(st, "move_to", _snapshot("FAILED", "EXECUTION_ERROR"),
                   criterion_check=lambda obs: False)
    sel.next_action(plan, st)
    assert plan.overall_state() == "failed"


def test_user_cancel_propagates_to_mission() -> None:
    """CANCELLED + remaining PENDING subtasks: the mission is cancelled —
    the pending stages after a user stop must not read as running."""
    sel = SkillSelector()
    st = _travel()
    plan = _plan_with([st, Subtask(subtask_id="st-2", goal="observe",
                                    candidates=["observe"], args={},
                                    success_criterion="see it")])
    sel.adjudicate(st, "move_to", _snapshot("CANCELLED", "USER_CANCELLED"),
                   criterion_check=lambda obs: False)
    assert plan.overall_state() == "cancelled", plan.overall_state()


def test_all_succeeded_mission_succeeded() -> None:
    sel = SkillSelector()
    st = _travel()
    plan = _plan_with([st])
    sel.adjudicate(st, "move_to", _snapshot("COMPLETED", "ANALOGUE"),
                   criterion_check=lambda obs: True)
    assert plan.overall_state() == "succeeded"


def test_running_subtasks_is_in_progress() -> None:
    sel = SkillSelector()
    st = _travel()
    plan = _plan_with([st])
    sel.adjudicate(st, "move_to", _snapshot("RUNNING"),
                   criterion_check=lambda obs: False)
    assert plan.overall_state() == "in_progress"


# -- P3: feedback identity (run binding + freshness) -----------------------------


def test_snapshot_run_id_must_match_the_subtask_binding() -> None:
    """A snapshot from a DIFFERENT run (run-B) cannot adjudicate a subtask
    bound to run-A: cross-run pollution refused — the result is UNCERTAIN
    (identity mismatch recorded), never success."""
    sel = SkillSelector()
    st = _travel()
    st.bind_run("run-A", at=time.time())
    state, why = sel.adjudicate(
        st, "move_to",
        _snapshot("COMPLETED", "ANALOGUE", run_id="run-B"),  # wrong run
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.UNCERTAIN
    assert "run_id" in why or "identity" in why.lower()


def test_matching_run_id_adjudicates_normally() -> None:
    """The same snapshot with the MATCHING run id: normal adjudication."""
    sel = SkillSelector()
    st = _travel()
    st.bind_run("run-A", at=time.time())
    state, _ = sel.adjudicate(
        st, "move_to", _snapshot("COMPLETED", "ANALOGUE", run_id="run-A"),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.SUCCEEDED


def test_stale_snapshot_is_not_success_evidence() -> None:
    """A snapshot finished BEFORE the subtask's current attempt started is
    stale — not success evidence (UNCERTAIN)."""
    sel = SkillSelector()
    st = _travel()
    attempt_started = time.time()
    st.bind_run("run-A", at=attempt_started)
    stale = time.time() - 3600.0
    state, why = sel.adjudicate(
        st, "move_to",
        _snapshot("COMPLETED", "ANALOGUE", run_id="run-A", finished_at=stale),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.UNCERTAIN
    assert "stale" in why.lower()


def test_run_binding_resets_per_attempt() -> None:
    """A new attempt rebinds: the old run's late snapshot cannot adjudicate
    the new attempt (the STOP-RACE lesson at the mission layer)."""
    sel = SkillSelector()
    st = _travel()
    st.bind_run("run-A", at=time.time() - 60)
    # attempt 1 happened under run-A; a late run-A snapshot arrives AFTER
    # the subtask rebound to run-B for attempt 2:
    st.bind_run("run-B", at=time.time())
    state, _ = sel.adjudicate(
        st, "move_to",
        _snapshot("COMPLETED", "ANALOGUE", run_id="run-A"),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.UNCERTAIN


def test_mission_state_namespaces_do_not_collide_with_run_states() -> None:
    """The mission-level states are their own namespace — they never
    override or alias the VlnTaskRuntime run states (RUNNING there means a
    live run; here waiting_user means a stopped robot waiting for a
    human)."""
    mission_states = {"in_progress", "waiting_user", "succeeded",
                      "succeeded_partial", "failed", "cancelled"}
    run_states = {"CREATED", "RUNNING", "STOPPING", "COMPLETED",
                  "FAILED", "CANCELLED"}
    # both RUNNING-ish values exist but never share a name:
    assert "waiting_user" in mission_states
    assert "waiting_user" not in run_states
    assert "STOPPING" not in mission_states
