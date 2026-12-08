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

"""Reference ActiveVLN execution primitives for the M3-04E2 Agent.

This module is deliberately NOT a public Agent skill.  The only Agent-facing
navigation surface is the supervisor skill, which owns task admission and
one-decision-one-execution authorization.  These RPCs are the supervisor's
narrow bridge to the reference runtime, ActiveVLN, PrefixSafeReferenceExecutor
and the independent geometric verifier.

One ``infer_once`` call sends at most one task30 request.  One
``execute_once`` call executes at most one PrefixSafe chunk.  No method loops
an episode.

History is separated into:

* ``raw_policy_history`` — the complete raw model output;
* ``execution_history`` — the actual feedback for every executed chunk;
* ``policy_context_history`` — the exact request context sent to the model.

A fully completed chunk keeps the original task30 response in history.  A
partial or zero-motion chunk is represented by an explicit executed-prefix
adaptation marked ``EXPERIMENTAL_AGENT_ASSISTED_CONTEXT``.  A partial result
is never represented as a completed task30 response.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import io
import json
import math
from pathlib import Path
import re
import threading
import time
from typing import Any, Protocol
import urllib.request
import uuid

import numpy as np

from dimos.agents.llm_budget_proxy import RequestBudgetLedger
from dimos.core.core import rpc
from dimos.core.module import Module, ModuleConfig
from dimos.navigation.experimental.active_vln.execution_feedback import (
    ExecutionFeedback,
)
from dimos.navigation.experimental.active_vln.policy_adapter import (
    ACTION_STOP,
    PolicyAction,
)
from dimos.navigation.experimental.active_vln.flash_motion import (
    GridCollisionMap,
    Pose2D,
)
from dimos.navigation.experimental.active_vln.prefix_safe_execution import (
    PrefixSafeConfig,
    PrefixSafeReferenceExecutor,
)
from dimos.navigation.experimental.active_vln.local_recovery import (
    LocalRecoveryPlanner,
)
from dimos.navigation.experimental.active_vln.reference_runtime import (
    ReferenceVlnRuntimeSpec,
)
from dimos.navigation.experimental.active_vln.task30_closed_loop import (
    build_task30_messages,
    parse_task30_response,
)
from dimos.spec.utils import Spec


HISTORY_ORIGINAL = "task30_raw"
HISTORY_ADAPTED_PARTIAL = "EXPERIMENTAL_AGENT_ASSISTED_CONTEXT_PARTIAL"
HISTORY_ADAPTED_ZERO = "EXPERIMENTAL_AGENT_ASSISTED_CONTEXT_ZERO_MOTION"
HISTORY_ADAPTED_RECOVERY = "EXPERIMENTAL_AGENT_ASSISTED_CONTEXT_RECOVERY"

_BASE_UNITS = {
    (1, 25.0, "cm"): 1,
    (1, 50.0, "cm"): 2,
    (1, 75.0, "cm"): 3,
    (2, 15.0, "deg"): 1,
    (2, 30.0, "deg"): 2,
    (2, 45.0, "deg"): 3,
}

_COORDINATE_PATTERN = re.compile(
    r"\b(?:x|y|yaw|theta)\s*[=:]|"
    r"\b(?:velocity|speed|cmd_vel|rad/s|m/s)\b|"
    r"\b\d+(?:\.\d+)?\s*(?:cm|m|deg|degree|degrees|rad)\b",
    re.IGNORECASE,
)


class ReferenceActiveVlnSkillSpec(Spec, Protocol):
    def create_episode(self, instruction: str, task_id: str) -> dict[str, Any]: ...
    def get_observation(self, task_id: str) -> dict[str, Any]: ...
    def infer_once(self, task_id: str, observation_id: str,
                   map_revision: str) -> dict[str, Any]: ...
    def execute_once(self, task_id: str,
                     authorization: dict[str, Any]) -> dict[str, Any]: ...
    def recover_observation(self, task_id: str,
                            subgoal: str) -> dict[str, Any]: ...
    def verify_goal(self, task_id: str) -> dict[str, Any]: ...
    def stop_episode(self, task_id: str, reason: str) -> dict[str, Any]: ...
    def get_session_status(self, task_id: str) -> dict[str, Any]: ...
    def request_emergency_cancel(self) -> dict[str, Any]: ...
    def get_local_recovery_options(self, task_id: str) -> dict[str, Any]: ...
    def execute_local_recovery(self, task_id: str, option_id: str,
                               authorization: dict[str, Any]
                               ) -> dict[str, Any]: ...
    def evaluate_episode(self, task_id: str) -> dict[str, Any]: ...


@dataclass
class ReferenceSession:
    task_id: str
    instruction: str
    episode: dict[str, Any]
    budget: RequestBudgetLedger
    observations: list[bytes] = field(default_factory=list)
    observation_ids: list[str] = field(default_factory=list)
    observation_paths: list[str] = field(default_factory=list)
    observation_sha256: list[str] = field(default_factory=list)
    adapted_responses: list[str] = field(default_factory=list)
    raw_policy_history: list[str] = field(default_factory=list)
    execution_history: list[dict[str, Any]] = field(default_factory=list)
    policy_context_history: list[dict[str, Any]] = field(default_factory=list)
    recovery_history: list[dict[str, Any]] = field(default_factory=list)
    current_observation_id: str | None = None
    current_observation_path: str | None = None
    current_observation_sha256: str | None = None
    capture_valid: bool = False
    initial_pose: dict[str, Any] | None = None
    current_pose: dict[str, Any] | None = None
    last_decision: dict[str, Any] | None = None
    last_feedback: dict[str, Any] | None = None
    last_verification: dict[str, Any] | None = None
    feedbacks: list[dict[str, Any]] = field(default_factory=list)
    primitive_actions: int = 0
    base_action_equivalents: int = 0
    turn: int = 0
    terminal: bool = False
    stop_observed: bool = False
    stopped: bool = False
    model_identity: dict[str, Any] | None = None
    policy_fixture_index: int = 0
    recovery_hint: str = ""
    last_local_options: dict[str, Any] | None = None
    local_recovery_attempts: int = 0
    final_evaluation: dict[str, Any] | None = None
    authorization_consumed: bool = False
    started_at: float = 0.0
    deadline_monotonic: float = 0.0
    cancel_event: threading.Event = field(default_factory=threading.Event)

    @property
    def deadline_exceeded(self) -> bool:
        return (self.deadline_monotonic > 0
                and time.monotonic() >= self.deadline_monotonic)

    def snapshot(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "instruction": self.instruction,
            "turn": self.turn,
            "observations": len(self.observations),
            "raw_policy_history": len(self.raw_policy_history),
            "execution_history": len(self.execution_history),
            "policy_context_history": len(self.policy_context_history),
            "adapted_history_entries": sum(
                1 for item in self.policy_context_history
                if item.get("history_modes")),
            "adapted_responses": len(self.adapted_responses),
            "recovery_history": list(self.recovery_history),
            "local_recovery_attempts": self.local_recovery_attempts,
            "last_local_options": bool(self.last_local_options),
            "final_evaluation": self.final_evaluation,
            "current_observation_id": self.current_observation_id,
            "current_observation_path": self.current_observation_path,
            "current_observation_sha256": self.current_observation_sha256,
            "capture_valid": self.capture_valid,
            "initial_pose": self.initial_pose,
            "current_pose": self.current_pose,
            "primitive_actions": self.primitive_actions,
            "base_action_equivalents": self.base_action_equivalents,
            "terminal": self.terminal,
            "stop_observed": self.stop_observed,
            "stopped": self.stopped,
            "deadline_exceeded": self.deadline_exceeded,
            "recovery_hint": self.recovery_hint,
            "budget": self.budget.snapshot(),
            "last_decision": self.last_decision,
            "last_feedback": self.last_feedback,
            "last_verification": self.last_verification,
            "physical_success": False,
            "mode": "FLASH_REFERENCE",
        }


class ReferenceActiveVlnConfig(ModuleConfig):
    episode_identity_path: str = ""
    model_manifest_path: str = ""
    map_npz: str = ""
    base_url: str = "http://127.0.0.1:8004/v1"
    model: str = "task30_step500"
    policy_fixture_path: str = ""
    trace_dir: str = ""
    run_id: str = "m3-04e2-live02"
    max_requests: int = 12
    max_primitives: int = 45
    request_timeout_s: float = 120.0
    episode_timeout_s: float = 900.0
    emergency_stop_path: str = ""
    vision_input_available: bool = True


class _ReferenceSurface:
    def __init__(self, runtime: Any, collision_map: GridCollisionMap) -> None:
        self._runtime = runtime
        self._collision = collision_map
        self.last_capture: dict[str, Any] | None = None

    @property
    def collision_map(self) -> GridCollisionMap:
        return self._collision

    def get_pose(self) -> Pose2D:
        pose = self._runtime.get_pose()
        return Pose2D(float(pose["x"]), float(pose["y"]),
                      float(pose.get("yaw_rad", pose.get("yaw", 0.0))))

    def set_pose(self, pose: Pose2D) -> None:
        self._runtime.set_pose(pose.x, pose.y, pose.yaw)

    def render_capture(self) -> dict[str, Any]:
        capture = self._runtime.capture()
        self.last_capture = capture
        return capture


class ReferenceActiveVlnSkill(Module):
    config: ReferenceActiveVlnConfig
    runtime: ReferenceVlnRuntimeSpec

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._sessions: dict[str, ReferenceSession] = {}
        self._active_task_id: str | None = None
        self._episode_created = False
        self._map: GridCollisionMap | None = None
        self._map_revision = ""
        self._map_identity: dict[str, Any] = {}
        self._policy_fixture: list[str] | None = None
        self._local_planner = LocalRecoveryPlanner()
        self._emergency_stop = threading.Event()
        self._watch_stop = threading.Event()
        self._stop_thread: threading.Thread | None = None

    @rpc
    def start(self) -> None:
        super().start()
        self._load_map()
        if self.config.policy_fixture_path:
            doc = json.loads(
                Path(self.config.policy_fixture_path).read_text())
            self._policy_fixture = list(doc.get("responses") or [])
        if self.config.emergency_stop_path:
            self._stop_thread = threading.Thread(
                target=self._watch_emergency_stop,
                name="reference-emergency-stop", daemon=True)
            self._stop_thread.start()

    @rpc
    def stop(self) -> None:
        self._watch_stop.set()
        if self._stop_thread is not None and self._stop_thread.is_alive():
            self._stop_thread.join(timeout=2.0)
        super().stop()

    def _watch_emergency_stop(self) -> None:
        path = Path(self.config.emergency_stop_path)
        while not self._watch_stop.wait(0.2):
            if path.exists():
                self._set_emergency_cancel()
                return

    def _set_emergency_cancel(self) -> None:
        self._emergency_stop.set()
        for session in self._sessions.values():
            session.cancel_event.set()

    def _load_map(self) -> None:
        path = Path(self.config.map_npz)
        if not path.exists():
            raise RuntimeError(f"reference map missing: {path}")
        with np.load(path) as data:
            self._map = GridCollisionMap(
                data["obstacle"], data["support"],
                tuple(float(v) for v in data["origin"]),
                float(data["resolution"]),
                tuple(float(v) for v in data["footprint"]),
                margin_m=0.01)
        self._map_revision = hashlib.sha256(path.read_bytes()).hexdigest()
        meta_path = path.with_name(path.stem.replace(
            "collision_map_", "collision_map_") + ".json")
        meta: dict[str, Any] = {}
        if meta_path.exists():
            meta = json.loads(meta_path.read_text())
        self._map_identity = {
            "map_npz": str(path),
            "map_npz_sha256": self._map_revision,
            "map_meta_path": str(meta_path) if meta_path.exists() else None,
            "map_meta_hash": meta.get("hash"),
            "scene": meta.get("scene"),
            "resolution_m": float(meta.get("resolution_m", 0.0) or 0.0),
            "footprint": list(meta.get("footprint") or []),
            "origin_xy": list(meta.get("origin_xy") or []),
            "shape_yx": list(meta.get("shape_yx") or []),
        }

    def _session(self, task_id: str | None = None) -> ReferenceSession:
        key = task_id or self._active_task_id
        if key is None or key not in self._sessions:
            raise ValueError("no active reference navigation task")
        return self._sessions[key]

    def _trace(self, task_id: str, record: dict[str, Any]) -> None:
        if not self.config.trace_dir:
            return
        path = Path(self.config.trace_dir) / f"{task_id}_requests.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")

    def _model_identity(self) -> dict[str, Any]:
        path = Path(self.config.model_manifest_path)
        if not path.exists():
            raise RuntimeError(f"model manifest missing: {path}")
        doc = json.loads(path.read_text())
        return {
            "manifest_path": str(path),
            "manifest_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "source_sha256": doc.get("expected_source_sha256"),
            "converted_sha256": doc.get("actual_converted_sha256")
            or doc.get("expected_converted_sha256"),
            "served_model": doc.get("served_model", self.config.model),
            "model_path": doc.get("model_path"),
        }

    # -- capture validation ---------------------------------------------------

    def _validate_capture(self, capture: Any, *, runtime_pose: dict[str, Any]
                          ) -> dict[str, Any]:
        if not isinstance(capture, dict):
            raise RuntimeError("capture_missing")
        capture_id = str(capture.get("capture_id") or "")
        path = Path(str(capture.get("path") or ""))
        if not capture_id:
            raise RuntimeError("capture_id_missing")
        if not path.is_file():
            raise RuntimeError(f"capture_file_missing: {path}")
        raw = path.read_bytes()
        actual_sha = hashlib.sha256(raw).hexdigest()
        declared_sha = capture.get("sha256")
        if declared_sha and str(declared_sha) != actual_sha:
            raise RuntimeError(
                f"capture_sha_mismatch: declared {declared_sha} != {actual_sha}")
        try:
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as image:
                image.verify()
                width, height = image.size
        except Exception as exc:
            raise RuntimeError(f"capture_image_unreadable: {exc}") from exc
        pose = capture.get("pose")
        if not isinstance(pose, dict):
            pose = dict(runtime_pose)
        for key in ("x", "y"):
            if not math.isfinite(float(pose.get(key, float("nan")))):
                raise RuntimeError(f"capture_pose_invalid: {pose}")
        yaw = pose.get("yaw_rad", pose.get("yaw"))
        if yaw is not None and not math.isfinite(float(yaw)):
            raise RuntimeError(f"capture_pose_invalid: {pose}")
        pose_x, pose_y = float(pose["x"]), float(pose["y"])
        rt_x, rt_y = float(runtime_pose["x"]), float(runtime_pose["y"])
        if math.hypot(pose_x - rt_x, pose_y - rt_y) > 0.05:
            raise RuntimeError(
                f"capture_pose_mismatch: capture {pose} runtime {runtime_pose}")
        return {
            "capture": capture,
            "raw": raw,
            "capture_id": capture_id,
            "path": str(path),
            "sha256": actual_sha,
            "pose": dict(pose),
            "width": width,
            "height": height,
        }

    def _append_observation(self, session: ReferenceSession,
                            validated: dict[str, Any],
                            *, require_new_id: bool) -> None:
        capture_id = str(validated["capture_id"])
        if require_new_id and capture_id == session.current_observation_id:
            raise RuntimeError("capture_id_not_new")
        session.observations.append(validated["raw"])
        session.observation_ids.append(capture_id)
        session.observation_paths.append(validated["path"])
        session.observation_sha256.append(validated["sha256"])
        session.current_observation_id = capture_id
        session.current_observation_path = validated["path"]
        session.current_observation_sha256 = validated["sha256"]
        session.current_pose = validated["pose"]
        session.capture_valid = True

    def _verify_current_observation(self, session: ReferenceSession) -> dict[str, Any]:
        if not session.current_observation_id:
            raise RuntimeError("observation_missing")
        path = Path(session.current_observation_path or "")
        if not path.is_file():
            session.capture_valid = False
            raise RuntimeError(f"observation_file_missing: {path}")
        raw = path.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        if session.current_observation_sha256 and \
                sha != session.current_observation_sha256:
            session.capture_valid = False
            raise RuntimeError("observation_sha_mismatch")
        try:
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as image:
                image.verify()
        except Exception as exc:
            session.capture_valid = False
            raise RuntimeError(f"observation_image_unreadable: {exc}") from exc
        if len(session.observations) != len(session.adapted_responses) + 1:
            session.capture_valid = False
            raise RuntimeError(
                "history_invariant_broken: "
                f"{len(session.observations)} observations, "
                f"{len(session.adapted_responses)} adapted responses")
        session.capture_valid = True
        return {
            "observation_id": session.current_observation_id,
            "observation_path": str(path),
            "observation_sha256": sha,
            "pose": session.current_pose,
            "map_revision": self._map_revision,
            "map_identity": dict(self._map_identity),
            "width": None,
            "height": None,
            "image_input_available": bool(
                self.config.vision_input_available),
        }

    # -- lifecycle / observation ---------------------------------------------

    @rpc
    def create_episode(self, instruction: str, task_id: str = "") -> dict[str, Any]:
        if self._emergency_stop.is_set():
            return {"error": "emergency_cancel_active"}
        if self._episode_created:
            return {"error": "episode_already_created",
                    "task_id": self._active_task_id,
                    "note": "one real episode per run; restarting is not a reset"}
        if not instruction.strip():
            return {"error": "empty_instruction"}
        if self._active_task_id and not self._session(
                self._active_task_id).terminal:
            return {"error": "busy", "task_id": self._active_task_id}
        if self._map is None:
            self._load_map()
        episode = json.loads(
            Path(self.config.episode_identity_path).read_text())
        model_identity = self._model_identity()
        task_id = task_id or f"reference-{uuid.uuid4().hex[:12]}"
        initial = episode.get("start_position") or [0.0, 0.0, 0.0]
        orientation = episode.get("start_orientation_wxyz") or [1, 0, 0, 0]
        w, x, y, z = (float(v) for v in orientation)
        yaw = math.atan2(2.0 * (w * z + x * y),
                         1.0 - 2.0 * (y * y + z * z))
        self.runtime.reset({"x": float(initial[0]), "y": float(initial[1]),
                            "yaw_rad": yaw})
        capture = self.runtime.capture()
        validated = self._validate_capture(
            capture, runtime_pose=self.runtime.get_pose())
        budget_path = ""
        if self.config.trace_dir:
            budget_path = str(Path(self.config.trace_dir)
                              / f"{task_id}_activevln_budget.json")
        budget = RequestBudgetLedger(
            self.config.max_requests, run_id=task_id, label="activevln",
            persist_path=budget_path or None)
        session = ReferenceSession(
            task_id=task_id, instruction=instruction.strip(),
            episode=episode, budget=budget,
            initial_pose={"x": float(initial[0]), "y": float(initial[1]),
                          "yaw_rad": yaw},
            current_pose=self.runtime.get_pose(),
            model_identity=model_identity,
            started_at=time.monotonic(),
            deadline_monotonic=time.monotonic()
            + float(self.config.episode_timeout_s))
        self._append_observation(session, validated, require_new_id=False)
        self._sessions[task_id] = session
        self._active_task_id = task_id
        self._episode_created = True
        self._trace(task_id, {
            "event": "episode_created",
            "task_id": task_id,
            "instruction": session.instruction,
            "initial_capture": {
                "capture_id": validated["capture_id"],
                "sha256": validated["sha256"],
                "path": validated["path"],
                "pose": validated["pose"],
            },
            "map_identity": self._map_identity,
            "budget": budget.snapshot(),
        })
        return {
            "status": "CREATED",
            "task_id": task_id,
            "instruction": instruction,
            "observation": self._verify_current_observation(session),
            "initial_pose": session.initial_pose,
            "current_pose": session.current_pose,
            "model_identity": model_identity,
            "map_identity": dict(self._map_identity),
            "budget": budget.snapshot(),
            "physical_success": False,
            "mode": "FLASH_REFERENCE",
        }

    @rpc
    def get_observation(self, task_id: str = "") -> dict[str, Any]:
        try:
            session = self._session(task_id)
            observation = self._verify_current_observation(session)
        except Exception as exc:
            return {"error": str(exc)}
        return {
            **observation,
            "task_id": session.task_id,
            "turn": session.turn,
            "last_feedback": session.last_feedback,
            "terminal": session.terminal,
            "stopped": session.stopped,
            "deadline_exceeded": session.deadline_exceeded,
            "recovery_hint": session.recovery_hint,
        }

    @rpc
    def request_emergency_cancel(self) -> dict[str, Any]:
        self._set_emergency_cancel()
        return {"emergency_cancel": True,
                "stop_path": self.config.emergency_stop_path or None,
                "note": "cancel is independent of the Agent LLM"}

    # -- policy request -------------------------------------------------------

    def _request_policy(self, session: ReferenceSession,
                        messages: list[dict[str, Any]]) -> dict[str, Any]:
        index = session.budget.acquire(metadata={"kind": "activevln"})
        if self._policy_fixture is not None:
            pos = session.policy_fixture_index
            if pos >= len(self._policy_fixture):
                raise RuntimeError("policy fixture exhausted")
            text = self._policy_fixture[pos]
            session.policy_fixture_index += 1
            record = {"index": index, "mode": "fixture", "response": text,
                      "request": {"messages": messages}}
            self._trace(session.task_id, record)
            return {"text": text, "finish_reason": "stop",
                    "usage": {"prompt_tokens": None,
                              "completion_tokens": None},
                    "raw": None}
        body = {
            "model": self.config.model,
            "messages": messages,
            "max_completion_tokens": 64,
            "temperature": 0.0,
            "top_p": 1.0,
        }
        request = urllib.request.Request(
            self.config.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(
                    request, timeout=self.config.request_timeout_s) as resp:
                payload = json.loads(resp.read())
            text = payload["choices"][0]["message"]["content"] or ""
            record = {
                "index": index, "mode": "http", "request": body,
                "response": payload, "http_status": 200,
            }
            self._trace(session.task_id, record)
            return {"text": text.strip(),
                    "finish_reason": payload["choices"][0].get(
                        "finish_reason"),
                    "usage": payload.get("usage"), "raw": payload}
        except Exception as exc:
            self._trace(session.task_id, {
                "index": index, "mode": "http", "request": body,
                "error": str(exc)})
            raise

    @rpc
    def infer_once(self, task_id: str = "", observation_id: str = "",
                   map_revision: str = "") -> dict[str, Any]:
        try:
            session = self._session(task_id)
        except Exception as exc:
            return {"error": str(exc)}
        if session.terminal or session.stopped:
            return {"error": "task_terminal", "task_id": session.task_id}
        if session.cancel_event.is_set() or self._emergency_stop.is_set():
            return {"error": "emergency_cancel", "task_id": session.task_id}
        if session.deadline_exceeded:
            return {"error": "episode_deadline_exceeded",
                    "task_id": session.task_id}
        if session.last_decision is not None:
            return {"error": "decision_pending",
                    "task_id": session.task_id}
        if observation_id and observation_id != session.current_observation_id:
            return {"error": "stale_observation_id",
                    "expected": session.current_observation_id}
        if map_revision and map_revision != self._map_revision:
            return {"error": "stale_map_revision",
                    "expected": self._map_revision}
        if session.budget.snapshot()["remaining"] <= 0:
            return {"error": "activevln_budget_exhausted",
                    "budget": session.budget.snapshot()}
        try:
            observation = self._verify_current_observation(session)
        except Exception as exc:
            return {"error": "observation_unusable", "detail": str(exc)}
        try:
            messages = build_task30_messages(
                session.instruction, session.observations,
                session.adapted_responses)
            recovery_applied = False
            if session.recovery_hint:
                messages[-1]["content"].append({
                    "type": "text",
                    "text": (
                        "\n\n[EXPERIMENTAL_AGENT_ASSISTED_CONTEXT_ADAPTATION] "
                        "The supervising agent proposes this semantic local "
                        "subgoal from real execution feedback and the current "
                        "observation: "
                        f"{session.recovery_hint}\n"
                        "Use it only as high-level guidance. It is not a "
                        "target coordinate, expert path, or motion command."),
                })
                recovery_applied = True
            context_record = {
                "turn": session.turn + 1,
                "observation_id": session.current_observation_id,
                "map_revision": self._map_revision,
                "history_modes": [
                    HISTORY_ORIGINAL if i < len(session.adapted_responses)
                    and session.adapted_responses[i]
                    and "EXPERIMENTAL" not in session.adapted_responses[i]
                    else ("ADAPTED" if i < len(session.adapted_responses)
                          else "PENDING")
                    for i in range(len(session.observations))
                ],
                "observations": [
                    {"observation_id": oid, "sha256": sha}
                    for oid, sha in zip(session.observation_ids,
                                        session.observation_sha256,
                                        strict=True)
                ],
                "adapted_responses": list(session.adapted_responses),
                "recovery_hint": session.recovery_hint,
                "recovery_applied": recovery_applied,
                "messages_sha256": hashlib.sha256(
                    json.dumps(messages, sort_keys=True).encode()).hexdigest(),
            }
            session.policy_context_history.append(context_record)
            result = self._request_policy(session, messages)
            parsed = parse_task30_response(result["text"])
            session.turn += 1
            session.raw_policy_history.append(result["text"])
            session.authorization_consumed = False
            if not parsed.ok:
                return {
                    "status": "UNPARSABLE_ACTION",
                    "error": parsed.error,
                    "raw_response": result["text"],
                    "task_id": session.task_id,
                    "budget": session.budget.snapshot(),
                    "physical_success": False,
                }
            chunk_id = f"{session.task_id}-chunk-{session.turn}"
            session.last_decision = {
                "run_id": self.config.run_id,
                "task_id": session.task_id,
                "action_chunk_id": chunk_id,
                "observation_id": session.current_observation_id,
                "map_revision": self._map_revision,
                "turn_id": session.turn,
                "actions": [a.to_dict() for a in parsed.actions],
                "terminal": parsed.terminal,
                "raw_response": result["text"],
                "model_request_index": session.budget.snapshot()["used"],
                "authorization_consumed": False,
            }
            return {
                "status": "OK",
                "task_id": session.task_id,
                "run_id": self.config.run_id,
                "action_chunk_id": chunk_id,
                "observation_id": session.current_observation_id,
                "map_revision": self._map_revision,
                "turn_id": session.turn,
                "actions": session.last_decision["actions"],
                "terminal": parsed.terminal,
                "raw_response": result["text"],
                "finish_reason": result["finish_reason"],
                "usage": result["usage"],
                "budget": session.budget.snapshot(),
                "policy_context": context_record,
                "physical_success": False,
            }
        except Exception as exc:
            return {
                "status": "MODEL_ERROR",
                "error": f"{type(exc).__name__}: {exc}",
                "task_id": session.task_id,
                "budget": session.budget.snapshot(),
            }

    # -- execution ------------------------------------------------------------

    @staticmethod
    def _action_key(action: dict[str, Any]) -> tuple[Any, Any, Any]:
        return (action.get("action_id"),
                action.get("magnitude", action.get("action_magnitude")),
                action.get("unit", action.get("action_unit")))

    @staticmethod
    def _describe_actions(actions: list[dict[str, Any]]) -> str:
        if not actions:
            return "none"
        parts = []
        for action in actions:
            action_type = str(action.get("action_type") or "").strip()
            magnitude = action.get("magnitude",
                                   action.get("action_magnitude"))
            unit = action.get("unit", action.get("action_unit", ""))
            if action_type and magnitude is not None:
                parts.append(f"{action_type} {magnitude:g}{unit}"
                             if isinstance(magnitude, (int, float))
                             else f"{action_type} {magnitude}{unit}")
            else:
                parts.append(json.dumps(action, sort_keys=True))
        return "; ".join(parts)

    def _adapted_response(self, raw: str,
                          feedback: dict[str, Any]) -> tuple[str, str]:
        status = str(feedback.get("execution_status") or "")
        completed = bool(feedback.get("chunk_completed"))
        if completed and status in ("COMPLETED", "STOPPED"):
            return raw, HISTORY_ORIGINAL
        executed = list(feedback.get("executed_actions") or [])
        blocked = feedback.get("blocked_action")
        skipped = list(feedback.get("skipped_actions") or [])
        if executed:
            mode = HISTORY_ADAPTED_PARTIAL
            parts = [
                "[EXPERIMENTAL_AGENT_ASSISTED_CONTEXT_ADAPTATION]",
                "Only the following executed prefix actually happened:",
                f"Executed prefix: {self._describe_actions(executed)}.",
            ]
        else:
            mode = HISTORY_ADAPTED_ZERO
            parts = [
                "[EXPERIMENTAL_AGENT_ASSISTED_CONTEXT_ADAPTATION]",
                "No motion action was produced by this chunk.",
            ]
        if isinstance(blocked, dict):
            blocked_action = blocked.get("action") if isinstance(
                blocked.get("action"), dict) else blocked
            parts.append(
                "BLOCKED / NOT EXECUTED: "
                f"{self._describe_actions([blocked_action])} "
                f"(reason: {blocked.get('reason') or feedback.get('collision_reason') or 'unknown'}).")
        if skipped:
            parts.append(
                "NOT EXECUTED (skipped suffix): "
                f"{self._describe_actions(skipped)}.")
        parts.append(
            "This is an adapted context entry, not the original task30 "
            "completion format.")
        return "\n".join(parts), mode

    @staticmethod
    def _base_units(action: dict[str, Any]) -> int:
        key = (action.get("action_id"),
               float(action.get("magnitude", 0.0) or 0.0),
               str(action.get("unit", "")))
        return _BASE_UNITS.get(key, 0)

    def _local_recovery_response(self, option_id: str,
                                 description: str,
                                 feedback: dict[str, Any]) -> str:
        executed = list(feedback.get("executed_actions") or [])
        blocked = feedback.get("blocked_action")
        skipped = list(feedback.get("skipped_actions") or [])
        lines = [
            "[EXPERIMENTAL_AGENT_LOCAL_RECOVERY]",
            f"Option {option_id}: {description}",
            f"Actual status: {feedback.get('execution_status')}.",
        ]
        if executed:
            lines.append("Executed actions: "
                         f"{self._describe_actions(executed)}.")
        else:
            lines.append("No action was executed.")
        if isinstance(blocked, dict):
            blocked_action = blocked.get("action") if isinstance(
                blocked.get("action"), dict) else blocked
            lines.append("BLOCKED / NOT EXECUTED: "
                         f"{self._describe_actions([blocked_action])} "
                         f"(reason: {blocked.get('reason') or 'unknown'}).")
        if skipped:
            lines.append("NOT EXECUTED (skipped suffix): "
                         f"{self._describe_actions(skipped)}.")
        lines.append("This local recovery is not an ActiveVLN task30 response.")
        return "\n".join(lines)

    def _execute_decision(self, session: ReferenceSession,
                          decision: dict[str, Any], *,
                          execution_kind: str = "ACTIVEVLN",
                          recovery_option_id: str | None = None
                          ) -> dict[str, Any]:
        if session.terminal or session.stopped:
            return {"error": "task_terminal", "task_id": session.task_id}
        if session.deadline_exceeded:
            return {"error": "episode_deadline_exceeded",
                    "task_id": session.task_id}
        if session.cancel_event.is_set() or self._emergency_stop.is_set():
            return {"error": "emergency_cancel", "task_id": session.task_id}
        try:
            self._verify_current_observation(session)
        except Exception as exc:
            return {"error": "observation_unusable", "detail": str(exc)}
        if self._map is None:
            self._load_map()
        execution_actions = list(decision["actions"])
        if decision.get("terminal"):
            execution_actions.append(PolicyAction(
                ACTION_STOP, "stop", 0.0, "none").to_dict())
        remaining = int(self.config.max_primitives) - session.primitive_actions
        if len(execution_actions) > remaining:
            feedback = {
                "task_id": session.task_id,
                "run_id": self.config.run_id,
                "action_chunk_id": decision["action_chunk_id"],
                "observation_id": decision["observation_id"],
                "map_revision": decision["map_revision"],
                "execution_status": "EXECUTION_ERROR",
                "requested_actions": execution_actions,
                "executed_actions": [],
                "blocked_action": None,
                "skipped_actions": execution_actions,
                "collision_reason": None,
                "stop_request": True,
                "stop_ack": None,
                "measured_rest": False,
                "next_capture_id": None,
                "physical_success": False,
                "mode": "FLASH_REFERENCE",
                "execution_kind": execution_kind,
                "recovery_option_id": recovery_option_id,
                "error": "episode_primitive_budget_exceeded",
                "partial_completion": False,
                "chunk_completed": False,
                "timestamp": time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            session.last_feedback = feedback
            session.execution_history.append(feedback)
            session.last_decision = None
            session.authorization_consumed = True
            return {"status": "BLOCKED",
                    "task_id": session.task_id,
                    "feedback": feedback,
                    "budget": session.budget.snapshot(),
                    "session": session.snapshot(),
                    "physical_success": False}
        surface = _ReferenceSurface(self.runtime, self._map)
        surface.last_capture = {
            "capture_id": session.current_observation_id,
            "path": session.current_observation_path or "",
        }

        def _stop_callback() -> dict[str, Any]:
            # A blocked primitive requests a stop of this chunk, not a
            # permanent stop of the reference runtime.  The final
            # stop_episode() is the only operation that marks the runtime
            # stopped.
            return {"stop_requested": True,
                    "stop_ack": {"status": "reference_chunk_stop_recorded"},
                    "measured_rest": False,
                    "measured_rest_status": "NOT_APPLICABLE",
                    "physical_success": False}

        executor = PrefixSafeReferenceExecutor(
            surface, config=PrefixSafeConfig(
                max_primitives=remaining,
                stop_callback=_stop_callback,
                freshness=lambda: (self._map_revision,
                                   surface.last_capture.get("capture_id", "")
                                   if surface.last_capture else
                                   (session.current_observation_id or ""))))
        result = executor.execute(
            execution_actions, run_id=session.task_id,
            action_chunk_id=decision["action_chunk_id"],
            map_revision=self._map_revision,
            observation_id=session.current_observation_id or "",
            turn_id=session.turn,
            cancel=session.cancel_event,
            deadline_monotonic=session.deadline_monotonic)
        feedback_obj = ExecutionFeedback.from_prefix_safe(
            result, task_id=session.task_id, run_id=self.config.run_id)
        feedback = feedback_obj.as_dict()
        feedback["execution_kind"] = execution_kind
        feedback["recovery_option_id"] = recovery_option_id
        session.last_feedback = feedback
        session.feedbacks.append(feedback)
        session.execution_history.append(feedback)
        session.primitive_actions += len(result.executed_actions)
        session.base_action_equivalents += sum(
            self._base_units(a) for a in result.executed_actions)
        session.last_decision = None
        session.authorization_consumed = True
        adapted = ""
        history_mode = ""
        new_observation: dict[str, Any] | None = None
        new_capture = surface.last_capture or {}
        new_path = new_capture.get("path")
        if new_path:
            try:
                validated = self._validate_capture(
                    new_capture, runtime_pose=self.runtime.get_pose())
                self._append_observation(
                    session, validated, require_new_id=True)
                new_observation = {
                    "observation_id": validated["capture_id"],
                    "observation_path": validated["path"],
                    "observation_sha256": validated["sha256"],
                    "pose": validated["pose"],
                }
            except Exception as exc:
                session.capture_valid = False
                feedback["error"] = (
                    f"{feedback.get('error') + '; ' if feedback.get('error') else ''}"
                    f"new_capture_unusable: {exc}")
        if new_observation is not None:
            if execution_kind == "AGENT_LOCAL_RECOVERY":
                adapted = self._local_recovery_response(
                    recovery_option_id or "", str(
                        decision.get("description") or ""), feedback)
                history_mode = "EXPERIMENTAL_AGENT_LOCAL_RECOVERY"
            else:
                adapted, history_mode = self._adapted_response(
                    decision.get("raw_response") or "", feedback)
            session.adapted_responses.append(adapted)
            feedback["adapted_history_mode"] = history_mode
            feedback["new_observation_id"] = new_observation[
                "observation_id"]
        else:
            feedback["adapted_history_mode"] = "NOT_APPENDED_CAPTURE_UNUSABLE"
        session.current_pose = self.runtime.get_pose()
        if (result.status in ("STOPPED", "COMPLETED")
                and decision.get("terminal")
                and feedback_obj.chunk_completed
                and new_observation is not None):
            session.terminal = True
            self._evaluate_session(session)
        if result.status == "STOPPED":
            session.stop_observed = True
        if session.cancel_event.is_set() or self._emergency_stop.is_set():
            feedback["emergency_cancel"] = True
        session.last_local_options = None
        self._trace(session.task_id, {
            "event": ("local_recovery_execution"
                      if execution_kind == "AGENT_LOCAL_RECOVERY"
                      else "execution"),
            "decision": decision,
            "feedback": feedback,
            "execution_kind": execution_kind,
            "recovery_option_id": recovery_option_id,
            "adapted_history_mode": history_mode,
            "adapted_response": adapted,
            "new_observation": new_observation,
        })
        return {
            "status": result.status,
            "task_id": session.task_id,
            "run_id": self.config.run_id,
            "precision": "one_chunk",
            "execution_kind": execution_kind,
            "recovery_option_id": recovery_option_id,
            "action_chunk_id": decision["action_chunk_id"],
            "feedback": feedback,
            "new_observation": new_observation,
            "budget": session.budget.snapshot(),
            "session": session.snapshot(),
            "physical_success": False,
        }

    @rpc
    def execute_once(self, task_id: str,
                     authorization: dict[str, Any]) -> dict[str, Any]:
        try:
            session = self._session(task_id)
        except Exception as exc:
            return {"error": str(exc)}
        decision = session.last_decision
        if decision is None:
            return {"error": "no_pending_decision", "task_id": session.task_id}
        if not isinstance(authorization, dict):
            return {"error": "missing_authorization"}
        checks = {
            "task_id": session.task_id,
            "run_id": decision.get("run_id"),
            "action_chunk_id": decision.get("action_chunk_id"),
            "observation_id": decision.get("observation_id"),
            "map_revision": decision.get("map_revision"),
            "turn_id": decision.get("turn_id"),
        }
        for key, expected in checks.items():
            if authorization.get(key) != expected:
                return {"error": f"authorization_mismatch:{key}",
                        "expected": expected,
                        "received": authorization.get(key)}
        if session.authorization_consumed:
            return {"error": "authorization_already_consumed",
                    "task_id": session.task_id}
        return self._execute_decision(
            session, decision, execution_kind="ACTIVEVLN")

    @rpc
    def get_local_recovery_options(self, task_id: str = "") -> dict[str, Any]:
        try:
            session = self._session(task_id)
        except Exception as exc:
            return {"error": str(exc)}
        if session.terminal or session.stopped:
            return {"error": "task_terminal", "task_id": session.task_id}
        if session.last_decision is not None:
            return {"error": "decision_pending", "task_id": session.task_id}
        last = session.last_feedback or {}
        if str(last.get("execution_status") or "").upper() not in (
                "BLOCKED", "PARTIAL_COMPLETED", "TIMEOUT", "STALE",
                "EXECUTION_ERROR"):
            return {"error": "recovery_not_required",
                    "last_feedback": last}
        try:
            self._verify_current_observation(session)
            pose_raw = self.runtime.get_pose()
            pose = Pose2D(float(pose_raw["x"]), float(pose_raw["y"]),
                          float(pose_raw.get("yaw_rad",
                                             pose_raw.get("yaw", 0.0))))
            if self._map is None:
                self._load_map()
            plan = self._local_planner.plan(
                self._map, pose,
                observation_id=session.current_observation_id or "",
                map_revision=self._map_revision)
        except Exception as exc:
            return {"error": "local_recovery_plan_failed", "detail": str(exc)}
        result = plan.as_dict()
        result.update({
            "task_id": session.task_id,
            "map_identity": dict(self._map_identity),
            "agent_vision_input_available": bool(
                self.config.vision_input_available),
            "environment_mode": (
                "REFERENCE_MAP_ASSISTED_STRUCTURED"
                if not self.config.vision_input_available else
                "REFERENCE_MAP_ASSISTED_WITH_IMAGE"),
            "last_feedback": last,
            "physical_success": False,
        })
        session.last_local_options = result
        return result

    @rpc
    def execute_local_recovery(self, task_id: str, option_id: str,
                               authorization: dict[str, Any]
                               ) -> dict[str, Any]:
        try:
            session = self._session(task_id)
        except Exception as exc:
            return {"error": str(exc)}
        if session.terminal or session.stopped:
            return {"error": "task_terminal", "task_id": session.task_id}
        if session.last_decision is not None:
            return {"error": "decision_pending", "task_id": session.task_id}
        if not isinstance(authorization, dict):
            return {"error": "missing_authorization"}
        if authorization.get("task_id") != session.task_id or                 authorization.get("option_id") != option_id:
            return {"error": "authorization_mismatch:local_option"}
        if session.deadline_exceeded:
            return {"error": "episode_deadline_exceeded",
                    "task_id": session.task_id}
        if session.cancel_event.is_set() or self._emergency_stop.is_set():
            return {"error": "emergency_cancel", "task_id": session.task_id}
        try:
            self._verify_current_observation(session)
            pose_raw = self.runtime.get_pose()
            pose = Pose2D(float(pose_raw["x"]), float(pose_raw["y"]),
                          float(pose_raw.get("yaw_rad",
                                             pose_raw.get("yaw", 0.0))))
            if self._map is None:
                self._load_map()
            plan = self._local_planner.plan(
                self._map, pose,
                observation_id=session.current_observation_id or "",
                map_revision=self._map_revision)
        except Exception as exc:
            return {"error": "local_recovery_plan_failed", "detail": str(exc)}
        option = next((o for o in plan.options
                       if o.option_id == option_id), None)
        if option is None:
            return {"error": "stale_or_unknown_local_option",
                    "option_id": option_id,
                    "observation_id": session.current_observation_id}
        if authorization.get("observation_id") !=                 session.current_observation_id:
            return {"error": "stale_observation_id",
                    "expected": session.current_observation_id}
        if authorization.get("map_revision") != self._map_revision:
            return {"error": "stale_map_revision",
                    "expected": self._map_revision}
        if len(option.actions) > 2:
            return {"error": "local_recovery_action_limit_exceeded"}
        decision = {
            "run_id": self.config.run_id,
            "task_id": session.task_id,
            "action_chunk_id": authorization.get(
                "action_chunk_id") or f"local-{option_id}-{session.turn}",
            "observation_id": session.current_observation_id,
            "map_revision": self._map_revision,
            "turn_id": session.turn,
            "actions": option.actions,
            "terminal": False,
            "description": option.description,
            "raw_response": (f"[AGENT_LOCAL_RECOVERY {option_id}] "
                             f"{option.description}"),
        }
        session.last_decision = decision
        result = self._execute_decision(
            session, decision, execution_kind="AGENT_LOCAL_RECOVERY",
            recovery_option_id=option_id)
        if "error" not in result:
            session.local_recovery_attempts += 1
        result["recovery_option_id"] = option_id
        result["recovery_action_count"] = len(option.actions)
        result["execution_kind"] = "AGENT_LOCAL_RECOVERY"
        return result

    def _evaluate_session(self, session: ReferenceSession) -> dict[str, Any]:
        pose = self.runtime.get_pose()
        goal = session.episode.get("goal") or [0.0, 0.0, 0.0]
        radius = float(session.episode.get("success_radius_m", 3.0))
        ne = math.hypot(float(pose["x"]) - float(goal[0]),
                        float(pose["y"]) - float(goal[1]))
        verifier = session.last_verification or {}
        trajectory = []
        for item in session.execution_history:
            final = item.get("final_pose") if isinstance(item, dict) else None
            if isinstance(final, dict):
                point = [float(final.get("x", 0.0)),
                         float(final.get("y", 0.0))]
                if not trajectory or trajectory[-1] != point:
                    trajectory.append(point)
        length = sum(math.hypot(trajectory[i][0] - trajectory[i - 1][0],
                                trajectory[i][1] - trajectory[i - 1][1])
                     for i in range(1, len(trajectory)))
        evaluation = {
            "evaluation_id": f"eval-{session.task_id}",
            "final_pose": pose,
            "NE_m": ne,
            "success_radius_m": radius,
            "goal_region_reached": ne < radius,
            "online_goal_verifier_ran": bool(session.last_verification),
            "independent_verifier_verified": bool(verifier.get("verified")),
            "model_stop_emitted": bool(session.stop_observed),
            "agent_stop_emitted": bool(session.stopped),
            "reference_navigation_success": bool(
                ne < radius and session.stop_observed
                and verifier.get("verified")),
            "physical_motion_success": False,
            "trajectory": trajectory,
            "trajectory_length_m": length,
            "goal_truth_scope": "INTERNAL_EVALUATOR_ONLY",
            "timestamp": time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        session.final_evaluation = evaluation
        return evaluation

    @rpc
    def evaluate_episode(self, task_id: str = "") -> dict[str, Any]:
        try:
            session = self._session(task_id)
        except Exception as exc:
            return {"error": str(exc)}
        return self._evaluate_session(session)

    # -- recovery / verification / stop -------------------------------------

    @staticmethod
    def _validate_recovery_subgoal(subgoal: str) -> str:
        text = " ".join(str(subgoal or "").split())
        if not text:
            raise ValueError("empty_recovery_subgoal")
        if len(text) > 500:
            raise ValueError("recovery_subgoal_too_long")
        if _COORDINATE_PATTERN.search(text):
            raise ValueError(
                "recovery_subgoal_must_not_contain_coordinates_speed_or_numeric_motion")
        return text

    @rpc
    def recover_observation(self, task_id: str = "",
                            subgoal: str = "") -> dict[str, Any]:
        try:
            session = self._session(task_id)
            hint = self._validate_recovery_subgoal(subgoal)
        except Exception as exc:
            return {"error": str(exc)}
        if session.terminal or session.stopped:
            return {"error": "task_terminal", "task_id": session.task_id}
        if session.last_decision is not None:
            return {"error": "decision_pending", "task_id": session.task_id}
        if session.deadline_exceeded:
            return {"error": "episode_deadline_exceeded",
                    "task_id": session.task_id}
        try:
            capture = self.runtime.capture()
            validated = self._validate_capture(
                capture, runtime_pose=self.runtime.get_pose())
        except Exception as exc:
            session.capture_valid = False
            return {"error": "recovery_capture_unusable", "detail": str(exc)}
        recovery_text = (
            "[EXPERIMENTAL_AGENT_ASSISTED_CONTEXT_ADAPTATION]\n"
            "No navigation action was executed for the preceding observation. "
            "The supervising agent requested a new observation and this "
            f"semantic local subgoal: {hint}\n"
            "This is not a target coordinate, expert path, or motion command.")
        session.adapted_responses.append(recovery_text)
        self._append_observation(session, validated, require_new_id=True)
        session.recovery_hint = hint
        record = {
            "task_id": session.task_id,
            "subgoal": hint,
            "observation_id": validated["capture_id"],
            "observation_sha256": validated["sha256"],
            "history_mode": HISTORY_ADAPTED_RECOVERY,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        session.recovery_history.append(record)
        session.execution_history.append({
            "event": "RECOVERY_OBSERVATION",
            **record,
        })
        self._trace(session.task_id, {
            "event": "recovery_observation",
            **record,
        })
        return {
            "status": "RECOVERY_OBSERVATION_READY",
            "task_id": session.task_id,
            "observation": self._verify_current_observation(session),
            "recovery": record,
            "history_mode": HISTORY_ADAPTED_RECOVERY,
            "budget": session.budget.snapshot(),
            "session": session.snapshot(),
            "physical_success": False,
        }

    @rpc
    def verify_goal(self, task_id: str = "") -> dict[str, Any]:
        try:
            session = self._session(task_id)
        except Exception as exc:
            return {"error": str(exc)}
        pose = self.runtime.get_pose()
        goal = session.episode.get("goal") or [0.0, 0.0, 0.0]
        radius = float(session.episode.get("success_radius_m", 3.0))
        ne = math.hypot(float(pose["x"]) - float(goal[0]),
                        float(pose["y"]) - float(goal[1]))
        verification = {
            "verified": ne < radius,
            "reference_goal_reached": ne < radius,
            "verifier_id": "reference_goal_geometry_v1",
            "evidence_id": f"verify-{session.task_id}-{session.turn}",
            "evidence": {
                "pose": pose,
                "goal_used_internally_only": True,
                "NE_m": ne,
                "success_radius_m": radius,
                "stop_observed": session.stop_observed,
                "threshold_source": "episode_identity.success_radius_m",
            },
            "pose": pose,
            "model_stop_observed": session.stop_observed,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        session.last_verification = verification
        self._trace(session.task_id, {
            "event": "goal_verification", **verification})
        # The Agent receives the conclusion and evidence ID; goal coordinates
        # remain in the verifier's internal trace, not in the tool result.
        return {
            "verified": verification["verified"],
            "reference_goal_reached": verification["reference_goal_reached"],
            "verifier_id": verification["verifier_id"],
            "evidence_id": verification["evidence_id"],
            "NE_m": ne,
            "success_radius_m": radius,
            "model_stop_observed": session.stop_observed,
            "timestamp": verification["timestamp"],
        }

    @rpc
    def stop_episode(self, task_id: str = "",
                     reason: str = "AGENT_STOP") -> dict[str, Any]:
        try:
            session = self._session(task_id)
        except Exception as exc:
            return {"error": str(exc)}
        evidence = self.runtime.stop_reference()
        session.stopped = True
        session.terminal = True
        session.cancel_event.set()
        session.last_decision = None
        session.authorization_consumed = True
        record = {
            "task_id": session.task_id,
            "reason": reason,
            "stop_requested": True,
            "stop_ack": evidence.get("stop_ack"),
            "measured_rest": False,
            "measured_rest_status": "NOT_APPLICABLE",
            "physical_success": False,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        session.execution_history.append({"event": "STOP", **record})
        evaluation = self._evaluate_session(session)
        self._trace(session.task_id, {"event": "stop", **record,
                                      "final_evaluation": evaluation})
        return {
            **record,
            "task_id": session.task_id,
            "final_evaluation": evaluation,
            "budget": session.budget.snapshot(),
            "session": session.snapshot(),
        }

    @rpc
    def get_session_status(self, task_id: str = "") -> dict[str, Any]:
        try:
            session = self._session(task_id)
        except Exception as exc:
            return {"error": str(exc)}
        if session.terminal and session.final_evaluation is None:
            self._evaluate_session(session)
        return {
            **session.snapshot(),
            "map_identity": dict(self._map_identity),
            "emergency_stop": self._emergency_stop.is_set(),
            "history_sizes": {
                "observations": len(session.observations),
                "raw_policy_history": len(session.raw_policy_history),
                "execution_history": len(session.execution_history),
                "policy_context_history": len(
                    session.policy_context_history),
                "adapted_responses": len(session.adapted_responses),
            },
        }


reference_active_vln_skill = ReferenceActiveVlnSkill.blueprint()
