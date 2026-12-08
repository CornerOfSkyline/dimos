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

"""M3-04E2-LIVE-02 supervisor-gated reference navigation tools.

The supervisor owns the real task lifecycle.  The Agent never calls the
low-level inference/execution primitives: those are RPCs on the reference
skill and only this module invokes them after a state check.  Every model
decision is bound to task_id/run_id/observation_id/map_revision/
action_chunk_id and can be consumed exactly once.

High-level tools exposed to the Agent:

* observe_reference_navigation
* start_reference_navigation
* advance_reference_navigation
* recover_reference_navigation
* get_reference_navigation_status
* verify_reference_goal
* stop_reference_navigation

The supervisor emits true events from runtime/executor feedback; it never
accepts an Agent-authored execution result or ``verified=true`` payload.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import time
from typing import Any
import uuid

from dimos.agents.annotation import skill
from dimos.agents.capabilities import CAP_MOVEMENT
from dimos.agents.skill_result import SkillResult
from dimos.core.core import rpc
from dimos.core.module import Module, ModuleConfig
from dimos.navigation.experimental.active_vln.navigation_task_supervisor import (
    NavigationTaskSupervisor,
    SupervisorConfig,
)
from dimos.navigation.experimental.active_vln.reference_active_vln_skill import (
    ReferenceActiveVlnSkillSpec,
)
from dimos.spec.utils import Spec
from typing import Protocol


class ReferenceNavigationSupervisorSpec(Spec, Protocol):
    def get_supervisor_status(self) -> dict[str, Any]: ...
    def authorize_local_recovery(self, task_id: str,
                                 option_id: str) -> dict[str, Any]: ...
    def report_local_recovery_feedback(self, task_id: str,
                                       feedback: dict[str, Any]
                                       ) -> dict[str, Any]: ...


class ReferenceNavigationSupervisorConfig(ModuleConfig):
    max_turns: int = 12
    blocked_budget: int = 3
    same_block_budget: int = 2
    timeout_budget: int = 2
    stale_budget: int = 2
    recovery_budget: int = 2
    task_timeout_s: float = 900.0


@dataclass
class _ReferenceObservationResult(SkillResult):
    """A SkillResult whose native image follows as a tool artifact."""

    image_path: str = ""

    def agent_encode(self) -> list[dict[str, Any]]:
        from dimos.msgs.sensor_msgs.Image import Image
        image = Image.from_file(self.image_path)
        return [{"type": "text",
                 "text": json.dumps(self.metadata, sort_keys=True)},
                *image.agent_encode()]


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    return {"error": f"unexpected_tool_result:{type(value).__name__}"}


class ReferenceNavigationTaskSupervisorSkill(Module):
    """Agent-facing high-level navigation; owns admission and authorization."""

    config: ReferenceNavigationSupervisorConfig
    reference_skill: ReferenceActiveVlnSkillSpec

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        cfg = SupervisorConfig(
            max_turns=int(self.config.max_turns),
            blocked_budget=int(self.config.blocked_budget),
            same_block_budget=int(self.config.same_block_budget),
            timeout_budget=int(self.config.timeout_budget),
            stale_budget=int(self.config.stale_budget),
            recovery_budget=int(self.config.recovery_budget),
            task_timeout_s=float(self.config.task_timeout_s),
        )
        self._supervisor = NavigationTaskSupervisor(cfg)
        self._task_id: str | None = None
        self._single_episode_started = False
        self._pending_authorization: dict[str, Any] | None = None
        self._needs_recovery = False
        self._recoveries_performed = 0
        self._collision_precheck_blocks = 0
        self._collision_prechecks: list[dict[str, Any]] = []
        self._pending_local_recovery: dict[str, Any] | None = None
        self._local_recoveries_performed = 0

    # -- helpers -------------------------------------------------------------

    def _reference(self) -> Any:
        return self.reference_skill

    def _active_task(self, task_id: str = "") -> tuple[bool, str]:
        snapshot = self._supervisor.snapshot()
        active = snapshot.get("task_id")
        requested = task_id or self._task_id or active
        if not requested:
            return False, "no_active_task"
        if active != requested:
            return False, f"task_id_mismatch: active={active!r}"
        return True, str(requested)

    def _reference_status(self, task_id: str) -> dict[str, Any]:
        return _as_dict(self._reference().get_session_status(task_id))

    def _supervisor_snapshot(self) -> dict[str, Any]:
        return self._supervisor.snapshot()

    def _emit(self, result: dict[str, Any]) -> str:
        return json.dumps(result, sort_keys=True)

    def _handle_error(self, task_id: str, reason: str) -> dict[str, Any]:
        directive = self._supervisor.handle_event({
            "event": "ERROR", "task_id": task_id, "reason": reason})
        return directive.as_dict()

    def _stop_and_ack(self, task_id: str, reason: str) -> tuple[dict[str, Any],
                                                                dict[str, Any]]:
        stop_directive = self._supervisor.request_stop(reason)
        stop_evidence = _as_dict(self._reference().stop_episode(
            task_id, reason))
        ack = {"stop_ack": stop_evidence.get("stop_ack"),
               "measured_rest": False,
               "measured_rest_status": "NOT_APPLICABLE",
               "reason": reason}
        state = self._supervisor.snapshot().get("state")
        if state not in ("SUCCEEDED", "FAILED", "STOPPED"):
            ack_directive = self._supervisor.handle_event({
                "event": "STOP_ACK", **ack}).as_dict()
        else:
            ack_directive = self._supervisor.snapshot()
        return stop_directive.as_dict(), {
            "ack": ack,
            "directive": ack_directive,
            "stop_evidence": stop_evidence,
        }

    def _deadline_check(self) -> dict[str, Any] | None:
        directive = self._supervisor.check_timeout()
        if directive is None:
            return None
        return directive.as_dict()

    # -- Agent tools ---------------------------------------------------------

    @skill
    def observe_reference_navigation(self, task_id: str = "") -> str:
        """Return the current reference observation identity and pose.

        This is the real capture produced by the reference runtime.  It does
        not call ActiveVLN and does not move.  If the Agent provider has no
        image input, use this structured observation and never claim to have
        seen the pixels yourself.
        """
        ok, tid = self._active_task(task_id)
        if not ok:
            return self._emit({"error": tid})
        observation = _as_dict(self._reference().get_observation(tid))
        if "error" in observation:
            return self._emit({"error": observation["error"],
                               "task_id": tid})
        image_available = bool(observation.get("image_input_available"))
        payload = {
            "task_id": tid,
            "observation": observation,
            "image_input_available": image_available,
            "environment_mode": ("REFERENCE_FIRST_PERSON_IMAGE"
                                 if image_available else
                                 "REFERENCE_MAP_ASSISTED_STRUCTURED"),
            "note": ("The real first-person reference RGB is attached as a "
                     "native tool image." if image_available else
                     "The image bytes are stored and identified by capture "
                     "ID/SHA; structured feedback remains authoritative."),
            "supervisor": self._supervisor_snapshot(),
        }
        image_path = str(observation.get("observation_path") or "")
        if image_available and image_path:
            return _ReferenceObservationResult(
                message=json.dumps(payload, sort_keys=True),
                metadata=payload, image_path=image_path)
        return self._emit(payload)

    @skill
    def start_reference_navigation(self, instruction: str) -> str:
        """Create the single real reference navigation episode and capture
        its initial observation.  No model request and no motion."""
        if self._single_episode_started:
            return self._emit({
                "error": "episode_already_created",
                "task_id": self._task_id,
                "note": ("one real episode per run; restarting or stopping "
                         "does not reset budgets"),
            })
        snapshot = self._supervisor_snapshot()
        if snapshot.get("state") not in (None, "CREATED", "SUCCEEDED",
                                          "FAILED", "STOPPED"):
            return self._emit({"error": "supervisor_busy",
                               "state": snapshot.get("state")})
        task_id = f"m3-04e2-live02-{uuid.uuid4().hex[:10]}"
        created = _as_dict(self._reference().create_episode(
            instruction, task_id))
        if "error" in created:
            return self._emit({"error": created["error"],
                               "detail": created})
        directive = self._supervisor.start(instruction, task_id=task_id)
        if directive.kind != "START_ACTIVE_VLN":
            _as_dict(self._reference().stop_episode(task_id, "START_FAILED"))
            return self._emit({"error": "supervisor_start_rejected",
                               "directive": directive.as_dict()})
        started = self._supervisor.handle_event({
            "event": "VLN_STARTED", "task_id": task_id,
            "run_id": task_id})
        observation = _as_dict(self._reference().get_observation(task_id))
        if "error" in observation:
            self._stop_and_ack(task_id, "INITIAL_OBSERVATION_FAILED")
            return self._emit({"error": observation["error"]})
        ready = self._supervisor.handle_event({
            "event": "OBSERVATION_READY",
            "task_id": task_id,
            "observation_id": observation.get("observation_id"),
            "map_revision": observation.get("map_revision"),
        })
        self._task_id = task_id
        self._single_episode_started = True
        self._local_recoveries_performed = 0
        self._pending_local_recovery = None
        return self._emit({
            "status": "STARTED",
            "task_id": task_id,
            "instruction": instruction,
            "observation": observation,
            "directives": [directive.as_dict(), started.as_dict(),
                           ready.as_dict()],
            "supervisor": self._supervisor_snapshot(),
            "budgets": {
                "agent_llm": "enforced by the HTTP proxy in another worker",
                "activevln": created.get("budget"),
                "max_primitives": 45,
                "max_recoveries": 2,
                "episode_timeout_s": self.config.task_timeout_s,
            },
            "physical_success": False,
        })

    @skill(uses=[CAP_MOVEMENT])
    def advance_reference_navigation(self, task_id: str = "") -> str:
        """Perform exactly one cycle: confirm a fresh observation, ActiveVLN
        infer once, supervisor authorization, one prefix-safe chunk, real
        feedback, new observation.  Never loops an episode."""
        ok, tid = self._active_task(task_id)
        if not ok:
            return self._emit({"error": tid})
        snapshot = self._supervisor_snapshot()
        if snapshot.get("state") in ("SUCCEEDED", "FAILED", "STOPPED"):
            return self._emit({"error": "task_terminal",
                               "state": snapshot.get("state")})
        if self._needs_recovery:
            return self._emit({
                "error": "recovery_required",
                "task_id": tid,
                "last_feedback": snapshot.get("last_feedback"),
                "note": ("the last real execution was blocked/partial; call "
                         "recover_reference_navigation with a semantic local "
                         "subgoal, then advance"),
            })
        ref_status = self._reference_status(tid)
        if ref_status.get("emergency_stop") or \
                ref_status.get("stopped"):
            stop_directive, stop = self._stop_and_ack(tid, "EMERGENCY_STOP")
            return self._emit({"error": "emergency_stop",
                               "stop_directive": stop_directive,
                               "stop": stop})
        timeout = self._deadline_check()
        if timeout is not None:
            stop_directive, stop = self._stop_and_ack(tid, "TASK_TIMEOUT")
            return self._emit({"error": "episode_deadline_exceeded",
                               "timeout_directive": timeout,
                               "stop_directive": stop_directive,
                               "stop": stop})
        observation = _as_dict(self._reference().get_observation(tid))
        if "error" in observation:
            directive = self._handle_error(tid, f"observation_unusable: "
                                                f"{observation['error']}")
            self._stop_and_ack(tid, "OBSERVATION_UNUSABLE")
            return self._emit({"error": "observation_unusable",
                               "detail": observation,
                               "directive": directive})
        state = self._supervisor_snapshot().get("state")
        observation_directive: dict[str, Any] | None = None
        if state != "WAITING_FOR_POLICY":
            directive = self._supervisor.handle_event({
                "event": "OBSERVATION_READY",
                "task_id": tid,
                "observation_id": observation.get("observation_id"),
                "map_revision": observation.get("map_revision"),
            })
            observation_directive = directive.as_dict()
            if directive.kind != "CALL_ACTIVE_VLN":
                return self._emit({
                    "error": "supervisor_rejected_observation",
                    "directive": directive.as_dict(),
                    "supervisor": self._supervisor_snapshot(),
                })
        decision = _as_dict(self._reference().infer_once(
            tid, str(observation.get("observation_id") or ""),
            str(observation.get("map_revision") or "")))
        if "error" in decision:
            directive = self._handle_error(
                tid, f"activevln_infer: {decision['error']}")
            stop = None
            if directive.get("kind") in ("REPORT_FAILURE",
                                           "STOP_ACTIVE_VLN"):
                _, stop = self._stop_and_ack(tid, "MODEL_ERROR")
            return self._emit({"error": "activevln_infer_failed",
                               "detail": decision,
                               "directive": directive,
                               "stop": stop,
                               "supervisor": self._supervisor_snapshot()})
        policy_event = {
            "event": "POLICY_DECISION",
            "task_id": tid,
            "run_id": decision.get("run_id"),
            "action_chunk_id": decision.get("action_chunk_id"),
            "observation_id": decision.get("observation_id"),
            "map_revision": decision.get("map_revision"),
            "turn_id": decision.get("turn_id"),
            "actions": decision.get("actions") or [],
            "terminal": bool(decision.get("terminal")),
        }
        policy_directive = self._supervisor.handle_event(policy_event)
        if policy_directive.kind != "EXECUTE_CHUNK":
            self._stop_and_ack(tid, "SUPERVISOR_REJECTED_DECISION")
            return self._emit({
                "error": "supervisor_rejected_decision",
                "directive": policy_directive.as_dict(),
                "decision": decision,
                "supervisor": self._supervisor_snapshot(),
            })
        authorization = {
            "authorization_id": uuid.uuid4().hex,
            "task_id": tid,
            "run_id": decision.get("run_id"),
            "action_chunk_id": decision.get("action_chunk_id"),
            "observation_id": decision.get("observation_id"),
            "map_revision": decision.get("map_revision"),
            "turn_id": decision.get("turn_id"),
        }
        self._pending_authorization = authorization
        execution = _as_dict(self._reference().execute_once(
            tid, authorization))
        self._pending_authorization = None
        if "error" in execution:
            directive = self._handle_error(
                tid, f"execute_once: {execution['error']}")
            _, stop = self._stop_and_ack(tid, "EXECUTION_REJECTED")
            return self._emit({"error": "execute_rejected",
                               "detail": execution,
                               "directive": directive,
                               "stop": stop,
                               "supervisor": self._supervisor_snapshot()})
        feedback = execution.get("feedback") or {}
        if feedback.get("blocked_action") is not None:
            self._collision_precheck_blocks += 1
            self._collision_prechecks.append({
                "action_chunk_id": feedback.get("action_chunk_id"),
                "observation_id": feedback.get("observation_id"),
                "blocked_action": feedback.get("blocked_action"),
                "collision_reason": feedback.get("collision_reason"),
                "physical_collision": False,
                "classification": "SAFETY_PRECHECK_BLOCKED",
            })
        feedback_directive = self._supervisor.handle_event({
            "event": "EXECUTION_FEEDBACK",
            "task_id": tid,
            "feedback": feedback,
        })
        action = feedback_directive.kind
        if action in ("WAIT_FOR_OBSERVATION", "TASK_LEVEL_RECOVERY") and \
                (feedback_directive.payload or {}).get("replan"):
            self._needs_recovery = True
        if feedback.get("emergency_cancel"):
            stop_directive, stop = self._stop_and_ack(tid, "EMERGENCY_STOP")
            return self._emit({
                "status": "EMERGENCY_STOPPED",
                "task_id": tid,
                "decision": decision,
                "feedback": feedback,
                "directives": [policy_directive.as_dict(),
                               feedback_directive.as_dict(),
                               stop_directive],
                "stop": stop,
                "supervisor": self._supervisor_snapshot(),
                "physical_success": False,
            })
        stop = None
        if action in ("REPORT_FAILURE", "STOP_ACTIVE_VLN"):
            stop_directive, stop = self._stop_and_ack(
                tid, str(feedback_directive.reason or "EXECUTION_STOP"))
            stop_kind = stop_directive.get("kind")
            if stop_kind and stop_kind != "NONE":
                action = stop_kind
        if self._supervisor.check_timeout() is not None:
            stop_directive, timeout_stop = self._stop_and_ack(
                tid, "TASK_TIMEOUT")
            stop = {"deadline": stop_directive, "stop": timeout_stop}
            action = "REPORT_FAILURE"
        next_tool = {
            "VERIFY_GOAL": "verify_reference_goal",
            "WAIT_FOR_OBSERVATION": ("recover_reference_navigation"
                                     if self._needs_recovery else
                                     "advance_reference_navigation"),
            "TASK_LEVEL_RECOVERY": "recover_reference_navigation",
            "REPORT_SUCCESS": "stop_reference_navigation",
            "REPORT_FAILURE": "stop_reference_navigation",
            "STOP_ACTIVE_VLN": "stop_reference_navigation",
        }.get(action, "get_reference_navigation_status")
        return self._emit({
            "status": execution.get("status"),
            "task_id": tid,
            "decision": {
                "action_chunk_id": decision.get("action_chunk_id"),
                "observation_id": decision.get("observation_id"),
                "map_revision": decision.get("map_revision"),
                "turn_id": decision.get("turn_id"),
                "actions": decision.get("actions"),
                "terminal": decision.get("terminal"),
                "raw_response": decision.get("raw_response"),
                "model_request_index": decision.get("model_request_index"),
            },
            "feedback": feedback,
            "new_observation": execution.get("new_observation"),
            "observation_directive": observation_directive,
            "policy_directive": policy_directive.as_dict(),
            "feedback_directive": feedback_directive.as_dict(),
            "next_tool": next_tool,
            "needs_recovery": self._needs_recovery,
            "collision_precheck_blocked": bool(self._collision_prechecks),
            "collision_precheck_blocks": self._collision_precheck_blocks,
            "physical_collision": "NOT_OBSERVED",
            "stop": stop,
            "supervisor": self._supervisor_snapshot(),
            "budgets": {
                "activevln": execution.get("budget"),
                "session": execution.get("session"),
                "max_recoveries": 2,
            },
            "physical_success": False,
        })

    @skill
    def recover_reference_navigation(self, task_id: str = "",
                                     subgoal: str = "") -> str:
        """Request a new observation and a semantic local subgoal after a
        real BLOCKED/PARTIAL feedback.  No coordinates, speeds or raw motion
        actions are accepted.  This tool does not move."""
        ok, tid = self._active_task(task_id)
        if not ok:
            return self._emit({"error": tid})
        if not self._needs_recovery:
            return self._emit({
                "error": "recovery_not_required",
                "last_feedback": self._supervisor_snapshot().get(
                    "last_feedback"),
            })
        if self._recoveries_performed >= 2:
            return self._emit({"error": "recovery_budget_exhausted",
                               "recoveries": self._recoveries_performed})
        timeout = self._deadline_check()
        if timeout is not None:
            stop_directive, stop = self._stop_and_ack(tid, "TASK_TIMEOUT")
            return self._emit({"error": "episode_deadline_exceeded",
                               "timeout_directive": timeout,
                               "stop_directive": stop_directive,
                               "stop": stop})
        recovered = _as_dict(self._reference().recover_observation(
            tid, subgoal))
        if "error" in recovered:
            return self._emit({"error": "recovery_failed",
                               "detail": recovered,
                               "supervisor": self._supervisor_snapshot()})
        observation = recovered.get("observation") or {}
        directive = self._supervisor.handle_event({
            "event": "OBSERVATION_READY",
            "task_id": tid,
            "observation_id": observation.get("observation_id"),
            "map_revision": observation.get("map_revision"),
        })
        if directive.kind != "CALL_ACTIVE_VLN":
            return self._emit({
                "error": "supervisor_rejected_recovery",
                "directive": directive.as_dict(),
                "supervisor": self._supervisor_snapshot(),
            })
        self._needs_recovery = False
        self._recoveries_performed += 1
        return self._emit({
            "status": "RECOVERING",
            "task_id": tid,
            "subgoal": recovered.get("recovery", {}).get("subgoal"),
            "observation": observation,
            "directive": directive.as_dict(),
            "next_tool": "advance_reference_navigation",
            "recoveries_performed": self._recoveries_performed,
            "supervisor": self._supervisor_snapshot(),
            "physical_success": False,
        })

    @skill
    def get_reference_navigation_status(self, task_id: str = "") -> str:
        """Return trustworthy task state, budgets, blocking, observation ID
        and completed actions.  Read-only."""
        snapshot = self._supervisor_snapshot()
        if not task_id:
            task_id = self._task_id or snapshot.get("task_id") or ""
        reference = (self._reference_status(task_id)
                     if task_id else {"error": "no_active_task"})
        return self._emit({
            "task_id": task_id or None,
            "supervisor": snapshot,
            "reference": reference,
            "pending_authorization": self._pending_authorization,
            "needs_recovery": self._needs_recovery,
            "recoveries_performed": self._recoveries_performed,
            "local_recoveries_performed": self._local_recoveries_performed,
            "pending_local_recovery": self._pending_local_recovery,
            "single_episode_started": self._single_episode_started,
            "collision_precheck_blocked": bool(self._collision_prechecks),
            "collision_precheck_blocks": self._collision_precheck_blocks,
            "collision_prechecks": self._collision_prechecks,
            "physical_collision": "NOT_OBSERVED",
            "physical_success": False,
        })

    @skill
    def verify_reference_goal(self, task_id: str = "") -> str:
        """Run the independent geometric verifier against the real runtime
        pose.  The Agent cannot submit verification values."""
        ok, tid = self._active_task(task_id)
        if not ok:
            return self._emit({"error": tid})
        verification = _as_dict(self._reference().verify_goal(tid))
        if "error" in verification:
            return self._emit({"error": "verification_failed",
                               "detail": verification})
        directive = self._supervisor.handle_event({
            "event": "GOAL_VERIFICATION",
            "task_id": tid,
            "verification": {
                "verified": bool(verification.get("verified")),
                "verifier_id": verification.get("verifier_id"),
                "evidence_id": verification.get("evidence_id"),
                "evidence": {
                    "NE_m": verification.get("NE_m"),
                    "success_radius_m": verification.get(
                        "success_radius_m"),
                    "model_stop_observed": verification.get(
                        "model_stop_observed"),
                },
                "timestamp": verification.get("timestamp"),
            },
        })
        if directive.kind == "TASK_LEVEL_RECOVERY":
            self._needs_recovery = True
        if directive.kind == "REPORT_FAILURE":
            self._stop_and_ack(tid, "GOAL_VERIFICATION_FAILED")
        return self._emit({
            "task_id": tid,
            "verification": verification,
            "directive": directive.as_dict(),
            "next_tool": ("recover_reference_navigation"
                          if self._needs_recovery else
                          "stop_reference_navigation"),
            "collision_precheck_blocked": bool(self._collision_prechecks),
            "collision_precheck_blocks": self._collision_precheck_blocks,
            "physical_collision": "NOT_OBSERVED",
            "supervisor": self._supervisor_snapshot(),
            "physical_success": False,
        })

    @skill
    def stop_reference_navigation(self, task_id: str = "",
                                  reason: str = "AGENT_STOP") -> str:
        """Remove execution authority, clear any pending decision and stop
        the reference runtime.  Stop is final for this run."""
        ok, tid = self._active_task(task_id)
        if not ok:
            return self._emit({"error": tid})
        stop_directive, stop = self._stop_and_ack(tid, reason)
        return self._emit({
            "status": "STOPPED",
            "task_id": tid,
            "stop_directive": stop_directive,
            "stop": stop,
            "supervisor": self._supervisor_snapshot(),
            "reference": self._reference_status(tid),
            "physical_success": False,
        })

    @rpc
    def authorize_local_recovery(self, task_id: str,
                                 option_id: str) -> dict[str, Any]:
        """Authorize one deterministic local recovery option.

        The Supervisor re-reads the reference planner snapshot, requires a
        real blocked/partial context, binds the option to the current
        observation/map and creates a one-use authorization.  It never
        accepts Agent-authored coordinates or action lists.
        """
        ok, tid = self._active_task(task_id)
        if not ok:
            return {"error": tid}
        if not self._needs_recovery:
            return {"error": "recovery_not_required",
                    "last_feedback": self._supervisor_snapshot().get(
                        "last_feedback")}
        if self._local_recoveries_performed >= 2:
            return {"error": "local_recovery_budget_exhausted"}
        if self._pending_local_recovery is not None:
            return {"error": "local_recovery_already_authorized"}
        state = self._supervisor_snapshot().get("state")
        if state not in ("RECOVERING", "REPLANNING", "WAITING_FOR_OBSERVATION",
                          "BLOCKED", "WAITING_FOR_POLICY"):
            return {"error": "local_recovery_wrong_state", "state": state}
        options_doc = _as_dict(
            self._reference().get_local_recovery_options(tid))
        if "error" in options_doc:
            return {"error": "local_options_unavailable",
                    "detail": options_doc}
        option = next((o for o in options_doc.get("options") or []
                       if o.get("option_id") == option_id), None)
        if option is None:
            return {"error": "unknown_or_stale_local_option",
                    "option_id": option_id}
        actions = list(option.get("actions") or [])
        if not actions or len(actions) > 2:
            return {"error": "local_recovery_action_limit"}
        observation_id = options_doc.get("observation_id")
        map_revision = options_doc.get("map_revision")
        if state != "WAITING_FOR_POLICY":
            observation_directive = self._supervisor.handle_event({
                "event": "OBSERVATION_READY",
                "task_id": tid,
                "observation_id": observation_id,
                "map_revision": map_revision,
            })
            if observation_directive.kind != "CALL_ACTIVE_VLN":
                return {"error": "local_observation_rejected",
                        "directive": observation_directive.as_dict()}
        chunk_id = (f"local-{tid}-{option_id}-"
                    f"{self._local_recoveries_performed + 1}")
        policy_directive = self._supervisor.handle_event({
            "event": "POLICY_DECISION",
            "task_id": tid,
            "run_id": tid,
            "action_chunk_id": chunk_id,
            "observation_id": observation_id,
            "map_revision": map_revision,
            "turn_id": self._supervisor_snapshot().get("turn_id"),
            "actions": actions,
            "terminal": False,
            "execution_kind": "AGENT_LOCAL_RECOVERY",
        })
        if policy_directive.kind != "EXECUTE_CHUNK":
            return {"error": "local_policy_rejected",
                    "directive": policy_directive.as_dict()}
        authorization = {
            "authorization_id": uuid.uuid4().hex,
            "task_id": tid,
            "option_id": option_id,
            "observation_id": observation_id,
            "map_revision": map_revision,
            "action_chunk_id": chunk_id,
            "actions": actions,
            "execution_kind": "AGENT_LOCAL_RECOVERY",
        }
        self._pending_local_recovery = {
            **authorization,
            "option": option,
        }
        return {
            "status": "LOCAL_RECOVERY_AUTHORIZED",
            "task_id": tid,
            "option": option,
            "authorization": authorization,
            "policy_directive": policy_directive.as_dict(),
            "supervisor": self._supervisor_snapshot(),
        }

    @rpc
    def report_local_recovery_feedback(self, task_id: str,
                                       feedback: dict[str, Any]
                                       ) -> dict[str, Any]:
        """Consume the one-use local recovery authorization and update state."""
        ok, tid = self._active_task(task_id)
        if not ok:
            return {"error": tid}
        pending = self._pending_local_recovery
        if pending is None:
            return {"error": "no_pending_local_recovery"}
        if feedback.get("action_chunk_id") not in (
                None, pending["action_chunk_id"]):
            return {"error": "local_authorization_mismatch"}
        self._pending_local_recovery = None
        self._local_recoveries_performed += 1
        directive = self._supervisor.handle_event({
            "event": "EXECUTION_FEEDBACK",
            "task_id": tid,
            "feedback": feedback,
        })
        action = directive.kind
        if action in ("WAIT_FOR_OBSERVATION", "TASK_LEVEL_RECOVERY") and \
                (directive.payload or {}).get("replan"):
            self._needs_recovery = True
        elif action in ("WAIT_FOR_OBSERVATION", "VERIFY_GOAL"):
            self._needs_recovery = False
        stop = None
        if action in ("REPORT_FAILURE", "STOP_ACTIVE_VLN"):
            stop_directive, stop = self._stop_and_ack(
                tid, str(directive.reason or "LOCAL_RECOVERY_FAILED"))
            action = stop_directive.get("kind", action)
        return {
            "status": "LOCAL_RECOVERY_RECORDED",
            "task_id": tid,
            "directive": directive.as_dict(),
            "action": action,
            "needs_recovery": self._needs_recovery,
            "local_recoveries_performed": self._local_recoveries_performed,
            "stop": stop,
            "supervisor": self._supervisor_snapshot(),
        }

    @rpc
    def cancel_reference_navigation(self, reason: str = "EXTERNAL_CANCEL"
                                    ) -> dict[str, Any]:
        """Independent cancellation path, callable without the Agent LLM."""
        self._reference().request_emergency_cancel()
        snapshot = self._supervisor_snapshot()
        directive = self._supervisor.request_stop(reason)
        task_id = self._task_id
        stop_evidence = None
        if task_id:
            stop_evidence = _as_dict(self._reference().stop_episode(
                task_id, reason))
        return {
            "cancelled": True,
            "task_id": task_id,
            "directive": directive.as_dict(),
            "stop_evidence": stop_evidence,
            "previous_state": snapshot.get("state"),
        }

    @rpc
    def get_supervisor_status(self) -> dict[str, Any]:
        return {
            **self._supervisor_snapshot(),
            "needs_recovery": self._needs_recovery,
            "recoveries_performed": self._recoveries_performed,
            "local_recoveries_performed": self._local_recoveries_performed,
            "pending_local_recovery": self._pending_local_recovery,
            "single_episode_started": self._single_episode_started,
            "collision_precheck_blocks": self._collision_precheck_blocks,
            "physical_collision": "NOT_OBSERVED",
        }


reference_navigation_task_supervisor_skill = (
    ReferenceNavigationTaskSupervisorSkill.blueprint())
