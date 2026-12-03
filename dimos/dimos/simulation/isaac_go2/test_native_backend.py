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

"""Offline gates for the native Isaac backend (M3-01C-02).

No Isaac import: a fake environment exercises the sole-owner contract,
atomic command writes, exception protection and real RGB/calibration
passthrough before the live simulation is allowed.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
import torch

from dimos.simulation.isaac_go2 import protocol
from dimos.simulation.isaac_go2.native_backend import (
    NativeEnvError,
    NativeIsaacBackend,
)
from dimos.simulation.isaac_go2.server import (
    FAKE_CAPABILITIES,
    BackendAbortedError,
    IsaacGo2ServerCore,
)


class FakeNativeEnv:
    """Minimal native-env fixture with the backend's required surface."""

    def __init__(self) -> None:
        self.steps = 0
        self.sim = SimpleNamespace(current_time=0.0)
        self.observation_manager = self
        self.obs = {"policy": torch.zeros(1, 48)}
        self.robot = SimpleNamespace(data=SimpleNamespace(
            root_pos_w=torch.tensor([[0.25, 0.0, 0.3]]),
            root_quat_w=torch.tensor([[1.0, 0.0, 0.0, 0.0]]),
            root_lin_vel_b=torch.tensor([[0.2, 0.0, 0.0]]),
            root_ang_vel_b=torch.tensor([[0.0, 0.0, 0.1]]),
        ))
        self.camera = SimpleNamespace(data=SimpleNamespace(
            output={"rgb": torch.zeros(1, 240, 320, 4, dtype=torch.uint8)}))
        self.raise_next = False
        self.terminate_next = False

    def compute(self) -> dict:
        return self.obs

    def reset(self) -> tuple[dict, dict]:
        self.steps = 0
        self.sim.current_time = 0.0
        return self.obs, {}

    def step(self, actions: torch.Tensor):
        if self.raise_next:
            raise RuntimeError("injected native step failure")
        self.steps += 1
        self.sim.current_time += 0.02
        terminated = torch.tensor([self.terminate_next])
        truncated = torch.tensor([False])
        return self.obs, 0.0, terminated, truncated, {}


def _backend(env: FakeNativeEnv | None = None):
    env = env or FakeNativeEnv()
    command_term = SimpleNamespace(vel_command_b=torch.zeros(1, 3))
    calibration = protocol.make_calibration(320, 240, 274.0, 274.0, 160.0, 120.0)
    backend = NativeIsaacBackend(
        env, lambda obs: torch.zeros(1, 12), command_term, env.robot,
        env.camera, rgb_width=320, rgb_height=240,
        calibration=calibration, device="cpu")
    backend.bind_owner_thread()
    backend.reset()
    return backend, env, command_term


class TestNativeBackend:
    def test_apply_and_stop_effects(self) -> None:
        backend, _env, command_term = _backend()
        backend.apply(0.2, 0.0, 0.0, should_abort=lambda: False)
        assert backend.nonzero_dispatches == 1
        assert len(backend.nonzero_effect_times) == 1
        assert float(command_term.vel_command_b[0, 0]) == pytest.approx(0.2)
        backend.stop()
        assert backend.zero_dispatches == 1
        assert backend.velocity == (0.0, 0.0, 0.0)

    def test_should_abort_prevents_mutation(self) -> None:
        backend, _env, command_term = _backend()
        with pytest.raises(BackendAbortedError):
            backend.apply(0.2, 0.0, 0.0, should_abort=lambda: True)
        assert backend.nonzero_dispatches == 0
        assert backend.nonzero_effect_times == []
        assert float(command_term.vel_command_b[0, 0]) == 0.0

    def test_sole_physics_owner(self) -> None:
        backend, env, _term = _backend()
        assert backend.advance(0.02) == pytest.approx(0.02)
        assert env.steps == 1
        errors: list[Exception] = []

        def other_thread() -> None:
            try:
                backend.advance(0.02)
            except Exception as exc:
                errors.append(exc)

        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join(timeout=2.0)
        assert isinstance(errors[0], NativeEnvError)
        assert env.steps == 1  # the second step never happened

    def test_exception_faults_backend(self) -> None:
        backend, env, _term = _backend()
        env.raise_next = True
        with pytest.raises(NativeEnvError):
            backend.advance(0.02)
        assert backend.faulted is True
        assert env.steps == 0
        with pytest.raises(NativeEnvError):
            backend.advance(0.02)

    def test_termination_faults_backend(self) -> None:
        backend, env, _term = _backend()
        env.terminate_next = True
        with pytest.raises(NativeEnvError):
            backend.advance(0.02)
        assert backend.faulted is True

    def test_server_uses_backend_rgb_and_calibration(self) -> None:
        backend, _env, _term = _backend()
        core = IsaacGo2ServerCore(backend, rgb_mode=backend.rgb_mode())
        core.handle(protocol.hello(), now=0.0)
        frame = core.observation(wall_time=100.0)
        out = protocol.validate_observation(
            frame, expected_capabilities=FAKE_CAPABILITIES,
            expected_rgb_mode=backend.rgb_mode())
        assert len(out["rgb"]["raw"]) == 320 * 240 * 3
        assert out["calibration"]["width"] == 320
        assert out["calibration"]["K"][0] == pytest.approx(274.0)

    def test_server_advances_native_backend(self) -> None:
        backend, env, _term = _backend()
        core = IsaacGo2ServerCore(backend, rgb_mode=backend.rgb_mode())
        core.handle(protocol.hello(), now=0.0)
        core.observation(wall_time=100.0)
        assert core.advance_simulation(0.02) == pytest.approx(0.02)
        assert env.steps == 1
        assert backend.pose == (0.25, 0.0, 0.0)
