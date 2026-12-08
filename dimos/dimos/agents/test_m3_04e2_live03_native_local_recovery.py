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

"""Native Agent/MCP test for the LIVE-03 local recovery multi-Skill path."""

from __future__ import annotations

import json
import math
from pathlib import Path
import threading
from typing import Any

from langchain_core.messages import HumanMessage, ToolMessage
from dimos.agents.agent import Agent
from dimos.agents.mcp.mcp_server import McpServer
from dimos.agents.testing.agent_test_runner import AgentTestRunner
from dimos.core.coordination.blueprints import autoconnect
from dimos.core.coordination.module_coordinator import ModuleCoordinator
from dimos.core.global_config import global_config
from dimos.core.transport import pZenohTransport
from dimos.navigation.experimental.active_vln.reference_active_vln_skill import (
    ReferenceActiveVlnSkill,
)
from dimos.navigation.experimental.active_vln.reference_local_recovery_skill import (
    ReferenceLocalRecoverySkill,
)
from dimos.navigation.experimental.active_vln.reference_navigation_task_supervisor_skill import (
    ReferenceNavigationTaskSupervisorSkill,
)
from dimos.navigation.experimental.active_vln.reference_runtime import (
    ReferenceVlnRuntime,
)
from dimos.navigation.experimental.active_vln.reference_vln_agent_prompt import (
    REFERENCE_VLN_AGENT_SYSTEM_PROMPT,
)

ROOT = Path('/home/zjf/workspace/dimos_ws-m3-04e2-live')
EVIDENCE = ROOT / 'artifacts/vln_m3/m3_04e2_live02'
MAP = EVIDENCE / 'isaac_service/map/collision_map_1.npz'
IMG0 = EVIDENCE / 'isaac_service/captures/cap_0001.png'
IMG1 = EVIDENCE / 'isaac_service/captures/cap_0002.png'
BLOCK = {'x': 0.4256755896693508, 'y': 2.014565174843766,
         'yaw': -2.959035646330605}


def _fixtures(tmp_path: Path) -> dict[str, Path]:
    episode = tmp_path / 'episode.json'
    episode.write_text(json.dumps({
        'episode_id': 'live03-native',
        'instruction': 'Walk forward through the doorway and stop.',
        'start_position': [BLOCK['x'], BLOCK['y'], 0.0],
        'start_orientation_wxyz': [
            math.cos(BLOCK['yaw'] / 2), 0.0, 0.0,
            math.sin(BLOCK['yaw'] / 2)],
        'goal': [-1.0, 2.0, 0.0],
        'success_radius_m': 3.0,
    }))
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({
        'expected_source_sha256': 'a' * 64,
        'actual_converted_sha256': 'b' * 64,
        'served_model': 'task30_step500',
        'model_path': '/not/used',
    }))
    policy = tmp_path / 'policy.json'
    policy.write_text(json.dumps({'responses': [
        'move forward 75cm',
        'stop',
    ]}))
    runtime = tmp_path / 'runtime.json'
    runtime.write_text(json.dumps({
        'initial_pose': BLOCK,
        'captures': [str(IMG0), str(IMG1)] * 6,
    }))
    return {'episode': episode, 'manifest': manifest,
            'policy': policy, 'runtime': runtime}


def test_native_agent_selects_and_executes_local_recovery(
        mcp_port: int, tmp_path: Path) -> None:
    paths = _fixtures(tmp_path)
    blueprint = autoconnect(
        ReferenceVlnRuntime.blueprint(
            offline_fixture=str(paths['runtime']),
            map_npz=str(MAP),
            episode_identity_path=str(paths['episode'])),
        ReferenceActiveVlnSkill.blueprint(
            episode_identity_path=str(paths['episode']),
            model_manifest_path=str(paths['manifest']),
            map_npz=str(MAP),
            policy_fixture_path=str(paths['policy']),
            base_url='http://127.0.0.1:8004/v1',
            model='task30_step500',
            run_id='live03-native',
            max_requests=12,
            max_primitives=45,
            trace_dir=str(tmp_path / 'trace')),
        ReferenceNavigationTaskSupervisorSkill.blueprint(
            max_turns=12, recovery_budget=2, task_timeout_s=900.0),
        ReferenceLocalRecoverySkill.blueprint(
            max_options=12, max_actions_per_recovery=2),
        McpServer.blueprint(port=mcp_port),
        Agent.blueprint(
            model_fixture=str(Path(__file__).parent /
                              'fixtures/m3_04e2_live03_reference_agent.json'),
            system_prompt=REFERENCE_VLN_AGENT_SYSTEM_PROMPT),
        AgentTestRunner.blueprint(
            messages=[HumanMessage(content='Walk forward and stop.')]),
    ).global_config(n_workers=8)
    history: list[Any] = []
    agent_transport = pZenohTransport('dimos/agent')
    finished_transport = pZenohTransport('dimos/finished')
    finished = threading.Event()
    unsubs = [agent_transport.subscribe(history.append),
              finished_transport.subscribe(lambda _: finished.set())]
    global_config.update(viewer='none', transport='zenoh')
    coordinator = ModuleCoordinator.build(blueprint)
    try:
        assert finished.wait(90), 'native local recovery turn did not finish'
    finally:
        coordinator.stop()
        for unsub in unsubs:
            unsub()
        agent_transport.stop()
        finished_transport.stop()
    tool_text = '\n'.join(str(m.content) for m in history
                          if isinstance(m, ToolMessage))
    tool_names = [call['name'] for message in history
                  if message.__class__.__name__ == 'AIMessage'
                  for call in (getattr(message, 'tool_calls', None) or [])]
    assert 'get_local_recovery_options' in tool_names
    assert 'execute_local_recovery_option' in tool_names
    assert 'AGENT_LOCAL_RECOVERY' in tool_text
    assert 'LR-03' in tool_text
    assert 'REPORT_SUCCESS' in tool_text
    assert '"verified": true' in tool_text or '"verified":true' in tool_text
    assert 'physical_success' in tool_text
    final = [m for m in history
             if m.__class__.__name__ == 'AIMessage'
             and not getattr(m, 'tool_calls', None)]
    assert final
    assert 'local recovery' in str(final[-1].content).lower()
