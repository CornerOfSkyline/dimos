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

"""M2-03-GATE-RC: the three review corrections, RED first.

P1 — SkillSelector grounding constraints:
- a PENDING (not just UNRESOLVED) subtask with grounded=False must never
  route COORDINATE motion (the GATE code only guarded UNRESOLVED — the
  archived policy-mode live run routed move_to on grounded=False, the
  defect reproduced live);
- semantic VLN IS allowed ungrounded, but only with a LEGAL instruction
  (a blank string is not one);
- with no executable route the selector falls back to observe/await
  clarification (not an empty string);
- a real dual-candidate subtask routes DIFFERENTLY by groundedness.

P2 — feedback identity:
- RUNNING/STOPPING snapshots are identity-checked too (an unrelated
  run's interim report must not flip this subtask to RUNNING);
- an UNRELATED run's CANCELLED snapshot cannot forge this task's
  cancellation; a user cancel from the BOUND run keeps top priority;
- a terminal success snapshot without time evidence (finished_at) is
  not success evidence;
- an unbound result adjudicates nothing;
- a rejected snapshot does not consume an attempt;
- synchronous tools (move_to) use CALL identity (bind_call): their
  results carry no VLN run_id, and a run-snapshot masquerade is
  rejected — the driver's fabricated "DRIVER_MOVE_TO_ANALOGUE" run
  was exactly that masquerade, now structurally impossible.
"""

from __future__ import annotations

import time
from typing import Any

from dimos.navigation.experimental.mission_planner import (
    SkillSelector,
    Subtask,
    SubtaskState,
)


def _travel(state: SubtaskState = SubtaskState.PENDING) -> Subtask:
    return Subtask(
        subtask_id="st-1", goal="travel to target",
        candidates=["move_to", "active_vln"],
        args={"x": 1.0, "y": 2.0},
        success_criterion="pose within 0.5 m of target",
        state=state,
    )


# -- P1: grounding constraints ---------------------------------------------------


def test_pending_ungrounded_subtask_never_routes_coordinate_motion() -> None:
    """PENDING (grounded by the planner, then the brain reports the target
    is NOT actually grounded): coordinate motion must be refused. The GATE
    code only guarded UNRESOLVED — a PENDING subtask routed move_to
    (RED)."""
    sel = SkillSelector()
    st = _travel(SubtaskState.PENDING)
    skill, reason = sel.select(st, grounded=False)
    assert skill != "move_to", f"ungrounded coordinate motion routed: {reason}"
    assert skill == "observe"


def test_ungrounded_semantic_vln_with_legal_instruction_routes() -> None:
    """grounded=False is exactly the semantic VLN case: allowed, with a
    legal instruction."""
    sel = SkillSelector()
    st = Subtask(
        subtask_id="st-1", goal="go to the sofa area",
        candidates=["active_vln"],
        args={"instruction": "walk to the sofa and stop"},
        success_criterion="sofa visible in the observation",
    )
    skill, reason = sel.select(st, grounded=False)
    assert skill == "active_vln", reason


def test_blank_instruction_is_not_a_legal_instruction() -> None:
    """A whitespace-only instruction is not legal: the VLN candidate is
    refused and the selector falls back to observe (RED: the GATE code
    validated only name/type, so '   ' passed)."""
    sel = SkillSelector()
    st = Subtask(
        subtask_id="st-1", goal="go somewhere",
        candidates=["active_vln"],
        args={"instruction": "   "},
        success_criterion="c",
    )
    skill, reason = sel.select(st, grounded=False)
    assert skill == "observe", f"blank instruction routed {skill!r}: {reason}"


def test_no_executable_route_falls_back_to_observe() -> None:
    """Nothing validates (coords but ungrounded, no VLN instruction):
    the routing answer is observe / await clarification — never an empty
    skill the caller might mistake for 'no opinion' (RED: returned '')."""
    sel = SkillSelector()
    st = Subtask(
        subtask_id="st-1", goal="go",
        candidates=["move_to", "active_vln"],
        args={"x": 1.0, "y": 2.0},
        success_criterion="c",
    )
    skill, reason = sel.select(st, grounded=False)
    assert skill == "observe"
    assert "clarification" in reason or "observe" in reason


