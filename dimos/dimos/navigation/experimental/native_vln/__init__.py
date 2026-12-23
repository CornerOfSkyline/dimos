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

"""Native DimOS VLN integration (M3-05-NATIVE-VLN).

The reference-only simulator is a normal DimOS module (``ReferenceWorld``)
with a continuous RGB/odom stream.  ``NativeVlnSkill`` runs the ActiveVLN
policy loop inside one background ``CAP_MOVEMENT`` skill; the Agent starts a
task, observes, stops, and can start another task without restarting the
process or resetting the world.
"""

from dimos.navigation.experimental.native_vln.reference_world import (
    ReferenceWorld,
    ReferenceWorldSpec,
)
from dimos.navigation.experimental.native_vln.skill import (
    NativeVlnConfig,
    NativeVlnSkill,
    native_vln_skill,
)

__all__ = [
    "NativeVlnConfig",
    "NativeVlnSkill",
    "ReferenceWorld",
    "ReferenceWorldSpec",
    "native_vln_skill",
]
