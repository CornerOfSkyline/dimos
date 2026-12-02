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

No Isaac, torch or hardware is imported anywhere in this module; the import
isolation test proves it in a fresh interpreter.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import math
import os
import struct
import subprocess
import sys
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
    FakeRuntimeBackend,
    IsaacGo2Server,
    IsaacGo2ServerCore,
    IsaacRuntimeBackend,
    main as server_main,
)
from dimos.simulation.isaac_go2.transport import (
    LoopbackLink,
    TransportError,
    parse_endpoint,
)

OBSERVATION_KEYS = {
    "v", "type", "session_epoch", "seq", "sim_time_s", "wall_time_s",
    "backend", "health", "pose", "tf", "rgb", "calibration",
}


def _wait_for(predicate: Callable[[], bool], timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _welcome(core: IsaacGo2ServerCore) -> dict[str, Any]:
    out = core.handle(protocol.hello(), now=0.0)
    assert out and out[0]["type"] == "welcome"
    return out[0]


def _command(epoch: int = 1, command_id: str = "c1", seq: int = 0,
             vx: float = 0.2, vy: float = 0.0, yaw_rate: float = 0.0,
             ttl_s: float = 0.5) -> dict[str, Any]:
    return protocol.command(session_epoch=epoch, command_id=command_id, seq=seq,
                            vx=vx, vy=vy, yaw_rate=yaw_rate, ttl_s=ttl_s)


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


# --------------------------------------------------------------- protocol


class TestProtocolFraming:
    def test_roundtrip_every_message(self) -> None:
        messages = [
            protocol.hello(),
            protocol.welcome(1, dict(FAKE_CAPABILITIES)),
            protocol.welcome(2, dict(FAKE_CAPABILITIES), terminal=True,
                             terminal_reason="stop"),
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
    ])
    def test_numeric_field_rejects(self, axis: str, value: Any) -> None:
        message = _command()
        message[axis] = value
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_command(message)

    def test_boundary_values_accepted(self) -> None:
        for value in (0.5, -0.5, 0.0):
            cmd = protocol.validate_command(_command(vx=value))
            assert cmd["vx"] == value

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

    def test_identity_fields_required(self) -> None:
        for field, value in (("command_id", ""), ("command_id", 5),
                             ("seq", True), ("seq", "0"),
                             ("session_epoch", 0), ("session_epoch", 1.5)):
            message = _command()
            message[field] = value
            with pytest.raises(protocol.ProtocolError):
                protocol.validate_command(message)

    def test_capability_flags(self) -> None:
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_capabilities({"laser": True})
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_capabilities({"rgb": 1})
        assert protocol.validate_capabilities({"depth": False}) == {"depth": False}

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
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_image({**good, "channels": 1}, "rgb")

    def test_qualified_front_camera_budget(self) -> None:
        frame = protocol.make_image(640, 360, bytes(640 * 360 * 3))
        assert protocol.validate_image(frame, "rgb")["width"] == 640
        oversized = protocol.make_image(800, 600, bytes(800 * 600 * 3))
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_image(oversized, "rgb")

    def test_calibration_validation(self) -> None:
        calib = protocol.make_calibration(4, 4, 4.0, 4.0, 2.0, 2.0)
        out = protocol.validate_calibration(calib)
        assert out["K"][0] == 4.0
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_calibration({**calib, "K": [1, 2, 3]})
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_calibration({**calib, "R": [float("nan")] * 9})

    def test_pose_validation(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        _welcome(core)
        pose = core.observation(wall_time=1.0)["pose"]
        assert protocol.validate_pose(pose)["frame_id"] == "odom"
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_pose({**pose, "position": [1, 2]})
        with pytest.raises(protocol.ProtocolError):
            protocol.validate_pose({**pose, "orientation": [0, 0, float("inf"), 1]})


# ------------------------------------------------------------- server core


class TestServerCore:
    def test_hello_welcome_capabilities(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        welcome = _welcome(core)
        assert welcome["session_epoch"] == 1
        assert welcome["capabilities"]["rgb"] is True
        assert welcome["capabilities"]["depth"] is False
        assert welcome["capabilities"]["imu"] is False
        assert "terminal" not in welcome

    def test_command_accepted_and_applied(self) -> None:
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        out = core.handle(_command(), now=10.0)
        assert [frame["status"] for frame in out] == ["accepted", "applied"]
        assert backend.nonzero_dispatches == 1
        assert backend.velocity == (0.2, 0.0, 0.0)

    def test_zero_command_counts_separately(self) -> None:
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        core.handle(_command(vx=0.0), now=10.0)
        assert backend.zero_dispatches == 1
        assert backend.nonzero_dispatches == 0

    def test_command_before_hello_not_ready(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        out = core.handle(_command(), now=10.0)
        assert out[0]["type"] == "error"
        assert out[0]["code"] == "not_ready"

    def test_duplicate_and_out_of_order(self) -> None:
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        core.handle(_command(command_id="c1", seq=0), now=10.0)
        duplicate_seq = core.handle(_command(command_id="c2", seq=0), now=10.0)
        assert duplicate_seq[0]["status"] == "rejected"
        assert duplicate_seq[0]["reason"] == "duplicate_or_out_of_order"
        duplicate_id = core.handle(_command(command_id="c1", seq=1), now=10.0)
        assert duplicate_id[0]["status"] == "rejected"
        assert duplicate_id[0]["reason"] == "duplicate_command_id"
        later = core.handle(_command(command_id="c3", seq=5), now=10.0)
        assert later[-1]["status"] == "applied"
        replayed = core.handle(_command(command_id="c4", seq=6), now=10.0)
        assert replayed[-1]["status"] == "applied"
        older = core.handle(_command(command_id="c0", seq=3), now=10.0)
        assert older[0]["status"] == "rejected"
        assert backend.nonzero_dispatches == 3

    def test_wrong_session_epoch_rejected(self) -> None:
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        out = core.handle(_command(epoch=2), now=10.0)
        assert out[0]["type"] == "error"
        assert out[0]["code"] == "bad_state"
        assert backend.nonzero_dispatches == 0

    def test_ttl_watchdog_zeroes_and_prevents_replay(self) -> None:
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        core.handle(_command(ttl_s=0.01), now=10.0)
        assert core.tick(10.005) == []
        nonzero_before = backend.nonzero_dispatches
        watchdog = core.tick(10.02)
        assert watchdog and watchdog[0]["reason"] == "command_ttl_expired"
        assert backend.velocity == (0.0, 0.0, 0.0)
        assert backend.zero_dispatches == 1
        core.advance_simulation(1.0)
        assert backend.pose == (0.0, 0.0, 0.0)
        assert backend.nonzero_dispatches == nonzero_before
        assert core.tick(11.0) == []
        # TTL expiry is not terminal: a fresh command is accepted.
        out = core.handle(_command(command_id="c2", seq=1), now=11.0)
        assert out[-1]["status"] == "applied"

    def test_stop_priority_and_idempotent_latch(self) -> None:
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        core.handle(_command(), now=10.0)
        stop = core.handle(protocol.stop_command(session_epoch=1,
                                                 command_id="s1", seq=1), now=10.1)
        assert stop[0]["status"] == "accepted"
        assert backend.velocity == (0.0, 0.0, 0.0)
        zero_after_stop = backend.zero_dispatches
        nonzero_after_stop = backend.nonzero_dispatches
        repeated = core.handle(protocol.stop_command(session_epoch=1,
                                                     command_id="s2", seq=2),
                               now=10.2)
        assert repeated[0]["status"] == "already_stopped"
        assert backend.zero_dispatches == zero_after_stop
        blocked = core.handle(_command(command_id="c2", seq=3), now=10.3)
        assert blocked[0]["status"] == "rejected"
        assert blocked[0]["reason"].startswith("terminal_latched")
        assert backend.nonzero_dispatches == nonzero_after_stop
        assert backend.velocity == (0.0, 0.0, 0.0)

    def test_stale_epoch_stop_is_rejected(self) -> None:
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        core.handle(_command(), now=10.0)
        out = core.handle(protocol.stop_command(session_epoch=9,
                                                command_id="s1", seq=1), now=10.1)
        assert out[0]["type"] == "error"
        assert backend.velocity == (0.2, 0.0, 0.0)
        assert core.terminal_latched is False

    def test_terminal_reset_rearms_with_new_epoch(self) -> None:
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        core.handle(_command(), now=10.0)
        core.handle(protocol.stop_command(session_epoch=1,
                                          command_id="s1", seq=1), now=10.1)
        assert core.reset() == 2
        assert core.terminal_latched is False
        assert core.ready is False
        before_hello = core.handle(_command(epoch=1, seq=5), now=10.2)
        assert before_hello[0]["code"] == "not_ready"
        welcome = _welcome(core)
        assert welcome["session_epoch"] == 2
        assert "terminal" not in welcome
        old = core.handle(_command(epoch=1, seq=5), now=10.2)
        assert old[0]["code"] == "bad_state"
        out = core.handle(_command(epoch=2, command_id="c9", seq=0), now=10.3)
        assert out[-1]["status"] == "applied"
        assert backend.velocity == (0.2, 0.0, 0.0)

    def test_disconnect_latches_until_reset(self) -> None:
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        core.handle(_command(), now=10.0)
        core.disconnect()
        assert core.terminal_latched is True
        assert core.terminal_reason == "disconnect"
        assert backend.velocity == (0.0, 0.0, 0.0)
        welcome = _welcome(core)
        assert welcome.get("terminal") is True
        assert welcome.get("terminal_reason") == "disconnect"
        blocked = core.handle(_command(command_id="c2", seq=1), now=10.2)
        assert blocked[0]["status"] == "rejected"
        core.reset()
        welcome = _welcome(core)
        assert not welcome.get("terminal", False)

    def test_backend_failure_fail_closed(self) -> None:
        backend = FakeRuntimeBackend()
        backend.fail_next = True
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        out = core.handle(_command(), now=10.0)
        assert out[0]["status"] == "accepted"
        assert out[1]["status"] == "rejected"
        assert out[1]["reason"].startswith("backend_failure")
        assert out[2]["type"] == "watchdog"
        assert core.terminal_latched is True
        assert backend.velocity == (0.0, 0.0, 0.0)
        assert backend.nonzero_dispatches == 0
        blocked = core.handle(_command(command_id="c2", seq=1), now=10.1)
        assert blocked[0]["status"] == "rejected"
        assert backend.nonzero_dispatches == 0

    def test_slow_backend_expires_on_receiver_clock(self) -> None:
        backend = FakeRuntimeBackend(apply_delay_s=0.02)
        core = IsaacGo2ServerCore(backend)
        _welcome(core)
        core.handle(_command(ttl_s=0.01), now=10.0)
        assert core.tick(10.015) and core.tick(10.015) == []
        assert core.current is None
        assert backend.velocity == (0.0, 0.0, 0.0)

    def test_observation_labels_truth_and_has_no_gt(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        _welcome(core)
        frame = core.observation(wall_time=100.0, rgb=bytes(4 * 4 * 3))
        assert set(frame).issubset(OBSERVATION_KEYS)
        assert frame["backend"] == {"kind": "fake", "simulated": True}
        assert frame["health"]["fresh"] is True
        assert "calibration" in frame
        assert "depth" not in frame and "imu" not in frame
        for key in ("goal", "goals", "oracle", "scene", "ground_truth",
                    "gt", "target", "collision", "task"):
            assert key not in frame
        assert core.gt_never_emitted is True

    def test_observed_rest_distinguishes_ack_from_motion(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        _welcome(core)
        idle = core.observation(wall_time=100.0)
        assert idle["health"]["observed_rest"] is True  # fixture starts at rest
        core.handle(_command(), now=10.0)
        held = core.observation(wall_time=100.1)
        assert held["health"]["observed_rest"] is False
        assert core.drain_acks() == []  # no rest ACK while a command is held
        stop = core.handle(protocol.stop_command(session_epoch=1,
                                                 command_id="s1", seq=1), now=10.1)
        assert stop[0]["status"] == "accepted"  # an ACK, not a physical claim
        rest_ack = core.drain_acks()
        assert len(rest_ack) == 1
        assert rest_ack[0]["status"] == "observed_rest"
        assert rest_ack[0]["reason"] == "simulation_velocity_zero"
        assert core.drain_acks() == []  # emitted once per stop
        rest = core.observation(wall_time=100.2)
        assert rest["health"]["observed_rest"] is True

    def test_real_backend_is_explicitly_not_run(self) -> None:
        backend = IsaacRuntimeBackend()
        assert backend.status == "NOT_RUN"
        with pytest.raises(NotImplementedError):
            backend.apply(0.1, 0.0, 0.0)
        with pytest.raises(NotImplementedError):
            backend.stop()
        core = IsaacGo2ServerCore(backend)
        with pytest.raises(NotImplementedError):
            core.advance_simulation(0.1)


# ------------------------------------------------------------- client core


class TestClientCore:
    def _client(self, freshness_s: float = 1.0,
                capabilities: dict[str, bool] | None = None
                ) -> tuple[IsaacGo2ClientCore, LoopbackLink]:
        link = LoopbackLink()
        client = IsaacGo2ClientCore(link.send, freshness_s=freshness_s)
        client.on_frame(protocol.welcome(1, capabilities or dict(FAKE_CAPABILITIES)))
        return client, link

    def test_hello_and_welcome(self) -> None:
        link = LoopbackLink()
        client = IsaacGo2ClientCore(link.send)
        client.hello()
        assert link.take_client_frame()["type"] == "hello"
        client.on_frame(protocol.welcome(7, {"rgb": True}))
        assert client.connected is True
        assert client.session_epoch == 7
        assert client.capabilities == {"rgb": True}

    def test_stale_welcome_epoch_rejected(self) -> None:
        link = LoopbackLink()
        client = IsaacGo2ClientCore(link.send)
        client.on_frame(protocol.welcome(5, dict(FAKE_CAPABILITIES)))
        with pytest.raises(IsaacGo2ConnectionError):
            client.on_frame(protocol.welcome(4, dict(FAKE_CAPABILITIES)))

    def test_ack_epoch_mismatch_rejected(self) -> None:
        client, _ = self._client()
        with pytest.raises(IsaacGo2ConnectionError):
            client.on_frame(protocol.ack(session_epoch=9, command_id="c",
                                         seq=0, status="applied"))

    def test_command_requires_welcome(self) -> None:
        client = IsaacGo2ClientCore(lambda message: None)
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(0.0, 0.0, 0.0)
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_stop()

    def test_local_bounds_combined_axis_and_finite(self) -> None:
        client, link = self._client()
        client.on_frame(protocol.welcome(1, dict(FAKE_CAPABILITIES)))
        sent = len(link.client_out)
        for args in ((1.0, 0.0, 0.0), (0.0, 0.0, 2.0),
                     (0.2, 0.0, 0.2), (0.6, 0.0, 0.0)):
            with pytest.raises(IsaacGo2ConnectionError):
                client.send_velocity(*args)
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(float("nan"), 0.0, 0.0)
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(True, 0.0, 0.0)
        assert len(link.client_out) == sent

    def test_terminal_welcome_blocks_commands(self) -> None:
        link = LoopbackLink()
        client = IsaacGo2ClientCore(link.send)
        client.on_frame(protocol.welcome(1, dict(FAKE_CAPABILITIES),
                                         terminal=True, terminal_reason="disconnect"))
        with pytest.raises(IsaacGo2ConnectionError) as exc:
            client.send_velocity(0.2, 0.0, 0.0)
        assert "terminal" in str(exc.value)
        assert len(link.client_out) == 0
        stop_id = client.send_stop()
        assert stop_id.startswith("stop-1-")

    def test_terminal_rejection_latches(self) -> None:
        client, _ = self._client()
        client.on_frame(protocol.ack(session_epoch=1, command_id="c", seq=0,
                                     status="rejected",
                                     reason="terminal_latched:stop"))
        assert client.terminal is True
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(0.2, 0.0, 0.0)

    def test_observation_freshness_and_sequence(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        _welcome(core)
        client, _ = self._client(freshness_s=1.0)
        fresh = client.on_frame(core.observation(wall_time=100.0), now=100.5)
        assert fresh is not None and fresh["stale"] is False
        stale_age = client.on_frame(core.observation(wall_time=101.0), now=103.0)
        assert stale_age is not None and stale_age["stale"] is True
        assert stale_age["reason"] == "stale_age"
        frame = core.observation(wall_time=103.0)
        ok = client.on_frame(frame, now=103.1)
        assert ok is not None and ok["stale"] is False
        out_of_order = client.on_frame(frame, now=103.2)
        assert out_of_order["stale"] is True
        assert out_of_order["reason"] == "out_of_order"
        assert client.observations == 3
        assert client.dropped_observations == 2

    def test_unhealthy_observation_dropped(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        _welcome(core)
        frame = core.observation(wall_time=100.0)
        frame["health"]["fresh"] = False
        client, _ = self._client()
        event = client.on_frame(frame, now=100.1)
        assert event["stale"] is True
        assert event["reason"] == "stale"

    def test_stale_telemetry_blocks_nonzero_command(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        _welcome(core)
        client, link = self._client(freshness_s=1.0)
        client.on_frame(core.observation(wall_time=100.0), now=100.2)
        client.send_velocity(0.2, 0.0, 0.0, now=100.5)  # fresh enough
        assert link.take_client_frame()["type"] == "command"
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(0.2, 0.0, 0.0, now=102.0)
        # Zero/stop stay available: a stop is never gated on telemetry.
        client.send_velocity(0.0, 0.0, 0.0, now=102.0)
        assert link.take_client_frame()["type"] == "command"
        client.send_stop()
        assert link.take_client_frame()["type"] == "stop"

    def test_link_lost_blocks_commands(self) -> None:
        client, link = self._client()
        client.link_lost()
        with pytest.raises(IsaacGo2ConnectionError):
            client.send_velocity(0.0, 0.0, 0.0)
        assert link.client_out == []

    def test_unsupported_capability_payload_rejected(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        _welcome(core)
        caps = dict(FAKE_CAPABILITIES)
        caps["rgb"] = False
        client, _ = self._client(capabilities=caps)
        frame = core.observation(wall_time=100.0, rgb=bytes(4 * 4 * 3))
        with pytest.raises(IsaacGo2ConnectionError):
            client.on_frame(frame, now=100.1)

    def test_unsupported_calibration_rejected(self) -> None:
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        _welcome(core)
        caps = dict(FAKE_CAPABILITIES)
        caps["calibration"] = False
        client, _ = self._client(capabilities=caps)
        with pytest.raises(IsaacGo2ConnectionError):
            client.on_frame(core.observation(wall_time=100.0), now=100.1)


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
        core = IsaacGo2ServerCore(FakeRuntimeBackend())
        with pytest.raises(ValueError):
            IsaacGo2Server("0.0.0.0:9000", core).serve_forever()

    def test_main_requires_fake(self) -> None:
        with pytest.raises(SystemExit) as exc:
            server_main([])
        assert "M3-01C" in str(exc.value)


class TestSocketLoopback:
    def test_end_to_end_lifecycle(self, tmp_path: Any) -> None:
        path = str(tmp_path / "go2.sock")
        endpoint = f"unix://{path}"
        backend = FakeRuntimeBackend()
        core = IsaacGo2ServerCore(backend)
        server = IsaacGo2Server(endpoint, core, tick_s=0.02)
        server.start_background()
        assert _wait_for(lambda: os.path.exists(path))

        module = IsaacGo2Connection(endpoint=endpoint, ttl_s=0.5, freshness_s=5.0)
        transport = _MemoryTransport()
        module.cmd_vel.transport = transport
        module.start()
        try:
            assert _wait_for(lambda: module.status()["connected"])
            assert _wait_for(lambda: module.status()["last_fresh_wall"] is not None)

            transport.broadcast(None, Twist(linear=Vector3(0.2, 0.0, 0.0)))
            assert _wait_for(lambda: backend.nonzero_dispatches >= 1)
            assert backend.velocity == (0.2, 0.0, 0.0)

            nonzero_before = backend.nonzero_dispatches
            transport.broadcast(None, Twist(
                linear=Vector3(0.2, 0.0, 0.0), angular=Vector3(0.0, 0.0, 0.2)))
            transport.broadcast(None, Twist(linear=Vector3(2.0, 0.0, 0.0)))
            time.sleep(0.1)
            assert backend.nonzero_dispatches == nonzero_before

            module.stop()
            assert _wait_for(lambda: core.terminal_latched)
            assert backend.velocity == (0.0, 0.0, 0.0)
            assert module._thread is not None and not module._thread.is_alive()
            assert module.status()["connected"] is False
        finally:
            module.stop()
            server.shutdown()
            assert _wait_for(lambda: server._thread is not None
                             and not server._thread.is_alive(), timeout=5.0)
            assert not os.path.exists(path)  # transport cleanup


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
            "             'unitree_sdk2py', 'unitree_legged_sdk', 'webrtc')",
            "loaded = [name for name in forbidden if name in sys.modules]",
            "print(','.join(loaded))",
        ])
        proc = subprocess.run([sys.executable, "-I", "-c", code],
                              capture_output=True, text=True, timeout=120)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() == ""


# --------------------------------------------------------- scope guards


class TestScopeGuards:
    def test_connection_has_no_second_motion_authority_import(self) -> None:
        import dimos.simulation.isaac_go2.connection as connection_module
        source = open(connection_module.__file__, encoding="utf-8").read()
        assert "unitree.go2.connection" not in source
        assert "MovementManager" not in source
        assert "tele_cmd_vel" not in source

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
