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

"""Native ``navigate_with_vln`` skill.

This is a thin, backwards-compatible extension of the existing
``ActiveVlnSkill`` (M3-02C / M1 lifecycle / M2 execution feedback):

* the Agent-facing names are ``navigate_with_vln``, ``get_vln_status`` and
  ``stop_vln``;
* the whole multi-turn policy loop runs inside one background
  ``CAP_MOVEMENT`` skill call, so the Agent never advances a turn;
* two motion backends share the same loop:
  - ``planner_pd``  the existing native ``tele_cmd_vel`` + PD path;
  - ``reference``   a ``ReferenceWorld`` RPC that applies map-checked
    FLASH_REFERENCE primitives and returns a fresh capture after every
    action.

The base class owns the policy request/history/parser and the
``VlnTaskRuntime`` state machine; this module does not introduce a new
Agent, MCP server, scheduler or Supervisor.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import threading
import time
from typing import Any

from dimos.agents.annotation import skill
from dimos.agents.capabilities import CAP_MOVEMENT
from dimos.core.module import ModuleConfig
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.navigation.experimental.active_vln.skill import (
    _FORWARD,
    _LEFT,
    _RIGHT,
    ActiveVlnConfig,
    ActiveVlnSkill,
)
from dimos.navigation.experimental.native_vln.reference_world import (
    ReferenceWorldSpec,
)
from dimos.navigation.experimental.vln_task import (
    EXECUTION_ERROR,
    FAILED,
    VlnRunHandle,
)
from dimos.navigation.go2.replanning_a_star.spec import NavigationInterfaceSpec
from dimos.utils.logging_config import setup_logger

logger = setup_logger()


class NativeVlnConfig(ActiveVlnConfig):
    motion_backend: str = "planner_pd"
    """``planner_pd`` keeps the existing native PD/tele_cmd_vel path and is
    the default; ``reference`` uses the optional map-checked FLASH_REFERENCE
    world."""
    observation_timeout_s: float = 2.0
    """Maximum wait for the action's exact new capture to reach the shared
    color_image stream. The next inference is never allowed to use the
    pre-action frame."""
    observation_settle_s: float = 0.0
    """Deprecated compatibility field; freshness is now capture-id based."""
    trace_dir: str = ""
    """Optional JSONL directory for policy request/response evidence."""
    stop_on_block: bool = True
    """Reference backend: end the task on the first BLOCKED primitive so the
    Agent can choose a map-checked recovery option without VLN still holding
    CAP_MOVEMENT. Planner_pd leaves this off (no reference map)."""
    stop_timeout_s: float = 10.0
    """Wait this long for the background loop to exit before reporting a
    stop as confirmed. A timeout reports NOT_CONFIRMED; it never claims the
    motion authority was released."""


class ReferenceObservationUnavailable(RuntimeError):
    """The action completed but its new capture never reached the stream."""


class ReferenceBlocked(RuntimeError):
    """A reference primitive was rejected by the collision map."""

    def __init__(self, reason: str, result: dict[str, Any]) -> None:
        super().__init__(reason)
        self.reason = reason
        self.result = result


class NativeVlnSkill(ActiveVlnSkill):
    """One background VLN task at a time, with native lifecycle tools."""

    config: NativeVlnConfig
    # Optional: only the reference backend needs this module. The canonical
    # go2 composition uses planner_pd and has no ReferenceWorld.
    reference_world: ReferenceWorldSpec | None = None
    # The native PD backend uses the planner; the reference backend has no
    # planner, so the inherited ref must be optional here.
    _navigation: NavigationInterfaceSpec | None = None

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._active_tool_name: str | None = None
        self._trace_lock = threading.Lock()

    # -- Agent-facing names -------------------------------------------------

    @skill(uses=[CAP_MOVEMENT], lifecycle="background")
    def navigate_with_vln(self, instruction: str) -> str:
        """Navigate by following a natural-language route with ActiveVLN.

        The skill runs the complete multi-turn policy loop by itself: it
        observes the live camera, asks the policy for small moves, executes
        them safely, and re-observes after every action. Do not call an
        advance/step tool after this; wait for the background tool to finish
        or call get_vln_status. On completion the same process and world
        stay alive; another navigation task can then be started from the
        robot's actual pose.

        Args:
            instruction: the route in natural language.
        """
        return self._navigate_impl(instruction, "navigate_with_vln")

    @skill(uses=[CAP_MOVEMENT], lifecycle="background")
    def active_vln(self, instruction: str) -> str:
        """Legacy name for navigate_with_vln; prefer navigate_with_vln."""
        return self._navigate_impl(instruction, "active_vln")

    @skill
    def get_vln_status(self, run_id: str | None = None) -> str:
        """Return the current or most recent VLN task snapshot as JSON.

        Reads lifecycle state, stage, turn, termination reason and the latest
        structured execution feedback. It never uses CAP_MOVEMENT and never
        commands motion.
        """
        snapshot = self._runtime.snapshot(run_id)
        if snapshot is None:
            return json.dumps({"error": "no VLN task run"})
        return json.dumps(snapshot.as_dict())

    @skill(uses=[CAP_MOVEMENT])
    def stop_vln(self) -> str:
        """Cancel the current VLN task and release its motion authority."""
        return self._stop_impl()

    @skill(uses=[CAP_MOVEMENT])
    def stop_active_vln(self) -> str:
        """Legacy name for stop_vln; prefer stop_vln."""
        return self._stop_impl()

    def _recovery_authorization_error(
        self, run_id: str | None
    ) -> dict[str, Any] | None:
        if not run_id:
            return {"error": "run_id_required"}
        snapshot = self._runtime.snapshot(run_id)
        if snapshot is None:
            return {"error": "unknown_vln_run", "run_id": run_id}
        current_state = self._runtime.current_state()
        if current_state in ("RUNNING", "STOPPING"):
            return {
                "error": "vln_task_active",
                "state": current_state,
                "run_id": run_id,
                "note": ("wait for the VLN task to terminate, or call "
                         "stop_vln, before recovery."),
            }
        if self._running.is_set():
            # The BLOCKED tool update can reach the Agent just before the
            # background finally block closes its tool stream and clears this
            # event. Give that bounded teardown a short grace period so the
            # Agent does not need a speculative retry.
            deadline = time.monotonic() + 2.0
            while (
                self._running.is_set()
                and self._runtime.current_state() not in ("RUNNING", "STOPPING")
                and time.monotonic() < deadline
            ):
                time.sleep(0.01)
            if self._running.is_set():
                return {
                    "error": "recovery_not_ready",
                    "state": snapshot.state,
                    "run_id": run_id,
                    "note": "the background task has not fully released CAP_MOVEMENT.",
                }
        latest = self._runtime.snapshot()
        if latest is not None and latest.run_id != run_id:
            return {
                "error": "stale_vln_run",
                "run_id": run_id,
                "latest_run_id": latest.run_id,
            }
        if snapshot.state != FAILED or snapshot.termination_reason != "BLOCKED":
            return {
                "error": "recovery_not_authorized",
                "run_id": run_id,
                "state": snapshot.state,
                "termination_reason": snapshot.termination_reason,
                "required_termination_reason": "BLOCKED",
            }
        return None

    @skill
    def get_vln_recovery_options(self, run_id: str | None = None) -> str:
        """List map-checked options only for the latest, fully stopped BLOCKED run."""
        if self.config.motion_backend != "reference":
            return json.dumps({
                "supported": False,
                "reason": "recovery_requires_reference_collision_map",
                "options": [],
            }, sort_keys=True)
        world = getattr(self, "reference_world", None)
        if world is None:
            return json.dumps({"supported": False,
                               "reason": "reference_world_unavailable",
                               "options": []}, sort_keys=True)
        error = self._recovery_authorization_error(run_id)
        if error is not None:
            return json.dumps(error, sort_keys=True)
        return json.dumps(world.get_recovery_options(str(run_id)),
                          sort_keys=True)

    @skill(uses=[CAP_MOVEMENT])
    def execute_vln_recovery_option(
        self, option_id: str, plan_id: str, run_id: str
    ) -> str:
        """Execute one option from a short-lived plan for a BLOCKED VLN run.

        The plan is bound to its run, map revision and start pose, and may be
        consumed once. Each primitive is swept again before it is applied.
        """
        if not option_id or not plan_id or not run_id:
            return json.dumps({
                "error": "option_id_plan_id_and_run_id_required"
            }, sort_keys=True)
        if self.config.motion_backend != "reference":
            return json.dumps({
                "supported": False,
                "reason": "recovery_requires_reference_collision_map",
            }, sort_keys=True)
        world = getattr(self, "reference_world", None)
        if world is None:
            return json.dumps({"supported": False,
                               "reason": "reference_world_unavailable"},
                              sort_keys=True)
        error = self._recovery_authorization_error(run_id)
        if error is not None:
            return json.dumps(error, sort_keys=True)
        result = world.execute_recovery_option(plan_id, option_id, run_id)
        if result.get("status") in ("COMPLETED", "PARTIAL"):
            try:
                self._require_fresh_observation(result)
            except ReferenceObservationUnavailable as missing:
                return json.dumps({
                    "error": "observation_not_fresh",
                    "detail": str(missing),
                    "plan_id": plan_id,
                    "option_id": option_id,
                    "run_id": run_id,
                    "result": result,
                    "physical_success": False,
                }, sort_keys=True)
        return json.dumps(result, sort_keys=True)

    # -- skill body ---------------------------------------------------------

    def _navigate_impl(self, instruction: str, tool_name: str) -> str:
        if not self._latest_image or not self._latest_odom:
            return ("No camera or odometry data yet; cannot start "
                    "navigate_with_vln.")
        if (self.config.motion_backend == "reference"
                and getattr(self, "reference_world", None) is None):
            return ("Reference motion backend is selected but no "
                    "ReferenceWorld is wired.")

        handle = self._runtime.begin(instruction, self.config.max_turns)
        if handle is None:
            return (
                f"A VLN run is already in progress (run_id="
                f"{self._runtime.current_run_id()}, "
                f"state={self._runtime.current_state()}); call stop_vln or "
                "wait for it to finish.")

        self._active_tool_name = tool_name
        self.start_tool(tool_name)
        self._running.set()
        self._runtime.mark_running(handle)
        # The MCP tool call must return now so the Agent can keep accepting
        # user input (notably stop_vln) while the policy loop runs. The
        # background tool-stream keeps CAP_MOVEMENT until it finishes.
        thread = threading.Thread(
            target=self._run_background,
            args=(instruction, handle, tool_name),
            name=f"{tool_name}-{handle.run_id}", daemon=True)
        thread.start()
        return (f"Started {tool_name} (run_id={handle.run_id}); "
                "use get_vln_status or wait for the tool update.")

    def _run_background(self, instruction: str, handle: VlnRunHandle,
                        tool_name: str) -> None:
        try:
            result = self._run(instruction, handle)
            self.tool_update(tool_name, result)
        except ReferenceObservationUnavailable as missing:
            handle.finish(FAILED, "SENSOR_UNAVAILABLE", str(missing))
            self.tool_update(
                tool_name,
                f"SENSOR_UNAVAILABLE (run_id={handle.run_id}): {missing}. "
                "The next inference must not use the pre-action frame.")
        except ReferenceBlocked as blocked:
            handle.finish(FAILED, "BLOCKED", blocked.reason)
            self.tool_update(
                tool_name,
                f"BLOCKED (run_id={handle.run_id}): {blocked.reason}. "
                "Call get_vln_recovery_options with this run_id, then execute "
                "one returned plan_id/option_id; do not repeat the blocked action.")
        except Exception as exc:
            logger.exception("navigate_with_vln crashed")
            handle.finish(FAILED, EXECUTION_ERROR, repr(exc))
            self.tool_update(tool_name, f"navigate_with_vln failed: {exc}")
        finally:
            self._stop_motion_backend()
            self.stop_tool(tool_name)
            if self._active_tool_name == tool_name:
                self._active_tool_name = None
            self._running.clear()

    def _stop_impl(self) -> str:
        state = self._runtime.current_state()
        if not self._running.is_set() and state not in ("RUNNING", "STOPPING"):
            return json.dumps({
                "status": "NO_ACTIVE_TASK",
                "motion_authority_released": True,
                "state": state,
            }, sort_keys=True)
        self._runtime.request_cancel()
        # Stop the backend immediately (safety), but only claim the task
        # released CAP_MOVEMENT once the loop has actually exited.
        backend_requested, backend_ack = self._stop_motion_backend()
        deadline = time.monotonic() + float(self.config.stop_timeout_s)
        while self._running.is_set() and time.monotonic() < deadline:
            time.sleep(0.05)
        released = not self._running.is_set()
        return json.dumps({
            "status": ("STOPPED" if released and backend_requested
                       else "STOP_REQUESTED_NOT_CONFIRMED"),
            "cancel_requested": True,
            "backend_stop_requested": backend_requested,
            "backend_stop_ack": backend_ack,
            "background_loop_exited": released,
            "motion_authority_released": released,
            "physical_rest": ("NOT_APPLICABLE"
                              if self.config.motion_backend == "reference"
                              else "NOT_MEASURED"),
            "state": self._runtime.current_state(),
            "background_thread_alive": self._running.is_set(),
            "note": ("reference stop ack, not measured physical rest"
                     if released else
                     "cancel requested; the loop has not exited yet"),
        }, sort_keys=True)

    def _stop_motion_backend(self) -> tuple[bool, bool]:
        """Request backend stop; return (requested_ok, ack_seen).

        The reference ack only records a stop request. It is not physical
        rest and not proof that every in-flight action was revoked; the
        background loop exit is checked separately before reporting release.
        """
        requested = True
        ack = False
        try:
            self.tele_cmd_vel.publish(Twist.zero())
        except Exception:
            logger.exception("failed to publish zero velocity")
            requested = False
        if self.config.motion_backend == "reference":
            world = getattr(self, "reference_world", None)
            if world is not None:
                try:
                    result = world.stop_reference()
                    ack = bool(isinstance(result, dict)
                               and result.get("stop_requested"))
                except Exception:
                    logger.exception("ReferenceWorld stop failed")
                    requested = False
            return requested, ack
        navigation = getattr(self, "_navigation", None)
        if navigation is not None:
            try:
                navigation.cancel_goal()
                ack = True
            except Exception:
                logger.exception("navigation cancel failed")
                requested = False
        return requested, ack

    # -- inherited loop hooks -----------------------------------------------

    def tool_update(self, name: str, message: str) -> None:
        """Remap the base loop's hard-coded tool name to the current call."""
        if name == "active_vln" and self._active_tool_name:
            name = self._active_tool_name
        super().tool_update(name, message)

    def _chat(self, client: Any, messages: list[dict[str, Any]]) -> str:
        answer = super()._chat(client, messages)
        if self.config.trace_dir:
            self._trace_request(messages, answer)
        return answer

    def _trace_request(self, messages: list[dict[str, Any]],
                       answer: str) -> None:
        record = {
            "ts": time.time(),
            "run_id": self._runtime.current_run_id(),
            "messages": [self._trace_message(message) for message in messages],
            "response": answer,
        }
        path = Path(self.config.trace_dir) / "native_vln_requests.jsonl"
        try:
            with self._trace_lock:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a") as handle:
                    handle.write(json.dumps(record) + "\n")
        except Exception:
            logger.exception("failed to write VLN trace", path=str(path))

    @staticmethod
    def _trace_message(message: dict[str, Any]) -> dict[str, Any]:
        content = message.get("content")
        parts = content if isinstance(content, list) else []
        compact = []
        for part in parts:
            if not isinstance(part, dict):
                compact.append({"type": "text", "text": str(part)})
                continue
            if part.get("type") == "image_url":
                url = (part.get("image_url") or {}).get("url", "")
                compact.append({"type": "image_url",
                                "sha256": hashlib.sha256(
                                    url.encode()).hexdigest(),
                                "encoded_len": len(url)})
            else:
                compact.append(part)
        return {"role": message.get("role"), "content": compact or content}

    def _run_action(
        self,
        action_id: int,
        magnitude: float,
        handle: VlnRunHandle | None = None,
        turn_id: int | None = None,
        action_index: int | None = None,
    ) -> bool:
        if self.config.motion_backend != "reference":
            return super()._run_action(
                action_id, magnitude, handle=handle, turn_id=turn_id,
                action_index=action_index)
        return self._run_reference_action(
            action_id, magnitude, handle=handle, turn_id=turn_id,
            action_index=action_index)

    def _run_reference_action(
        self,
        action_id: int,
        magnitude: float,
        *,
        handle: VlnRunHandle | None = None,
        turn_id: int | None = None,
        action_index: int | None = None,
    ) -> bool:
        world = getattr(self, "reference_world", None)
        if world is None:
            return False
        if action_id == _FORWARD:
            unit = "cm"
        elif action_id in (_LEFT, _RIGHT):
            unit = "deg"
        else:
            unit = "none"
        try:
            result = world.execute_action(
                action_id, float(magnitude), unit,
                run_id=handle.run_id if handle is not None else "",
                turn_id=int(turn_id or 0),
                action_index=int(action_index or 0))
        except Exception:
            logger.exception("reference action failed")
            return False
        if handle is not None:
            self._runtime.set_feedback(handle.run_id, result)
        status = str(result.get("status", ""))
        if status not in ("COMPLETED", "STOPPED"):
            logger.info("reference action %s: %s (%s)", action_id, status,
                        result.get("collision_reason"))
        self._accept_reference_pose(result)
        if status in ("COMPLETED", "STOPPED", "BLOCKED", "PARTIAL"):
            self._require_fresh_observation(result)
        if status == "BLOCKED" and self.config.stop_on_block:
            raise ReferenceBlocked(
                str(result.get("collision_reason") or "blocked"), result)
        return status == "COMPLETED"

    def _require_fresh_observation(self, result: dict[str, Any]) -> None:
        """Wait until the exact capture returned by the action is on the stream."""
        capture = result.get("capture") or {}
        target_ts = capture.get("captured_at")
        if target_ts is None:
            # CPU fixtures/fakes without a capture clock cannot prove
            # freshness; the real ReferenceWorld always supplies one.
            return
        target = float(target_ts)
        deadline = time.monotonic() + float(self.config.observation_timeout_s)
        while time.monotonic() < deadline:
            image = self._latest_image
            if image is not None and float(image.ts) + 1e-6 >= target:
                return
            time.sleep(0.01)
        raise ReferenceObservationUnavailable(
            f"capture {capture.get('capture_id')!r} did not reach color_image "
            f"within {self.config.observation_timeout_s}s")

    def _accept_reference_pose(self, result: dict[str, Any]) -> None:
        pose = result.get("final_pose") or {}
        if not pose:
            return
        try:
            yaw = float(pose.get("yaw_deg", 0.0)) * 3.141592653589793 / 180.0
            self._latest_odom = PoseStamped(
                position=Vector3(float(pose["x"]), float(pose["y"]), 0.0),
                orientation=Quaternion.from_euler(Vector3(0.0, 0.0, yaw)),
                frame_id="odom")
        except Exception:
            logger.exception("invalid reference final pose")


native_vln_skill = NativeVlnSkill.blueprint()
