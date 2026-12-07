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

"""M3-04E2: offline Agent-supervised VLN session.

The session is a thin, transport-agnostic driver over the pure
NavigationTaskSupervisor.  The live wiring supplies the existing
ActiveVlnPolicyAdapter/ObservationBinder as the policy/observer and the
opt-in prefix-safe executor as the motion adapter.  This module never
publishes motion; it only turns supervisor directives into calls on the
injected adapters.

The loop is deliberately event-driven and keeps the four success notions
separate (agent task / VLN navigation / motion execution / collision-free)
in the supervisor's SuccessReport.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from dimos.navigation.experimental.active_vln.navigation_task_supervisor import (
    NavigationTaskSupervisor,
    SupervisorConfig,
    SupervisorDirective,
)


class PolicySession(Protocol):
    def begin(self, instruction: str, run_id: str) -> None: ...
    def decide(self, observation: dict[str, Any],
               feedback: dict[str, Any] | None) -> dict[str, Any]: ...
    def cancel(self) -> None: ...


class ObservationProvider(Protocol):
    def observe(self) -> dict[str, Any]: ...


class ChunkExecutor(Protocol):
    def execute(self, actions: list[dict[str, Any]], *,
                run_id: str, action_chunk_id: str,
                observation_id: str, map_revision: str) -> Any: ...


class IndependentGoalVerifier(Protocol):
    def verify(self, snapshot: dict[str, Any],
               observation: dict[str, Any] | None) -> dict[str, Any]: ...


@dataclass
class SessionResult:
    status: str
    task_id: str | None
    steps: int
    directives: list[dict[str, Any]] = field(default_factory=list)
    feedbacks: list[dict[str, Any]] = field(default_factory=list)
    verification: dict[str, Any] | None = None
    snapshot: dict[str, Any] | None = None
    success_report: dict[str, Any] | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "task_id": self.task_id,
            "steps": self.steps,
            "directives": self.directives,
            "feedbacks": self.feedbacks,
            "verification": self.verification,
            "snapshot": self.snapshot,
            "success_report": self.success_report,
            "error": self.error,
        }


class SupervisedVlnSession:
    """One offline closed-loop task; no low-level motion command path."""

    def __init__(self, policy: PolicySession, observer: ObservationProvider,
                 executor: ChunkExecutor, verifier: IndependentGoalVerifier,
                 *, config: SupervisorConfig | None = None,
                 max_steps: int = 30) -> None:
        self.policy = policy
        self.observer = observer
        self.executor = executor
        self.verifier = verifier
        self.supervisor = NavigationTaskSupervisor(config)
        self.max_steps = max(1, int(max_steps))

    def _dispatch(self, directive: SupervisorDirective,
                  observation: dict[str, Any] | None,
                  feedback: dict[str, Any] | None,
                  run_id: str) -> tuple[SupervisorDirective, Any]:
        kind = directive.kind
        if kind == "WAIT_FOR_OBSERVATION":
            obs = self.observer.observe()
            return self.supervisor.handle_event({
                "event": "OBSERVATION_READY",
                "observation_id": obs.get("observation_id"),
                "map_revision": obs.get("map_revision"),
            }), obs
        if kind in ("CALL_ACTIVE_VLN", "TASK_LEVEL_RECOVERY"):
            if observation is None:
                raise RuntimeError("policy decision requested without observation")
            decision = self.policy.decide(observation, feedback)
            return self.supervisor.handle_event({
                "event": "POLICY_DECISION",
                "observation_id": observation.get("observation_id"),
                "map_revision": observation.get("map_revision"),
                "action_chunk_id": decision.get("action_chunk_id"),
                "actions": decision.get("actions") or [],
                "terminal": bool(decision.get("terminal", False)),
            }), observation
        if kind == "EXECUTE_CHUNK":
            payload = directive.payload
            if observation is None:
                raise RuntimeError("chunk execution requested without observation")
            feedback_obj = self.executor.execute(
                payload.get("actions") or [],
                run_id=run_id,
                action_chunk_id=str(payload.get("action_chunk_id") or ""),
                observation_id=str(observation.get("observation_id") or ""),
                map_revision=str(observation.get("map_revision") or ""),
            )
            fb = (feedback_obj.as_dict()
                  if hasattr(feedback_obj, "as_dict") else dict(feedback_obj))
            return self.supervisor.handle_event({
                "event": "EXECUTION_FEEDBACK", "feedback": fb,
            }), observation
        if kind == "VERIFY_GOAL":
            verification = self.verifier.verify(
                self.supervisor.snapshot(), observation)
            return self.supervisor.handle_event({
                "event": "GOAL_VERIFICATION", "verification": verification,
            }), observation
        if kind in ("REPORT_SUCCESS", "REPORT_FAILURE", "STOPPED"):
            return directive, observation
        if kind == "REJECT_EVENT":
            raise RuntimeError(f"supervisor rejected event: {directive.reason}")
        return directive, observation

    def run(self, instruction: str, *, run_id: str = "m3-04e2-session"
            ) -> SessionResult:
        result = SessionResult(status="FAILED", task_id=None, steps=0)
        directive = self.supervisor.start(instruction)
        result.directives.append(directive.as_dict())
        snapshot = self.supervisor.snapshot()
        result.task_id = snapshot.get("task_id")
        if directive.kind != "START_ACTIVE_VLN":
            result.status = directive.kind
            result.snapshot = snapshot
            return result
        try:
            self.policy.begin(instruction, run_id)
            directive = self.supervisor.handle_event({
                "event": "VLN_STARTED", "run_id": run_id})
            result.directives.append(directive.as_dict())
            observation: dict[str, Any] | None = None
            feedback: dict[str, Any] | None = None
            for step in range(1, self.max_steps + 1):
                result.steps = step
                directive, observation = self._dispatch(
                    directive, observation, feedback, run_id)
                result.directives.append(directive.as_dict())
                if directive.kind in ("REPORT_SUCCESS", "REPORT_FAILURE",
                                      "STOPPED"):
                    result.status = directive.kind
                    if directive.kind == "REPORT_FAILURE":
                        try:
                            self.policy.cancel()
                        except Exception:
                            pass
                    break
                if directive.kind == "CALL_ACTIVE_VLN":
                    feedback = (self.supervisor.snapshot().get(
                        "last_feedback"))
            result.snapshot = self.supervisor.snapshot()
            result.feedbacks = [
                fb for fb in [result.snapshot.get("last_feedback")]
                if fb is not None]
            result.verification = result.snapshot.get("verification")
            result.success_report = result.snapshot.get("success_report")
            if result.status not in ("REPORT_SUCCESS", "REPORT_FAILURE",
                                     "STOPPED"):
                result.status = "MAX_STEPS"
                result.error = f"session exceeded {self.max_steps} steps"
            return result
        except Exception as exc:
            result.error = f"{type(exc).__name__}: {exc}"
            result.status = "EXCEPTION"
            result.snapshot = self.supervisor.snapshot()
            try:
                self.policy.cancel()
            except Exception:
                pass
            return result