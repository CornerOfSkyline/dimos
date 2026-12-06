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

"""Offline gates for the native Isaac backend (M3-01C-02-REWORK-01).

No Isaac import: a fake environment exercises sole physical execution
authority, the execution-boundary commit, late-cancel determinism, deadline
discard, target/measured separation, observed-rest settling, camera identity
and fail-closed faults before the live simulation is allowed.
"""

from __future__ import annotations

import threading
import time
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
    FixtureRunAuthority,
    IsaacGo2ServerCore,
)

IDENTITY_QUAT = (1.0, 0.0, 0.0, 0.0)
FORWARD_CAMERA_QUAT = (0.5, -0.5, 0.5, -0.5)  # ROS, optical z -> base +X


class FakeNativeEnv:
    """Minimal native-env fixture with the backend's required surface."""

    def __init__(self) -> None:
        self.steps = 0
        self.sim = SimpleNamespace(current_time=0.0)
        self.observation_manager = self
        self.obs = {"policy": torch.zeros(1, 48)}
        self.robot = SimpleNamespace(data=SimpleNamespace(
            root_pos_w=torch.tensor([[0.25, 0.0, 0.3]]),
            root_quat_w=torch.tensor([list(IDENTITY_QUAT)]),
            root_lin_vel_b=torch.tensor([[0.1, 0.02, 0.0]]),
            root_ang_vel_b=torch.tensor([[0.0, 0.0, 0.05]]),
            joint_pos=torch.zeros(1, 12),
            joint_vel=torch.zeros(1, 12),
        ))
        self.robot.joint_names = [f"j{i}" for i in range(12)]
        self.camera = SimpleNamespace(data=SimpleNamespace(
            output={"rgb": torch.zeros(1, 240, 320, 4, dtype=torch.uint8)},
            intrinsic_matrices=torch.tensor([[
                [274.0, 0.0, 160.0],
                [0.0, 274.0, 120.0],
                [0.0, 0.0, 1.0],
            ]]),
            pos_w=torch.tensor([[0.30, 0.0, 0.10]]),
            quat_w_ros=torch.tensor([list(FORWARD_CAMERA_QUAT)]),
        ))
        self.raise_next = False
        self.terminate_next = False
        self.step_gate: threading.Event | None = None
        self.step_started = threading.Event()

    def compute(self) -> dict:
        return self.obs

    def reset(self) -> tuple[dict, dict]:
        self.steps = 0
        self.sim.current_time = 0.0
        return self.obs, {}

    def step(self, actions: torch.Tensor):
        self.step_started.set()
        if self.step_gate is not None:
            self.step_gate.wait(timeout=5.0)
        if self.raise_next:
            raise RuntimeError("injected native step failure")
        self.steps += 1
        self.sim.current_time += 0.02
        terminated = torch.tensor([self.terminate_next])
        truncated = torch.tensor([False])
        return self.obs, 0.0, terminated, truncated, {}

    def set_measured(self, vx: float, vy: float, wz: float) -> None:
        self.robot.data.root_lin_vel_b = torch.tensor([[vx, vy, 0.0]])
        self.robot.data.root_ang_vel_b = torch.tensor([[0.0, 0.0, wz]])


def _backend(env: FakeNativeEnv | None = None, **kwargs):
    env = env or FakeNativeEnv()
    command_term = SimpleNamespace(vel_command_b=torch.zeros(1, 3))
    backend = NativeIsaacBackend(
        env, lambda obs: torch.zeros(1, 12), command_term, env.robot,
        env.camera, rgb_width=320, rgb_height=240, device="cpu", **kwargs)
    backend.bind_owner_thread()
    backend.reset()
    return backend, env, command_term


def _stage(backend, vx=0.2, *, abort=None, deadline=None,
           command_id="cmd-1", seq=1, epoch=1):
    backend.apply(vx, 0.0, 0.0, should_abort=abort, command_id=command_id,
                  seq=seq, session_epoch=epoch, deadline=deadline,
                  receipt=time.monotonic())


