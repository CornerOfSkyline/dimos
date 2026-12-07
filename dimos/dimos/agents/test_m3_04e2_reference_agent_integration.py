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

"""Native DimOS Agent + MCP + Reference ActiveVLN offline integration test.

The Agent is the real Agent module with its real MCP tool loop; only the
Agent LLM is the existing MockModel fixture (no provider request).  The
tools are the real Reference ActiveVLN Skill / Supervisor Skill modules.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, ToolMessage
import pytest

from dimos.agents.agent import Agent
from dimos.agents.mcp.mcp_server import McpServer
from dimos.agents.testing.agent_test_runner import AgentTestRunner
from dimos.core.coordination.blueprints import autoconnect
from dimos.core.coordination.module_coordinator import ModuleCoordinator
from dimos.core.global_config import global_config
from dimos.core.transport import pZenohTransport
from dimos.navigation.experimental.active_vln.reference_navigation_task_supervisor_skill import (
    reference_navigation_task_supervisor_skill,
)
from dimos.navigation.experimental.active_vln.reference_active_vln_skill import (
    ReferenceActiveVlnSkill,
)
from dimos.navigation.experimental.active_vln.reference_runtime import (
    ReferenceVlnRuntime,
)
from dimos.navigation.experimental.active_vln.reference_vln_agent_prompt import (
    REFERENCE_VLN_AGENT_SYSTEM_PROMPT,
)

INSTRUCTION = ("Walk forward through the doorway and turn slightly left; "
               "stop at the couch.")


def _root() -> Path:
    for parent in [Path(__file__).resolve(), *Path(__file__).resolve().parents]:
        if (parent / "artifacts" / "vln_m3").is_dir():
            return parent
    raise RuntimeError("repo root not found")


ROOT = _root()
EVIDENCE = ROOT / "artifacts/vln_m3/m3_04e_task30_closed_loop"
MAP = EVIDENCE / "runs/run_01/isaac/map/collision_map_1.npz"
OBS0 = EVIDENCE / "observations/obs_001.png"
OBS1 = EVIDENCE / "observations/blocked_02.png"


def _fixtures(tmp_path: Path) -> dict[str, Path]:
    yaw = math.radians(175.4597)
    episode = tmp_path / "episode.json"
    episode.write_text(json.dumps({
        "episode_id": "native-agent-fixture",
        "instruction": INSTRUCTION,
        "start_position": [1.9108590863137134, 2.091354079448702, 0.0],
        "start_orientation_wxyz": [math.cos(yaw / 2), 0.0, 0.0,
                                   math.sin(yaw / 2)],
        "goal": [1.41, 2.13, 0.0],
        "success_radius_m": 3.0,
    }))
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({
        "expected_source_sha256": "a" * 64,
        "actual_converted_sha256": "b" * 64,
        "served_model": "task30_step500",
        "model_path": "/not/used",
    }))
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"responses": [
        "move forward 25cm, turn left 15 degrees, move forward 25cm",
        "move forward 25cm, stop",
    ]}))
    runtime = tmp_path / "runtime.json"
    runtime.write_text(json.dumps({
        "initial_pose": {"x": 1.9108590863137134,
                         "y": 2.091354079448702,
                         "yaw_rad": yaw},
        "captures": [str(OBS0), str(OBS1), str(OBS0), str(OBS1)],
    }))
    return {"episode": episode, "manifest": manifest,
            "policy": policy, "runtime": runtime}


def test_native_agent_tool_loop_blocked_recovery_and_verification(
        mcp_port: int, tmp_path: Path) -> None:
    paths = _fixtures(tmp_path)
    blueprints = [
        ReferenceVlnRuntime.blueprint(
            offline_fixture=str(paths["runtime"]),
            map_npz=str(MAP),
            episode_identity_path=str(paths["episode"]),
        ),
        ReferenceActiveVlnSkill.blueprint(
            episode_identity_path=str(paths["episode"]),
            model_manifest_path=str(paths["manifest"]),
            map_npz=str(MAP),
            policy_fixture_path=str(paths["policy"]),
            base_url="http://127.0.0.1:8004/v1",
            model="task30_step500",
            max_requests=12,
            max_primitives=45,
        ),
        reference_navigation_task_supervisor_skill,
    ]
    history: list[Any] = []
    agent_transport = pZenohTransport("dimos/agent")
    finished_transport = pZenohTransport("dimos/finished")
    finished = __import__("threading").Event()
    unsubs = [
        agent_transport.subscribe(history.append),
        finished_transport.subscribe(lambda _: finished.set()),
    ]
    blueprint = autoconnect(
        *blueprints,
        McpServer.blueprint(port=mcp_port),
        Agent.blueprint(
            model_fixture=str(
                Path(__file__).parent / "fixtures/m3_04e2_reference_agent.json"),
            system_prompt=REFERENCE_VLN_AGENT_SYSTEM_PROMPT,
        ),
        AgentTestRunner.blueprint(
            messages=[HumanMessage(content=INSTRUCTION)]),
    )
    global_config.update(viewer="none", transport="zenoh")
    coordinator = ModuleCoordinator.build(blueprint)
    try:
        assert finished.wait(60), "native Agent/MCP turn did not finish"
    finally:
        coordinator.stop()
        for unsub in unsubs:
            unsub()
        agent_transport.stop()
        finished_transport.stop()
    tool_text = "\n".join(
        str(message.content) for message in history
        if isinstance(message, ToolMessage))
    assert "RECOVERING" in tool_text
    assert "BLOCKED" in tool_text or "PARTIAL_COMPLETED" in tool_text
    assert "STOPPED" in tool_text
    assert '"verified": true' in tool_text or '"verified":true' in tool_text
    assert "REPORT_SUCCESS" in tool_text
    assert "physical_success" in tool_text
    # No physical skill or low-level motion tool was exposed/called.
    assert "tele_cmd_vel" not in tool_text
    assert '"tool": "active_vln"' not in tool_text
    assert "reference_vln_execute" not in tool_text
    assert "report_navigation_event" not in tool_text
    final = [message for message in history
             if message.__class__.__name__ == "AIMessage"
             and not getattr(message, "tool_calls", None)]
    assert final
    assert "reference goal" in str(final[-1].content).lower()