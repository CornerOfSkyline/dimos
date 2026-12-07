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

"""M3-04E2-LIVE-01: Reference ActiveVLN Skill for the native Agent.

One inference call = at most one task30 request.  One execute call = at most
one PrefixSafeReferenceExecutor chunk.  The skill never loops an episode.

It reuses the task30 prompt/history, ActionChunkCompiler,
PrefixSafeReferenceExecutor, ExecutionFeedback, the reference runtime and an
independent geometric goal verifier.  No Native Backend or cmd_vel path.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import time
from typing import Any, Protocol
import urllib.request
import uuid

import numpy as np

from dimos.agents.annotation import skill
from dimos.agents.capabilities import CAP_MOVEMENT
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
from dimos.navigation.experimental.active_vln.reference_runtime import (
    ReferenceVlnRuntimeSpec,
)
from dimos.navigation.experimental.active_vln.task30_closed_loop import (
    build_task30_messages,
    parse_task30_response,
)
from dimos.spec.utils import Spec


class ReferenceActiveVlnSkillSpec(Spec, Protocol):
    def get_last_decision(self) -> dict[str, Any]: ...
    def get_last_feedback(self) -> dict[str, Any]: ...
    def get_last_verification(self) -> dict[str, Any]: ...
    def get_current_observation(self) -> dict[str, Any]: ...


@dataclass
class ReferenceSession:
    task_id: str
    instruction: str
    episode: dict[str, Any]
    budget: RequestBudgetLedger
    observations: list[bytes] = field(default_factory=list)
    responses: list[str] = field(default_factory=list)
    current_observation_id: str | None = None
    initial_pose: dict[str, Any] | None = None
    current_pose: dict[str, Any] | None = None
    last_decision: dict[str, Any] | None = None
    last_feedback: dict[str, Any] | None = None
    last_verification: dict[str, Any] | None = None
    feedbacks: list[dict[str, Any]] = field(default_factory=list)
    primitive_actions: int = 0
    turn: int = 0
    terminal: bool = False
    stop_observed: bool = False
    stopped: bool = False
    model_identity: dict[str, Any] | None = None
    policy_fixture_index: int = 0

    def snapshot(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "instruction": self.instruction,
            "turn": self.turn,
            "observations": len(self.observations),
            "responses": len(self.responses),
            "current_observation_id": self.current_observation_id,
            "initial_pose": self.initial_pose,
            "current_pose": self.current_pose,
            "primitive_actions": self.primitive_actions,
            "terminal": self.terminal,
            "stop_observed": self.stop_observed,
            "stopped": self.stopped,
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
    max_requests: int = 12
    max_primitives: int = 45
    request_timeout_s: float = 120.0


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
        self._map: GridCollisionMap | None = None
        self._map_revision = ""
        self._policy_fixture: list[str] | None = None

    @rpc
    def start(self) -> None:
        super().start()
        self._load_map()
        if self.config.policy_fixture_path:
            doc = json.loads(
                Path(self.config.policy_fixture_path).read_text())
            self._policy_fixture = list(doc.get("responses") or [])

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

    @skill
    def create_reference_navigation_task(self, instruction: str) -> str:
        """Create one reference navigation task and capture its initial observation.

        This tool does not call the model and does not move the reference body.
        """
        if not instruction.strip():
            return json.dumps({"error": "empty_instruction"})
        if self._active_task_id and not self._session(
                self._active_task_id).terminal:
            return json.dumps({"error": "busy",
                               "task_id": self._active_task_id})
        if self._map is None:
            self._load_map()
        episode = json.loads(
            Path(self.config.episode_identity_path).read_text())
        model_identity = self._model_identity()
        task_id = f"reference-{uuid.uuid4().hex[:12]}"
        initial = episode.get("start_position") or [0.0, 0.0, 0.0]
        orientation = episode.get("start_orientation_wxyz") or [1, 0, 0, 0]
        w, x, y, z = (float(v) for v in orientation)
        yaw = math.atan2(2.0 * (w * z + x * y),
                         1.0 - 2.0 * (y * y + z * z))
        self.runtime.reset({"x": float(initial[0]), "y": float(initial[1]),
                            "yaw_rad": yaw})
        capture = self.runtime.capture()
        raw = Path(capture["path"]).read_bytes()
        budget = RequestBudgetLedger(
            self.config.max_requests, run_id=task_id, label="activevln")
        session = ReferenceSession(
            task_id=task_id, instruction=instruction.strip(),
            episode=episode, budget=budget,
            observations=[raw], current_observation_id=capture["capture_id"],
            initial_pose={"x": float(initial[0]), "y": float(initial[1]),
                          "yaw_rad": yaw},
            current_pose=self.runtime.get_pose(),
            model_identity=model_identity)
        self._sessions[task_id] = session
        self._active_task_id = task_id
        return json.dumps({
            "status": "CREATED",
            "task_id": task_id,
            "instruction": instruction,
            "observation_id": capture["capture_id"],
            "pose": session.current_pose,
            "model_identity": model_identity,
            "budget": budget.snapshot(),
            "physical_success": False,
            "mode": "FLASH_REFERENCE",
        }, sort_keys=True)

    def _request_policy(self, session: ReferenceSession,
                        messages: list[dict[str, Any]]) -> dict[str, Any]:
        index = session.budget.acquire(metadata={"kind": "activevln"})
        if self._policy_fixture is not None:
            pos = session.policy_fixture_index
            if pos >= len(self._policy_fixture):
                raise RuntimeError("policy fixture exhausted")
            text = self._policy_fixture[pos]
            session.policy_fixture_index += 1
            record = {"index": index, "mode": "fixture", "response": text}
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
                "index": index, "mode": "http", "error": str(exc)})
            raise

    @skill
    def reference_vln_infer(self, task_id: str = "") -> str:
        """Run at most one task30 inference; return one action decision.

        This tool never executes an action.
        """
        try:
            session = self._session(task_id)
        except Exception as exc:
            return json.dumps({"error": str(exc)})
        if session.last_decision is not None:
            return json.dumps({"error": "decision_pending",
                               "task_id": session.task_id})
        if session.terminal or session.stopped:
            return json.dumps({"error": "task_terminal",
                               "task_id": session.task_id})
        if session.budget.snapshot()["remaining"] <= 0:
            return json.dumps({"error": "activevln_budget_exhausted",
                               "budget": session.budget.snapshot()})
        try:
            messages = build_task30_messages(
                session.instruction, session.observations, session.responses)
            result = self._request_policy(session, messages)
            parsed = parse_task30_response(result["text"])
            session.turn += 1
            if not parsed.ok:
                return json.dumps({
                    "status": "UNPARSABLE_ACTION",
                    "error": parsed.error,
                    "raw_response": result["text"],
                    "task_id": session.task_id,
                    "budget": session.budget.snapshot(),
                })
            chunk_id = f"{session.task_id}-chunk-{session.turn}"
            session.last_decision = {
                "task_id": session.task_id,
                "action_chunk_id": chunk_id,
                "observation_id": session.current_observation_id,
                "actions": [a.to_dict() for a in parsed.actions],
                "terminal": parsed.terminal,
                "raw_response": result["text"],
                "model_request_index": session.budget.snapshot()["used"],
            }
            return json.dumps({
                "status": "OK",
                "task_id": session.task_id,
                "action_chunk_id": chunk_id,
                "observation_id": session.current_observation_id,
                "actions": session.last_decision["actions"],
                "terminal": parsed.terminal,
                "raw_response": result["text"],
                "finish_reason": result["finish_reason"],
                "usage": result["usage"],
                "budget": session.budget.snapshot(),
                "physical_success": False,
            }, sort_keys=True)
        except Exception as exc:
            return json.dumps({
                "status": "MODEL_ERROR",
                "error": f"{type(exc).__name__}: {exc}",
                "task_id": session.task_id,
                "budget": session.budget.snapshot(),
            })

    @skill(uses=[CAP_MOVEMENT])
    def reference_vln_execute(self, task_id: str = "",
                              action_chunk_json: str = "") -> str:
        """Execute at most one prefix-safe reference chunk and return feedback.

        The chunk is rejected if it does not match the current decision or
        observation.  A blocked primitive is never partially executed.
        """
        try:
            session = self._session(task_id)
        except Exception as exc:
            return json.dumps({"error": str(exc)})
        decision = session.last_decision
        if decision is None:
            return json.dumps({"error": "no_pending_decision",
                               "task_id": session.task_id})
        if action_chunk_json:
            try:
                supplied = json.loads(action_chunk_json)
            except Exception as exc:
                return json.dumps({"error": f"invalid_action_chunk_json: {exc}"})
            if supplied.get("action_chunk_id") not in (None,
                                                       decision["action_chunk_id"]):
                return json.dumps({"error": "stale_action_chunk_id"})
            if supplied.get("observation_id") not in (None,
                                                       decision["observation_id"]):
                return json.dumps({"error": "stale_observation_id"})
            if supplied.get("actions") is not None and \
                    supplied["actions"] != decision["actions"]:
                return json.dumps({"error": "action_chunk_mismatch"})
        if self._map is None:
            self._load_map()
        surface = _ReferenceSurface(self.runtime, self._map)
        surface.last_capture = {
            "capture_id": session.current_observation_id,
            "path": "",
        }
        execution_actions = list(decision["actions"])
        if decision.get("terminal"):
            execution_actions.append(PolicyAction(
                ACTION_STOP, "stop", 0.0, "none").to_dict())
        executor = PrefixSafeReferenceExecutor(
            surface, config=PrefixSafeConfig(
                max_primitives=self.config.max_primitives,
                freshness=lambda: (self._map_revision,
                                   surface.last_capture.get("capture_id", "")
                                   if surface.last_capture else
                                   (session.current_observation_id or ""))))
        # The initial surface capture id is the current observation, not a
        # new capture; the freshness probe matches it before the first action.
        surface.last_capture = {
            "capture_id": session.current_observation_id,
            "path": "",
        }
        result = executor.execute(
            execution_actions, run_id=session.task_id,
            action_chunk_id=decision["action_chunk_id"],
            map_revision=self._map_revision,
            observation_id=session.current_observation_id or "",
            turn_id=session.turn)
        feedback = ExecutionFeedback.from_prefix_safe(
            result, task_id=session.task_id, run_id=session.task_id)
        session.last_feedback = feedback.as_dict()
        session.feedbacks.append(feedback.as_dict())
        session.primitive_actions += len(result.executed_actions)
        session.responses.append(decision["raw_response"])
        new_capture = surface.last_capture or {}
        new_path = new_capture.get("path")
        if new_path:
            try:
                session.observations.append(Path(new_path).read_bytes())
                session.current_observation_id = new_capture.get(
                    "capture_id") or session.current_observation_id
            except Exception:
                pass
        session.current_pose = self.runtime.get_pose()
        session.last_decision = None
        if result.status in ("STOPPED", "COMPLETED") and decision.get(
                "terminal"):
            session.terminal = True
        if result.status == "STOPPED":
            session.stop_observed = True
        return json.dumps({
            "status": result.status,
            "task_id": session.task_id,
            "precision": "one_chunk",
            "feedback": feedback.as_dict(),
            "budget": session.budget.snapshot(),
            "session": session.snapshot(),
            "physical_success": False,
        }, sort_keys=True)

    @skill
    def get_reference_navigation_status(self, task_id: str = "") -> str:
        """Return the current reference task status and request budgets."""
        try:
            session = self._session(task_id)
        except Exception as exc:
            return json.dumps({"error": str(exc)})
        return json.dumps(session.snapshot(), sort_keys=True)

    @skill
    def reference_vln_verify_goal(self, task_id: str = "") -> str:
        """Independently verify the reference goal from the runtime pose.

        The policy STOP is not used as evidence.
        """
        try:
            session = self._session(task_id)
        except Exception as exc:
            return json.dumps({"error": str(exc)})
        pose = self.runtime.get_pose()
        goal = session.episode.get("goal") or [0.0, 0.0, 0.0]
        radius = float(session.episode.get("success_radius_m", 3.0))
        ne = math.hypot(float(pose["x"]) - float(goal[0]),
                        float(pose["y"]) - float(goal[1]))
        verification = {
            "verified": ne < radius,
            "reference_goal_reached": ne < radius,
            "verifier_id": "reference_goal_geometry_v1",
            "evidence": {
                "pose": pose,
                "goal": goal,
                "NE_m": ne,
                "success_radius_m": radius,
                "stop_observed": session.stop_observed,
                "threshold_source": "episode_identity.success_radius_m",
            },
            "pose": pose,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        session.last_verification = verification
        return json.dumps(verification, sort_keys=True)

    @skill
    def stop_reference_vln(self, task_id: str = "") -> str:
        """Request a reference-safe stop; measured physical rest is NOT_APPLICABLE."""
        try:
            session = self._session(task_id)
        except Exception as exc:
            return json.dumps({"error": str(exc)})
        evidence = self.runtime.stop_reference()
        session.stopped = True
        session.terminal = True
        return json.dumps({
            **evidence,
            "task_id": session.task_id,
            "stop_request": True,
            "measured_rest": "NOT_APPLICABLE",
            "physical_success": False,
        }, sort_keys=True)

    @rpc
    def get_current_observation(self) -> dict[str, Any]:
        if self._active_task_id is None:
            return {"error": "no_active_task"}
        session = self._sessions[self._active_task_id]
        return {
            "observation_id": session.current_observation_id,
            "map_revision": self._map_revision,
            "pose": session.current_pose,
        }

    @rpc
    def get_last_decision(self) -> dict[str, Any]:
        if self._active_task_id is None:
            return {"error": "no_active_task"}
        session = self._sessions[self._active_task_id]
        return session.last_decision or {"error": "no_pending_decision"}

    @rpc
    def get_last_feedback(self) -> dict[str, Any]:
        if self._active_task_id is None:
            return {"error": "no_active_task"}
        session = self._sessions[self._active_task_id]
        return session.last_feedback or {"error": "no_feedback"}

    @rpc
    def get_last_verification(self) -> dict[str, Any]:
        if self._active_task_id is None:
            return {"error": "no_active_task"}
        session = self._sessions[self._active_task_id]
        return session.last_verification or {"error": "no_verification"}


reference_active_vln_skill = ReferenceActiveVlnSkill.blueprint()