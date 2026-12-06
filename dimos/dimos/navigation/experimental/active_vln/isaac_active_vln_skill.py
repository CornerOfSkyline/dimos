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

"""DimOS `active_vln` Skill for the Isaac Go2 backend.

The topology is a normal DimOS blueprint:

    IsaacGo2Connection (top-level module)
      model_observation/odom -> IsaacActiveVlnSkill
      cmd_vel               <- IsaacActiveVlnSkill
      color_image           -> cockpit

The skill calls the connection's arm/renew/cancel/status RPCs through a
typed module Spec.  It does not instantiate a nested Module, so the
connection's lifecycle stays in the normal blueprint.  The current cockpit
environment still fails in `ModuleCoordinator._connect_streams` with an
`IsaacGo2Connection/set_transport` timeout; see
`docs/engineering/M3_03_CONTINUE.md`.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import threading
import time
from typing import Any, Protocol

from reactivex.disposable import Disposable

from dimos.agents.annotation import skill
from dimos.agents.capabilities import CAP_MOVEMENT
from dimos.core.core import rpc
from dimos.core.module import Module, ModuleConfig
from dimos.core.stream import In, Out
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.navigation.experimental.active_vln.isaac_activevln_loop import (
    CommandVelocitySurface,
    IsaacActiveVlnLoop,
    ObservationQueue,
    PolicyActionExecutor,
)
from dimos.navigation.experimental.active_vln.isaac_arc_turn import (
    HybridIsaacActionExecutor,
    IsaacArcTurnConfig,
    IsaacArcTurnExecutor,
)
from dimos.navigation.experimental.active_vln.isaac_micro_motion import (
    IsaacMotionConfig,
    IsaacSingleAxisExecutor,
)
from dimos.navigation.experimental.active_vln.policy_adapter import (
    ActiveVlnPolicyAdapter,
    PolicyModelIdentity,
)
from dimos.navigation.experimental.vln_task import VlnTaskRuntime
from dimos.simulation.isaac_go2.observation import (
    ModelObservation,
    ObservationBinder,
)
from dimos.spec.utils import Spec


class IsaacGo2ConnectionSpec(Spec, Protocol):
    def arm(self, run_id: str) -> dict[str, Any]: ...
    def cancel(self) -> dict[str, Any]: ...
    def renew(self) -> dict[str, Any]: ...
    def status(self) -> dict[str, Any]: ...


class IsaacActiveVlnConfig(ModuleConfig):
    run_id: str = "m3-skill"
    base_url: str = "http://localhost:8003/v1"
    model: str = "activevln"
    identity_path: str = ""
    max_turns: int = 12
    task_timeout_s: float = 180.0
    observation_timeout_s: float = 20.0
    allow_combined_axis: bool = False
    arc_forward_v: float = 0.20
    stop_rest_timeout_s: float = 10.0


def _wait(predicate: Callable[[], bool], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class IsaacActiveVlnSkill(Module):
    config: IsaacActiveVlnConfig

    model_observation: In[ModelObservation]
    odom: In[PoseStamped]
    cmd_vel: Out[Twist]

    _connection: IsaacGo2ConnectionSpec

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._latest_odom: list[Any] = [None]
        self._binder = ObservationBinder(clock_domain="live")
        self._queue = ObservationQueue(self._binder)
        self._runtime = VlnTaskRuntime("active_vln")
        self._lease_stop = threading.Event()

    @rpc
    def start(self) -> None:
        super().start()
        self.register_disposable(Disposable(
            self.model_observation.subscribe(self._on_model_observation)))
        self.register_disposable(Disposable(
            self.odom.subscribe(self._on_odom)))

    def _on_odom(self, message: PoseStamped) -> None:
        self._latest_odom[0] = message

    def _on_model_observation(self, payload: ModelObservation) -> None:
        self._queue.submit(payload)

    @rpc
    def stop(self) -> None:
        self._runtime.request_cancel()
        self._lease_stop.set()
        try:
            conn = getattr(self, "_connection", None)
            if conn is not None:
                conn.cancel()
        except Exception:
            pass
        try:
            self.cmd_vel.publish(Twist.zero())
        except Exception:
            pass
        super().stop()

    @skill(uses=[CAP_MOVEMENT])
    def stop_active_vln(self) -> str:
        """Stop the ActiveVLN run and report stop request vs measured rest.

        Returning from this skill is not itself a physical-stop claim.  The
        payload distinguishes the explicit stop request/ACK, any watchdog
        stop, and the backend's measured-rest observation.
        """
        self._runtime.request_cancel()
        self._lease_stop.set()
        cancel_result: dict[str, Any] = {}
        try:
            conn = getattr(self, "_connection", None)
            if conn is not None:
                cancel_result = conn.cancel()
        except Exception as exc:
            cancel_result = {"request_sent": False,
                             "reason": f"{type(exc).__name__}: {exc}"}
        try:
            self.cmd_vel.publish(Twist.zero())
        except Exception:
            pass
        rest_confirmed = _wait(
            lambda: self._connection.status().get(
                "last_observed_rest") is True,
            self.config.stop_rest_timeout_s) if getattr(
                self, "_connection", None) is not None else False
        status = (self._connection.status()
                  if getattr(self, "_connection", None) is not None else {})
        return json.dumps(self._stop_evidence(
            cancel_result, status, rest_confirmed), sort_keys=True)

    def _stop_evidence(self, cancel_result: dict[str, Any],
                       status: dict[str, Any],
                       rest_confirmed: bool) -> dict[str, Any]:
        command_id = cancel_result.get("command_id")
        acks = [
            ack for ack in (status.get("ack_history") or [])
            if command_id is not None
            and ack.get("command_id") == command_id]
        watchdog = status.get("last_watchdog") or {}
        return {
            "stop_requested": bool(cancel_result.get("request_sent")),
            "stop_command_id": command_id,
            "stop_acks": acks,
            "explicit_stop_ack": any(
                ack.get("status") == "accepted"
                and ack.get("reason") == "stop" for ack in acks),
            "already_stopped_ack": any(
                ack.get("status") == "already_stopped" for ack in acks),
            "watchdog_stop": watchdog.get("reason") in (
                "lease_expired", "backend_failure", "stale_telemetry"),
            "last_watchdog": watchdog or None,
            "measured_rest": bool(
                status.get("last_observed_rest") is True),
            "rest_confirmed": bool(rest_confirmed),
            "note": ("rest_confirmed is the backend's measured-rest "
                     "observation; it is not a physical-hardware claim"),
        }

    @skill
    def get_vln_task_status(self, run_id: str | None = None) -> str:
        """Return the task snapshot (state, stage, termination reason)."""
        snapshot = self._runtime.snapshot(run_id)
        if snapshot is None:
            return json.dumps({"error": f"no active_vln task run {run_id!r}"})
        return json.dumps(snapshot.as_dict())

    @skill(uses=[CAP_MOVEMENT], lifecycle="background")
    def active_vln(self, instruction: str) -> str:
        """Follow a natural-language route on the Isaac Go2.

        Args:
            instruction: the route in natural language.
        """
        if getattr(self, "_connection", None) is None:
            return "Isaac connection is not started."
        if not self.config.identity_path:
            return "ActiveVLN identity path is not configured."
        # Admission is before arm: a second invocation cannot arm or move the
        # robot while the first run still owns the connection.
        status_before = self._connection.status()
        if status_before.get("ready_for_motion") is not True:
            return "Isaac connection is not ready for motion."
        if self.config.allow_combined_axis:
            caps = status_before.get("capabilities") or {}
            if not caps.get("combined_axis"):
                return ("Combined-axis was requested but the connection/server "
                        "did not negotiate it; refusing to arm.")
        try:
            identity_doc = json.loads(
                open(self.config.identity_path, encoding="utf-8").read())
            identity = PolicyModelIdentity(
                repo=identity_doc["repo"],
                revision=identity_doc["revision"],
                served_model=self.config.model,
                endpoint=self.config.base_url,
                checkpoint_manifest_sha256=identity_doc[
                    "weights_manifest_sha256"])
        except Exception as exc:
            return f"ActiveVLN identity load failed: {exc}"
        handle = self._runtime.begin(
            instruction, self.config.max_turns,
            run_id=self.config.run_id or None)
        if handle is None:
            return "ActiveVLN is busy: another run is already active."
        self._runtime.mark_running(handle)
        run_id = handle.run_id
        finished = False
        self._lease_stop.clear()

        def lease_loop() -> None:
            while not self._lease_stop.is_set():
                try:
                    if self._connection.status().get("armed"):
                        self._connection.renew()
                except Exception:
                    pass
                self._lease_stop.wait(0.5)

        lease = threading.Thread(target=lease_loop, daemon=True)
        try:
            armed = self._connection.arm(run_id)
            if not armed.get("request_sent") or not _wait(
                    lambda: self._connection.status().get("armed") is True,
                    10.0):
                handle.finish("FAILED", "EXECUTION_ERROR",
                              "Isaac server did not confirm arm")
                finished = True
                return "Isaac server did not confirm arm."
            self._queue.clear()
            policy = ActiveVlnPolicyAdapter(
                base_url=self.config.base_url, model=self.config.model,
                identity=identity, require_verified_identity=True,
                max_pixels=80000, temperature=0.2, top_p=0.8,
                max_completion_tokens=512, request_timeout_s=120.0)
            motion_cfg = IsaacMotionConfig()
            surface = CommandVelocitySurface(
                publish=self.cmd_vel.publish,
                get_odom=lambda: self._latest_odom[0], config=motion_cfg,
                get_sim_time=lambda: self._connection.status().get(
                    "last_sim_time_s"),
                get_status=self._connection.status)
            single = IsaacSingleAxisExecutor(surface, motion_cfg)
            if self.config.allow_combined_axis:
                hybrid = HybridIsaacActionExecutor(
                    single, IsaacArcTurnExecutor(
                        surface, IsaacArcTurnConfig(
                            forward_v=self.config.arc_forward_v)))
                executor = PolicyActionExecutor(hybrid, surface)
            else:
                executor = PolicyActionExecutor(single, surface)
            loop = IsaacActiveVlnLoop(
                policy, self._queue, executor,
                max_turns=self.config.max_turns,
                observation_timeout_s=self.config.observation_timeout_s,
                task_timeout_s=self.config.task_timeout_s,
                runtime=self._runtime,
                identity_provider=lambda: {
                    "server_id": self._connection.status().get("server_id"),
                    "session_epoch": self._connection.status().get(
                        "session_epoch"),
                    "run_id": self._connection.status().get("run_id"),
                    "generation": self._connection.status().get(
                        "run_generation"),
                },
                require_live_run=True, run_id=run_id,
                lease_keepalive=lambda: self._connection.renew()
                if self._connection.status().get("armed") else None)
            lease.start()
            result = loop.run(instruction, admitted_handle=handle)
            finished = True
            if result.status == "COMPLETED":
                return "active_vln completed."
            return f"active_vln ended: {result.status} ({result.reason})"
        except Exception as exc:
            if not finished:
                handle.finish("FAILED", "EXECUTION_ERROR",
                              f"{type(exc).__name__}: {exc}")
            return f"active_vln failed: {type(exc).__name__}: {exc}"
        finally:
            self._lease_stop.set()
            try:
                self._connection.cancel()
            except Exception:
                pass
            try:
                self.cmd_vel.publish(Twist.zero())
            except Exception:
                pass
            _wait(lambda: self._connection.status().get(
                "last_observed_rest") is True,
                self.config.stop_rest_timeout_s)
            self._runtime.request_cancel()


isaac_active_vln_skill = IsaacActiveVlnSkill.blueprint()
