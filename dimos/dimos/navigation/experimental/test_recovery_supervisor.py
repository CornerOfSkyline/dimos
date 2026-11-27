# Copyright 2025-2026 Dimensional Inc.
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

"""M2-02 P2/P3 tests: the feedback bridge and the Recovery Supervisor rules
(R1-R6), plus the run-loop integration end to end (the real skill _run loops
with the real runtime, real adapter, real supervisor — only the drive edge
and the MCP stream faked).

The authorization boundary (§五): every test asserts the supervisor NEVER
appears in any motion path — it returns advice, the loops translate HALT
into a task-level terminal state through the EXISTING runtime, and no
disposition ever calls an MCP tool or a velocity command.
"""

from __future__ import annotations

import threading
from typing import Any

from langchain_core.messages import AIMessage

from dimos.navigation.experimental.active_vln.skill import (
    ActiveVlnConfig,
    ActiveVlnSkill,
)
from dimos.navigation.experimental.stream_vln.skill import StreamVlnSkill
from dimos.navigation.experimental.test_auth_closure_phase1 import (
    _call,
)
from dimos.navigation.experimental.vln_execution_adapter import (
    Disposition,
    ExecutionStatus,
    RecoveryConfig,
    RecoverySupervisor,
    SafetyStatus,
    VlnActionResult,
    VlnExecutionFeedback,
)
from dimos.navigation.experimental.vln_task import (
    COMPLETED,
    EXECUTION_ERROR,
    FAILED,
    VlnTaskRuntime,
)

_FWD = 1
_THEN = {"tool": "follow_person", "args": {}}


def _result(status: ExecutionStatus, turn_id: int = 1, run_id: str = "r",
            cancelled: bool = False, end_pose: dict[str, Any] | None = None) -> VlnActionResult:
    return VlnActionResult(
        status=status,
        commanded_action={"action_id": 1, "action_magnitude": 25.0, "action_unit": "cm"},
        run_id=run_id,
        turn_id=turn_id,
        action_id=1,
        action_index=0,
        cancelled=cancelled,
        end_pose=end_pose,
    )


# -- R1/R2/R3: the supervisor's budget ladder -------------------------------------


def test_r1_completed_continues() -> None:
    sup = RecoverySupervisor()
    sup.begin_run({"x": 0.0, "y": 0.0})
    d = sup.observe(_result(ExecutionStatus.COMPLETED, end_pose={"x": 0.25, "y": 0.0}),
                    end_pose={"x": 0.25, "y": 0.0})
    assert d == Disposition.CONTINUE


def test_r2_single_blocked_reobserves() -> None:
    sup = RecoverySupervisor()
    sup.begin_run({"x": 0.0, "y": 0.0})
    d = sup.observe(_result(ExecutionStatus.BLOCKED, end_pose={"x": 0.02, "y": 0.0}),
                    end_pose={"x": 0.02, "y": 0.0})
    assert d == Disposition.REOBSERVE
    assert sup.blocked_streak() == 1


def test_r3_consecutive_blocked_halts_with_reason() -> None:
    sup = RecoverySupervisor(RecoveryConfig(blocked_budget=3))
    sup.begin_run({"x": 0.0, "y": 0.0})
    for i in range(3):
        d = sup.observe(_result(ExecutionStatus.BLOCKED, turn_id=i + 1,
                                 end_pose={"x": 0.0, "y": 0.0}),
                        end_pose={"x": 0.0, "y": 0.0})
    assert d == Disposition.HALT_AND_REPORT
    reason = sup.halt_reason()
    assert "3 consecutive" in reason and "blocked" in reason


def test_r3b_no_progress_turns_halt() -> None:
    """The 'same direction, no effective change' trigger: turns advance the
    turn_id but the pose never moves — the no-progress budget halts even
    though no single action was BLOCKED."""
    sup = RecoverySupervisor(RecoveryConfig(no_progress_turn_budget=3, min_progress_m=0.05))
    sup.begin_run({"x": 0.0, "y": 0.0})
    d = None
    for turn in range(1, 5):
        d = sup.observe(_result(ExecutionStatus.COMPLETED, turn_id=turn,
                                 end_pose={"x": 0.0, "y": 0.0}),
                        end_pose={"x": 0.0, "y": 0.0})
    assert d == Disposition.HALT_AND_REPORT
    # M2-02-GATE reworded the reason ("no effective motion" — the check now
    # covers net translation AND net rotation, not just per-turn displacement)
    assert "no effective motion" in sup.halt_reason()


