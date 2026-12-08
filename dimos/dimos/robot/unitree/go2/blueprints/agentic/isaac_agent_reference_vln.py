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

"""Native DimOS Agent blueprint for Stage A reference VLN (M3-04E2-LIVE-02).

Composition:
* ReferenceVlnRuntime — kujiale pose/capture/color_image;
* ReferenceActiveVlnSkill — non-public RPC primitives (one infer / one chunk);
* ReferenceNavigationTaskSupervisorSkill — the only Agent-facing navigation
  tools, one-episode admission, authorization and independent verification;
* AgentLlmBudgetModule — per-run HTTP budget proxy in its own worker;
* McpServer — native tool discovery;
* Agent — native DimOS Agent, explicitly pointed at the proxy URL.

No IsaacGo2Connection, Native Backend, cmd_vel path or physical skill is in
this blueprint.  The Agent model config is explicit: it does not rely on a
worker-shared os.environ.
"""

from __future__ import annotations

import os
from pathlib import Path

from dimos.agents.agent import Agent
from dimos.agents.llm_budget_proxy import AgentLlmBudgetModule
from dimos.agents.mcp.mcp_server import McpServer
from dimos.core.coordination.blueprints import autoconnect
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

_ROOT = Path(__file__).resolve().parents[7]
_TASK30 = _ROOT / "artifacts/vln_m3/m3_04e_task30_closed_loop"
_OUT = Path(os.environ.get(
    "M3_04E2_LIVE02_OUT",
    str(_ROOT / "artifacts/vln_m3/m3_04e2_live02/live_run")))
_EPISODE = Path(os.environ.get(
    "M3_04E2_EPISODE", str(_TASK30 / "episode_identity.json")))
_MAP = Path(os.environ.get(
    "M3_04E2_MAP_NPZ",
    str(_TASK30 / "runs/run_01/isaac/map/collision_map_1.npz")))
_MODEL_MANIFEST = Path(os.environ.get(
    "M3_04E2_MODEL_MANIFEST",
    str(_TASK30 / "model_manifest/model_identity.json")))
_RUN_ID = os.environ.get("M3_04E2_RUN_ID", "m3-04e2-live02")
_BUDGET_PORT = int(os.environ.get("M3_04E2_BUDGET_PORT", "18080"))
_MCP_PORT = int(os.environ.get("M3_04E2_MCP_PORT", "9991"))
_AGENT_MODEL = os.environ.get("ANTHROPIC_MODEL",
                              "deepseek-V4.1-flash-1017")

isaac_agent_reference_vln = autoconnect(
    ReferenceVlnRuntime.blueprint(
        offline_fixture=None,
        socket_path=os.environ.get(
            "M3_04E2_REFERENCE_SOCKET",
            "/tmp/m3_04e2_live02_reference.sock"),
        map_npz=str(_MAP),
        episode_identity_path=str(_EPISODE),
    ),
    ReferenceActiveVlnSkill.blueprint(
        episode_identity_path=str(_EPISODE),
        model_manifest_path=str(_MODEL_MANIFEST),
        map_npz=str(_MAP),
        base_url="http://127.0.0.1:8004/v1",
        model="task30_step500",
        run_id=_RUN_ID,
        max_requests=12,
        max_primitives=45,
        episode_timeout_s=900.0,
        trace_dir=str(_OUT / "vln_trace"),
        emergency_stop_path=str(_OUT / "EMERGENCY_STOP"),
        vision_input_available=True,
    ),
    ReferenceNavigationTaskSupervisorSkill.blueprint(
        max_turns=12,
        recovery_budget=2,
        task_timeout_s=900.0,
    ),
    ReferenceLocalRecoverySkill.blueprint(
        max_options=12,
        max_actions_per_recovery=2,
    ),
    AgentLlmBudgetModule.blueprint(
        max_requests=24,
        listen_port=_BUDGET_PORT,
        upstream_base_url=os.environ.get("M3_04E2_AGENT_UPSTREAM", ""),
        upstream_api_key_env="ANTHROPIC_AUTH_TOKEN",
        run_id=_RUN_ID,
        log_path=str(_OUT / "agent_llm_proxy.jsonl"),
        ledger_path=str(_OUT / "agent_llm_budget.json"),
    ),
    McpServer.blueprint(port=_MCP_PORT),
    Agent.blueprint(
        model=f"openai:{_AGENT_MODEL}",
        system_prompt=REFERENCE_VLN_AGENT_SYSTEM_PROMPT,
        base_url=f"http://127.0.0.1:{_BUDGET_PORT}/v1",
        api_key="budget-proxy",
        max_retries=0,
        trace_dir=str(_OUT / "agent_llm_trace"),
    ),
).global_config(n_workers=9)
