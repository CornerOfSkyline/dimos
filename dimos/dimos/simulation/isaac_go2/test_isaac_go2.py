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

"""Offline M3-01B contract tests (fake backend, loopback only).

No Isaac, torch, vln_benchmark or hardware is imported anywhere in this
module; the import isolation test proves it in a fresh interpreter.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import math
import os
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from typing import Any

import pytest

from dimos.core.stream import Transport
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.simulation.isaac_go2 import protocol
from dimos.simulation.isaac_go2.connection import (
    IsaacGo2ClientCore,
    IsaacGo2Connection,
    IsaacGo2ConnectionError,
)
from dimos.simulation.isaac_go2.server import (
    FAKE_CAPABILITIES,
    MAX_TRACKED_COMMAND_IDS,
    FakeRuntimeBackend,
    FixtureRunAuthority,
    IsaacGo2Server,
    IsaacGo2ServerCore,
    IsaacRuntimeBackend,
    main as server_main,
)
from dimos.simulation.isaac_go2.transport import (
    LoopbackLink,
    TransportError,
    UnixSocketClient,
    parse_endpoint,
)


def _wait_for(predicate: Callable[[], bool], timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


TEST_AUTHORITY = FixtureRunAuthority(("run-1", "run-2", "r1"))


def _core(backend: Any = None, **kwargs: Any) -> IsaacGo2ServerCore:
    kwargs.setdefault("server_id", "s1")
    return IsaacGo2ServerCore(backend or FakeRuntimeBackend(),
                              authority=kwargs.pop("authority", TEST_AUTHORITY),
                              **kwargs)


def _welcome(core: IsaacGo2ServerCore) -> dict[str, Any]:
    out = core.handle(protocol.hello(), now=0.0)
    assert out and out[0]["type"] == "welcome"
    return out[0]


def _arm(core: IsaacGo2ServerCore, run_id: str = "run-1", *,
         epoch: int = 1, now: float = 0.0, lease_s: float = 2.0) -> dict[str, Any]:
    out = core.handle(protocol.arm(session_epoch=epoch, run_id=run_id,
                                   lease_ttl_s=lease_s,
                                   server_id=core.server_id), now=now)
    assert out and out[0]["type"] == "armed", out
    return out[0]


def _command(epoch: int = 1, command_id: str = "c1", seq: int = 0,
             vx: float = 0.2, vy: float = 0.0, yaw_rate: float = 0.0,
             ttl_s: float = 0.5, run_id: str = "run-1",
             generation: int = 1, server_id: str = "s1") -> dict[str, Any]:
    return protocol.command(session_epoch=epoch, command_id=command_id, seq=seq,
                            vx=vx, vy=vy, yaw_rate=yaw_rate, ttl_s=ttl_s,
                            run_id=run_id, generation=generation,
                            server_id=server_id)


class _FakeClock:
    def __init__(self, start: float = 0.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> None:
        self.now += dt


class _MemoryTransport(Transport[Any]):
    """In-memory pub/sub transport for module lifecycle tests (no sockets)."""

    def __init__(self) -> None:
        self.subs: list[Callable[[Any], Any]] = []

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.subs.clear()

    def broadcast(self, selfstream: Any, value: Any) -> None:
        for cb in list(self.subs):
            cb(value)

    def subscribe(self, callback: Callable[[Any], Any],
                  selfstream: Any | None = None) -> Callable[[], None]:
        self.subs.append(callback)

        def unsubscribe() -> None:
            self.subs.remove(callback)

        return unsubscribe


class _AllowAll:
    def authorize(self, run_id: str) -> bool:
        return True


class _RawClient:
    def __init__(self, endpoint: str, timeout: float = 2.0) -> None:
        deadline = time.monotonic() + timeout
        while True:
            try:
                self.client = UnixSocketClient(endpoint, 0.5)
                return
            except TransportError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.01)

    def send(self, message: dict) -> None:
        self.client.send(message)

    def recv(self, timeout: float = 1.0) -> dict | None:
        return self.client.recv(timeout)

    def recv_until(self, kind: str, timeout: float = 3.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            frame = self.client.recv(0.2)
            if frame is None:
                continue
            if frame.get("type") == kind:
                return frame
        raise AssertionError(f"no {kind} frame within {timeout}s")

    def close(self) -> None:
        self.client.close()


# --------------------------------------------------------------- protocol


class TestProtocolFraming:
    def test_roundtrip_every_message(self) -> None:
        messages = [
            protocol.hello(),
            protocol.welcome(1, dict(FAKE_CAPABILITIES),
                             protocol.make_rgb_mode(64, 36),
                             server_id="s1"),
            protocol.welcome(2, dict(FAKE_CAPABILITIES),
                             protocol.make_rgb_mode(64, 36), server_id="s1",
                             terminal=True, terminal_reason="stop", armed=True),
            protocol.arm(session_epoch=1, run_id="r1", lease_ttl_s=1.0,
                               server_id="s1"),
            protocol.armed(session_epoch=1, run_id="r1", lease_s=1.0,
                           generation=1),
            protocol.renew(session_epoch=1, run_id="r1", generation=1,
                                  server_id="s1"),
            protocol.renewed(session_epoch=1, run_id="r1", lease_s=1.0,
                                       generation=1),
            _command(),
            protocol.stop_command(session_epoch=1, command_id="s1", seq=1),
            protocol.ack(session_epoch=1, command_id="c1", seq=0, status="applied"),
            protocol.ack(session_epoch=1, command_id="s1", seq=1,
                         status="already_stopped", reason="stop"),
            protocol.error(code="bad_frame", detail="x"),
            protocol.watchdog(session_epoch=1, reason="command_ttl_expired", ts=1.0),
        ]
        for message in messages:
            assert protocol.decode_frame(protocol.encode_frame(message)) == message

    def test_oversized_frame_rejected_on_encode(self) -> None:
        with pytest.raises(protocol.ProtocolError) as exc:
            protocol.encode_frame({"v": protocol.PROTOCOL_VERSION, "type": "x",
                                   "pad": "a" * (protocol.MAX_FRAME_BYTES + 1)})
        assert exc.value.code == "bad_frame"

    def test_oversized_declared_length_rejected(self) -> None:
        frame = struct.pack(">I", protocol.MAX_FRAME_BYTES + 1) + b"{}"
        with pytest.raises(protocol.ProtocolError):
            protocol.decode_frame(frame)
        frame = struct.pack(">I", 0) + b""
        with pytest.raises(protocol.ProtocolError):
            protocol.decode_frame(frame)

    def test_length_payload_mismatch_rejected(self) -> None:
        payload = b'{"v":1}'
        frame = struct.pack(">I", len(payload) + 5) + payload
        with pytest.raises(protocol.ProtocolError):
            protocol.decode_frame(frame)

    def test_non_json_and_non_object_rejected(self) -> None:
        for payload in (b"not json", b"[1,2,3]", b'"text"'):
            frame = struct.pack(">I", len(payload)) + payload
            with pytest.raises(protocol.ProtocolError):
                protocol.decode_frame(frame)

    def test_partial_prefix_and_partial_frame(self) -> None:
        with pytest.raises(protocol.ProtocolError) as exc:
            protocol.decode_at(b"\x00\x00")
        assert exc.value.detail == "incomplete length prefix"
        frame = protocol.encode_frame(protocol.hello())
        with pytest.raises(protocol.ProtocolError) as exc:
            protocol.decode_at(frame[:-1])
        assert exc.value.detail == "incomplete frame"

    def test_two_frames_in_one_buffer(self) -> None:
        buffer = protocol.encode_frame(protocol.hello()) + protocol.encode_frame(
            protocol.hello())
        first, rest = protocol.decode_at(buffer)
        second, rest = protocol.decode_at(rest)
        assert first["type"] == second["type"] == "hello"
        assert rest == b""

    def test_version_mismatch_rejected(self) -> None:
        message = protocol.hello()
        message["v"] = "dimos.isaac_go2/9.9.9"
        with pytest.raises(protocol.ProtocolError) as exc:
            protocol.validate_hello(message)
        assert exc.value.code == "bad_version"


class TestProtocolValidation:
    @pytest.mark.parametrize("axis,value", [
        ("vx", float("nan")),
        ("vx", float("inf")),
        ("vy", float("-inf")),
        ("vx", True),
        ("vy", "0.2"),
        ("yaw_rate", None),
        ("vx", 0.5000001),
        ("vy", -0.5000001),
        ("yaw_rate", 0.5000001),
        ("vx", 10 ** 400),
    ])
    def test_numeric_field_rejects(self, axis: str, value: Any) -> None:
        message = _command()
        message[axis] = value
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_command(message)

    def test_boundary_values_accepted(self) -> None:
        for value in (0.5, -0.5, 0.0):
            assert protocol.validate_command(_command(vx=value))["vx"] == value

    def test_ttl_bounds(self) -> None:
        for ttl in (0.0, -0.1, protocol.MAX_TTL_S + 0.01):
            message = _command()
            message["ttl_s"] = ttl
            with pytest.raises(protocol.ProtocolError):
                protocol.validate_command(message)
        for ttl in (protocol.MIN_TTL_S, protocol.MAX_TTL_S):
            assert protocol.validate_command(_command(ttl_s=ttl))["ttl_s"] == ttl

    def test_combined_axis_rejected(self) -> None:
        for kwargs in ({"vx": 0.2, "yaw_rate": 0.2},
                       {"vx": 0.2, "vy": 0.1},
                       {"vy": -0.1, "yaw_rate": 0.3}):
            with pytest.raises(protocol.ProtocolError) as exc:
                protocol.validate_command(_command(**kwargs))
            assert "single-axis" in exc.value.detail

    def test_combined_axis_opt_in_is_explicit(self) -> None:
        message = _command(vx=0.2, yaw_rate=0.2)
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_command(message)
        parsed = protocol.validate_command(
            message, allow_combined_axis=True)
        assert parsed["vx"] == 0.2
        assert parsed["yaw_rate"] == 0.2
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_command(
                _command(vx=0.1, vy=0.1, yaw_rate=0.2),
                allow_combined_axis=True)
        # Per-axis caps are still enforced in the opt-in mode.
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_command(
                _command(vx=0.5000001, yaw_rate=0.2),
                allow_combined_axis=True)

    def test_arm_and_renew_validation(self) -> None:
        for lease in (0.0, protocol.MAX_LEASE_S + 0.1):
            with pytest.raises(protocol.ProtocolError):
                protocol.validate_arm({"v": protocol.PROTOCOL_VERSION,
                                       "type": "arm", "session_epoch": 1,
                                       "run_id": "r", "lease_ttl_s": lease})
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_arm({"v": protocol.PROTOCOL_VERSION,
                                   "type": "arm", "session_epoch": 1,
                                   "run_id": "", "lease_ttl_s": 1.0})
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_renew({"v": protocol.PROTOCOL_VERSION,
                                     "type": "renew", "session_epoch": 1,
                                     "run_id": ""})

    def test_capability_flags(self) -> None:
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_capabilities({"laser": True})
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_capabilities({"rgb": 1})
        assert protocol.validate_capabilities({"depth": False}) == {"depth": False}

    def test_rgb_mode_bounds(self) -> None:
        assert protocol.validate_rgb_mode(protocol.make_rgb_mode(640, 360))
        for width, height in ((0, 36), (800, 600), (1280, 720)):
            with pytest.raises(protocol.ProtocolError):
                protocol.validate_rgb_mode(protocol.make_rgb_mode(width, height))

    def test_ack_status_and_error_codes(self) -> None:
        with pytest.raises(protocol.ProtocolError):
            protocol.ack(session_epoch=1, command_id="c", seq=0, status="stopped")
        with pytest.raises(protocol.ProtocolError):
            protocol.error(code="oops", detail="x")
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_watchdog({"v": protocol.PROTOCOL_VERSION,
                                        "type": "watchdog", "session_epoch": 1,
                                        "reason": "", "ts": 1.0})

    def test_image_validation(self) -> None:
        good = protocol.make_image(2, 2, bytes(12))
        assert protocol.validate_image(good, "rgb")["raw"] == bytes(12)
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_image({**good, "data_b64": "!!!"}, "rgb")
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_image({**good, "width": 3}, "rgb")
        for encoding in ("png", "jpeg"):
            with pytest.raises(protocol.ProtocolError):
                protocol.validate_image({**good, "encoding": encoding}, "rgb")
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_image({**good, "channels": 2}, "rgb")

    def test_qualified_front_camera_budget(self) -> None:
        frame = protocol.make_image(640, 360, bytes(640 * 360 * 3))
        assert protocol.validate_image(frame, "rgb")["width"] == 640
        oversized = protocol.make_image(800, 600, bytes(800 * 600 * 3))
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_image(oversized, "rgb")

    def test_calibration_validation(self) -> None:
        calib = protocol.make_calibration(4, 4, 4.0, 4.0, 2.0, 2.0)
        assert protocol.validate_calibration(calib)["K"][0] == 4.0
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_calibration({**calib, "K": [1, 2, 3]})
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_calibration({**calib, "R": [float("nan")] * 9})

    def test_pose_and_tf_validation(self) -> None:
        core = _core(FakeRuntimeBackend())
        _welcome(core)
        frame = core.observation(wall_time=1.0)
        assert protocol.validate_pose(frame["pose"])["frame_id"] == "odom"
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_pose({**frame["pose"], "position": [1, 2]})
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_pose({**frame["pose"],
                                    "orientation": [0, 0, 0.5, 0.5]})
        assert protocol.validate_tf_link(frame["tf"][0], "tf[0]")
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_tf_link({**frame["tf"][0], "rotation": [0, 0, 0, 2]},
                                      "tf[0]")


def _observation(**overrides: Any) -> dict[str, Any]:
    core = _core(FakeRuntimeBackend())
    _welcome(core)
    frame = core.observation(wall_time=time.time())
    frame.update(overrides)
    return frame


class TestObservationSchema:
    def test_valid_observation_passes(self) -> None:
        out = protocol.validate_observation(_observation(),
                                            expected_capabilities=FAKE_CAPABILITIES,
                                            expected_rgb_mode=protocol.make_rgb_mode(64, 36))
        assert out["rgb"]["width"] == 64
        assert out["calibration"]["width"] == 64

    @pytest.mark.parametrize("mutate", [
        lambda f: f.pop("health"),
        lambda f: f["health"].pop("fresh"),
        lambda f: f["health"].pop("observed_rest"),
        lambda f: f.__setitem__("extra_gt", {"goal": [0, 0]}),
        lambda f: f.__setitem__("backend", {"kind": "isaac", "simulated": False}),
        lambda f: f.__setitem__("v", "dimos.isaac_go2/9.9.9"),
        lambda f: f.__setitem__("type", "ack"),
        lambda f: f.__setitem__("pose", {**f["pose"], "orientation": [0, 0, 0.5, 0.5]}),
        lambda f: f["tf"][0].__setitem__("rotation", [0, 0, 0, 2]),
        lambda f: f["rgb"].__setitem__("width", 32),
    ])
    def test_schema_negatives(self, mutate: Callable[[dict], Any]) -> None:
        frame = _observation()
        mutate(frame)
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_observation(frame,
                                          expected_capabilities=FAKE_CAPABILITIES,
                                          expected_rgb_mode=protocol.make_rgb_mode(64, 36))

    def test_declared_rgb_missing_rejected(self) -> None:
        frame = _observation()
        frame.pop("rgb")
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_observation(frame,
                                          expected_capabilities=FAKE_CAPABILITIES,
                                          expected_rgb_mode=protocol.make_rgb_mode(64, 36))

    def test_unsupported_rgb_rejected(self) -> None:
        caps = dict(FAKE_CAPABILITIES)
        caps["rgb"] = False
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_observation(_observation(), expected_capabilities=caps,
                                          expected_rgb_mode=protocol.make_rgb_mode(64, 36))

    def test_calibration_shape_mismatch_rejected(self) -> None:
        frame = _observation()
        frame["calibration"]["width"] = 32
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_observation(frame,
                                          expected_capabilities=FAKE_CAPABILITIES,
                                          expected_rgb_mode=protocol.make_rgb_mode(64, 36))


# ------------------------------------------------------------- server core


class TestServerCore:
    def test_command_before_arm_rejected(self) -> None:
        backend = FakeRuntimeBackend()
        core = _core(backend)
        _welcome(core)
        core.observation(wall_time=time.time())
        out = core.handle(_command(), now=0.1)
        assert out[0]["status"] == "rejected"
        assert out[0]["reason"] == "not_armed"
        assert backend.nonzero_dispatches == 0

    def test_command_requires_fresh_observation(self) -> None:
        clock = _FakeClock(0.0)
        backend = FakeRuntimeBackend()
        core = _core(backend, clock=clock,
                                  observation_freshness_s=0.5)
        _welcome(core)
        _arm(core, now=0.0)
        out = core.handle(_command(), now=0.1)
        assert out[0]["reason"] == "stale_telemetry"
        assert backend.nonzero_dispatches == 0
        core.observation(wall_time=time.time())
        out = core.handle(_command(), now=0.1)
        assert out[-1]["status"] == "applied"

    def test_arm_renew_and_lease_expiry(self) -> None:
        clock = _FakeClock(0.0)
        backend = FakeRuntimeBackend()
        core = _core(backend, clock=clock)
        _welcome(core)
        _arm(core, now=10.0, lease_s=0.5)
        core.observation(wall_time=time.time())
        assert core.handle(_command(), now=10.2)[-1]["status"] == "applied"
        out = core.handle(protocol.renew(session_epoch=1, run_id="run-1", generation=1,
                                      server_id="s1"), now=10.4)
        assert out[0]["type"] == "renewed"
        assert core.handle(_command(command_id="c2", seq=1), now=11.0)[-1]["status"] == "applied"
        watchdog = core.tick(11.5)
        assert watchdog and watchdog[0]["reason"] == "lease_expired"
        assert core.armed is False
        assert backend.velocity == (0.0, 0.0, 0.0)
        out = core.handle(_command(command_id="c3", seq=2), now=11.6)
        assert out[0]["reason"] in ("not_armed", "lease_expired")

    def test_ttl_expiry_is_recoverable(self) -> None:
        backend = FakeRuntimeBackend()
        core = _core(backend)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        core.handle(_command(ttl_s=0.01), now=base)
        assert core.tick(base + 0.02)[0]["reason"] == "command_ttl_expired"
        assert backend.velocity == (0.0, 0.0, 0.0)
        core.observation(wall_time=time.time())
        out = core.handle(_command(command_id="c2", seq=1), now=base + 0.1)
        assert out[-1]["status"] == "applied"
        assert core.armed is True

    def test_stop_priority_and_terminal_latch(self) -> None:
        backend = FakeRuntimeBackend()
        core = _core(backend)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        core.handle(_command(), now=base)
        stop = core.handle(protocol.stop_command(session_epoch=1,
                                                 command_id="s1", seq=1), now=base + 0.1)
        assert stop[0]["status"] == "accepted"
        assert backend.velocity == (0.0, 0.0, 0.0)
        zero_after_stop = backend.zero_dispatches
        repeated = core.handle(protocol.stop_command(session_epoch=1,
                                                     command_id="s2", seq=2),
                               now=base + 0.2)
        assert repeated[0]["status"] == "already_stopped"
        assert backend.zero_dispatches == zero_after_stop
        blocked = core.handle(_command(command_id="c2", seq=3), now=base + 0.3)
        assert blocked[0]["type"] == "error"
        assert blocked[0]["code"] == "bad_state"
        assert backend.nonzero_dispatches == 1

    def test_observed_rest_ack(self) -> None:
        backend = FakeRuntimeBackend()
        core = _core(backend)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        core.handle(_command(), now=base)
        assert core.drain_acks() == []
        core.handle(protocol.stop_command(session_epoch=1,
                                          command_id="s1", seq=1), now=base + 0.1)
        ack = core.drain_acks()
        assert len(ack) == 1 and ack[0]["status"] == "observed_rest"
        assert ack[0]["reason"] == "simulation_velocity_zero"
        assert core.drain_acks() == []

    def test_reset_and_rearm(self) -> None:
        backend = FakeRuntimeBackend()
        core = _core(backend)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        core.handle(_command(), now=base)
        core.handle(protocol.stop_command(session_epoch=1,
                                          command_id="s1", seq=1), now=base + 0.1)
        assert core.reset() == 2
        welcome = _welcome(core)
        assert welcome["session_epoch"] == 2
        assert "terminal" not in welcome
        old = core.handle(_command(epoch=1, seq=5), now=base + 0.2)
        assert old[0]["code"] == "bad_state"
        armed = _arm(core, epoch=2, now=base + 0.3)
        core.observation(wall_time=time.time())
        out = core.handle(_command(epoch=2, command_id="c9", seq=0,
                                   generation=armed["generation"]),
                          now=base + 0.4)
        assert out[-1]["status"] == "applied"

    def test_disconnect_latches(self) -> None:
        backend = FakeRuntimeBackend()
        core = _core(backend)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        core.handle(_command(), now=base)
        core.disconnect()
        assert core.terminal_latched is True
        assert backend.velocity == (0.0, 0.0, 0.0)
        welcome = _welcome(core)
        assert welcome.get("terminal") is True
        assert core.handle(_command(command_id="c2", seq=1), now=base + 0.2)[0]["code"] == "bad_state"

    def test_backend_failure_faults_and_zeroes(self) -> None:
        backend = FakeRuntimeBackend()
        backend.fail_next = True
        core = _core(backend)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        out = core.handle(_command(), now=base)
        assert out[0]["status"] == "accepted"
        assert out[1]["status"] == "rejected"
        assert out[2]["type"] == "watchdog"
        assert core.faulted is True
        assert backend.velocity == (0.0, 0.0, 0.0)
        assert backend.nonzero_dispatches == 0
        blocked = core.handle(_command(command_id="c2", seq=1), now=base + 0.1)
        assert blocked[0]["code"] == "faulted"

    def test_slow_backend_never_reaches_applied(self) -> None:
        clock = _FakeClock(100.0)
        backend = FakeRuntimeBackend(apply_delay_s=0.02)
        core = _core(backend, clock=clock,
                                  backend_timeout_s=1.0)
        _welcome(core)
        _arm(core, now=100.0, lease_s=5.0)
        core.observation(wall_time=time.time())
        # Advance the injected clock past the TTL while apply() completes.
        original_apply = backend.apply

        def slow_apply(vx: float, vy: float, yaw_rate: float,
                       should_abort=None) -> None:
            original_apply(vx, vy, yaw_rate, should_abort=should_abort)
            clock.advance(0.05)

        backend.apply = slow_apply  # type: ignore[method-assign]
        out = core.handle(_command(ttl_s=0.01), now=100.0)
        assert out[0]["status"] == "accepted"
        assert not any(frame.get("status") == "applied" for frame in out)
        assert out[-1]["type"] == "watchdog"
        assert core.faulted is True
        assert backend.velocity == (0.0, 0.0, 0.0)

    def test_backend_timeout_faults(self) -> None:
        backend = FakeRuntimeBackend(apply_delay_s=0.02)
        core = _core(backend, backend_timeout_s=0.005)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        out = core.handle(_command(ttl_s=1.0), now=base)
        assert out[-1]["type"] == "watchdog"
        assert "backend_timeout" in out[-1]["reason"]
        assert core.faulted is True

    def test_bounded_command_id_memory(self) -> None:
        backend = FakeRuntimeBackend()
        core = _core(backend, observation_freshness_s=1e9)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        for i in range(MAX_TRACKED_COMMAND_IDS + 10):
            core.handle(_command(command_id=f"c{i}", seq=i), now=base)
        assert len(core.seen_command_ids) <= MAX_TRACKED_COMMAND_IDS

    def test_stale_telemetry_revokes_current_motion(self) -> None:
        clock = _FakeClock(0.0)
        backend = FakeRuntimeBackend()
        core = _core(backend, clock=clock,
                                  observation_freshness_s=0.5)
        _welcome(core)
        _arm(core, now=0.0)
        core.observation(wall_time=time.time())
        assert core.handle(_command(ttl_s=1.0), now=0.0)[-1]["status"] == "applied"
        clock.advance(0.6)
        out = core.tick(0.6)
        assert out and out[0]["reason"] == "stale_telemetry"
        assert backend.velocity == (0.0, 0.0, 0.0)
        assert core.current is None
        assert core.armed is True  # telemetry loss revokes motion, not the arm

    def test_stop_during_inflight_apply(self) -> None:
        backend = FakeRuntimeBackend(apply_delay_s=0.05)
        core = _core(backend)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        result: dict[str, Any] = {}

        def run_command() -> None:
            result["out"] = core.handle(_command(ttl_s=1.0),
                                        now=time.monotonic())

        thread = threading.Thread(target=run_command)
        thread.start()
        time.sleep(0.01)
        stop = core.handle(protocol.stop_command(session_epoch=1,
                                                 command_id="s1", seq=1),
                           now=time.monotonic())
        thread.join(timeout=2.0)
        assert not thread.is_alive()
        assert stop[0]["status"] == "accepted"
        assert backend.velocity == (0.0, 0.0, 0.0)
        assert core.terminal_latched is True
        blocked = core.handle(_command(command_id="c2", seq=2),
                              now=time.monotonic())
        assert blocked[0]["code"] == "bad_state"

    def test_server_default_deny_and_server_binding(self) -> None:
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)  # default deny-all
        _welcome(core)
        denied = core.handle(protocol.arm(session_epoch=1, run_id="run-1",
                                          lease_ttl_s=1.0,
                                          server_id=core.server_id), now=0.0)
        assert denied[0]["code"] == "not_armed"
        assert backend.nonzero_dispatches == 0
        other = _core()
        _welcome(other)
        wrong = other.handle(protocol.arm(session_epoch=1, run_id="run-1",
                                          lease_ttl_s=1.0,
                                          server_id="not-this-server"), now=0.0)
        assert wrong[0]["code"] == "stale_run"

    def test_rearm_and_run_identity_rejected(self) -> None:
        core = _core()
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        assert core.handle(_command(), now=base)[-1]["status"] == "applied"
        rearm = core.handle(protocol.arm(session_epoch=1, run_id="run-2",
                                         lease_ttl_s=1.0,
                                         server_id=core.server_id), now=base + 0.1)
        assert rearm[0]["code"] == "bad_state"
        wrong_run = core.handle(_command(command_id="c2", seq=1, run_id="run-2",
                                         generation=1), now=base + 0.1)
        assert wrong_run[0]["reason"] == "stale_run"
        wrong_gen = core.handle(_command(command_id="c3", seq=2, run_id="run-1",
                                         generation=99), now=base + 0.1)
        assert wrong_gen[0]["reason"] == "stale_run"

    def test_restart_replay_rejected(self) -> None:
        old = _core()
        _welcome(old)
        _arm(old)
        old_server_id = old.server_id
        new = _core(server_id="s2")
        _welcome(new)
        assert new.server_id != old_server_id
        replay_arm = new.handle(protocol.arm(session_epoch=1, run_id="run-1",
                                             lease_ttl_s=1.0,
                                             server_id=old_server_id), now=0.0)
        assert replay_arm[0]["code"] == "stale_run"
        unarmed = new.handle(_command(), now=0.0)
        assert unarmed[0]["reason"] == "not_armed"

    def test_late_apply_after_cancel_is_discarded(self) -> None:
        backend = FakeRuntimeBackend()
        backend.apply_gate = threading.Event()
        core = _core(backend)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        command_result: dict[str, Any] = {}

        def run_command() -> None:
            command_result["frames"] = core.handle(
                _command(ttl_s=0.5), now=time.monotonic())

        command_thread = threading.Thread(target=run_command)
        command_thread.start()
        assert backend.apply_started.wait(timeout=2.0)
        stop_result: dict[str, Any] = {}

        def run_stop() -> None:
            stop_result["frames"] = core.handle(
                protocol.stop_command(session_epoch=1, command_id="s1", seq=1),
                now=time.monotonic())

        stop_thread = threading.Thread(target=run_stop)
        stop_thread.start()
        time.sleep(0.05)
        backend.apply_gate.set()
        command_thread.join(timeout=2.0)
        stop_thread.join(timeout=2.0)
        assert not command_thread.is_alive() and not stop_thread.is_alive()
        frames = command_result["frames"]
        assert not any(frame.get("status") == "applied" for frame in frames)
        assert any(frame.get("reason") in ("terminal_latched", "stale_run",
                                           "aborted_before_commit")
                   for frame in frames)
        assert stop_result["frames"][0]["status"] == "accepted"
        assert core.terminal_latched is True
        assert core.current is None
        assert backend.velocity == (0.0, 0.0, 0.0)
        # Effect-level assertion: the cooperative backend must NOT have
        # written a nonzero command after the cancel.
        assert backend.nonzero_dispatches == 0
        assert backend.nonzero_effect_times == []

    def test_queued_receipt_lease_expiry(self) -> None:
        clock = _FakeClock(0.0)
        core = _core(clock=clock)
        _welcome(core)
        _arm(core, now=0.0, lease_s=0.1)
        core.observation(wall_time=time.time())
        clock.advance(0.2)  # the command sat in the queue past the lease
        out = core.handle(_command(ttl_s=1.0), now=0.0)
        assert out[0]["reason"] == "lease_expired"
        assert core.armed is False
        assert core.run_generation == 2

    def test_expired_renew_zeroes_before_tick(self) -> None:
        clock = _FakeClock(0.0)
        backend = FakeRuntimeBackend()
        core = _core(backend, clock=clock)
        _welcome(core)
        _arm(core, now=0.0, lease_s=0.1)
        core.observation(wall_time=time.time())
        assert core.handle(_command(ttl_s=1.0), now=0.0)[-1]["status"] == "applied"
        assert backend.velocity == (0.2, 0.0, 0.0)
        clock.advance(0.2)
        out = core.handle(protocol.renew(session_epoch=1, run_id="run-1",
                                         generation=1, server_id="s1"), now=0.2)
        assert out[0]["code"] == "lease_expired"
        # Zeroed immediately by renew, not at the next watchdog tick.
        assert backend.velocity == (0.0, 0.0, 0.0)
        assert core.armed is False and core.current is None

    def test_expired_arm_zeroes_before_rearm(self) -> None:
        clock = _FakeClock(0.0)
        backend = FakeRuntimeBackend()
        core = _core(backend, clock=clock)
        _welcome(core)
        _arm(core, now=0.0, lease_s=0.1)
        core.observation(wall_time=time.time())
        core.handle(_command(ttl_s=1.0), now=0.0)
        clock.advance(0.2)
        armed = core.handle(protocol.arm(session_epoch=1, run_id="run-2",
                                         lease_ttl_s=1.0, server_id="s1"), now=0.2)
        assert armed[0]["type"] == "armed"
        assert backend.velocity == (0.0, 0.0, 0.0)  # old run zeroed first
        assert core.run_generation == armed[0]["generation"]

    def test_renew_and_command_replay_after_restart(self) -> None:
        old = _core(server_id="s1")
        _welcome(old)
        _arm(old, now=0.0)
        new = _core(server_id="s2")
        _welcome(new)
        _arm(new, now=0.0)
        old_renew = new.handle(protocol.renew(session_epoch=1, run_id="run-1",
                                              generation=1, server_id="s1"),
                               now=0.1)
        assert old_renew[0]["code"] == "stale_run"
        old_cmd = new.handle(_command(command_id="old", seq=0, server_id="s1"),
                             now=0.1)
        assert old_cmd[0]["reason"] == "stale_run"
        wrong_gen = new.handle(protocol.renew(session_epoch=1, run_id="run-1",
                                              generation=99, server_id="s2"),
                               now=0.1)
        assert wrong_gen[0]["code"] == "stale_run"

    def test_expired_inflight_deadline_is_enforced(self) -> None:
        clock = _FakeClock(0.0)
        backend = FakeRuntimeBackend()
        backend.apply_gate = threading.Event()
        core = _core(backend, clock=clock)
        _welcome(core)
        _arm(core, now=0.0, lease_s=5.0)
        core.observation(wall_time=time.time())
        result: dict[str, Any] = {}

        def run_command() -> None:
            result["frames"] = core.handle(_command(ttl_s=0.1), now=0.0)

        thread = threading.Thread(target=run_command)
        thread.start()
        assert backend.apply_started.wait(timeout=2.0)
        clock.advance(0.2)
        timer = threading.Timer(0.1, backend.apply_gate.set)
        timer.start()
        watchdog = core.tick(0.2)
        timer.cancel()
        assert any(frame.get("reason") == "command_ttl_expired"
                   for frame in watchdog)
        thread.join(timeout=2.0)
        assert not thread.is_alive()
        assert not any(frame.get("status") == "applied"
                       for frame in result["frames"])
        assert backend.velocity == (0.0, 0.0, 0.0)
        assert core.current is None
        assert backend.nonzero_dispatches == 0
        assert backend.nonzero_effect_times == []

    def test_noncooperative_backend_reports_stop_unconfirmed(self) -> None:
        backend = FakeRuntimeBackend(cooperative=False)
        backend.apply_gate = threading.Event()
        core = _core(backend)
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        result: dict[str, Any] = {}

        def run_command() -> None:
            result["frames"] = core.handle(_command(ttl_s=0.5), now=time.monotonic())

        command_thread = threading.Thread(target=run_command)
        command_thread.start()
        assert backend.apply_started.wait(timeout=2.0)
        stop_result: dict[str, Any] = {}

        def run_stop() -> None:
            stop_result["frames"] = core.handle(
                protocol.stop_command(session_epoch=1, command_id="s1", seq=1),
                now=time.monotonic())

        stop_thread = threading.Thread(target=run_stop)
        stop_thread.start()
        time.sleep(0.05)
        backend.apply_gate.set()
        command_thread.join(timeout=2.0)
        stop_thread.join(timeout=2.0)
        assert not command_thread.is_alive() and not stop_thread.is_alive()
        stop = stop_result["frames"]
        assert stop[0]["status"] == "accepted"
        # The noncooperative fixture did write; the server must not claim a
        # confirmed stop and must report the unconfirmed state.
        assert backend.nonzero_dispatches == 1
        assert core.faulted is True
        assert core.fault_reason == "stop_unconfirmed"
        assert any(frame.get("reason") == "stop_unconfirmed"
                   for frame in result["frames"] if frame.get("type") == "watchdog")

    def test_denied_renew_revokes_and_zeroes(self) -> None:
        class RevokingAuthority:
            allow = True

            def authorize(self, run_id: str, server_id: str) -> bool:
                return self.allow

        authority = RevokingAuthority()
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend, authority=authority, server_id="s1")
        base = time.monotonic()
        _welcome(core)
        _arm(core, now=base)
        core.observation(wall_time=time.time())
        assert core.handle(_command(ttl_s=1.0), now=base)[-1]["status"] == "applied"
        assert backend.velocity == (0.2, 0.0, 0.0)
        authority.allow = False
        out = core.handle(protocol.renew(session_epoch=1, run_id="run-1",
                                         generation=1, server_id="s1"), now=base + 0.1)
        assert out[0]["code"] == "not_armed"
        assert backend.velocity == (0.0, 0.0, 0.0)
        assert core.armed is False
        assert core.current is None

    def test_shutdown_reports_unconfirmed_stop(self, tmp_path: Any) -> None:
        core = _core()
        server = IsaacGo2Server(f"unix://{tmp_path}/shutdown.sock", core)
        acquired = threading.Event()
        release = threading.Event()

        def hold_lock() -> None:
            with core._backend_lock:
                acquired.set()
                release.wait(timeout=3.0)

        holder = threading.Thread(target=hold_lock)
        holder.start()
        try:
            assert acquired.wait(timeout=2.0)
            errors = server.shutdown()
            assert any(error.startswith("stop_unconfirmed") for error in errors)
        finally:
            release.set()
            holder.join(timeout=2.0)

    def test_observation_labels_truth_and_has_no_gt(self) -> None:
        core = _core(FakeRuntimeBackend())
        _welcome(core)
        frame = core.observation(wall_time=100.0)
        assert set(frame).issubset(protocol.OBSERVATION_KEYS)
        assert frame["backend"] == {"kind": "fake", "simulated": True}
        assert frame["health"]["fresh"] is True
        assert frame["rgb"]["width"] == 64
        assert "depth" not in frame and "imu" not in frame
        for key in ("goal", "goals", "oracle", "scene", "ground_truth",
                    "gt", "target", "collision", "task"):
            assert key not in frame
        assert core.gt_never_emitted is True

    def test_real_backend_is_explicitly_not_run(self) -> None:
        backend = IsaacRuntimeBackend()
        assert backend.status == "NOT_RUN"
        with pytest.raises(NotImplementedError):
            backend.apply(0.1, 0.0, 0.0)
        with pytest.raises(NotImplementedError):
            backend.stop()
        core = _core(backend)
        with pytest.raises(NotImplementedError):
            core.advance_simulation(0.1)


# ------------------------------------------------------------- client core


class TestClientCore:
    def _client(self, freshness_s: float = 1.0,
                capabilities: dict[str, bool] | None = None
                ) -> tuple[IsaacGo2ClientCore, LoopbackLink, dict[str, Any]]:
        link = LoopbackLink()
        client = IsaacGo2ClientCore(link.send, freshness_s=freshness_s)
        welcome = protocol.welcome(
            1, capabilities or dict(FAKE_CAPABILITIES),
            protocol.make_rgb_mode(64, 36), server_id="s1")
        client.on_frame(welcome)
        return client, link, welcome

    def _observation(self, core: IsaacGo2ServerCore,
                     wall_time: float | None = None) -> dict[str, Any]:
        return core.observation(wall_time=wall_time)

    def test_hello_and_welcome(self) -> None:
        link = LoopbackLink()
        client = IsaacGo2ClientCore(link.send)
        client.hello()
        assert link.take_client_frame()["type"] == "hello"
        client.on_frame(protocol.welcome(7, {"rgb": True},
                                         protocol.make_rgb_mode(4, 4),
                                         server_id="s1"))
        assert client.connected is True
        assert client.session_epoch == 7
        assert client.capabilities == {"rgb": True}

    def test_arm_flow(self) -> None:
        client, link, _ = self._client()
        client.arm("run-1", lease_ttl_s=1.0)
        frame = link.take_client_frame()
        assert frame["type"] == "arm" and frame["run_id"] == "run-1"
        assert frame["server_id"] == "s1"
        assert client.armed is False  # request sent, not yet confirmed
        assert client.pending_run_id == "run-1"
        client.on_frame(protocol.armed(session_epoch=1, run_id="run-1", lease_s=1.0,
                                           generation=1))
        assert client.armed is True
        assert client.run_id == "run-1"
        assert client.run_generation == 1
        assert client.pending_run_id is None

    def test_arm_before_welcome_rejected(self) -> None:
        client = IsaacGo2ClientCore(lambda message: None)
        with pytest.raises(IsaacGo2ConnectionError):
            client.arm("run-1")

    def test_unexpected_armed_run_rejected(self) -> None:
        client, _, _ = self._client()
        client.arm("run-1")
        with pytest.raises(IsaacGo2ConnectionError):
            client.on_frame(protocol.armed(session_epoch=1, run_id="run-2",
                                           lease_s=1.0, generation=1))

    def test_nonzero_requires_arm_and_fresh_observation(self) -> None:
        core = _core(FakeRuntimeBackend())
        _welcome(core)
        client, link, _ = self._client()
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(0.2, 0.0, 0.0)
        client.arm("run-1")
        link.take_client_frame()
        client.on_frame(protocol.armed(session_epoch=1, run_id="run-1", lease_s=1.0,
                                           generation=1))
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(0.2, 0.0, 0.0)
        event = client.on_frame(core.observation(wall_time=time.time()))
        assert event is not None and event["stale"] is False
        client.send_velocity(0.2, 0.0, 0.0)
        frame = link.take_client_frame()
        assert frame["type"] == "command"
        assert frame["run_id"] == "run-1" and frame["generation"] == 1

    def test_stop_latches_before_send(self) -> None:
        client, link, _ = self._client()
        client.arm("run-1")
        link.take_client_frame()
        client.on_frame(protocol.armed(session_epoch=1, run_id="run-1", lease_s=1.0,
                                           generation=1))
        assert client.armed is True
        client.send_stop()
        assert client.terminal is True
        assert client.armed is False
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(0.0, 0.0, 0.0)
        assert link.take_client_frame()["type"] == "stop"

    def test_stop_latch_survives_send_failure(self) -> None:
        def broken_send(message: dict) -> None:
            raise TransportError("broken pipe")

        client = IsaacGo2ClientCore(broken_send)
        client.on_frame(protocol.welcome(1, dict(FAKE_CAPABILITIES),
                                         protocol.make_rgb_mode(64, 36),
                                         server_id="s1"))
        with pytest.raises(TransportError):
            client.send_stop()
        assert client.terminal is True
        assert client.armed is False

    def test_terminal_ack_latches(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        _welcome(core)
        client, link, _ = self._client()
        client.arm("run-1")
        link.take_client_frame()
        client.on_frame(protocol.armed(session_epoch=1, run_id="run-1",
                                       lease_s=1.0, generation=1))
        client.on_frame(core.observation(wall_time=time.time()))
        client.send_velocity(0.2, 0.0, 0.0)
        sent = link.take_client_frame()
        client.on_frame(protocol.ack(session_epoch=1,
                                     command_id=sent["command_id"],
                                     seq=sent["seq"], status="rejected",
                                     reason="terminal_latched:stop"))
        assert client.terminal is True
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(0.2, 0.0, 0.0)

    def test_observation_freshness_and_sequence(self) -> None:
        core = _core(FakeRuntimeBackend())
        _welcome(core)
        client, _, _ = self._client(freshness_s=1.0)
        fresh = client.on_frame(core.observation(wall_time=100.0), now=100.5)
        assert fresh is not None and fresh["stale"] is False
        stale_age = client.on_frame(core.observation(wall_time=101.0), now=103.0)
        assert stale_age is not None and stale_age["stale"] is True
        assert stale_age["reason"] == "stale_age"
        assert client.ready_for_motion is False
        future = client.on_frame(core.observation(wall_time=200.0), now=103.0)
        assert future["reason"] == "future"
        frame = core.observation(wall_time=103.0)
        ok = client.on_frame(frame, now=103.1)
        assert ok is not None and ok["stale"] is False
        out_of_order = client.on_frame(frame, now=103.2)
        assert out_of_order["reason"] == "out_of_order"
        assert client.ready_for_motion is False

    def test_stale_capture_cannot_extend_freshness(self) -> None:
        core = _core(FakeRuntimeBackend())
        _welcome(core)
        client, _, _ = self._client(freshness_s=1.0)
        client.on_frame(core.observation(wall_time=100.0), now=100.2)
        client.arm("run-1")
        client.on_frame(protocol.armed(session_epoch=1, run_id="run-1", lease_s=5.0,
                                           generation=1))
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(0.2, 0.0, 0.0, now=102.0)
        # A stale observation received later must not restore readiness.
        client.on_frame(core.observation(wall_time=100.0), now=101.9)
        assert client.ready_for_motion is False

    def test_epoch_change_resets_sequence(self) -> None:
        core = _core(FakeRuntimeBackend())
        _welcome(core)
        client, _, _ = self._client()
        client.on_frame(core.observation(wall_time=time.time()))
        core.reset()
        _welcome(core)
        client.on_frame(protocol.welcome(2, dict(FAKE_CAPABILITIES),
                                         protocol.make_rgb_mode(64, 36),
                                         server_id="s1"))
        event = client.on_frame(core.observation(wall_time=time.time()))
        assert event is not None and event["stale"] is False

    def test_ack_epoch_mismatch_rejected(self) -> None:
        client, _, _ = self._client()
        with pytest.raises(IsaacGo2ConnectionError):
            client.on_frame(protocol.ack(session_epoch=9, command_id="c",
                                         seq=0, status="applied"))

    def test_missing_declared_rgb_is_a_violation(self) -> None:
        core = _core(FakeRuntimeBackend())
        _welcome(core)
        caps = dict(FAKE_CAPABILITIES)
        client, _, _ = self._client(capabilities=caps)
        frame = core.observation(wall_time=time.time())
        frame.pop("rgb")
        with pytest.raises(protocol.ProtocolError):
            client.on_frame(frame)

    def test_watchdog_lease_expired_clears_armed(self) -> None:
        client, _, _ = self._client()
        client.arm("run-1")
        client.on_frame(protocol.armed(session_epoch=1, run_id="run-1", lease_s=1.0,
                                           generation=1))
        assert client.armed is True
        client.on_frame(protocol.watchdog(session_epoch=1,
                                          reason="lease_expired", ts=1.0))
        assert client.armed is False

    def test_concurrent_commands_are_serialized(self) -> None:
        core = _core(FakeRuntimeBackend())
        _welcome(core)
        client, link, _ = self._client()
        client.arm("run-1")
        link.take_client_frame()
        client.on_frame(protocol.armed(session_epoch=1, run_id="run-1", lease_s=5.0,
                                           generation=1))
        client.on_frame(core.observation(wall_time=time.time()))
        barrier = threading.Barrier(4)

        def worker() -> None:
            barrier.wait()
            for _ in range(10):
                client.send_velocity(0.1, 0.0, 0.0)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5.0)
        frames = [frame for frame in link.client_out if frame["type"] == "command"]
        assert len(frames) == 40
        assert sorted(frame["seq"] for frame in frames) == list(range(1, 41))

    def test_client_error_memory_is_bounded(self) -> None:
        client, _, _ = self._client()
        for _ in range(100):
            client.on_frame(protocol.error(code="bad_message", detail="x"))
        assert len(client.status()["errors"]) <= 64
        assert len(client.errors) <= 64

    def test_stale_ack_is_ignored(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        _welcome(core)
        client, link, _ = self._client()
        client.arm("run-1")
        link.take_client_frame()
        client.on_frame(protocol.armed(session_epoch=1, run_id="run-1",
                                       lease_s=1.0, generation=1))
        client.on_frame(core.observation(wall_time=time.time()))
        client.send_velocity(0.2, 0.0, 0.0)
        sent = link.take_client_frame()
        stale = protocol.ack(session_epoch=1, command_id="not-ours", seq=0,
                             status="rejected", reason="stale_run")
        client.on_frame(stale)
        assert client.last_ack is None
        matching = protocol.ack(session_epoch=1, command_id=sent["command_id"],
                                seq=sent["seq"], status="applied")
        client.on_frame(matching)
        assert client.last_ack is not None
        assert client.last_ack["status"] == "applied"

    def test_delayed_arm_after_cancel_does_not_rearm(self) -> None:
        client, _, _ = self._client()
        client.arm("run-1")
        client.send_stop()
        assert client.terminal is True
        client.on_frame(protocol.armed(session_epoch=1, run_id="run-1",
                                       lease_s=1.0, generation=1))
        assert client.armed is False

    def test_link_lost_blocks_commands(self) -> None:
        client, link, _ = self._client()
        client.link_lost()
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(0.0, 0.0, 0.0)
        assert link.client_out == []


# ------------------------------------------------------------- transport


class TestTransportEndpoint:
    def test_loopback_only(self) -> None:
        assert parse_endpoint("unix:///tmp/x.sock") == ("unix", "/tmp/x.sock")
        assert parse_endpoint("127.0.0.1:9000") == ("tcp", 9000)
        assert parse_endpoint("localhost:9000") == ("tcp", 9000)
        for endpoint in ("192.168.1.5:9000", "0.0.0.0:9000",
                         "example.com:9000", "unix://relative.sock",
                         "127.0.0.1:0", "127.0.0.1:notaport"):
            with pytest.raises(TransportError):
                parse_endpoint(endpoint)

    def test_server_refuses_non_loopback(self) -> None:
        core = _core(FakeRuntimeBackend())
        server = IsaacGo2Server("0.0.0.0:9000", core)
        with pytest.raises(ValueError):
            server._bind()
        server.shutdown()

    def test_full_queue_shutdown_does_not_block(self, tmp_path: Any) -> None:
        core = _core()
        server = IsaacGo2Server(f"unix://{tmp_path}/q.sock", core)
        for i in range(16):
            server._commands.put_nowait((_command(command_id=f"q{i}", seq=i), 0.0))
        started = time.monotonic()
        errors = server.shutdown()
        assert time.monotonic() - started < 5.0
        assert errors == []

    def test_bind_refuses_existing_endpoint(self, tmp_path: Any) -> None:
        path = str(tmp_path / "owned.sock")
        owner = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        owner.bind(path)
        owner.listen(1)
        try:
            server = IsaacGo2Server(f"unix://{path}", _core())
            with pytest.raises(ValueError):
                server._bind()
            assert os.path.exists(path)  # never unlinked by us
        finally:
            owner.close()
            os.unlink(path)

    def test_cleanup_does_not_unlink_replaced_endpoint(self, tmp_path: Any) -> None:
        path = str(tmp_path / "replaced.sock")
        server = IsaacGo2Server(f"unix://{path}", _core())
        srv = server._bind()
        os.unlink(path)
        replacement = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        replacement.bind(path)
        replacement.listen(1)
        try:
            srv.close()
            server.shutdown()
            assert os.path.exists(path)  # a different inode owns it
        finally:
            replacement.close()
            os.unlink(path)

    def test_main_requires_fake(self) -> None:
        with pytest.raises(SystemExit) as exc:
            server_main([])
        assert "M3-01C" in str(exc.value)


# ------------------------------------------------------------ loopback


class TestSocketLoopback:
    def _server(self, tmp_path: Any, core: IsaacGo2ServerCore) -> tuple[IsaacGo2Server, str]:
        path = str(tmp_path / "go2.sock")
        endpoint = f"unix://{path}"
        server = IsaacGo2Server(endpoint, core, tick_s=0.02,
                                sim_rate_hz=50, observation_hz=20)
        server.start_background()
        assert _wait_for(lambda: getattr(server, "_srv", None) is not None
                         and os.path.exists(path))
        return server, endpoint

    def test_end_to_end_authorized_motion_and_streams(self, tmp_path: Any) -> None:
        backend = FakeRuntimeBackend()
        core = _core(backend)
        server, endpoint = self._server(tmp_path, core)
        module = IsaacGo2Connection(endpoint=endpoint, ttl_s=0.5,
                                    freshness_s=2.0, lease_ttl_s=2.0)
        transport = _MemoryTransport()
        module.cmd_vel.transport = transport
        odom: list[Any] = []
        tf: list[Any] = []
        images: list[Any] = []
        infos: list[Any] = []
        module.odom.subscribe(odom.append)
        module.tf.subscribe(tf.append)
        module.color_image.subscribe(images.append)
        module.camera_info.subscribe(infos.append)
        module.start()
        try:
            assert _wait_for(lambda: module.status()["ready_for_motion"])
            # No motion before an explicit authorization/arm.
            transport.broadcast(None, Twist(linear=Vector3(0.2, 0.0, 0.0)))
            time.sleep(0.15)
            assert backend.nonzero_dispatches == 0
            # Deny-all default still blocks arming.
            assert module.arm("run-1")["armed"] is False
            module.authority = _AllowAll()
            armed_request = module.arm("run-1")
            assert armed_request["request_sent"] is True
            assert armed_request["armed"] is False  # confirmed by ACK only
            assert _wait_for(lambda: module.status()["armed"])
            assert (os.stat(endpoint[len("unix://"):]).st_mode & 0o777) == 0o600
            transport.broadcast(None, Twist(linear=Vector3(0.2, 0.0, 0.0)))
            assert _wait_for(lambda: backend.nonzero_dispatches >= 1)
            nonzero_before = backend.nonzero_dispatches
            transport.broadcast(None, Twist(
                linear=Vector3(0.2, 0.0, 0.0), angular=Vector3(0.0, 0.0, 0.2)))
            transport.broadcast(None, Twist(linear=Vector3(2.0, 0.0, 0.0)))
            time.sleep(0.1)
            assert backend.nonzero_dispatches == nonzero_before
            assert _wait_for(lambda: bool(odom) and bool(tf) and bool(images)
                             and bool(infos))
            assert odom[-1].ts > 1e9  # wall-clock convention, not sim time 0
            assert images[-1].frame_id == "camera_optical"
            assert infos[-1].frame_id == "camera_optical"
            assert images[-1].data.shape == (36, 64, 3)
            frames = {(t.frame_id, t.child_frame_id) for t in tf[-1].transforms}
            # REWORK-01: no fabricated camera TF for a backend that did not
            # measure one; only the server-reported odom->base_link remains.
            assert frames == {("odom", "base_link")}
            cancel = module.cancel()
            assert cancel["request_sent"] is True
            assert cancel["terminal"] is True  # local latch, not a server claim
            assert _wait_for(lambda: core.terminal_latched)
            assert backend.velocity == (0.0, 0.0, 0.0)
            nonzero_after_stop = backend.nonzero_dispatches
            transport.broadcast(None, Twist(linear=Vector3(0.2, 0.0, 0.0)))
            time.sleep(0.1)
            assert backend.nonzero_dispatches == nonzero_after_stop
            assert module.status()["terminal"] is True
            assert module.arm("run-2")["armed"] is False  # terminal latch
        finally:
            module.stop()
            errors = server.shutdown()
            assert errors == []
            assert not os.path.exists(endpoint[len("unix://"):])

    def test_socket_flood_does_not_starve_watchdog(self, tmp_path: Any) -> None:
        backend = FakeRuntimeBackend()
        core = _core(backend)
        server, endpoint = self._server(tmp_path, core)
        client = _RawClient(endpoint)
        try:
            client.send(protocol.hello())
            welcome = client.recv_until("welcome")
            assert welcome["session_epoch"] == 1
            client.send(protocol.arm(session_epoch=1, run_id="r1",
                                     lease_ttl_s=2.0,
                                     server_id=welcome["server_id"]))
            client.recv_until("armed")
            client.recv_until("observation")
            client.send(_command(ttl_s=0.05, run_id="r1", generation=1))
            accepted = client.recv_until("ack")
            assert accepted["status"] in ("accepted", "applied")
            # Drain acks/observations so the flood measures ingress, not a
            # full socket buffer; the watchdog runs independently.
            drain_stop = threading.Event()

            def drain() -> None:
                while not drain_stop.is_set():
                    try:
                        client.client.recv(0.1)
                    except TransportError:
                        return

            drainer = threading.Thread(target=drain, daemon=True)
            drainer.start()
            for _ in range(100):
                client.send(_command(ttl_s=0.05, run_id="r1", generation=1))
            assert _wait_for(lambda: core.current is None and
                             backend.velocity == (0.0, 0.0, 0.0), timeout=2.0)
            drain_stop.set()
            drainer.join(timeout=1.0)
        finally:
            client.close()
            assert server.shutdown() == []

    def test_malformed_prefix_closes_connection(self, tmp_path: Any) -> None:
        server, endpoint = self._server(tmp_path, _core(FakeRuntimeBackend()))
        client = _RawClient(endpoint)
        try:
            client.send(protocol.hello())
            client.recv_until("welcome")
            client.client._sock.sendall(struct.pack(">I", 0))
            error = client.recv_until("error")
            assert error["code"] == "bad_frame"
            with pytest.raises(TransportError):
                client.client.recv(1.0)
        finally:
            client.close()
            assert server.shutdown() == []

    def test_partial_frame_overflow_closes(self, tmp_path: Any) -> None:
        server, endpoint = self._server(tmp_path, _core(FakeRuntimeBackend()))
        client = _RawClient(endpoint)
        try:
            client.send(protocol.hello())
            client.recv_until("welcome")
            client.client._sock.sendall(struct.pack(">I", protocol.MAX_FRAME_BYTES))
            client.client._sock.sendall(b"\x00" * (protocol.MAX_FRAME_BYTES + 1))
            error = client.recv_until("error")
            assert error["code"] == "bad_frame"
            assert "assembly buffer" in error["detail"]
        finally:
            client.close()
            assert server.shutdown() == []

    def test_peer_close_disconnects_and_latches(self, tmp_path: Any) -> None:
        core = _core(FakeRuntimeBackend())
        server, endpoint = self._server(tmp_path, core)
        client = _RawClient(endpoint)
        try:
            client.send(protocol.hello())
            client.recv_until("welcome")
            client.close()
            assert _wait_for(lambda: core.terminal_latched, timeout=2.0)
        finally:
            client.close()
            assert server.shutdown() == []

    def test_backend_failure_over_socket(self, tmp_path: Any) -> None:
        backend = FakeRuntimeBackend()
        backend.fail_next = True
        core = _core(backend)
        server, endpoint = self._server(tmp_path, core)
        client = _RawClient(endpoint)
        try:
            client.send(protocol.hello())
            welcome = client.recv_until("welcome")
            client.send(protocol.arm(session_epoch=1, run_id="r1",
                                     lease_ttl_s=2.0,
                                     server_id=welcome["server_id"]))
            client.recv_until("armed")
            client.recv_until("observation")
            client.send(_command(ttl_s=0.5, run_id="r1", generation=1))
            watchdog = client.recv_until("watchdog")
            assert watchdog["reason"] == "backend_failure"
            assert core.faulted is True
            assert backend.velocity == (0.0, 0.0, 0.0)
            assert backend.nonzero_dispatches == 0
        finally:
            client.close()
            assert server.shutdown() == []


    def test_cli_process_fake_lifecycle(self, tmp_path: Any) -> None:
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))))
        path = str(tmp_path / "cli.sock")
        endpoint = f"unix://{path}"
        env = dict(os.environ)
        env["PYTHONPATH"] = repo_root
        proc = subprocess.Popen(
            [sys.executable, "-m", "dimos.simulation.isaac_go2.server",
             "--fake", "--endpoint", endpoint, "--allow-run", "r1"],
            cwd=repo_root, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True)
        client = None
        try:
            assert _wait_for(lambda: os.path.exists(path), timeout=20.0)
            client = _RawClient(endpoint)
            client.send(protocol.hello())
            welcome = client.recv_until("welcome")
            client.send(protocol.arm(session_epoch=1, run_id="r1",
                                     lease_ttl_s=5.0,
                                     server_id=welcome["server_id"]))
            client.recv_until("armed")
            client.recv_until("observation")
            client.send(_command(ttl_s=0.3, run_id="r1", generation=1,
                                 server_id=welcome["server_id"]))
            frames = []
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                frame = client.recv(0.2)
                if frame and frame.get("type") == "ack":
                    frames.append(frame)
                    if frame.get("status") == "applied":
                        break
            assert any(frame.get("status") == "applied" for frame in frames)
            # Actual TTL expiry: wait for the fake to report observed rest,
            # then prove a fresh authorized command is accepted.
            expired = False
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                frame = client.recv(0.2)
                if (frame and frame.get("type") == "observation"
                        and frame.get("health", {}).get("observed_rest")):
                    expired = True
                    break
            assert expired
            client.send(_command(command_id="c2", seq=1, ttl_s=0.3,
                                 run_id="r1", generation=1,
                                 server_id=welcome["server_id"]))
            frames = []
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                frame = client.recv(0.2)
                if frame and frame.get("type") == "ack":
                    frames.append(frame)
                    if frame.get("status") == "applied":
                        break
            assert any(frame.get("status") == "applied" for frame in frames)
            client.send(protocol.stop_command(session_epoch=1,
                                              command_id="s1", seq=2))
            stop_ack = client.recv_until("ack")
            assert stop_ack["status"] in ("accepted", "already_stopped")
            client.close()
            proc.send_signal(signal.SIGINT)
            assert proc.wait(timeout=10.0) == 0
            assert not os.path.exists(path)
        finally:
            if client is not None:
                client.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5.0)


class TestImportIsolation:
    def test_no_isaac_or_hardware_imports(self) -> None:
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))))
        code = "\n".join([
            "import sys",
            f"sys.path.insert(0, {repo_root!r})",
            "import dimos.simulation.isaac_go2",
            "from dimos.simulation.isaac_go2 import connection, protocol, server, transport",
            "forbidden = ('torch', 'isaacsim', 'isaaclab', 'omni', 'pxr',",
            "             'vln_benchmark', 'unitree_sdk2py', 'unitree_legged_sdk', 'webrtc')",
            "loaded = [name for name in forbidden if name in sys.modules]",
            "print(','.join(loaded))",
        ])
        proc = subprocess.run([sys.executable, "-I", "-c", code],
                              capture_output=True, text=True, timeout=120)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() == ""


# --------------------------------------------------------- scope guards


class TestScopeGuards:
    def test_no_trainer_or_benchmark_runtime_dependency(self) -> None:
        import dimos.simulation.isaac_go2.connection as connection_module
        import dimos.simulation.isaac_go2.protocol as protocol_module
        import dimos.simulation.isaac_go2.server as server_module
        for module in (connection_module, protocol_module, server_module):
            with open(module.__file__, encoding="utf-8") as handle:
                source = handle.read()
            for forbidden in ("vln_benchmark", "go2_velocity_policy",
                              "unitree.go2.connection", "MovementManager",
                              "tele_cmd_vel"):
                assert forbidden not in source, (module.__name__, forbidden)

    def test_model_agnostic_backend_boundary(self) -> None:
        backend = IsaacRuntimeBackend()
        assert backend.status == "NOT_RUN"
        doc = IsaacRuntimeBackend.__doc__ or ""
        assert "pretrained" in doc
        assert "S1" not in doc

    def test_no_gt_field_helpers_in_protocol(self) -> None:
        names = dir(protocol)
        for forbidden in ("goal", "oracle", "ground_truth", "scene"):
            assert not any(forbidden in name.lower() for name in names)

    def test_fake_capabilities_do_not_pretend(self) -> None:
        assert FAKE_CAPABILITIES["depth"] is False
        assert FAKE_CAPABILITIES["imu"] is False
        assert FAKE_CAPABILITIES["rgb"] is True

    def test_wire_frames_are_json_not_pickle(self) -> None:
        frame = protocol.encode_frame(protocol.hello())
        payload = frame[4:]
        assert json.loads(payload.decode("utf-8"))["type"] == "hello"
        assert math.isfinite(protocol.MAX_TTL_S)
