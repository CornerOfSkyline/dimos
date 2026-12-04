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

"""M3-02C: minimal ActiveVLN policy adapter over the M3-02B observation contract.

This module is a model-decision boundary only. It consumes an accepted
``ModelObservation`` through ``ObservationBinder``, builds the ActiveVLN
request with the existing prompt/image helpers, calls the frozen OpenAI-
compatible endpoint, and returns a strict structured ``PolicyResult``.

It never publishes a motion stream, never arms or stops the robot, and never
drives the VLN skill loop. The existing ActiveVLN/StreamVLN skills are not
modified.
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import io
import re
import threading
import time
from typing import Any
import uuid

import numpy as np

from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.navigation.experimental.active_vln.skill import (
    PROMPT_TEMPLATE,
    SYSTEM_PROMPT,
    _image_to_data_url,
)
from dimos.simulation.isaac_go2.observation import (
    ModelObservation,
    ObservationBinder,
)

ACTION_STOP = 0
ACTION_FORWARD = 1
ACTION_LEFT = 2
ACTION_RIGHT = 3

FORWARD_STEPS_CM = (25, 50, 75)
TURN_STEPS_DEG = (15, 30, 45)
MAX_SUBACTIONS = 3

STATUS_OK = "OK"
STATUS_STOP = "STOP"
STATUS_INVALID_RESPONSE = "INVALID_RESPONSE"
STATUS_INVALID_OBSERVATION = "INVALID_OBSERVATION"
STATUS_TIMEOUT = "TIMEOUT"
STATUS_ENDPOINT_ERROR = "ENDPOINT_ERROR"
STATUS_MODEL_IDENTITY_ERROR = "MODEL_IDENTITY_ERROR"
STATUS_CANCELLED = "CANCELLED"
STATUS_RUN_STATE_ERROR = "RUN_STATE_ERROR"

TERMINAL_STOP = "STOP"
TERMINAL_CONTINUE = "CONTINUE"

_FORWARD_RE = re.compile(
    r"^move forward (\d+)\s*(cm|centimeters?|centimetres?)$")
_TURN_RE = re.compile(
    r"^turn (left|right) (\d+)\s*(degrees?|deg|°)$")
_STOP_RE = re.compile(r"^stop$")


class PolicyIdentityError(RuntimeError):
    """The served model does not match the frozen identity."""


@dataclass(frozen=True)
class PolicyModelIdentity:
    repo: str = "Arvil/Qwen2.5-VL-3B_rl_r2r_4000"
    revision: str = "160987313e3e869705f42400d1b8f28177044518"
    served_model: str = "activevln"
    endpoint: str = "http://localhost:8003/v1"
    checkpoint_manifest_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo": self.repo,
            "revision": self.revision,
            "served_model": self.served_model,
            "endpoint": self.endpoint,
            "checkpoint_manifest_sha256": self.checkpoint_manifest_sha256,
        }


@dataclass(frozen=True)
class PolicyAction:
    action_id: int
    action_type: str
    magnitude: float
    unit: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "action_type": self.action_type,
            "magnitude": self.magnitude,
            "unit": self.unit,
        }


@dataclass
class PolicyResult:
    run_id: str | None
    turn_id: int
    model: dict[str, Any]
    observation: dict[str, Any] | None
    raw_response: str | None
    actions: list[PolicyAction]
    terminal: bool
    terminal_intent: str
    status: str
    reason: str | None
    inference_latency_ms: float | None
    request: dict[str, Any]
    image: dict[str, Any] | None
    usage: dict[str, Any] | None = None
    error_detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "turn_id": self.turn_id,
            "model": self.model,
            "observation": self.observation,
            "raw_response": self.raw_response,
            "actions": [action.to_dict() for action in self.actions],
            "terminal": self.terminal,
            "terminal_intent": self.terminal_intent,
            "status": self.status,
            "reason": self.reason,
            "inference_latency_ms": self.inference_latency_ms,
            "request": self.request,
            "image": self.image,
            "usage": self.usage,
            "error_detail": self.error_detail,
        }


def _normalize_part(part: str) -> str:
    return " ".join(part.strip().lower().rstrip(".").split())


def parse_actions_strict(text: str) -> tuple[
        list[PolicyAction], bool, str | None]:
    """Parse the frozen ActiveVLN grammar without guessing or clamping.

    Returns ``(actions, terminal, error)``.  ``error`` is a stable reason
    string when the response is not exactly a sequence of up to three frozen
    actions, optionally followed by ``stop``.  No partial action list is
    returned on error.
    """
    if not isinstance(text, str) or not text.strip():
        return [], False, "empty_response"
    parts = re.split(r"[,;]", text.lower())
    if any(not part.strip() for part in parts):
        return [], False, "empty_action_segment"
    actions: list[PolicyAction] = []
    terminal = False
    for index, raw_part in enumerate(parts):
        part = _normalize_part(raw_part)
        if _STOP_RE.match(part):
            if terminal:
                return [], False, "duplicate_stop"
            if index != len(parts) - 1:
                return [], False, "action_after_stop"
            terminal = True
            continue
        if terminal:
            return [], False, "action_after_stop"
        match = _FORWARD_RE.match(part)
        if match:
            magnitude = int(match.group(1))
            if magnitude not in FORWARD_STEPS_CM:
                return [], False, "forward_magnitude_outside_space"
            if len(actions) >= MAX_SUBACTIONS:
                return [], False, "too_many_actions"
            actions.append(PolicyAction(ACTION_FORWARD, "forward",
                                        float(magnitude), "cm"))
            continue
        match = _TURN_RE.match(part)
        if match:
            direction, magnitude_text = match.group(1), match.group(2)
            magnitude = int(magnitude_text)
            if magnitude not in TURN_STEPS_DEG:
                return [], False, "turn_magnitude_outside_space"
            if len(actions) >= MAX_SUBACTIONS:
                return [], False, "too_many_actions"
            action_id = ACTION_LEFT if direction == "left" else ACTION_RIGHT
            actions.append(PolicyAction(action_id, direction,
                                        float(magnitude), "deg"))
            continue
        return [], False, "unknown_action"
    if not actions and not terminal:
        return [], False, "no_action"
    if len(actions) > MAX_SUBACTIONS:
        return [], False, "too_many_actions"
    return actions, terminal, None


class ActiveVlnPolicyAdapter:
    """One-run-at-a-time strict ActiveVLN request adapter.

    The public model-call path is :meth:`step_from_binder`, which consumes an
    accepted ``ModelObservation`` through ``ObservationBinder`` before any
    request is built.  There is no latest-image fallback and no motion path.
    """

    def __init__(
        self,
        *,
        base_url: str = "http://localhost:8003/v1",
        model: str = "activevln",
        api_key: str = "EMPTY",
        identity: PolicyModelIdentity | None = None,
        max_pixels: int = 80000,
        temperature: float = 0.2,
        top_p: float = 0.8,
        max_completion_tokens: int = 512,
        request_timeout_s: float = 120.0,
        client_factory: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.base_url = base_url
        self.model = model
        self.api_key = api_key
        self.identity_obj = identity or PolicyModelIdentity(
            served_model=model, endpoint=base_url)
        self.max_pixels = int(max_pixels)
        self.temperature = float(temperature)
        self.top_p = float(top_p)
        self.max_completion_tokens = int(max_completion_tokens)
        self.request_timeout_s = float(request_timeout_s)
        self._client_factory = client_factory
        self._clock = clock
        self._client: Any | None = None
        self._conversation: list[dict[str, Any]] | None = None
        self._run_id: str | None = None
        self._turn = 0
        self._cancel = threading.Event()
        self._running = False

    # -- identity / lifecycle ------------------------------------------------

    def identity(self) -> dict[str, Any]:
        return self.identity_obj.to_dict()

    def _client_obj(self) -> Any:
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory()
            else:
                from openai import OpenAI

                self._client = OpenAI(api_key=self.api_key,
                                      base_url=self.base_url)
        return self._client

    def _verify_served_model(self) -> None:
        client = self._client_obj()
        models = client.models.list()
        ids = [getattr(item, "id", None) for item in models.data]
        if self.model not in ids:
            raise PolicyIdentityError(
                f"served model {self.model!r} not in {ids!r}")

    def begin_run(self, instruction: str, *, run_id: str | None = None,
                  verify_model: bool = True) -> dict[str, Any]:
        if self._running:
            return {"status": STATUS_RUN_STATE_ERROR,
                    "reason": "run_already_active", "run_id": self._run_id}
        if not instruction or not instruction.strip():
            return {"status": STATUS_RUN_STATE_ERROR,
                    "reason": "empty_instruction", "run_id": None}
        try:
            if verify_model:
                self._verify_served_model()
        except PolicyIdentityError as exc:
            return {"status": STATUS_MODEL_IDENTITY_ERROR,
                    "reason": "served_model_mismatch",
                    "detail": str(exc), "run_id": run_id}
        except Exception as exc:
            return {"status": STATUS_ENDPOINT_ERROR,
                    "reason": "model_listing_failed",
                    "detail": f"{type(exc).__name__}: {exc}",
                    "run_id": run_id}
        self._run_id = run_id or str(uuid.uuid4())
        self._instruction_text = instruction
        self._conversation = [{
            "role": "system",
            "content": [{"type": "text", "text": SYSTEM_PROMPT}],
        }]
        self._turn = 0
        self._cancel.clear()
        self._running = True
        return {"status": "RUNNING", "run_id": self._run_id,
                "instruction": instruction}

    def cancel(self) -> dict[str, Any]:
        self._cancel.set()
        self._running = False
        return {"status": STATUS_CANCELLED, "run_id": self._run_id,
                "note": "late responses are discarded locally; no remote "
                        "inference stop is claimed"}

    # -- observation / request ----------------------------------------------

    def _observation_dict(self, payload: ModelObservation) -> dict[str, Any]:
        envelope = payload.envelope
        return {
            "envelope_id": envelope.envelope_id,
            "capture_id": envelope.capture_id,
            "server_id": envelope.server_id,
            "session_epoch": envelope.session_epoch,
            "observation_seq": envelope.observation_seq,
            "capture_wall_time_s": envelope.capture_wall_time_s,
            "capture_sim_time_s": envelope.capture_sim_time_s,
            "image_sha256": envelope.image_sha256,
            "pose": envelope.pose,
            "tf": envelope.tf,
            "calibration": envelope.calibration,
            "armed_run_id": envelope.armed_run_id,
            "armed_run_generation": envelope.armed_run_generation,
        }

    def _request_config(self) -> dict[str, Any]:
        return {
            "max_pixels": self.max_pixels,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "max_completion_tokens": self.max_completion_tokens,
            "request_timeout_s": self.request_timeout_s,
            "model": self.model,
        }

    def _base_result(self, *, status: str, reason: str | None,
                     observation: dict[str, Any] | None,
                     turn_id: int, raw_response: str | None = None,
                     latency: float | None = None,
                     image: dict[str, Any] | None = None,
                     error_detail: str | None = None,
                     actions: list[PolicyAction] | None = None,
                     terminal: bool = False,
                     usage: dict[str, Any] | None = None) -> PolicyResult:
        return PolicyResult(
            run_id=self._run_id,
            turn_id=turn_id,
            model=self.identity(),
            observation=observation,
            raw_response=raw_response,
            actions=list(actions or []),
            terminal=terminal,
            terminal_intent=TERMINAL_STOP if terminal else TERMINAL_CONTINUE,
            status=status,
            reason=reason,
            inference_latency_ms=latency,
            request=self._request_config(),
            image=image,
            usage=usage,
            error_detail=error_detail,
        )

    def step_from_binder(
        self,
        binder: ObservationBinder,
        envelope_id: str,
        *,
        now_monotonic_ns: int,
        now_wall_s: float,
        current_server_id: str | None,
        current_session_epoch: int,
        turn_id: int | None = None,
        require_live_run: bool = False,
        current_run_generation: int | None = None,
    ) -> PolicyResult:
        if not self._running or self._conversation is None:
            return self._base_result(
                status=STATUS_RUN_STATE_ERROR, reason="no_active_run",
                observation=None, turn_id=turn_id or 0)
        payload, rejection = binder.take(
            envelope_id, now_monotonic_ns=now_monotonic_ns,
            now_wall_s=now_wall_s, current_server_id=current_server_id,
            current_session_epoch=current_session_epoch,
            current_run_id=self._run_id,
            current_run_generation=current_run_generation,
            require_live_run=require_live_run)
        if rejection is not None:
            self._running = False
            return self._base_result(
                status=STATUS_INVALID_OBSERVATION,
                reason=rejection.reason,
                observation=None,
                turn_id=turn_id or self._turn + 1,
                error_detail=rejection.detail)
        assert payload is not None
        result = self._step_payload(payload, turn_id=turn_id)
        if result.status != STATUS_OK:
            self._running = False
        return result

    def _step_payload(self, payload: ModelObservation,
                      *, turn_id: int | None = None) -> PolicyResult:
        assert self._conversation is not None
        envelope = payload.envelope
        turn = self._turn + 1 if turn_id is None else int(turn_id)
        observation = self._observation_dict(payload)
        array = np.frombuffer(payload.image_bytes, dtype=np.uint8).reshape(
            payload.image_height, payload.image_width, 3)
        image = Image(data=array.copy(), format=ImageFormat.RGB,
                      frame_id=payload.frame_id,
                      ts=(payload.image_ts
                          if payload.image_ts is not None
                          else envelope.capture_wall_time_s))
        data_url = _image_to_data_url(image, self.max_pixels)
        jpeg = base64.b64decode(data_url.split(",", 1)[1])
        jpeg_sha = hashlib.sha256(jpeg).hexdigest()
        from PIL import Image as PILImage

        with io.BytesIO(jpeg) as buffer:
            with PILImage.open(buffer) as decoded:
                processed_size = decoded.size
        image_record = {
            "original_sha256": envelope.image_sha256,
            "input_width": payload.image_width,
            "input_height": payload.image_height,
            "processed_width": processed_size[0],
            "processed_height": processed_size[1],
            "jpeg_sha256": jpeg_sha,
            "jpeg_bytes": len(jpeg),
            "max_pixels": self.max_pixels,
        }
        if self._cancel.is_set():
            return self._base_result(
                status=STATUS_CANCELLED, reason="cancelled_before_request",
                observation=observation, turn_id=turn, image=image_record)
        first = self._turn == 0
        user_message = {
            "role": "user",
            "content": [
                {"type": "text",
                 "text": ("[Initial Observation]:" if first
                          else "After that, the observation is:")},
                {"type": "image_url", "image_url": {"url": data_url}},
                {"type": "text",
                 "text": PROMPT_TEMPLATE.format(
                     instruction=self._instruction)},
            ],
        }
        started = self._clock()
        try:
            response = self._client_obj().chat.completions.create(
                model=self.model,
                messages=[*self._conversation, user_message],
                max_completion_tokens=self.max_completion_tokens,
                temperature=self.temperature,
                top_p=self.top_p,
                timeout=self.request_timeout_s,
            )
        except TimeoutError as exc:
            return self._base_result(
                status=STATUS_TIMEOUT, reason="inference_timeout",
                observation=observation, turn_id=turn,
                image=image_record,
                error_detail=f"{type(exc).__name__}: {exc}")
        except Exception as exc:
            if self._cancel.is_set():
                return self._base_result(
                    status=STATUS_CANCELLED,
                    reason="cancelled_during_request",
                    observation=observation, turn_id=turn,
                    image=image_record,
                    error_detail=f"{type(exc).__name__}: {exc}")
            return self._base_result(
                status=STATUS_ENDPOINT_ERROR, reason="inference_request_failed",
                observation=observation, turn_id=turn,
                image=image_record,
                error_detail=f"{type(exc).__name__}: {exc}")
        latency_ms = (self._clock() - started) * 1000.0
        if self._cancel.is_set():
            return self._base_result(
                status=STATUS_CANCELLED, reason="late_response_discarded",
                observation=observation, turn_id=turn,
                latency=latency_ms, image=image_record)
        try:
            raw = (response.choices[0].message.content or "").strip()
        except Exception as exc:
            return self._base_result(
                status=STATUS_INVALID_RESPONSE, reason="malformed_response",
                observation=observation, turn_id=turn,
                latency=latency_ms, image=image_record,
                error_detail=f"{type(exc).__name__}: {exc}")
        usage = None
        if getattr(response, "usage", None) is not None:
            usage = {
                "prompt_tokens": getattr(response.usage, "prompt_tokens", None),
                "completion_tokens": getattr(
                    response.usage, "completion_tokens", None),
                "total_tokens": getattr(response.usage, "total_tokens", None),
            }
        actions, terminal, parse_error = parse_actions_strict(raw)
        if parse_error is not None:
            return self._base_result(
                status=STATUS_INVALID_RESPONSE, reason=parse_error,
                observation=observation, turn_id=turn, raw_response=raw,
                latency=latency_ms, image=image_record, usage=usage)
        self._conversation.append(user_message)
        self._conversation.append({
            "role": "assistant",
            "content": [{"type": "text", "text": raw}],
        })
        self._turn = turn
        return self._base_result(
            status=STATUS_STOP if terminal else STATUS_OK,
            reason="POLICY_STOP" if terminal else None,
            observation=observation, turn_id=turn, raw_response=raw,
            latency=latency_ms, image=image_record, actions=actions,
            terminal=terminal, usage=usage)

    @property
    def _instruction(self) -> str:
        return self._instruction_text
