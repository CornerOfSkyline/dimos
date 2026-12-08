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

"""M3-04E2-LIVE-02 reference-primitive tests (CPU only)."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import shutil
import time
from typing import Any

import pytest

from dimos.navigation.experimental.active_vln.reference_active_vln_skill import (
    HISTORY_ADAPTED_PARTIAL,
    HISTORY_ADAPTED_ZERO,
    HISTORY_ORIGINAL,
    ReferenceActiveVlnSkill,
)


def _root() -> Path:
    for parent in [Path(__file__).resolve(), *Path(__file__).resolve().parents]:
        if (parent / "artifacts" / "vln_m3").is_dir():
            return parent
    raise RuntimeError("root not found")


ROOT = _root()
EVIDENCE = ROOT / "artifacts/vln_m3/m3_04e_task30_closed_loop"
MAP = EVIDENCE / "runs/run_01/isaac/map/collision_map_1.npz"
OBS0 = EVIDENCE / "observations/obs_001.png"
OBS1 = EVIDENCE / "observations/blocked_02.png"


class FakeRuntime:
    def __init__(self, captures: list[Path] | None = None) -> None:
        yaw = math.radians(175.4597)
        self.pose = {"x": 1.9108590863137134,
                     "y": 2.091354079448702, "yaw_rad": yaw}
        self.captures = list(captures or [OBS0, OBS1, OBS0, OBS1,
                                          OBS0, OBS1, OBS0, OBS1])
        self.index = 0
        self.stopped = False

    def reset(self, initial_pose=None):
        if initial_pose:
            self.pose = dict(initial_pose)
        self.index = 0
        self.stopped = False
        return dict(self.pose)

    def get_pose(self):
        return dict(self.pose)

    def set_pose(self, x, y, yaw):
        self.pose = {"x": float(x), "y": float(y), "yaw_rad": float(yaw)}
        return dict(self.pose)

    def capture(self):
        path = self.captures[min(self.index, len(self.captures) - 1)]
        self.index += 1
        raw = path.read_bytes()
        return {"capture_id": f"fake-cap-{self.index}",
                "sha256": hashlib.sha256(raw).hexdigest(), "path": str(path),
                "pose": dict(self.pose), "width": 256, "height": 256}

    def stop_reference(self):
        self.stopped = True
        return {"stop_requested": True,
                "stop_ack": {"status": "reference_stop_recorded"},
                "measured_rest": "NOT_APPLICABLE",
                "physical_success": False}


def _episode(tmp_path: Path) -> Path:
    yaw = math.radians(175.4597)
    path = tmp_path / "episode.json"
    path.write_text(json.dumps({
        "episode_id": "fixture-6_1",
        "instruction": "Walk forward and turn left.",
        "start_position": [1.9108590863137134, 2.091354079448702, 0.0],
        "start_orientation_wxyz": [math.cos(yaw / 2), 0.0, 0.0,
                                   math.sin(yaw / 2)],
        "goal": [1.41, 2.13, 0.0],
        "success_radius_m": 3.0,
    }))
    return path


def _manifest(tmp_path: Path) -> Path:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({
        "expected_source_sha256": "a" * 64,
        "actual_converted_sha256": "b" * 64,
        "served_model": "task30_step500",
        "model_path": "/not/used",
    }))
    return path


def _policy(tmp_path: Path, responses: list[str] | None = None) -> Path:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"responses": responses or [
        "move forward 25cm, turn left 15 degrees, move forward 25cm",
        "move forward 25cm, stop",
    ]}))
    return path


_CREATED_SKILLS: list[ReferenceActiveVlnSkill] = []


@pytest.fixture(autouse=True)
def _stop_created_skills():
    yield
    while _CREATED_SKILLS:
        skill = _CREATED_SKILLS.pop()
        try:
            skill.stop()
        except Exception:
            pass


def _skill(tmp_path: Path, *, max_requests: int = 12,
           max_primitives: int = 45,
           responses: list[str] | None = None
           ) -> tuple[ReferenceActiveVlnSkill, FakeRuntime]:
    episode = _episode(tmp_path)
    manifest = _manifest(tmp_path)
    policy = _policy(tmp_path, responses)
    skill = ReferenceActiveVlnSkill(
        episode_identity_path=str(episode),
        model_manifest_path=str(manifest),
        map_npz=str(MAP),
        policy_fixture_path=str(policy),
        base_url="http://127.0.0.1:8004/v1",
        model="task30_step500",
        run_id="fixture-run",
        max_requests=max_requests,
        max_primitives=max_primitives,
        episode_timeout_s=900.0,
        trace_dir=str(tmp_path / "trace"),
    )
    image_a = tmp_path / "capture_a.png"
    image_b = tmp_path / "capture_b.png"
    shutil.copyfile(OBS0, image_a)
    shutil.copyfile(OBS1, image_b)
    runtime = FakeRuntime([image_a, image_b, image_a, image_b,
                           image_a, image_b, image_a, image_b])
    skill.runtime = runtime
    skill._load_map()
    skill._policy_fixture = list(json.loads(policy.read_text())["responses"])
    _CREATED_SKILLS.append(skill)
    return skill, runtime


def _auth(decision: dict[str, Any]) -> dict[str, Any]:
    return {
        "authorization_id": "test-auth",
        "task_id": decision["task_id"],
        "run_id": decision["run_id"],
        "action_chunk_id": decision["action_chunk_id"],
        "observation_id": decision["observation_id"],
        "map_revision": decision["map_revision"],
        "turn_id": decision["turn_id"],
    }


def test_one_episode_one_infer_one_chunk_and_new_capture(tmp_path: Path) -> None:
    skill, runtime = _skill(tmp_path)
    created = skill.create_episode("Walk forward and turn left.")
    assert created["status"] == "CREATED"
    task_id = created["task_id"]
    observation = skill.get_observation(task_id)
    assert observation["observation_id"]
    assert observation["image_input_available"] is True
    assert observation["observation_path"]
    before = runtime.index
    decision = skill.infer_once(
        task_id, observation["observation_id"],
        observation["map_revision"])
    assert decision["status"] == "OK"
    assert decision["budget"]["used"] == 1
    assert runtime.index == before  # inference never moves/captures
    second_infer = skill.infer_once(
        task_id, observation["observation_id"],
        observation["map_revision"])
    assert second_infer["error"] == "decision_pending"
    execution = skill.execute_once(task_id, _auth(decision))
    assert execution["status"] == "BLOCKED"
    feedback = execution["feedback"]
    assert len(feedback["executed_actions"]) == 1
    assert feedback["blocked_action"]["action_index"] == 1
    assert feedback["partial_completion"] is True
    assert feedback["chunk_completed"] is False
    assert feedback["physical_success"] is False
    new_observation = execution["new_observation"]
    assert new_observation["observation_id"] != observation["observation_id"]
    assert Path(new_observation["observation_path"]).is_file()
    raw = Path(new_observation["observation_path"]).read_bytes()
    assert new_observation["observation_sha256"] == hashlib.sha256(
        raw).hexdigest()
    # One decision is consumed exactly once.
    replay = skill.execute_once(task_id, _auth(decision))
    assert replay["error"] == "no_pending_decision"
    status = skill.get_session_status(task_id)
    assert status["observations"] == 2
    assert status["adapted_responses"] == 1
    assert status["raw_policy_history"] == 1
    assert status["execution_history"] == 1
    assert status["policy_context_history"] == 1
    assert status["primitive_actions"] == 1
    assert status["base_action_equivalents"] == 1
    # A second start is refused even after stop: restart is not a reset.
    skill.stop_episode(task_id, "TEST_STOP")
    again = skill.create_episode("Walk forward and turn left.")
    assert again["error"] == "episode_already_created"


def test_wrong_authorization_is_rejected_without_motion(tmp_path: Path) -> None:
    skill, runtime = _skill(tmp_path)
    created = skill.create_episode("Walk forward and turn left.")
    task_id = created["task_id"]
    observation = skill.get_observation(task_id)
    decision = skill.infer_once(
        task_id, observation["observation_id"], observation["map_revision"])
    bad = _auth(decision)
    bad["action_chunk_id"] = "wrong"
    result = skill.execute_once(task_id, bad)
    assert result["error"].startswith("authorization_mismatch")
    assert runtime.index == 1  # only the initial capture
    good = skill.execute_once(task_id, _auth(decision))
    assert good["status"] == "BLOCKED"
    assert good["feedback"]["executed_actions"]


def test_partial_and_zero_motion_history_are_explicit(tmp_path: Path) -> None:
    skill, _ = _skill(tmp_path)
    created = skill.create_episode("Walk forward and turn left.")
    task_id = created["task_id"]
    observation = skill.get_observation(task_id)
    decision = skill.infer_once(
        task_id, observation["observation_id"], observation["map_revision"])
    execution = skill.execute_once(task_id, _auth(decision))
    feedback = execution["feedback"]
    session = skill._sessions[task_id]
    assert feedback["adapted_history_mode"] == HISTORY_ADAPTED_PARTIAL
    adapted = session.adapted_responses[-1]
    assert "Executed prefix:" in adapted
    assert "BLOCKED / NOT EXECUTED:" in adapted
    assert "EXPERIMENTAL_AGENT_ASSISTED_CONTEXT" in adapted
    assert adapted != decision["raw_response"]
    # A fully completed chunk keeps the original task30 raw response.
    assert session.raw_policy_history[0] == decision["raw_response"]
    # Zero-motion text is explicit and never claims completion.
    zero = {
        "execution_status": "BLOCKED",
        "chunk_completed": False,
        "executed_actions": [],
        "blocked_action": {"action": {"action_id": 1,
                                      "action_type": "forward",
                                      "magnitude": 25.0, "unit": "cm"},
                           "reason": "collision"},
        "skipped_actions": [],
    }
    text, mode = skill._adapted_response("move forward 25cm", zero)
    assert mode == HISTORY_ADAPTED_ZERO
    assert "No motion action was produced" in text
    assert "BLOCKED / NOT EXECUTED" in text
    assert text != "move forward 25cm"


def test_complete_chunk_keeps_original_history(tmp_path: Path) -> None:
    skill, _ = _skill(tmp_path, responses=["move forward 25cm, stop"])
    created = skill.create_episode("Walk forward.")
    task_id = created["task_id"]
    observation = skill.get_observation(task_id)
    decision = skill.infer_once(
        task_id, observation["observation_id"], observation["map_revision"])
    execution = skill.execute_once(task_id, _auth(decision))
    feedback = execution["feedback"]
    session = skill._sessions[task_id]
    assert feedback["execution_status"] in ("COMPLETED", "STOPPED")
    assert feedback["chunk_completed"] is True
    assert feedback["adapted_history_mode"] == HISTORY_ORIGINAL
    assert session.adapted_responses[-1] == decision["raw_response"]


def test_unreadable_observation_blocks_inference(tmp_path: Path) -> None:
    skill, _ = _skill(tmp_path)
    created = skill.create_episode("Walk forward.")
    task_id = created["task_id"]
    session = skill._sessions[task_id]
    Path(session.current_observation_path).unlink()
    result = skill.infer_once(
        task_id, session.current_observation_id or "",
        skill._map_revision)
    assert result["error"] == "observation_unusable"
    assert session.budget.snapshot()["used"] == 0


def test_episode_primitive_budget_fails_closed(tmp_path: Path) -> None:
    skill, runtime = _skill(tmp_path, max_primitives=1)
    created = skill.create_episode("Walk forward.")
    task_id = created["task_id"]
    observation = skill.get_observation(task_id)
    decision = skill.infer_once(
        task_id, observation["observation_id"], observation["map_revision"])
    execution = skill.execute_once(task_id, _auth(decision))
    assert execution["status"] == "BLOCKED"
    assert execution["feedback"]["error"] == "episode_primitive_budget_exceeded"
    assert execution["feedback"]["executed_actions"] == []
    assert runtime.index == 1  # no motion and no new capture


def test_deadline_and_emergency_cancel_fail_closed(tmp_path: Path) -> None:
    skill, _ = _skill(tmp_path)
    created = skill.create_episode("Walk forward.")
    task_id = created["task_id"]
    session = skill._sessions[task_id]
    session.deadline_monotonic = time.monotonic() - 1.0
    assert skill.infer_once(task_id, session.current_observation_id or "",
                            skill._map_revision)["error"] == \
        "episode_deadline_exceeded"
    session.deadline_monotonic = 10**18
    skill.request_emergency_cancel()
    assert skill.infer_once(task_id, session.current_observation_id or "",
                            skill._map_revision)["error"] == \
        "emergency_cancel"


def test_recovery_subgoal_rejects_coordinates_and_numeric_motion(
        tmp_path: Path) -> None:
    skill, _ = _skill(tmp_path)
    created = skill.create_episode("Walk forward.")
    task_id = created["task_id"]
    for bad in ("go to x=1.2 y=2.0", "move forward 25cm", "speed 0.3 m/s"):
        result = skill.recover_observation(task_id, bad)
        assert result["error"].startswith("recovery_subgoal_")


def test_map_identity_is_exposed(tmp_path: Path) -> None:
    skill, _ = _skill(tmp_path)
    created = skill.create_episode("Walk forward.")
    identity = created["map_identity"]
    assert identity["map_npz_sha256"] == hashlib.sha256(
        MAP.read_bytes()).hexdigest()
    assert identity["map_meta_hash"] == (
        "43509710c0c793b48a8c32bc23479cf7e9b93cf3c3e5e032f5b4ea4d4a96bac0")
    assert Path(identity["map_npz"]).is_file()


def test_no_low_level_skill_is_public() -> None:
    for name in ("infer_once", "execute_once", "create_episode",
                 "recover_observation", "verify_goal", "stop_episode"):
        method = getattr(ReferenceActiveVlnSkill, name)
        assert not getattr(method, "__skill__", False)
