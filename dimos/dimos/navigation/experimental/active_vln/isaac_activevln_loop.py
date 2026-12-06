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
                 running: threading.Event | None = None,
                 get_sim_time: Callable[[], float | None] | None = None,
                 get_status: Callable[[], dict[str, Any] | None] | None = None,
                 ) -> None:
        self._publish = publish
        self._get_odom = get_odom
        self.config = config
        self._running = running or threading.Event()
        self._running.set()
        self.tele_cmd_vel = _VelocityPublisher(publish)
        self._get_sim_time = get_sim_time
        self._get_status = get_status

    def get_sim_time(self) -> float | None:
        if self._get_sim_time is None:
            return None
        return self._get_sim_time()

    def get_status(self) -> dict[str, Any] | None:
        if self._get_status is None:
            return None
        return self._get_status()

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

    def clear(self) -> None:
        """Drop queued pre-arm/pre-action observations (binder history stays)."""
        with self._condition:
            self._pending.clear()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()

    def wait_for_new(self, after_capture_id: str | None,
                     timeout_s: float,
                     after_capture_wall_s: float | None = None,
                     after_seq: int | None = None,
                     after_server_id: str | None = None,
                     after_session_epoch: int | None = None,
                     ) -> ModelObservation | None:
        """Return a queued capture strictly after the action watermark."""
        deadline = time.monotonic() + max(0.0, float(timeout_s))
        with self._condition:
            while True:
                for index, payload in enumerate(self._pending):
                    envelope = payload.envelope
                    if after_capture_id is not None and \
                            envelope.capture_id == after_capture_id:
                        continue
                    if after_capture_wall_s is not None and \
                            envelope.capture_wall_time_s <= after_capture_wall_s:
                        continue
                    if after_seq is not None and \
                            envelope.observation_seq <= after_seq:
                        continue
                    if after_server_id is not None and \
                            envelope.server_id != after_server_id:
                        continue
                    if after_session_epoch is not None and \
                            envelope.session_epoch != after_session_epoch:
                        continue
                    del self._pending[index]
                    return payload
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._closed:
                    return None
                self._condition.wait(timeout=remaining)

    def take_clocks(self) -> tuple[int, float]:
        return int(self._clock_ns()), float(self._clock_wall())


