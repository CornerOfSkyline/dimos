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

"""M3-02D/E: minimal live ActiveVLN -> Isaac Go2 closed loop.

This module composes the already accepted pieces; it does not introduce a
second VLN runtime or a new agent framework:

    ModelObservation (M3-02B, exact live RGB/capture identity)
        -> ObservationBinder (accepted capture only; no latest-image fallback)
        -> ActiveVlnPolicyAdapter (strict action decision)
        -> PolicyActionExecutor (VlnExecutionAdapter / _pd_drive)
        -> Isaac velocity surface (existing tele_cmd_vel / cmd_vel path)
        -> new ModelObservation (new Capture ID) before the next inference.

Only a *new* capture can drive the next turn.  A repeated Capture ID is never
fed to the model again, and no action is executed unless it came from the
current live run.  STOP, operator cancellation, observation timeout, policy
failure and execution failure all leave the motion surface commanded to zero.

The module is transport-agnostic: a Dimos Module/blueprint supplies an
`ObservationQueue` wired to `IsaacGo2Connection.model_observation`, a
`VlnExecutionAdapter`, and a small motion surface with `_latest_odom`,
`tele_cmd_vel`, `_running` and `config`.  Tests use fakes.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
import threading
import time
from typing import Any, Protocol

from dimos.navigation.experimental.active_vln.policy_adapter import (
    ActiveVlnPolicyAdapter,
    PolicyAction,
    PolicyResult,
)
from dimos.navigation.experimental.vln_execution_adapter import (
    ExecutionStatus,
    VlnActionRequest,
    VlnActionResult,
    VlnExecutionAdapter,
)
from dimos.navigation.experimental.vln_task import (
    CANCELLED,
    COMPLETED,
    EXECUTION_ERROR,
    FAILED,
    POLICY_ERROR,
    POLICY_STOP,
    TURN_BUDGET_EXHAUSTED,
    USER_CANCELLED,
    VlnTaskRuntime,
)
from dimos.simulation.isaac_go2.observation import (
    ModelObservation,
    ObservationBinder,
)

STATUS_COMPLETED = "COMPLETED"
STATUS_CANCELLED = "CANCELLED"
STATUS_BUSY = "BUSY"
STATUS_SENSOR_UNAVAILABLE = "SENSOR_UNAVAILABLE"
STATUS_POLICY_ERROR = "POLICY_ERROR"
STATUS_EXECUTION_ERROR = "EXECUTION_ERROR"
STATUS_TURN_BUDGET = "TURN_BUDGET_EXHAUSTED"
STATUS_LOOP_TIMEOUT = "LOOP_TIMEOUT"


class MotionSurface(Protocol):
    """The small surface VlnExecutionAdapter/_pd_drive already consume."""

    config: Any
    _latest_odom: Any
    _running: threading.Event
    tele_cmd_vel: Any


class _VelocityPublisher:
    def __init__(self, publish: Callable[[Any], None]) -> None:
        self._publish = publish

    def publish(self, twist: Any) -> None:
        self._publish(twist)


class CommandVelocitySurface:
    """Adapt a `tele_cmd_vel` publisher and a live odom getter."""

    def __init__(self, publish: Callable[[Any], None],
                 get_odom: Callable[[], Any], config: Any,
                 running: threading.Event | None = None) -> None:
        self._publish = publish
        self._get_odom = get_odom
        self.config = config
        self._running = running or threading.Event()
        self._running.set()
        self.tele_cmd_vel = _VelocityPublisher(publish)

    @property
    def _latest_odom(self) -> Any:
        return self._get_odom()


class ObservationQueue:
    """A binder-gated queue of live ModelObservations by Capture ID."""

    def __init__(self, binder: ObservationBinder,
                 clock_ns: Callable[[], int] = time.monotonic_ns,
                 clock_wall: Callable[[], float] = time.time) -> None:
        self.binder = binder
        self._clock_ns = clock_ns
        self._clock_wall = clock_wall
        self._condition = threading.Condition()
        self._pending: deque[ModelObservation] = deque()
        self._closed = False

    def submit(self, payload: ModelObservation) -> None:
        """Accept one already-gate-passed live observation into the binder."""
        self.binder.submit(payload)
        with self._condition:
            if self._closed:
                return
            self._pending.append(payload)
            self._condition.notify_all()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def wait_for_new(self, after_capture_id: str | None,
                     timeout_s: float) -> ModelObservation | None:
        """Return the first queued capture different from `after_capture_id`."""
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        with self._condition:
            while True:
                for index, payload in enumerate(self._pending):
                    capture_id = payload.envelope.capture_id
                    if after_capture_id is None or \
                            capture_id != after_capture_id:
                        del self._pending[index]
                        return payload
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._closed:
                    return None
                self._condition.wait(timeout=remaining)

    def take_clocks(self) -> tuple[int, float]:
        return int(self._clock_ns()), float(self._clock_wall())


class PolicyActionExecutor:
    """Convert one strict PolicyAction to the existing execution adapter."""

    def __init__(self, execution_adapter: VlnExecutionAdapter,
                 surface: MotionSurface) -> None:
        self._adapter = execution_adapter
        self._surface = surface

    def execute(self, action: PolicyAction, *, run_id: str, turn_id: int,
                action_index: int,
                cancel: threading.Event | None = None) -> VlnActionResult:
        unit = "cm" if action.action_type == "forward" else "deg"
        request = VlnActionRequest(
            run_id=run_id,
            turn_id=turn_id,
            action_id=action.action_id,
            action_index=action_index,
            action_magnitude=float(action.magnitude),
            action_unit=unit,
            skill=self._surface,
            cancel=cancel,
        )
        return self._adapter.execute(request)


@dataclass
class ActionRecord:
    action: dict[str, Any]
    result: VlnActionResult

    def as_dict(self) -> dict[str, Any]:
        r = self.result
        return {
            "action": self.action,
            "status": r.status.value,
            "failure_reason": r.failure_reason,
            "outcome_reason": r.outcome_reason,
            "start_pose": r.start_pose,
            "end_pose": r.end_pose,
            "position_error_m": r.position_error_m,
            "heading_error_deg": r.heading_error_deg,
            "duration_s": r.duration_s,
        }


@dataclass
class LoopResult:
    status: str
    reason: str
    run_id: str | None = None
    turns: int = 0
    policy_results: list[dict[str, Any]] = field(default_factory=list)
    action_results: list[ActionRecord] = field(default_factory=list)
    last_capture_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "run_id": self.run_id,
            "turns": self.turns,
            "policy_results": self.policy_results,
            "action_results": [a.as_dict() for a in self.action_results],
            "last_capture_id": self.last_capture_id,
            "actions_executed_by_policy": False,
        }


class IsaacActiveVlnLoop:
    """One live instruction: infer -> bind -> act -> require a new capture."""

    def __init__(
        self,
        policy: ActiveVlnPolicyAdapter,
        inbox: ObservationQueue,
        executor: PolicyActionExecutor,
        *,
        max_turns: int = 8,
        observation_timeout_s: float = 10.0,
        task_timeout_s: float = 120.0,
        runtime: VlnTaskRuntime | None = None,
        clock_monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_turns < 1:
            raise ValueError("max_turns must be >= 1")
        self.policy = policy
        self.inbox = inbox
        self.executor = executor
        self.max_turns = int(max_turns)
        self.observation_timeout_s = float(observation_timeout_s)
        self.task_timeout_s = float(task_timeout_s)
        self.runtime = runtime
        self._clock = clock_monotonic

    def _finish_runtime(self, handle: Any, status: str, reason: str,
                        error: str | None = None) -> None:
        if handle is None:
            return
        if status == STATUS_COMPLETED:
            handle.finish(COMPLETED, POLICY_STOP)
        elif status == STATUS_CANCELLED:
            handle.finish(CANCELLED, USER_CANCELLED)
        else:
            handle.finish(FAILED, reason, error)

    def run(self, instruction: str,
            cancel: threading.Event | None = None) -> LoopResult:
        cancel = cancel or threading.Event()
        handle = None
        if self.runtime is not None:
            handle = self.runtime.begin(instruction, self.max_turns)
            if handle is None:
                return LoopResult(STATUS_BUSY, "run_already_active")
            self.runtime.mark_running(handle)
            cancel = handle.cancel  # the run's own event, never a shared flag

        begun = self.policy.begin_run(instruction)
        if begun.get("status") != "RUNNING":
            reason = str(begun.get("reason") or "policy_begin_failed")
            self._finish_runtime(handle, STATUS_POLICY_ERROR, reason)
            return LoopResult(STATUS_POLICY_ERROR, reason)

        deadline = self._clock() + self.task_timeout_s
        policy_results: list[dict[str, Any]] = []
        actions: list[ActionRecord] = []
        after_capture: str | None = None
        turns = 0
        try:
            for turn in range(1, self.max_turns + 1):
                turns = turn
                if cancel.is_set():
                    self.policy.cancel()
                    self._finish_runtime(handle, STATUS_CANCELLED,
                                         USER_CANCELLED)
                    return LoopResult(STATUS_CANCELLED, USER_CANCELLED,
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
                if self._clock() > deadline:
                    self.policy.cancel()
                    self._finish_runtime(handle, STATUS_LOOP_TIMEOUT,
                                         EXECUTION_ERROR, "task timeout")
                    return LoopResult(STATUS_LOOP_TIMEOUT, "task_timeout",
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
                if handle is not None:
                    self.runtime.set_stage(handle, "WAITING_OBSERVATION", turn)
                observation = self.inbox.wait_for_new(
                    after_capture, self.observation_timeout_s)
                if observation is None:
                    self.policy.cancel()
                    self._finish_runtime(handle, STATUS_SENSOR_UNAVAILABLE,
                                         EXECUTION_ERROR,
                                         "no new observation")
                    return LoopResult(STATUS_SENSOR_UNAVAILABLE,
                                      "no_new_observation",
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
                if handle is not None:
                    self.runtime.set_stage(handle, "INFERENCE", turn)
                now_ns, now_wall = self.inbox.take_clocks()
                result: PolicyResult = self.policy.step_from_binder(
                    self.inbox.binder, observation.envelope.envelope_id,
                    now_monotonic_ns=now_ns, now_wall_s=now_wall,
                    current_server_id=observation.envelope.server_id,
                    current_session_epoch=observation.envelope.session_epoch)
                policy_results.append(result.to_dict())
                if result.status == "CANCELLED":
                    self._finish_runtime(handle, STATUS_CANCELLED,
                                         USER_CANCELLED)
                    return LoopResult(STATUS_CANCELLED, USER_CANCELLED,
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
                if result.status == "STOP":
                    self._finish_runtime(handle, STATUS_COMPLETED, POLICY_STOP)
                    return LoopResult(STATUS_COMPLETED, POLICY_STOP,
                                      begun.get("run_id"), turns,
                                      policy_results, actions,
                                      result.observation.get("capture_id")
                                      if result.observation else after_capture)
                if result.status != "OK":
                    self.policy.cancel()
                    self._finish_runtime(handle, STATUS_POLICY_ERROR,
                                         result.reason or POLICY_ERROR)
                    return LoopResult(STATUS_POLICY_ERROR,
                                      result.reason or POLICY_ERROR,
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
                current_capture = (
                    result.observation.get("capture_id")
                    if result.observation else None)
                after_capture = current_capture or after_capture
                if handle is not None:
                    self.runtime.set_stage(handle, "ACTION_EXECUTION", turn)
                for index, action in enumerate(result.actions):
                    if cancel.is_set():
                        self.policy.cancel()
                        self._finish_runtime(handle, STATUS_CANCELLED,
                                             USER_CANCELLED)
                        return LoopResult(STATUS_CANCELLED, USER_CANCELLED,
                                          begun.get("run_id"), turns,
                                          policy_results, actions,
                                          after_capture)
                    action_result = self.executor.execute(
                        action, run_id=begun.get("run_id") or "",
                        turn_id=result.turn_id, action_index=index,
                        cancel=cancel)
                    actions.append(ActionRecord(action.to_dict(),
                                                action_result))
                    if action_result.status == ExecutionStatus.CANCELLED:
                        self._finish_runtime(handle, STATUS_CANCELLED,
                                             USER_CANCELLED)
                        return LoopResult(STATUS_CANCELLED, USER_CANCELLED,
                                          begun.get("run_id"), turns,
                                          policy_results, actions,
                                          after_capture)
                    if action_result.status in (
                            ExecutionStatus.EXECUTION_ERROR,
                            ExecutionStatus.SAFETY_REJECTED):
                        self.policy.cancel()
                        reason = action_result.failure_reason or "action_failed"
                        self._finish_runtime(handle, STATUS_EXECUTION_ERROR,
                                             reason, reason)
                        return LoopResult(STATUS_EXECUTION_ERROR, reason,
                                          begun.get("run_id"), turns,
                                          policy_results, actions,
                                          after_capture)
                    if action_result.status in (ExecutionStatus.BLOCKED,
                                                ExecutionStatus.TIMEOUT):
                        # The next observation is the policy's own recovery;
                        # never retry the same action blindly.
                        break
                # Loop continues and waits for a *new* capture ID.
            self.policy.cancel()
            self._finish_runtime(handle, STATUS_TURN_BUDGET,
                                 TURN_BUDGET_EXHAUSTED)
            return LoopResult(STATUS_TURN_BUDGET, TURN_BUDGET_EXHAUSTED,
                              begun.get("run_id"), turns, policy_results,
                              actions, after_capture)
        except Exception as exc:
            self.policy.cancel()
            self._finish_runtime(handle, STATUS_EXECUTION_ERROR,
                                 EXECUTION_ERROR, repr(exc))
            return LoopResult(STATUS_EXECUTION_ERROR,
                              f"{type(exc).__name__}: {exc}",
                              begun.get("run_id"), turns, policy_results,
                              actions, after_capture)
