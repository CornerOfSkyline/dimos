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

from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import threading
import time
from typing import Any, NamedTuple

from dimos.agents.annotation import current_skill_context, skill
from dimos.agents.capabilities import CAP_MOVEMENT
from dimos.agents.mcp.spec import McpServerSpec
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.sensor_msgs.Image import Image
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


class ReferenceObservationUnavailable(RuntimeError):  # noqa: N818
    """The action completed but its new capture never reached the stream."""


class ReferenceBlocked(RuntimeError):  # noqa: N818
    """A reference primitive was rejected by the collision map."""

    def __init__(self, reason: str, result: dict[str, Any]) -> None:
        super().__init__(reason)
        self.reason = reason
        self.result = result


@dataclass
class _InvocationRecord:
    """Identity and teardown barrier for one exact skill invocation."""

    run_id: str
    tool_name: str
    acquire_token: str | None
    handle: VlnRunHandle | None = None
    teardown_done: threading.Event = field(default_factory=threading.Event)


class _BackendStopResult(NamedTuple):
    requested: bool
    handled: bool
    ack: bool
    error: str | None


class NativeVlnSkill(ActiveVlnSkill):
    """One background VLN task at a time, with native lifecycle tools."""

    config: NativeVlnConfig
    # Optional: only the reference backend needs this module. The canonical
    # go2 composition uses planner_pd and has no ReferenceWorld.
    reference_world: ReferenceWorldSpec | None = None
    # The native PD backend uses the planner; the reference backend has no
    # planner, so the inherited ref must be optional here.
    _navigation: NavigationInterfaceSpec | None = None  # type: ignore[assignment]
    # Optional: lets stop_vln verify the exact holder token against the MCP
    # CapabilityRegistry instead of treating the local thread flag as proof.
    _mcp_server: McpServerSpec | None = None

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._active_tool_name: str | None = None
        self._active_run_id: str | None = None
        self._active_acquire_token: str | None = None
        self._lifecycle_lock = threading.RLock()
        self._active_invocation: _InvocationRecord | None = None
        self._recovery_invocation: _InvocationRecord | None = None
        self._pending_stop_barriers: set[object] = set()
        self._run_acquire_tokens: dict[str, str | None] = {}
        self._observation_lock = threading.Lock()
        self._observation_seq = 0
        self._seen_capture_ids: list[str] = []
        self._seen_capture_id_set: set[str] = set()
        self._revoked_lock = threading.Lock()
        self._revoked_recovery_runs: set[str] = set()
        self._trace_lock = threading.Lock()

    def _on_color_image(self, image: Image) -> None:
        """Track every received frame with a monotonic observation sequence."""
        with self._observation_lock:
            self._latest_image = image
            self._observation_seq += 1

    def _commit_background_capability(self, acquire_token: str | None) -> bool:
        if not acquire_token:
            return False
        server = getattr(self, "_mcp_server", None)
        commit = getattr(server, "commit_background_capability", None)
        if not callable(commit):
            return False
        try:
            return bool(commit(CAP_MOVEMENT, acquire_token))
        except Exception:
            logger.exception("background capability commit failed")
            return False

    def _release_own_capability(self, acquire_token: str | None) -> None:
        if not acquire_token:
            return
        server = getattr(self, "_mcp_server", None)
        release = getattr(server, "release_capability_token", None)
        if not callable(release):
            return
        try:
            release(CAP_MOVEMENT, acquire_token)
        except Exception:
            logger.exception("own capability release failed")

    def _run_acquire_token_for(self, run_id: str) -> tuple[bool, str | None]:
        with self._lifecycle_lock:
            if run_id not in self._run_acquire_tokens:
                return False, None
            return True, self._run_acquire_tokens[run_id]

    def _capability_release_proven(
        self, run_id: str, timeout: float = 2.0
    ) -> tuple[bool, str]:
        known, token = self._run_acquire_token_for(run_id)
        if not known:
            # Direct fixture invocations without an MCP capability context
            # have no external token to prove.
            return True, "no_capability_token"
        if token is None:
            return True, "no_capability_token"
        server = getattr(self, "_mcp_server", None)
        if server is None:
            return False, "capability_server_unavailable"
        deadline = time.monotonic() + timeout
        while True:
            try:
                held = server.capability_held_by_token(CAP_MOVEMENT, token)
            except Exception:
                logger.exception(
                    "capability release query failed", token=token[:8]
                )
                return False, "capability_query_failed"
            if held is False:
                return True, "confirmed"
            if held is not True:
                return False, "capability_state_unknown"
            if time.monotonic() >= deadline:
                return False, "capability_still_held"
            time.sleep(0.01)

    def _fail_unstarted_handle(self, handle: VlnRunHandle, reason: str) -> None:
        try:
            snapshot = self._runtime.snapshot(handle.run_id)
            if snapshot is None:
                return
            if snapshot.state == "CREATED":
                self._runtime.mark_running(handle)
            latest = self._runtime.snapshot(handle.run_id)
            if latest is not None and latest.state not in (
                "COMPLETED", "FAILED", "CANCELLED"
            ):
                handle.finish(FAILED, EXECUTION_ERROR, reason)
        except Exception:
            logger.exception("failed to settle rejected VLN start", run_id=handle.run_id)

    # -- Agent-facing names -------------------------------------------------

    @skill(
        uses=[CAP_MOVEMENT],
        lifecycle="background",
        background_commit_required=True,
        allow_same_tool_takeover=False,
    )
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

    @skill(
        uses=[CAP_MOVEMENT],
        lifecycle="background",
        background_commit_required=True,
        allow_same_tool_takeover=False,
    )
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
        self,
        run_id: str | None,
        *,
        ignore_recovery: _InvocationRecord | None = None,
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
        with self._lifecycle_lock:
            active = self._active_invocation
            recovery_active = self._recovery_invocation
            stop_in_progress = bool(self._pending_stop_barriers)
        if recovery_active is not None and recovery_active is not ignore_recovery:
            return {
                "error": "recovery_in_progress",
                "run_id": run_id,
                "note": "another recovery invocation is still running.",
            }
        if stop_in_progress:
            return {
                "error": "recovery_not_ready",
                "run_id": run_id,
                "note": "a VLN stop is in progress; wait for it to finish.",
            }
        if active is not None or self._running.is_set():
            # The BLOCKED tool update can reach the Agent just before the
            # background finally block closes its tool stream and clears the
            # active invocation. Give that bounded teardown a short grace
            # period without ever declaring capability release from _running.
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                with self._lifecycle_lock:
                    still_active = (
                        self._active_invocation is not None
                        or self._running.is_set()
                    )
                if not still_active:
                    break
                time.sleep(0.01)
            with self._lifecycle_lock:
                still_active = (
                    self._active_invocation is not None
                    or self._running.is_set()
                )
            if still_active:
                return {
                    "error": "recovery_not_ready",
                    "state": snapshot.state,
                    "run_id": run_id,
                    "note": "the previous invocation has not finished teardown.",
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
        with self._revoked_lock:
            if run_id in self._revoked_recovery_runs:
                return {
                    "error": "recovery_revoked",
                    "run_id": run_id,
                }
        proven, release_status = self._capability_release_proven(run_id)
        if not proven:
            return {
                "error": "recovery_not_ready",
                "state": snapshot.state,
                "run_id": run_id,
                "capability_release_status": release_status,
                "note": (
                    "CAP_MOVEMENT release for this run could not be proven; "
                    "refusing recovery authorization."
                ),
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

    @skill(
        uses=[CAP_MOVEMENT],
        allow_same_tool_takeover=False,
        authority_commit_required=True,
    )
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
        context = current_skill_context() or {}
        acquire_raw = context.get("acquire_token")
        acquire_token = str(acquire_raw) if acquire_raw else None
        require_authority_commit = bool(
            context.get("require_authority_commit")
            or context.get("require_background_commit")
        )
        with self._lifecycle_lock:
            if self._pending_stop_barriers:
                return json.dumps({
                    "error": "stop_in_progress",
                    "run_id": run_id,
                }, sort_keys=True)
            if self._active_invocation is not None or self._recovery_invocation is not None:
                return json.dumps({
                    "error": "recovery_in_progress",
                    "run_id": run_id,
                }, sort_keys=True)
            record = _InvocationRecord(
                run_id=run_id,
                tool_name="execute_vln_recovery_option",
                acquire_token=acquire_token,
            )
            self._recovery_invocation = record
        committed = False
        try:
            error = self._recovery_authorization_error(
                run_id, ignore_recovery=record
            )
            if error is not None:
                return json.dumps(error, sort_keys=True)
            baseline = self._snapshot_observation()
            if require_authority_commit:
                # Positive exact-token commit before any recovery motion. A
                # failed/late commit can never move the world.
                if not acquire_token or not self._commit_background_capability(
                    acquire_token
                ):
                    self._release_own_capability(acquire_token)
                    return json.dumps({
                        "error": "capability_commit_failed",
                        "run_id": run_id,
                        "note": (
                            "recovery motion was not started because capability "
                            "ownership could not be confirmed."
                        ),
                    }, sort_keys=True)
                committed = True
            result = world.execute_recovery_option(plan_id, option_id, run_id)
            if result.get("status") in ("COMPLETED", "PARTIAL"):
                try:
                    self._validate_recovery_result(result, run_id, baseline)
                except ReferenceObservationUnavailable as missing:
                    return json.dumps({
                        "error": "observation_not_fresh",
                        "status": "OBSERVATION_UNAVAILABLE",
                        "detail": str(missing),
                        "plan_id": plan_id,
                        "option_id": option_id,
                        "run_id": run_id,
                        "result": result,
                        "physical_success": False,
                    }, sort_keys=True)
            return json.dumps(result, sort_keys=True)
        finally:
            try:
                # Release the exact worker-owned token only after the actual
                # recovery execution/validation has reached this terminal
                # boundary (including exceptions); never on caller RPC
                # timeout/cancellation.
                if committed:
                    self._release_own_capability(acquire_token)
            finally:
                with self._lifecycle_lock:
                    if self._recovery_invocation is record:
                        self._recovery_invocation = None
                record.teardown_done.set()

    # -- skill body ---------------------------------------------------------

    def _navigate_impl(self, instruction: str, tool_name: str) -> str:
        if not self._latest_image or not self._latest_odom:
            return ("No camera or odometry data yet; cannot start "
                    "navigate_with_vln.")
        if (self.config.motion_backend == "reference"
                and getattr(self, "reference_world", None) is None):
            return ("Reference motion backend is selected but no "
                    "ReferenceWorld is wired.")

        context = current_skill_context() or {}
        acquire_raw = context.get("acquire_token")
        acquire_token = str(acquire_raw) if acquire_raw else None
        require_commit = bool(
            context.get("require_background_commit")
            or context.get("require_authority_commit")
        )
        with self._lifecycle_lock:
            if self._pending_stop_barriers:
                return (
                    "A VLN stop is in progress; wait for it to finish before "
                    "starting a new task."
                )
            if (
                self._active_invocation is not None
                or self._recovery_invocation is not None
            ):
                current = self._active_invocation or self._recovery_invocation
                return (
                    f"A VLN run is already in progress (run_id="
                    f"{current.run_id if current is not None else None}, "
                    f"state={self._runtime.current_state()}); call stop_vln or "
                    "wait for it to finish."
                )
            handle = self._runtime.begin(instruction, self.config.max_turns)
            if handle is None:
                return (
                    f"A VLN run is already in progress (run_id="
                    f"{self._runtime.current_run_id()}, "
                    f"state={self._runtime.current_state()}); call stop_vln or "
                    "wait for it to finish.")

            record = _InvocationRecord(
                run_id=handle.run_id,
                tool_name=tool_name,
                acquire_token=acquire_token,
                handle=handle,
            )
            stream_opened = False
            committed = False
            try:
                # Open the tool-stream BEFORE marking the run active, then
                # confirm capability ownership for skills that require a
                # positive commit. A rejected start never installs or keeps
                # the provisional MCP hold.
                self.start_tool(tool_name)
                stream_opened = True
                if require_commit:
                    if not self._commit_background_capability(acquire_token):
                        self._release_own_capability(acquire_token)
                        self.stop_tool(tool_name)
                        stream_opened = False
                        self._fail_unstarted_handle(
                            handle, "background capability commit failed"
                        )
                        return (
                            f"Cannot start {tool_name}: capability ownership "
                            "could not be confirmed; no task was started."
                        )
                    committed = True
                self._active_invocation = record
                self._active_tool_name = tool_name
                self._active_run_id = handle.run_id
                self._active_acquire_token = acquire_token
                self._run_acquire_tokens[handle.run_id] = acquire_token
                if len(self._run_acquire_tokens) > 256:
                    oldest = next(iter(self._run_acquire_tokens))
                    self._run_acquire_tokens.pop(oldest, None)
                self._running.set()
                self._runtime.mark_running(handle)
                # The MCP tool call must return now so the Agent can keep
                # accepting user input (notably stop_vln) while the policy
                # loop runs. The background tool-stream keeps CAP_MOVEMENT
                # until it finishes.
                thread = threading.Thread(
                    target=self._run_background,
                    args=(instruction, handle, tool_name),
                    name=f"{tool_name}-{handle.run_id}", daemon=True)
                thread.start()
                return (f"Started {tool_name} (run_id={handle.run_id}); "
                        "use get_vln_status or wait for the tool update.")
            except Exception:
                if stream_opened:
                    try:
                        self.stop_tool(tool_name)
                    except Exception:
                        logger.exception("failed to close tool stream on start failure")
                if committed:
                    self._release_own_capability(acquire_token)
                if self._active_invocation is record:
                    self._active_invocation = None
                    if self._active_run_id == handle.run_id:
                        self._active_tool_name = None
                        self._active_run_id = None
                        self._active_acquire_token = None
                    self._running.clear()
                self._fail_unstarted_handle(handle, "navigate initialization failed")
                raise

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
            with self._lifecycle_lock:
                record = self._active_invocation
            if (
                record is not None
                and record.handle is handle
                and record.run_id == handle.run_id
            ):
                # Normal task-end backend cleanup must not revoke a legitimate
                # BLOCKED run's recovery authorization. Keep the invocation
                # record (and therefore admission) closed until cleanup and
                # the tool-stream close have both finished.
                try:
                    self._stop_motion_backend(
                        cleanup=True, run_id=handle.run_id
                    )
                except Exception:
                    logger.exception(
                        "normal backend cleanup failed", run_id=handle.run_id
                    )
                with self._lifecycle_lock:
                    if self._active_invocation is record:
                        try:
                            self.stop_tool(record.tool_name)
                        except Exception:
                            logger.exception(
                                "failed to close tool stream during teardown",
                                tool=record.tool_name,
                            )
                        self._active_invocation = None
                        if self._active_run_id == handle.run_id:
                            self._active_tool_name = None
                            self._active_run_id = None
                            self._active_acquire_token = None
                        self._running.clear()
                    record.teardown_done.set()

    def _physical_rest_label(self) -> str:
        return ("NOT_APPLICABLE"
                if self.config.motion_backend == "reference"
                else "NOT_MEASURED")

    def _revoke_recovery_for_explicit_stop(self, run_id: str | None) -> None:
        if not run_id:
            return
        with self._revoked_lock:
            self._revoked_recovery_runs.add(run_id)
        world = getattr(self, "reference_world", None)
        revoke = getattr(world, "revoke_recovery", None)
        if callable(revoke):
            try:
                revoke(run_id)
            except Exception:
                logger.exception(
                    "failed to revoke recovery authorization in world",
                    run_id=run_id,
                )

    def _confirm_motion_authority_released(
        self, holder_token: str | None, deadline: float
    ) -> tuple[str, bool]:
        """Confirm actual registry release of the exact holder token."""
        if not holder_token:
            return "unknown", False
        server = getattr(self, "_mcp_server", None)
        if server is None:
            return "unknown", False
        while True:
            try:
                held = server.capability_held_by_token(
                    CAP_MOVEMENT, holder_token
                )
            except Exception:
                logger.exception(
                    "capability release query failed", token=holder_token[:8]
                )
                return "unknown", False
            if held is False:
                return "confirmed", True
            if held is not True:
                return "unknown", False
            if time.monotonic() >= deadline:
                return "not_released", False
            time.sleep(0.01)

    @staticmethod
    def _reference_stop_ack_valid(result: dict[str, Any]) -> bool:
        if result.get("stop_requested") is not True:
            return False
        ack = result.get("stop_ack")
        if not isinstance(ack, dict):
            return False
        if ack.get("status") != "reference_stop_recorded":
            return False
        if "acknowledged" in ack and ack.get("acknowledged") is not True:
            return False
        return True

    def _stop_exact_invocation_backend(
        self, record: _InvocationRecord, kind: str
    ) -> _BackendStopResult:
        """Revoke an exact invocation and stop its backend under an admission
        barrier.

        The barrier is registered before any potentially blocking revoke RPC
        and held until the backend decision completes. New native
        navigation/recovery admission is refused meanwhile. Because worker
        teardown can retire the record during the revoke, the backend stop is
        issued only when the exact record is still active and while holding
        the lifecycle lock (a short serialization boundary, never waiting for
        worker teardown inside the lock). If the record retired first, no
        backend side effect is issued against whatever runs next.
        """
        with self._lifecycle_lock:
            current = (
                self._active_invocation
                if kind == "active" else self._recovery_invocation
            )
            still_active = current is record
            marker: object | None = None
            if still_active:
                marker = object()
                self._pending_stop_barriers.add(marker)
        try:
            self._revoke_recovery_for_explicit_stop(record.run_id)
            if kind == "active" and record.handle is not None:
                self._runtime.request_cancel(record.handle)
            if not still_active:
                return _BackendStopResult(
                    False, False, False, "target invocation already finished"
                )
            with self._lifecycle_lock:
                current_now = (
                    self._active_invocation
                    if kind == "active" else self._recovery_invocation
                )
                if current_now is record:
                    return self._stop_motion_backend(
                        cleanup=False, run_id=record.run_id
                    )
            return _BackendStopResult(
                False, False, False, "target invocation already finished"
            )
        finally:
            if marker is not None:
                with self._lifecycle_lock:
                    self._pending_stop_barriers.discard(marker)

    def _stop_impl(self) -> str:
        context = current_skill_context() or {}
        target_raw = context.get("target_acquire_token") if context else None
        target_token = str(target_raw) if target_raw else None
        with self._lifecycle_lock:
            active_rec = self._active_invocation
            recovery_rec = self._recovery_invocation
            latest = self._runtime.snapshot()
        current_state = self._runtime.current_state()
        active_running = self._running.is_set()

        if target_token:
            if active_rec is not None and active_rec.acquire_token == target_token:
                kind, record = "active", active_rec
            elif recovery_rec is not None and recovery_rec.acquire_token == target_token:
                kind, record = "recovery", recovery_rec
            else:
                return json.dumps({
                    "status": "STOP_TARGET_MISMATCH",
                    "cancel_requested": False,
                    "backend_stop_requested": False,
                    "backend_stop_handled": False,
                    "backend_stop_ack": False,
                    "backend_stop_error": None,
                    "background_loop_exited": not (
                        active_running or recovery_rec is not None
                    ),
                    "motion_authority_released": False,
                    "motion_authority_release_status": "not_confirmed",
                    "physical_rest": self._physical_rest_label(),
                    "state": current_state,
                    "background_thread_alive": active_running,
                    "target_kind": None,
                    "run_id": None,
                    "note": ("target acquire token does not match any active "
                             "VLN or recovery invocation; no stop performed"),
                }, sort_keys=True)
        else:
            if recovery_rec is not None:
                kind, record = "recovery", recovery_rec
            elif active_rec is not None:
                kind, record = "active", active_rec
            else:
                kind, record = "idle", None

        target_run_id = (
            record.run_id if record is not None
            else (latest.run_id if latest is not None else None)
        )
        if kind == "idle":
            # Revoke only the exact run captured as the idle target; a new
            # run starting concurrently is not the target of this old stop.
            self._revoke_recovery_for_explicit_stop(target_run_id)
            return json.dumps({
                "status": "NO_ACTIVE_TASK",
                "cancel_requested": False,
                "backend_stop_requested": False,
                "backend_stop_handled": False,
                "backend_stop_ack": False,
                "backend_stop_error": None,
                "background_loop_exited": not active_running,
                "motion_authority_released": False,
                "motion_authority_release_status": "unknown",
                "physical_rest": self._physical_rest_label(),
                "state": current_state,
                "background_thread_alive": active_running,
                "target_kind": "idle",
                "run_id": target_run_id,
                "note": ("no active VLN task; no capability token available "
                         "to confirm release; explicit stop revoked the "
                         "captured latest run's recovery authorization"),
            }, sort_keys=True)

        assert record is not None
        deadline = time.monotonic() + float(self.config.stop_timeout_s)
        # Explicit stop must revoke recovery authorization BEFORE waiting for
        # any in-flight uninterruptible primitive, and must isolate backend
        # side effects from a newer invocation via the pending-stop barrier.
        attempt = self._stop_exact_invocation_backend(record, kind)

        record.teardown_done.wait(
            timeout=max(0.0, deadline - time.monotonic())
        )
        released = record.teardown_done.is_set()
        if released:
            release_status, motion_released = (
                self._confirm_motion_authority_released(
                    record.acquire_token, deadline
                )
            )
        else:
            release_status, motion_released = "unknown", False
        confirmed = (
            attempt.requested
            and attempt.ack
            and released
            and motion_released
        )
        reasons: list[str] = []
        if not attempt.requested:
            reasons.append("backend stop request failed")
        elif not attempt.ack:
            reasons.append("backend stop not acknowledged")
        if not released:
            reasons.append("background loop has not exited")
        if not motion_released:
            reasons.append(f"motion authority release {release_status}")
        if attempt.error:
            reasons.append(f"backend stop error: {attempt.error}")
        if confirmed:
            note = (
                "stop confirmed by backend acknowledgement and capability "
                "release; reference backend physical_rest is NOT_APPLICABLE"
                if self.config.motion_backend == "reference"
                else "stop confirmed by backend acknowledgement and capability "
                     "release; physical_rest is NOT_MEASURED"
            )
        else:
            note = "; ".join(reasons) or "stop not confirmed"
            if self.config.motion_backend == "reference":
                note += "; reference stop does not prove physical rest"
        target_snapshot = self._runtime.snapshot(record.run_id)
        with self._lifecycle_lock:
            still_running = (
                self._active_invocation is record
                if kind == "active"
                else self._recovery_invocation is record
            )
        return json.dumps({
            "status": ("STOPPED" if confirmed
                       else "STOP_REQUESTED_NOT_CONFIRMED"),
            "cancel_requested": True,
            "backend_stop_requested": attempt.requested,
            "backend_stop_handled": attempt.handled,
            "backend_stop_ack": attempt.ack,
            "backend_stop_error": attempt.error,
            "background_loop_exited": released,
            "motion_authority_released": motion_released,
            "motion_authority_release_status": release_status,
            "physical_rest": self._physical_rest_label(),
            "state": (
                target_snapshot.state
                if target_snapshot is not None else current_state
            ),
            "background_thread_alive": still_running,
            "target_kind": kind,
            "run_id": record.run_id,
            "note": note,
        }, sort_keys=True)

    def _stop_motion_backend(
        self, *, cleanup: bool = False, run_id: str | None = None
    ) -> _BackendStopResult:
        """Request backend stop and validate the actual acknowledgement.

        Request delivery, request handling and valid acknowledgement are
        separate dimensions. Reference stop_requested alone is not an ack;
        planner cancel_goal must return True. ``cleanup=True`` is normal
        task-end cleanup and must not revoke recovery authorization.
        """
        requested = True
        error: str | None = None
        try:
            self.tele_cmd_vel.publish(Twist.zero())
        except Exception as exc:
            logger.exception("failed to publish zero velocity")
            requested = False
            error = f"zero_velocity_publish_failed: {exc}"
        if self.config.motion_backend == "reference":
            world = getattr(self, "reference_world", None)
            if world is None:
                return _BackendStopResult(
                    False, False, False,
                    error or "reference_world_unavailable",
                )
            try:
                try:
                    if run_id is not None:
                        result = world.stop_reference(
                            cleanup=cleanup, run_id=run_id
                        )
                    else:
                        result = world.stop_reference(cleanup=cleanup)
                except TypeError:
                    if run_id is not None and not cleanup:
                        # Never degrade an exact-target explicit stop to an
                        # unscoped stop_reference(cleanup=False), which could
                        # revoke all recovery runs. Exact run revocation was
                        # already applied by the skill; fail closed instead.
                        return _BackendStopResult(
                            False, False, False,
                            "reference_stop_run_id_unsupported",
                        )
                    try:
                        result = world.stop_reference(cleanup=cleanup)
                    except TypeError:
                        result = world.stop_reference()
            except Exception as exc:
                logger.exception("ReferenceWorld stop failed")
                return _BackendStopResult(
                    False, False, False, f"reference_stop_exception: {exc}"
                )
            if not isinstance(result, dict):
                return _BackendStopResult(
                    requested, False, False,
                    error or "malformed_reference_stop_result",
                )
            ack = self._reference_stop_ack_valid(result)
            ack_error = error
            if not ack and ack_error is None:
                if result.get("stop_requested") is not True:
                    ack_error = "reference_stop_request_not_acknowledged"
                else:
                    ack_error = "reference_stop_ack_missing_or_invalid"
            return _BackendStopResult(requested, True, ack, ack_error)
        navigation = getattr(self, "_navigation", None)
        if navigation is None:
            return _BackendStopResult(
                False, False, False, error or "navigation_unavailable"
            )
        try:
            outcome = navigation.cancel_goal()
        except Exception as exc:
            logger.exception("navigation cancel failed")
            return _BackendStopResult(
                False, False, False, f"navigation_cancel_exception: {exc}"
            )
        if outcome is True:
            return _BackendStopResult(requested, True, True, error)
        if outcome is False:
            return _BackendStopResult(
                requested, True, False,
                error or "navigation_cancel_not_acknowledged",
            )
        return _BackendStopResult(
            requested, False, False,
            error or "navigation_cancel_malformed_result",
        )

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
        compact: list[dict[str, Any]] = []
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
        action_run_id = handle.run_id if handle is not None else ""
        action_turn_id = int(turn_id or 0)
        action_index_value = int(action_index or 0)
        baseline = self._snapshot_observation()
        try:
            result = world.execute_action(
                action_id, float(magnitude), unit,
                run_id=action_run_id,
                turn_id=action_turn_id,
                action_index=action_index_value)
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
            self._require_fresh_observation(
                result,
                expected_action=(
                    action_run_id, action_turn_id, action_index_value
                ),
                pre_observation=baseline,
            )
        if status == "BLOCKED" and self.config.stop_on_block:
            raise ReferenceBlocked(
                str(result.get("collision_reason") or "blocked"), result)
        return status == "COMPLETED"

    def _snapshot_observation(self) -> dict[str, Any]:
        with self._observation_lock:
            image = self._latest_image
            image_ts = float("nan")
            if image is not None:
                try:
                    image_ts = float(image.ts)
                except (TypeError, ValueError):
                    image_ts = float("nan")
            return {
                "seq": self._observation_seq,
                "image": image,
                "image_ts": image_ts,
                "started_wall": time.time(),
            }

    def _record_capture_id(self, capture_id: str) -> None:
        with self._observation_lock:
            if capture_id not in self._seen_capture_id_set:
                self._seen_capture_id_set.add(capture_id)
                self._seen_capture_ids.append(capture_id)
                while len(self._seen_capture_ids) > 256:
                    old = self._seen_capture_ids.pop(0)
                    self._seen_capture_id_set.discard(old)

    def _validate_recovery_result(
        self,
        result: dict[str, Any],
        run_id: str,
        baseline: dict[str, Any],
    ) -> None:
        executed = result.get("executed_actions")
        if not isinstance(executed, list) or not executed:
            raise ReferenceObservationUnavailable(
                "recovery result is missing executed action evidence"
            )
        last = executed[-1]
        if not isinstance(last, dict):
            raise ReferenceObservationUnavailable(
                "recovery last executed action evidence is malformed"
            )
        aggregate_capture = result.get("capture")
        last_capture = last.get("capture")
        if (
            aggregate_capture != last_capture
            or result.get("capture_id") != last.get("capture_id")
        ):
            raise ReferenceObservationUnavailable(
                "recovery aggregate capture does not match the last executed action"
            )
        if (
            result.get("run_id") != run_id
            or last.get("run_id") != run_id
            or last.get("turn_id") != 0
            or last.get("action_index") != len(executed) - 1
        ):
            raise ReferenceObservationUnavailable(
                "recovery action identity does not match the executed run"
            )
        self._require_fresh_observation(
            last,
            expected_action=(
                run_id, 0, len(executed) - 1
            ),
            pre_observation=baseline,
        )

    def _require_fresh_observation(
        self,
        result: dict[str, Any],
        *,
        expected_action: tuple[str, int, int] | None = None,
        pre_observation: dict[str, Any] | None = None,
    ) -> None:
        """Verify the returned capture reached the stream after this action.

        Missing capture metadata or an invalid/non-finite timestamp is a
        fail-closed freshness error. In the action-scoped path the result and
        capture must carry the exact run/turn/action identity, the capture time
        must be at or after action start and strictly newer than the pre-action
        image, the capture ID must be fresh, and a newly published post-action
        frame must arrive at or after the capture timestamp. A later passive
        post-action frame is accepted only because it is strictly newer than
        both the action start and the returned capture.
        """
        capture = result.get("capture")
        if not isinstance(capture, dict) or not capture:
            raise ReferenceObservationUnavailable(
                "post-action capture metadata is missing; refusing to infer "
                "from a pre-action image"
            )
        raw_ts = capture.get("captured_at")
        if (
            isinstance(raw_ts, bool)
            or not isinstance(raw_ts, (int, float))
        ):
            raise ReferenceObservationUnavailable(
                f"capture {capture.get('capture_id')!r} has no valid "
                "captured_at timestamp"
            )
        target = float(raw_ts)
        if not math.isfinite(target) or target <= 0.0:
            raise ReferenceObservationUnavailable(
                f"capture {capture.get('capture_id')!r} has invalid "
                f"captured_at timestamp {raw_ts!r}"
            )
        if expected_action is None:
            deadline = time.monotonic() + float(self.config.observation_timeout_s)
            while time.monotonic() < deadline:
                with self._observation_lock:
                    image = self._latest_image
                if image is not None:
                    try:
                        image_ts = float(image.ts)
                    except (TypeError, ValueError):
                        image_ts = float("nan")
                    if math.isfinite(image_ts) and image_ts + 1e-6 >= target:
                        return
                time.sleep(0.01)
            raise ReferenceObservationUnavailable(
                f"capture {capture.get('capture_id')!r} did not reach color_image "
                f"within {self.config.observation_timeout_s}s")

        exp_run, exp_turn, exp_index = expected_action
        if (
            result.get("run_id") != exp_run
            or result.get("turn_id") != exp_turn
            or result.get("action_index") != exp_index
            or capture.get("run_id") != exp_run
            or capture.get("turn_id") != exp_turn
            or capture.get("action_index") != exp_index
        ):
            raise ReferenceObservationUnavailable(
                f"capture {capture.get('capture_id')!r} action identity does "
                "not match the current run/turn/action"
            )
        capture_id = capture.get("capture_id")
        if not isinstance(capture_id, str) or not capture_id:
            raise ReferenceObservationUnavailable(
                "action capture has no capture_id"
            )
        with self._observation_lock:
            reused_id = capture_id in self._seen_capture_id_set
        if reused_id:
            raise ReferenceObservationUnavailable(
                f"capture {capture_id!r} is a reused old capture identity"
            )
        if not isinstance(pre_observation, dict):
            raise ReferenceObservationUnavailable(
                "action pre-observation baseline is missing"
            )
        pre_ts = pre_observation.get("image_ts")
        pre_seq = pre_observation.get("seq")
        pre_image = pre_observation.get("image")
        started_wall = pre_observation.get("started_wall")
        if (
            isinstance(pre_ts, bool)
            or not isinstance(pre_ts, (int, float))
            or not math.isfinite(float(pre_ts))
            or float(pre_ts) <= 0.0
            or not isinstance(pre_seq, int)
            or isinstance(started_wall, bool)
            or not isinstance(started_wall, (int, float))
            or not math.isfinite(float(started_wall))
        ):
            raise ReferenceObservationUnavailable(
                "pre-action observation baseline is invalid"
            )
        if target <= float(pre_ts):
            raise ReferenceObservationUnavailable(
                f"capture {capture_id!r} timestamp {target!r} is not newer "
                f"than the pre-action observation {pre_ts!r}"
            )
        if target + 1e-6 < float(started_wall):
            raise ReferenceObservationUnavailable(
                f"capture {capture_id!r} timestamp {target!r} predates "
                f"the action start {started_wall!r}"
            )
        deadline = time.monotonic() + float(self.config.observation_timeout_s)
        while time.monotonic() < deadline:
            with self._observation_lock:
                seq = self._observation_seq
                image = self._latest_image
            if (
                seq > pre_seq
                and image is not None
                and image is not pre_image
            ):
                try:
                    image_ts = float(image.ts)
                except (TypeError, ValueError):
                    image_ts = float("nan")
                if math.isfinite(image_ts) and image_ts + 1e-6 >= target:
                    self._record_capture_id(capture_id)
                    return
            time.sleep(0.01)
        raise ReferenceObservationUnavailable(
            f"capture {capture_id!r} did not reach color_image as a new "
            f"post-action frame within {self.config.observation_timeout_s}s"
        )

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