def test_dual_candidate_grounding_divergence() -> None:
    """The real dual-candidate subtask (move_to + active_vln, move_to
    args): grounded=True routes the verifiable coordinate navigation;
    grounded=False refuses it and falls back to observe — the SAME
    subtask routes differently by the grounding fact alone."""
    sel = SkillSelector()
    st_grounded = _travel(SubtaskState.PENDING)
    skill_true, reason_true = sel.select(st_grounded, grounded=True)
    st_ungrounded = _travel(SubtaskState.PENDING)
    skill_false, _ = sel.select(st_ungrounded, grounded=False)
    assert skill_true == "move_to"
    assert "Scenario B" in reason_true
    assert skill_false == "observe"


def test_dual_candidate_semantic_args_route_vln_when_ungrounded() -> None:
    """Dual-candidate with VLN-shaped args: move_to cannot validate
    (no x/y), the legal instruction routes the semantic VLN — allowed
    precisely because VLN grounds its own target visually."""
    sel = SkillSelector()
    st = Subtask(
        subtask_id="st-1", goal="go to the sofa",
        candidates=["move_to", "active_vln"],
        args={"instruction": "walk to the sofa"},
        success_criterion="sofa visible",
    )
    skill, _ = sel.select(st, grounded=False)
    assert skill == "active_vln"


# -- P2: feedback identity -------------------------------------------------------


def _bound(st: Subtask, run_id: str = "run-A", at: float | None = None) -> Subtask:
    st.bind_run(run_id, at=at if at is not None else time.time())
    return st


def _snap(state: str, run_id: str = "run-A", **extra: Any) -> dict[str, Any]:
    return {"run_id": run_id, "state": state, "finished_at": time.time() + 1.0,
            **extra}


def test_running_snapshot_identity_is_checked() -> None:
    """An unrelated run's RUNNING report must not flip this subtask to
    RUNNING (RED: the GATE exempted RUNNING/STOPPING from identity)."""
    sel = SkillSelector()
    st = _bound(_travel())
    state, why = sel.adjudicate(
        st, "active_vln",
        _snap("RUNNING", run_id="run-B"),  # interim, wrong run
        criterion_check=lambda obs: False,
    )
    assert state != SubtaskState.RUNNING
    assert st.state == SubtaskState.PENDING  # unchanged
    assert "ignored" in why


def test_cancel_from_unrelated_run_cannot_forge_cancellation() -> None:
    """A CANCELLED snapshot from a DIFFERENT run must not cancel THIS
    subtask (RED: the GATE honored any CANCELLED regardless of identity —
    a leftover run's cancellation could kill the current mission)."""
    sel = SkillSelector()
    st = _bound(_travel())
    state, _ = sel.adjudicate(
        st, "active_vln",
        _snap("CANCELLED", run_id="run-B", termination_reason="USER_CANCELLED"),
        criterion_check=lambda obs: True,
    )
    assert state != SubtaskState.CANCELLED
    assert st.state != SubtaskState.CANCELLED