class PolicyActionExecutor:
    """Convert one strict PolicyAction to an execution adapter.

    The default is the accepted `VlnExecutionAdapter` (MuJoCo/_pd_drive).
    The opt-in Isaac runner passes `IsaacSingleAxisExecutor`, which has the
    same single-method surface.
    """

    def __init__(self, execution_adapter: Any,
                 surface: MotionSurface) -> None:
        self._adapter = execution_adapter
        self._surface = surface

    def execute(self, action: PolicyAction, *, run_id: str, turn_id: int,
                action_index: int,
                cancel: threading.Event | None = None,
                deadline_monotonic: float | None = None) -> VlnActionResult:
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
            deadline_monotonic=deadline_monotonic,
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
            "heading_drift_deg": r.heading_drift_deg,
            "forward_progress_m": r.forward_progress_m,
            "lateral_offset_m": r.lateral_offset_m,
            "duration_s": r.duration_s,
            "diagnostics": r.diagnostics,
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
    request_stats: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "run_id": self.run_id,
            "turns": self.turns,
            "policy_results": self.policy_results,
            "action_results": [a.as_dict() for a in self.action_results],
            "last_capture_id": self.last_capture_id,
            "request_stats": dict(self.request_stats),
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
        clock_wall: Callable[[], float] = time.time,
        identity_provider: Callable[[], dict[str, Any]] | None = None,
        require_live_run: bool = False,
        run_id: str | None = None,
        lease_keepalive: Callable[[], None] | None = None,
        failure_streak_limit: int = 3,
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
        self._wall = clock_wall
        self._identity_provider = identity_provider
        self.require_live_run = bool(require_live_run)
        self.run_id = run_id
        self._lease_keepalive = lease_keepalive
        self.failure_streak_limit = max(1, int(failure_streak_limit))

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
            cancel: threading.Event | None = None,
            admitted_handle: Any | None = None) -> LoopResult:
        result = self._run_impl(instruction, cancel,
                                admitted_handle=admitted_handle)
        try:
            result.request_stats = self.policy.request_stats()
        except Exception:
            result.request_stats = {}
        return result

    def _run_impl(self, instruction: str,
                  cancel: threading.Event | None = None,
                  *, admitted_handle: Any | None = None) -> LoopResult:
        cancel = cancel or threading.Event()
        handle = None
        run_id_for_run = self.run_id
        if admitted_handle is not None:
            if self.runtime is None:
                return LoopResult(STATUS_EXECUTION_ERROR,
                                  "admitted_handle_without_runtime")
            handle = admitted_handle
            run_id_for_run = handle.run_id
            # The admitting caller has already marked this handle RUNNING;
            # the loop must not perform a second RUNNING transition.
            cancel = handle.cancel
        elif self.runtime is not None:
            handle = self.runtime.begin(
                instruction, self.max_turns, run_id=self.run_id)
            if handle is None:
                return LoopResult(STATUS_BUSY, "run_already_active")
            self.runtime.mark_running(handle)
            cancel = handle.cancel  # the run's own event, never a shared flag
            run_id_for_run = handle.run_id

        begun = self.policy.begin_run(instruction, run_id=run_id_for_run)
        if begun.get("status") != "RUNNING":
            reason = str(begun.get("reason") or "policy_begin_failed")
            self._finish_runtime(handle, STATUS_POLICY_ERROR, reason)
            return LoopResult(STATUS_POLICY_ERROR, reason)

        deadline = self._clock() + self.task_timeout_s
        policy_results: list[dict[str, Any]] = []
        actions: list[ActionRecord] = []
        after_capture: str | None = None
        after_capture_wall: float | None = None
        after_seq: int | None = None
        after_server: str | None = None
        after_epoch: int | None = None
        turns = 0
        failure_streak = 0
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
                if self._lease_keepalive is not None:
                    self._lease_keepalive()
                remaining = deadline - self._clock()
                if remaining <= 0.0:
                    self.policy.cancel()
                    self._finish_runtime(handle, STATUS_LOOP_TIMEOUT,
                                         EXECUTION_ERROR, "task timeout")
                    return LoopResult(STATUS_LOOP_TIMEOUT, "task_timeout",
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
                observation = self.inbox.wait_for_new(
                    after_capture, min(self.observation_timeout_s, remaining),
                    after_capture_wall_s=after_capture_wall,
                    after_seq=after_seq,
                    after_server_id=after_server,
                    after_session_epoch=after_epoch)
                if observation is None:
                    self.policy.cancel()
                    if self._clock() >= deadline:
                        self._finish_runtime(handle, STATUS_LOOP_TIMEOUT,
                                             EXECUTION_ERROR, "task timeout")
                        return LoopResult(STATUS_LOOP_TIMEOUT,
                                          "task_timeout",
                                          begun.get("run_id"), turns,
                                          policy_results, actions,
                                          after_capture)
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
                identity = (self._identity_provider()
                            if self._identity_provider is not None else {})
                expected_server = identity.get("server_id",
                                               observation.envelope.server_id)
                expected_epoch = identity.get("session_epoch",
                                              observation.envelope.session_epoch)
                expected_generation = identity.get("generation")
                result: PolicyResult = self.policy.step_from_binder(
                    self.inbox.binder, observation.envelope.envelope_id,
                    now_monotonic_ns=now_ns, now_wall_s=now_wall,
                    current_server_id=expected_server,
                    current_session_epoch=expected_epoch,
                    require_live_run=self.require_live_run,
                    current_run_generation=expected_generation)
                policy_results.append(result.to_dict())
                if self._clock() >= deadline:
                    self.policy.cancel()
                    self._finish_runtime(handle, STATUS_LOOP_TIMEOUT,
                                         EXECUTION_ERROR, "task timeout")
                    return LoopResult(STATUS_LOOP_TIMEOUT, "task_timeout",
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
                if result.status == "CANCELLED":
                    self._finish_runtime(handle, STATUS_CANCELLED,
                                         USER_CANCELLED)
                    return LoopResult(STATUS_CANCELLED, USER_CANCELLED,
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
                terminal_result = result.status == "STOP"
                if result.status not in ("OK", "STOP"):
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
                current_seq = (observation.envelope.observation_seq)
                after_capture = current_capture or after_capture
                after_server = observation.envelope.server_id
                after_epoch = observation.envelope.session_epoch
                if terminal_result and not result.actions:
                    self._finish_runtime(handle, STATUS_COMPLETED, POLICY_STOP)
                    return LoopResult(STATUS_COMPLETED, POLICY_STOP,
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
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
                    if self._clock() >= deadline:
                        self.policy.cancel()
                        self._finish_runtime(handle, STATUS_LOOP_TIMEOUT,
                                             EXECUTION_ERROR, "task timeout")
                        return LoopResult(
                            STATUS_LOOP_TIMEOUT, "task_timeout",
                            begun.get("run_id"), turns, policy_results,
                            actions, after_capture)
                    action_result = self.executor.execute(
                        action, run_id=begun.get("run_id") or "",
                        turn_id=result.turn_id, action_index=index,
                        cancel=cancel, deadline_monotonic=deadline)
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
                    if action_result.status == ExecutionStatus.COMPLETED:
                        failure_streak = 0
                    if action_result.status in (ExecutionStatus.BLOCKED,
                                                ExecutionStatus.TIMEOUT):
                        # The next observation is the policy's own recovery;
                        # never retry the same action blindly.  The streak is
                        # bounded: repeated failures must terminate the run.
                        failure_streak += 1
                        if terminal_result:
                            self.policy.cancel()
                            self._finish_runtime(
                                handle, STATUS_EXECUTION_ERROR,
                                "pre_stop_action_failed",
                                action_result.failure_reason)
                            return LoopResult(
                                STATUS_EXECUTION_ERROR,
                                "pre_stop_action_failed",
                                begun.get("run_id"), turns, policy_results,
                                actions, after_capture)
                        if failure_streak >= self.failure_streak_limit:
                            self.policy.cancel()
                            reason = "action_failure_budget_exhausted"
                            self._finish_runtime(
                                handle, STATUS_EXECUTION_ERROR, reason,
                                action_result.failure_reason)
                            return LoopResult(
                                STATUS_EXECUTION_ERROR, reason,
                                begun.get("run_id"), turns, policy_results,
                                actions, after_capture)
                        break
                if self._clock() >= deadline:
                    self.policy.cancel()
                    self._finish_runtime(handle, STATUS_LOOP_TIMEOUT,
                                         EXECUTION_ERROR, "task timeout")
                    return LoopResult(STATUS_LOOP_TIMEOUT, "task_timeout",
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
                after_capture_wall = self._wall()
                after_seq = current_seq
                if terminal_result:
                    self._finish_runtime(handle, STATUS_COMPLETED, POLICY_STOP)
                    return LoopResult(STATUS_COMPLETED, POLICY_STOP,
                                      begun.get("run_id"), turns,
                                      policy_results, actions, after_capture)
                # Loop continues and waits for a capture collected strictly
                # after the action completion watermark.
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
