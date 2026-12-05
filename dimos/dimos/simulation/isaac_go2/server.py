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
  * requires both a server-side run authorization and an explicit arm/lease
    bound to this server process, session and run generation;
  * owns command hold, TTL on a monotonic clock, and a watchdog that runs
    independently of socket ingress;
  * invalidates a generation before waiting on a possibly slow backend, and
    rechecks generation/lease/terminal/deadline after apply before committing;
  * zeroes the command on TTL expiry, lease expiry, stale telemetry,
    disconnect, backend failure and stop;
  * serialises backend effects on one command worker (single authority);
  * latches a terminal stop or a backend fault until an explicit reset;
  * rejects stale/out-of-order/cross-session/cross-run traffic;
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
import threading
import time
from typing import Any, Protocol
import uuid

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


class BackendAbortedError(RuntimeError):
    """Cooperative backend refused to apply a stale/revoked command."""


class ServerAuthority(Protocol):
    """Server-side authorization for a simulation run (default: deny all)."""

    def authorize(self, run_id: str, server_id: str) -> bool: ...


class DenyAllServerAuthority:
    """Default: no run is authorized. The operator must opt in explicitly."""

    def authorize(self, run_id: str, server_id: str) -> bool:
        return False


class FixtureRunAuthority:
    """Fixture-only authority for offline tests / a named demo run.

    Not a production authorization mechanism: it only proves that the server
    requires an explicit opt-in and that the default is deny-all.
    """

    def __init__(self, run_ids: list[str] | tuple[str, ...]) -> None:
        self.run_ids = set(run_ids)

    def authorize(self, run_id: str, server_id: str) -> bool:
        return run_id in self.run_ids


