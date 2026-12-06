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

"""Dimos-side Isaac Go2 connection (simulation-only, versioned contract).

Publishes the same stream types the Go2/Habitat connections publish so the
existing skills and adapters keep working unchanged:

    color_image  Out[Image]        odom  Out[PoseStamped]
    tf           Out[TFMessage]    camera_info Out[CameraInfo]
    cmd_vel      In[Twist]

The connection never steps the simulation, never imports Isaac, never
accepts ground truth, and never falls back to a physical robot. Any nonzero
command requires an explicit simulation-only arm bound to an injected
authority, a live lease, a fresh server observation and a fresh local
readiness state; stop/cancel latch locally before they are sent and keep
the observed-rest feedback in status.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
import math
import threading
import time
from typing import Any, Protocol

from reactivex.disposable import Disposable

from dimos.core.core import rpc
from dimos.core.module import Module, ModuleConfig
from dimos.core.stream import In, Out
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Transform import Transform
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.sensor_msgs.CameraInfo import CameraInfo
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.msgs.tf2_msgs.TFMessage import TFMessage
from dimos.simulation.isaac_go2 import protocol
from dimos.simulation.isaac_go2.observation import (
    CANDIDATE_SUPERSEDED,
    ModelObservation,
    ObservationEnvelope,
    ObservationGate,
    ObservationGateConfig,
)
from dimos.simulation.isaac_go2.transport import TransportError, UnixSocketClient

MAX_ERRORS = 64


class IsaacGo2ConnectionError(RuntimeError):
    """The client-side contract was violated (fail closed)."""


class SimulationAuthority(Protocol):
    """Existing authorization surface for a simulation run (mock in tests)."""

    def authorize(self, run_id: str) -> bool: ...


class DenyAllAuthority:
    """Default: no run is authorized until an operator-provided authority says so."""

    def authorize(self, run_id: str) -> bool:
        return False


class RunIdAllowList:
    """Operator-configured allow list for simulation run IDs.

    The list is configuration, never chosen by the Skill/model.  The default
    connection authority remains deny-all.
    """

    def __init__(self, run_ids: tuple[str, ...]) -> None:
        self._run_ids = frozenset(run_ids)

    def authorize(self, run_id: str) -> bool:
        return run_id in self._run_ids


class IsaacGo2ClientCore:
    """Deterministic client state machine (transport-agnostic, thread-safe)."""

    def __init__(self, send: Callable[[dict], None],
                 freshness_s: float = 0.5,
                 allow_combined_axis: bool = False) -> None:
        self._send = send
        self.freshness_s = float(freshness_s)
        self.allow_combined_axis = bool(allow_combined_axis)
        self.session_epoch: int | None = None
        self.server_id: str | None = None
        self.capabilities: dict[str, bool] = {}
        self.rgb_mode: dict[str, Any] = {}
        self.seq = 0
        self.connected = False
        self.armed = False
        self.pending_run_id: str | None = None
        self.run_id: str | None = None
        self.run_generation = 0
        self.renew_requested_at: float | None = None
        self.terminal = False
        self.faulted = False
        self.ready_for_motion = False
        self.last_ack: dict | None = None
        self.last_watchdog: dict | None = None
        self.errors: deque[dict] = deque(maxlen=MAX_ERRORS)
        self.observations = 0
        self.dropped_observations = 0
        self.last_observation_seq = -1
        self._pending_candidate: dict[str, Any] | None = None
        self.last_fresh_capture: float | None = None
        self.last_fresh_receipt: float | None = None
        self.last_capture_wall_time_s: float | None = None
        self.last_receipt_monotonic: float | None = None
        self.last_sim_time_s: float | None = None
        self.last_observed_rest: bool | None = None
        self.last_tf: list[dict] = []
        self._link_lost = False
        self.ack_history: deque[dict] = deque(maxlen=256)
        self._outstanding: dict[str, float] = {}
        self.ack_timeout_s = 2.0
        self._lock = threading.RLock()

    # -- handshake / arm -----------------------------------------------

    def hello(self) -> None:
        with self._lock:
            self._send(protocol.hello())

    def arm(self, run_id: str, lease_ttl_s: float = 2.0) -> str:
        with self._lock:
            if not self.connected or self.session_epoch is None or self.server_id is None:
                raise IsaacGo2ConnectionError("cannot arm before welcome")
            if self.terminal or self.faulted:
                raise IsaacGo2ConnectionError("terminal/fault latch: reset required")
            self.pending_run_id = run_id
            self._send(protocol.arm(session_epoch=self.session_epoch,
                                    run_id=run_id, lease_ttl_s=lease_ttl_s,
                                    server_id=self.server_id))
            return run_id

    def renew(self) -> None:
        with self._lock:
            if not self.armed or self.run_id is None or self.session_epoch is None:
                raise IsaacGo2ConnectionError("cannot renew without an active arm")
            self.renew_requested_at = time.time()
            self._send(protocol.renew(session_epoch=self.session_epoch,
                                      run_id=self.run_id,
                                      generation=self.run_generation,
                                      server_id=self.server_id))

    # -- inbound -------------------------------------------------------

    def on_frame(self, frame: dict, now: float | None = None,
                 commit_ready: bool = True) -> dict | None:
        """Apply one inbound frame; returns an observation event or None.

        ``commit_ready=False`` stages the observation as a candidate: motion
        readiness and freshness are NOT committed until ``commit_observation``
        is called after the observation gate accepts it.  The default (True)
        keeps the core-only path compatible.
        """
        kind = frame.get("type")
        with self._lock:
            if kind == "welcome":
                return self._welcome(frame)
            if kind == "armed":
                self._armed(frame)
                return None
            if kind == "renewed":
                renewed = protocol.validate_renewed(frame)
                self._require_epoch(renewed["session_epoch"])
                if (not self.armed or renewed["run_id"] != self.run_id
                        or renewed["generation"] != self.run_generation):
                    raise IsaacGo2ConnectionError("renewed for an inactive/stale arm")
                self.renew_requested_at = None
                return None
            if kind == "ack":
                self._ack(frame)
                return None
            if kind == "watchdog":
                self._watchdog(frame)
                return None
            if kind == "error":
                self._error(frame)
                return None
            if kind == "observation":
                return self._observation(frame, now,
                                         commit_ready=commit_ready)
        raise IsaacGo2ConnectionError(f"unexpected message type {kind!r}")

    def _welcome(self, frame: dict) -> None:
        welcome = protocol.validate_welcome(frame)
        epoch = welcome["session_epoch"]
        if self.session_epoch is not None and epoch < self.session_epoch:
            raise IsaacGo2ConnectionError("stale welcome epoch")
        if epoch != self.session_epoch:
            # R3: a new epoch resets sequence, freshness and ACK state.
            self.last_observation_seq = -1
            self._pending_candidate = None
            self.last_fresh_capture = None
            self.last_fresh_receipt = None
            self.last_ack = None
            self.last_watchdog = None
            self.ready_for_motion = False
        self.session_epoch = epoch
        self.server_id = welcome["server_id"]
        self.capabilities = welcome["capabilities"]
        self.rgb_mode = welcome["rgb_mode"]
        self.connected = True
        self._link_lost = False
        self.terminal = bool(welcome["terminal"])
        self.armed = bool(welcome["armed"]) and not self.terminal
        self.run_id = None
        self.run_generation = 0
        self.pending_run_id = None
        self.renew_requested_at = None
        self.faulted = False

    def _armed(self, frame: dict) -> None:
        armed = protocol.validate_armed(frame)
        self._require_epoch(armed["session_epoch"])
        if self.terminal:
            # A delayed arm response after cancel must not re-authorize.
            self.pending_run_id = None
            return
        if self.pending_run_id is None or armed["run_id"] != self.pending_run_id:
            raise IsaacGo2ConnectionError("armed for an unexpected run")
        self.armed = True
        self.run_id = armed["run_id"]
        self.run_generation = armed["generation"]
        self.pending_run_id = None

    def _ack(self, frame: dict) -> None:
        ack = protocol.validate_ack(frame)
        self._require_epoch(ack["session_epoch"])
        self.ack_history.append({
            "command_id": ack["command_id"],
            "seq": ack["seq"],
            "status": ack["status"],
            "reason": ack.get("reason") or "",
            "receipt_monotonic_ns": time.monotonic_ns(),
            "receipt_wall_s": time.time(),
        })
        sent = self._outstanding.pop(ack["command_id"], None)
        if sent is None:
            return  # stale/unsolicited ACK: never changes latch/ready state
        if time.monotonic() - sent > self.ack_timeout_s:
            return  # stale result
        self.last_ack = ack
        reason = ack.get("reason") or ""
        if ack["status"] == "rejected" and (
                reason.startswith("terminal_latched")
                or reason in ("not_armed", "lease_expired", "faulted")):
            if reason.startswith("terminal_latched"):
                self.terminal = True
            self.armed = False
            self.ready_for_motion = False
        if ack["status"] == "already_stopped":
            self.terminal = True
            self.armed = False
            self.ready_for_motion = False
        if ack["status"] == "observed_rest":
            self.last_observed_rest = True

    def _watchdog(self, frame: dict) -> None:
        wd = protocol.validate_watchdog(frame)
        self._require_epoch(wd["session_epoch"])
        self.last_watchdog = wd
        if wd["reason"] in ("lease_expired", "backend_failure",
                            "stale_telemetry"):
            self.armed = False
            self.ready_for_motion = False
        if wd["reason"] == "backend_failure":
            self.faulted = True

    def _error(self, frame: dict) -> None:
        err = protocol.validate_error(frame)
        self.errors.append(err)
        if err["code"] in ("not_armed", "lease_expired"):
            self.armed = False
            self.ready_for_motion = False
        if err["code"] == "faulted":
            self.faulted = True
            self.armed = False
            self.ready_for_motion = False
        if err["code"] in ("bad_version", "bad_state"):
            self.connected = False
            self.ready_for_motion = False

    def _require_epoch(self, epoch: int) -> None:
        if self.session_epoch is None or epoch != self.session_epoch:
            raise IsaacGo2ConnectionError(f"inbound frame epoch {epoch} != session "
                                          f"{self.session_epoch}")

    def _stale_event(self, reason: str, obs: dict[str, Any], now: float,
                     **extra: Any) -> dict[str, Any]:
        """A core-rejected observation keeps its real identity and reason."""
        event = {
            "type": "observation", "stale": True, "reason": reason,
            "server_id": self.server_id,
            "session_epoch": obs["session_epoch"],
            "seq": obs["seq"],
            "sim_time_s": obs["sim_time_s"],
            "wall_time_s": obs["wall_time_s"],
            "receipt_wall_s": now,
            "receipt_monotonic_ns": time.monotonic_ns(),
            "receipt_context": self.receipt_context_locked(),
        }
        event.update(extra)
        return event

    def receipt_context_locked(self) -> dict[str, Any]:
        """Receipt-time run context; caller holds ``_lock``."""
        return {"run_id": self.run_id, "generation": self.run_generation,
                "armed": self.armed}

    def _observation(self, frame: dict, now: float | None,
                     commit_ready: bool = True) -> dict:
        obs = protocol.validate_observation(
            frame, expected_capabilities=self.capabilities,
            expected_rgb_mode=self.rgb_mode or None)
        self._require_epoch(obs["session_epoch"])
        now = time.time() if now is None else now
        if obs["seq"] <= self.last_observation_seq:
            self.dropped_observations += 1
            self.ready_for_motion = False
            return self._stale_event("out_of_order", obs, now)
        self.last_observation_seq = obs["seq"]
        self.observations += 1
        wall = obs["wall_time_s"]
        if wall > now + protocol.MAX_CLOCK_SKEW_S:
            self.dropped_observations += 1
            self.ready_for_motion = False
            return self._stale_event("future", obs, now)
        age = max(now - wall, 0.0)
        if not obs["fresh"] or age > self.freshness_s:
            self.dropped_observations += 1
            self.ready_for_motion = False
            return self._stale_event(
                "stale" if not obs["fresh"] else "stale_age", obs, now,
                age=age)
        if self.capabilities.get("rgb") and obs["rgb"] is None:
            raise IsaacGo2ConnectionError("declared rgb is missing")
        receipt_monotonic = time.monotonic()
        receipt_monotonic_ns = time.monotonic_ns()
        context = self.receipt_context_locked()
        candidate = {
            "seq": obs["seq"],
            "receipt_monotonic_ns": receipt_monotonic_ns,
            "receipt_monotonic": receipt_monotonic,
            "receipt_wall_s": now,
            "capture_wall_s": wall,
            "sim_time_s": obs["sim_time_s"],
            "observed_rest": obs["observed_rest"],
            "tf": list(obs["tf"]),
        }
        if commit_ready:
            self._commit_candidate_locked(candidate)
        else:
            # R1-CLOSURE: a candidate observation must not authorize motion
            # until the gate accepts it and commit_observation() runs.
            self._pending_candidate = candidate
        return {"type": "observation", "stale": False, "age": age,
                "server_id": self.server_id,
                "session_epoch": obs["session_epoch"],
                "seq": obs["seq"], "pose": obs["pose"], "tf": obs["tf"],
                "rgb": obs["rgb"], "calibration": obs["calibration"],
                "sim_time_s": obs["sim_time_s"], "wall_time_s": wall,
                "receipt_wall_s": now,
                "receipt_monotonic": receipt_monotonic,
                "receipt_monotonic_ns": receipt_monotonic_ns,
                "fresh": obs["fresh"], "stale_s": obs["stale_s"],
                "backend_kind": obs["backend_kind"],
                "backend_simulated": True,
                "observed_rest": obs["observed_rest"],
                "receipt_context": context,
                "candidate": not commit_ready}

    def _commit_candidate_locked(self, candidate: dict[str, Any]) -> None:
        self.ready_for_motion = True
        self.last_fresh_capture = candidate["capture_wall_s"]
        self.last_fresh_receipt = candidate["receipt_wall_s"]
        self.last_capture_wall_time_s = candidate["capture_wall_s"]
        self.last_receipt_monotonic = candidate["receipt_monotonic"]
        self.last_sim_time_s = candidate["sim_time_s"]
        self.last_observed_rest = candidate["observed_rest"]
        self.last_tf = list(candidate["tf"])

    def commit_observation(self, seq: int, receipt_monotonic_ns: int) -> bool:
        """Commit readiness/freshness for the candidate after gate acceptance.

        The candidate must still be the one this event staged; a superseded
        candidate fails closed (returns False) and never commits readiness.
        """
        with self._lock:
            candidate = self._pending_candidate
            if candidate is None or candidate["seq"] != seq or \
                    candidate["receipt_monotonic_ns"] != receipt_monotonic_ns:
                return False
            self._pending_candidate = None
            self._commit_candidate_locked(candidate)
            return True

    def reject_observation(self, seq: int, reason: str) -> None:
        """Clear a candidate after a gate rejection; never refresh freshness."""
        with self._lock:
            candidate = self._pending_candidate
            if candidate is not None and candidate["seq"] == seq:
                self._pending_candidate = None
            self.ready_for_motion = False
            self.errors.append({"code": "observation_rejected",
                                "detail": reason})

    def receipt_context(self) -> dict[str, Any]:
        """Snapshot run/generation at receipt under the core lock.

        This is client receipt-time context, not capture-time authorization.
        """
        with self._lock:
            return {"run_id": self.run_id,
                    "generation": self.run_generation,
                    "armed": self.armed}

    def note_observation_rejected(self, reason: str) -> None:
        """A rejected observation must not leave motion readiness latched."""
        with self._lock:
            self.ready_for_motion = False
            self._pending_candidate = None
            self.errors.append({"code": "observation_rejected",
                                "detail": reason})

    # -- outbound ------------------------------------------------------

    def _remember_outstanding(self, command_id: str) -> None:
        self._outstanding[command_id] = time.monotonic()
        while len(self._outstanding) > 64:
            self._outstanding.pop(next(iter(self._outstanding)))

    def link_lost(self) -> None:
        with self._lock:
            self.connected = False
            self._link_lost = True
            self.armed = False
            self.ready_for_motion = False
            self._pending_candidate = None
            self.pending_run_id = None
            self.renew_requested_at = None
            self._outstanding.clear()

    def send_velocity(self, vx: float, vy: float, yaw_rate: float,
                      ttl_s: float = 0.25, now: float | None = None) -> str:
        with self._lock:
            if not self.connected or self.session_epoch is None:
                raise IsaacGo2ConnectionError("cannot command before welcome (not ready)")
            if self.terminal or self.faulted:
                raise IsaacGo2ConnectionError("terminal/fault latch: explicit rearm required")
            if not self.armed:
                raise IsaacGo2ConnectionError("not armed: no simulation authorization")
            values = {"vx": vx, "vy": vy, "yaw_rate": yaw_rate}
            for name, value in values.items():
                if isinstance(value, bool) or not isinstance(value, (int, float)) \
                        or not math.isfinite(float(value)):
                    raise IsaacGo2ConnectionError(f"{name} must be finite")
                if abs(float(value)) > protocol.MAX_ABS_VEL:
                    raise IsaacGo2ConnectionError(
                        f"{name} exceeds the ±{protocol.MAX_ABS_VEL} software cap")
            if sum(1 for v in values.values() if v != 0.0) > 1:
                if not self.allow_combined_axis:
                    raise IsaacGo2ConnectionError(
                        "combined-axis command is not allowed")
                if not self.capabilities.get("combined_axis"):
                    raise IsaacGo2ConnectionError(
                        "server did not negotiate opt-in combined-axis mode")
                if float(vy) != 0.0 or float(vx) == 0.0 or float(yaw_rate) == 0.0:
                    raise IsaacGo2ConnectionError(
                        "combined-axis opt-in supports only vx + yaw_rate (vy=0)")
            nonzero = any(v != 0.0 for v in values.values())
            now = time.time() if now is None else now
            if nonzero:
                if not self.ready_for_motion:
                    raise IsaacGo2ConnectionError("no fresh observation; nonzero refused")
                if (self.last_fresh_capture is None or self.last_fresh_receipt is None
                        or now - self.last_fresh_capture > self.freshness_s
                        or now - self.last_fresh_receipt > self.freshness_s):
                    self.ready_for_motion = False
                    raise IsaacGo2ConnectionError("observation is stale; nonzero refused")
            self.seq += 1
            command_id = f"cmd-{self.session_epoch}-{self.seq}"
            self._send(protocol.command(
                session_epoch=self.session_epoch, command_id=command_id,
                seq=self.seq, vx=float(vx), vy=float(vy),
                yaw_rate=float(yaw_rate), ttl_s=float(ttl_s),
                run_id=self.run_id, generation=self.run_generation,
                server_id=self.server_id))
            self._remember_outstanding(command_id)
            return command_id

    def send_stop(self) -> str:
        # R2: latch locally BEFORE the send; a lost ACK or a racing cmd_vel
        # can never re-authorize motion after a stop intent.
        with self._lock:
            self.terminal = True
            self.armed = False
            self.ready_for_motion = False
            self._pending_candidate = None
            if not self.connected or self.session_epoch is None:
                raise IsaacGo2ConnectionError("cannot stop before welcome")
            self.seq += 1
            command_id = f"stop-{self.session_epoch}-{self.seq}"
            self._send(protocol.stop_command(
                session_epoch=self.session_epoch, command_id=command_id,
                seq=self.seq))
            self._remember_outstanding(command_id)
            return command_id

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "connected": self.connected,
                "session_epoch": self.session_epoch,
                "server_id": self.server_id,
                "capabilities": dict(self.capabilities),
                "rgb_mode": dict(self.rgb_mode),
                "armed": self.armed,
                "run_id": self.run_id,
                "run_generation": self.run_generation,
                "pending_run_id": self.pending_run_id,
                "renew_pending": self.renew_requested_at is not None,
                "terminal": self.terminal,
                "faulted": self.faulted,
                "ready_for_motion": self.ready_for_motion,
                "last_ack": self.last_ack,
                "last_watchdog": self.last_watchdog,
                "errors": list(self.errors),
                "observations": self.observations,
                "dropped_observations": self.dropped_observations,
                "last_observation_seq": self.last_observation_seq,
                "last_fresh_capture": self.last_fresh_capture,
                "last_capture_wall_time_s": self.last_capture_wall_time_s,
                "last_receipt_monotonic": self.last_receipt_monotonic,
                "last_sim_time_s": self.last_sim_time_s,
                "last_observed_rest": self.last_observed_rest,
                "last_tf": list(self.last_tf),
                "extrinsics_source": ("isaac_observation_tf"
                                      if self.last_tf else "none"),
                "link_lost": self._link_lost,
                "ack_history": list(self.ack_history),
            }


class IsaacGo2ConnectionConfig(ModuleConfig):
    endpoint: str = "unix:///tmp/dimos_isaac_go2.sock"
    ttl_s: float = 0.25
    freshness_s: float = 0.5
    connect_timeout_s: float = 3.0
    lease_ttl_s: float = 2.0
    allow_combined_axis: bool = False
    allow_run_ids: tuple[str, ...] = ()


class IsaacGo2Connection(Module):
    """Simulation-only Dimos connection to the Isaac Go2 server process."""

    config: IsaacGo2ConnectionConfig

    color_image: Out[Image]
    odom: Out[PoseStamped]
    tf: Out[TFMessage]
    camera_info: Out[CameraInfo]
    # M3-02B: the atomic observation envelope built from the same server event
    # as color_image/odom/tf/camera_info. Consumers that need exact binding
    # (the future VLN model input) subscribe here and bind the image by hash;
    # they never reconstruct an observation from the latest stream values.
    observation: Out[ObservationEnvelope]
    # M3-02B REWORK-02: the atomic model-facing payload (accepted envelope +
    # the exact RGB bytes from the same event). Consumers never pair streams.
    model_observation: Out[ModelObservation]
    cmd_vel: In[Twist]

    authority: SimulationAuthority

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        allowed = self.config.allow_run_ids
        if isinstance(allowed, str):
            allowed = (allowed,)
        self.authority = (RunIdAllowList(tuple(allowed))
                          if allowed
                          else DenyAllAuthority())
        self._client: UnixSocketClient | None = None
        self._core: IsaacGo2ClientCore | None = None
        self._thread: threading.Thread | None = None
        self._running = threading.Event()
        self._observation_gate: ObservationGate | None = None
        self._observation_rejections = 0
        self._last_observation_rejection: dict[str, Any] | None = None

    @rpc
    def start(self) -> None:
        # Connect before the Module lifecycle: a refused endpoint leaves no
        # half-started module behind, and an off-contract endpoint fails here.
        self._client = UnixSocketClient(self.config.endpoint,
                                        self.config.connect_timeout_s)
        self._core = IsaacGo2ClientCore(self._client.send,
                                        self.config.freshness_s,
                                        allow_combined_axis=(
                                            self.config.allow_combined_axis))
        try:
            self._core.hello()
            welcome = self._client.recv(self.config.connect_timeout_s)
            if welcome is None:
                raise IsaacGo2ConnectionError("no welcome within connect timeout")
            self._core.on_frame(welcome)
            if (self.config.allow_combined_axis
                    and not self._core.capabilities.get("combined_axis")):
                raise IsaacGo2ConnectionError(
                    "server did not negotiate opt-in combined-axis mode")
            rgb_mode = self._core.rgb_mode or {}
            expected_width = (int(rgb_mode["width"])
                              if self._core.capabilities.get("rgb") else None)
            expected_height = (int(rgb_mode["height"])
                               if self._core.capabilities.get("rgb") else None)
            self._observation_gate = ObservationGate(ObservationGateConfig(
                expected_width=expected_width,
                expected_height=expected_height))
            if self._core.session_epoch is None:
                raise IsaacGo2ConnectionError("welcome carried no session epoch")
            self._observation_gate.bind_session(self._core.server_id,
                                                self._core.session_epoch)
        except Exception:
            self._client.close()
            self._client = None
            self._core = None
            self._observation_gate = None
            raise
        super().start()
        try:
            self.register_disposable(
                Disposable(self.cmd_vel.subscribe(self._on_cmd_vel)))
            self._running.set()
            self._thread = threading.Thread(target=self._reader, daemon=True)
            self._thread.start()
        except Exception:
            self._running.clear()
            if self._thread is not None:
                self._thread.join(timeout=1.0)
            assert self._client is not None
            self._client.close()
            self._core.link_lost()  # type: ignore[union-attr]
            super().stop()
            raise

    def _reader(self) -> None:
        assert self._client is not None and self._core is not None
        while self._running.is_set():
            try:
                frame = self._client.recv(0.2)
            except TransportError:
                self._drop_link()
                break
            if frame is None:
                continue
            try:
                event = self._core.on_frame(frame, commit_ready=False)
                if event is not None:
                    self._publish_observation(event)
            except Exception as exc:
                # R3: an invalid frame or a failing publish path closes the
                # link; never stay connected with a contract violation.
                self._core.errors.append({
                    "code": "reader_exception", "detail": str(exc)})
                self._drop_link()
                break

    def _record_rejection(self, record: dict[str, Any]) -> None:
        self._observation_rejections += 1
        self._last_observation_rejection = record

    def _publish_observation(self, event: dict) -> None:
        assert self._core is not None
        assert self._observation_gate is not None
        if event.get("stale"):
            # Core-level rejection: keep its real identity and reason.
            self._record_rejection({
                "reason": event.get("reason", "stale"),
                "detail": event.get("detail", ""),
                "server_id": event.get("server_id"),
                "session_epoch": event.get("session_epoch"),
                "observation_seq": event.get("seq"),
                "receipt_wall_time_s": event.get("receipt_wall_s"),
                "receipt_monotonic_ns": event.get("receipt_monotonic_ns"),
            })
            self._core.note_observation_rejected(
                str(event.get("reason", "stale")))
            return
        context = event.get("receipt_context") or self._core.receipt_context()
        # R1: validate BEFORE any observation-derived stream is published.
        # A rejected event never reaches the model-facing observation stream
        # and never leaves motion readiness latched.
        envelope, rejection = self._observation_gate.accept(
            event,
            server_id=self._core.server_id,
            armed_run_id=context["run_id"],
            armed_run_generation=(context["generation"]
                                  if context["run_id"] is not None else None),
            client_publish_wall_time_s=time.time(),
            require_calibration=bool(
                self._core.capabilities.get("calibration", False)),
            require_camera_tf=(event.get("backend_kind") == "isaac"))
        if rejection is not None:
            self._record_rejection(rejection.to_dict())
            self._core.reject_observation(event["seq"], rejection.reason)
            return
        assert envelope is not None
        if not self._core.commit_observation(
                event["seq"], event["receipt_monotonic_ns"]):
            # The candidate was superseded between receipt and gate commit;
            # fail closed rather than publish an uncommitted observation.
            self._record_rejection({
                "reason": CANDIDATE_SUPERSEDED,
                "detail": "core candidate was superseded before commit",
                "server_id": event.get("server_id"),
                "session_epoch": event.get("session_epoch"),
                "observation_seq": event.get("seq"),
                "receipt_wall_time_s": event.get("receipt_wall_s"),
                "receipt_monotonic_ns": event.get("receipt_monotonic_ns"),
            })
            self._core.reject_observation(event["seq"], CANDIDATE_SUPERSEDED)
            return
        pose = event["pose"]
        wall = event["wall_time_s"]
        odom = PoseStamped(
            ts=wall, frame_id=pose["frame_id"],
            position=pose["position"], orientation=pose["orientation"])
        self.odom.publish(odom)
        # Publish only transforms the server actually measured in Isaac; the
        # fixture base_link->camera_link->camera_optical chain is gone.
        transforms: list[Transform] = []
        camera_frame = "camera_optical"
        for link in event.get("tf", []):
            transforms.append(Transform(
                translation=Vector3(*link["translation"]),
                rotation=Quaternion(*link["rotation"]),
                frame_id=link["frame_id"],
                child_frame_id=link["child_frame_id"],
                ts=link.get("ts", wall)))
            if link["frame_id"] == "base_link":
                camera_frame = link["child_frame_id"]
        if transforms:
            self.tf.publish(TFMessage(*transforms))
        rgb = event.get("rgb")
        if rgb is not None:
            import numpy as np
            array = np.frombuffer(rgb["raw"], dtype=np.uint8).reshape(
                rgb["height"], rgb["width"], rgb["channels"])
            self.color_image.publish(Image.from_numpy(
                array, format=ImageFormat.RGB, ts=wall,
                frame_id=camera_frame))
        calibration = event.get("calibration")
        if calibration is not None:
            self.camera_info.publish(CameraInfo(
                height=calibration["height"], width=calibration["width"],
                distortion_model=calibration["distortion_model"],
                D=list(calibration["D"]), K=list(calibration["K"]),
                R=list(calibration["R"]), P=list(calibration["P"]),
                frame_id=camera_frame, ts=wall))
        assert envelope is not None
        self.observation.publish(envelope)
        raw = bytes(event["rgb"]["raw"])
        camera_frame = next(
            (link["child_frame_id"] for link in envelope.tf
             if link["frame_id"] == "base_link"), "camera_optical")
        self.model_observation.publish(ModelObservation(
            envelope=envelope,
            image_bytes=raw,
            image_width=envelope.image_width,
            image_height=envelope.image_height,
            image_format=envelope.image_format,
            frame_id=camera_frame,
            image_ts=envelope.capture_wall_time_s))

    def _on_cmd_vel(self, twist: Twist) -> None:
        if self._core is None:
            return
        try:
            self._core.send_velocity(
                float(twist.linear.x), float(twist.linear.y),
                float(twist.angular.z), self.config.ttl_s)
        except IsaacGo2ConnectionError:
            # Fail closed: out-of-contract commands are dropped, never dispatched.
            return
        except TransportError:
            self._drop_link()

    def _drop_link(self) -> None:
        """Close the transport on a failure; never keep a stale lease/ready."""
        self._running.clear()
        if self._client is not None:
            self._client.close()
        if self._core is not None:
            self._core.link_lost()

    # -- explicit simulation authorization ----------------------------

    @rpc
    def arm(self, run_id: str) -> dict[str, Any]:
        """Authorize and arm one simulation run through the injected authority."""
        if self._core is None:
            return {"armed": False, "reason": "not started"}
        if not self.authority.authorize(run_id):
            return {"request_sent": False, "armed": False,
                    "reason": "authorization denied"}
        try:
            self._core.arm(run_id, self.config.lease_ttl_s)
        except (IsaacGo2ConnectionError, TransportError) as exc:
            self._drop_link()
            return {"request_sent": False, "armed": False, "reason": str(exc)}
        return {"request_sent": True, "armed": self._core.armed,
                "pending_run_id": self._core.pending_run_id,
                "note": "armed becomes true only after the server's armed ACK"}

    @rpc
    def renew(self) -> dict[str, Any]:
        if self._core is None:
            return {"renewed": False, "reason": "not started"}
        try:
            self._core.renew()
        except (IsaacGo2ConnectionError, TransportError) as exc:
            self._drop_link()
            return {"request_sent": False, "renew_pending": False,
                    "reason": str(exc)}
        return {"request_sent": True, "renew_pending": True,
                "note": "renewed is confirmed by the server's renewed ACK"}

    @rpc
    def cancel(self) -> dict[str, Any]:
        """VLN task-cancel intent: latch locally, then send the stop."""
        if self._core is None:
            return {"stopped": False, "reason": "not started"}
        try:
            command_id = self._core.send_stop()
        except (IsaacGo2ConnectionError, TransportError) as exc:
            self._drop_link()
            return {"request_sent": False, "terminal": self._core.terminal,
                    "reason": str(exc)}
        return {"request_sent": True, "command_id": command_id,
                "terminal": self._core.terminal,  # local latch, not a server claim
                "last_ack": self._core.last_ack,
                "last_observed_rest": self._core.last_observed_rest}

    def send_velocity_once(self, vx: float, vy: float, yaw_rate: float,
                           ttl_s: float) -> str | None:
        """Send one command with an explicit TTL (used by TTL/lease tests)."""
        if self._core is None:
            return None
        try:
            return self._core.send_velocity(
                float(vx), float(vy), float(yaw_rate), ttl_s=float(ttl_s))
        except IsaacGo2ConnectionError:
            return None
        except TransportError:
            self._drop_link()
            return None

    def abort_link(self) -> None:
        """Abruptly drop the transport without sending a stop (disconnect test)."""
        self._running.clear()
        if self._client is not None:
            self._client.close()
        if self._core is not None:
            self._core.link_lost()
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    @rpc
    def stop(self) -> None:
        if self._core is not None and self._core.connected:
            try:
                self._core.send_stop()
            except (IsaacGo2ConnectionError, TransportError):
                pass
        self._running.clear()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        if self._client is not None:
            self._client.close()
        if self._core is not None:
            self._core.link_lost()
        super().stop()

    @rpc
    def status(self) -> dict[str, Any]:
        if self._core is None:
            return {"connected": False}
        status = self._core.status()
        gate = self._observation_gate
        status["observation_gate"] = None if gate is None else gate.stats()
        status["observation_rejections"] = self._observation_rejections
        status["last_observation_rejection"] = self._last_observation_rejection
        return status
