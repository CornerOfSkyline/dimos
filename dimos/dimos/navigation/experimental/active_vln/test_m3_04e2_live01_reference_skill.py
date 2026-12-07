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

"""CPU-only tests for the Reference ActiveVLN Skill (M3-04E2-LIVE-01)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterator

import pytest

from dimos.navigation.experimental.active_vln.reference_active_vln_skill import (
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
OBS0 = EVIDENCE / "observations/obs_000.png"
OBS1 = EVIDENCE / "observations/obs_001.png"


class FakeRuntime:
    def __init__(self) -> None:
        self.pose = {"x": 1.9108590863137134,
                     "y": 2.091354079448702,
                     "yaw_rad": math.radians(175.4597)}
        self.captures = [OBS0, OBS1, OBS0, OBS1, OBS0, OBS1]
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
        return {"capture_id": f"fake-cap-{self.index}",
                "sha256": f"sha-{self.index}", "path": str(path),
                "pose": dict(self.pose)}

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


def _policy(tmp_path: Path) -> Path:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"responses": [
        "move forward 25cm, turn left 15 degrees, move forward 25cm",
        "move forward 25cm, stop",
    ]}))
    return path


def _new_skill(tmp_path: Path, *, max_requests: int = 12
               ) -> tuple[ReferenceActiveVlnSkill, FakeRuntime]:
    episode = _episode(tmp_path)
    manifest = _manifest(tmp_path)
    policy = _policy(tmp_path)
    skill = ReferenceActiveVlnSkill(
        episode_identity_path=str(episode),
        model_manifest_path=str(manifest),
        map_npz=str(MAP),
        policy_fixture_path=str(policy),
        base_url="http://127.0.0.1:8004/v1",
        model="task30_step500",
        max_requests=max_requests,
        max_primitives=45,
    )
    runtime = FakeRuntime()
    skill.runtime = runtime
    skill._load_map()
    skill._policy_fixture = list(json.loads(policy.read_text())["responses"])
    return skill, runtime


@pytest.fixture
def make_skill(tmp_path: Path) -> Iterator[Any]:
    created: list[ReferenceActiveVlnSkill] = []

    def factory(*, max_requests: int = 12
                ) -> tuple[ReferenceActiveVlnSkill, FakeRuntime]:
        skill, runtime = _new_skill(tmp_path, max_requests=max_requests)
        created.append(skill)
        return skill, runtime

    yield factory
    for skill in created:
        try:
            skill.stop()
        except Exception:
            pass


def test_reference_skill_one_infer_one_chunk_and_blocked_prefix(
        make_skill: Any) -> None:
    skill, runtime = make_skill()
    created = json.loads(skill.create_reference_navigation_task(
        "Walk forward and turn left."))
    assert created["status"] == "CREATED"
    task_id = created["task_id"]
    infer1 = json.loads(skill.reference_vln_infer(task_id))
    assert infer1["status"] == "OK"
    assert infer1["actions"] == [
        {"action_id": 1, "action_type": "forward",
         "magnitude": 25.0, "unit": "cm"},
        {"action_id": 2, "action_type": "left",
         "magnitude": 15.0, "unit": "deg"},
        {"action_id": 1, "action_type": "forward",
         "magnitude": 25.0, "unit": "cm"},
    ]
    assert infer1["budget"]["used"] == 1
    executed = json.loads(skill.reference_vln_execute(task_id))
    assert executed["status"] == "BLOCKED"
    feedback = executed["feedback"]
    assert len(feedback["executed_actions"]) == 1
    assert feedback["blocked_action"]["action_index"] == 1
    assert len(feedback["skipped_actions"]) == 1
    assert feedback["physical_success"] is False
    assert feedback["partial_completion"] is True
    assert feedback["chunk_completed"] is False
    replay = json.loads(skill.reference_vln_execute(task_id))
    assert "error" in replay
    infer2 = json.loads(skill.reference_vln_infer(task_id))
    assert infer2["status"] == "OK"
    assert infer2["budget"]["used"] == 2
    stopped = json.loads(skill.reference_vln_execute(task_id))
    assert stopped["status"] == "STOPPED"
    assert stopped["feedback"]["physical_success"] is False
    verification = json.loads(skill.reference_vln_verify_goal(task_id))
    assert verification["verified"] is True
    assert verification["reference_goal_reached"] is True
    assert verification["verifier_id"] == "reference_goal_geometry_v1"
    stop = json.loads(skill.stop_reference_vln(task_id))
    assert stop["measured_rest"] == "NOT_APPLICABLE"
    assert stop["physical_success"] is False


def test_activevln_budget_is_independent_and_hard(make_skill: Any) -> None:
    skill, _ = make_skill(max_requests=1)
    created = json.loads(skill.create_reference_navigation_task(
        "Walk forward."))
    task_id = created["task_id"]
    assert json.loads(skill.reference_vln_infer(task_id))["status"] == "OK"
    json.loads(skill.reference_vln_execute(task_id))
    second = json.loads(skill.reference_vln_infer(task_id))
    assert second["error"] == "activevln_budget_exhausted"
    assert second["budget"]["used"] == 1


def test_skill_does_not_auto_loop_or_claim_physical_success(
        make_skill: Any) -> None:
    skill, runtime = make_skill()
    created = json.loads(skill.create_reference_navigation_task(
        "Walk forward and turn left."))
    task_id = created["task_id"]
    assert skill.reference_vln_infer(task_id)
    status = json.loads(skill.get_reference_navigation_status(task_id))
    assert status["primitive_actions"] == 0
    assert status["physical_success"] is False
    assert runtime.index == 1  # only the initial capture; infer did not move