def test_cancel_from_the_bound_run_still_wins() -> None:
    """The user's cancel, reported by THIS attempt's run, keeps the
    highest priority — beats every criterion."""
    sel = SkillSelector()
    st = _bound(_travel())
    state, why = sel.adjudicate(
        st, "active_vln",
        _snap("CANCELLED", run_id="run-A", termination_reason="USER_CANCELLED"),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.CANCELLED
    assert why == "user cancelled"


def test_unbound_result_adjudicates_nothing() -> None:
    """No binding (neither run nor call) -> the result belongs to no
    attempt of this subtask: not evidence for anything (RED: the GATE
    adjudicated unbound snapshots)."""
    sel = SkillSelector()
    st = _travel()
    state, why = sel.adjudicate(
        st, "active_vln",
        _snap("COMPLETED", run_id="run-X", termination_reason="POLICY_STOP"),
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.UNCERTAIN
    assert "binding" in why


def test_terminal_success_requires_time_evidence() -> None:
    """A COMPLETED snapshot without finished_at lacks the time evidence
    tying it to this attempt: never success (RED)."""
    sel = SkillSelector()
    st = _bound(_travel())
    state, why = sel.adjudicate(
        st, "move_to",
        {"run_id": "run-A", "state": "COMPLETED",
         "termination_reason": "GOAL_REACHED"},  # no finished_at
        criterion_check=lambda obs: True,
    )
    assert state != SubtaskState.SUCCEEDED
    assert "time evidence" in why


def test_stale_finished_at_still_blocks_success() -> None:
    """Guard (GATE behavior kept): finished_at BEFORE the attempt's
    binding is stale — not success evidence."""
    attempt_at = time.time()
    sel = SkillSelector()
    st = _bound(_travel(), at=attempt_at)
    state, _ = sel.adjudicate(
        st, "move_to",
        {"run_id": "run-A", "state": "COMPLETED",
         "termination_at": "x", "finished_at": attempt_at - 3600.0},
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.UNCERTAIN


def test_rejected_snapshot_does_not_consume_an_attempt() -> None:
    """An identity-rejected snapshot is not an attempt: a stray poll from
    a wrong run must not eat the retry budget (RED: attempts incremented
    before the identity gate)."""
    sel = SkillSelector()
    st = _bound(_travel())
    before = st.attempts
    sel.adjudicate(
        st, "active_vln",
        _snap("COMPLETED", run_id="run-B"),
        criterion_check=lambda obs: True,
    )
    assert st.attempts == before


# -- P2: synchronous call identity -------------------------------------------------


def _call_result(completed: bool, tool_result: str = "") -> dict[str, Any]:
    return {"call_completed": completed, "tool_result": tool_result,
            "distance_to_anchor_m": 0.1}


def test_move_to_call_identity_adjudicates() -> None:
    """A synchronous tool result (bound as a CALL, no VLN run): completed
    + criterion -> SUCCEEDED via call identity. The GATE driver achieved
    this only by FABRICATING a VLN run ('DRIVER_MOVE_TO_ANALOGUE') —
    bind_call makes the honest path first-class (RED: no bind_call)."""
    sel = SkillSelector()
    st = _travel()
    st.bind_call(at=time.time())
    state, why = sel.adjudicate(
        st, "move_to",
        _call_result(True, "Navigation goal reached. Robot is at ..."),
        criterion_check=lambda obs: obs["distance_to_anchor_m"] <= 0.5,
    )
    assert state == SubtaskState.SUCCEEDED, why
    assert "call" in why


def test_move_to_call_failure_stays_failed_even_with_criterion() -> None:
    """A synchronous call that did not complete stays FAILED even when
    the pose criterion is satisfied (the same anti-overturn rule as VLN
    runs, on the call-identity path)."""
    sel = SkillSelector()
    st = _travel()
    st.bind_call(at=time.time())
    state, _ = sel.adjudicate(
        st, "move_to",
        _call_result(False, "Navigation was cancelled or failed."),
        criterion_check=lambda obs: True,  # coincidental tolerance
    )
    assert state == SubtaskState.FAILED
    joined = " ".join(st.evidence)
    assert "conflict" in joined.lower()


def test_move_to_call_rejects_run_snapshot_masquerade() -> None:
    """A CALL-bound attempt fed a VLN run snapshot is a fabricated
    identity (the archived 'DRIVER_MOVE_TO_ANALOGUE' runs were exactly
    this shape): rejected, never success."""
    sel = SkillSelector()
    st = _travel()
    st.bind_call(at=time.time())
    state, why = sel.adjudicate(
        st, "move_to",
        {"run_id": "fabricated", "state": "COMPLETED",
         "finished_at": time.time() + 1.0},
        criterion_check=lambda obs: True,
    )
    assert state == SubtaskState.UNCERTAIN
    assert st.attempts == 0  # the masquerade consumed nothing
    assert "fabricated" in why or "run_id" in why


def test_call_without_criterion_is_uncertain() -> None:
    sel = SkillSelector()
    st = _travel()
    st.bind_call(at=time.time())
    state, _ = sel.adjudicate(
        st, "move_to",
        _call_result(True, "Navigation goal reached."),
        criterion_check=lambda obs: False,
    )
    assert state == SubtaskState.UNCERTAIN
