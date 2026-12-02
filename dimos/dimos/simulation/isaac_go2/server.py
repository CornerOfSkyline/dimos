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
offline tests, and the socket/worker skeleton that owns the Isaac-side
process boundary. The fake backend is explicitly labelled fixture data; it
is never a navigation result or a physical claim.

Server responsibilities (frozen):
  * owns physics stepping (the Dimos side never steps);
  * requires an explicit simulation-only arm/lease and its own fresh
    observations before any nonzero command is applied;
  * owns command hold, TTL on a monotonic clock, and a watchdog that runs
    independently of socket ingress;
  * zeroes the command on TTL expiry, lease expiry, stale telemetry,
    disconnect, backend failure and stop;
  * serialises backend access on one command worker (single authority);
  * latches a terminal stop or a backend fault until an explicit reset;
  * rejects stale/out-of-order/cross-session traffic and bounds its state;
  * never emits goal/scene/oracle ground truth to the online side.
"""

from __future__ import annotations

import argparse
from collections import OrderedDict
from collections.abc import Callable
import math
import os
import queue
import socket
import stat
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

#: Negotiated fake camera mode (small on purpose: contract tests, not pixels).
FAKE_RGB_MODE = protocol.make_rgb_mode(64, 36)

#: Bounded session state (R4): replay protection must not grow forever.
MAX_TRACKED_COMMAND_IDS = 4096
MAX_COMMAND_QUEUE = 16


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
    """Model-independent M3-01C boundary; NOT_RUN in M3-01B.

    The real backend adapts a selected, externally provisioned pretrained
    velocity policy (vendor weights or an approved alternative) to this
    interface. The server core only needs ``apply``, ``stop``, ``advance``
    and a pose/velocity readout; observation/action ordering, normalization,
    joint mapping, gains and cadence belong to that backend's own deployment
    configuration, never to the Dimos side. No policy is loaded or executed
    in M3-01B.
    """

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
    """Transport-agnostic server state machine (deterministic, thread-safe).

    TTL/lease deadlines use the caller's receiver-side monotonic clock;
    simulation time is only ever reported inside observations.
    """

    def __init__(self, backend: FakeRuntimeBackend | IsaacRuntimeBackend,
                 capabilities: dict[str, bool] | None = None,
                 rgb_mode: dict[str, Any] | None = None,
                 *,
                 clock: Callable[[], float] = time.monotonic,
                 observation_freshness_s: float = 0.5,
                 backend_timeout_s: float = 0.1) -> None:
        self.backend = backend
        self.capabilities = dict(capabilities or FAKE_CAPABILITIES)
        self.rgb_mode = dict(rgb_mode or FAKE_RGB_MODE)
        self.session_epoch = 0
        self.ready = False
        self.armed = False
        self.run_id: str | None = None
        self.lease_deadline: float | None = None
        self.terminal_latched = False
        self.terminal_reason: str | None = None
        self.faulted = False
        self.fault_reason: str | None = None
        self.last_seq = -1
        self.seen_command_ids: OrderedDict[str, None] = OrderedDict()
        self.current: dict[str, Any] | None = None
        self.observation_seq = 0
        self.zero_dispatches = 0
        self.nonzero_dispatches = 0
        self.rest_ack: dict[str, Any] | None = None
        self.last_observation_clock: float | None = None
        self.telemetry_stale = False
        self.gt_never_emitted = True  # protocol emits no GT fields, by design
        self._clock = clock
        self.observation_freshness_s = float(observation_freshness_s)
        self.backend_timeout_s = float(backend_timeout_s)
        self._backend_lock = threading.RLock()

    # -- lifecycle -----------------------------------------------------

    def hello(self) -> dict[str, Any]:
        if self.session_epoch == 0:
            self.session_epoch = 1
        self.ready = True
        return protocol.welcome(
            self.session_epoch, self.capabilities, self.rgb_mode,
            terminal=self.terminal_latched,
            terminal_reason=self.terminal_reason,
            armed=self.armed and not self.terminal_latched and not self.faulted)

    def reset(self) -> int:
        """Explicit rearm: new session epoch; the old commands are void."""
        with self._backend_lock:
            self.backend.stop()
        self.zero_dispatches += 1
        self.session_epoch += 1
        self.terminal_latched = False
        self.terminal_reason = None
        self.faulted = False
        self.fault_reason = None
        self.armed = False
        self.run_id = None
        self.lease_deadline = None
        self.last_seq = -1
        self.seen_command_ids.clear()
        self.current = None
        self.rest_ack = None
        self.last_observation_clock = None
        self.telemetry_stale = False
        self.ready = False
        return self.session_epoch

    def disconnect(self) -> None:
        """Client vanished: zero, latch terminal, require a reset to rearm."""
        self._zero("disconnect")
        self.terminal_latched = True
        self.terminal_reason = "disconnect"
        self.armed = False
        self.run_id = None
        self.lease_deadline = None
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
            if kind == "arm":
                return self._arm(message, now)
            if kind == "renew":
                return self._renew(message, now)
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

    def _guard_ready(self) -> dict[str, Any] | None:
        if not self.ready:
            return protocol.error(code="not_ready",
                                  detail="no live session; hello first")
        if self.terminal_latched:
            return protocol.error(code="bad_state",
                                  detail=f"terminal_latched:{self.terminal_reason}")
        if self.faulted:
            return protocol.error(code="faulted",
                                  detail=self.fault_reason or "backend fault")
        return None

    def _arm(self, message: dict[str, Any], now: float) -> list[dict[str, Any]]:
        arm = protocol.validate_arm(message)
        err = self._guard_ready()
        if err is not None:
            return [err]
        sess = self._require_session(arm["session_epoch"])
        if sess is not None:
            return [sess]
        self.armed = True
        self.run_id = arm["run_id"]
        self.lease_deadline = now + arm["lease_ttl_s"]
        return [protocol.armed(session_epoch=self.session_epoch,
                               run_id=self.run_id,
                               lease_s=arm["lease_ttl_s"])]

    def _renew(self, message: dict[str, Any], now: float) -> list[dict[str, Any]]:
        renew = protocol.validate_renew(message)
        err = self._guard_ready()
        if err is not None:
            return [err]
        sess = self._require_session(renew["session_epoch"])
        if sess is not None:
            return [sess]
        if not self.armed or self.run_id != renew["run_id"]:
            return [protocol.error(code="not_armed",
                                   detail="renew requires the active run/lease")]
        if self.lease_deadline is None or now > self.lease_deadline:
            self._expire_lease()
            return [protocol.error(code="lease_expired",
                                   detail="lease expired before renew")]
        self.lease_deadline = now + 1.0  # renewed leases are one second
        return [protocol.renewed(session_epoch=self.session_epoch,
                                 run_id=self.run_id, lease_s=1.0)]

    def _command(self, message: dict[str, Any], now: float) -> list[dict[str, Any]]:
        cmd = protocol.validate_command(message)
        err = self._guard_ready()
        if err is not None:
            return [err]
        sess = self._require_session(cmd["session_epoch"])
        if sess is not None:
            return [sess]
        if not self.armed:
            return [protocol.ack(session_epoch=self.session_epoch,
                                 command_id=cmd["command_id"], seq=cmd["seq"],
                                 status="rejected", reason="not_armed")]
        if self.lease_deadline is None or now > self.lease_deadline:
            self._expire_lease()
            return [protocol.ack(session_epoch=self.session_epoch,
                                 command_id=cmd["command_id"], seq=cmd["seq"],
                                 status="rejected", reason="lease_expired")]
        if self.last_observation_clock is None or (
                self._clock() - self.last_observation_clock
                > self.observation_freshness_s):
            self._zero("stale_telemetry")
            return [protocol.ack(session_epoch=self.session_epoch,
                                 command_id=cmd["command_id"], seq=cmd["seq"],
                                 status="rejected", reason="stale_telemetry")]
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
        deadline = now + cmd["ttl_s"]
        started = self._clock()
        try:
            with self._backend_lock:
                self.backend.apply(cmd["vx"], cmd["vy"], cmd["yaw_rate"])
        except BackendError as exc:
            self._zero("backend_failure")
            self.faulted = True
            self.fault_reason = f"backend_failure:{exc}"
            self.armed = False
            out.append(protocol.ack(session_epoch=self.session_epoch,
                                    command_id=cmd["command_id"], seq=cmd["seq"],
                                    status="rejected", reason=self.fault_reason))
            out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                         reason="backend_failure",
                                         ts=self._clock()))
            return out
        elapsed = self._clock() - started
        self._remember_command(cmd["command_id"])
        self.last_seq = cmd["seq"]
        if cmd["vx"] == 0.0 and cmd["vy"] == 0.0 and cmd["yaw_rate"] == 0.0:
            self.zero_dispatches += 1
        else:
            self.nonzero_dispatches += 1
        if elapsed > self.backend_timeout_s or self._clock() > deadline:
            self._zero("apply_overran")
            self.faulted = True
            self.fault_reason = (f"backend_timeout({elapsed:.3f}s)"
                                 if elapsed > self.backend_timeout_s
                                 else "apply_exceeded_ttl")
            self.armed = False
            out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                         reason=self.fault_reason,
                                         ts=self._clock()))
            return out
        self.current = {**cmd, "deadline": deadline}
        out.append(protocol.ack(session_epoch=self.session_epoch,
                                command_id=cmd["command_id"], seq=cmd["seq"],
                                status="applied"))
        return out

    def _stop(self, message: dict[str, Any], now: float) -> list[dict[str, Any]]:
        cmd = protocol.validate_stop(message)
        if not self.ready:
            return [protocol.error(code="not_ready",
                                   detail="no live session; hello first")]
        sess = self._require_session(cmd["session_epoch"])
        if sess is not None:
            return [sess]
        already = self.terminal_latched or self.faulted
        if not already:
            self._zero("stop")
            self.rest_ack = {"command_id": cmd["command_id"], "seq": cmd["seq"]}
            self.terminal_reason = "stop"
        self.terminal_latched = True
        self.armed = False
        self.run_id = None
        self.lease_deadline = None
        self.current = None
        return [protocol.ack(session_epoch=self.session_epoch,
                             command_id=cmd["command_id"], seq=cmd["seq"],
                             status="already_stopped" if already else "accepted",
                             reason="stop" if not self.faulted else "fault_latched")]

    def drain_acks(self) -> list[dict[str, Any]]:
        """Simulation-side observed-rest ACK, once the backend reports rest."""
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

    def command_expired(self, receipt_now: float, ttl_s: float,
                        now: float | None = None) -> bool:
        now = self._clock() if now is None else now
        return now - receipt_now > ttl_s

    # -- stepping / watchdog / observations ---------------------------

    def _zero(self, _reason: str) -> None:
        with self._backend_lock:
            self.backend.stop()
        self.zero_dispatches += 1
        self.current = None

    def _expire_lease(self) -> None:
        self._zero("lease_expired")
        self.armed = False
        self.run_id = None
        self.lease_deadline = None

    def expire_queued(self, command_id: str, seq: int) -> list[dict[str, Any]]:
        """A command sat in the ingress queue past its TTL: never apply it."""
        return [protocol.ack(session_epoch=self.session_epoch,
                             command_id=command_id, seq=seq,
                             status="rejected", reason="expired_in_queue")]

    def advance_simulation(self, dt: float) -> float:
        """Advance the fake fixture by *dt* (the real backend is M3-01C)."""
        if not isinstance(self.backend, FakeRuntimeBackend):
            raise NotImplementedError(
                "stepping a real Isaac backend is M3-01C scope")
        with self._backend_lock:
            self.backend.advance(dt)
        return self.backend.sim_time_s

    def tick(self, now: float) -> list[dict[str, Any]]:
        if self.terminal_latched or self.faulted:
            return []
        out: list[dict[str, Any]] = []
        if self.armed and self.lease_deadline is not None \
                and now > self.lease_deadline:
            self._expire_lease()
            out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                         reason="lease_expired", ts=now))
        if self.current is not None and now > self.current["deadline"]:
            self._zero("command_ttl_expired")
            out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                         reason="command_ttl_expired", ts=now))
        if self.armed and (self.last_observation_clock is None or (
                now - self.last_observation_clock > self.observation_freshness_s)):
            if not self.telemetry_stale:
                self.telemetry_stale = True
                self._zero("stale_telemetry")
                out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                             reason="stale_telemetry", ts=now))
        return out

    def observation(self, wall_time: float | None = None) -> dict[str, Any]:
        """Build one observation frame; simulator truth is labelled.

        ``wall_time`` is a wall-clock stamp for online freshness checks; the
        TTL/lease/watchdog path uses the receiver monotonic clock instead.
        No goal/scene/oracle fields exist in this message by construction.
        """
        wall_time = time.time() if wall_time is None else wall_time
        with self._backend_lock:
            x, y, yaw = self.backend.pose
            velocity = self.backend.velocity
            sim_time = self.backend.sim_time_s
        observed_rest = (tuple(velocity) == (0.0, 0.0, 0.0)
                         and self.current is None)
        width = int(self.rgb_mode["width"])
        height = int(self.rgb_mode["height"])
        frame: dict[str, Any] = {
            "v": protocol.PROTOCOL_VERSION, "type": "observation",
            "session_epoch": self.session_epoch,
            "seq": self.observation_seq,
            "sim_time_s": sim_time,
            "wall_time_s": wall_time,
            "backend": {"kind": self.backend.kind, "simulated": True},
            "health": {"fresh": not self.faulted, "stale_s": 0.0,
                       "observed_rest": observed_rest},
            "pose": {
                "frame_id": "odom", "child_frame_id": "base_link",
                "position": [x, y, 0.0],
                "orientation": [0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0)],
                "sim_time_s": sim_time,
            },
            "tf": [{
                "frame_id": "odom", "child_frame_id": "base_link",
                "translation": [x, y, 0.0],
                "rotation": [0.0, 0.0, math.sin(yaw / 2.0), math.cos(yaw / 2.0)],
                "ts": sim_time,
            }],
        }
        if self.capabilities.get("calibration"):
            frame["calibration"] = protocol.make_calibration(
                width, height, fx=width, fy=width, cx=width / 2.0, cy=height / 2.0)
        if self.capabilities.get("rgb"):
            frame["rgb"] = protocol.make_image(
                width, height, self._fixture_rgb(width, height))
        self.last_observation_clock = self._clock()
        self.telemetry_stale = False
        self.observation_seq += 1
        return frame

    def _fixture_rgb(self, width: int, height: int) -> bytes:
        """Deterministic test pattern (fixture only, never a visual claim)."""
        seq = self.observation_seq
        row = bytes((x + seq) % 256 for x in range(width * 3))
        return row * height

    def _remember_command(self, command_id: str) -> None:
        self.seen_command_ids[command_id] = None
        while len(self.seen_command_ids) > MAX_TRACKED_COMMAND_IDS:
            self.seen_command_ids.popitem(last=False)


# --------------------------------------------------------------- skeleton


class IsaacGo2Server:
    """Socket/worker skeleton owning the Isaac-side process boundary.

    One client at a time. A watchdog thread enforces TTL/lease/telemetry
    deadlines independently of socket ingress; a simulation thread advances
    the fake backend and emits observations; a single command worker is the
    only path that calls ``backend.apply``.
    """

    def __init__(self, endpoint: str, core: IsaacGo2ServerCore,
                 *, tick_s: float = 0.05, sim_rate_hz: float = 50.0,
                 observation_hz: float = 10.0,
                 backend_timeout_s: float | None = None) -> None:
        self.endpoint = endpoint
        self.core = core
        self.tick_s = float(tick_s)
        self.sim_period_s = 1.0 / float(sim_rate_hz)
        self.observation_period_s = 1.0 / float(observation_hz)
        if backend_timeout_s is not None:
            core.backend_timeout_s = float(backend_timeout_s)
        self._stop = threading.Event()
        self._send_lock = threading.RLock()
        self._client: socket.socket | None = None
        self._connected = threading.Event()
        self._commands: queue.Queue[tuple[dict[str, Any], float] | None] = queue.Queue(
            maxsize=MAX_COMMAND_QUEUE)
        self._srv: socket.socket | None = None
        self._threads: dict[str, threading.Thread] = {}
        self._errors: list[str] = []
        self._unix_path: str | None = None

    # -- send/close helpers -------------------------------------------

    def _send(self, frame: dict[str, Any]) -> bool:
        with self._send_lock:
            client = self._client
            if client is None:
                return False
            try:
                client.sendall(protocol.encode_frame(frame))
                return True
            except OSError as exc:
                self._errors.append(f"send_failed:{exc}")
                self._close_client()
                return False

    def _close_client(self) -> None:
        with self._send_lock:
            client, self._client = self._client, None
            if client is not None:
                try:
                    client.close()
                except OSError:
                    pass
        self._connected.clear()

    def _drain_commands(self) -> None:
        while True:
            try:
                self._commands.get_nowait()
            except queue.Empty:
                return

    # -- client handling ----------------------------------------------

    def _handle_client(self, conn: socket.socket) -> None:
        buffer = b""
        self._client = conn
        self._connected.set()
        try:
            conn.settimeout(self.tick_s)
            while not self._stop.is_set():
                try:
                    data = conn.recv(65536)
                except TimeoutError:
                    continue
                except OSError:
                    break
                if not data:
                    break
                buffer += data
                if len(buffer) > protocol.MAX_FRAME_BYTES + 4:
                    self._send(protocol.error(code="bad_frame",
                                              detail="assembly buffer exceeded "
                                                     "the frame cap"))
                    break
                while True:
                    try:
                        message, buffer = protocol.decode_at(buffer)
                    except protocol.ProtocolError as exc:
                        if exc.detail in ("incomplete frame",
                                          "incomplete length prefix"):
                            break
                        self._send(protocol.error(code=exc.code, detail=exc.detail))
                        raise _FatalClientError() from exc
                    if not self._dispatch(message):
                        raise _FatalClientError()
        except _FatalClientError:
            pass
        except OSError as exc:
            self._errors.append(f"client_io:{exc}")
        finally:
            self._drain_commands()
            self.core.disconnect()
            self._close_client()

    def _dispatch(self, message: dict[str, Any]) -> bool:
        """Route one client frame; False closes the connection (fail closed)."""
        kind = message.get("type")
        if kind == "command":
            try:
                cmd = protocol.validate_command(message)
            except protocol.ProtocolError as exc:
                self._send(protocol.error(code=exc.code, detail=exc.detail))
                return False
            try:
                self._commands.put_nowait((message, time.monotonic()))
            except queue.Full:
                self._send(protocol.ack(
                    session_epoch=self.core.session_epoch,
                    command_id=cmd["command_id"], seq=cmd["seq"],
                    status="rejected", reason="queue_full"))
            return True
        for frame in self.core.handle(message, time.monotonic()):
            if not self._send(frame):
                return False
        return True

    # -- worker threads -----------------------------------------------

    def _command_loop(self) -> None:
        while not self._stop.is_set():
            try:
                item = self._commands.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None:
                return
            message, receipt = item
            try:
                cmd = protocol.validate_command(message)
            except protocol.ProtocolError as exc:
                self._send(protocol.error(code=exc.code, detail=exc.detail))
                continue
            if self.core.command_expired(receipt, cmd["ttl_s"]):
                self._send(self.core.expire_queued(cmd["command_id"], cmd["seq"])[0])
                continue
            for frame in self.core.handle(message, receipt):
                if not self._send(frame):
                    return

    def _watchdog_loop(self) -> None:
        while not self._stop.wait(self.tick_s):
            now = time.monotonic()
            for frame in self.core.tick(now):
                if not self._send(frame):
                    return

    def _simulation_loop(self) -> None:
        last_sim = time.monotonic()
        last_obs = 0.0
        while not self._stop.is_set():
            if self._stop.wait(self.sim_period_s):
                return
            now = time.monotonic()
            dt = max(now - last_sim, 0.0)
            last_sim = now
            if isinstance(self.core.backend, FakeRuntimeBackend):
                self.core.advance_simulation(dt)
            if (self._connected.is_set() and self.core.ready
                    and now - last_obs >= self.observation_period_s):
                last_obs = now
                if self._send(self.core.observation(time.time())):
                    for ack in self.core.drain_acks():
                        self._send(ack)

    # -- lifecycle ----------------------------------------------------

    def _bind(self) -> socket.socket:
        if self.endpoint.startswith("unix://"):
            path = self.endpoint[len("unix://"):]
            if not path.startswith("/"):
                raise ValueError("unix endpoint must be absolute")
            if os.path.exists(path):
                if not stat.S_ISSOCK(os.stat(path).st_mode):
                    raise ValueError(f"refusing to unlink non-socket path {path}")
                os.unlink(path)
            self._unix_path = path
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(path)
            os.chmod(path, 0o600)
        else:
            host, _, port = self.endpoint.partition(":")
            if host not in ("127.0.0.1", "localhost"):
                raise ValueError("simulation endpoint must be loopback-only")
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind((host, int(port)))
        srv.listen(1)
        srv.settimeout(self.tick_s)
        self._srv = srv
        return srv

    def serve_forever(self) -> None:
        srv = self._bind()
        try:
            while not self._stop.is_set():
                try:
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                with conn:
                    self._handle_client(conn)
        finally:
            try:
                srv.close()
            finally:
                if self._unix_path is not None:
                    try:
                        os.unlink(self._unix_path)
                    except FileNotFoundError:
                        pass

    def start_background(self) -> None:
        for name, target in (
            ("accept", self.serve_forever),
            ("watchdog", self._watchdog_loop),
            ("simulation", self._simulation_loop),
            ("command", self._command_loop),
        ):
            thread = threading.Thread(target=target, daemon=True, name=f"isaac-go2-{name}")
            thread.start()
            self._threads[name] = thread

    def shutdown(self) -> list[str]:
        """Stop owned workers and close our own socket; report failures."""
        self._stop.set()
        self._commands.put(None)
        srv = self._srv
        if srv is not None:
            try:
                srv.close()
            except OSError as exc:
                self._errors.append(f"server_close:{exc}")
        if self._unix_path is not None:
            try:
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    probe.connect(self._unix_path)
                finally:
                    probe.close()
            except OSError:
                pass
        elif self.endpoint.startswith("127.0.0.1"):
            host, _, port = self.endpoint.partition(":")
            try:
                probe = socket.create_connection((host, int(port)), timeout=0.5)
                probe.close()
            except OSError:
                pass
        self._close_client()
        current = threading.current_thread()
        for name, thread in self._threads.items():
            if thread is current:
                continue
            thread.join(timeout=5.0)
            if thread.is_alive():
                self._errors.append(f"thread_not_joined:{name}")
        return list(self._errors)


class _FatalClientError(Exception):
    """Internal: close this client connection (fail closed)."""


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
    server = IsaacGo2Server(args.endpoint, core)
    try:
        server.serve_forever()
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