class TestExecutionBoundary:
    def test_apply_only_stages_plain_state(self) -> None:
        backend, _env, command_term = _backend()
        _stage(backend)
        assert backend.pending_present is True
        assert backend.nonzero_dispatches == 0
        assert backend.nonzero_effect_times == []
        assert float(command_term.vel_command_b[0, 0]) == 0.0
        assert backend.command_target == (0.0, 0.0, 0.0)

    def test_advance_commits_on_owner_thread(self) -> None:
        backend, _env, command_term = _backend()
        _stage(backend, deadline=time.monotonic() + 5.0)
        backend.advance(0.02)
        assert float(command_term.vel_command_b[0, 0]) == pytest.approx(0.2)
        assert backend.command_target == (0.2, 0.0, 0.0)
        assert backend.nonzero_dispatches == 1
        assert len(backend.nonzero_effect_times) == 1
        events = backend.take_commit_events()
        assert events[0]["status"] == "applied"
        assert events[0]["applied_command"] == [0.2, 0.0, 0.0]
        assert events[0]["command_id"] == "cmd-1"

    def test_abort_predicate_is_checked_at_commit_boundary(self) -> None:
        backend, _env, command_term = _backend()
        state = {"abort": False}
        _stage(backend, abort=lambda: state["abort"])
        state["abort"] = True
        backend.advance(0.02)
        assert float(command_term.vel_command_b[0, 0]) == 0.0
        events = backend.take_commit_events()
        assert events[0]["status"] == "rejected"
        assert events[0]["reason"] == "aborted_before_commit"
        assert backend.nonzero_dispatches == 0

    def test_deadline_discarded_at_commit_boundary(self) -> None:
        backend, _env, command_term = _backend()
        _stage(backend, deadline=time.monotonic() - 1.0)
        backend.advance(0.02)
        assert float(command_term.vel_command_b[0, 0]) == 0.0
        events = backend.take_commit_events()
        assert events[0]["reason"] == "expired_before_commit"
        assert backend.nonzero_dispatches == 0

    def test_cancel_before_commit_never_takes_effect(self) -> None:
        backend, _env, command_term = _backend()
        _stage(backend)
        backend.stop()
        backend.advance(0.02)
        assert float(command_term.vel_command_b[0, 0]) == 0.0
        assert backend.nonzero_dispatches == 0
        assert backend.command_target == (0.0, 0.0, 0.0)
        events = backend.take_commit_events()
        assert len(events) == 1
        assert events[0]["status"] == "rejected"
        assert events[0]["reason"] == "stopped_before_commit"
        assert events[0]["command_id"] == "cmd-1"
        assert events[0]["commit_monotonic_s"] is not None
        snapshot = backend.zero_snapshot()
        assert snapshot["pending_present"] is False
        assert snapshot["command_target"] == (0.0, 0.0, 0.0)

    def test_late_command_during_inference_is_stopped_before_next_commit(
            self) -> None:
        backend, env, command_term = _backend()
        env.step_gate = threading.Event()
        results: dict = {}

        def run_step() -> None:
            backend.bind_owner_thread()
            results["sim"] = backend.advance(0.02)

        thread = threading.Thread(target=run_step)
        thread.start()
        assert env.step_started.wait(timeout=2.0)
        # Ingress thread stages a late command and then cancels while the
        # physics owner is inside inference (outside the commit barrier).
        _stage(backend, vx=0.3, command_id="late")
        backend.stop()
        env.step_gate.set()
        thread.join(timeout=4.0)
        assert results.get("sim") is not None
        backend.bind_owner_thread()
        backend.advance(0.02)
        assert float(command_term.vel_command_b[0, 0]) == 0.0
        assert backend.nonzero_dispatches == 0
        assert backend.command_target == (0.0, 0.0, 0.0)

    def test_owner_only_effects(self) -> None:
        backend, env, _term = _backend()
        errors: list[Exception] = []

        def other_thread() -> None:
            try:
                backend.advance(0.02)
            except Exception as exc:
                errors.append(exc)
            backend.apply(0.4, 0.0, 0.0, command_id="x", seq=2,
                          session_epoch=1)
            backend.stop()

        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join(timeout=2.0)
        assert isinstance(errors[0], NativeEnvError)
        assert env.steps == 0  # physics never advanced off-owner
        backend.advance(0.02)
        assert float(_term.vel_command_b[0, 0]) == 0.0

    def test_fault_latches_and_never_continues(self) -> None:
        backend, env, _term = _backend()
        env.raise_next = True
        with pytest.raises(NativeEnvError):
            backend.advance(0.02)
        assert backend.faulted is True
        assert env.steps == 0
        with pytest.raises(NativeEnvError):
            backend.advance(0.02)
        with pytest.raises(NativeEnvError):
            backend.apply(0.1, 0.0, 0.0)

    def test_termination_faults(self) -> None:
        backend, env, _term = _backend()
        env.terminate_next = True
        with pytest.raises(NativeEnvError):
            backend.advance(0.02)
        assert backend.faulted is True


