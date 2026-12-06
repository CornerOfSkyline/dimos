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

"""Opt-in DimOS Skill/MCP/cockpit entry for the Isaac ActiveVLN backend.

This blueprint is separate from the default Unitree Go2 cockpit: it only
works against an explicit independent Isaac server endpoint and never changes
the real-robot blueprint.  The `active_vln`, `stop_active_vln` and
`get_vln_task_status` skills are exposed through McpServer; the cockpit shows
the live front camera stream.

Example:

    dimos --simulation run isaac-activevln-cockpit \
        --isaacgo2connection.endpoint unix:///tmp/dimos_m3_isaac.sock \
        --isaacgo2connection.allow-run-ids m3-skill \
        --isaacactivevlnskill.run-id m3-skill \
        --isaacactivevlnskill.identity-path .../model_identity.json

The connection default remains deny-all; the operator must explicitly allow
the run id on both the Isaac server and the DimOS connection. Combined-axis
is opt-in on both sides (`--isaacgo2connection.allow-combined-axis` and
`--isaacactivevlnskill.allow-combined-axis`); otherwise only single-axis
execution is constructed.
"""

from dimos.agents.mcp.mcp_server import McpServer
from dimos.core.coordination.blueprints import autoconnect
from dimos.navigation.experimental.active_vln.isaac_active_vln_skill import (
    isaac_active_vln_skill as _skill,
)
from dimos.simulation.isaac_go2.connection import IsaacGo2Connection
from dimos.web.cockpit import Video, cockpit

isaac_activevln_cockpit = autoconnect(
    IsaacGo2Connection.blueprint(),
    _skill,
    McpServer.blueprint(),
    cockpit(layout=Video("color_image", title="Isaac Go2 front camera")),
).global_config(robot_model="unitree_go2", n_workers=8)
