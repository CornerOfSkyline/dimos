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

"""Simulation-only Dimos <-> Isaac Go2 connection (M3-01B, offline gate).

Nothing here imports Isaac, torch or any hardware SDK; the real simulator
binding is M3-01C scope. See ``protocol.py`` for the frozen v0.2.0 contract.
"""

from dimos.simulation.isaac_go2.connection import (
    DenyAllAuthority,
    IsaacGo2ClientCore,
    IsaacGo2Connection,
    IsaacGo2ConnectionConfig,
    IsaacGo2ConnectionError,
    SimulationAuthority,
)
from dimos.simulation.isaac_go2.protocol import PROTOCOL_VERSION, ProtocolError
from dimos.simulation.isaac_go2.server import (
    FakeRuntimeBackend,
    IsaacGo2Server,
    IsaacGo2ServerCore,
    IsaacRuntimeBackend,
)

__all__ = [
    "PROTOCOL_VERSION",
    "DenyAllAuthority",
    "FakeRuntimeBackend",
    "IsaacGo2ClientCore",
    "IsaacGo2Connection",
    "IsaacGo2ConnectionConfig",
    "IsaacGo2ConnectionError",
    "IsaacGo2Server",
    "IsaacGo2ServerCore",
    "IsaacRuntimeBackend",
    "ProtocolError",
    "SimulationAuthority",
]
