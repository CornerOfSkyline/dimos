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

"""M3-04E2: Agent-side navigation task supervisor (pure decision logic).

The supervisor owns task state and recovery policy, never motion.  It emits
explicit directives that the Agent turns into calls to the EXISTING
ActiveVLN / Motion Executor / stop skills.  It never publishes a velocity,
never calls set_pose, and never treats a policy STOP or a plain
`active_vln completed` string as navigation success.

The VlnTaskRuntime is reused for the supervised VLN sub-run's lifecycle and
snapshot; the supervisor's own state machine is richer and Agent-facing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import time
from typing import Any, Callable

from dimos.navigation.experimental.vln_task import (
    CANCELLED,
    COMPLETED,
    FAILED,
    VlnRunHandle,
    VlnTaskRuntime,
)

CREATED = "CREATED"
ADMITTED = "ADMITTED"
RUNNING = "RUNNING"
WAITING_FOR_OBSERVATION = "WAITING_FOR_OBSERVATION"
WAITING_FOR_POLICY = "WAITING_FOR_POLICY"
EXECUTING = "EXECUTING"
PARTIAL_COMPLETED = "PARTIAL_COMPLETED"
BLOCKED = "BLOCKED"
RECOVERING = "RECOVERING"
REPLANNING = "REPLANNING"
GOAL_VERIFYING = "GOAL_VERIFYING"
SUCCEEDED = "SUCCEEDED"
FAILED = "FAILED"
STOPPING = "STOPPING"
STOPPED = "STOPPED"

TERMINAL = {SUCCEEDED, FAILED, STOPPED}

_TRANSITIONS: dict[str, set[str]] = {
    CREATED: {ADMITTED, FAILED, STOPPING},
    ADMITTED: {RUNNING, WAITING_FOR_OBSERVATION, WAITING_FOR_POLICY,
               FAILED, STOPPING},
    RUNNING: {WAITING_FOR_OBSERVATION, WAITING_FOR_POLICY, EXECUTING,
              GOAL_VERIFYING, RECOVERING, FAILED, STOPPING},
    WAITING_FOR_OBSERVATION: {WAITING_FOR_POLICY, GOAL_VERIFYING,
                              RECOVERING, FAILED, STOPPING},
    WAITING_FOR_POLICY: {EXECUTING, WAITING_FOR_OBSERVATION, GOAL_VERIFYING,
                         RECOVERING, FAILED, STOPPING},
    EXECUTING: {WAITING_FOR_OBSERVATION, GOAL_VERIFYING,
                PARTIAL_COMPLETED, BLOCKED, RECOVERING, FAILED, STOPPING},
    PARTIAL_COMPLETED: {RECOVERING, REPLANNING, FAILED, STOPPING},
    BLOCKED: {RECOVERING, REPLANNING, FAILED, STOPPING},
    RECOVERING: {WAITING_FOR_OBSERVATION, WAITING_FOR_POLICY, REPLANNING,
                 GOAL_VERIFYING, FAILED, STOPPING},
    REPLANNING: {WAITING_FOR_OBSERVATION, WAITING_FOR_POLICY, EXECUTING,
                 RUNNING, GOAL_VERIFYING, FAILED, STOPPING},
    GOAL_VERIFYING: {SUCCEEDED, FAILED, REPLANNING, STOPPING},
    SUCCEEDED: set(),
    FAILED: set(),
    STOPPING: {STOPPED, FAILED},
    STOPPED: set(),
}


@dataclass
class SupervisorConfig:
    max_turns: int = 12
    blocked_budget: int = 3
    same_block_budget: int = 2
    timeout_budget: int = 2
    stale_budget: int = 2
    recovery_budget: int = 2
    verification_fail_budget: int = 1
    same_pose_tolerance_m: float = 0.05
    same_yaw_tolerance_deg: float = 5.0
    task_timeout_s: float = 180.0


@dataclass
class SupervisorDirective:
    kind: str
    task_id: str
    state: str
    instruction: str = ""
    run_id: str | None = None
    reason: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "task_id": self.task_id,
            "state": self.state,
            "instruction": self.instruction,
            "run_id": self.run_id,
            "reason": self.reason,
            "payload": self.payload,
        }

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), sort_keys=True)


@dataclass
class GoalVerification:
    verified: bool
    verifier_id: str
    evidence: dict[str, Any] | None = None
    pose: dict[str, Any] | None = None
    timestamp: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "verified": self.verified,
            "verifier_id": self.verifier_id,
            "evidence": self.evidence,
            "pose": self.pose,
            "timestamp": self.timestamp,
        }


@dataclass
class SuccessReport:
    agent_task_success: bool = False
    vln_navigation_success: bool = False
    motion_execution_success: bool = False
    collision_free: bool = False
    settled: bool = False
    stop_ack: dict[str, Any] | None = None
    measured_rest: bool = False
    goal_verification: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent_task_success": self.agent_task_success,
            "vln_navigation_success": self.vln_navigation_success,
            "motion_execution_success": self.motion_execution_success,
            "collision_free": self.collision_free,
            "settled": self.settled,
            "stop_ack": self.stop_ack,
            "measured_rest": self.measured_rest,
            "goal_verification": self.goal_verification,
        }


class NavigationTaskSupervisor:
    """One task at a time; events in -> one explicit directive out."""

    def __init__(self, config: SupervisorConfig | None = None, *,
                 runtime: VlnTaskRuntime | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._cfg = config or SupervisorConfig()
        self._runtime = runtime or VlnTaskRuntime("active_vln_supervised")
        self._clock = clock
        self._task_id: str | None = None
        self._instruction = ""
        self._state = CREATED
        self._run_id: str | None = None
        self._turn_id = 0
        self._handle: VlnRunHandle | None = None
        self._started_at: float | None = None
        self._updated_at: float | None = None
        self._state_history: list[dict[str, Any]] = []
        self._last_feedback: dict[str, Any] | None = None
        self._last_blocked: dict[str, Any] | None = None
        self._last_policy_terminal = False
        self._blocked_streak = 0
        self._same_block_streak = 0
        self._timeout_streak = 0
        self._stale_streak = 0
        self._recovery_count = 0
        self._verification_failures = 0
        self._motion_ok = True
        self._collision_free = True
        self._stop_requested = False
        self._stop_ack: dict[str, Any] | None = None
        self._measured_rest = False
        self._verification: GoalVerification | None = None
        self._success_report: SuccessReport | None = None
        self._last_error: str | None = None

    # -- helpers ---------------------------------------------------------------

    def _now_str(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def _transition(self, state: str, reason: str | None = None) -> None:
        if state == self._state:
            return
        if state not in _TRANSITIONS.get(self._state, set()):
            raise ValueError(
                f"illegal supervisor transition {self._state} -> {state}")
        self._state_history.append({
            "at": self._now_str(),
            "from": self._state,
            "to": state,
            "reason": reason,
        })
        self._state = state
        self._updated_at = self._clock()

    def _directive(self, kind: str, *, reason: str | None = None,
                   payload: dict[str, Any] | None = None) -> SupervisorDirective:
        return SupervisorDirective(
            kind=kind, task_id=self._task_id or "", state=self._state,
            instruction=self._instruction, run_id=self._run_id,
            reason=reason, payload=payload or {})

    def _runtime_stage(self, stage: str) -> None:
        if self._handle is not None:
            try:
                self._runtime.set_stage(self._handle, stage, self._turn_id or None)
            except Exception:
                pass

    def _runtime_feedback(self, feedback: dict[str, Any]) -> None:
        if self._handle is not None:
            try:
                self._runtime.set_feedback(self._handle.run_id, feedback)
            except Exception:
                pass

    def _runtime_finish(self, state: str, reason: str) -> None:
        if self._handle is None:
            return
        try:
            self._handle.finish(state, reason)
        except Exception:
            pass

    @staticmethod
    def _key_pose(pose: dict[str, Any] | None) -> tuple[float, float, float]:
        if not isinstance(pose, dict):
            return (0.0, 0.0, 0.0)
        return (float(pose.get("x", 0.0)), float(pose.get("y", 0.0)),
                float(pose.get("yaw_deg", 0.0)))

    def _same_block(self, feedback: dict[str, Any]) -> bool:
        if self._last_blocked is None:
            return False
        a = self._last_blocked
        b = feedback.get("blocked_action") or {}
        a_pose = self._key_pose(a.get("pose"))
        b_pose = self._key_pose(b.get("pose"))
        dist = math.hypot(a_pose[0] - b_pose[0], a_pose[1] - b_pose[1])
        dyaw = abs((a_pose[2] - b_pose[2] + 180.0) % 360.0 - 180.0)
        if dist > self._cfg.same_pose_tolerance_m:
            return False
        if dyaw > self._cfg.same_yaw_tolerance_deg:
            return False
        a_action = a.get("action") or {}
        b_action = b.get("action") or {}
        return (a_action.get("action_id") == b_action.get("action_id")
                and a_action.get("magnitude") == b_action.get("magnitude")
                and a.get("reason") == b.get("reason"))

    def _feedback_obj(self, event: dict[str, Any]) -> dict[str, Any]:
        feedback = event.get("feedback")
        if isinstance(feedback, dict):
            return feedback
        if "execution_status" in event:
            return dict(event)
        raise ValueError("EXECUTION_FEEDBACK requires a feedback object")

    # -- public lifecycle ------------------------------------------------------

    def start(self, instruction: str, *,
              task_id: str | None = None) -> SupervisorDirective:
        if not instruction.strip():
            return SupervisorDirective(
                "REJECT", self._task_id or "", self._state,
                reason="empty_instruction")
        if self._state not in TERMINAL and self._state != CREATED:
            return SupervisorDirective(
                "BUSY", self._task_id or "", self._state,
                instruction=self._instruction,
                reason="a navigation task is already active")
        if self._state in TERMINAL:
            # A settled task may be followed by a new user task; the old
            # snapshot stays in the runtime history.  Duplicate starts while
            # a task is active are still refused above.
            previous = self._state
            self._state = CREATED
            self._state_history.append({
                "at": self._now_str(), "from": previous, "to": CREATED,
                "reason": "new_task_after_terminal"})
        self._instruction = instruction.strip()
        self._task_id = task_id or f"m3-04e2-{int(time.time() * 1000)}"
        self._state = CREATED
        self._blocked_streak = 0
        self._same_block_streak = 0
        self._timeout_streak = 0
        self._stale_streak = 0
        self._recovery_count = 0
        self._verification_failures = 0
        self._motion_ok = True
        self._collision_free = True
        self._last_feedback = None
        self._last_blocked = None
        self._last_policy_terminal = False
        self._stop_requested = False
        self._stop_ack = None
        self._measured_rest = False
        self._verification = None
        self._success_report = None
        self._last_error = None
        self._handle = self._runtime.begin(
            instruction, self._cfg.max_turns, run_id=self._task_id)
        if self._handle is None:
            self._state = FAILED
            self._last_error = "vln_runtime_busy"
            return SupervisorDirective(
                "BUSY", self._task_id or "", self._state,
                instruction=self._instruction,
                reason="vln_runtime_busy")
        self._transition(ADMITTED, "start")
        self._runtime.set_stage(self._handle, "WAITING_OBSERVATION")
        self._started_at = self._clock()
        return self._directive(
            "START_ACTIVE_VLN", reason="admitted",
            payload={"instruction": self._instruction,
                     "task_id": self._task_id,
                     "max_turns": self._cfg.max_turns})

    def request_stop(self, reason: str = "USER_STOP") -> SupervisorDirective:
        """User STOP is highest priority; it never starts a recovery."""
        if self._state in TERMINAL:
            return self._directive("NONE", reason="already_terminal")
        self._stop_requested = True
        self._runtime.request_cancel()
        self._transition(STOPPING, reason)
        self._runtime_stage("STOPPING")
        return self._directive(
            "STOP_ACTIVE_VLN", reason=reason,
            payload={"stop_request": True,
                     "measured_rest": False,
                     "note": "stop request is not measured rest"})

    def check_timeout(self, now: float | None = None) -> SupervisorDirective | None:
        if self._state in TERMINAL or self._started_at is None:
            return None
        if self._stop_requested:
            return None
        current = self._clock() if now is None else float(now)
        if current - self._started_at > self._cfg.task_timeout_s:
            return self._handle_timeout({"stage": "TASK_TIMEOUT"},
                                        reason="task_timeout")
        return None

    # -- event handling --------------------------------------------------------

    def handle_event(self, event: dict[str, Any]) -> SupervisorDirective:
        kind = str(event.get("event") or event.get("type") or "").upper()
        if kind in ("USER_STOP", "CANCEL", "STOP"):
            return self.request_stop(kind or "USER_STOP")
        if self._stop_requested and kind not in ("STOP_ACK", "TIMEOUT"):
            # User stop dominates: ignore late recovery/policy events except
            # the stop acknowledgement.
            return self._directive("NONE", reason="stop_in_progress")
        try:
            if kind in ("VLN_STARTED", "ACTIVE_VLN_STARTED"):
                return self._handle_vln_started(event)
            if kind == "OBSERVATION_READY":
                return self._handle_observation(event)
            if kind in ("POLICY_DECISION", "DECISION"):
                return self._handle_policy(event)
            if kind == "EXECUTION_FEEDBACK":
                return self._handle_feedback_event(event)
            if kind == "GOAL_VERIFICATION":
                return self._handle_verification(event)
            if kind == "STOP_ACK":
                return self._handle_stop_ack(event)
            if kind == "TIMEOUT":
                return self._handle_timeout(event)
            if kind in ("ERROR", "EXECUTION_ERROR"):
                return self._handle_error(event)
            if kind in ("VLN_ENDED", "ACTIVE_VLN_ENDED"):
                return self._handle_vln_ended(event)
            return self._directive(
                "REJECT_EVENT", reason=f"unknown_event:{kind}",
                payload={"accepted": False})
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            return self._directive(
                "REJECT_EVENT", reason=self._last_error,
                payload={"accepted": False})

    def _handle_vln_started(self, event: dict[str, Any]) -> SupervisorDirective:
        if self._state not in (ADMITTED, RUNNING, REPLANNING):
            return self._directive("REJECT_EVENT",
                                   reason=f"vln_started_in_{self._state}")
        self._run_id = str(event.get("run_id") or self._task_id)
        if self._handle is not None and self._state == ADMITTED:
            try:
                self._runtime.mark_running(self._handle)
            except Exception:
                pass
        self._transition(RUNNING, "vln_started")
        self._runtime_stage("WAITING_OBSERVATION")
        return self._directive(
            "WAIT_FOR_OBSERVATION", reason="vln_started",
            payload={"run_id": self._run_id})

    def _handle_observation(self, event: dict[str, Any]) -> SupervisorDirective:
        if self._state not in (RUNNING, WAITING_FOR_OBSERVATION,
                               RECOVERING, REPLANNING, ADMITTED):
            return self._directive("REJECT_EVENT",
                                   reason=f"observation_in_{self._state}")
        self._transition(WAITING_FOR_POLICY, "observation_ready")
        self._runtime_stage("INFERENCE")
        return self._directive(
            "CALL_ACTIVE_VLN",
            reason=("replan_after_blocked"
                    if self._last_feedback is not None else "next_decision"),
            payload={
                "observation_id": event.get("observation_id"),
                "map_revision": event.get("map_revision"),
                "feedback": self._last_feedback,
                "replan": self._last_feedback is not None,
            })

    def _handle_policy(self, event: dict[str, Any]) -> SupervisorDirective:
        if self._state not in (WAITING_FOR_POLICY, RUNNING, REPLANNING):
            return self._directive("REJECT_EVENT",
                                   reason=f"policy_in_{self._state}")
        actions = list(event.get("actions") or [])
        self._turn_id += 1
        self._last_policy_terminal = bool(event.get("terminal", False))
        self._transition(EXECUTING, "policy_actions")
        self._runtime_stage("ACTION_EXECUTION")
        return self._directive(
            "EXECUTE_CHUNK", reason="policy_decision",
            payload={
                "turn_id": self._turn_id,
                "observation_id": event.get("observation_id"),
                "map_revision": event.get("map_revision"),
                "action_chunk_id": event.get(
                    "action_chunk_id",
                    f"{self._task_id}-chunk-{self._turn_id}"),
                "actions": actions,
                "terminal": self._last_policy_terminal,
            })

    def _handle_feedback_event(self, event: dict[str, Any]) -> SupervisorDirective:
        feedback = self._feedback_obj(event)
        self._last_feedback = feedback
        self._runtime_feedback(feedback)
        status = str(feedback.get("execution_status") or "").upper()
        executed = bool(feedback.get("executed_actions"))
        blocked = feedback.get("blocked_action") is not None
        skipped = bool(feedback.get("skipped_actions"))
        if status not in ("COMPLETED", "STOPPED") or blocked or skipped:
            self._motion_ok = False
        if blocked or feedback.get("collision_reason"):
            self._collision_free = False
        self._stop_ack = feedback.get("stop_ack") or self._stop_ack
        self._measured_rest = bool(feedback.get("measured_rest"))
        if status in ("COMPLETED",):
            self._blocked_streak = 0
            self._same_block_streak = 0
            self._timeout_streak = 0
            self._stale_streak = 0
            if self._last_policy_terminal:
                self._transition(GOAL_VERIFYING, "policy_terminal")
                return self._directive(
                    "VERIFY_GOAL", reason="policy_stop_requires_independent_verification",
                    payload={"feedback": feedback,
                             "note": ("policy STOP/completed is not success; "
                                      "independent goal verification required")})
            self._transition(WAITING_FOR_OBSERVATION, "chunk_completed")
            self._runtime_stage("WAITING_OBSERVATION")
            return self._directive(
                "WAIT_FOR_OBSERVATION", reason="chunk_completed",
                payload={"feedback": feedback})
        if status == "STOPPED":
            self._blocked_streak = 0
            self._timeout_streak = 0
            self._transition(GOAL_VERIFYING, "stop_action_completed")
            return self._directive(
                "VERIFY_GOAL", reason="stop_action_requires_verification",
                payload={"feedback": feedback})
        if status in ("BLOCKED", "PARTIAL_COMPLETED"):
            return self._handle_blocked(feedback)
        if status == "TIMEOUT":
            return self._handle_timeout(event, feedback=feedback)
        if status == "STALE":
            return self._handle_stale(feedback)
        if status == "CANCELLED":
            if self._stop_requested:
                return self._handle_stop_ack({"stop_ack": feedback.get(
                    "stop_ack"), "measured_rest": feedback.get(
                    "measured_rest", False)})
            self._motion_ok = False
            self._transition(FAILED, "execution_cancelled")
            self._runtime_finish(FAILED, "EXECUTION_CANCELLED")
            return self._directive(
                "REPORT_FAILURE", reason="execution_cancelled",
                payload={"feedback": feedback})
        self._motion_ok = False
        self._last_error = str(feedback.get("error")
                               or feedback.get("collision_reason")
                               or "execution_error")
        self._transition(FAILED, "execution_error")
        self._runtime_finish(FAILED, "EXECUTION_ERROR")
        return self._directive(
            "REPORT_FAILURE", reason=self._last_error,
            payload={"feedback": feedback})

    def _handle_blocked(self, feedback: dict[str, Any]) -> SupervisorDirective:
        self._blocked_streak += 1
        blocked = feedback.get("blocked_action") or {}
        self._last_blocked = blocked
        same = self._same_block(feedback)
        self._same_block_streak = (self._same_block_streak + 1) if same else 1
        self._transition(BLOCKED, "blocked")
        if (self._blocked_streak >= self._cfg.blocked_budget
                or self._recovery_count >= self._cfg.recovery_budget):
            self._transition(FAILED, "blocked_budget")
            self._runtime_finish(FAILED, "BLOCKED_BUDGET")
            stop = self._directive(
                "STOP_ACTIVE_VLN", reason="blocked_budget",
                payload={"feedback": feedback,
                         "stop_request": True,
                         "measured_rest": False})
            self._stop_requested = True
            return SupervisorDirective(
                "REPORT_FAILURE", self._task_id or "", self._state,
                instruction=self._instruction, reason="blocked_budget",
                payload={"feedback": feedback,
                         "stop_directive": stop.as_dict()})
        if self._same_block_streak >= self._cfg.same_block_budget:
            self._transition(REPLANNING, "same_block_escalation")
            self._recovery_count += 1
            self._runtime_stage("INFERENCE")
            return self._directive(
                "TASK_LEVEL_RECOVERY", reason="same_block_escalation",
                payload={
                    "feedback": feedback,
                    "blocked_action": feedback.get("blocked_action"),
                    "executed_prefix": feedback.get("executed_actions") or [],
                    "skipped_actions": feedback.get("skipped_actions") or [],
                    "same_block_streak": self._same_block_streak,
                    "recovery_count": self._recovery_count,
                    "replan": True,
                    "task_level": True,
                    "note": ("the same pose/obstacle/action blocked again; "
                             "do not blind-retry. Re-observe and revise the "
                             "high-level subgoal using only authorized map/"
                             "task-state/feedback information."),
                })
        self._transition(RECOVERING, "first_bounded_recovery")
        self._recovery_count += 1
        self._runtime_stage("WAITING_OBSERVATION")
        return self._directive(
            "WAIT_FOR_OBSERVATION", reason="blocked_reobserve",
            payload={
                "feedback": feedback,
                "blocked_action": feedback.get("blocked_action"),
                "executed_prefix": feedback.get("executed_actions") or [],
                "skipped_actions": feedback.get("skipped_actions") or [],
                "same_block_streak": self._same_block_streak,
                "recovery_count": self._recovery_count,
                "replan": True,
                "note": ("new observation required before the VLN "
                         "re-decision; do not blind-retry the blocked action"),
            })

    def _handle_stale(self, feedback: dict[str, Any]) -> SupervisorDirective:
        self._stale_streak += 1
        self._motion_ok = False
        if self._stale_streak >= self._cfg.stale_budget:
            self._transition(FAILED, "stale_budget")
            self._runtime_finish(FAILED, "STALE_BUDGET")
            self._stop_requested = True
            return self._directive(
                "REPORT_FAILURE", reason="stale_budget",
                payload={"feedback": feedback,
                         "stop_request": True,
                         "measured_rest": False})
        self._transition(RECOVERING, "stale_reobserve")
        self._runtime_stage("WAITING_OBSERVATION")
        return self._directive(
            "WAIT_FOR_OBSERVATION", reason="stale_reobserve",
            payload={"feedback": feedback, "replan": True})

    def _handle_timeout(self, event: dict[str, Any],
                        feedback: dict[str, Any] | None = None
                        ) -> SupervisorDirective:
        self._timeout_streak += 1
        self._motion_ok = False
        if self._timeout_streak >= self._cfg.timeout_budget:
            self._transition(FAILED, "timeout_budget")
            self._runtime_finish(FAILED, "TIMEOUT_BUDGET")
            self._stop_requested = True
            return self._directive(
                "REPORT_FAILURE", reason="timeout_budget",
                payload={"feedback": feedback or event,
                         "stop_request": True,
                         "measured_rest": False})
        self._transition(RECOVERING, "timeout_reobserve")
        self._runtime_stage("WAITING_OBSERVATION")
        return self._directive(
            "WAIT_FOR_OBSERVATION", reason="timeout_reobserve",
            payload={"feedback": feedback or event, "replan": True})

    def _handle_verification(self, event: dict[str, Any]) -> SupervisorDirective:
        if self._state not in (GOAL_VERIFYING, REPLANNING, RUNNING):
            return self._directive(
                "REJECT_EVENT", reason=f"verification_in_{self._state}")
        raw = event.get("verification") or event
        verified = bool(raw.get("verified"))
        verifier_id = str(raw.get("verifier_id") or "")
        if not verifier_id:
            self._last_error = "verifier_id_missing"
            return self._directive(
                "REJECT_EVENT", reason="verifier_id_missing",
                payload={"accepted": False})
        if self._state != GOAL_VERIFYING:
            self._transition(GOAL_VERIFYING, "verification_received")
        self._verification = GoalVerification(
            verified=verified, verifier_id=verifier_id,
            evidence=raw.get("evidence"), pose=raw.get("pose"),
            timestamp=str(raw.get("timestamp") or self._now_str()))
        if verified:
            self._transition(SUCCEEDED, "goal_verified")
            self._runtime_finish(COMPLETED, "GOAL_VERIFIED")
            self._success_report = SuccessReport(
                agent_task_success=True,
                vln_navigation_success=True,
                motion_execution_success=self._motion_ok,
                collision_free=self._collision_free,
                settled=bool(self._stop_ack and self._measured_rest),
                stop_ack=self._stop_ack,
                measured_rest=self._measured_rest,
                goal_verification=self._verification.as_dict())
            return self._directive(
                "REPORT_SUCCESS", reason="goal_verified",
                payload=self._success_report.as_dict())
        self._verification_failures += 1
        if self._verification_failures > self._cfg.verification_fail_budget:
            self._transition(FAILED, "goal_verification_failed")
            self._runtime_finish(FAILED, "GOAL_VERIFICATION_FAILED")
            return self._directive(
                "REPORT_FAILURE", reason="goal_verification_failed",
                payload={"verification": self._verification.as_dict(),
                         "stop_request": True,
                         "measured_rest": self._measured_rest})
        self._transition(REPLANNING, "goal_verification_failed_replan")
        return self._directive(
            "TASK_LEVEL_RECOVERY", reason="goal_verification_failed",
            payload={"verification": self._verification.as_dict(),
                     "replan": True,
                     "note": "independent verifier said the goal was not met"})

    def _handle_vln_ended(self, event: dict[str, Any]) -> SupervisorDirective:
        status = str(event.get("status") or "").upper()
        reason = str(event.get("reason") or "")
        if status in ("CANCELLED", "CANCELED"):
            if self._stop_requested:
                return self._handle_stop_ack(event)
            self._transition(FAILED, "vln_cancelled")
            self._runtime_finish(FAILED, "VLN_CANCELLED")
            return self._directive("REPORT_FAILURE", reason="vln_cancelled",
                                   payload={"event": event})
        if status in ("COMPLETED", "COMPLETED_OK", "POLICY_STOP") \
                or reason in ("POLICY_STOP",):
            if self._state != GOAL_VERIFYING:
                self._transition(GOAL_VERIFYING, "vln_completed")
            return self._directive(
                "VERIFY_GOAL", reason="vln_completed_requires_verification",
                payload={"event": event,
                         "note": "active_vln completion is not goal proof"})
        self._transition(FAILED, "vln_failed")
        self._runtime_finish(FAILED, reason or "VLN_FAILED")
        return self._directive("REPORT_FAILURE", reason=reason or "vln_failed",
                               payload={"event": event})

    def _handle_error(self, event: dict[str, Any]) -> SupervisorDirective:
        self._last_error = str(event.get("reason")
                               or event.get("error") or "execution_error")
        self._motion_ok = False
        if self._state not in TERMINAL:
            self._transition(FAILED, "error")
            self._runtime_finish(FAILED, self._last_error)
        return self._directive(
            "REPORT_FAILURE", reason=self._last_error,
            payload={"event": event, "stop_request": True,
                     "measured_rest": False})

    def _handle_stop_ack(self, event: dict[str, Any]) -> SupervisorDirective:
        self._stop_ack = event.get("stop_ack") or event.get("ack")
        self._measured_rest = bool(event.get("measured_rest", False))
        if self._state != STOPPING:
            try:
                self._transition(STOPPING, "stop_ack")
            except ValueError:
                pass
        if self._state == STOPPING:
            self._transition(STOPPED, "stop_ack")
        self._runtime_finish(CANCELLED, "USER_CANCELLED")
        return self._directive(
            "STOPPED", reason="stop_ack",
            payload={"stop_ack": self._stop_ack,
                     "measured_rest": self._measured_rest,
                     "note": ("stop ack is not measured rest"
                              if not self._measured_rest else
                              "measured rest confirmed")})

    # -- queries ---------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        runtime_snapshot = None
        try:
            snap = self._runtime.snapshot(
                self._handle.run_id if self._handle else None)
            runtime_snapshot = snap.as_dict() if snap is not None else None
        except Exception:
            runtime_snapshot = None
        return {
            "task_id": self._task_id,
            "instruction": self._instruction,
            "state": self._state,
            "run_id": self._run_id,
            "turn_id": self._turn_id,
            "started_at": self._started_at,
            "updated_at": self._updated_at,
            "blocked_streak": self._blocked_streak,
            "same_block_streak": self._same_block_streak,
            "timeout_streak": self._timeout_streak,
            "stale_streak": self._stale_streak,
            "recovery_count": self._recovery_count,
            "verification_failures": self._verification_failures,
            "last_feedback": self._last_feedback,
            "last_error": self._last_error,
            "stop_requested": self._stop_requested,
            "stop_ack": self._stop_ack,
            "measured_rest": self._measured_rest,
            "verification": (self._verification.as_dict()
                             if self._verification else None),
            "success_report": (self._success_report.as_dict()
                               if self._success_report else None),
            "state_history": list(self._state_history),
            "runtime": runtime_snapshot,
            "motion_ok": self._motion_ok,
            "collision_free": self._collision_free,
        }