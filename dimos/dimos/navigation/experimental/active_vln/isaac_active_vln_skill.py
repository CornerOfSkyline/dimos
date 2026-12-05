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

This is the opt-in DimOS entry point for the same live loop used by the
diagnostic CLI:

    IsaacGo2Connection streams -> ObservationQueue/Binder
      -> ActiveVlnPolicyAdapter -> hybrid single-axis/arc actions
      -> existing tele_cmd_vel/cmd_vel -> Isaac server.

It exposes the ordinary `@skill` methods `active_vln`, `stop_active_vln` and
`get_vln_task_status`, and republishes camera/odom/model-observation streams
so a cockpit or Agent stack can display the run.  It does not create a new
Agent framework or model service.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from dimos.agents.annotation import skill
from dimos.agents.capabilities import CAP_MOVEMENT
from dimos.core.core import rpc
from dimos.core.module import Module, ModuleConfig
from dimos.core.stream import Out
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.sensor_msgs.Image import Image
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
from dimos.navigation.experimental.active_vln.run_p2_motion_check import (
    _MemoryTransport,
    _RunAuthority,
)
from dimos.navigation.experimental.vln_task import (
    VlnTaskRuntime,
)
from dimos.simulation.isaac_go2.connection import IsaacGo2Connection
from dimos.simulation.isaac_go2.observation import (
    ModelObservation,
    ObservationBinder,
)


class IsaacActiveVlnConfig(ModuleConfig):
    endpoint: str = "unix:///tmp/dimos_m3_isaac.sock"
    run_id: str = "m3-skill"
    base_url: str = "http://localhost:8003/v1"
    model: str = "activevln"
    identity_path: str = ""
    max_turns: int = 12
    task_timeout_s: float = 180.0
    observation_timeout_s: float = 20.0
    allow_combined_axis: bool = True
    arc_forward_v: float = 0.20


def _wait(predicate: Any, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class IsaacActiveVlnSkill(Module):
    config: IsaacActiveVlnConfig

    color_image: Out[Image]
    odom: Out[PoseStamped]
    model_observation: Out[ModelObservation]

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._connection: IsaacGo2Connection | None = None
        self._transport = _MemoryTransport()
        self._latest_odom: list[Any] = [None]
        self._binder = ObservationBinder(clock_domain="live")
        self._queue = ObservationQueue(self._binder)
        self._runtime = VlnTaskRuntime("active_vln")
        self._lease_stop = threading.Event()

    @rpc
    def start(self) -> None:
        super().start()
        conn = IsaacGo2Connection(
            endpoint=self.config.endpoint, ttl_s=0.5, freshness_s=0.5,
            lease_ttl_s=5.0,
            allow_combined_axis=self.config.allow_combined_axis)
        conn.cmd_vel.transport = self._transport
        conn.authority = _RunAuthority(self.config.run_id)
        conn.color_image.subscribe(self.color_image.publish)
        conn.odom.subscribe(self._on_odom)
        conn.model_observation.subscribe(self._on_model_observation)
        conn.start()
        self._connection = conn
        if not _wait(lambda: conn.status().get("ready_for_motion") is True,
                     60.0):
            raise RuntimeError("Isaac server has no fresh observation")

    def _on_odom(self, message: PoseStamped) -> None:
        self._latest_odom[0] = message
        self.odom.publish(message)

    def _on_model_observation(self, payload: ModelObservation) -> None:
        self._queue.submit(payload)
        self.model_observation.publish(payload)

    def _connection_or_error(self) -> IsaacGo2Connection | str:
        if self._connection is None:
            return "Isaac connection is not started."
        return self._connection

    @rpc
    def stop(self) -> None:
        self._runtime.request_cancel()
        self._lease_stop.set()
        if self._connection is not None:
            try:
                self._connection.cancel()
            except Exception:
                pass
            self._transport.broadcast(None, Twist.zero())
            try:
                self._connection.stop()
            except Exception:
                pass
            self._connection = None
        super().stop()

    @skill(uses=[CAP_MOVEMENT])
    def stop_active_vln(self) -> str:
        """Stop the ActiveVLN run and leave the Isaac Go2 stopped."""
        self._runtime.request_cancel()
        self._lease_stop.set()
        if self._connection is not None:
            try:
                self._connection.cancel()
            except Exception:
                pass
            self._transport.broadcast(None, Twist.zero())
        return "Stopped active_vln."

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
        conn = self._connection_or_error()
        if isinstance(conn, str):
            return conn
        if not self.config.identity_path:
            return "ActiveVLN identity path is not configured."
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
        self._lease_stop.clear()

        def lease_loop() -> None:
            while not self._lease_stop.is_set():
                try:
                    if conn.status().get("armed"):
                        conn.renew()
                except Exception:
                    pass
                self._lease_stop.wait(0.5)

        lease = threading.Thread(target=lease_loop, daemon=True)
        try:
            armed = conn.arm(self.config.run_id)
            if not armed.get("request_sent") or not _wait(
                    lambda: conn.status().get("armed") is True, 10.0):
                return "Isaac server did not confirm arm."
            self._queue.clear()
            policy = ActiveVlnPolicyAdapter(
                base_url=self.config.base_url, model=self.config.model,
                identity=identity, require_verified_identity=True,
                max_pixels=80000, temperature=0.2, top_p=0.8,
                max_completion_tokens=512, request_timeout_s=120.0)
            motion_cfg = IsaacMotionConfig()
            surface = CommandVelocitySurface(
                publish=lambda twist: self._transport.broadcast(None, twist),
                get_odom=lambda: self._latest_odom[0], config=motion_cfg,
                get_sim_time=lambda: conn.status().get("last_sim_time_s"),
                get_status=conn.status)
            single = IsaacSingleAxisExecutor(surface, motion_cfg)
            arc = IsaacArcTurnExecutor(
                surface, IsaacArcTurnConfig(
                    forward_v=self.config.arc_forward_v))
            executor = PolicyActionExecutor(
                HybridIsaacActionExecutor(single, arc), surface)
            loop = IsaacActiveVlnLoop(
                policy, self._queue, executor,
                max_turns=self.config.max_turns,
                observation_timeout_s=self.config.observation_timeout_s,
                task_timeout_s=self.config.task_timeout_s,
                runtime=self._runtime,
                identity_provider=lambda: {
                    "server_id": conn.status().get("server_id"),
                    "session_epoch": conn.status().get("session_epoch"),
                    "run_id": conn.status().get("run_id"),
                    "generation": conn.status().get("run_generation"),
                },
                require_live_run=True, run_id=self.config.run_id,
                lease_keepalive=lambda: conn.renew()
                if conn.status().get("armed") else None)
            lease.start()
            result = loop.run(instruction)
            if result.status == "COMPLETED":
                return "active_vln completed."
            return f"active_vln ended: {result.status} ({result.reason})"
        except Exception as exc:
            return f"active_vln failed: {type(exc).__name__}: {exc}"
        finally:
            self._lease_stop.set()
            try:
                conn.cancel()
            except Exception:
                pass
            self._transport.broadcast(None, Twist.zero())
            _wait(lambda: conn.status().get("last_observed_rest") is True,
                  10.0)
            self._runtime.request_cancel()


isaac_active_vln_skill = IsaacActiveVlnSkill.blueprint()
