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

"""Cockpit for the native reference VLN composition (local port 7782)."""

from dataclasses import replace

from dimos.core.coordination.blueprints import autoconnect
from dimos.robot.unitree.go2.blueprints.agentic.native_vln_reference import (
    native_vln_reference,
)
from dimos.web.cockpit import Chat, Col, Row, Stats, Video, cockpit

_cockpit = cockpit(
    layout=Row(
        Col(
            Video("color_image", title="Reference RGB"),
            Stats(),
        ),
        Chat(title="Native VLN Agent"),
        shares=[2, 1],
    ),
)
_cockpit = replace(
    _cockpit,
    blueprints=tuple(
        replace(atom, kwargs={**atom.kwargs, "local_port": 7782,
                              "open_browser": False})
        if "relaybridge" in atom.name.lower() else atom
        for atom in _cockpit.blueprints
    ),
)

native_vln_reference_cockpit = autoconnect(native_vln_reference, _cockpit)
