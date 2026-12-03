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

"""Simulation-only Dimos <-> Isaac Go2 connection (M3-01B/C02).

Lazy exports: the Isaac-side process must be able to import
``dimos.simulation.isaac_go2.server``/``protocol`` without importing the
Dimos ``Module`` stack (reactivex/pydantic) or torch. The Dimos side imports
``connection`` explicitly.
"""

from __future__ import annotations

from typing import Any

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

_LAZY = {
    "PROTOCOL_VERSION": ("protocol", "PROTOCOL_VERSION"),
    "ProtocolError": ("protocol", "ProtocolError"),
    "FakeRuntimeBackend": ("server", "FakeRuntimeBackend"),
    "IsaacRuntimeBackend": ("server", "IsaacRuntimeBackend"),
    "IsaacGo2Server": ("server", "IsaacGo2Server"),
    "IsaacGo2ServerCore": ("server", "IsaacGo2ServerCore"),
    "IsaacGo2Connection": ("connection", "IsaacGo2Connection"),
    "IsaacGo2ConnectionConfig": ("connection", "IsaacGo2ConnectionConfig"),
    "IsaacGo2ConnectionError": ("connection", "IsaacGo2ConnectionError"),
    "IsaacGo2ClientCore": ("connection", "IsaacGo2ClientCore"),
    "SimulationAuthority": ("connection", "SimulationAuthority"),
    "DenyAllAuthority": ("connection", "DenyAllAuthority"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute = target
    module = __import__(f"{__name__}.{module_name}", fromlist=[attribute])
    return getattr(module, attribute)
