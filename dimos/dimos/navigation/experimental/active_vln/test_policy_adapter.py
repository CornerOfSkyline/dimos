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

No network, model or robot is used: the OpenAI client is faked and the
observation path is a synthetic, binder-accepted ModelObservation.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from dimos.navigation.experimental.active_vln import policy_adapter as pa
from dimos.simulation.isaac_go2 import observation as obs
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
    def __init__(self, answer: str) -> None:
        self.choices = [SimpleNamespace(
            message=SimpleNamespace(content=answer))]
        self.usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5,
                                     total_tokens=15)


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
        return _FakeResponse(answer)


class _FakeModels:
    def __init__(self, ids: tuple[str, ...]) -> None:
        self._ids = ids

    def list(self) -> Any:
        return SimpleNamespace(data=[SimpleNamespace(id=i) for i in self._ids])


class _FakeClient:
    def __init__(self, answers: list[Any], *,
                 ids: tuple[str, ...] = ("activevln",),
                 gate: threading.Event | None = None) -> None:
        self.completions = _FakeCompletions(answers, gate)
        self.chat = SimpleNamespace(completions=self.completions)
        self.models = _FakeModels(ids)


def _adapter(fake: _FakeClient) -> pa.ActiveVlnPolicyAdapter:
    return pa.ActiveVlnPolicyAdapter(
        client_factory=lambda: fake, request_timeout_s=5.0)


@pytest.mark.parametrize("text,expected_ids,terminal", [
    ("move forward 25cm", [1], False),
    ("move forward 75cm", [1], False),
    ("turn left 15 degrees", [2], False),
    ("turn right 45 deg", [3], False),
    ("move forward 25cm, turn left 30 degrees, stop", [1, 2], True),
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
    assert first.actions[0].action_type == "forward"
    assert first.actions[0].magnitude == 25.0
    assert first.terminal is False
    messages0 = fake.completions.calls[0]["messages"]
    assert messages0[0]["role"] == "system"
    assert messages0[1]["role"] == "user"
    assert "walk forward and stop" in json.dumps(messages0[1])
    second = _step(adapter, binder, p1)
    assert second.status == pa.STATUS_STOP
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


def test_adapter_wrong_served_model_rejected() -> None:
    fake = _FakeClient(["stop"], ids=("some-other-model",))
    adapter = _adapter(fake)
    begun = adapter.begin_run("walk")
    assert begun["status"] == pa.STATUS_MODEL_IDENTITY_ERROR
    assert fake.completions.calls == []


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
    assert decoded["observation"]["image_sha256"] == \
        hashlib.sha256(_raw()).hexdigest()

def test_adapter_real_static_fixture_offline() -> None:
    """The adapter path on the frozen static Isaac fixture, with a fake model.

    No inference is performed; this verifies that the real preserved RGB bytes
    and envelope identity can be bound and preprocessed through the adapter.
    """
    repo_root = Path(__file__).resolve().parents[5]
    static = (repo_root / "artifacts/vln_m3/m3_02b_observation_contract"
              / "run/static")
    record = json.loads(
        (static / "server/server_observations.jsonl").read_text().splitlines()[0])
    raw = (static / "client/frames/frame_000000.rgb").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == record["rgb_sha256"]
    event = obs.event_from_server_record(record, raw, capability="native")
    event["receipt_wall_s"] = record["wall_time_s"]
    event["receipt_monotonic_ns"] = time.monotonic_ns()
    envelope = obs.build_envelope(
        event, server_id="static-c03", require_calibration=True,
        require_camera_tf=True)
    payload = ModelObservation(
        envelope=envelope, image_bytes=raw,
        image_width=envelope.image_width,
        image_height=envelope.image_height, image_format="RGB",
        frame_id="front_camera_optical",
        image_ts=envelope.capture_wall_time_s)
    binder = ObservationBinder(allow_fixture=True, clock_domain="replay")
    binder.submit(payload)
    fake = _FakeClient(["stop"])
    adapter = _adapter(fake)
    begun = adapter.begin_run("Walk forward toward the far wall and stop.")
    assert begun["status"] == "RUNNING"
    result = adapter.step_from_binder(
        binder, envelope.envelope_id,
        now_monotonic_ns=envelope.receipt_monotonic_ns + 1_000_000,
        now_wall_s=envelope.capture_wall_time_s + 0.01,
        current_server_id="static-c03", current_session_epoch=1)
    assert result.status == pa.STATUS_STOP
    assert result.terminal is True
    assert result.image is not None
    assert result.image["original_sha256"] == record["rgb_sha256"]
    assert result.image["jpeg_sha256"] != record["rgb_sha256"]
    assert result.observation is not None
    assert result.observation["envelope_id"] == envelope.envelope_id
    assert result.observation["capture_wall_time_s"] == record["wall_time_s"]
    assert fake.completions.calls[0]["messages"][1]["role"] == "user"