def test_r3c_time_budget_halts() -> None:
    import time as _t

    sup = RecoverySupervisor(RecoveryConfig(recovery_time_budget_s=0.0))
    sup.begin_run({"x": 0.0, "y": 0.0})
    _t.sleep(0.01)
    d = sup.observe(_result(ExecutionStatus.BLOCKED, end_pose={"x": 0.0, "y": 0.0}),
                    end_pose={"x": 0.0, "y": 0.0})
    assert d == Disposition.HALT_AND_REPORT
    assert "time budget" in sup.halt_reason()


def test_r4_safety_rejections_halt_with_budget() -> None:
    sup = RecoverySupervisor(RecoveryConfig(safety_reject_budget=2))
    sup.begin_run({"x": 0.0, "y": 0.0})
    d = None
    for turn in range(1, 3):
        d = sup.observe(_result(ExecutionStatus.SAFETY_REJECTED, turn_id=turn,
                                 end_pose={"x": 0.0, "y": 0.0}),
                        end_pose={"x": 0.0, "y": 0.0})
    assert d == Disposition.HALT_AND_REPORT
    assert "safety rejections" in sup.halt_reason()


def test_r5_sensor_failure_follows_policy_not_supervisor() -> None:
    """NO_DATA/STALE safety statuses with a COMPLETED action: R5 says the
    configured stale_policy handles them INSIDE the adapter; the supervisor
    sees a normal COMPLETED (safety_status NO_DATA — the feedback records
    it, never upgrading to verified)."""
    sup = RecoverySupervisor()
    sup.begin_run({"x": 0.0, "y": 0.0})
    res = _result(ExecutionStatus.COMPLETED, end_pose={"x": 0.2, "y": 0.0})
    res.safety_status = SafetyStatus.NO_DATA
    d = sup.observe(res, end_pose={"x": 0.2, "y": 0.0})
    assert d == Disposition.CONTINUE


def test_r6_cancelled_ends_recovery_immediately() -> None:
    sup = RecoverySupervisor()
    sup.begin_run({"x": 0.0, "y": 0.0})
    d = sup.observe(_result(ExecutionStatus.CANCELLED, cancelled=True),
                    end_pose={"x": 0.0, "y": 0.0})
    assert d == Disposition.CANCELLED


def test_execution_error_halts() -> None:
    """EXECUTION_ERROR (odom loss etc.) is not a recovery condition — the
    supervisor reports it upward immediately."""
    sup = RecoverySupervisor()
    sup.begin_run({"x": 0.0, "y": 0.0})
    d = sup.observe(_result(ExecutionStatus.EXECUTION_ERROR), end_pose=None)
    assert d == Disposition.HALT_AND_REPORT


def test_budgets_reset_per_run() -> None:
    """A fresh run's supervisor starts from zero (begin_run resets — the
    cross-run leak the M2-01 adapter had, now guarded at both layers)."""
    sup = RecoverySupervisor(RecoveryConfig(blocked_budget=2))
    sup.begin_run({"x": 0.0, "y": 0.0})
    sup.observe(_result(ExecutionStatus.BLOCKED, run_id="a", end_pose={"x": 0, "y": 0}),
                end_pose={"x": 0, "y": 0})
    sup.observe(_result(ExecutionStatus.BLOCKED, run_id="a", end_pose={"x": 0, "y": 0}),
                end_pose={"x": 0, "y": 0})
    assert sup.blocked_streak() == 2
    sup.begin_run({"x": 5.0, "y": 5.0})
    assert sup.blocked_streak() == 0
    d = sup.observe(_result(ExecutionStatus.BLOCKED, run_id="b", end_pose={"x": 5, "y": 5}),
                    end_pose={"x": 5, "y": 5})
    assert d == Disposition.REOBSERVE


# -- the feedback dataclass ---------------------------------------------------------


