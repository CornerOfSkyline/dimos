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

"""M2-03-MERGE P0: the two directed interface audits (task §P0.6).

Audit 1 — settled subtasks must never re-offer motion through select():
a FAILED/CANCELLED/BLOCKED/SUCCEEDED subtask asking select() previously
got back its last_skill (a MOTION skill name, indistinguishable in shape
from a fresh route). A caller polling during waiting_user could take
that as a new executable route and restart motion. The fix: a settled
subtask routes to a NON-motion answer ("" with the settled reason) —
never a skill name the caller could execute.

Audit 2 — bind_call results are single-use, scoped to their call:
a synchronous call result may adjudicate ONE attempt; re-feeding it (a
second poll, or a retry attempt after a rebind) must be rejected. The
pre-MERGE code kept bound_call=True forever: the same result could be
fed twice (attempts consumed twice), and after a retry rebind (also
bind_call) an OLD call result still adjudicated the NEW attempt —
cross-call/cross-retry reuse, exactly what the task forbids.
"""

from __future__ import annotations

import time
from typing import Any

from dimos.navigation.experimental.mission_planner import (
    SkillSelector,
    Subtask,
    SubtaskState,
)


def _travel() -> Subtask:
    st = Subtask(
        subtask_id="st-1", goal="travel",
        candidates=["move_to", "active_vln"],
        args={"x": 1.0, "y": 2.0},
        success_criterion="pose within 0.5 m",
    )
    st.bind_run("run-A", at=time.time() - 1.0)
    return st


def _call_result(completed: bool) -> dict[str, Any]:
    return {"call_completed": completed, "distance_to_anchor_m": 0.1}


# -- Audit 1: settled subtasks never re-offer motion -------------------------


def test_failed_subtask_select_returns_no_motion_skill() -> None:
    """A FAILED subtask polling select() must NOT get back a motion skill
    name (RED: the pre-MERGE code returned last_skill='move_to')."""
    sel = SkillSelector()
    st = _travel()
    sel.adjudicate(
        st, "move_to",
        {"run_id": "run-A", "state": "FAILED", "termination_reason": "EXECUTION_ERROR",
         "finished_at": time.time() + 1.0},
        criterion_check=lambda obs: False,
    )
    assert st.state == SubtaskState.FAILED
    skill, reason = sel.select(st, grounded=True)
    assert skill not in ("move_to", "active_vln"), (
        f"settled subtask re-offered motion skill {skill!r}: {reason}"
    )


def test_cancelled_subtask_select_returns_no_motion_skill() -> None:
    sel = SkillSelector()
    st = _travel()
    sel.adjudicate(
        st, "move_to",
        {"run_id": "run-A", "state": "CANCELLED", "termination_reason": "USER_CANCELLED",
         "finished_at": time.time() + 1.0},
        criterion_check=lambda obs: False,
    )
    skill, _ = sel.select(st, grounded=True)
    assert skill not in ("move_to", "active_vln")


def test_blocked_subtask_select_returns_no_motion_skill() -> None:
    """BLOCKED is a routing-question state, but re-offering the SAME motion
    skill from select() bypasses the failure-policy path (next_action is
    the sanctioned re-route API). The audit's rule: select() answers
    ROUTING questions for unsettled work only."""
    sel = SkillSelector()
    st = _travel()
    sel.adjudicate(
        st, "move_to",
        {"run_id": "run-A", "state": "FAILED", "termination_reason": "EXECUTION_ERROR",
         "last_feedback": {"execution_status": "BLOCKED"},
         "finished_at": time.time() + 1.0},
        criterion_check=lambda obs: False,
    )
    assert st.state == SubtaskState.BLOCKED
    skill, _ = sel.select(st, grounded=True)
    assert skill not in ("move_to", "active_vln")


