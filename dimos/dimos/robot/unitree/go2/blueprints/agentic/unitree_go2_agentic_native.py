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

"""Canonical agentic Go2 with the native VLN skill on planner_pd.

This is the *same* native agentic composition as ``unitree-go2-agentic-vln``
(one Agent, one McpServer, one SpatialMemory/Perception stack, the same
``_common_agentic`` Skills); it only swaps the VLN implementation module for
``NativeVlnSkill`` and selects the existing planner/PD execution backend.

The default ``unitree-go2-agentic-vln`` keeps its activevln/streamvln
selection unchanged. This blueprint is opt-in:

    dimos --simulation run unitree-go2-agentic-native \
        --nativevlnskill.base-url http://127.0.0.1:8003/v1
"""

from dataclasses import replace

from dimos.agents.agent import Agent
from dimos.agents.mcp.mcp_server import McpServer
from dimos.agents.skills.observe_skill import ObserveSkill
from dimos.core.coordination.blueprints import autoconnect
from dimos.navigation.experimental.native_vln.skill import NativeVlnSkill
from dimos.robot.unitree.go2.blueprints.agentic._common_agentic import (
    _common_agentic,
)
from dimos.robot.unitree.go2.blueprints.smart.unitree_go2_spatial import (
    unitree_go2_spatial,
)

# Reuse the canonical common stack but let its Observe skill return the actual
# MCP image content; the old bare-Image return would only reach the Agent as a
# text repr.
_common_agentic_with_images = replace(
    _common_agentic,
    blueprints=tuple(
        replace(atom, kwargs={**atom.kwargs, "encode_image": True})
        if atom.module is ObserveSkill else atom
        for atom in _common_agentic.blueprints
    ),
)

unitree_go2_agentic_native = autoconnect(
    unitree_go2_spatial,
    McpServer.blueprint(),
    Agent.blueprint(),
    _common_agentic_with_images,
    NativeVlnSkill.blueprint(
        motion_backend="planner_pd",
        # No reference collision map in this composition: keep the policy's
        # existing re-observe behavior instead of claiming a map-checked
        # recovery path.
        stop_on_block=False,
    ),
)