def test_feedback_projection_is_jsonable() -> None:
    f = VlnExecutionFeedback(
        run_id="r1", skill_name="active_vln", turn_id=2, action_index=1,
        execution_status="BLOCKED", safety_status="VERIFIED_CLEAR",
        progress_delta_m=0.03, position_error_m=0.22, heading_error_deg=4.0,
        blocked_streak=2, recommended_disposition="REOBSERVE",
        timestamp="2026-01-01T00:00:00+00:00",
    )
    d = f.as_dict()
    assert d["run_id"] == "r1" and d["recommended_disposition"] == "REOBSERVE"
    import json

    json.dumps(d)  # JSON-able (the status payload's shape)


# -- the loop integration: V2 halts a real run through the real runtime ----------


def _v2_skill(scripted: list[AIMessage], **cfg: Any) -> ActiveVlnSkill:
    base: dict[str, Any] = {
        "execution_mode": "supervised",
        "recovery_enabled": True,
        "recovery_blocked_budget": 2,
        "drive_hz": 50.0,
        "step_timeout": 0.3,
    }
    base.update(cfg)
    skill = ActiveVlnSkill.__new__(ActiveVlnSkill)
    skill.config = ActiveVlnConfig(**base)
    skill._running = threading.Event()
    skill._running.set()
    import numpy as np

    from dimos.msgs.geometry_msgs.Vector3 import Vector3
    from dimos.msgs.sensor_msgs.Image import Image, ImageFormat

    skill._latest_image = Image(data=np.zeros((4, 4, 3), dtype=np.uint8),
                                 format=ImageFormat.BGR)
    from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
    from dimos.msgs.geometry_msgs.Quaternion import Quaternion

    skill._latest_odom = PoseStamped(
        position=Vector3(0.0, 0.0, 0.0),
        orientation=Quaternion(0.0, 0.0, 0.0, 1.0),
        frame_id="world",
    )
    skill.tele_cmd_vel = None
    skill.tools_opened: list[str] = []
    skill.tools_closed: list[str] = []
    skill.tool_updates: list[Any] = []
    skill.start_tool = lambda name: skill.tools_opened.append(name)  # type: ignore[method-assign]
    skill.stop_tool = lambda name: skill.tools_closed.append(name)  # type: ignore[method-assign]
    skill.tool_update = lambda name, msg: skill.tool_updates.append((name, msg))  # type: ignore[method-assign]
    skill._recovery_sup = None
    skill._recovery_run_id = None
    skill._vln_adapter = None
    skill._vln_costmap_cache = None
    skill._last_execution_result = None
    # the drive edge: every adapter action reports BLOCKED through a fake
    # adapter (the real supervisor + real loop + real runtime run)
    from dimos.navigation.experimental.vln_execution_adapter import VlnActionResult as R

    class _AlwaysBlockedAdapter:
        def __init__(self) -> None:
            self.calls = 0

        def execute(self, req: Any) -> R:
            self.calls += 1
            return R(
                status=ExecutionStatus.BLOCKED,
                commanded_action={"action_id": req.action_id, "action_magnitude": req.action_magnitude,
                                   "action_unit": req.action_unit},
                run_id=req.run_id,
                turn_id=req.turn_id,
                action_id=req.action_id,
                action_index=req.action_index,
                start_pose={"x": 0.0, "y": 0.0, "yaw_deg": 0.0},
                end_pose={"x": 0.0, "y": 0.0, "yaw_deg": 0.0},
                blocked=True,
                failure_reason="pd_drive: stuck",
            )

    skill._vln_adapter = _AlwaysBlockedAdapter()
    skill._adapter_costmap = lambda: None  # type: ignore[method-assign]
    # deterministic policy answers (the real _chat would hit the machine's
    # live vllm endpoint — a unit test must never do that)
    skill._client = lambda: None  # type: ignore[method-assign]
    skill._chat = lambda client, conversations: "move forward 25cm"  # type: ignore[method-assign]
    return skill


