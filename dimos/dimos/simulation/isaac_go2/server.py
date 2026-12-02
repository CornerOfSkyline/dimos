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

"""Isaac Go2 server skeleton (simulation-only, separate-process boundary).

The real Isaac Sim binding is NOT implemented here (M3-01C). This module
provides the deterministic server core, the fake runtime backend used for
offline tests, and a Unix-socket skeleton that owns the Isaac-side process
boundary. The fake backend is explicitly labelled fixture data; it is never
a navigation result or a physical claim.

Server responsibilities (frozen):
  * owns physics stepping (the Dimos side never steps);
  * owns command hold, TTL on a monotonic clock, and the watchdog;
  * zeroes the command on TTL expiry, disconnect, backend failure and stop;
  * latches a terminal stop until an explicit reset (new session epoch);
  * rejects stale/out-of-order/cross-session traffic;
  * never emits goal/scene/oracle ground truth to the online side.
"""

from __future__ import annotations

import argparse
import math
import os
import socket
import threading
import time
from typing import Any

from dimos.simulation.isaac_go2 import protocol

# Capabilities the fake fixture provides. Depth/IMU are deliberately absent so
# the client cannot pretend they exist.
FAKE_CAPABILITIES = {
    "rgb": True,
    "depth": False,
    "imu": False,
    "tf": True,
    "odometry": True,
    "calibration": True,
}


class BackendError(RuntimeError):
    """The runtime backend failed; the server must zero and latch."""


class FakeRuntimeBackend:
    """Deterministic kinematic fixture for offline tests (NOT navigation).

    It integrates the accepted command over its own simulated time. It exists
    to test the command/telemetry contract; it is not a locomotion model and
    must never be reported as a benchmark or physical result.
    """

    kind = "fake"
    simulated = True

    def __init__(self, apply_delay_s: float = 0.0) -> None:
        self.pose = (0.0, 0.0, 0.0)  # x, y, yaw
        self.velocity = (0.0, 0.0, 0.0)  # vx, vy, yaw_rate
        self.sim_time_s = 0.0
        self.zero_dispatches = 0
        self.nonzero_dispatches = 0
        self.fail_next = False
        self.apply_delay_s = apply_delay_s

    def apply(self, vx: float, vy: float, yaw_rate: float) -> None:
        if self.apply_delay_s:
            time.sleep(self.apply_delay_s)
        if self.fail_next:
            self.fail_next = False
            raise BackendError("injected backend failure")
        self.velocity = (vx, vy, yaw_rate)
        if vx == 0.0 and vy == 0.0 and yaw_rate == 0.0:
            self.zero_dispatches += 1
        else:
            self.nonzero_dispatches += 1

    def stop(self) -> None:
        self.velocity = (0.0, 0.0, 0.0)
        self.zero_dispatches += 1

    def advance(self, dt: float) -> None:
        vx, vy, wz = self.velocity
        x, y, yaw = self.pose
        self.pose = (
            x + (vx * math.cos(yaw) - vy * math.sin(yaw)) * dt,
            y + (vx * math.sin(yaw) + vy * math.cos(yaw)) * dt,
            yaw + wz * dt,
        )
        self.sim_time_s += dt


class IsaacRuntimeBackend:
    """Placeholder for the real Isaac runtime (M3-01C live gate)."""

    kind = "isaac"
    simulated = True
    status = "NOT_RUN"

    def apply(self, vx: float, vy: float, yaw_rate: float) -> None:
        raise NotImplementedError(
            "the real Isaac backend is M3-01C scope; M3-01B is offline only")

    def stop(self) -> None:
        raise NotImplementedError(
            "the real Isaac backend is M3-01C scope; M3-01B is offline only")

    def advance(self, dt: float) -> None:
        raise NotImplementedError(
            "the real Isaac backend is M3-01C scope; M3-01B is offline only")


