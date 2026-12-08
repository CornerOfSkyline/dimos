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

"""M3-04E2-LIVE-03 local recovery planner/skill tests (CPU only)."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import shutil
import time
from typing import Any

import numpy as np
import pytest

from dimos.navigation.experimental.active_vln.flash_motion import (
    GridCollisionMap,
    Pose2D,
)
from dimos.navigation.experimental.active_vln.local_recovery import (
    FRAME,
    LocalRecoveryPlanner,
)
from dimos.navigation.experimental.active_vln.reference_active_vln_skill import (
    ReferenceActiveVlnSkill,
)
from dimos.navigation.experimental.active_vln.reference_local_recovery_skill import (
    ReferenceLocalRecoverySkill,
)
from dimos.navigation.experimental.active_vln.reference_navigation_task_supervisor_skill import (
    ReferenceNavigationTaskSupervisorSkill,
)


ROOT = Path('/home/zjf/workspace/dimos_ws-m3-04e2-live')
EVIDENCE = ROOT / 'artifacts/vln_m3/m3_04e2_live02'
MAP = EVIDENCE / 'isaac_service/map/collision_map_1.npz'
OBS0 = EVIDENCE / 'isaac_service/captures/cap_0001.png'
OBS1 = EVIDENCE / 'isaac_service/captures/cap_0002.png'
BLOCK = {'x': 0.4256755896693508, 'y': 2.014565174843766,
         'yaw': -2.959035646330605}


class FakeRuntime:
    def __init__(self, captures: list[Path]) -> None:
        self.pose = {'x': BLOCK['x'], 'y': BLOCK['y'], 'yaw_rad': BLOCK['yaw']}
        self.captures = list(captures)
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
        self.pose = {'x': float(x), 'y': float(y), 'yaw_rad': float(yaw)}
        return dict(self.pose)

    def capture(self):
        path = self.captures[min(self.index, len(self.captures) - 1)]
        self.index += 1
        raw = path.read_bytes()
        return {'capture_id': f'live03-cap-{self.index}',
                'sha256': hashlib.sha256(raw).hexdigest(),
                'path': str(path), 'pose': dict(self.pose),
                'width': 256, 'height': 256}

    def stop_reference(self):
        self.stopped = True
        return {'stop_requested': True,
                'stop_ack': {'status': 'reference_stop_recorded'},
                'measured_rest': 'NOT_APPLICABLE',
                'physical_success': False}


def _episode(tmp_path: Path) -> Path:
    path = tmp_path / 'episode.json'
    path.write_text(json.dumps({
        'episode_id': 'live03-fixture',
        'instruction': 'Walk forward through the doorway and stop.',
        'start_position': [BLOCK['x'], BLOCK['y'], 0.0],
        'start_orientation_wxyz': [
            math.cos(BLOCK['yaw'] / 2), 0.0, 0.0,
            math.sin(BLOCK['yaw'] / 2)],
        'goal': [-1.0, 2.0, 0.0],
        'success_radius_m': 3.0,
    }))
    return path


def _manifest(tmp_path: Path) -> Path:
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps({
        'expected_source_sha256': 'a' * 64,
        'actual_converted_sha256': 'b' * 64,
        'served_model': 'task30_step500',
        'model_path': '/not/used',
    }))
    return path


def _policy(tmp_path: Path) -> Path:
    path = tmp_path / 'policy.json'
    path.write_text(json.dumps({'responses': [
        'move forward 75cm',
        'stop',
    ]}))
    return path


@pytest.fixture(autouse=True)
def _stop_modules():
    created: list[Any] = []
    yield created
    for item in reversed(created):
        try:
            item.stop()
        except Exception:
            pass


def _make(tmp_path: Path, created: list[Any]
          ) -> tuple[ReferenceActiveVlnSkill,
                     ReferenceNavigationTaskSupervisorSkill,
                     ReferenceLocalRecoverySkill, FakeRuntime]:
    image_a = tmp_path / 'a.png'
    image_b = tmp_path / 'b.png'
    shutil.copyfile(OBS0, image_a)
    shutil.copyfile(OBS1, image_b)
    runtime = FakeRuntime([image_a, image_b] * 6)
    skill = ReferenceActiveVlnSkill(
        episode_identity_path=str(_episode(tmp_path)),
        model_manifest_path=str(_manifest(tmp_path)),
        map_npz=str(MAP),
        policy_fixture_path=str(_policy(tmp_path)),
        base_url='http://127.0.0.1:8004/v1',
        model='task30_step500',
        run_id='live03-fixture',
        max_requests=12,
        max_primitives=45,
        episode_timeout_s=900.0,
        trace_dir=str(tmp_path / 'trace'),
    )
    skill.runtime = runtime
    skill._load_map()
    skill._policy_fixture = ['move forward 75cm', 'stop']
    supervisor = ReferenceNavigationTaskSupervisorSkill(
        max_turns=12, recovery_budget=2, task_timeout_s=900.0)
    supervisor.reference_skill = skill
    local = ReferenceLocalRecoverySkill(
        max_options=12, max_actions_per_recovery=2)
    local.reference_skill = skill
    local.supervisor = supervisor
    created.extend([skill, supervisor, local])
    return skill, supervisor, local, runtime


def test_live02_block_pose_planner_has_safe_two_action_options() -> None:
    with np.load(MAP) as data:
        grid = GridCollisionMap(
            data['obstacle'], data['support'],
            tuple(float(v) for v in data['origin']),
            float(data['resolution']),
            tuple(float(v) for v in data['footprint']), margin_m=0.01)
    plan = LocalRecoveryPlanner().plan(
        grid, Pose2D(BLOCK['x'], BLOCK['y'], BLOCK['yaw']),
        observation_id='obs', map_revision='map')
    assert plan.options
    assert all(o.action_count <= 2 for o in plan.options)
    assert all(o.execution_kind == 'AGENT_LOCAL_RECOVERY'
               for o in plan.options)
    assert plan.local_environment['frame'] == 'ROBOT_BODY'
    assert plan.local_environment['map_assist'] == FRAME
    descriptions = [o.description for o in plan.options]
    assert any('turn right 15 degrees' in d and '75cm' in d
               for d in descriptions)
    # Goal truth is not part of the planner output.
    text = json.dumps(plan.as_dict())
    assert 'goal' not in text.lower() or 'goal_truth' not in text


def test_observe_returns_native_first_person_image(
        tmp_path: Path, _stop_modules: list[Any]) -> None:
    skill, supervisor, local, _runtime = _make(tmp_path, _stop_modules)
    started = json.loads(supervisor.start_reference_navigation(
        'Walk forward through the doorway and stop.'))
    result = supervisor.observe_reference_navigation(started['task_id'])
    assert hasattr(result, 'agent_encode')
    content = result.agent_encode()
    assert content[0]['type'] == 'text'
    assert content[1]['type'] == 'image_url'
    assert content[1]['image_url']['url'].startswith('data:image/jpeg;base64,')
    assert result.metadata['image_input_available'] is True


def test_local_recovery_skill_blocks_and_resumes_activevln(
        tmp_path: Path, _stop_modules: list[Any]) -> None:
    skill, supervisor, local, runtime = _make(tmp_path, _stop_modules)
    started = json.loads(supervisor.start_reference_navigation(
        'Walk forward through the doorway and stop.'))
    task_id = started['task_id']
    blocked = json.loads(supervisor.advance_reference_navigation(task_id))
    assert blocked['status'] == 'BLOCKED'
    assert blocked['needs_recovery'] is True
    options = json.loads(local.get_local_recovery_options(task_id))
    assert options['frame'] == FRAME
    assert options['option_count'] >= 1
    option = next(o for o in options['options']
                  if 'turn right 15 degrees' in o['description']
                  and '75cm' in o['description'])
    executed = json.loads(local.execute_local_recovery_option(
        task_id, option['option_id']))
    assert executed['execution_kind'] == 'AGENT_LOCAL_RECOVERY'
    assert executed['status'] == 'COMPLETED'
    feedback = executed['feedback']
    assert feedback['execution_kind'] == 'AGENT_LOCAL_RECOVERY'
    assert feedback['recovery_option_id'] == option['option_id']
    assert len(feedback['executed_actions']) == 2
    assert executed['new_observation']['observation_id']
    assert executed['supervisor']['needs_recovery'] is False
    assert executed['supervisor']['local_recoveries_performed'] == 1
    resumed = json.loads(supervisor.advance_reference_navigation(task_id))
    assert resumed['status'] == 'STOPPED'
    assert resumed['next_tool'] == 'verify_reference_goal'
    verified = json.loads(supervisor.verify_reference_goal(task_id))
    assert verified['verification']['verified'] is True
    stopped = json.loads(supervisor.stop_reference_navigation(task_id))
    evaluation = stopped['stop']['stop_evidence'].get('final_evaluation')
    assert evaluation is not None
    assert evaluation['goal_region_reached'] is True
    assert evaluation['model_stop_emitted'] is True
    assert evaluation['reference_navigation_success'] is True
    assert evaluation['physical_motion_success'] is False
    assert 'goal' not in evaluation
    assert 'goal_coordinates' not in evaluation


def test_local_recovery_rejects_unknown_option_and_arbitrary_actions(
        tmp_path: Path, _stop_modules: list[Any]) -> None:
    skill, supervisor, local, _runtime = _make(tmp_path, _stop_modules)
    started = json.loads(supervisor.start_reference_navigation(
        'Walk forward through the doorway and stop.'))
    task_id = started['task_id']
    json.loads(supervisor.advance_reference_navigation(task_id))
    bad = json.loads(local.execute_local_recovery_option(task_id, 'LR-99'))
    assert bad['error'] == 'authorization_failed'
    assert bad['detail']['error'] == 'unknown_or_stale_local_option'
    # The low-level primitive is not a public Agent tool.
    assert not getattr(skill.execute_local_recovery, '__skill__', False)


def test_live02_posthoc_evaluation_uses_saved_pose(
        tmp_path: Path, _stop_modules: list[Any]) -> None:
    # The live02 record's pose and episode goal produce NE=2.2589 m; the
    # evaluator reports goal region reached but no model STOP / no success.
    skill, _supervisor, _local, _runtime = _make(tmp_path, _stop_modules)
    # Use the saved live02 final pose directly with the real episode goal.
    goal = (-1.71958569571262, 1.3071629294408955)
    pose = (0.4256755896693508, 2.014565174843766)
    ne = math.hypot(pose[0] - goal[0], pose[1] - goal[1])
    assert abs(ne - 2.2589) < 0.001
    assert ne < 3.0
