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
    # M2-03-GATE: parameter validation metadata. required wins over
    # optional; types are the primitive shape the signature declares;
    # ranges bound the finite legal domain (meters/degrees/seconds).
    required: tuple[str, ...] = ()
    types: dict[str, str] = field(default_factory=dict)
    ranges: dict[str, tuple[float, float]] = field(default_factory=dict)


#: The default table for this codebase (built from the source audit:
#: artifacts/vln_m2/m2_03/current_architecture.md §B). Frozen data — a
#: deployment can pass its own, tests pass trimmed ones.
DEFAULT_SKILLS: dict[str, SkillSpec] = {
    spec.name: spec
    for spec in (
        SkillSpec(
            name="active_vln",
            takes=("instruction",),
            required=("instruction",),
            types={"instruction": "str"},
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
            required=("instruction",),
            types={"instruction": "str"},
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
            required=("query",),
            types={"query": "str"},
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
            required=("x", "y"),
            types={"x": "float", "y": "float", "degrees": "float",
                   "relative": "bool"},
            ranges={"x": (-100.0, 100.0), "y": (-100.0, 100.0),
                    "degrees": (-360.0, 360.0)},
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
            required=("description_of_things",),
            types={"description_of_things": "list", "then": "dict"},
            returns="SkillResult; detection notifications",
            motion=False,
            background=True,
            success_verifiable=False,
            notes="continuous watch; 'then' continuation needs user arming",
        ),
        SkillSpec(
            name="tag_location",
            takes=("location_name",),
            required=("location_name",),
            types={"location_name": "str"},
            returns="success string",
            motion=False,
            background=False,
            success_verifiable=True,
            notes="records the current pose as a named anchor",
        ),
        SkillSpec(
            name="get_vln_task_status",
            takes=("run_id",),
            types={"run_id": "str"},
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


def _primitive_type_name(value: Any) -> str:
    """The primitive shape of a value for signature checking.

    bool BEFORE int/float (bool is an int subclass); the numeric check
    also excludes NaN/inf (finite only — a NaN coordinate is a routing
    error, not a legal float)."""
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, str):
        return "str"
    if isinstance(value, (int, float)):
        import math

        return "float" if math.isfinite(float(value)) else "nonfinite"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return type(value).__name__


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

        M2-03-GATE hardening (four layers):
        1. the skill exists and the parameter NAME is in the signature;
        2. REQUIRED parameters are present (a motion call without its
           coordinates/instruction is refused before it exists);
        3. primitive TYPES match (str/float/bool/list/dict; a str where a
           coordinate belongs is a routing error, not a runtime cast);
        4. RANGES hold for bounded values (finite, within the legal
           domain — NaN/inf are out by construction).
        """
        spec = self._specs.get(name)
        if spec is None:
            return False, f"unknown skill '{name}' (not in the capability table)"
        unknown = [a for a in args if a not in spec.takes]
        if unknown:
            return False, f"'{name}' takes {list(spec.takes)}; unknown {unknown}"
        missing = [r for r in spec.required if r not in args or args[r] is None]
        if missing:
            return False, f"'{name}' requires {list(spec.required)}; missing {missing}"
        for key, value in args.items():
            if value is None:
                continue
            want = spec.types.get(key)
            if want is None:
                continue
            got = _primitive_type_name(value)
            if got != want:
                return False, (
                    f"'{name}' parameter '{key}' must be {want}, got {got}"
                    f" ({value!r:.60})"
                )
            rng = spec.ranges.get(key)
            if rng is not None and got == "float":
                low, high = rng
                if not (low <= float(value) <= high):
                    return False, (
                        f"'{name}' parameter '{key}'={float(value)} outside "
                        f"[{low}, {high}]"
                    )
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
    # M2-03-GATE: the run this subtask's CURRENT attempt executes under.
    # A snapshot may only adjudicate the attempt it belongs to: its run_id
    # must match AND it must not predate the attempt (the mission-layer
    # STOP-RACE lesson — a late or cross-run snapshot is never evidence).
    bound_run_id: str | None = None
    bound_at: float | None = None
    # M2-03-GATE-RC: a SYNCHRONOUS tool call (move_to blocks and returns
    # its own outcome) has no VLN run identity — its attempt is bound as a
    # CALL instead. The driver previously fabricated a VLN run
    # ("DRIVER_MOVE_TO_ANALOGUE") to squeeze through the run gate; the
    # call binding is the honest identity for blocking tools.
    bound_call: bool = False

    def bind_run(self, run_id: str, at: float | None = None) -> None:
        """Bind the CURRENT attempt to a VlnTaskRuntime run (the brain
        calls this when it starts the run; a rebind for a new attempt
        supersedes the old binding — the old run's late snapshots then
        fail the identity check)."""
        self.bound_run_id = run_id
        self.bound_at = at if at is not None else time.time()
        self.bound_call = False

    def bind_call(self, at: float | None = None) -> None:
        """Bind the CURRENT attempt as a SYNCHRONOUS tool call (move_to):
        the result that may adjudicate it is the call's own return, not a
        VLN run snapshot — a run-snapshot for a call-bound attempt is a
        fabricated identity (masquerade) and is rejected.

        Merge-audit 2: each call binding accepts ONE result — the first
        result that passes adjudication SPENDS the binding (single-use,
        call-scoped). A rebind for a retry supersedes the old binding:
        the old attempt's call result (finished before the rebind) can
        never adjudicate the new attempt."""
        self.bound_run_id = None
        self.bound_at = at if at is not None else time.time()
        self.bound_call = True
        self._call_result_spent = False

    def snapshot_is_current(self, snapshot: dict[str, Any]) -> tuple[bool, str]:
        """Identity + freshness check of a VLN RUN snapshot against this
        attempt's binding (RC). Three outcomes, three reasons:

        - call-bound attempt: a run snapshot is a MASQUERADE (a blocking
          tool never had a run identity — the archived
          'DRIVER_MOVE_TO_ANALOGUE' runs were exactly this fabrication);
        - unbound attempt: no attempt identity exists — nothing may be
          adjudicated from this snapshot;
        - run-bound attempt: run_id must match, and a TERMINAL snapshot
          must carry time evidence (finished_at) that does not predate
          the binding. An interim snapshot (no finished_at) is allowed
          only while it matches the run.
        """
        if self.bound_call:
            return False, (
                "run-snapshot masquerade: this attempt is a synchronous tool "
                "call, not a VLN run — the call's own result is its identity"
            )
        if self.bound_run_id is None:
            return False, "no attempt binding (neither run nor call) — not evidence"
        run_id = snapshot.get("run_id")
        if not run_id:
            return False, "snapshot has no run_id (identity unknown)"
        if run_id != self.bound_run_id:
            return False, (
                f"run_id mismatch: snapshot {run_id!r} != bound {self.bound_run_id!r} "
                "(cross-run snapshot is not evidence)"
            )
        finished_at = snapshot.get("finished_at")
        if finished_at is None:
            return True, "interim (no finished_at — terminal claims will need time evidence)"
        if not isinstance(finished_at, (int, float)):
            return False, "finished_at is not a number (no usable time evidence)"
        if self.bound_at is not None and float(finished_at) < self.bound_at:
            return False, (
                f"stale snapshot: finished {self.bound_at - float(finished_at):.0f}s "
                "before the current attempt started"
            )
        return True, ""

    def call_result_is_current(self, result: dict[str, Any]) -> tuple[bool, str]:
        """Identity check for a SYNCHRONOUS tool call's own result (RC +
        merge-audit 2): valid only for a call-bound attempt, once per
        binding, and only when the result is not older than the binding
        (a call result never carries a VLN run_id — if one does, that is
        a fabrication)."""
        if not self.bound_call:
            return False, (
                "call result for a run-bound (or unbound) attempt — identity mismatch"
            )
        if result.get("run_id") is not None:
            return False, (
                "call result carries a run_id — a synchronous tool has no run "
                "identity; this is a fabricated result"
            )
        if getattr(self, "_call_result_spent", False):
            return False, (
                "this call binding is already spent — one call result "
                "adjudicates one attempt (single-use); re-feeding a result is "
                "cross-call reuse"
            )
        finished_at = result.get("call_finished_at")
        if finished_at is None:
            # the first-generation call results carried no timestamp: they
            # pass only until spent (the binding's own scoping still holds)
            return True, ""
        if not isinstance(finished_at, (int, float)):
            return False, "call_finished_at is not a number (no usable time evidence)"
        if self.bound_at is not None and float(finished_at) < self.bound_at:
            return False, (
                f"stale call result: finished {self.bound_at - float(finished_at):.0f}s "
                "before the current attempt started (cross-retry reuse refused)"
            )
        return True, ""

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
        """The mission-level terminal view (M2-03-GATE: honest states).

        in_progress        some subtask is executing/pending and nothing
                           needs a human right now
        waiting_user       a subtask FAILED/UNCERTAIN with an ask_user
                           policy — the robot is standing still WAITING;
                           showing in_progress would misrepresent it
        succeeded          every subtask SUCCEEDED
        succeeded_partial  only SUCCEEDED and CANCELLED remain (the user
                           stopped after some stages succeeded)
        failed             a subtask FAILED with abort (or failed with no
                           pending left) — the mission is over as failed
        cancelled          the user cancelled and no subtask is running

        Namespaces stay separate by design: these describe the MISSION
        bookkeeping; the VlnTaskRuntime states describe a RUN. A
        waiting_user mission has no live run at all.
        """
        states = {s.state for s in self.subtasks}
        if states and states <= {SubtaskState.SUCCEEDED}:
            return "succeeded"
        if SubtaskState.RUNNING in states:
            return "in_progress"
        # a user stop while anything was still executing/pending: over.
        if SubtaskState.CANCELLED in states:
            if states <= {SubtaskState.SUCCEEDED, SubtaskState.CANCELLED}:
                return "succeeded_partial"
            return "cancelled"
        if SubtaskState.FAILED in states or SubtaskState.UNRESOLVED in states:
            # FAILED splits by policy: abort means the mission is over
            # (failed); ask_user means the robot stands still waiting for
            # a human — showing running would misrepresent that.
            ask = any(
                s.state in (SubtaskState.FAILED, SubtaskState.UNCERTAIN,
                            SubtaskState.BLOCKED)
                and s.failure_policy == FailurePolicy.ASK_USER
                for s in self.subtasks
            )
            abort = any(
                s.state in (SubtaskState.FAILED, SubtaskState.UNRESOLVED)
                and s.failure_policy != FailurePolicy.ASK_USER
                for s in self.subtasks
            )
            if abort:
                return "failed"
            if ask:
                return "waiting_user"
            return "failed"
        # nothing running, nothing terminal-failed. PENDING work with no
        # failure/uncertainty is genuinely not-started (in_progress);
        # BLOCKED/UNCERTAIN stages await a routing or user decision
        # (waiting_user — the robot stands still).
        if SubtaskState.PENDING in states and not (
            states & {SubtaskState.BLOCKED, SubtaskState.UNCERTAIN}
        ):
            return "in_progress"
        if states & {SubtaskState.PENDING, SubtaskState.BLOCKED,
                     SubtaskState.UNCERTAIN}:
            return "waiting_user"
        return "in_progress"


def _proposal_is_wellformed(proposal: Any) -> bool:
    """The proposal's minimal shape: a dict whose subtasks (if any) are
    dicts. Anything else degrades to the template — never an exception."""
    if not isinstance(proposal, dict):
        return False
    subtasks = proposal.get("subtasks", [])
    if subtasks is None:
        return True  # an empty-but-valid proposal
    if not isinstance(subtasks, list):
        return False
    return all(isinstance(s, dict) for s in subtasks)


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
        # M2-03-GATE: a malformed proposal (not a dict / wrong shape) is
        # not an exception — it safely degrades to the deterministic
        # template with the reason recorded.
        if proposal is not None and not _proposal_is_wellformed(proposal):
            llm_error = f"malformed proposal shape ({type(proposal).__name__})"
            proposal = None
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
            time_budget_s=self._valid_budget(
                proposal.get("time_budget_s"), self._time_budget_s, 1.0, 86400.0,
                name="time_budget_s"),
            max_subtask_attempts=self._valid_budget(
                proposal.get("max_subtask_attempts"), self._max_attempts, 1, 10,
                name="max_subtask_attempts", integer=True),
            plan_reason=str(proposal.get("reason", "LLM proposal, validated")),
        )

    @staticmethod
    def _valid_budget(
        raw: Any, default: int | float, low: float, high: float, *,
        name: str, integer: bool = False,
    ) -> Any:
        """An LLM-proposed budget only enters the plan as a finite value
        inside the legal range; anything else (wrong type, NaN/inf, out of
        range, absurd) falls back to the default and is NOT an exception."""
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return default
        if not (low <= value <= high):
            return default
        if integer:
            return int(value)
        return value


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

        RC rules (the task's P1, hardened from the GATE behavior):
        - grounded=False NEVER routes COORDINATE motion (move_to /
          any verifiable-coordinate tool) — regardless of whether the
          subtask is PENDING or UNRESOLVED (the GATE only guarded
          UNRESOLVED; the archived policy-mode live run routed move_to
          on grounded=False, which this fixes).
        - semantic VLN IS allowed ungrounded — that is its whole point —
          but only with a LEGAL instruction (blank/whitespace is not one).
        - when no candidate yields an executable route, the answer is
          ``observe`` (gather facts / await clarification), never an
          empty string.

        Returns (skill_name, reason). A SETTLED subtask (FAILED/CANCELLED/
        SUCCEEDED — any terminal or failed state) routes to ("", "<state>
        settled") — never a skill name: re-offering last_skill handed
        callers an executable motion route during waiting_user (the
        merge-audit's blocking risk). BLOCKED too: re-routing is the
        failure-policy path's decision (next_action), not select()'s.
        """
        settled = (
            subtask.state in (SubtaskState.FAILED, SubtaskState.CANCELLED,
                              SubtaskState.SUCCEEDED, SubtaskState.BLOCKED)
        )
        if settled or subtask.state not in (SubtaskState.PENDING,
                                            SubtaskState.UNRESOLVED):
            return "", f"subtask already settled ({subtask.state.value}) — no route"
        if not subtask.candidates:
            return "observe", "no candidates (planner validation failed) — observe/clarify"
        fallback_reason = (
            "no executable route (ungrounded target without a legal instruction) "
            "— observe/await clarification"
        )
        for cand in subtask.candidates:
            spec = self._table.get(cand)
            if spec is None:
                continue
            # RC: coordinate motion requires groundedness — ANY state
            if spec.motion and spec.success_verifiable and not grounded:
                continue
            if not grounded and spec.motion and not spec.success_verifiable:
                # semantic VLN is allowed ungrounded ONLY with a legal
                # instruction (non-blank, resolvable to a route)
                instruction = subtask.args.get("instruction")
                if "instruction" in spec.takes and (
                    not isinstance(instruction, str)
                    or not instruction.strip()
                ):
                    continue
            ok, _err = self._table.validate_call(cand, subtask.args)
            if ok:
                if spec.motion and spec.success_verifiable and grounded:
                    return cand, (
                        "Scenario B: explicit grounded target — prefer the "
                        "self-verifiable coordinate navigation"
                    )
                return cand, (
                    f"route via {cand} (table-validated; "
                    + ("semantic target — VLN grounds it visually"
                       if not grounded else "grounded target") + ")"
                )
        return "observe", fallback_reason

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
        last_feedback), for move_to the tool's own outcome. The selector
        itself never calls an endpoint.

        ``criterion_check``: the subtask's EXTERNAL success criterion as a
        predicate over the observation.

        M2-03-GATE order of authority (a failed ending can never be
        papered over by a coincidentally satisfied criterion); RC
        hardens the identity layer and adds the call-identity path:

        0. identity FIRST (RC): every observation — interim, terminal,
           even cancellations — must belong to THIS attempt (a run
           snapshot for the run binding, the call's own result for a
           call binding). An identity-rejected observation does NOT
           consume an attempt (a stray poll must not eat the retry
           budget) and returns UNCERTAIN/"ignored" without touching
           the subtask state. A user CANCELLED is honored ONLY from
           the attempt's OWN run — an unrelated run's CANCELLED cannot
           forge this task's cancellation.
        1. CANCELLED (identity-valid): user cancellation beats every
           criterion.
        2. RUNNING/STOPPING (identity-valid): still executing — no
           early success.
        3. terminal failure evidence: authoritative over the criterion
           (FAILED / M2 HALT / blocked / safety — with CONFLICT lines
           when the criterion disagrees).
        4. success: ONLY with a sane terminal state AND the external
           criterion (and, on the call path, the call's own
           completion claim); POLICY_STOP / TURN_BUDGET_EXHAUSTED
           alone are never success.
        """
        state_str = str(execution_result.get("state", ""))
        reason_str = str(execution_result.get("termination_reason", ""))
        feedback = execution_result.get("last_feedback") or {}
        action_status = str(feedback.get("execution_status", ""))
        disposition = str(feedback.get("recommended_disposition", ""))
        spec = self._table.get(skill)

        # 0) identity FIRST (RC): every observation must belong to THIS
        # attempt — a run snapshot serves a run-bound attempt (run match,
        # not predating the binding; terminal success claims also need
        # time evidence), the call's OWN result serves a call-bound
        # attempt. An identity-rejected observation does NOT consume an
        # attempt and does NOT touch the subtask state: it is a stray
        # poll, not evidence.
        if subtask.bound_call:
            ok_identity, identity_reason = subtask.call_result_is_current(execution_result)
        else:
            ok_identity, identity_reason = subtask.snapshot_is_current(execution_result)
        if not ok_identity:
            subtask.record(f"{skill}: observation rejected — {identity_reason}")
            return SubtaskState.UNCERTAIN, f"ignored: {identity_reason}"

        # identity-valid from here: the observation IS this attempt's.
        subtask.attempts += 1
        subtask.last_skill = skill

        # call-identity path (synchronous tools, e.g. move_to): the call's
        # own completion claim + the external criterion; a failed call
        # stays failed even when the pose tolerance is coincidentally
        # satisfied (the same anti-overturn rule as runs). The FIRST
        # identity-valid result SPENDS the call binding (merge-audit 2:
        # one call result adjudicates one attempt — re-feeds and
        # cross-retry reuse are refused by call_result_is_current).
        if subtask.bound_call:
            subtask._call_result_spent = True
            completed = bool(execution_result.get("call_completed"))
            criterion_ok = bool(criterion_check(execution_result))
            if completed and criterion_ok:
                subtask.state = SubtaskState.SUCCEEDED
                subtask.record(f"{skill}: call completed + criterion verified")
                return SubtaskState.SUCCEEDED, "criterion verified (call identity)"
            if not completed:
                if criterion_ok:
                    subtask.record(
                        f"{skill}: CONFLICT — external criterion satisfied but the "
                        "call did not complete; the execution verdict stands"
                    )
                subtask.state = SubtaskState.FAILED
                return SubtaskState.FAILED, "call did not complete"
            subtask.state = SubtaskState.UNCERTAIN
            subtask.record(f"{skill}: call completed without criterion proof")
            return SubtaskState.UNCERTAIN, "uncertain: no criterion evidence"

        # run-identity path continues below. A CANCELLED is honored ONLY
        # from this attempt's own run (an unrelated run's cancellation
        # cannot forge this task's cancellation).
        if state_str == "CANCELLED":
            subtask.state = SubtaskState.CANCELLED
            subtask.record(f"{skill}: cancelled by the user (run identity verified)")
            return SubtaskState.CANCELLED, "user cancelled"

        # still executing: no early success (identity already verified)
        if state_str in ("RUNNING", "STOPPING"):
            subtask.state = SubtaskState.RUNNING
            return SubtaskState.RUNNING, "still executing"

        # terminal claims need time evidence (finished_at): a snapshot
        # without it cannot prove success (an interim report can say
        # COMPLETED only when the run actually settled).
        if state_str == "COMPLETED" and execution_result.get("finished_at") is None:
            subtask.state = SubtaskState.UNCERTAIN
            subtask.record(
                f"{skill}: terminal claim without time evidence (finished_at) "
                "— not success evidence"
            )
            return SubtaskState.UNCERTAIN, "no time evidence (finished_at missing)"

        criterion_ok = bool(criterion_check(execution_result))

        # 4) terminal failure evidence — authoritative over the criterion.
        # The run-level FAILED + action-level feedback subdivide: HALT is
        # the recovery budget exhausted (FAILED, no more attempts);
        # BLOCKED/TIMEOUT/SAFETY_REJECTED are route problems (BLOCKED —
        # the failure policy may re-route); a bare run FAILED is FAILED.
        halt = disposition == "HALT_AND_REPORT"
        if state_str == "FAILED":
            if criterion_ok:
                subtask.record(
                    f"{skill}: CONFLICT — external criterion satisfied but the run "
                    f"ended FAILED ({reason_str or 'HALT'}); the execution verdict "
                    "stands (a coincidentally satisfied tolerance is not success)"
                )
            if halt:
                subtask.record(f"{skill}: supervisor HALT ({reason_str})")
                subtask.state = SubtaskState.FAILED
                return SubtaskState.FAILED, "recovery budget exhausted (M2 HALT)"
            if action_status in ("BLOCKED", "TIMEOUT"):
                subtask.record(
                    f"{skill}: blocked ({action_status})" +
                    (" [criterion also satisfied — CONFLICT]" if criterion_ok else "")
                )
                subtask.state = SubtaskState.BLOCKED
                return SubtaskState.BLOCKED, "blocked; re-route candidate per policy"
            if action_status == "SAFETY_REJECTED":
                subtask.record(
                    f"{skill}: safety-rejected ({feedback.get('safety_status')!s})"
                    + (" [criterion also satisfied — CONFLICT]" if criterion_ok else "")
                )
                subtask.state = SubtaskState.BLOCKED
                return SubtaskState.BLOCKED, "safety rejected; alternate route"
            subtask.record(f"{skill}: failed ({reason_str})")
            subtask.state = SubtaskState.FAILED
            return SubtaskState.FAILED, f"failed: {reason_str}"
        if halt:
            # HALT without a run-FAILED state (advisory path): still
            # authoritative failure evidence.
            if criterion_ok:
                subtask.record(
                    f"{skill}: CONFLICT — criterion satisfied but M2 halted the run")
            subtask.record(f"{skill}: supervisor HALT ({reason_str})")
            subtask.state = SubtaskState.FAILED
            return SubtaskState.FAILED, "recovery budget exhausted (M2 HALT)"

        # 5) success needs BOTH a sane terminal state AND the criterion.
        # The tool must be success-VERIFIABLE (its own return carries the
        # proof, like move_to's end pose) AND the snapshot must say the run
        # settled COMPLETED — a policy-stop/budget-exhausted ending from a
        # non-verifiable skill (VLN) is the policy GIVING UP, not proof of
        # arrival, so it lands UNCERTAIN even with the criterion text
        # nominally satisfied (the criterion's real evidence — the pose
        # check — is what the brain must supply for the verifiable path).
        spec = self._table.get(skill)
        verifiable = spec is not None and spec.success_verifiable
        settled = (
            state_str == "COMPLETED"
            and reason_str not in ("TURN_BUDGET_EXHAUSTED",)
            and (verifiable or reason_str != "POLICY_STOP")
        )
        if criterion_ok and settled:
            subtask.state = SubtaskState.SUCCEEDED
            subtask.record(f"{skill}: success criterion verified (state={state_str})")
            return SubtaskState.SUCCEEDED, "criterion verified"

        # ended without proof either way (POLICY_STOP, budget exhausted…) —
        # with action-level blocked evidence on a non-terminal state, that
        # is route trouble (BLOCKED); otherwise UNCERTAIN.
        if action_status in ("BLOCKED", "TIMEOUT"):
            subtask.state = SubtaskState.BLOCKED
            subtask.record(
                f"{skill}: blocked ({action_status})" +
                (" [criterion also satisfied — CONFLICT]" if criterion_ok else "")
            )
            return SubtaskState.BLOCKED, "blocked; re-route candidate per policy"
        if action_status == "SAFETY_REJECTED":
            subtask.state = SubtaskState.BLOCKED
            subtask.record(
                f"{skill}: safety-rejected ({feedback.get('safety_status')!s})")
            return SubtaskState.BLOCKED, "safety rejected; alternate route"

        # ended without proof either way (POLICY_STOP, budget exhausted…)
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
