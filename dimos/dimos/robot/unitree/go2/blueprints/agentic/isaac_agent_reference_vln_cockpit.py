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

"""Cockpit entry for the Stage A reference VLN Agent.

The Chat panel is the native Agent human_input/agent/agent_idle surface; the
Video panel is the reference runtime's actual `reference_image` stream.  No
Teleop, VoiceInput, Native Backend or physical tool is included.
"""

from dimos.core.coordination.blueprints import autoconnect
from dimos.robot.unitree.go2.blueprints.agentic.isaac_agent_reference_vln import (
    isaac_agent_reference_vln,
)
from dimos.web.cockpit import Chat, Row, Video, cockpit

isaac_agent_reference_vln_cockpit = autoconnect(
    isaac_agent_reference_vln,
    cockpit(
        layout=Row(
            Video("color_image", title="Reference RGB"),
            Chat(title="VLN Navigation Agent"),
        ),
    ),
)