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

"""Native DimOS Agent + Observe + VLN + reference simulation.

This is the M3-05-NATIVE-VLN composition.  Unlike the M3-04E2 reference
stack it has no dedicated Supervisor, task scheduler or budget proxy: the
Agent uses the same native MCP skills as any other DimOS robot, and the VLN
skill runs one complete background task at a time.  The reference world is a
normal simulation module whose RGB/odom stream starts with the system and is
independent of any navigation task.

No IsaacGo2Connection, Native Backend, cmd_vel path, teleop or physical skill
is present.  Motion is FLASH_REFERENCE only; physical_success is false.
"""

from __future__ import annotations

import os
from pathlib import Path

from dimos.agents.agent import Agent
from dimos.agents.mcp.mcp_server import McpServer
from dimos.agents.skills.observe_skill import ObserveSkill
from dimos.core.coordination.blueprints import autoconnect
from dimos.navigation.experimental.native_vln.agent_prompt import (
    NATIVE_VLN_AGENT_SYSTEM_PROMPT,
)
from dimos.navigation.experimental.native_vln.reference_world import (
    ReferenceWorld,
)
from dimos.navigation.experimental.native_vln.skill import NativeVlnSkill

_ROOT = Path(__file__).resolve().parents[7]
_DEFAULT_MAP = (
    _ROOT / "artifacts/vln_m3/m3_04e_task30_closed_loop/runs/run_01/"
    "isaac/map/collision_map_1.npz"
)
_OUT = Path(os.environ.get(
    "M3_05_NATIVE_OUT",
    str(_ROOT / "artifacts/vln_m3/m3_05_native_vln/live_run")))
_SOCKET = os.environ.get(
    "M3_05_REFERENCE_SOCKET", "/tmp/m3_05_native_vln_reference.sock")
_MAP = os.environ.get("M3_05_MAP_NPZ", str(_DEFAULT_MAP))
_INITIAL_POSE = os.environ.get("M3_05_INITIAL_POSE_JSON", "")
_MCP_PORT = int(os.environ.get("M3_05_MCP_PORT", "9992"))
_AGENT_MODEL = os.environ.get("ANTHROPIC_MODEL", "deepseek-V4.1-flash-1017")
_VLN_MODEL = os.environ.get("M3_05_VLN_MODEL", "task30_step500")
_VLN_BASE_URL = os.environ.get(
    "M3_05_VLN_BASE_URL", "http://127.0.0.1:8004/v1")
_RUN_ID = os.environ.get("M3_05_RUN_ID", "m3-05-native-vln")
_AGENT_BASE_URL = (os.environ.get("M3_05_AGENT_BASE_URL")
                   or os.environ.get("OPENAI_BASE_URL") or "")


def _secret_from_file(env_name: str, file_env_name: str) -> str:
    """Read a credential from a protected file, falling back to its env var.

    The file form is preferred for runbooks: the value never appears in a
    process command line. The file must already be readable only by the
    operator; this function does not create or log it.
    """
    path = os.environ.get(file_env_name, "").strip()
    if path:
        return Path(path).read_text().strip()
    return os.environ.get(env_name, "")


_AGENT_API_KEY = (_secret_from_file(
    "M3_05_AGENT_API_KEY", "M3_05_AGENT_API_KEY_FILE")
    or _secret_from_file("OPENAI_API_KEY", "OPENAI_API_KEY_FILE")
    or _secret_from_file("ANTHROPIC_AUTH_TOKEN",
                         "ANTHROPIC_AUTH_TOKEN_FILE"))

native_vln_reference = autoconnect(
    ReferenceWorld.blueprint(
        socket_path=_SOCKET,
        map_npz=_MAP,
        initial_pose_json=_INITIAL_POSE,
        capture_hz=float(os.environ.get("M3_05_CAPTURE_HZ", "2.0")),
        image_width=int(os.environ.get("M3_05_IMAGE_WIDTH", "256")),
        image_height=int(os.environ.get("M3_05_IMAGE_HEIGHT", "256")),
    ),
    ObserveSkill.blueprint(encode_image=True),
    NativeVlnSkill.blueprint(
        base_url=_VLN_BASE_URL,
        model=_VLN_MODEL,
        motion_backend="reference",
        execution_mode="legacy",
        max_turns=int(os.environ.get("M3_05_VLN_MAX_TURNS", "20")),
        trace_dir=str(_OUT / "vln_trace"),
    ),
    McpServer.blueprint(port=_MCP_PORT),
    Agent.blueprint(
        model=f"openai:{_AGENT_MODEL}",
        system_prompt=NATIVE_VLN_AGENT_SYSTEM_PROMPT,
        base_url=_AGENT_BASE_URL or None,
        api_key=_AGENT_API_KEY or None,
        max_retries=0,
        trace_dir=str(_OUT / "agent_llm_trace"),
    ),
).global_config(
    n_workers=int(os.environ.get("M3_05_WORKERS", "6")),
    transport="zenoh",
    zenoh_gossip=False,
    zenoh_domain=_RUN_ID,
    viewer="none",
)
