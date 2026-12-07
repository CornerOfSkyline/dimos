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

"""Opt-in Agent-supervised Isaac ActiveVLN entry.

This blueprint adds the advice-only NavigationTaskSupervisorSkill to the
existing `isaac_activevln_cockpit` (which already provides the
IsaacGo2Connection, the existing active_vln/stop/status skills and
McpServer).  The supervisor skill has no streams and no CAP_MOVEMENT; it
returns directives, and the Agent follows them by calling the existing
active_vln/stop_active_vln tools.

The default real-robot blueprints are unchanged.  The prefix-safe execution
mode is opt-in and is wired to the live VLN adapter in the separate
LIVE_INTEGRATION_PLAN; this blueprint does not silently replace the
existing executor.
"""

from dimos.core.coordination.blueprints import autoconnect
from dimos.navigation.experimental.active_vln.navigation_task_supervisor_skill import (
    navigation_task_supervisor_skill,
)
from dimos.robot.unitree.go2.blueprints.agentic.isaac_activevln_cockpit import (
    isaac_activevln_cockpit,
)

isaac_agent_supervised_vln = autoconnect(
    isaac_activevln_cockpit,
    navigation_task_supervisor_skill,
)