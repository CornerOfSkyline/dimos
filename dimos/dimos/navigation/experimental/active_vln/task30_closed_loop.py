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

"""M3-04E: task30 full-history closed-loop contract.

Pure-Python pieces shared by the Isaac Sim reference runner and its offline
tests: the original task30 no-think prompt (as recovered from the VLNVerse
fork, with the assembly validated against the stored step-500 trace token
counts), full-history message construction, strict action parsing, the
episode budget, STOP/blocked/stale-observation guards, and the local
navigation metrics (NE/SR/STOP-SR/OSR/SPL/nDTW/TL).

No simulator, network or robot dependency lives here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import io
import math
from typing import Any, Iterable

import numpy as np

from dimos.navigation.experimental.active_vln.policy_adapter import (
    PolicyAction,
    parse_actions_strict,
)

#: Exact fork prompt: SYSTEM_PROMPT_NO_THINK["r2r"].
TASK30_SYSTEM_PROMPT = (
    "You are a helpful assistant. "
    "Your goal is to follow the given instruction to reach a specified destination. \n"
    "At each step, you receive a first-person image (starting view if first step (step 1), or post-action view otherwise). "
    "Your task is to select choose one action from: move forward 25cm, move forward 50cm, move forward 75cm, turn left 15 degrees, turn left 30 degrees, turn left 45 degrees, turn right 15 degrees, turn right 30 degrees, turn right 45 degrees, or stop. \n"
    "The instruction will be provided with each observation. You can take multiple actions at each turn. "
)

#: Exact fork format prompt for `no_think_no_tag`, max_actions_per_step=3.
TASK30_FORMAT_PROMPT = (
    "You can take up to 3 actions at a time, separated by ','. "
)

TASK30_INITIAL_LABEL = "[Initial Observation]:\n"
TASK30_AFTER_LABEL = "After that, the observation is:\n"

#: Recovered assembly; two newlines after the image and a newline before the
#: format prompt reproduce the stored step-500 trace engine token counts
#: (turn 1: 245, turn 2: 366) exactly.
TASK30_USER_BODY = (
    "\n\nInstruction: {instruction}\n"
    "Decide your next action. \n" + TASK30_FORMAT_PROMPT
)

MAX_MODEL_REQUESTS = 12
MAX_PRIMITIVE_ACTIONS = 45
MAX_ACTIONS_PER_STEP = 3
SUCCESS_RADIUS_M = 3.0


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def image_data_url(raw: bytes, *,
                   mime: str = "image/png") -> str:
    import base64
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


def png_bytes_from_rgb(rgb: np.ndarray) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(np.asarray(rgb, dtype=np.uint8)).save(buf, format="PNG")
    return buf.getvalue()


def task30_user_text(instruction: str, *, first: bool) -> str:
    """Return the exact task30 user text (the image placeholder is implicit)."""
    label = TASK30_INITIAL_LABEL if first else TASK30_AFTER_LABEL
    return label + TASK30_USER_BODY.format(instruction=instruction)


def build_task30_messages(instruction: str,
                          observations: Iterable[bytes],
                          responses: Iterable[str]) -> list[dict[str, Any]]:
    """Build the full-history task30 conversation.

    ``observations`` contains one PNG per model turn (initial + every
    post-chunk observation); ``responses`` contains the raw model response
    for every observation except the last.  The current (last) observation
    is the one being decided.
    """
    obs = list(observations)
    resp = list(responses)
    if not obs:
        raise ValueError("at least one observation is required")
    if len(obs) != len(resp) + 1:
        raise ValueError(
            f"history mismatch: {len(obs)} observations, {len(resp)} responses")
    messages: list[dict[str, Any]] = [{
        "role": "system",
        "content": [{"type": "text", "text": TASK30_SYSTEM_PROMPT}],
    }]
    for index, raw in enumerate(obs):
        first = index == 0
        label = TASK30_INITIAL_LABEL if first else TASK30_AFTER_LABEL
        body = TASK30_USER_BODY.format(instruction=instruction)
        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": label},
                {"type": "image_url",
                 "image_url": {"url": image_data_url(raw)}},
                {"type": "text", "text": body},
            ],
        })
        if index < len(resp):
            messages.append({
                "role": "assistant",
                "content": [{"type": "text", "text": resp[index]}],
            })
    return messages


@dataclass(frozen=True)
class ParsedPolicy:
    actions: list[PolicyAction]
    terminal: bool
    error: str | None

    @property
    def ok(self) -> bool:
        return self.error is None


def parse_task30_response(text: str) -> ParsedPolicy:
    actions, terminal, error = parse_actions_strict(text)
    return ParsedPolicy(actions=actions, terminal=terminal, error=error)


class EpisodeBudget:
    """Hard task-level budget; never truncates a chunk silently."""

    def __init__(self, *, max_model_requests: int = MAX_MODEL_REQUESTS,
                 max_primitive_actions: int = MAX_PRIMITIVE_ACTIONS) -> None:
        self.max_model_requests = int(max_model_requests)
        self.max_primitive_actions = int(max_primitive_actions)
        self.model_requests = 0
        self.primitive_actions = 0
        self.model_exhausted = False
        self.primitive_exhausted = False

    @property
    def model_remaining(self) -> int:
        return max(0, self.max_model_requests - self.model_requests)

    @property
    def primitive_remaining(self) -> int:
        return max(0, self.max_primitive_actions - self.primitive_actions)

    def begin_request(self) -> bool:
        if self.model_requests >= self.max_model_requests:
            self.model_exhausted = True
            return False
        self.model_requests += 1
        return True

    def can_execute(self, count: int) -> bool:
        if count < 0:
            raise ValueError("action count must be non-negative")
        if self.primitive_actions + count > self.max_primitive_actions:
            self.primitive_exhausted = True
            return False
        return True

    def record_actions(self, count: int) -> None:
        if count < 0:
            raise ValueError("action count must be non-negative")
        if self.primitive_actions + count > self.max_primitive_actions:
            raise RuntimeError("primitive action budget exceeded")
        self.primitive_actions += count

    def as_dict(self) -> dict[str, Any]:
        return {
            "max_model_requests": self.max_model_requests,
            "max_primitive_actions": self.max_primitive_actions,
            "model_requests": self.model_requests,
            "primitive_actions": self.primitive_actions,
            "model_exhausted": self.model_exhausted,
            "primitive_exhausted": self.primitive_exhausted,
        }


class EndReason:
    STOP = "STOP"
    SUCCESS = "SUCCESS"
    MAX_MODEL_REQUESTS = "MAX_MODEL_REQUESTS"
    MAX_PRIMITIVE_ACTIONS = "MAX_PRIMITIVE_ACTIONS"
    COLLISION_BLOCKED = "COLLISION_BLOCKED"
    EXECUTION_PARTIAL = "EXECUTION_PARTIAL"
    SCENE_ANOMALY = "SCENE_ANOMALY"
    STALE_OBSERVATION = "STALE_OBSERVATION"
    UNPARSABLE_ACTION = "UNPARSABLE_ACTION"
    SERVICE_FAILURE = "SERVICE_FAILURE"
    MODEL_IDENTITY_ERROR = "MODEL_IDENTITY_ERROR"


@dataclass
class ObservationGuard:
    """Reject a capture that did not change after an executed motion."""

    last_capture_id: str | None = None
    last_sha256: str | None = None
    captures: list[dict[str, Any]] = field(default_factory=list)

    def accept(self, *, capture_id: str, sha256: str,
               moved: bool) -> bool:
        if not capture_id:
            return False
        if moved and (capture_id == self.last_capture_id
                      or sha256 == self.last_sha256):
            return False
        self.last_capture_id = capture_id
        self.last_sha256 = sha256
        self.captures.append({"capture_id": capture_id,
                              "sha256": sha256, "moved": moved})
        return True


@dataclass
class NavigationMetrics:
    NE: float
    SR: float
    STOP_SR: float
    OSR: float
    SPL: float
    nDTW: float
    TL: float
    shortest_path_length: float
    primitive_actions: int
    model_calls: int
    collisions: int
    blocked_actions: int
    end_reason: str
    natural_stop: bool
    near_goal: bool
    success: bool
    final_position: list[float]
    goal: list[float]
    success_radius_m: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "NE": self.NE,
            "SR": self.SR,
            "STOP-SR": self.STOP_SR,
            "OSR": self.OSR,
            "SPL": self.SPL,
            "nDTW": self.nDTW,
            "TL": self.TL,
            "shortest_path_length": self.shortest_path_length,
            "primitive_actions": self.primitive_actions,
            "model_calls": self.model_calls,
            "collisions": self.collisions,
            "blocked_actions": self.blocked_actions,
            "end_reason": self.end_reason,
            "natural_stop": self.natural_stop,
            "near_goal": self.near_goal,
            "success": self.success,
            "final_position": self.final_position,
            "goal": self.goal,
            "success_radius_m": self.success_radius_m,
            "metric_version": "m3_04e_local_vlnverse_metrics_v1",
            "note": (
                "Local reimplementation of the stored VLNVerse evaluator "
                "(NE horizontal XY; success strict XY < radius with natural "
                "STOP; nDTW exact 3D, exp(-DTW/(len(ref)*radius))); not an "
                "official benchmark claim."),
        }


def path_length(points: Iterable[Iterable[float]]) -> float:
    arr = np.asarray(list(points), dtype=float)
    if len(arr) < 2:
        return 0.0
    return float(np.linalg.norm(np.diff(arr, axis=0), axis=1).sum())


def dedupe_consecutive(points: Iterable[Iterable[float]]) -> np.ndarray:
    arr = np.asarray(list(points), dtype=float)
    if len(arr) == 0:
        return arr
    keep = [0]
    for index in range(1, len(arr)):
        if not np.array_equal(arr[index], arr[keep[-1]]):
            keep.append(index)
    return arr[keep]


def dtw_distance(pred: np.ndarray, ref: np.ndarray) -> float:
    n, m = len(pred), len(ref)
    if n == 0 or m == 0:
        raise ValueError("empty DTW path")
    prev = np.full(m + 1, np.inf)
    prev[0] = 0.0
    for i in range(1, n + 1):
        cur = np.full(m + 1, np.inf)
        for j in range(1, m + 1):
            cost = float(np.linalg.norm(pred[i - 1] - ref[j - 1]))
            cur[j] = cost + min(prev[j], cur[j - 1], prev[j - 1])
        prev = cur
    return float(prev[m])


def ndtw(pred: np.ndarray, ref: np.ndarray, *,
         success_radius: float = SUCCESS_RADIUS_M) -> float:
    # The stored VLNVerse contract removes predicted consecutive duplicates
    # only; the reference path keeps its official sampling (denominator
    # len(ref)).
    pred_u = dedupe_consecutive(pred)
    ref_u = np.asarray(ref, dtype=float)
    if len(pred_u) == 0 or len(ref_u) == 0:
        return 0.0
    cost = dtw_distance(pred_u, ref_u)
    return math.exp(-cost / (len(ref_u) * float(success_radius)))


def compute_navigation_metrics(
        predicted_path: Iterable[Iterable[float]],
        reference_path: Iterable[Iterable[float]],
        goal: Iterable[float],
        *,
        stop_emitted: bool,
        primitive_actions: int,
        model_calls: int,
        collisions: int = 0,
        blocked_actions: int = 0,
        end_reason: str = "",
        success_radius: float = SUCCESS_RADIUS_M) -> NavigationMetrics:
    pred = np.asarray(list(predicted_path), dtype=float)
    ref = np.asarray(list(reference_path), dtype=float)
    goal_arr = np.asarray(list(goal), dtype=float)
    if len(pred) == 0:
        raise ValueError("predicted path is empty")
    final = pred[-1][:2]
    ne = float(np.linalg.norm(final - goal_arr[:2]))
    near_goal = bool(ne < float(success_radius))
    success = bool(stop_emitted and near_goal)
    tl = path_length(pred)
    spl_len = path_length(ref)
    spl = ((spl_len / max(tl, spl_len)) * float(success)
           if tl > 0.0 and spl_len > 0.0 else 0.0)
    osr = 1.0 if bool(np.any(
        np.linalg.norm(pred[:, :2] - goal_arr[:2], axis=1)
        < float(success_radius))) else 0.0
    ndtw_value = ndtw(pred, ref, success_radius=success_radius)
    return NavigationMetrics(
        NE=ne,
        SR=1.0 if success else 0.0,
        STOP_SR=1.0 if success else 0.0,
        OSR=osr,
        SPL=spl,
        nDTW=ndtw_value,
        TL=tl,
        shortest_path_length=spl_len,
        primitive_actions=int(primitive_actions),
        model_calls=int(model_calls),
        collisions=int(collisions),
        blocked_actions=int(blocked_actions),
        end_reason=end_reason,
        natural_stop=bool(stop_emitted),
        near_goal=near_goal,
        success=success,
        final_position=[float(v) for v in pred[-1][:2]],
        goal=[float(v) for v in goal_arr[:2]],
        success_radius_m=float(success_radius),
    )


@dataclass
class EpisodeOutcome:
    end_reason: str
    stop_emitted: bool = False
    blocked_actions: int = 0
    collisions: int = 0
    detail: str | None = None

    @property
    def terminal(self) -> bool:
        return self.end_reason in {
            EndReason.STOP, EndReason.SUCCESS,
            EndReason.COLLISION_BLOCKED, EndReason.EXECUTION_PARTIAL,
            EndReason.SCENE_ANOMALY, EndReason.STALE_OBSERVATION,
            EndReason.UNPARSABLE_ACTION, EndReason.SERVICE_FAILURE,
            EndReason.MAX_PRIMITIVE_ACTIONS,
        }