class IsaacGo2ServerCore:
    """Transport-agnostic server state machine (deterministic, thread-free).

    All deadlines are receiver-side monotonic-clock values supplied by the
    caller; simulation time is only ever reported inside observations.
    """

    def __init__(self, backend: FakeRuntimeBackend | IsaacRuntimeBackend,
                 capabilities: dict[str, bool] | None = None) -> None:
        self.backend = backend
        self.capabilities = dict(capabilities or FAKE_CAPABILITIES)
        self.session_epoch = 0
        self.ready = False
        self.terminal_latched = False
        self.terminal_reason: str | None = None
        self.last_seq = -1
        self.seen_command_ids: set[str] = set()
        self.current: dict[str, Any] | None = None
        self.observation_seq = 0
        self.zero_dispatches = 0
        self.nonzero_dispatches = 0
        #: Stop command awaiting a simulation-side observed-rest ACK.
        self.rest_ack: dict[str, Any] | None = None
        self.gt_never_emitted = True  # protocol emits no GT fields, by design

    # -- lifecycle -----------------------------------------------------

    def hello(self) -> dict[str, Any]:
        if self.session_epoch == 0:
            self.session_epoch = 1
        self.ready = True
        return protocol.welcome(
            self.session_epoch, self.capabilities,
            terminal=self.terminal_latched,
            terminal_reason=self.terminal_reason)

    def reset(self) -> int:
        """Explicit rearm: new session epoch; the old commands are void."""
        self.backend.stop()
        self.zero_dispatches += 1
        self.session_epoch += 1
        self.terminal_latched = False
        self.terminal_reason = None
        self.last_seq = -1
        self.seen_command_ids.clear()
        self.current = None
        self.rest_ack = None
        self.ready = False
        return self.session_epoch

    def disconnect(self) -> None:
        """Client vanished: zero, latch terminal, require a reset to rearm."""
        if not self.terminal_latched:
            self.backend.stop()
            self.zero_dispatches += 1
        self.terminal_latched = True
        self.terminal_reason = "disconnect"
        self.current = None
        self.rest_ack = None
        self.ready = False

    # -- command path --------------------------------------------------

    def handle(self, message: dict[str, Any], now: float) -> list[dict[str, Any]]:
        try:
            kind = message.get("type")
            if kind == "hello":
                protocol.validate_hello(message)
                return [self.hello()]
            if kind == "command":
                return self._command(message, now)
            if kind == "stop":
                return self._stop(message, now)
            return [protocol.error(code="bad_message",
                                   detail=f"unsupported message type {kind!r}")]
        except protocol.ProtocolError as exc:
            return [protocol.error(code=exc.code, detail=exc.detail)]

    def _require_session(self, frame_epoch: int) -> dict[str, Any] | None:
        if frame_epoch != self.session_epoch:
            return protocol.error(
                code="bad_state",
                detail=f"stale session epoch {frame_epoch} != {self.session_epoch}")
        return None

    def _command(self, message: dict[str, Any], now: float) -> list[dict[str, Any]]:
        cmd = protocol.validate_command(message)
        if not self.ready:
            return [protocol.error(code="not_ready",
                                   detail="no live session; hello first")]
        err = self._require_session(cmd["session_epoch"])
        if err is not None:
            return [err]
        if self.terminal_latched:
            return [protocol.ack(session_epoch=self.session_epoch,
                                 command_id=cmd["command_id"], seq=cmd["seq"],
                                 status="rejected",
                                 reason=f"terminal_latched:{self.terminal_reason}")]
        if cmd["seq"] <= self.last_seq:
            return [protocol.ack(session_epoch=self.session_epoch,
                                 command_id=cmd["command_id"], seq=cmd["seq"],
                                 status="rejected",
                                 reason="duplicate_or_out_of_order")]
        if cmd["command_id"] in self.seen_command_ids:
            return [protocol.ack(session_epoch=self.session_epoch,
                                 command_id=cmd["command_id"], seq=cmd["seq"],
                                 status="rejected", reason="duplicate_command_id")]
        out: list[dict[str, Any]] = [protocol.ack(
            session_epoch=self.session_epoch, command_id=cmd["command_id"],
            seq=cmd["seq"], status="accepted")]
        try:
            self.backend.apply(cmd["vx"], cmd["vy"], cmd["yaw_rate"])
        except BackendError as exc:
            self.backend.stop()
            self.zero_dispatches += 1
            self.terminal_latched = True
            self.terminal_reason = "backend_failure"
            self.current = None
            out.append(protocol.ack(session_epoch=self.session_epoch,
                                    command_id=cmd["command_id"], seq=cmd["seq"],
                                    status="rejected", reason=f"backend_failure:{exc}"))
            out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                         reason="backend_failure", ts=now))
            return out
        self.last_seq = cmd["seq"]
        self.seen_command_ids.add(cmd["command_id"])
        self.current = {**cmd, "deadline": now + cmd["ttl_s"]}
        if cmd["vx"] == 0.0 and cmd["vy"] == 0.0 and cmd["yaw_rate"] == 0.0:
            self.zero_dispatches += 1
        else:
            self.nonzero_dispatches += 1
        out.append(protocol.ack(session_epoch=self.session_epoch,
                                command_id=cmd["command_id"], seq=cmd["seq"],
                                status="applied"))
        return out

    def _stop(self, message: dict[str, Any], now: float) -> list[dict[str, Any]]:
        cmd = protocol.validate_stop(message)
        err = self._require_session(cmd["session_epoch"])
        if err is not None:
            return [err]
        already = self.terminal_latched
        if not already:
            self.backend.stop()
            self.zero_dispatches += 1
            self.rest_ack = {"command_id": cmd["command_id"], "seq": cmd["seq"]}
        self.terminal_latched = True
        self.terminal_reason = "stop"
        self.current = None
        return [protocol.ack(session_epoch=self.session_epoch,
                             command_id=cmd["command_id"], seq=cmd["seq"],
                             status="already_stopped" if already else "accepted",
                             reason="stop")]

    def drain_acks(self) -> list[dict[str, Any]]:
        """Simulation-side observed-rest ACK, once the backend reports rest.

        This is telemetry, not a physical stop/arrival claim: it is emitted
        only when the backend's own velocity is exactly zero after a stop.
        """
        if self.rest_ack is None:
            return []
        velocity = getattr(self.backend, "velocity", None)
        if velocity is None:
            return []
        try:
            if any(float(value) != 0.0 for value in velocity):
                return []
        except (TypeError, ValueError):
            return []
        ack = protocol.ack(session_epoch=self.session_epoch,
                           command_id=self.rest_ack["command_id"],
                           seq=self.rest_ack["seq"], status="observed_rest",
                           reason="simulation_velocity_zero")
        self.rest_ack = None
        return [ack]

    # -- stepping / watchdog / observations ---------------------------

    def advance_simulation(self, dt: float) -> float:
        """Advance the fake fixture by *dt* (the real backend is M3-01C).

        The held command is the only source of motion: after stop, TTL expiry
        or a terminal latch ``current`` is None and the backend velocity is
        zero, so motion cannot resume without a fresh command.
        """
        if not isinstance(self.backend, FakeRuntimeBackend):
            raise NotImplementedError(
                "stepping a real Isaac backend is M3-01C scope")
        self.backend.advance(dt)
        return self.backend.sim_time_s

    def tick(self, now: float) -> list[dict[str, Any]]:
        if self.terminal_latched or self.current is None:
            return []
        if now <= self.current["deadline"]:
            return []
        self.backend.stop()
        self.zero_dispatches += 1
        self.current = None
        return [protocol.watchdog(session_epoch=self.session_epoch,
                                  reason="command_ttl_expired", ts=now)]

    def observation(self, wall_time: float | None = None, *, rgb: bytes | None = None,
                    width: int = 4, height: int = 4) -> dict[str, Any]:
        """Build one observation frame; simulator truth is labelled.

        ``wall_time`` is a wall-clock stamp for online freshness checks; the
        TTL/watchdog path uses the receiver monotonic clock instead. No
        goal/scene/oracle fields exist in this message by construction.
        """
        wall_time = time.time() if wall_time is None else wall_time
        x, y, yaw = self.backend.pose  # type: ignore[attr-defined]
        velocity = self.backend.velocity  # type: ignore[attr-defined]
        observed_rest = (velocity == (0.0, 0.0, 0.0) and self.current is None)
        frame: dict[str, Any] = {
            "v": protocol.PROTOCOL_VERSION, "type": "observation",
            "session_epoch": self.session_epoch,
            "seq": self.observation_seq,
            "sim_time_s": self.backend.sim_time_s,  # type: ignore[attr-defined]
            "wall_time_s": wall_time,
            "backend": {"kind": self.backend.kind, "simulated": True},
            "health": {"fresh": True, "stale_s": 0.0,
                       "observed_rest": observed_rest},
            "pose": {
                "frame_id": "odom", "child_frame_id": "base_link",
                "position": [x, y, 0.0],
                "orientation": [0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0)],
                "sim_time_s": self.backend.sim_time_s,  # type: ignore[attr-defined]
            },
            "tf": [{
                "frame_id": "odom", "child_frame_id": "base_link",
                "translation": [x, y, 0.0],
                "rotation": [0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0)],
                "ts": self.backend.sim_time_s,  # type: ignore[attr-defined]
            }],
        }
        if self.capabilities.get("calibration"):
            frame["calibration"] = protocol.make_calibration(
                width, height, fx=width, fy=width, cx=width / 2.0, cy=height / 2.0)
        if rgb is not None:
            if not self.capabilities.get("rgb"):
                raise ValueError("rgb supplied but the capability is disabled")
            frame["rgb"] = protocol.make_image(width, height, rgb)
        self.observation_seq += 1
        return frame