class TestTelemetry:
    def test_target_and_measured_velocity_are_separate(self) -> None:
        backend, env, _term = _backend()
        env.set_measured(0.11, 0.02, 0.03)
        _stage(backend, vx=0.3)
        backend.advance(0.02)
        assert backend.command_target == (0.3, 0.0, 0.0)
        assert backend.velocity == pytest.approx((0.11, 0.02, 0.03))
        assert backend.measured_twist_body[:3] == pytest.approx(
            (0.11, 0.02, 0.0))

    def test_observed_rest_requires_settle_window(self) -> None:
        backend, env, _term = _backend()
        _stage(backend, vx=0.0)
        backend.advance(0.02)
        env.set_measured(0.0, 0.0, 0.0)
        assert backend.observed_rest is False
        for _ in range(30):
            backend.advance(0.02)
        assert backend.observed_rest is True
        env.set_measured(0.2, 0.0, 0.0)
        backend.advance(0.02)
        assert backend.observed_rest is False

    def test_observed_rest_false_with_pending_or_nonzero_target(self) -> None:
        backend, env, _term = _backend()
        env.set_measured(0.0, 0.0, 0.0)
        _stage(backend, vx=0.2)
        backend.advance(0.02)
        assert backend.observed_rest is False
        _stage(backend, vx=0.0, command_id="zero", seq=2)
        assert backend.observed_rest is False

    def test_step_records_include_pose_twist_joints_and_commands(self) -> None:
        backend, _env, _term = _backend()
        _stage(backend, deadline=time.monotonic() + 5.0)
        backend.advance(0.02)
        record = backend.step_records[-1]
        assert record["applied_command"] == [0.2, 0.0, 0.0]
        assert record["requested_command"] == [0.2, 0.0, 0.0]
        assert record["measured_twist_body"][:3] == pytest.approx(
            (0.1, 0.02, 0.0))
        assert len(record["joint_positions"]) == 12
        assert record["sim_time_s"] == pytest.approx(0.02)
        assert record["camera_sha256"]
        assert record["policy_observation_dim"] == 48
        assert record["policy_observation"] == pytest.approx(
            [0.0] * 48)
        assert record["new_commit"] is True
        assert record["commit_event"]["status"] == "applied"
        assert record["commit_command_id"] == "cmd-1"
        assert record["commit_seq"] == 1
        assert record["commit_generation"] == 0
        assert record["commit_monotonic_s"] is not None
        assert record["commit_sim_time_s"] == pytest.approx(0.0)
        # The next step has no new commit but still holds the applied target.
        backend.advance(0.02)
        idle = backend.step_records[-1]
        assert idle["new_commit"] is False
        assert idle["applied_command"] == [0.2, 0.0, 0.0]
        assert idle["commit_event"] is None
        assert idle["last_commit_event"]["command_id"] == "cmd-1"


class TestCameraIdentity:
    def test_actual_intrinsics_are_used(self) -> None:
        backend, _env, _term = _backend()
        calibration = backend.calibration()
        assert calibration["K"][0] == pytest.approx(274.0)
        assert calibration["K"][2] == pytest.approx(160.0)
        assert backend.calibration_source == "isaac_camera_data"

    def test_missing_intrinsics_refuses_fixture_calibration(self) -> None:
        env = FakeNativeEnv()
        del env.camera.data.intrinsic_matrices
        command_term = SimpleNamespace(vel_command_b=torch.zeros(1, 3))
        backend = NativeIsaacBackend(
            env, lambda obs: torch.zeros(1, 12), command_term, env.robot,
            env.camera, rgb_width=320, rgb_height=240, device="cpu")
        backend.bind_owner_thread()
        with pytest.raises(NativeEnvError):
            backend.reset()

    def test_camera_tf_is_measured_not_fixture(self) -> None:
        backend, _env, _term = _backend()
        tf = backend.camera_tf()
        assert len(tf) == 1
        assert tf[0]["frame_id"] == "base_link"
        assert tf[0]["child_frame_id"] == "front_camera_optical"
        assert tf[0]["translation"] == pytest.approx((0.05, 0.0, -0.2))
        # Optical +Z must point along the robot's +X when mounted forward.
        assert backend.camera_mount()["optical_axis_base"][0] == pytest.approx(
            1.0, abs=1e-3)

    def test_missing_capture_is_not_fabricated(self) -> None:
        backend, env, _term = _backend()
        env.camera.data.output = {}
        for _ in range(4):
            backend.advance(0.02)
        assert backend.rgb_snapshot() is None
        assert backend.rgb_frame() is None
        assert backend.capture_failures >= 1


def _native_core(clock=None):
    backend, env, command_term = _backend(capture_stale_s=0.061)
    fake_now = {"t": 1000.0}

    def fake_clock() -> float:
        return fake_now["t"]

    core = IsaacGo2ServerCore(
        backend, rgb_mode=backend.rgb_mode(),
        authority=FixtureRunAuthority(("r1",)),
        clock=clock or fake_clock, observation_freshness_s=0.5,
        backend_timeout_s=0.5)
    return core, backend, env, command_term, fake_now


