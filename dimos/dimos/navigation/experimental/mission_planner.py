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

"""M2-03: the brain-side mission planning and skill routing (pure logic).

Three pieces, all deliberately framework-free (no new agent loop, no new
event bus, no new state machine):

- ``SkillCapabilityTable``: the deterministic, source-derived facts about
  the skills (what they take, what they prove, whether they move). The
  planner and the selector reason ONLY over this table — the LLM never
  invents an interface.
- ``MissionPlanner``: turns a natural-language mission into a structured
  ``MissionPlan`` (subtasks, per-subtask success criteria, budgets, failure
  policies). The LLM (if given) proposes the decomposition; the planner
  VALIDATES every proposed skill against the capability table and drops
  anything unverifiable. No fabricated coordinates, no invented locations:
  a subtask whose target cannot be resolved stays ``unresolved`` and the
  plan says so.
- ``SkillSelector``: deterministic routing for each subtask given the
  mission state and (optionally) the M2 execution feedback read via the
  auditable path. Distinguishes action-level / subtask-level /
  mission-level outcomes; records the reason and evidence for every
  selection; never treats POLICY_STOP / TURN_BUDGET_EXHAUSTED / plain
  COMPLETED as subtask success without checking the subtask's criteria.

Authorization shape (the M1 boundary, see authorization_review.md): this
module NEVER executes anything. Its output is a recommendation the brain
(LLM) turns into tool calls from a user turn, or a plan the user confirms
stage by stage. The planner cannot grant motion, cannot call MCP, cannot
publish velocities — structurally the same posture as the M2
RecoverySupervisor (advice, never authority).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
import time
from typing import Any
import uuid

# -- the capability table -----------------------------------------------------


@dataclass(frozen=True)
class SkillSpec:
    """One skill's source-derived contract (the planner's only truth)."""

    name: str
    takes: tuple[str, ...]
    """Parameter names the real skill signature accepts (validated)."""
    returns: str
    motion: bool
    background: bool
    success_verifiable: bool
    """Whether the tool's own return/observable state can PROVE completion
    (move_to returns the end pose; a VLN skill's return string cannot)."""
    reads_feedback: bool = False
    notes: str = ""


#: The default table for this codebase (built from the source audit:
#: artifacts/vln_m2/m2_03/current_architecture.md §B). Frozen data — a
#: deployment can pass its own, tests pass trimmed ones.
DEFAULT_SKILLS: dict[str, SkillSpec] = {
    spec.name: spec
    for spec in (
        SkillSpec(
            name="active_vln",
            takes=("instruction",),
            returns="end-reason string (not a success proof)",
            motion=True,
            background=True,
            success_verifiable=False,
            reads_feedback=True,
            notes="semantic routes to untagged places; status via get_vln_task_status",
        ),
        SkillSpec(
            name="stream_vln",
            takes=("instruction",),
            returns="end-reason string (not a success proof)",
            motion=True,
            background=True,
            success_verifiable=False,
            reads_feedback=True,
            notes="streaming-context sibling of active_vln",
        ),
        SkillSpec(
            name="navigate_with_text",
            takes=("query",),
            returns="departure string; arrival via tool_update",
            motion=True,
            background=True,
            success_verifiable=False,
            reads_feedback=False,
            notes="tagged locations / objects in view / semantic map",
        ),
        SkillSpec(
            name="move_to",
            takes=("x", "y", "degrees", "relative"),
            returns="blocking: outcome + end pose + goal",
            motion=True,
            background=False,
            success_verifiable=True,
            reads_feedback=False,
            notes="explicit coordinates; the only motion tool that PROVES arrival",
        ),
        SkillSpec(
            name="observe",
            takes=(),
            returns="camera Image (multimodal LLM input)",
            motion=False,
            background=False,
            success_verifiable=False,
            notes="visual ground truth for goal verification",
        ),
        SkillSpec(
            name="look_out_for",
            takes=("description_of_things", "then"),
            returns="SkillResult; detection notifications",
            motion=False,
            background=True,
            success_verifiable=False,
            notes="continuous watch; 'then' continuation needs user arming",
        ),
        SkillSpec(
            name="tag_location",
            takes=("location_name",),
            returns="success string",
            motion=False,
            background=False,
            success_verifiable=True,
            notes="records the current pose as a named anchor",
        ),
        SkillSpec(
            name="get_vln_task_status",
            takes=("run_id",),
            returns="task snapshot JSON incl. last_feedback",
            motion=False,
            background=False,
            success_verifiable=False,
            reads_feedback=True,
            notes="the auditable M2 feedback read path (no capability use)",
        ),
        SkillSpec(
            name="stop_active_vln",
            takes=(),
            returns="stop confirmation",
            motion=False,
            background=False,
            success_verifiable=False,
            notes="stop tools are exempt from the product-turn guard",
        ),
        SkillSpec(
            name="stop_stream_vln",
            takes=(),
            returns="stop confirmation",
            motion=False,
            background=False,
            success_verifiable=False,
            notes="",
        ),
        SkillSpec(
            name="stop_navigation",
            takes=(),
            returns="stop confirmation",
            motion=False,
            background=False,
            success_verifiable=False,
            notes="",
        ),
    )
}


class SkillCapabilityTable:
    """The read-only registry the planner/selector validate against."""

    def __init__(self, specs: dict[str, SkillSpec] | None = None) -> None:
        self._specs = dict(specs if specs is not None else DEFAULT_SKILLS)

    def get(self, name: str) -> SkillSpec | None:
        return self._specs.get(name)

    def names(self) -> list[str]:
        return sorted(self._specs)

    def motion_skills(self) -> list[str]:
        return [n for n, s in self._specs.items() if s.motion]

    def validate_call(self, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        """Deterministic interface check: does the real skill take these args?

        The LLM's proposal means nothing until this passes — a fabricated
        parameter is a routing error, not a skill call.
        """
        spec = self._specs.get(name)
        if spec is None:
            return False, f"unknown skill '{name}' (not in the capability table)"
        unknown = [a for a in args if a not in spec.takes]
        if unknown:
            return False, f"'{name}' takes {list(spec.takes)}; unknown {unknown}"
        return True, ""


# -- the plan -----------------------------------------------------------------


class SubtaskState(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    UNCERTAIN = "uncertain"
    CANCELLED = "cancelled"
    UNRESOLVED = "unresolved"  # the target could not be grounded


class FailurePolicy(str, Enum):
    ABORT = "abort"
    RETRY_SAME = "retry_same"
    RETRY_ALTERNATE = "retry_alternate"
    ASK_USER = "ask_user"


@dataclass
class Subtask:
    """One verifiable step: a goal, the candidate skills, the success
    criterion, and the failure policy."""

    subtask_id: str
    goal: str
    """The subtask goal in plain language (the LLM's decomposition, kept
    verbatim for auditability)."""
    candidates: list[str]
    """Skill names, in preference order — every entry must exist in the
    capability table (validated at plan build)."""
    args: dict[str, Any]
    """The arguments for the primary candidate (validated against the real
    signature)."""
    success_criterion: str
    """What EXTERNAL evidence proves this subtask done (a pose, a detection,
    an observation) — never the tool's own return string for non-verifiable
    tools."""
    state: SubtaskState = SubtaskState.PENDING
    failure_policy: FailurePolicy = FailurePolicy.ASK_USER
    attempts: int = 0
    last_skill: str | None = None
    last_reason: str | None = None
    evidence: list[str] = field(default_factory=list)
    """Human-readable evidence trail (selection reasons, outcomes, checks)."""

    def record(self, line: str) -> None:
        self.evidence.append(f"[{time.strftime('%H:%M:%S')}] {line}")


@dataclass
class MissionPlan:
    """The structured mission (what the brain keeps instead of prose).

    Never a motion authorization: it is a plan. Execution happens through
    user-turn tool calls the brain derives from it (or staged user
    confirmations). The M1 task lifecycle (VlnTaskRuntime etc.) is untouched
    — a MissionPlan is per-mission bookkeeping, not a state machine for
    motion.
    """

    mission_id: str
    user_task: str
    goal: str
    success_conditions: list[str]
    subtasks: list[Subtask]
    time_budget_s: float
    max_subtask_attempts: int
    version: int = 1
    created_at: float = field(default_factory=time.time)
    plan_reason: str = ""
    """Why the plan looks like this (LLM rationale or rule trace)."""

    def as_dict(self) -> dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "user_task": self.user_task,
            "goal": self.goal,
            "success_conditions": list(self.success_conditions),
            "subtasks": [
                {
                    "subtask_id": s.subtask_id,
                    "goal": s.goal,
                    "candidates": list(s.candidates),
                    "args": dict(s.args),
                    "success_criterion": s.success_criterion,
                    "state": s.state.value,
                    "failure_policy": s.failure_policy.value,
                    "attempts": s.attempts,
                    "last_skill": s.last_skill,
                    "last_reason": s.last_reason,
                    "evidence": list(s.evidence),
                }
                for s in self.subtasks
            ],
            "time_budget_s": self.time_budget_s,
            "max_subtask_attempts": self.max_subtask_attempts,
            "version": self.version,
            "created_at": self.created_at,
            "plan_reason": self.plan_reason,
        }

    def next_pending(self) -> Subtask | None:
        for s in self.subtasks:
            if s.state in (SubtaskState.PENDING, SubtaskState.UNRESOLVED):
                return s
        return None

    def overall_state(self) -> str:
        states = {s.state for s in self.subtasks}
        if states and states <= {SubtaskState.SUCCEEDED}:
            return "succeeded"
        if SubtaskState.FAILED in states and SubtaskState.PENDING not in states:
            return "failed"
        if SubtaskState.CANCELLED in states and SubtaskState.PENDING not in states:
            return "cancelled"
        if states and states <= {SubtaskState.SUCCEEDED, SubtaskState.CANCELLED}:
            return "succeeded_partial"
        return "in_progress"


# -- the planner ---------------------------------------------------------------


class MissionPlanner:
    """Decompose a natural-language mission into a validated MissionPlan.

    ``llm_decompose`` (optional): a callable ``(user_task, skill_names) ->
    dict`` returning the LLM's proposal — ``{"goal": str, "subtasks":
    [{"goal", "candidates", "args", "success_criterion", "failure_policy"}],
    "success_conditions", "reason"}``. When absent (or when it fails), the
    planner falls back to the deterministic template for the canonical
    mission shape (navigate somewhere, then observe) — planning works
    offline, which keeps plan generation separable from execution and makes
    the planner unit-testable without any endpoint.

    Whatever the LLM proposes is VALIDATED: unknown skills, unknown
    parameters, unverifiable criteria for non-verifiable tools — each is
    either corrected or the subtask lands UNRESOLVED with the reason
    recorded. The planner never invents coordinates or locations: an args
    dict that references a place must come grounded from the caller (the
    brain) or the subtask stays unresolved.
    """

    def __init__(
        self,
        table: SkillCapabilityTable | None = None,
        llm_decompose: Callable[[str, list[str]], dict[str, Any]] | None = None,
        time_budget_s: float = 600.0,
        max_subtask_attempts: int = 2,
    ) -> None:
        self._table = table or SkillCapabilityTable()
        self._llm = llm_decompose
        self._time_budget_s = time_budget_s
        self._max_attempts = max_subtask_attempts

    def plan(self, user_task: str) -> MissionPlan:
        proposal: dict[str, Any] | None = None
        llm_error: str | None = None
        if self._llm is not None:
            try:
                proposal = self._llm(user_task, self._table.names()) or None
            except Exception as e:
                llm_error = f"{type(e).__name__}: {e}"
        if proposal is None:
            plan = self._template_plan(user_task)
            if llm_error:
                plan.plan_reason = f"LLM decomposition failed ({llm_error}); deterministic template used."
            return plan
        return self._plan_from_proposal(user_task, proposal)

    # -- the deterministic template (also the LLM fallback) -------------------

    def _template_plan(self, user_task: str) -> MissionPlan:
        """The canonical two-stage mission: go to the target area, then
        observe and confirm. The target stays UNRESOLVED unless the caller
        grounds it (the brain resolves places through observe/tag history,
        never fabrication)."""
        subtasks = [
            Subtask(
                subtask_id="st-1",
                goal="Travel to the target area named in the mission",
                candidates=["navigate_with_text", "active_vln"],
                args={},
                success_criterion=(
                    "The robot's odometry shows it at the target area (distance to the "
                    "area's known anchor within tolerance), or the navigation tool's "
                    "own arrival report for a verifiable goal"
                ),
                state=SubtaskState.UNRESOLVED,
                last_reason="target area not grounded (no coordinates or tagged anchor given)",
            ),
            Subtask(
                subtask_id="st-2",
                goal="Observe the target and confirm the mission's goal condition",
                candidates=["observe"],
                args={},
                success_criterion=(
                    "An observation of the target exists and satisfies the mission's "
                    "stated goal condition (e.g. the object is visible in the frame)"
                ),
                state=SubtaskState.PENDING,
            ),
        ]
        return MissionPlan(
            mission_id=uuid.uuid4().hex[:12],
            user_task=user_task,
            goal="Reach the target area and verify the goal condition by observation",
            success_conditions=[
                "The robot is at the target area (pose evidence)",
                "The observation confirms the goal condition",
            ],
            subtasks=subtasks,
            time_budget_s=self._time_budget_s,
            max_subtask_attempts=self._max_attempts,
            plan_reason="deterministic template (navigate-then-observe)",
        )

    # -- the validated LLM path -------------------------------------------------

    def _plan_from_proposal(self, user_task: str, proposal: dict[str, Any]) -> MissionPlan:
        subtasks: list[Subtask] = []
        for i, raw in enumerate(proposal.get("subtasks", []), start=1):
            sid = str(raw.get("subtask_id") or f"st-{i}")
            candidates = [str(c) for c in raw.get("candidates", [])]
            args = dict(raw.get("args", {}))
            goal = str(raw.get("goal", ""))
            criterion = str(raw.get("success_criterion", ""))
            policy_raw = str(raw.get("failure_policy", "ask_user"))
            state = SubtaskState.PENDING
            reason: str | None = None
            # validation 1: every candidate must exist
            unknown = [c for c in candidates if self._table.get(c) is None]
            if unknown:
                reason = f"unknown candidate skills {unknown} dropped; not in capability table"
                candidates = [c for c in candidates if self._table.get(c) is not None]
            # validation 2: args against the primary candidate's real signature
            if candidates:
                ok, err = self._table.validate_call(candidates[0], args)
                if not ok:
                    state = SubtaskState.UNRESOLVED
                    reason = f"{reason + '; ' if reason else ''}{err}"
                    args = {}
            else:
                state = SubtaskState.UNRESOLVED
                reason = f"{reason + '; ' if reason else ''}no valid candidate skill"
            # validation 3: a motion subtask over a non-verifiable tool MUST
            # carry an external criterion (never the tool's own return)
            if candidates and not criterion:
                spec = self._table.get(candidates[0])
                if spec is not None and spec.motion and not spec.success_verifiable:
                    state = SubtaskState.UNRESOLVED
                    reason = (
                        f"{reason + '; ' if reason else ''}motion via '{candidates[0]}' is not "
                        "self-verifiable; a success criterion (external evidence) is required"
                    )
            try:
                policy = FailurePolicy(policy_raw)
            except ValueError:
                policy = FailurePolicy.ASK_USER
            st = Subtask(
                subtask_id=sid,
                goal=goal,
                candidates=candidates,
                args=args,
                success_criterion=criterion,
                state=state,
                failure_policy=policy,
                last_reason=reason,
            )
            if reason:
                st.record(reason)
            subtasks.append(st)
        return MissionPlan(
            mission_id=uuid.uuid4().hex[:12],
            user_task=user_task,
            goal=str(proposal.get("goal", user_task)),
            success_conditions=[str(c) for c in proposal.get("success_conditions", [])],
            subtasks=subtasks,
            time_budget_s=float(proposal.get("time_budget_s", self._time_budget_s)),
            max_subtask_attempts=int(proposal.get("max_subtask_attempts", self._max_attempts)),
            plan_reason=str(proposal.get("reason", "LLM proposal, validated")),
        )


# -- the selector ---------------------------------------------------------------


class SkillSelector:
    """Deterministic routing: which skill for this subtask, and what to do
    with the outcome. The brain proposes; these rules verify and decide."""

    def __init__(self, table: SkillCapabilityTable | None = None) -> None:
        self._table = table or SkillCapabilityTable()

    # -- scenario routing (task §P2 A-D) ---------------------------------------

    def select(self, subtask: Subtask, grounded: bool) -> tuple[str, str]:
        """Pick the primary skill for a PENDING subtask.

        ``grounded``: whether the target is actually grounded (coordinates,
        a tagged anchor, or an in-view object) — the brain's factual claim,
        which the selector can only take as input, never invent.

        Returns (skill_name, reason). Scenario A (semantic, ungrounded) ->
        observation/vln first; Scenario B (grounded explicit target) ->
        the verifiable coordinate navigation.
        """
        if subtask.state not in (SubtaskState.PENDING, SubtaskState.UNRESOLVED):
            return subtask.last_skill or subtask.candidates[0], "subtask already settled"
        if not subtask.candidates:
            return "", "no candidates (planner validation failed)"
        if subtask.state == SubtaskState.UNRESOLVED and not grounded:
            return (
                "observe",
                "Scenario A: target not grounded — observe first; no fabricated targets",
            )
        for cand in subtask.candidates:
            spec = self._table.get(cand)
            if spec is None:
                continue
            if spec.motion and subtask.state == SubtaskState.UNRESOLVED and not grounded:
                continue  # never route motion onto an ungrounded target
            if spec.motion and not subtask.args and not spec.success_verifiable:
                # a semantic-route motion skill needs its instruction
                if "instruction" in spec.takes and not subtask.args.get("instruction"):
                    continue
            ok, _err = self._table.validate_call(cand, subtask.args)
            if ok:
                why = (
                    "Scenario B: explicit grounded target — prefer the self-verifiable "
                    "coordinate navigation"
                    if (spec.motion and spec.success_verifiable and grounded)
                    else "first valid candidate in preference order (table-validated)"
                )
                return cand, why
        return "", "no candidate passes validation for the current subtask state"

    # -- outcome adjudication (task §P2 C/D) -------------------------------------

    def adjudicate(
        self,
        subtask: Subtask,
        skill: str,
        execution_result: dict[str, Any],
        criterion_check: Callable[[dict[str, Any]], bool],
    ) -> tuple[SubtaskState, str]:
        """Fold one execution result into the subtask state.

        ``execution_result``: the brain-side observation of the attempt —
        for VLN skills this is the get_vln_task_status snapshot (the
        auditable read path; action-level M2 fields ride inside as
        last_feedback), for move_to the tool's own outcome text. The
        selector itself never calls an endpoint.

        ``criterion_check``: the subtask's EXTERNAL success criterion as a
        predicate over the observation (the brain supplies the pose /
        detection check; the selector refuses to treat a bare COMPLETED as
        success — scenario D's core rule).
        """
        subtask.attempts += 1
        subtask.last_skill = skill
        state_str = str(execution_result.get("state", ""))
        reason_str = str(execution_result.get("termination_reason", ""))
        feedback = execution_result.get("last_feedback") or {}
        action_status = str(feedback.get("execution_status", ""))
        disposition = str(feedback.get("recommended_disposition", ""))
        spec = self._table.get(skill)

        if state_str == "CANCELLED":
            subtask.state = SubtaskState.CANCELLED
            subtask.record(f"{skill}: cancelled by the user")
            return SubtaskState.CANCELLED, "user cancelled"
        if state_str == "RUNNING" or state_str == "STOPPING":
            subtask.state = SubtaskState.RUNNING
            return SubtaskState.RUNNING, "still executing"

        # Scenario D: completion requires the EXTERNAL criterion, never the
        # tool's own claim. POLICY_STOP / TURN_BUDGET_EXHAUSTED / bare
        # COMPLETED are execution endings, not success.
        if spec is not None and spec.success_verifiable:
            # the verifiable tools carry their own proof (move_to's end pose)
            verified = criterion_check(execution_result)
        else:
            verified = bool(criterion_check(execution_result)) and state_str == "COMPLETED"
        if verified:
            subtask.state = SubtaskState.SUCCEEDED
            subtask.record(f"{skill}: success criterion verified")
            return SubtaskState.SUCCEEDED, "criterion verified"

        # Scenario C: blocked / no-progress / safety evidence from M2
        if action_status in ("BLOCKED", "TIMEOUT") or disposition == "HALT_AND_REPORT":
            if subtask.attempts >= 1 and disposition == "HALT_AND_REPORT":
                subtask.state = SubtaskState.FAILED
                subtask.record(f"{skill}: supervisor HALT ({reason_str or action_status})")
                return SubtaskState.FAILED, "recovery budget exhausted (M2 HALT)"
            subtask.state = SubtaskState.BLOCKED
            subtask.record(f"{skill}: blocked ({action_status or reason_str})")
            return SubtaskState.BLOCKED, "blocked; re-route candidate per policy"
        if action_status == "SAFETY_REJECTED":
            subtask.state = SubtaskState.BLOCKED
            subtask.record(f"{skill}: safety-rejected ({feedback.get('safety_status')!s})")
            return SubtaskState.BLOCKED, "safety rejected; alternate route"
        if state_str == "FAILED":
            subtask.state = SubtaskState.FAILED
            subtask.record(f"{skill}: failed ({reason_str})")
            return SubtaskState.FAILED, f"failed: {reason_str}"
        # ended without proof either way (POLICY_STOP, TURN_BUDGET_EXHAUSTED…)
        subtask.state = SubtaskState.UNCERTAIN
        subtask.record(
            f"{skill}: ended without criterion proof (state={state_str}, reason={reason_str})"
        )
        return SubtaskState.UNCERTAIN, "uncertain: no criterion evidence"

    # -- the failure policy (task §P2 C) ----------------------------------------

    def next_action(self, plan: MissionPlan, subtask: Subtask) -> tuple[str, str]:
        """What the brain should do after an unsettled subtask: retry (same
        or alternate), abort, or ask the user. Advisory only — the brain
        executes it as user-turn tool calls or a user question."""
        if subtask.state == SubtaskState.BLOCKED:
            alternates = [c for c in subtask.candidates if c != subtask.last_skill]
            if subtask.failure_policy == FailurePolicy.RETRY_ALTERNATE and alternates:
                return alternates[0], "blocked; alternate candidate per policy"
            if subtask.failure_policy == FailurePolicy.RETRY_SAME:
                if subtask.attempts >= plan.max_subtask_attempts:
                    return "ask_user", "retry budget exhausted"
                return subtask.last_skill or "", "blocked; retry same skill per policy"
            return "ask_user", "blocked with no automatic policy; user decides"
        if subtask.state == SubtaskState.UNCERTAIN:
            if subtask.attempts >= plan.max_subtask_attempts:
                return "ask_user", "uncertain and attempt budget spent"
            return subtask.last_skill or "", "uncertain; one more attempt with re-observation"
        if subtask.state in (SubtaskState.FAILED,):
            if subtask.failure_policy == FailurePolicy.ABORT:
                return "abort", "subtask failed; abort policy"
            return "ask_user", "subtask failed; user decides"
        return "continue", "proceed to the next pending subtask"


# -- the mission status view (the brain's readable state) ----------------------


def mission_status(plan: MissionPlan) -> str:
    """The user/LLM-visible plan state as compact text (JSON-able fields in
    as_dict; this is the summary the plan skill returns)."""
    lines = [
        f"mission {plan.mission_id} v{plan.version} [{plan.overall_state()}]",
        f"task: {plan.user_task}",
        f"goal: {plan.goal}",
    ]
    for s in plan.subtasks:
        last = f", last={s.last_skill}" if s.last_skill else ""
        lines.append(
            f"  {s.subtask_id} [{s.state.value}] {s.goal[:60]}{last}"
            + (f" — {s.last_reason[:80]}" if s.last_reason else "")
        )
    return "\n".join(lines)
