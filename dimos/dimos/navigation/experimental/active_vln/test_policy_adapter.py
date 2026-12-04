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

"""M3-02C offline tests for the ActiveVLN policy adapter.

No network, model or robot is used.  Synthetic observations are
binder-accepted ModelObservations; the SDK boundary tests use the real OpenAI
client over ``httpx.MockTransport``.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from types import SimpleNamespace
from typing import Any

import httpx
import openai
import pytest

from dimos.navigation.experimental.active_vln import policy_adapter as pa
from dimos.simulation.isaac_go2.observation import (
    ModelObservation,
    ObservationBinder,
    build_envelope,
)


def _raw(width: int = 4, height: int = 3,
         color: tuple[int, int, int] = (10, 20, 30)) -> bytes:
    return bytes(color) * (width * height)


def _calibration(width: int = 4, height: int = 3) -> dict[str, Any]:
    return {
        "width": width, "height": height,
        "distortion_model": "plumb_bob", "D": [0.0] * 5,
        "K": [1.0, 0.0, width / 2.0, 0.0, 1.0, height / 2.0, 0.0, 0.0, 1.0],
        "R": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
        "P": [1.0, 0.0, width / 2.0, 0.0, 0.0, 1.0, height / 2.0, 0.0,
              0.0, 0.0, 1.0, 0.0],
    }


def _payload(t: float, *, seq: int = 0,
             color: tuple[int, int, int] = (10, 20, 30),
             width: int = 4, height: int = 3) -> ModelObservation:
    raw = _raw(width, height, color)
    sim = seq * 0.5
    wall = t + sim
    event = {
        "seq": seq, "session_epoch": 1, "sim_time_s": sim,
        "wall_time_s": wall, "receipt_wall_s": wall,
        "receipt_monotonic_ns": time.monotonic_ns(),
        "pose": {
            "frame_id": "odom", "child_frame_id": "base_link",
            "position": [0.0, 0.0, 0.3],
            "orientation": [0.0, 0.0, 0.0, 1.0], "sim_time_s": sim,
        },
        "tf": [{
            "frame_id": "odom", "child_frame_id": "base_link",
            "translation": [0.0, 0.0, 0.3],
            "rotation": [0.0, 0.0, 0.0, 1.0], "ts": sim,
        }, {
            "frame_id": "base_link", "child_frame_id": "front_camera_optical",
            "translation": [0.3, 0.0, 0.1],
            "rotation": [-0.5, 0.5, -0.5, 0.5], "ts": sim,
        }],
        "rgb": {"encoding": "raw_rgb8", "width": width, "height": height,
                "channels": 3, "raw": raw},
        "calibration": _calibration(width, height),
        "fresh": True, "stale_s": 0.0, "observed_rest": False,
        "backend_kind": "isaac", "backend_simulated": True,
    }
    envelope = build_envelope(
        event, server_id="s1", require_calibration=True,
        require_camera_tf=True)
    return ModelObservation(
        envelope=envelope, image_bytes=raw, image_width=width,
        image_height=height, image_format="RGB",
        frame_id="front_camera_optical",
        image_ts=envelope.capture_wall_time_s)


def _binder(payload: ModelObservation) -> ObservationBinder:
    binder = ObservationBinder(clock_domain="live")
    binder.submit(payload)
    return binder


def _step(adapter: pa.ActiveVlnPolicyAdapter, binder: ObservationBinder,
          payload: ModelObservation, **kwargs: Any) -> pa.PolicyResult:
    return adapter.step_from_binder(
        binder, payload.envelope.envelope_id,
        now_monotonic_ns=payload.envelope.receipt_monotonic_ns + 1_000_000,
        now_wall_s=payload.envelope.capture_wall_time_s + 0.01,
        current_server_id="s1",
        current_session_epoch=1,
        **kwargs)


class _FakeResponse:
    def __init__(self, answer: str, *, model: str = "activevln",
                 finish_reason: str = "stop", response_id: str = "resp-1",
                 tool_calls: list[Any] | None = None,
                 usage: bool = True) -> None:
        self.id = response_id
        self.model = model
        self.choices = [SimpleNamespace(
            message=SimpleNamespace(content=answer,
                                    tool_calls=tool_calls),
            finish_reason=finish_reason)]
        self.usage = (SimpleNamespace(
            prompt_tokens=10, completion_tokens=5, total_tokens=15)
            if usage else None)


class _FakeCompletions:
    def __init__(self, answers: list[Any],
                 gate: threading.Event | None = None) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []
        self.gate = gate
        self.entered = threading.Event()

    def create(self, **kwargs: Any) -> _FakeResponse:
        self.calls.append(kwargs)
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(timeout=5)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, _FakeResponse):
            return answer
        return _FakeResponse(answer)


class _FakeModels:
    def __init__(self, ids: tuple[str, ...],
                 error: Exception | None = None) -> None:
        self._ids = ids
        self._error = error

    def list(self) -> Any:
        if self._error is not None:
            raise self._error
        return SimpleNamespace(data=[SimpleNamespace(id=i) for i in self._ids])


class _FakeClient:
    def __init__(self, answers: list[Any], *,
                 ids: tuple[str, ...] = ("activevln",),
                 gate: threading.Event | None = None,
                 models_error: Exception | None = None) -> None:
        self.completions = _FakeCompletions(answers, gate)
        self.chat = SimpleNamespace(completions=self.completions)
        self.models = _FakeModels(ids, models_error)
        self.options: list[dict[str, Any]] = []

    def with_options(self, **kwargs: Any) -> _FakeClient:
        self.options.append(dict(kwargs))
        return self


def _adapter(fake: _FakeClient,
             **kwargs: Any) -> pa.ActiveVlnPolicyAdapter:
    return pa.ActiveVlnPolicyAdapter(
        client_factory=lambda: fake, request_timeout_s=5.0, **kwargs)


@pytest.mark.parametrize("text,expected_ids,terminal", [
    ("move forward 25cm", [1], False),
    ("move forward 75cm", [1], False),
    ("turn left 15 degrees", [2], False),
    ("turn right 45 deg", [3], False),
    ("move forward 25cm, turn left 30 degrees, stop", [1, 2], True),
    ("move forward 25cm, move forward 50cm, stop", [1, 1], True),
    ("move forward 25cm, move forward 50cm, move forward 75cm",
     [1, 1, 1], False),
    ("stop", [], True),
    ("stop.", [], True),
])
def test_parse_strict_valid(text: str, expected_ids: list[int],
                            terminal: bool) -> None:
    actions, is_terminal, error = pa.parse_actions_strict(text)
    assert error is None
    assert [a.action_id for a in actions] == expected_ids
    assert is_terminal is terminal


@pytest.mark.parametrize("text,reason", [
    ("", "empty_response"),
    ("   ", "empty_response"),
    ("fly up", "unknown_action"),
    ("move forward -25cm", "unknown_action"),
    ("move forward 25", "unknown_action"),
    ("move forward 100cm", "forward_magnitude_outside_space"),
    ("move forward 24cm", "forward_magnitude_outside_space"),
    ("turn left 10 degrees", "turn_magnitude_outside_space"),
    ("turn left 60 degrees", "turn_magnitude_outside_space"),
    ("stop, move forward 25cm", "action_after_stop"),
    ("stop, stop", "action_after_stop"),
    ("move forward 25cm, ", "empty_action_segment"),
    ("move forward 25cm, move forward 25cm, move forward 25cm, "
     "move forward 25cm", "too_many_actions"),
    ("move forward 25cm, move forward 50cm, move forward 75cm, stop",
     "too_many_actions"),
    ("move forward 25cm, move forward 50cm, stop, move forward 75cm",
     "action_after_stop"),
    ("move forward 25cm, turn left 15 degrees, turn right 15 degrees, "
     "move forward 25cm, stop", "too_many_actions"),
])
def test_parse_strict_invalid(text: str, reason: str) -> None:
    actions, terminal, error = pa.parse_actions_strict(text)
    assert actions == []
    assert terminal is False
    assert error == reason


def test_adapter_valid_turns_and_history() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    p1 = _payload(t, seq=1, color=(1, 2, 3))
    binder = ObservationBinder(clock_domain="live")
    binder.submit(p0)
    binder.submit(p1)
    fake = _FakeClient(["move forward 25cm", "stop"])
    adapter = _adapter(fake)
    begun = adapter.begin_run("walk forward and stop")
    assert begun["status"] == "RUNNING"
    first = _step(adapter, binder, p0)
    assert first.status == pa.STATUS_OK
    assert first.turn_id == 1
    assert first.actions[0].action_type == "forward"
    assert first.actions[0].magnitude == 25.0
    assert first.terminal is False
    messages0 = fake.completions.calls[0]["messages"]
    assert messages0[0]["role"] == "system"
    assert messages0[1]["role"] == "user"
    assert "walk forward and stop" in json.dumps(messages0[1])
    second = _step(adapter, binder, p1)
    assert second.status == pa.STATUS_STOP
    assert second.turn_id == 2
    assert second.terminal is True
    assert second.terminal_intent == pa.TERMINAL_STOP
    messages1 = fake.completions.calls[1]["messages"]
    assert [m["role"] for m in messages1] == [
        "system", "user", "assistant", "user"]
    assert len(adapter._conversation) == 5  # system + 2 x (user, assistant)
    # STOP ended the run; a new run starts with an isolated conversation.
    begun2 = adapter.begin_run("a different instruction")
    assert begun2["status"] == "RUNNING"
    assert begun2["run_id"] != begun["run_id"]
    assert len(adapter._conversation) == 1


def test_adapter_invalid_response_not_appended() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    p1 = _payload(t, seq=1, color=(1, 2, 3))
    binder = ObservationBinder(clock_domain="live")
    binder.submit(p0)
    binder.submit(p1)
    fake = _FakeClient(["move forward 25cm", "fly up"])
    adapter = _adapter(fake)
    adapter.begin_run("walk forward")
    first = _step(adapter, binder, p0)
    assert first.status == pa.STATUS_OK
    assert len(adapter._conversation) == 3
    second = _step(adapter, binder, p1)
    assert second.status == pa.STATUS_INVALID_RESPONSE
    assert second.reason == "unknown_action"
    assert second.actions == []
    assert len(adapter._conversation) == 3  # invalid turn not appended
    # The failed run ended; a new run is isolated.
    assert adapter.begin_run("next")["status"] == "RUNNING"
    assert len(adapter._conversation) == 1


def test_adapter_invalid_observation_does_not_call_model() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    fake = _FakeClient(["move forward 25cm"])
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    first = _step(adapter, binder, p0)
    assert first.status == pa.STATUS_OK
    calls = len(fake.completions.calls)
    duplicate = _step(adapter, binder, p0)
    assert duplicate.status == pa.STATUS_INVALID_OBSERVATION
    assert duplicate.reason == "duplicate_consumption"
    assert duplicate.attempted_observation_id == \
        p0.envelope.envelope_id
    assert len(fake.completions.calls) == calls


def test_adapter_cancel_discards_late_response() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    gate = threading.Event()
    fake = _FakeClient(["move forward 25cm"], gate=gate)
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    results: list[pa.PolicyResult] = []
    worker = threading.Thread(target=lambda: results.append(
        _step(adapter, binder, p0)))
    worker.start()
    assert fake.completions.entered.wait(timeout=2.0)
    adapter.cancel()
    gate.set()
    worker.join(timeout=5.0)
    assert not worker.is_alive()
    assert len(results) == 1
    result = results[0]
    assert result.status == pa.STATUS_CANCELLED
    assert result.reason == "late_response_discarded"
    assert result.actions == []
    assert len(adapter._conversation) == 1


def test_new_run_refused_while_in_flight_late_success_discarded() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    gate = threading.Event()
    fake = _FakeClient(["move forward 25cm"], gate=gate)
    adapter = _adapter(fake)
    run_a = adapter.begin_run("run A")
    assert run_a["status"] == "RUNNING"
    results: list[pa.PolicyResult] = []
    worker = threading.Thread(target=lambda: results.append(
        _step(adapter, binder, p0)))
    worker.start()
    assert fake.completions.entered.wait(timeout=2.0)
    cancelled = adapter.cancel()
    assert cancelled["request_in_flight"] is True
    refused = adapter.begin_run("run B")
    assert refused["status"] == pa.STATUS_RUN_STATE_ERROR
    assert refused["reason"] == "request_in_flight"
    gate.set()
    worker.join(timeout=5.0)
    assert not worker.is_alive()
    late = results[0]
    assert late.run_id == run_a["run_id"]
    assert late.status == pa.STATUS_CANCELLED
    assert late.reason == "late_response_discarded"
    assert late.actions == []
    assert late.turn_id == 1
    assert len(adapter._conversation) == 1
    # Only after the old request retires may a new run start.
    run_b = adapter.begin_run("run B")
    assert run_b["status"] == "RUNNING"
    assert run_b["run_id"] != run_a["run_id"]
    assert len(adapter._conversation) == 1


def test_new_run_refused_while_in_flight_late_exception_discarded() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    gate = threading.Event()
    fake = _FakeClient([RuntimeError("worker exploded")], gate=gate)
    adapter = _adapter(fake)
    run_a = adapter.begin_run("run A")
    results: list[pa.PolicyResult] = []
    worker = threading.Thread(target=lambda: results.append(
        _step(adapter, binder, p0)))
    worker.start()
    assert fake.completions.entered.wait(timeout=2.0)
    adapter.cancel()
    refused = adapter.begin_run("run B")
    assert refused["status"] == pa.STATUS_RUN_STATE_ERROR
    assert refused["reason"] == "request_in_flight"
    gate.set()
    worker.join(timeout=5.0)
    assert not worker.is_alive()
    late = results[0]
    assert late.run_id == run_a["run_id"]
    assert late.status == pa.STATUS_CANCELLED
    assert late.reason == "cancelled_during_request"
    assert "worker exploded" in (late.error_detail or "")
    assert late.actions == []
    assert len(adapter._conversation) == 1
    assert adapter.begin_run("run B")["status"] == "RUNNING"


def test_concurrent_step_on_one_run_is_refused() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    p1 = _payload(t, seq=1, color=(1, 2, 3))
    binder = ObservationBinder(clock_domain="live")
    binder.submit(p0)
    binder.submit(p1)
    gate = threading.Event()
    fake = _FakeClient(["move forward 25cm"], gate=gate)
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    results: list[pa.PolicyResult] = []
    worker = threading.Thread(target=lambda: results.append(
        _step(adapter, binder, p0)))
    worker.start()
    assert fake.completions.entered.wait(timeout=2.0)
    second = _step(adapter, binder, p1)
    assert second.status == pa.STATUS_RUN_STATE_ERROR
    assert second.reason == "concurrent_step"
    assert second.actions == []
    assert len(fake.completions.calls) == 1
    gate.set()
    worker.join(timeout=5.0)
    assert not worker.is_alive()
    assert results[0].status == pa.STATUS_OK
    assert results[0].turn_id == 1
    assert len(adapter._conversation) == 3


def test_turn_id_must_be_the_next_ordered_turn() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    fake = _FakeClient(["move forward 25cm"])
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    refused = _step(adapter, binder, p0, turn_id=3)
    assert refused.status == pa.STATUS_RUN_STATE_ERROR
    assert refused.reason == "invalid_turn_id"
    assert refused.actions == []
    assert fake.completions.calls == []
    accepted = _step(adapter, binder, p0, turn_id=1)
    assert accepted.status == pa.STATUS_OK
    assert accepted.turn_id == 1


def test_binder_exception_releases_in_flight_request() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    fake = _FakeClient(["stop"])
    adapter = _adapter(fake)
    run_a = adapter.begin_run("run A")

    def _raise(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("binder failure")

    binder.take = _raise  # type: ignore[method-assign]
    failed = _step(adapter, binder, p0)
    assert failed.status == pa.STATUS_INVALID_OBSERVATION
    assert failed.reason == "binder_error"
    assert failed.attempted_observation_id == p0.envelope.envelope_id
    assert len(fake.completions.calls) == 0
    run_b = adapter.begin_run("run B")
    assert run_b["status"] == "RUNNING"
    assert run_b["run_id"] != run_a["run_id"]


def test_cancel_after_commit_does_not_rewrite_history() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    fake = _FakeClient(["move forward 25cm"])
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    result = _step(adapter, binder, p0)
    assert result.status == pa.STATUS_OK
    assert result.turn_id == 1
    assert len(adapter._conversation) == 3
    adapter.cancel()
    assert len(adapter._conversation) == 3
    assert adapter.begin_run("next")["status"] == "RUNNING"
    assert len(adapter._conversation) == 1


def test_adapter_timeout_and_endpoint_error() -> None:
    t = time.time()
    for answer, status in (
        (TimeoutError("slow"), pa.STATUS_TIMEOUT),
        (RuntimeError("connection refused"), pa.STATUS_ENDPOINT_ERROR),
    ):
        p0 = _payload(t, seq=0)
        binder = _binder(p0)
        fake = _FakeClient([answer])
        adapter = _adapter(fake)
        adapter.begin_run("walk")
        result = _step(adapter, binder, p0)
        assert result.status == status
        assert result.actions == []
        assert len(adapter._conversation) == 1


def test_adapter_classifies_actual_sdk_timeout() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    request = httpx.Request(
        "POST", "http://localhost:8003/v1/chat/completions")
    fake = _FakeClient([openai.APITimeoutError(request=request)])
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    result = _step(adapter, binder, p0)
    assert result.status == pa.STATUS_TIMEOUT
    assert result.reason == "inference_timeout"
    assert result.actions == []


def test_adapter_model_listing_timeout_classified() -> None:
    request = httpx.Request("GET", "http://localhost:8003/v1/models")
    fake = _FakeClient(
        ["stop"], models_error=openai.APITimeoutError(request=request))
    adapter = _adapter(fake)
    begun = adapter.begin_run("walk")
    assert begun["status"] == pa.STATUS_TIMEOUT
    assert begun["reason"] == "model_listing_timeout"
    assert fake.completions.calls == []


def test_adapter_uses_explicit_timeouts_and_no_retries() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    fake = _FakeClient(["stop"])
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    _step(adapter, binder, p0)
    assert fake.options == [
        {"timeout": 15.0, "max_retries": 0},
        {"timeout": 5.0, "max_retries": 0},
    ]
    assert fake.completions.calls[0]["timeout"] == 5.0
    assert fake.completions.calls[0]["model"] == "activevln"


def test_adapter_rejects_response_model_mismatch() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    fake = _FakeClient([_FakeResponse("stop", model="another-model")])
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    result = _step(adapter, binder, p0)
    assert result.status == pa.STATUS_MODEL_IDENTITY_ERROR
    assert result.reason == "response_model_mismatch"
    assert result.actions == []
    assert len(adapter._conversation) == 1


@pytest.mark.parametrize("response,reason", [
    (_FakeResponse("stop", finish_reason="length"), "finish_reason:length"),
    (_FakeResponse("stop", tool_calls=[SimpleNamespace(id="call-1")]),
     "tool_calls_not_action"),
])
def test_adapter_rejects_non_stop_finish_and_tool_calls(
        response: _FakeResponse, reason: str) -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    fake = _FakeClient([response])
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    result = _step(adapter, binder, p0)
    assert result.status == pa.STATUS_INVALID_RESPONSE
    assert result.reason == reason
    assert result.actions == []
    assert result.response_id == "resp-1"
    assert len(adapter._conversation) == 1


def test_adapter_records_response_identity_and_usage() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    fake = _FakeClient([_FakeResponse("stop", response_id="chatcmpl-42")])
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    result = _step(adapter, binder, p0)
    assert result.status == pa.STATUS_STOP
    assert result.response_id == "chatcmpl-42"
    assert result.finish_reason == "stop"
    assert result.raw_response == "stop"
    assert result.usage == {
        "prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    assert result.inference_latency_ms is not None
    assert result.inference_latency_ms >= 0.0
    assert result.request["max_retries"] == 0


def test_adapter_wrong_served_model_rejected() -> None:
    fake = _FakeClient(["stop"], ids=("some-other-model",))
    adapter = _adapter(fake)
    begun = adapter.begin_run("walk")
    assert begun["status"] == pa.STATUS_MODEL_IDENTITY_ERROR
    assert fake.completions.calls == []


def test_adapter_requires_verified_identity_for_runner() -> None:
    fake = _FakeClient(["stop"])
    adapter = pa.ActiveVlnPolicyAdapter(
        client_factory=lambda: fake, require_verified_identity=True)
    begun = adapter.begin_run("walk")
    assert begun["status"] == pa.STATUS_MODEL_IDENTITY_ERROR
    assert begun["reason"] == "verified_identity_required"
    verified = pa.PolicyModelIdentity(
        repo="Arvil/Qwen2.5-VL-3B_rl_r2r_4000",
        revision="1609873",
        served_model="activevln",
        endpoint="http://localhost:8003/v1",
        checkpoint_manifest_sha256="5d0a42ca")
    adapter2 = pa.ActiveVlnPolicyAdapter(
        client_factory=lambda: fake, identity=verified,
        require_verified_identity=True)
    assert adapter2.begin_run("walk")["status"] == "RUNNING"


def test_adapter_image_hashes_and_request_config() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    fake = _FakeClient(["stop"])
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    result = _step(adapter, binder, p0)
    assert result.status == pa.STATUS_STOP
    assert result.image is not None
    assert result.image["original_sha256"] == p0.envelope.image_sha256
    assert result.image["jpeg_sha256"] != result.image["original_sha256"]
    assert result.image["jpeg_bytes"] > 0
    assert result.image["max_pixels"] == 80000
    assert result.image["processed_width"] <= 80000
    assert result.request["temperature"] == 0.2
    assert result.request["top_p"] == 0.8
    assert result.request["max_completion_tokens"] == 512
    assert result.model["served_model"] == "activevln"
    assert result.observation["envelope_id"] == p0.envelope.envelope_id
    assert result.observation["image_sha256"] == p0.envelope.image_sha256


def test_policy_result_is_json_serializable() -> None:
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    fake = _FakeClient(["move forward 25cm, stop"])
    adapter = _adapter(fake)
    adapter.begin_run("walk")
    result = _step(adapter, binder, p0)
    encoded = json.dumps(result.to_dict())
    decoded = json.loads(encoded)
    assert decoded["status"] == pa.STATUS_STOP
    assert decoded["actions"][0]["action_type"] == "forward"
    assert decoded["terminal"] is True
    assert decoded["response_id"] == "resp-1"
    assert decoded["finish_reason"] == "stop"
    assert decoded["observation"]["image_sha256"] == \
        hashlib.sha256(_raw()).hexdigest()


# -- real OpenAI SDK boundary over an offline MockTransport -------------------


def _sdk_handler(chat_calls: list[dict[str, Any]], *, timeout: bool):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={
                "object": "list",
                "data": [{"id": "activevln", "object": "model",
                          "created": 0, "owned_by": "vllm"}],
            })
        chat_calls.append(json.loads(request.content))
        if timeout:
            raise httpx.ReadTimeout("read timed out", request=request)
        return httpx.Response(200, json={
            "id": "chatcmpl-offline",
            "object": "chat.completion",
            "created": 0,
            "model": "activevln",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "stop"},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1,
                      "total_tokens": 4},
        })
    return handler


def _sdk_client(handler: Any) -> openai.OpenAI:
    return openai.OpenAI(
        api_key="offline-test", base_url="http://offline.test/v1",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_real_sdk_boundary_offline_success() -> None:
    chat_calls: list[dict[str, Any]] = []
    client = _sdk_client(_sdk_handler(chat_calls, timeout=False))
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    adapter = pa.ActiveVlnPolicyAdapter(
        client_factory=lambda: client, request_timeout_s=5.0)
    assert adapter.begin_run("walk")["status"] == "RUNNING"
    result = _step(adapter, binder, p0)
    assert result.status == pa.STATUS_STOP
    assert result.response_id == "chatcmpl-offline"
    assert result.finish_reason == "stop"
    assert result.usage == {
        "prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
    assert len(chat_calls) == 1
    assert chat_calls[0]["model"] == "activevln"


def test_real_sdk_boundary_offline_timeout_no_retry() -> None:
    chat_calls: list[dict[str, Any]] = []
    client = _sdk_client(_sdk_handler(chat_calls, timeout=True))
    t = time.time()
    p0 = _payload(t, seq=0)
    binder = _binder(p0)
    adapter = pa.ActiveVlnPolicyAdapter(
        client_factory=lambda: client, request_timeout_s=5.0)
    assert adapter.begin_run("walk")["status"] == "RUNNING"
    result = _step(adapter, binder, p0)
    assert result.status == pa.STATUS_TIMEOUT
    assert result.reason == "inference_timeout"
    assert len(chat_calls) == 1  # max_retries=0: the transport ran once
    assert result.actions == []