def test_succeeded_subtask_select_returns_no_motion_skill() -> None:
    sel = SkillSelector()
    st = _travel()
    sel.adjudicate(
        st, "move_to",
        {"run_id": "run-A", "state": "COMPLETED", "termination_reason": "GOAL",
         "finished_at": time.time() + 1.0},
        criterion_check=lambda obs: True,
    )
    skill, _ = sel.select(st, grounded=True)
    assert skill not in ("move_to", "active_vln")


def test_settled_select_reason_says_so() -> None:
    """The reason names the settled state — an auditable 'no route' answer,
    not a lookalike route."""
    sel = SkillSelector()
    st = _travel()
    sel.adjudicate(
        st, "move_to",
        {"run_id": "run-A", "state": "FAILED", "termination_reason": "EXECUTION_ERROR",
         "finished_at": time.time() + 1.0},
        criterion_check=lambda obs: False,
    )
    _skill, reason = sel.select(st, grounded=True)
    assert "settled" in reason or "terminal" in reason.lower()


# -- Audit 2: bind_call results are single-use, call-scoped -------------------


def test_call_result_cannot_be_fed_twice() -> None:
    """The same call result adjudicating twice: the second feed must be
    rejected (RED: the pre-MERGE code adjudicated it again, consuming
    another attempt)."""
    sel = SkillSelector()
    st = _travel()
    st.bind_call(at=time.time())
    result = _call_result(True)
    s1, _ = sel.adjudicate(st, "move_to", result,
                           criterion_check=lambda obs: True)
    assert s1 == SubtaskState.SUCCEEDED
    # a second poll feeds the SAME result:
    s2, why = sel.adjudicate(st, "move_to", result,
                             criterion_check=lambda obs: True)
    assert s2 == SubtaskState.UNCERTAIN
    assert "spent" in why or "already" in why
    assert st.attempts == 1  # one attempt, one adjudication


def test_old_call_result_cannot_adjudicate_a_retried_attempt() -> None:
    """A retry attempt rebinds (bind_call again): the OLD attempt's call
    result must not adjudicate the NEW attempt (cross-retry reuse — RED
    pre-MERGE: bound_call stayed true and the old result passed)."""
    sel = SkillSelector()
    st = _travel()
    st.bind_call(at=time.time())
    s1, _ = sel.adjudicate(st, "move_to", _call_result(False),
                           criterion_check=lambda obs: False)
    assert s1 == SubtaskState.FAILED
    # the retry: a NEW synchronous call
    st.bind_call(at=time.time())
    # but the caller feeds the OLD attempt's result by mistake:
    s2, why = sel.adjudicate(
        st, "move_to",
        {"call_completed": True, "distance_to_anchor_m": 0.1,
         "call_finished_at": time.time() - 5.0},  # finished BEFORE the rebind
        criterion_check=lambda obs: True,
    )
    assert s2 == SubtaskState.UNCERTAIN
    assert "stale" in why or "predates" in why


def test_fresh_call_result_adjudicates_the_rebound_attempt() -> None:
    """The honest path: the retry's OWN result (finished after the rebind)
    adjudicates normally."""
    sel = SkillSelector()
    st = _travel()
    st.bind_call(at=time.time())
    sel.adjudicate(st, "move_to", _call_result(False),
                   criterion_check=lambda obs: False)
    st.bind_call(at=time.time())
    s2, _ = sel.adjudicate(
        st, "move_to",
        {"call_completed": True, "distance_to_anchor_m": 0.1,
         "call_finished_at": time.time() + 1.0},
        criterion_check=lambda obs: True,
    )
    assert s2 == SubtaskState.SUCCEEDED
    assert st.attempts == 2


def test_call_result_cannot_cross_to_a_run_bound_attempt() -> None:
    """Guard (already passing): a call result never adjudicates a
    run-bound attempt — the dual-identity separation holds both ways."""
    sel = SkillSelector()
    st = _travel()  # run-bound
    s, _ = sel.adjudicate(st, "move_to", _call_result(True),
                          criterion_check=lambda obs: True)
    assert s != SubtaskState.SUCCEEDED
