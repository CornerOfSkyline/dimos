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

"""Offline tests for the M3-02D/E live ActiveVLN -> Isaac loop."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any

from dimos.navigation.experimental.active_vln.isaac_activevln_loop import (
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_EXECUTION_ERROR,
    STATUS_POLICY_ERROR,
    STATUS_SENSOR_UNAVAILABLE,
    CommandVelocitySurface,
    IsaacActiveVlnLoop,
    ObservationQueue,
    PolicyActionExecutor,
)
from dimos.navigation.experimental.active_vln.policy_adapter import (
    PolicyAction,
    PolicyResult,
)
from dimos.navigation.experimental.vln_execution_adapter import (
    ExecutionStatus,
    VlnActionResult,
)
from dimos.navigation.experimental.vln_task import VlnTaskRuntime
from dimos.simulation.isaac_go2.observation import (
    ModelObservation,
    ObservationBinder,
    build_envelope,
)


def _payload(t: float, seq: int) -> ModelObservation:
    raw = bytes((10 + seq, 20, 30)) * 12
    sim = seq * 0.5
    wall = t + sim
    event = {
        "seq": seq, "session_epoch": 1, "sim_time_s": sim,
        "wall_time_s": wall, "receipt_wall_s": wall,
        "receipt_monotonic_ns": time.monotonic_ns(),
        "pose": {"frame_id": "odom", "child_frame_id": "base_link",
                 "position": [0.0, 0.0, 0.3],
                 "orientation": [0.0, 0.0, 0.0, 1.0], "sim_time_s": sim},
        "tf": [
            {"frame_id": "odom", "child_frame_id": "base_link",
             "translation": [0.0, 0.0, 0.3],
             "rotation": [0.0, 0.0, 0.0, 1.0], "ts": sim},
            {"frame_id": "base_link", "child_frame_id": "front_camera_optical",
             "translation": [0.3, 0.0, 0.1],
             "rotation": [-0.5, 0.5, -0.5, 0.5], "ts": sim},
        ],
        "rgb": {"encoding": "raw_rgb8", "width": 4, "height": 3,
                "channels": 3, "raw": raw},
        "calibration": {
            "width": 4, "height": 3, "distortion_model": "plumb_bob",
            "D": [0.0] * 5,
            "K": [1.0, 0.0, 2.0, 0.0, 1.0, 1.5, 0.0, 0.0, 1.0],
            "R": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
            "P": [1.0, 0.0, 2.0, 0.0, 0.0, 1.0, 1.5, 0.0,
                  0.0, 0.0, 1.0, 0.0]},
        "fresh": True, "stale_s": 0.0, "observed_rest": False,
        "backend_kind": "isaac", "backend_simulated": True,
    }
    envelope = build_envelope(event, server_id="s1",
                              require_calibration=True,
                              require_camera_tf=True)
    return ModelObservation(
        envelope=envelope, image_bytes=raw, image_width=4, image_height=3,
        image_format="RGB", frame_id="front_camera_optical",
        image_ts=envelope.capture_wall_time_s)


class _FakePolicy:
    def __init__(self, responses: list[tuple[str, list[PolicyAction]]]):
        self.responses = list(responses)
        self.calls: list[str] = []
        self.cancelled = False

    def begin_run(self, instruction: str,
                  *, run_id: str | None = None) -> dict[str, Any]:
        if run_id is not None:
            self.run_id = run_id
        else:
            self.run_id = "run-1"
        return {"status": "RUNNING", "run_id": self.run_id,
                "instruction": instruction}

    def cancel(self) -> None:
        self.cancelled = True

    def step_from_binder(self, binder: ObservationBinder, envelope_id: str,
                         **kwargs: Any) -> PolicyResult:
        payload, rejection = binder.take(envelope_id, **kwargs)
        assert rejection is None and payload is not None
        self.calls.append(payload.envelope.capture_id)
        status, actions = self.responses.pop(0)
        terminal = status == "STOP"
        return PolicyResult(
            run_id="run-1", turn_id=len(self.calls), model={},
            observation={"capture_id": payload.envelope.capture_id},
            raw_response="test", actions=actions, terminal=terminal,
            terminal_intent="STOP" if terminal else "CONTINUE",
            status=status, reason=None, inference_latency_ms=1.0,
            request={}, image=None)


class _FakeExecutionAdapter:
    def __init__(self, status: ExecutionStatus = ExecutionStatus.COMPLETED):
        self.status = status
        self.requests: list[Any] = []

    def execute(self, request: Any = None, **kwargs: Any) -> VlnActionResult:
        self.requests.append(request)
        action_id = getattr(request, "action_id", None)
        return VlnActionResult(status=self.status,
                               commanded_action={"id": action_id})


class _Surface:
    def __init__(self) -> None:
        self.config = SimpleNamespace()
        self._latest_odom = None
        self._running = threading.Event()
        self._running.set()
        self.tele_cmd_vel = SimpleNamespace(publish=lambda twist: None)


def _binder_with(*payloads: ModelObservation) -> ObservationBinder:
    return ObservationBinder(clock_domain="live")


def _loop(policy: _FakePolicy, binder: ObservationBinder,
          payloads: list[ModelObservation],
          executor: Any = None, *, timeout: float = 0.2,
          max_turns: int = 4) -> tuple[IsaacActiveVlnLoop, ObservationQueue]:
    queue = ObservationQueue(binder)
    for payload in payloads:
        queue.submit(payload)
    executor = executor or _FakeExecutionAdapter()
    loop = IsaacActiveVlnLoop(
        policy, queue, executor, max_turns=max_turns,
        observation_timeout_s=timeout, task_timeout_s=5.0)
    return loop, queue


def test_action_conversion_uses_execution_adapter() -> None:
    adapter = _FakeExecutionAdapter()
    executor = PolicyActionExecutor(adapter, _Surface())
    forward = executor.execute(PolicyAction(1, "forward", 25.0, "cm"),
                               run_id="r", turn_id=1, action_index=0)
    turn = executor.execute(PolicyAction(2, "left", 45.0, "deg"),
                            run_id="r", turn_id=1, action_index=1)
    assert forward.status == ExecutionStatus.COMPLETED
    assert turn.status == ExecutionStatus.COMPLETED
    assert adapter.requests[0].action_unit == "cm"
    assert adapter.requests[0].action_id == 1
    assert adapter.requests[1].action_unit == "deg"
    assert adapter.requests[1].action_id == 2


def test_two_turns_require_a_new_capture() -> None:
    t = time.time()
    p0, p1 = _payload(t, 0), _payload(t, 1)
    binder = _binder_with(p0, p1)
    policy = _FakePolicy([
        ("OK", [PolicyAction(1, "forward", 25.0, "cm")]),
        ("STOP", []),
    ])
    loop, _ = _loop(policy, binder, [p0, p1])
    result = loop.run("walk forward and stop")
    assert result.status == STATUS_COMPLETED
    assert result.turns == 2
    assert policy.calls == [p0.envelope.capture_id, p1.envelope.capture_id]
    assert result.last_capture_id == p1.envelope.capture_id
    assert result.action_results[0].action["action_type"] == "forward"


def test_stop_does_not_execute_an_action() -> None:
    t = time.time()
    p0 = _payload(t, 0)
    binder = _binder_with(p0)
    policy = _FakePolicy([("STOP", [])])
    adapter = _FakeExecutionAdapter()
    loop, _ = _loop(policy, binder, [p0], adapter)
    result = loop.run("stop")
    assert result.status == STATUS_COMPLETED
    assert result.action_results == []
    assert adapter.requests == []


def test_repeated_capture_is_not_reused() -> None:
    t = time.time()
    p0 = _payload(t, 0)
    binder = _binder_with(p0)
    policy = _FakePolicy([("OK", [PolicyAction(1, "forward", 25.0, "cm")])])
    loop, _ = _loop(policy, binder, [p0], timeout=0.05)
    result = loop.run("walk")
    assert result.status == STATUS_SENSOR_UNAVAILABLE
    assert policy.calls == [p0.envelope.capture_id]
    assert len(loop.executor.requests) == 1


def test_cancel_before_first_observation() -> None:
    t = time.time()
    p0 = _payload(t, 0)
    binder = _binder_with(p0)
    policy = _FakePolicy([("STOP", [])])
    loop, _ = _loop(policy, binder, [p0])
    cancel = threading.Event()
    cancel.set()
    result = loop.run("walk", cancel=cancel)
    assert result.status == STATUS_CANCELLED
    assert policy.calls == []
    assert policy.cancelled is True


def test_policy_error_terminates_loop() -> None:
    t = time.time()
    p0 = _payload(t, 0)
    binder = _binder_with(p0)
    policy = _FakePolicy([("INVALID_RESPONSE", [])])
    loop, _ = _loop(policy, binder, [p0])
    result = loop.run("walk")
    assert result.status == STATUS_POLICY_ERROR
    assert policy.cancelled is True


def test_execution_error_terminates_loop() -> None:
    t = time.time()
    p0 = _payload(t, 0)
    binder = _binder_with(p0)
    policy = _FakePolicy([
        ("OK", [PolicyAction(1, "forward", 25.0, "cm")])])
    adapter = _FakeExecutionAdapter(ExecutionStatus.EXECUTION_ERROR)
    loop, _ = _loop(policy, binder, [p0], adapter)
    result = loop.run("walk")
    assert result.status == STATUS_EXECUTION_ERROR
    assert policy.cancelled is True


def test_blocked_action_waits_for_new_observation() -> None:
    t = time.time()
    p0, p1 = _payload(t, 0), _payload(t, 1)
    binder = _binder_with(p0, p1)
    policy = _FakePolicy([
        ("OK", [PolicyAction(1, "forward", 25.0, "cm")]),
        ("STOP", []),
    ])
    adapter = _FakeExecutionAdapter(ExecutionStatus.BLOCKED)
    loop, _ = _loop(policy, binder, [p0, p1], adapter)
    result = loop.run("walk")
    assert result.status == STATUS_COMPLETED
    assert result.action_results[0].result.status == ExecutionStatus.BLOCKED
    assert policy.calls == [p0.envelope.capture_id, p1.envelope.capture_id]


def test_queue_rejects_capture_before_action_watermark() -> None:
    t = time.time()
    p_stale, p_new = _payload(t - 5.0, 0), _payload(t, 1)
    binder = _binder_with(p_stale, p_new)
    queue = ObservationQueue(binder)
    queue.submit(p_stale)
    queue.submit(p_new)
    selected = queue.wait_for_new(
        p_stale.envelope.capture_id, 0.2,
        after_capture_wall_s=t - 1.0)
    assert selected is not None
    assert selected.envelope.capture_id == p_new.envelope.capture_id


def test_binder_rejects_wrong_server_session_or_run_identity() -> None:
    t = time.time()
    p0 = _payload(t, 0)
    binder = _binder_with(p0)
    queue = ObservationQueue(binder)
    queue.submit(p0)
    now_ns, now_wall = queue.take_clocks()
    _, rejection = binder.take(
        p0.envelope.envelope_id, now_monotonic_ns=now_ns,
        now_wall_s=now_wall, current_server_id="other-server",
        current_session_epoch=1)
    assert rejection is not None
    _, rejection = binder.take(
        p0.envelope.envelope_id, now_monotonic_ns=now_ns,
        now_wall_s=now_wall, current_server_id=p0.envelope.server_id,
        current_session_epoch=2)
    assert rejection is not None
    _, rejection = binder.take(
        p0.envelope.envelope_id, now_monotonic_ns=now_ns,
        now_wall_s=now_wall, current_server_id=p0.envelope.server_id,
        current_session_epoch=1, require_live_run=True,
        current_run_id="current", current_run_generation=7)
    assert rejection is not None


def test_runtime_handle_uses_the_loop_run_id() -> None:
    t = time.time()
    p0 = _payload(t, 0)
    binder = _binder_with(p0)
    queue = ObservationQueue(binder)
    queue.submit(p0)
    policy = _FakePolicy([("STOP", [])])
    runtime = VlnTaskRuntime("active_vln")
    loop = IsaacActiveVlnLoop(
        policy, queue, _FakeExecutionAdapter(), max_turns=1,
        observation_timeout_s=0.2, task_timeout_s=5.0,
        runtime=runtime, run_id="p2-fixed-run")
    result = loop.run("stop")
    assert result.status == STATUS_COMPLETED
    snapshot = runtime.snapshot("p2-fixed-run")
    assert snapshot is not None
    assert snapshot.run_id == "p2-fixed-run"
    assert snapshot.state == "COMPLETED"


def test_consecutive_blocked_actions_exhaust_the_failure_budget() -> None:
    class _FreshQueue:
        """Supply one newly captured observation per turn on demand."""

        def __init__(self) -> None:
            self.binder = ObservationBinder(clock_domain="live")
            self.index = 0

        def wait_for_new(self, *_args: Any, **_kwargs: Any) -> ModelObservation:
            self.index += 1
            payload = _payload(time.time() - 0.5, self.index)
            self.binder.submit(payload)
            return payload

        def take_clocks(self) -> tuple[int, float]:
            return time.monotonic_ns(), time.time()

    policy = _FakePolicy([
        ("OK", [PolicyAction(1, "forward", 25.0, "cm")]),
        ("OK", [PolicyAction(1, "forward", 25.0, "cm")]),
    ])
    adapter = _FakeExecutionAdapter(ExecutionStatus.BLOCKED)
    loop = IsaacActiveVlnLoop(
        policy, _FreshQueue(), adapter, max_turns=3,
        observation_timeout_s=0.2, task_timeout_s=5.0,
        failure_streak_limit=2)
    result = loop.run("walk")
    assert result.status == STATUS_EXECUTION_ERROR
    assert result.reason == "action_failure_budget_exhausted"
    assert len(result.action_results) == 2


def test_stop_with_preceding_action_executes_then_completes() -> None:
    t = time.time()
    p0 = _payload(t, 0)
    binder = _binder_with(p0)
    policy = _FakePolicy([
        ("STOP", [PolicyAction(1, "forward", 25.0, "cm")])])
    adapter = _FakeExecutionAdapter()
    loop, _ = _loop(policy, binder, [p0], adapter)
    result = loop.run("move forward and stop")
    assert result.status == STATUS_COMPLETED
    assert len(result.action_results) == 1
    assert len(adapter.requests) == 1


def test_stop_with_failed_preceding_action_is_not_completed() -> None:
    t = time.time()
    p0 = _payload(t, 0)
    binder = _binder_with(p0)
    policy = _FakePolicy([
        ("STOP", [PolicyAction(1, "forward", 25.0, "cm")])])
    adapter = _FakeExecutionAdapter(ExecutionStatus.TIMEOUT)
    loop, _ = _loop(policy, binder, [p0], adapter)
    result = loop.run("move forward and stop")
    assert result.status == STATUS_EXECUTION_ERROR
    assert len(adapter.requests) == 1


def test_command_velocity_surface_has_expected_interface() -> None:
    published: list[Any] = []
    surface = CommandVelocitySurface(
        published.append, lambda: "odom", SimpleNamespace())
    surface.tele_cmd_vel.publish("twist")
    assert published == ["twist"]
    assert surface._latest_odom == "odom"