def _arm_core(core, fake_now=None) -> None:
    import time as _time
    now = fake_now["t"] if fake_now else _time.monotonic()
    core.handle(protocol.hello(), now=now)
    frames = core.handle(protocol.arm(
        session_epoch=core.session_epoch, run_id="r1", lease_ttl_s=0.25,
        server_id=core.server_id), now=now)
    assert frames and frames[0]["type"] == "armed"


class TestServerDeferredFlow:
    def test_observation_carries_real_front_frame_and_tf(self) -> None:
        core, backend, _env, _term, fake_now = _native_core()
        core.handle(protocol.hello(), now=fake_now["t"])
        frame = core.observation(wall_time=fake_now["t"])
        out = protocol.validate_observation(
            frame, expected_capabilities=FAKE_CAPABILITIES,
            expected_rgb_mode=backend.rgb_mode())
        assert len(out["rgb"]["raw"]) == 320 * 240 * 3
        assert out["calibration"]["K"][0] == pytest.approx(274.0)
        child_frames = {(link["frame_id"], link["child_frame_id"])
                        for link in out["tf"]}
        assert ("base_link", "front_camera_optical") in child_frames

    def test_command_is_accepted_then_applied_after_commit(self) -> None:
        core, backend, env, command_term, fake_now = _native_core()
        _arm_core(core, fake_now)
        core.observation(wall_time=fake_now["t"])
        fake_now["t"] += 0.05
        cmd = protocol.command(
            session_epoch=core.session_epoch, command_id="c-1", seq=1,
            vx=0.2, vy=0.0, yaw_rate=0.0, ttl_s=0.25, run_id="r1",
            generation=core.run_generation, server_id=core.server_id)
        frames = core.handle(cmd, now=fake_now["t"])
        assert [f["status"] for f in frames if f["type"] == "ack"] == [
            "accepted"]
        assert float(command_term.vel_command_b[0, 0]) == 0.0
        core.advance_simulation(0.02)
        assert float(command_term.vel_command_b[0, 0]) == pytest.approx(0.2)
        acks = core.take_commit_events()
        assert [a["status"] for a in acks if a["type"] == "ack"] == ["applied"]

    def test_stop_before_commit_discards_staged_command(self) -> None:
        core, backend, env, command_term, fake_now = _native_core()
        _arm_core(core, fake_now)
        core.observation(wall_time=fake_now["t"])
        fake_now["t"] += 0.05
        cmd = protocol.command(
            session_epoch=core.session_epoch, command_id="c-1", seq=1,
            vx=0.2, vy=0.0, yaw_rate=0.0, ttl_s=0.25, run_id="r1",
            generation=core.run_generation, server_id=core.server_id)
        core.handle(cmd, now=fake_now["t"])
        core.handle(protocol.stop_command(
            session_epoch=core.session_epoch, command_id="s-1", seq=2),
            now=fake_now["t"] + 0.01)
        fake_now["t"] += 0.02
        core.advance_simulation(0.02)
        assert float(command_term.vel_command_b[0, 0]) == 0.0
        events = core.take_commit_events()
        acks = [e for e in events if e.get("type") == "ack"]
        assert [(a["status"], a["reason"]) for a in acks] == [
            ("rejected", "stopped_before_commit")]
        assert core._inflight is None
        assert backend.command_target == (0.0, 0.0, 0.0)
        assert backend.nonzero_dispatches == 0
        # Terminal ACK is emitted exactly once.
        assert core.take_commit_events() == []
        record = backend.step_records[-1]
        assert record["new_commit"] is True
        assert record["commit_event"]["status"] == "zero_committed"
        assert record["commit_event"]["reason"] == "stop_zero"
        assert record["applied_command"] == [0.0, 0.0, 0.0]

    def test_stop_after_commit_does_not_duplicate_terminal_ack(self) -> None:
        core, backend, _env, command_term, fake_now = _native_core()
        _arm_core(core, fake_now)
        core.observation(wall_time=fake_now["t"])
        fake_now["t"] += 0.05
        cmd = protocol.command(
            session_epoch=core.session_epoch, command_id="c-1", seq=1,
            vx=0.2, vy=0.0, yaw_rate=0.0, ttl_s=0.25, run_id="r1",
            generation=core.run_generation, server_id=core.server_id)
        core.handle(cmd, now=fake_now["t"])
        core.advance_simulation(0.02)
        applied = [a for a in core.take_commit_events()
                   if a.get("type") == "ack"]
        assert [a["status"] for a in applied] == ["applied"]
        core.handle(protocol.stop_command(
            session_epoch=core.session_epoch, command_id="s-1", seq=2),
            now=fake_now["t"] + 0.01)
        fake_now["t"] += 0.02
        core.advance_simulation(0.02)
        after = core.take_commit_events()
        assert not any(a.get("command_id") == "c-1" for a in after)
        assert core._inflight is None
        assert backend.command_target == (0.0, 0.0, 0.0)

    def test_zero_confirmation_lock_order_barrier(self) -> None:
        core, backend, _env, _command_term, _fake_now = _native_core()
        # A genuine stop request whose zero has not been committed yet.
        with backend._lock:
            backend.stop_requests = 1
            backend.zero_commit_stop_request = 0
        entered = threading.Event()
        release = threading.Event()
        snapshot_entered = threading.Event()
        state = {"abort": False}

        original_snapshot = backend.zero_snapshot

        def observed_snapshot() -> dict:
            # Set the event before acquiring the backend lock; the check path
            # has therefore reached the snapshot attempt, not merely started.
            snapshot_entered.set()
            return original_snapshot()

        backend.zero_snapshot = observed_snapshot  # type: ignore[method-assign]

        def should_abort() -> bool:
            entered.set()
            assert release.wait(timeout=2.0)
            # The real core closure takes state_lock while the backend lock is
            # held.  A zero-confirmation path that takes state_lock first and
            # then waits for the backend lock would deadlock here.
            with core.state_lock:
                return state["abort"]

        backend.apply(0.2, 0.0, 0.0, command_id="c-1", seq=1,
                      session_epoch=core.session_epoch,
                      should_abort=should_abort)
        results: dict = {}

        def run_advance() -> None:
            backend.bind_owner_thread()
            try:
                results["sim"] = backend.advance(0.02)
            except Exception as exc:  # pragma: no cover - failure path
                results["error"] = exc

        def run_check() -> None:
            results["check"] = core._check_zero_confirmation(core._clock())

        advance_thread = threading.Thread(target=run_advance, daemon=True)
        advance_thread.start()
        assert entered.wait(timeout=2.0)
        with core.state_lock:
            core._zero_pending = {
                "requested": core._clock(),
                "stop_requests": 1,
                "reason": "test",
            }
        check_thread = threading.Thread(target=run_check, daemon=True)
        check_thread.start()
        # Deterministic barrier: the check thread has reached zero_snapshot()
        # and is blocked on the backend lock held by the commit thread.
        assert snapshot_entered.wait(timeout=2.0)
        assert check_thread.is_alive()
        assert "check" not in results
        release.set()
        advance_thread.join(timeout=2.0)
        check_thread.join(timeout=2.0)
        assert not advance_thread.is_alive()
        assert not check_thread.is_alive()
        assert "error" not in results
        assert core.faulted is False
        assert backend.command_target == (0.2, 0.0, 0.0)
        # The zero is still unconfirmed: stop_requests=1 but the committed
        # zero counter is still 0.
        with core.state_lock:
            assert core._zero_pending is not None
        # Only a real physics-owner zero commit may confirm it.
        backend.bind_owner_thread()
        backend.stop()
        backend.advance(0.02)
        assert backend.command_target == (0.0, 0.0, 0.0)
        core._check_zero_confirmation(core._clock())
        with core.state_lock:
            assert core._zero_pending is None

    def test_blocked_zero_commit_reports_stop_unconfirmed(self) -> None:
        core, backend, _env, _term, fake_now = _native_core()
        backend.apply(0.2, 0.0, 0.0, command_id="c-1", seq=1,
                      session_epoch=core.session_epoch)
        backend.advance(0.02)
        assert backend.command_target == (0.2, 0.0, 0.0)
        core._zero("test_stop")
        # Physics owner never advances: the zero is staged but unconfirmed.
        fake_now["t"] += 1.0
        frames = core.tick(fake_now["t"])
        assert any(f["type"] == "watchdog"
                   and f["reason"] == "stop_unconfirmed" for f in frames)
        assert core.faulted is True

    def test_native_observation_raises_when_capture_missing(self) -> None:
        core, backend, env, _term, fake_now = _native_core()
        core.handle(protocol.hello(), now=fake_now["t"])
        env.camera.data.output = {}
        for _step in range(4):
            core.advance_simulation(0.02)
            fake_now["t"] += 0.05
        from dimos.simulation.isaac_go2.server import BackendError
        with pytest.raises(BackendError):
            core.observation(wall_time=fake_now["t"])
