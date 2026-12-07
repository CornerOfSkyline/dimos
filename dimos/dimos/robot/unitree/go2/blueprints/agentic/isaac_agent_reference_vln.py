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

"""Native DimOS Agent blueprint for Stage A reference VLN.

This is intentionally not the physical `unitree_go2_agentic_activevln`
blueprint: it contains no IsaacGo2Connection, no Native Backend, no
cmd_vel path and no physical ActiveVLN skill.  It composes a reference
runtime, the reference ActiveVLN Skill, the NavigationTaskSupervisor Skill,
the per-run Agent LLM budget proxy, McpServer and the native Agent.

The base blueprint stays importable without the web extra.  The cockpit
entry lives in `isaac_agent_reference_vln_cockpit.py`.
"""

from __future__ import annotations

import os
from pathlib import Path

from dimos.agents.agent import Agent
from dimos.agents.llm_budget_proxy import AgentLlmBudgetModule
from dimos.agents.mcp.mcp_server import McpServer
from dimos.core.coordination.blueprints import autoconnect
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

_ROOT = Path(__file__).resolve().parents[7]
_TASK30 = _ROOT / "artifacts/vln_m3/m3_04e_task30_closed_loop"
_EPISODE = _TASK30 / "episode_identity.json"
_MAP = _TASK30 / "runs/run_01/isaac/map/collision_map_1.npz"
_MODEL_MANIFEST = _TASK30 / "model_manifest/model_identity.json"
_AGENT_MODEL = os.environ.get("ANTHROPIC_MODEL",
                              "deepseek-V4.1-flash-1017")

# The default paths are overridable through the normal DimOS blueprint
# configuration (`--<module>.<field>`); no files are read at import time.
isaac_agent_reference_vln = autoconnect(
    ReferenceVlnRuntime.blueprint(
        offline_fixture=None,
        socket_path=os.environ.get("M3_04E2_REFERENCE_SOCKET",
                                   "/tmp/m3_04e2_reference.sock"),
        map_npz=str(_MAP),
        episode_identity_path=str(_EPISODE),
    ),
    ReferenceActiveVlnSkill.blueprint(
        episode_identity_path=str(_EPISODE),
        model_manifest_path=str(_MODEL_MANIFEST),
        map_npz=str(_MAP),
        base_url="http://127.0.0.1:8004/v1",
        model="task30_step500",
        max_requests=12,
        max_primitives=45,
        trace_dir="",
    ),
    reference_navigation_task_supervisor_skill,
    AgentLlmBudgetModule.blueprint(
        max_requests=24,
        upstream_base_url="",
        upstream_api_key_env="ANTHROPIC_AUTH_TOKEN",
        run_id="m3-04e2-reference-live01",
        log_path="",
    ),
    McpServer.blueprint(),
    Agent.blueprint(
        model=f"openai:{_AGENT_MODEL}",
        system_prompt=REFERENCE_VLN_AGENT_SYSTEM_PROMPT,
    ),
)