class FakeRuntimeBackend:
    """Deterministic kinematic fixture for offline tests (NOT navigation).

    It integrates the accepted command over its own simulated time. It exists
    to test the command/telemetry contract; it is not a locomotion model and
    must never be reported as a benchmark or physical result.
    """

    kind = "fake"
    simulated = True

    def __init__(self, apply_delay_s: float = 0.0, *,
                 cooperative: bool = True) -> None:
        self.pose = (0.0, 0.0, 0.0)  # x, y, yaw
        self.velocity = (0.0, 0.0, 0.0)  # vx, vy, yaw_rate
        self.sim_time_s = 0.0
        self.zero_dispatches = 0
        self.nonzero_dispatches = 0
        self.nonzero_effect_times: list[float] = []
        self.fail_next = False
        self.apply_delay_s = apply_delay_s
        self.apply_gate: threading.Event | None = None
        self.apply_started = threading.Event()
        self.cooperative = cooperative

    def apply(self, vx: float, vy: float, yaw_rate: float,
              should_abort: Callable[[], bool] | None = None) -> None:
        self.apply_started.set()
        if self.apply_gate is not None:
            self.apply_gate.wait(timeout=5.0)
        if self.apply_delay_s:
            time.sleep(self.apply_delay_s)
        # Cooperative cancellation: check at the actual mutation boundary.
        if should_abort is not None and self.cooperative and should_abort():
            raise BackendAbortedError("command was revoked before mutation")
        if self.fail_next:
            self.fail_next = False
            raise BackendError("injected backend failure")
        self.velocity = (vx, vy, yaw_rate)
        if vx == 0.0 and vy == 0.0 and yaw_rate == 0.0:
            self.zero_dispatches += 1
        else:
            self.nonzero_dispatches += 1
            self.nonzero_effect_times.append(time.monotonic())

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

    The real backend adapts the selected, externally provisioned pretrained
    velocity policy to this interface. The server core only needs ``apply``,
    ``stop``, ``advance`` and a pose/velocity readout; observation/action
    ordering, normalization, joint mapping, gains and cadence belong to that
    backend's own deployment configuration, never to the Dimos side. No policy
    is loaded or executed in M3-01B. The backend contract is bounded and
    cooperative: ``apply`` must return within ``backend_timeout_s`` or the
    core faults instead of claiming a safe stop.
    """

    kind = "isaac"
    simulated = True
    status = "NOT_RUN"

    def apply(self, vx: float, vy: float, yaw_rate: float,
              should_abort: Callable[[], bool] | None = None) -> None:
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
    simulation time is only ever reported inside observations. State
    transitions are protected by ``state_lock``; backend effects by
    ``backend_lock``. A generation counter invalidates in-flight work when a
    stop/lease expiry/disconnect/reset happens while ``apply`` is running.

    Lock order (REWORK-02): backend locks are always acquired *before*
    ``state_lock`` or not at all; ``state_lock`` is never held while taking a
    backend lock.  The native commit path holds the backend lock and calls the
    core's ``should_abort`` closure (which takes ``state_lock``), so backend ->
    state is the only permitted nesting.  Backend data needed by a ``state_lock``
    section is captured first through a snapshot (for example
    ``zero_snapshot()``); ``observation()`` likewise snapshots pose, rest,
    calibration and camera TF before entering ``state_lock``.
    """

    def __init__(self, backend: FakeRuntimeBackend | IsaacRuntimeBackend,
                 capabilities: dict[str, bool] | None = None,
                 rgb_mode: dict[str, Any] | None = None,
                 *, clock: Callable[[], float] = time.monotonic,
                 observation_freshness_s: float = 0.5,
                 backend_timeout_s: float = 0.1,
                 authority: ServerAuthority | None = None,
                 server_id: str | None = None,
                 allow_combined_axis: bool = False) -> None:
        self.backend = backend
        self.capabilities = dict(capabilities or FAKE_CAPABILITIES)
        self.allow_combined_axis = bool(allow_combined_axis)
        if self.allow_combined_axis:
            self.capabilities["combined_axis"] = True
        self.rgb_mode = dict(rgb_mode or FAKE_RGB_MODE)
        self.authority = authority or DenyAllServerAuthority()
        self.server_id = server_id or uuid.uuid4().hex
        self.session_epoch = 0
        self.ready = False
        self.armed = False
        self.run_id: str | None = None
        self.run_generation = 0
        self.lease_deadline: float | None = None
        self.terminal_latched = False
        self.terminal_reason: str | None = None
        self.faulted = False
        self.fault_reason: str | None = None
        self.last_seq = -1
        self.seen_command_ids: OrderedDict[str, None] = OrderedDict()
        self.current: dict[str, Any] | None = None
        self._inflight: dict[str, Any] | None = None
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
        self.state_lock = threading.RLock()
        self._backend_lock = threading.RLock()
        self._arm_lock = threading.RLock()
        # Deferred-commit backends (native Isaac) confirm a zero only when the
        # physics owner has physically committed it; a blocked owner must be
        # reported as stop_unconfirmed, never as a synthetic stop.
        self._zero_pending: dict[str, Any] | None = None
        self.zero_events: list[dict[str, Any]] = []
        self._control_frames: list[dict[str, Any]] = []

    # -- lifecycle -----------------------------------------------------

    def hello(self) -> dict[str, Any]:
        with self.state_lock:
            if self.session_epoch == 0:
                self.session_epoch = 1
            self.ready = True
            return protocol.welcome(
                self.session_epoch, self.capabilities, self.rgb_mode,
                server_id=self.server_id,
                terminal=self.terminal_latched,
                terminal_reason=self.terminal_reason,
                armed=self.armed and not self.terminal_latched and not self.faulted)

    def reset(self) -> int:
        """Explicit rearm: new session epoch; the old commands are void."""
        with self.state_lock:
            self.session_epoch += 1
            self.terminal_latched = False
            self.terminal_reason = None
            self.faulted = False
            self.fault_reason = None
            self.armed = False
            self.run_id = None
            self.run_generation += 1
            self.lease_deadline = None
            self.last_seq = -1
            self.seen_command_ids.clear()
            self.current = None
            self.rest_ack = None
            self.last_observation_clock = None
            self.telemetry_stale = False
            self.ready = False
        self._zero("reset")
        return self.session_epoch

    def disconnect(self, timeout: float | None = None) -> bool:
        """Client vanished: zero, latch terminal, require a reset to rearm."""
        with self.state_lock:
            self.terminal_latched = True
            self.terminal_reason = "disconnect"
            self.armed = False
            self.run_id = None
            self.run_generation += 1
            self.lease_deadline = None
            self.current = None
            self.rest_ack = None
            self.ready = False
        return self._zero("disconnect", timeout=timeout)

    def fault(self, reason: str) -> None:
        """External fault (worker/send failure): zero and latch."""
        with self.state_lock:
            self.faulted = True
            self.fault_reason = reason
            self.armed = False
            self.run_id = None
            self.run_generation += 1
            self.lease_deadline = None
            self.current = None
        self._zero(reason)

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
        if arm["server_id"] != self.server_id:
            return [protocol.error(code="stale_run",
                                   detail="arm was issued for a different server process")]
        if not self.authority.authorize(arm["run_id"], self.server_id):
            return [protocol.error(code="not_armed",
                                   detail=f"run {arm['run_id']!r} is not authorized")]
        with self._arm_lock:
            expired = False
            with self.state_lock:
                if (self.armed and self.lease_deadline is not None
                        and self._clock() <= self.lease_deadline):
                    return [protocol.error(code="bad_state",
                                           detail="already armed; renew or reset")]
                if self.armed:
                    self._expire_lease_locked()
                    expired = True
            if expired:
                # Zero the old run BEFORE a new arm can be installed.
                self._zero("lease_expired")
            with self.state_lock:
                if self.terminal_latched:
                    return [protocol.error(code="bad_state",
                                           detail=f"terminal_latched:{self.terminal_reason}")]
                if self.faulted:
                    return [protocol.error(code="faulted",
                                           detail=self.fault_reason or "backend fault")]
                self.armed = True
                self.run_id = arm["run_id"]
                self.run_generation += 1
                self.lease_deadline = self._clock() + arm["lease_ttl_s"]
                generation = self.run_generation
                run_id = self.run_id
        return [protocol.armed(session_epoch=self.session_epoch,
                               run_id=run_id, lease_s=arm["lease_ttl_s"],
                               generation=generation)]

    def _renew(self, message: dict[str, Any], now: float) -> list[dict[str, Any]]:
        renew = protocol.validate_renew(message)
        err = self._guard_ready()
        if err is not None:
            return [err]
        sess = self._require_session(renew["session_epoch"])
        if sess is not None:
            return [sess]
        if renew["server_id"] != self.server_id:
            return [protocol.error(code="stale_run",
                                   detail="renew was issued for a different server process")]
        if not self.authority.authorize(renew["run_id"], self.server_id):
            revoked = False
            with self.state_lock:
                if self.armed and self.run_id == renew["run_id"]:
                    self._expire_lease_locked()
                    revoked = True
            if revoked:
                # Authorization revocation must zero the held command now.
                self._zero("authorization_revoked")
            return [protocol.error(code="not_armed",
                                   detail=f"run {renew['run_id']!r} is no longer authorized")]
        with self._arm_lock:
            expired = False
            with self.state_lock:
                if (not self.armed or self.run_id != renew["run_id"]
                        or renew["generation"] != self.run_generation):
                    return [protocol.error(code="stale_run",
                                           detail="renew does not match the active run/generation")]
                if self.lease_deadline is None or self._clock() > self.lease_deadline:
                    self._expire_lease_locked()
                    expired = True
                else:
                    self.lease_deadline = self._clock() + 1.0
                    generation = self.run_generation
            if expired:
                # Expired authorization zeroes the held command immediately,
                # not at the next watchdog tick.
                self._zero("lease_expired")
                return [protocol.error(code="lease_expired",
                                       detail="lease expired before renew")]
        return [protocol.renewed(session_epoch=self.session_epoch,
                                 run_id=renew["run_id"], lease_s=1.0,
                                 generation=generation)]

    def _command(self, message: dict[str, Any], now: float) -> list[dict[str, Any]]:
        cmd = protocol.validate_command(
            message, allow_combined_axis=self.allow_combined_axis)
        err = self._guard_ready()
        if err is not None:
            return [err]
        sess = self._require_session(cmd["session_epoch"])
        if sess is not None:
            return [sess]
        with self.state_lock:
            if not self.armed:
                return [self._reject(cmd, "not_armed")]
            if (cmd["server_id"] != self.server_id
                or cmd["run_id"] != self.run_id
                or cmd["generation"] != self.run_generation):
                return [self._reject(cmd, "stale_run")]
            # Bind the exact identity ONCE at admission; every later check uses
            # these values, never a fresh read of current state.
            captured_generation = self.run_generation
            captured_run = self.run_id
            captured_lease = self.lease_deadline
            if captured_lease is None or self._clock() > captured_lease:
                self._expire_lease_locked()
                expired = True
            else:
                expired = False
        if expired:
            self._zero("lease_expired")
            return [self._reject(cmd, "lease_expired")]
        if self.last_observation_clock is None or (
                self._clock() - self.last_observation_clock
                > self.observation_freshness_s):
            self._zero("stale_telemetry")
            return [self._reject(cmd, "stale_telemetry")]
        if cmd["seq"] <= self.last_seq:
            return [self._reject(cmd, "duplicate_or_out_of_order")]
        if cmd["command_id"] in self.seen_command_ids:
            return [self._reject(cmd, "duplicate_command_id")]
        deadline = now + cmd["ttl_s"]
        if self._clock() > deadline:
            return [self._reject(cmd, "expired_before_apply")]
        with self.state_lock:
            # Atomic revalidation of the exact identity captured at admission,
            # immediately before dispatch. A stop/expiry in between refuses
            # the apply instead of letting it land after invalidation.
            if (self.terminal_latched or self.faulted
                    or not self.armed
                    or self.run_id != captured_run
                    or self.run_generation != captured_generation):
                return [self._reject(cmd, "stale_run")]
            if captured_lease is None or self._clock() > captured_lease:
                self._expire_lease_locked()
                lease_expired = True
            else:
                lease_expired = False
            if lease_expired:
                self._inflight = None
            else:
                self._inflight = {"receipt": now, "deadline": deadline}
        if lease_expired:
            self._zero("lease_expired")
            return [self._reject(cmd, "lease_expired")]
        out: list[dict[str, Any]] = [protocol.ack(
            session_epoch=self.session_epoch, command_id=cmd["command_id"],
            seq=cmd["seq"], status="accepted")]

        def should_abort() -> bool:
            """Checked by the backend at the actual mutation boundary."""
            with self.state_lock:
                if self.terminal_latched or self.faulted or not self.armed:
                    return True
                if (self.run_generation != captured_generation
                        or self.run_id != captured_run):
                    return True
                if self.lease_deadline is None or self._clock() > self.lease_deadline:
                    return True
                return self._clock() > deadline

        if getattr(self.backend, "deferred_commit", False):
            # Native executor: the command worker only stages plain state.
            # The applied/rejected ACK is emitted after the physics owner
            # commits (or discards) it at the execution boundary.
            return self._stage_deferred(cmd, now, deadline,
                                        captured_generation, captured_run,
                                        should_abort, out)

        started = self._clock()
        try:
            with self._backend_lock:
                self.backend.apply(cmd["vx"], cmd["vy"], cmd["yaw_rate"],
                                   should_abort=should_abort)
        except BackendAbortedError:
            with self.state_lock:
                self._inflight = None
                if self.terminal_latched:
                    aborted_reason = "terminal_latched"
                elif self.faulted:
                    aborted_reason = "faulted"
                elif (self.run_generation != captured_generation
                      or self.run_id != captured_run or not self.armed):
                    aborted_reason = "stale_run"
                elif (self.lease_deadline is None
                      or self._clock() > self.lease_deadline):
                    aborted_reason = "lease_expired"
                else:
                    aborted_reason = "apply_exceeded_ttl"
            self._zero(aborted_reason)
            out.append(self._reject(cmd, "aborted_before_commit"))
            if aborted_reason == "apply_exceeded_ttl":
                self.fault("apply_exceeded_ttl")
                out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                             reason="apply_exceeded_ttl",
                                             ts=self._clock()))
            return out
        except BackendError as exc:
            with self.state_lock:
                self._inflight = None
            self.fault(f"backend_failure:{exc}")
            out.append(protocol.ack(session_epoch=self.session_epoch,
                                    command_id=cmd["command_id"], seq=cmd["seq"],
                                    status="rejected",
                                    reason=f"backend_failure:{exc}"))
            out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                         reason="backend_failure",
                                         ts=self._clock()))
            return out
        elapsed = self._clock() - started
        over_deadline = self._clock() > deadline
        over_timeout = elapsed > self.backend_timeout_s
        with self.state_lock:
            self._inflight = None
            invalid_reason = None
            if self.terminal_latched:
                invalid_reason = "terminal_latched"
            elif self.faulted:
                invalid_reason = "faulted"
            elif (self.run_generation != captured_generation
                  or self.run_id != captured_run or not self.armed):
                invalid_reason = "stale_run"
            elif self.lease_deadline is None or self._clock() > self.lease_deadline:
                invalid_reason = "lease_expired"
                self._expire_lease_locked()
            elif over_deadline:
                invalid_reason = "apply_exceeded_ttl"
            elif over_timeout:
                invalid_reason = "backend_timeout"
            if invalid_reason is None:
                self._remember_command(cmd["command_id"])
                self.last_seq = cmd["seq"]
                self.current = {**cmd, "deadline": deadline, "receipt": now}
                if cmd["vx"] == 0.0 and cmd["vy"] == 0.0 and cmd["yaw_rate"] == 0.0:
                    self.zero_dispatches += 1
                else:
                    self.nonzero_dispatches += 1
        if invalid_reason is not None:
            if (not getattr(self.backend, "cooperative", True)
                    and invalid_reason in ("terminal_latched", "lease_expired",
                                           "stale_run")):
                # A noncooperative backend may have written before we could
                # stop it; never claim a confirmed stop.
                with self.state_lock:
                    self.faulted = True
                    self.fault_reason = "stop_unconfirmed"
                invalid_reason = "stop_unconfirmed"
                out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                             reason="stop_unconfirmed",
                                             ts=self._clock()))
            self._zero(invalid_reason)
            if invalid_reason in ("apply_exceeded_ttl", "backend_timeout"):
                self.fault(invalid_reason)
            out.append(self._reject(cmd, invalid_reason))
            if invalid_reason in ("apply_exceeded_ttl", "backend_timeout"):
                out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                             reason=invalid_reason,
                                             ts=self._clock()))
            return out
        out.append(protocol.ack(session_epoch=self.session_epoch,
                                command_id=cmd["command_id"], seq=cmd["seq"],
                                status="applied"))
        return out

    def _stage_deferred(self, cmd: dict[str, Any], now: float,
                        deadline: float, captured_generation: int,
                        captured_run: str | None,
                        should_abort: Callable[[], bool],
                        out: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Stage a command for the native physics owner; no applied ACK here."""
        with self.state_lock:
            self._inflight = {
                "receipt": now, "deadline": deadline,
                "command_id": cmd["command_id"], "seq": cmd["seq"],
                "generation": captured_generation, "run_id": captured_run,
            }
            self._remember_command(cmd["command_id"])
            self.last_seq = cmd["seq"]
        try:
            with self._backend_lock:
                self.backend.apply(
                    cmd["vx"], cmd["vy"], cmd["yaw_rate"],
                    should_abort=should_abort,
                    command_id=cmd["command_id"], seq=cmd["seq"],
                    session_epoch=self.session_epoch,
                    generation=captured_generation,
                    deadline=deadline, receipt=now)
        except BackendError as exc:
            with self.state_lock:
                self._inflight = None
            self.fault(f"backend_failure:{exc}")
            out.append(protocol.ack(session_epoch=self.session_epoch,
                                    command_id=cmd["command_id"],
                                    seq=cmd["seq"], status="rejected",
                                    reason=f"backend_failure:{exc}"))
            out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                         reason="backend_failure",
                                         ts=self._clock()))
            return out
        return out

    def take_commit_events(self) -> list[dict[str, Any]]:
        """Deferred applied/rejected ACKs produced by the physics owner."""
        with self.state_lock:
            frames = list(self._control_frames)
            self._control_frames.clear()
        take = getattr(self.backend, "take_commit_events", None)
        events = take() if callable(take) else []
        for event in events:
            frames.extend(self._apply_commit_event(event))
        return frames

    def _apply_commit_event(self, event: dict[str, Any]
                            ) -> list[dict[str, Any]]:
        epoch = event.get("session_epoch")
        command_id = str(event.get("command_id") or "")
        with self.state_lock:
            if self._inflight is not None \
                    and self._inflight.get("command_id") == command_id:
                self._inflight = None
            if epoch not in (None, self.session_epoch):
                # Invalidated session: never send an ACK the current client
                # would reject as a contract violation.
                return []
            status = event.get("status")
            if status == "applied":
                applied = tuple(float(v) for v in
                                (event.get("applied_command") or (0.0, 0.0, 0.0)))
                self.current = {
                    "command_id": command_id, "seq": event.get("seq"),
                    "vx": applied[0], "vy": applied[1],
                    "yaw_rate": applied[2],
                    "deadline": event.get("deadline"),
                    "receipt": event.get("receipt"),
                }
                if applied == (0.0, 0.0, 0.0):
                    self.zero_dispatches += 1
                else:
                    self.nonzero_dispatches += 1
                return [protocol.ack(
                    session_epoch=self.session_epoch, command_id=command_id,
                    seq=int(event.get("seq") or 0), status="applied")]
            reason = str(event.get("reason") or "aborted_before_commit")
            frames = [protocol.ack(
                session_epoch=self.session_epoch, command_id=command_id,
                seq=int(event.get("seq") or 0), status="rejected",
                reason=reason)]
            if reason == "expired_before_commit":
                frames.append(protocol.watchdog(
                    session_epoch=self.session_epoch,
                    reason="command_ttl_expired", ts=self._clock()))
            return frames

    def _reject(self, cmd: dict[str, Any], reason: str) -> dict[str, Any]:
        return protocol.ack(session_epoch=self.session_epoch,
                            command_id=cmd["command_id"], seq=cmd["seq"],
                            status="rejected", reason=reason)

    def _stop(self, message: dict[str, Any], now: float) -> list[dict[str, Any]]:
        cmd = protocol.validate_stop(message)
        if not self.ready:
            return [protocol.error(code="not_ready",
                                   detail="no live session; hello first")]
        sess = self._require_session(cmd["session_epoch"])
        if sess is not None:
            return [sess]
        with self.state_lock:
            already = self.terminal_latched or self.faulted
            # Invalidate any in-flight apply BEFORE waiting on the backend.
            self.terminal_latched = True
            self.armed = False
            self.run_id = None
            self.run_generation += 1
            self.lease_deadline = None
            self.current = None
            if not already:
                self.terminal_reason = "stop"
                self.rest_ack = {"command_id": cmd["command_id"],
                                 "seq": cmd["seq"]}
        if not already:
            self._zero("stop")
        return [protocol.ack(session_epoch=self.session_epoch,
                             command_id=cmd["command_id"], seq=cmd["seq"],
                             status="already_stopped" if already else "accepted",
                             reason="stop" if not self.faulted else "fault_latched")]

    def drain_acks(self) -> list[dict[str, Any]]:
        """Simulation-side observed-rest ACK, once the backend reports rest."""
        if self.rest_ack is None:
            return []
        observed = getattr(self.backend, "observed_rest", None)
        if observed is not None:
            try:
                rest = bool(observed() if callable(observed) else observed)
            except Exception:
                rest = False
            if not rest:
                return []
            if (self.last_observation_clock is None
                    or self._clock() - self.last_observation_clock
                    > self.observation_freshness_s):
                return []
        else:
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

    def _backend_zero_snapshot(self) -> dict[str, Any] | None:
        snapshot = getattr(self.backend, "zero_snapshot", None)
        if not callable(snapshot):
            return None
        try:
            return snapshot()
        except Exception:
            return None

    def _zero(self, reason: str, timeout: float | None = None) -> bool:
        """Stage a zero; deferred backends confirm only on a real commit."""
        if timeout is None:
            with self._backend_lock:
                self.backend.stop()
            acquired = True
        else:
            acquired = self._backend_lock.acquire(timeout=timeout)
            try:
                if acquired:
                    self.backend.stop()
                else:
                    self.faulted = True
                    self.fault_reason = "stop_unconfirmed"
            finally:
                if acquired:
                    self._backend_lock.release()
        # Snapshot the backend BEFORE state_lock (lock order backend -> state).
        snapshot = self._backend_zero_snapshot() if acquired else None
        now = self._clock()
        with self.state_lock:
            self.zero_dispatches += 1
            self.current = None
            if snapshot is not None:
                sim_time = float(snapshot.get("sim_time_s", 0.0))
                stop_requests = int(snapshot.get("stop_requests", 0))
            else:
                sim_time = float(getattr(self.backend, "sim_time_s", 0.0))
                stop_requests = getattr(self.backend, "stop_requests", None)
            event = {
                "reason": reason,
                "clock": now,
                "monotonic_s": now,
                "wall_time_s": time.time(),
                "sim_time_s": sim_time,
                "stop_requests": stop_requests,
                "confirmed": bool(acquired and not getattr(
                    self.backend, "deferred_commit", False)),
            }
            self.zero_events.append(event)
            confirmed = bool(acquired)
            if (acquired and snapshot is not None
                    and getattr(self.backend, "deferred_commit", False)):
                target = tuple(snapshot.get("command_target")
                               or (0.0, 0.0, 0.0))
                pending = bool(snapshot.get("pending_present", False))
                if target == (0.0, 0.0, 0.0) and not pending:
                    self._zero_pending = None
                    event["confirmed"] = True
                else:
                    self._zero_pending = {
                        "requested": now,
                        "stop_requests": int(stop_requests or 0),
                        "reason": reason,
                    }
                    confirmed = False
            if not acquired:
                event["confirmed"] = False
        return confirmed

    def _check_zero_confirmation(self, now: float) -> dict[str, Any] | None:
        """Clear a satisfied zero or report an honest stop_unconfirmed."""
        with self.state_lock:
            pending = self._zero_pending
        if pending is None:
            return None
        # No state_lock while acquiring the backend snapshot (lock order).
        snapshot = self._backend_zero_snapshot()
        with self.state_lock:
            if self._zero_pending is not pending:
                return None  # a newer zero request superseded this one
            if snapshot is None:
                self._zero_pending = None
                return None
            committed = int(snapshot.get("zero_commit_stop_request", 0)) >= int(
                pending["stop_requests"])
            target = tuple(snapshot.get("command_target") or (0.0, 0.0, 0.0))
            no_pending = not bool(snapshot.get("pending_present", False))
            if committed or (target == (0.0, 0.0, 0.0) and no_pending):
                self._zero_pending = None
                for event in reversed(self.zero_events):
                    if event.get("stop_requests") == pending["stop_requests"]:
                        event["confirmed"] = True
                        break
                return None
            if now - pending["requested"] > self.backend_timeout_s:
                self._zero_pending = None
                self.faulted = True
                self.fault_reason = "stop_unconfirmed"
                return protocol.watchdog(
                    session_epoch=self.session_epoch,
                    reason="stop_unconfirmed", ts=now)
            return None

    def _expire_lease_locked(self) -> None:
        self.armed = False
        self.run_id = None
        self.run_generation += 1
        self.lease_deadline = None

    def expire_queued(self, command_id: str, seq: int) -> list[dict[str, Any]]:
        """A command sat in the ingress queue past its TTL: never apply it."""
        return [protocol.ack(session_epoch=self.session_epoch,
                             command_id=command_id, seq=seq,
                             status="rejected", reason="expired_in_queue")]

    def advance_simulation(self, dt: float) -> float:
        """Advance the sole backend (fake fixture or native Isaac runtime).

        Only the server's simulation thread calls this; the backend's own
        ``advance`` enforces its owner-thread contract. The Dimos side never
        steps physics.
        """
        if not getattr(self.backend, "simulated", False):
            raise NotImplementedError("backend is not a simulation backend")
        if getattr(self.backend, "deferred_commit", False):
            # Never hold the authority lock over policy inference/render/step;
            # the backend's own commit barrier serializes plain command state.
            self.backend.advance(dt)
        else:
            with self._backend_lock:
                self.backend.advance(dt)
        watchdog = self._check_zero_confirmation(self._clock())
        if watchdog is not None:
            with self.state_lock:
                self._control_frames.append(watchdog)
        return float(getattr(self.backend, "sim_time_s", 0.0))

    def tick(self, now: float) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        watchdog = self._check_zero_confirmation(now)
        if watchdog is not None:
            out.append(watchdog)
        zero_reason: str | None = None
        with self.state_lock:
            if self.terminal_latched or self.faulted:
                return out
            if self.armed and self.lease_deadline is not None \
                    and now > self.lease_deadline:
                self._expire_lease_locked()
                zero_reason = "lease_expired"
                out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                             reason="lease_expired", ts=now))
            if self._inflight is not None and now > self._inflight["deadline"]:
                self.run_generation += 1
                self._inflight = None
                zero_reason = zero_reason or "command_ttl_expired"
                out.append(protocol.watchdog(session_epoch=self.session_epoch,
                                             reason="command_ttl_expired", ts=now))
            if self.current is not None and now > self.current["deadline"]:
                newer_inflight = (self._inflight is not None
                                  and self._inflight["receipt"]
                                  >= self.current.get("receipt", float("-inf")))
                if not newer_inflight:
                    self.current = None
                    zero_reason = zero_reason or "command_ttl_expired"
                    out.append(protocol.watchdog(
                        session_epoch=self.session_epoch,
                        reason="command_ttl_expired", ts=now))
            if self.armed and (self.last_observation_clock is None or (
                    now - self.last_observation_clock
                    > self.observation_freshness_s)):
                if not self.telemetry_stale:
                    self.telemetry_stale = True
                    # Revoke motion/in-flight work, not the arm itself.
                    if self.current is not None or self._inflight is not None:
                        self.run_generation += 1
                    zero_reason = zero_reason or "stale_telemetry"
                    out.append(protocol.watchdog(
                        session_epoch=self.session_epoch,
                        reason="stale_telemetry", ts=now))
        if zero_reason is not None:
            self._zero(zero_reason)
        return out

    def observation(self, wall_time: float | None = None) -> dict[str, Any]:
        """Build one observation frame; simulator truth is labelled.

        For the native backend the frame, wall clock and sim time come from the
        actual front-camera capture; a missing/stale capture raises instead of
        fabricating an image or stamping health fresh (REWORK-01 R1).  The
        external demo camera never enters this message.
        """
        width = int(self.rgb_mode["width"])
        height = int(self.rgb_mode["height"])
        stale_s = 0.0
        capture = None
        snapshot_source = getattr(self.backend, "rgb_snapshot", None)
        if callable(snapshot_source):
            capture = snapshot_source()
            if capture is None and getattr(
                    self.backend, "requires_fresh_rgb", False):
                raise BackendError(
                    "front camera capture missing/stale; refusing to publish "
                    "an observation")
            if capture is not None:
                if (int(capture["width"]), int(capture["height"])) != (width,
                                                                       height):
                    raise BackendError(
                        "front camera capture dimensions do not match the "
                        "negotiated rgb mode")
                stale_s = float(capture.get("stale_s", 0.0))
        # Snapshot every backend field BEFORE state_lock (REWORK-02 lock order:
        # backend locks -> state_lock, never the reverse).
        with self._backend_lock:
            x, y, yaw = self.backend.pose
            position = tuple(getattr(self.backend, "position", (x, y, 0.0)))
            orientation = tuple(getattr(self.backend, "orientation_wxyz", None)
                                or (math.cos(yaw / 2.0), 0.0, 0.0,
                                    math.sin(yaw / 2.0)))
            velocity = self.backend.velocity
            sim_time = self.backend.sim_time_s
            observed_rest_source = getattr(self.backend, "observed_rest", None)
            observed_rest: bool | None = None
            if observed_rest_source is not None:
                try:
                    observed_rest = bool(
                        observed_rest_source() if callable(observed_rest_source)
                        else observed_rest_source)
                except Exception:
                    observed_rest = False
            camera_tf: list[dict[str, Any]] = []
            camera_tf_source = getattr(self.backend, "camera_tf", None)
            if callable(camera_tf_source):
                camera_tf = list(camera_tf_source())
            calibration = None
            if self.capabilities.get("calibration"):
                calibration_source = getattr(self.backend, "calibration", None)
                if callable(calibration_source):
                    calibration = protocol.validate_calibration(
                        calibration_source())
            rgb_fallback = None
            if capture is None:
                rgb_source = getattr(self.backend, "rgb_frame", None)
                if callable(rgb_source):
                    rgb_fallback = rgb_source()
            requires_fresh_rgb = bool(
                getattr(self.backend, "requires_fresh_rgb", False))
            faulted = bool(getattr(self.backend, "faulted", False))
        with self.state_lock:
            if observed_rest is None:
                observed_rest = (tuple(velocity) == (0.0, 0.0, 0.0)
                                 and self.current is None)
            if capture is not None:
                wall_time = float(capture["capture_wall_s"])
                sim_time = float(capture["capture_sim_s"])
            elif wall_time is None:
                wall_time = time.time()
            tf = [{
                "frame_id": "odom", "child_frame_id": "base_link",
                "translation": [float(position[0]), float(position[1]),
                                float(position[2])],
                "rotation": [float(orientation[1]), float(orientation[2]),
                             float(orientation[3]), float(orientation[0])],
                "ts": sim_time,
            }]
            for link in camera_tf:
                tf.append({**link, "ts": sim_time})
            fresh = not self.faulted and not faulted
            if requires_fresh_rgb:
                fresh = fresh and capture is not None
            frame: dict[str, Any] = {
                "v": protocol.PROTOCOL_VERSION, "type": "observation",
                "session_epoch": self.session_epoch,
                "seq": self.observation_seq,
                "sim_time_s": sim_time,
                "wall_time_s": wall_time,
                "backend": {"kind": self.backend.kind, "simulated": True},
                "health": {"fresh": fresh, "stale_s": stale_s,
                           "observed_rest": observed_rest},
                "pose": {
                    "frame_id": "odom", "child_frame_id": "base_link",
                    "position": [float(position[0]), float(position[1]),
                                 float(position[2])],
                    "orientation": [float(orientation[1]),
                                    float(orientation[2]),
                                    float(orientation[3]),
                                    float(orientation[0])],
                    "sim_time_s": sim_time,
                },
                "tf": tf,
            }
            if self.capabilities.get("calibration"):
                if calibration is None:
                    calibration = protocol.make_calibration(
                        width, height, fx=width, fy=width,
                        cx=width / 2.0, cy=height / 2.0)
                frame["calibration"] = calibration
            if self.capabilities.get("rgb"):
                rgb = capture["raw"] if capture is not None else rgb_fallback
                if rgb is None:
                    if requires_fresh_rgb:
                        raise BackendError(
                            "front camera capture missing; no fixture fallback "
                            "is allowed for the native backend")
                    rgb = self._fixture_rgb(width, height)
                if len(rgb) != width * height * 3:
                    raise BackendError(
                        f"backend rgb frame has {len(rgb)} bytes, expected "
                        f"{width * height * 3}")
                frame["rgb"] = protocol.make_image(width, height, rgb)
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

    One client at a time. ``run()`` starts the watchdog, simulation and
    command workers and then the accept loop; ``start_background()`` uses the
    same ``run()`` path in a thread, so tests and the production CLI share
    one lifecycle. A watchdog thread enforces TTL/lease/telemetry deadlines
    independently of socket ingress; a single command worker is the only
    path that calls ``backend.apply``.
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
        self._bound_inode: tuple[int, int] | None = None
        self._include_simulation = True
        self._fatal_error: str | None = None
        self._link_failures: list[str] = []

    @property
    def fatal_error(self) -> str | None:
        return self._fatal_error

    @property
    def link_failures(self) -> list[str]:
        return list(self._link_failures)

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
                # A send failure means the peer is gone (for example the
                # intentional disconnect scenario).  Treat it as a link loss:
                # zero and latch terminal, but do not turn it into a server
                # fault/exit failure.  The zero itself is still confirmed by
                # the physics-owner commit before shutdown.
                self._link_failures.append(f"send_failed:{exc}")
                self._close_client()
                self.core.disconnect(timeout=0.5)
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
            # Large RGB frames must not trip the short watchdog cadence; the
            # timeout also bounds recv so shutdown/disconnect stay responsive.
            conn.settimeout(max(self.tick_s, 0.5))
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
                cmd = protocol.validate_command(
                    message,
                    allow_combined_axis=self.core.allow_combined_axis)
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
                continue
            message, receipt = item
            try:
                cmd = protocol.validate_command(
                    message,
                    allow_combined_axis=self.core.allow_combined_axis)
            except protocol.ProtocolError as exc:
                self._send(protocol.error(code=exc.code, detail=exc.detail))
                continue
            if self.core.command_expired(receipt, cmd["ttl_s"]):
                self._send(self.core.expire_queued(cmd["command_id"], cmd["seq"])[0])
                continue
            try:
                frames = self.core.handle(message, receipt)
            except Exception:
                self.core.fault("worker_exception")
                self._close_client()
                continue
            for frame in frames:
                if not self._send(frame):
                    break

    def _watchdog_loop(self) -> None:
        while not self._stop.wait(self.tick_s):
            try:
                frames = self.core.tick(time.monotonic())
            except Exception:
                self.core.fault("worker_exception")
                self._close_client()
                continue
            for frame in frames:
                if not self._send(frame):
                    break

    def _simulation_loop(self) -> None:
        last_sim = time.monotonic()
        last_obs = 0.0
        while not self._stop.is_set():
            if self._stop.wait(self.sim_period_s):
                return
            now = time.monotonic()
            dt = max(now - last_sim, 0.0)
            last_sim = now
            if getattr(self.core.backend, "simulated", False):
                try:
                    self.core.advance_simulation(dt)
                except Exception as exc:
                    # Fail closed: a physics/policy fault must stop the run,
                    # never continue stepping or silently reset.
                    self._errors.append(f"simulation_failure:{exc}")
                    self.core.fault("native_step_failure")
                    self._fatal_error = "native_step_failure"
                    self._close_client()
                    self._stop.set()
                    return
                for frame in self.core.take_commit_events():
                    if self._connected.is_set() and not self._send(frame):
                        break
            capture_ready = getattr(self.core.backend, "capture_ready", True)
            if (self._connected.is_set() and self.core.ready and capture_ready
                    and now - last_obs >= self.observation_period_s):
                last_obs = now
                try:
                    observation = self.core.observation(time.time())
                except Exception as exc:
                    self._errors.append(f"observation_failure:{exc}")
                    self.core.fault("observation_failure")
                    self._fatal_error = "observation_failure"
                    self._close_client()
                    self._stop.set()
                    return
                if self._send(observation):
                    for ack in self.core.drain_acks():
                        self._send(ack)

    # -- lifecycle ----------------------------------------------------

    def _bind(self) -> socket.socket:
        if self.endpoint.startswith("unix://"):
            path = self.endpoint[len("unix://"):]
            if not path.startswith("/"):
                raise ValueError("unix endpoint must be absolute")
            if os.path.exists(path):
                # Never unlink an active or unowned socket.
                raise ValueError(f"endpoint already exists; use a private path: {path}")
            self._unix_path = path
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(path)
            os.chmod(path, 0o600)
            info = os.stat(path)
            self._bound_inode = (info.st_dev, info.st_ino)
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

    def _cleanup_endpoint(self) -> None:
        if self._unix_path is None or self._bound_inode is None:
            return
        try:
            info = os.stat(self._unix_path)
        except FileNotFoundError:
            return
        if (info.st_dev, info.st_ino) != self._bound_inode:
            return  # someone else owns this path now; never unlink it
        if info.st_uid != os.getuid():
            return
        try:
            os.unlink(self._unix_path)
        except FileNotFoundError:
            pass

    def _start_workers(self, include_simulation: bool = True) -> None:
        workers = [("watchdog", self._watchdog_loop)]
        if include_simulation:
            workers.append(("simulation", self.simulation_loop))
        workers.append(("command", self._command_loop))
        for name, target in workers:
            thread = self._threads.get(name)
            if thread is not None and thread.is_alive():
                continue
            thread = threading.Thread(target=target, daemon=True,
                                      name=f"isaac-go2-{name}")
            thread.start()
            self._threads[name] = thread

    def run(self) -> None:
        """Start workers and serve; the production CLI and tests share this."""
        self._start_workers(include_simulation=self._include_simulation)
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
                self._cleanup_endpoint()

    def _run_accept(self) -> None:
        """Accept loop wrapper: a bind/accept failure must stop the run."""
        try:
            self.run()
        except Exception as exc:
            self._errors.append(f"accept_failed:{exc}")
            self._fatal_error = "accept_failed"
            self._stop.set()

    def start_background(self, include_simulation: bool = True) -> None:
        # The native Isaac runner owns the Kit main thread and calls
        # simulation_loop() itself; all other worker threads still start in
        # the accept thread.
        self._include_simulation = include_simulation
        thread = threading.Thread(target=self._run_accept, daemon=True,
                                  name="isaac-go2-accept")
        thread.start()
        self._threads["accept"] = thread

    def simulation_loop(self) -> None:
        """Run the simulation loop on the calling (Kit main) thread."""
        try:
            self._simulation_loop()
        finally:
            self._final_zero_on_physics_thread()

    def _final_zero_on_physics_thread(self) -> None:
        """Commit a final zero on the physics thread when the run ends."""
        try:
            self.core._zero("shutdown")
            self.core.advance_simulation(self.sim_period_s)
            for frame in self.core.take_commit_events():
                if self._connected.is_set():
                    self._send(frame)
        except Exception as exc:
            self._errors.append(f"final_zero_failed:{exc}")

    def shutdown(self) -> list[str]:
        """Stop owned workers and close our own socket; report failures."""
        self._stop.set()
        try:
            self._commands.put_nowait(None)
        except queue.Full:
            pass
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
        if not self.core.disconnect(timeout=0.5):
            self._errors.append("stop_unconfirmed:backend_lock_busy")
        self._cleanup_endpoint()
        return list(self._errors)


class _FatalClientError(Exception):
    """Internal: close this client connection (fail closed)."""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isaac Go2 server skeleton (fake backend)")
    parser.add_argument("--endpoint", default="unix:///tmp/dimos_isaac_go2.sock")
    parser.add_argument("--fake", action="store_true",
                        help="offline deterministic fake backend (required in M3-01B)")
    parser.add_argument("--allow-run", action="append", default=[],
                        metavar="RUN_ID",
                        help="explicitly authorize a simulation run id "
                             "(server default is deny-all)")
    args = parser.parse_args(argv)
    if not args.fake:
        raise SystemExit("M3-01C scope: the real Isaac backend is not available here; "
                         "use --fake for offline tests")
    authority = FixtureRunAuthority(tuple(args.allow_run))
    core = IsaacGo2ServerCore(FakeRuntimeBackend(), authority=authority)
    server = IsaacGo2Server(args.endpoint, core)
    errors: list[str] = []
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        errors = server.shutdown()
    if errors:
        print(f"[server] shutdown errors: {errors}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