# --------------------------------------------------------------- skeleton


class IsaacGo2Server:
    """Unix-socket skeleton owning the Isaac-side process boundary.

    One client at a time (the Dimos connection). Bounded reads; the watchdog
    tick runs on the caller thread while the socket is idle.
    """

    def __init__(self, endpoint: str, core: IsaacGo2ServerCore,
                 tick_s: float = 0.05) -> None:
        self.endpoint = endpoint
        self.core = core
        self.tick_s = tick_s
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def _handle_client(self, conn: socket.socket) -> None:
        buffer = b""
        conn.settimeout(self.tick_s)
        while not self._stop.is_set():
            try:
                data = conn.recv(65536)
            except TimeoutError:
                now = time.monotonic()
                for frame in self.core.tick(now):
                    conn.sendall(protocol.encode_frame(frame))
                if self.core.ready:
                    conn.sendall(protocol.encode_frame(
                        self.core.observation(time.time())))
                    for ack in self.core.drain_acks():
                        conn.sendall(protocol.encode_frame(ack))
                continue
            except OSError:
                break
            if not data:
                break
            buffer += data
            while True:
                try:
                    message, buffer = protocol.decode_at(buffer)
                except protocol.ProtocolError as exc:
                    if exc.detail in ("incomplete frame", "incomplete length prefix"):
                        break
                    conn.sendall(protocol.encode_frame(
                        protocol.error(code=exc.code, detail=exc.detail)))
                    break
                out = self.core.handle(message, time.monotonic())
                for frame in out:
                    conn.sendall(protocol.encode_frame(frame))
        self.core.disconnect()
        conn.close()

    def serve_forever(self) -> None:
        unix_path: str | None = None
        if self.endpoint.startswith("unix://"):
            unix_path = self.endpoint[len("unix://"):]
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(unix_path)
        else:
            host, _, port = self.endpoint.partition(":")
            if host not in ("127.0.0.1", "localhost"):
                raise ValueError("simulation endpoint must be loopback-only")
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((host, int(port)))
        srv.listen(1)
        try:
            while not self._stop.is_set():
                try:
                    conn, _ = srv.accept()
                except OSError:
                    break
                with conn:
                    self._handle_client(conn)
        finally:
            srv.close()
            if unix_path is not None:
                try:
                    os.unlink(unix_path)
                except FileNotFoundError:
                    pass

    def start_background(self) -> None:
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        try:
            if self.endpoint.startswith("unix://"):
                path = self.endpoint[len("unix://"):]
                client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    client.connect(path)
                finally:
                    client.close()
            else:
                host, _, port = self.endpoint.partition(":")
                client = socket.create_connection((host, int(port)), timeout=0.5)
                client.close()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isaac Go2 server skeleton (fake backend)")
    parser.add_argument("--endpoint", default="unix:///tmp/dimos_isaac_go2.sock")
    parser.add_argument("--fake", action="store_true",
                        help="offline deterministic fake backend (required in M3-01B)")
    args = parser.parse_args(argv)
    if not args.fake:
        raise SystemExit("M3-01C scope: the real Isaac backend is not available here; "
                         "use --fake for offline tests")
    core = IsaacGo2ServerCore(FakeRuntimeBackend())
    IsaacGo2Server(args.endpoint, core).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