def test_v2_loop_halts_on_blocked_budget() -> None:
    """A run whose every adapter action reports BLOCKED: the supervisor's
    HALT disposition ends the task through the REAL runtime with
    FAILED/EXECUTION_ERROR and the budget reason — no infinite repeat, no
    motion, the supervisor never appearing in any motion path."""
    scripted = [
        AIMessage(content="", tool_calls=[_call("active_vln", "v1")]),
        AIMessage(content="done"),
        AIMessage(content="", tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})]),
        AIMessage(content="armed"),
    ]
    skill = _v2_skill(scripted)
    # drive the run loop directly with a real runtime handle
    runtime = VlnTaskRuntime("active_vln")
    handle = runtime.begin("x", 50)
    assert handle is not None
    runtime.mark_running(handle)
    skill._runtime = runtime
    out = skill._run("x", handle)  # type: ignore[arg-type]
    assert "recovery budget" in out, out
    snap = runtime.snapshot(handle.run_id)
    assert snap is not None
    assert snap.state == FAILED
    assert snap.termination_reason == EXECUTION_ERROR
    assert "consecutive" in (snap.error_message or "")
    # the loop stopped asking the adapter after the budget (2): no
    # unbounded repeat — the budget bounded the actions
    assert skill._vln_adapter.calls <= 2, skill._vln_adapter.calls
    # the feedback slot the brain reads carried the last result
    assert snap.last_feedback is not None
    assert snap.last_feedback["execution_status"] == "BLOCKED"
    assert snap.last_feedback["recommended_disposition"] == "HALT_AND_REPORT"


def test_v1_supervised_without_recovery_never_halts_early() -> None:
    """V1 (supervised, recovery_enabled=False): blocked actions keep the
    existing re-observe behavior; the run ends by turn budget, no
    supervisor object is ever built."""
    scripted = [
        AIMessage(content="", tool_calls=[_call("active_vln", "v1")]),
        AIMessage(content="done"),
        AIMessage(content="", tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})]),
        AIMessage(content="armed"),
    ]
    skill = _v2_skill(scripted, recovery_enabled=False)
    runtime = VlnTaskRuntime("active_vln")
    handle = runtime.begin("x", 3)
    assert handle is not None
    runtime.mark_running(handle)
    skill._runtime = runtime
    out = skill._run("x", handle)  # type: ignore[arg-type]
    assert "budget" in out.lower()
    snap = runtime.snapshot(handle.run_id)
    assert snap is not None
    assert snap.state == COMPLETED  # turn budget, not a supervisor halt
    assert not hasattr(skill, "_recovery_sup") or skill._recovery_sup is None


def test_stream_vln_shares_the_supervisor_and_feedback() -> None:
    """The stream twin: same supervisor class, same disposition semantics,
    skill_name 'stream_vln' in the feedback."""
    skill = StreamVlnSkill.__new__(StreamVlnSkill)
    skill.config = ActiveVlnConfig(execution_mode="supervised", recovery_enabled=True)  # type: ignore[arg-type]
    assert StreamVlnSkill._recovery_supervisor is ActiveVlnSkill._recovery_supervisor
    sup = StreamVlnSkill._recovery_supervisor(skill)
    assert sup is not None
    sup.begin_run({"x": 0.0, "y": 0.0})
    d = sup.observe(_result(ExecutionStatus.BLOCKED, end_pose={"x": 0, "y": 0}),
                    end_pose={"x": 0, "y": 0})
    assert d == Disposition.REOBSERVE


def test_no_new_motion_topics_or_authorization_paths() -> None:
    """§七.11 structural invariant: the recovery additions introduce NO new
    Out port on either skill (no parallel control source), and the supervisor
    class has NO reference to any velocity/MCP/capability surface."""
    import inspect

    import dimos.navigation.experimental.vln_execution_adapter as m

    for cls in (ActiveVlnSkill, StreamVlnSkill):
        for _name, attr in list(cls.__dict__.items()):
            if isinstance(attr, type) and issubclass(attr, object):
                continue
    import ast as _ast

    tree = _ast.parse(inspect.getsource(m.RecoverySupervisor))
    for node in _ast.walk(tree):
        if isinstance(node, _ast.Constant) and isinstance(node.value, str):
            node.value = ""  # strip docstrings/comments text from the scan
    code_text = _ast.dump(tree)  # only code structure remains
    # attributes that would betray a motion/authorization surface:
    for banned in ("tele_cmd_vel", "publish", "mcp", "CAP_MOVEMENT",
                   "requests", "call_tool", "start_tool", "RpcCall"):
        assert banned not in code_text, f"RecoverySupervisor touches {banned}"
    # no new Out ports beyond tele_cmd_vel on either class

    for cls in (ActiveVlnSkill, StreamVlnSkill):
        outs = [n for n in cls.__annotations__ if "Out" in str(cls.__annotations__[n])]
        assert outs == ["tele_cmd_vel"], (cls, outs)
