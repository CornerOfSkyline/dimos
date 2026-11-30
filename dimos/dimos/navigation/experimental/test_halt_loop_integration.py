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

"""VLN-M2-02-REWORK-01: the HALT disposition must ACTUALLY halt the run.

Integration tests for the execution loop: the REAL RecoverySupervisor,
VlnExecutionAdapter, VlnTaskRuntime and the REAL ActiveVLN/StreamVLN `_run`
loops run here; only the model inference boundary (`_chat` / `_post_frame`)
and the physical motion boundary (`_pd_drive`) are stubbed.

RED-first history (pre-fix, archived in artifacts/vln_m2_02/rework_01/
red_tests.log):
- R01/R02: a COMPLETED action that trips the no-progress budget produced
  HALT_AND_REPORT in the supervisor, yet the loop kept running (the success
  branch never consumed the disposition);
- R03: the time budget could only fire on the failure branch;
- R04: halt_reason() reported "time budget exhausted" for EXECUTION_ERROR;
- R05: legacy + recovery_enabled created a supervisor (V2 gate too loose);
- E1: after a HALT in a multi-action batch the remaining actions still ran.
"""

from __future__ import annotations

import threading
from typing import Any

import numpy as np
import pytest

from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3, make_vector3
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.navigation.experimental.active_vln import skill as active_mod
from dimos.navigation.experimental.active_vln.skill import (
    _FORWARD,
    ActiveVlnConfig,
    ActiveVlnSkill,
)
from dimos.navigation.experimental.stream_vln import skill as stream_mod
from dimos.navigation.experimental.stream_vln.skill import (
    StreamVlnConfig,
    StreamVlnSkill,
)
from dimos.navigation.experimental.vln_execution_adapter import (
    Disposition,
    ExecutionStatus,
    RecoveryConfig,
    RecoverySupervisor,
    VlnActionResult,
)
from dimos.navigation.experimental.vln_task import (
    CANCELLED,
    COMPLETED,
    FAILED,
    VlnTaskRuntime,
)


# -- fixtures ---------------------------------------------------------------

def _pose(x: float, y: float, yaw_deg: float) -> PoseStamped:
    return PoseStamped(
        position=Vector3(x, y, 0.0),
        orientation=Quaternion.from_euler(make_vector3(0.0, 0.0, np.radians(yaw_deg))),
        frame_id="map",
    )


def _image() -> Image:
    data = np.zeros((8, 8, 3), dtype=np.uint8)
    data[..., 2] = 255
    return Image(data=data, format=ImageFormat.BGR)


class _Tele:
    def __init__(self) -> None:
        self.published: list[Any] = []

    def publish(self, msg: Any) -> None:
        self.published.append(msg)


class _NoNavigation:
    def cancel_goal(self) -> bool:
        return True


class _Clock:
    """Deterministic monotonic clock for the time-budget boundary."""

    def __init__(self, start: float = 1000.0) -> None:
        self.t = start

    def monotonic(self) -> float:
        return self.t

    def advance(self, delta: float) -> None:
        self.t += delta


def _install_pd(monkeypatch, behavior: str, clock: _Clock | None = None,
                calls: dict | None = None):
    """Stub ONLY the physical motion boundary. The adapter imports
    `_pd_drive` from the active_vln module at call time; the stream module
    binds it at import time — both get the same fake."""
    stats = calls if calls is not None else {}

    def fake_pd(skill, target, turn_only=False, cancel=None, outcome=None):
        stats["calls"] = stats.get("calls", 0) + 1
        if clock is not None:
            clock.advance(10.0)
        if behavior == "move":
            skill._latest_odom = target  # perfect arrival at the goal
            if outcome is not None:
                outcome["reason"] = "done"
            return True
        if behavior == "stay":
            # done=True but the odometry does not change: COMPLETED with
            # zero effective motion (the no-progress trigger).
            if outcome is not None:
                outcome["reason"] = "done"
            return True
        if behavior == "blocked":
            if outcome is not None:
                outcome["reason"] = "stuck"
            return False
        if behavior == "cancel_during":
            if cancel is not None:
                cancel.set()
            if outcome is not None:
                outcome["reason"] = "cancelled"
            return False
        raise AssertionError(f"unknown behavior {behavior!r}")

    monkeypatch.setattr(active_mod, "_pd_drive", fake_pd)
    monkeypatch.setattr(stream_mod, "_pd_drive", fake_pd)
    return stats


def _build_active(monkeypatch, cfg: dict, answer: str = "move forward 25cm"):
    skill = ActiveVlnSkill.__new__(ActiveVlnSkill)
    skill.config = ActiveVlnConfig(**{
        "drive_hz": 50.0, "step_timeout": 30.0, "max_turns": 6,
        "model": "activevln", **cfg,
    })
    skill._running = threading.Event()
    skill._running.set()
    skill._latest_image = _image()
    skill._latest_odom = _pose(0.0, 0.0, 0.0)
    skill.tele_cmd_vel = _Tele()
    skill._runtime = VlnTaskRuntime("active_vln")
    skill.tools_opened = []
    skill.tools_closed = []
    skill.tool_updates = []
    skill.start_tool = lambda name: skill.tools_opened.append(name)
    skill.stop_tool = lambda name: skill.tools_closed.append(name)
    skill.tool_update = lambda name, msg: skill.tool_updates.append((name, msg))
    skill._recovery_sup = None
    skill._vln_adapter = None
    skill._vln_costmap_cache = None
    skill._last_execution_result = None
    skill._navigation = _NoNavigation()
    chat = {"n": 0}

    def fake_chat(client, conversations):
        chat["n"] += 1
        return answer

    skill._chat = fake_chat
    return skill, chat


def _build_stream(monkeypatch, cfg: dict, actions: list[tuple[int, float]] | None = None):
    skill = StreamVlnSkill.__new__(StreamVlnSkill)
    skill.config = StreamVlnConfig(**{
        "drive_hz": 50.0, "step_timeout": 30.0, "max_turns": 6, **cfg,
    })
    skill._running = threading.Event()
    skill._running.set()
    skill._latest_image = _image()
    skill._latest_odom = _pose(0.0, 0.0, 0.0)
    skill.tele_cmd_vel = _Tele()
    skill._runtime = VlnTaskRuntime("stream_vln")
    skill.tools_opened = []
    skill.tools_closed = []
    skill.tool_updates = []
    skill.start_tool = lambda name: skill.tools_opened.append(name)
    skill.stop_tool = lambda name: skill.tools_closed.append(name)
    skill.tool_update = lambda name, msg: skill.tool_updates.append((name, msg))
    skill._recovery_sup = None
    skill._vln_adapter = None
    skill._vln_costmap_cache = None
    skill._last_execution_result = None
    skill._navigation = _NoNavigation()
    posts = {"n": 0}
    batch = actions if actions is not None else [(_FORWARD, 25.0)]

    def fake_post_frame(image, reset, instruction):
        posts["n"] += 1
        return list(batch)

    skill._post_frame = fake_post_frame
    return skill, posts


def _run(skill, instruction: str = "go to the door"):
    handle = skill._runtime.begin(instruction, skill.config.max_turns)
    assert handle is not None
    skill._runtime.mark_running(handle)
    text = skill._run(instruction, handle)
    return text, skill._runtime.snapshot()


V2_CFG = {
    "execution_mode": "supervised",
    "recovery_enabled": True,
    "recovery_blocked_budget": 3,
    "recovery_safety_reject_budget": 3,
    "recovery_no_progress_turn_budget": 2,
    "recovery_min_progress_m": 0.05,
    "recovery_min_turn_progress_deg": 15.0,
    "recovery_time_budget_s": 180.0,
}


# -- R01: ActiveVLN COMPLETED + no-progress budget must HALT -----------------

def test_r01_active_completed_no_progress_halts(monkeypatch) -> None:
    skill, chat = _build_active(monkeypatch, V2_CFG)
    _install_pd(monkeypatch, "stay")
    text, snap = _run(skill)
    assert snap is not None
    assert snap.state == FAILED, f"run continued past HALT: state={snap.state} text={text!r}"
    assert snap.termination_reason == "EXECUTION_ERROR"
    assert "no effective motion" in (snap.error_message or ""), snap.error_message
    assert chat["n"] <= 2, f"model was called after the HALT: {chat['n']} turns"


# -- R02: StreamVLN COMPLETED + no-progress budget must HALT -----------------

def test_r02_stream_completed_no_progress_halts(monkeypatch) -> None:
    skill, posts = _build_stream(monkeypatch, V2_CFG)
    _install_pd(monkeypatch, "stay")
    text, snap = _run(skill)
    assert snap is not None
    assert snap.state == FAILED, f"run continued past HALT: state={snap.state} text={text!r}"
    assert "no effective motion" in (snap.error_message or ""), snap.error_message
    assert posts["n"] <= 2, f"server was asked for a frame after HALT: {posts['n']}"


# -- R03: COMPLETED action over the time budget must HALT --------------------

def test_r03_completed_time_budget_halts(monkeypatch) -> None:
    clock = _Clock()
    monkeypatch.setattr(active_mod, "_monotonic", clock.monotonic, raising=False)
    import dimos.navigation.experimental.vln_execution_adapter as ad
    monkeypatch.setattr(ad.time, "monotonic", clock.monotonic)
    cfg = dict(V2_CFG)
    cfg["recovery_time_budget_s"] = 15.0
    cfg["recovery_no_progress_turn_budget"] = 50  # isolate the time trigger
    skill, chat = _build_active(monkeypatch, cfg)
    _install_pd(monkeypatch, "move", clock=clock)
    text, snap = _run(skill)
    assert snap is not None
    assert snap.state == FAILED, f"time budget ignored: state={snap.state} text={text!r}"
    assert "time budget" in (snap.error_message or ""), snap.error_message
    assert chat["n"] < skill.config.max_turns, (
        f"run kept inferring after the time budget: {chat['n']} turns")


# -- R04: EXECUTION_ERROR must not be reported as a time-budget halt ---------

def test_r04_execution_error_reason_not_time_budget() -> None:
    sup = RecoverySupervisor(RecoveryConfig())
    sup.begin_run({"x": 0.0, "y": 0.0, "yaw_deg": 0.0})
    result = VlnActionResult(
        status=ExecutionStatus.EXECUTION_ERROR,
        commanded_action={},
        failure_reason="odom lost: upstream pose stream died",
    )
    assert sup.observe(result, None) == Disposition.HALT_AND_REPORT
    reason = sup.halt_reason()
    assert "time budget" not in reason.lower(), (
        f"EXECUTION_ERROR misreported as a budget halt: {reason!r}")
    assert "odom lost" in reason.lower(), reason


# -- R05: legacy + recovery_enabled must NOT create a supervisor ------------

def test_r05_legacy_gate_keeps_supervisor_off() -> None:
    a = ActiveVlnSkill.__new__(ActiveVlnSkill)
    a.config = ActiveVlnConfig(execution_mode="legacy", recovery_enabled=True)
    assert a._recovery_supervisor() is None, (
        "V2 supervisor was created on the legacy path")
    s = StreamVlnSkill.__new__(StreamVlnSkill)
    s.config = StreamVlnConfig(execution_mode="legacy", recovery_enabled=True)
    assert s._recovery_supervisor() is None, (
        "V2 supervisor was created on the legacy path")


# -- E1: after a HALT in a batch, no remaining action may run ----------------

def test_e1_batch_remainder_not_executed_after_halt(monkeypatch) -> None:
    cfg = dict(V2_CFG)
    cfg["recovery_no_progress_turn_budget"] = 1
    skill, chat = _build_active(monkeypatch, cfg)
    pd_stats = _install_pd(monkeypatch, "stay")
    handle = skill._runtime.begin("go", skill.config.max_turns)
    assert handle is not None
    skill._runtime.mark_running(handle)
    # one turn with three actions: the first trips the budget
    skill._chat = lambda client, conv: "move forward 25cm, move forward 25cm, move forward 25cm"
    skill._run("go", handle)
    snap = skill._runtime.snapshot()
    assert snap.state == FAILED
    assert pd_stats.get("calls", 0) == 1, (
        f"remaining batch actions ran after HALT: {pd_stats.get('calls')} calls")
    assert chat["n"] <= 1


# -- E2: user cancellation outranks a recovery halt (guard) ------------------

def test_e2_cancel_wins_over_halt(monkeypatch) -> None:
    skill, chat = _build_active(monkeypatch, V2_CFG)
    _install_pd(monkeypatch, "cancel_during")
    text, snap = _run(skill)
    assert snap is not None
    assert snap.state == CANCELLED, f"cancel lost to HALT: {snap.state} {text!r}"
    assert snap.termination_reason == "USER_CANCELLED"


# -- E3: a new run does not inherit the previous run's budgets (guard) -------

def test_e3_new_run_resets_budgets(monkeypatch) -> None:
    cfg = dict(V2_CFG)
    cfg["recovery_no_progress_turn_budget"] = 2
    skill, chat = _build_active(monkeypatch, cfg)
    _install_pd(monkeypatch, "stay")
    _run(skill)  # run 1 reaches the HALT (after the fix) or the turn budget
    skill._latest_odom = _pose(5.0, 5.0, 0.0)  # fresh pose for run 2
    _install_pd(monkeypatch, "move")
    text, snap = _run(skill)
    assert snap is not None
    assert snap.state == COMPLETED, (
        f"run 2 inherited run 1's budgets and halted early: {snap.state} {text!r}")


# -- E4: the pre-dispatch time check (the second checkpoint) -----------------

def test_e4_pre_dispatch_time_check_blocks_next_action(monkeypatch) -> None:
    """Inference time counts: if the budget is spent while the policy is
    thinking, NO further action is dispatched (the first checkpoint), not
    just after the next action returns."""
    clock = _Clock()
    import dimos.navigation.experimental.vln_execution_adapter as ad
    monkeypatch.setattr(ad.time, "monotonic", clock.monotonic)
    cfg = dict(V2_CFG)
    cfg["recovery_time_budget_s"] = 15.0
    cfg["recovery_no_progress_turn_budget"] = 50
    skill, chat = _build_active(monkeypatch, cfg)

    def chat_advancing(client, conversations):
        chat["n"] += 1
        if chat["n"] >= 2:  # turn-2 inference takes long enough to exceed
            clock.advance(10.0)
        return "move forward 25cm"

    skill._chat = chat_advancing
    pd_stats = _install_pd(monkeypatch, "move", clock=clock)
    text, snap = _run(skill)
    assert snap is not None
    assert snap.state == FAILED, f"pre-dispatch budget not enforced: {snap.state} {text!r}"
    assert "time budget" in (snap.error_message or ""), snap.error_message
    # turn 1 dispatched exactly one action; turn 2's action never dispatched
    assert pd_stats.get("calls", 0) == 1, pd_stats


# ============================================================================
# REVIEW ROUND 2 (review 7270770758, reviewed 471afd2) — lifecycle, feedback,
# cancellation corrections. Each test encodes the reviewed requirement.
# ============================================================================

def _patch_clock(monkeypatch, clock: _Clock) -> None:
    import dimos.navigation.experimental.vln_execution_adapter as ad
    monkeypatch.setattr(ad.time, "monotonic", clock.monotonic)


# -- R1: a new run must not be rejected by the previous run's stale timer ----

def test_r06_new_run_after_time_budget_restarts_clock(monkeypatch) -> None:
    clock = _Clock()
    _patch_clock(monkeypatch, clock)
    cfg = dict(V2_CFG)
    cfg["recovery_time_budget_s"] = 15.0
    cfg["recovery_no_progress_turn_budget"] = 50
    skill, chat = _build_active(monkeypatch, cfg)
    _install_pd(monkeypatch, "move", clock=clock)
    _, snap_a = _run(skill)
    assert snap_a.state == FAILED and "time budget" in (snap_a.error_message or "")
    # run B on the SAME skill instance: the cached supervisor must be
    # re-initialised for the new run_id BEFORE the pre-dispatch check. The
    # stale-timer signature is ZERO dispatched actions (an immediate halt
    # before anything runs); a fresh timer dispatches at least one action.
    skill._latest_odom = _pose(9.0, 9.0, 0.0)
    stats_b: dict = {}
    _install_pd(monkeypatch, "move", clock=clock, calls=stats_b)
    _, snap_b = _run(skill)
    assert stats_b.get("calls", 0) >= 1, (
        f"run B was rejected by run A's stale timer before any action "
        f"({snap_b.state} {snap_b.error_message!r})")


# -- R2: a pre-dispatch deadline HALT must publish a terminal feedback ------

def test_r07_pre_dispatch_halt_publishes_terminal_feedback(monkeypatch) -> None:
    clock = _Clock()
    _patch_clock(monkeypatch, clock)
    cfg = dict(V2_CFG)
    cfg["recovery_time_budget_s"] = 15.0
    cfg["recovery_no_progress_turn_budget"] = 50
    skill, chat = _build_active(monkeypatch, cfg)

    def chat_advancing(client, conversations):
        chat["n"] += 1
        if chat["n"] >= 2:  # turn-2 inference outlives the budget
            clock.advance(20.0)
        return "move forward 25cm"

    skill._chat = chat_advancing
    _install_pd(monkeypatch, "move", clock=clock)
    _, snap = _run(skill)
    assert snap.state == FAILED and "time budget" in (snap.error_message or "")
    fb = snap.last_feedback
    assert fb is not None, "no terminal feedback was published"
    assert fb.get("recommended_disposition") == "HALT_AND_REPORT", fb
    sup = skill._recovery_supervisor()
    assert sup is not None and sup.last_disposition == Disposition.HALT_AND_REPORT


# -- R3: empty policy answers must not bypass the deadline -------------------

def test_r08a_active_empty_answers_cannot_bypass_deadline(monkeypatch) -> None:
    clock = _Clock()
    _patch_clock(monkeypatch, clock)
    cfg = dict(V2_CFG)
    cfg["recovery_time_budget_s"] = 15.0
    cfg["recovery_no_progress_turn_budget"] = 50
    skill, chat = _build_active(monkeypatch, cfg)

    def chat_empty_after_first(client, conversations):
        chat["n"] += 1
        if chat["n"] == 1:
            return "move forward 25cm"
        clock.advance(20.0)  # inference alone exceeds the budget
        return "I am not sure what to do."  # unparseable -> empty actions

    skill._chat = chat_empty_after_first
    _install_pd(monkeypatch, "move", clock=clock)
    _, snap = _run(skill)
    assert snap.state == FAILED and "time budget" in (snap.error_message or ""), (
        f"empty answers bypassed the deadline: {snap.state} "
        f"{snap.error_message!r}")
    assert chat["n"] == 2, f"kept inferring after the deadline: {chat['n']}"


def test_r08b_stream_empty_answers_cannot_bypass_deadline(monkeypatch) -> None:
    clock = _Clock()
    _patch_clock(monkeypatch, clock)
    cfg = dict(V2_CFG)
    cfg["recovery_time_budget_s"] = 15.0
    cfg["recovery_no_progress_turn_budget"] = 50
    skill, posts = _build_stream(monkeypatch, cfg, actions=[(_FORWARD, 25.0)])
    calls = {"n": 0}

    def post_empty_after_first(image, reset, instruction):
        posts["n"] += 1
        calls["n"] += 1
        if calls["n"] == 1:
            return [(_FORWARD, 25.0)]
        clock.advance(20.0)
        return []  # empty batch

    skill._post_frame = post_empty_after_first
    _install_pd(monkeypatch, "move", clock=clock)
    _, snap = _run(skill)
    assert snap.state == FAILED and "time budget" in (snap.error_message or ""), (
        f"empty batches bypassed the deadline: {snap.state}")
    assert calls["n"] == 2


# -- R4a: user cancel outranks a policy STOP --------------------------------

def test_r09_cancel_outranks_policy_stop(monkeypatch) -> None:
    """The race window: the cancel lands AFTER the post-inference check and
    BEFORE the action-loop check, where the batch starts with a policy STOP.
    The user cancel must win."""
    skill, chat = _build_active(monkeypatch, dict(V2_CFG))
    _install_pd(monkeypatch, "move")
    handle = skill._runtime.begin("go", skill.config.max_turns)
    assert handle is not None
    skill._runtime.mark_running(handle)
    fired = {"done": False}

    def tool_update(name, msg):
        skill.tool_updates.append((name, msg))
        if not fired["done"] and "actions" in str(msg):
            fired["done"] = True
            skill._runtime.request_cancel()

    skill.tool_update = tool_update
    skill._chat = lambda client, conversations: "stop"
    skill._run("go", handle)
    snap = skill._runtime.snapshot()
    assert snap is not None
    assert snap.state == CANCELLED, (
        f"policy STOP masked the user cancel: {snap.state} "
        f"{snap.termination_reason!r}")
    assert snap.termination_reason == "USER_CANCELLED"


def test_r09b_stream_cancel_outranks_policy_stop(monkeypatch) -> None:
    skill, posts = _build_stream(monkeypatch, dict(V2_CFG),
                                 actions=[(0, 0.0)])  # _STOP
    _install_pd(monkeypatch, "move")
    handle = skill._runtime.begin("go", skill.config.max_turns)
    assert handle is not None
    skill._runtime.mark_running(handle)
    fired = {"done": False}

    def tool_update(name, msg):
        skill.tool_updates.append((name, msg))
        if not fired["done"] and "actions" in str(msg):
            fired["done"] = True
            skill._runtime.request_cancel()

    skill.tool_update = tool_update
    skill._run("go", handle)
    snap = skill._runtime.snapshot()
    assert snap is not None
    assert snap.state == CANCELLED, (
        f"policy STOP masked the user cancel: {snap.state} "
        f"{snap.termination_reason!r}")
    assert snap.termination_reason == "USER_CANCELLED"


# -- R4b: a cancelled executed action still produces its feedback -----------

def test_r10_cancelled_action_publishes_feedback(monkeypatch) -> None:
    skill, chat = _build_active(monkeypatch, dict(V2_CFG))
    _install_pd(monkeypatch, "cancel_during")
    _, snap = _run(skill)
    assert snap.state == CANCELLED
    fb = snap.last_feedback
    assert fb is not None, "the cancelled action produced no feedback"
    assert fb.get("recommended_disposition") == "CANCELLED", fb


# ============================================================================
# REVIEW ROUND 3 (review 7271575431, reviewed ac837dc) — the terminal commit
# arbitrates cancellation atomically; feedback identity is run-scoped.
# ============================================================================

def _deadline_with_concurrent_cancel(skill):
    """Inject the user cancel DETERMINISTICALLY inside the deadline decision.

    The REAL supervisor's pure predicate is replaced by one that calls
    request_cancel() (the concurrent stop) and then reports the budget spent —
    exactly the reviewed window: after the loop's `handle.cancelled` check,
    before the terminal `finish(FAILED, ...)` call."""
    sup = skill._recovery_supervisor()
    assert sup is not None

    def expired_with_cancel(now=None):
        skill._runtime.request_cancel()  # the concurrent stop lands here
        return True

    return sup, expired_with_cancel


# -- R6: ActiveVLN cancellation during the deadline check must win ----------

def test_r11_active_cancel_during_deadline_check_wins(monkeypatch) -> None:
    skill, chat = _build_active(monkeypatch, dict(V2_CFG))
    _install_pd(monkeypatch, "move")
    sup, expired = _deadline_with_concurrent_cancel(skill)
    monkeypatch.setattr(sup, "time_budget_exceeded", expired)
    text, snap = _run(skill)
    assert snap is not None
    assert snap.state == CANCELLED, (
        f"the deadline HALT overwrote the user cancel: {snap.state} "
        f"{snap.termination_reason!r} {text!r}")
    assert snap.termination_reason == "USER_CANCELLED"


# -- R6: StreamVLN cancellation during the deadline check must win ----------

def test_r12_stream_cancel_during_deadline_check_wins(monkeypatch) -> None:
    skill, posts = _build_stream(monkeypatch, dict(V2_CFG))
    _install_pd(monkeypatch, "move")
    sup, expired = _deadline_with_concurrent_cancel(skill)
    monkeypatch.setattr(sup, "time_budget_exceeded", expired)
    text, snap = _run(skill)
    assert snap is not None
    assert snap.state == CANCELLED, (
        f"the deadline HALT overwrote the user cancel: {snap.state} "
        f"{snap.termination_reason!r} {text!r}")
    assert snap.termination_reason == "USER_CANCELLED"


# -- R6: the runtime's locked terminal commit is the arbitration point ------

def test_r13_runtime_cancel_before_commit_wins() -> None:
    runtime = VlnTaskRuntime("active_vln")
    handle = runtime.begin("go", 3)
    assert handle is not None
    runtime.mark_running(handle)
    runtime.request_cancel()  # lands after the loop's check, before finish
    handle.finish(FAILED, "EXECUTION_ERROR", "recovery time budget exhausted")
    snap = runtime.snapshot(handle.run_id)
    assert snap is not None
    assert snap.state == CANCELLED, (
        f"a cancel in effect before the commit was recorded as {snap.state}")
    assert snap.termination_reason == "USER_CANCELLED"


def test_r13b_runtime_committed_failure_is_final() -> None:
    runtime = VlnTaskRuntime("active_vln")
    handle = runtime.begin("go", 3)
    assert handle is not None
    runtime.mark_running(handle)
    handle.finish(FAILED, "EXECUTION_ERROR", "boom")  # first writer wins
    runtime.request_cancel()  # a late cancel cannot rewrite a settled run
    handle.finish(CANCELLED, "USER_CANCELLED")  # nor can a late teardown
    snap = runtime.snapshot(handle.run_id)
    assert snap is not None
    assert snap.state == FAILED
    assert snap.termination_reason == "EXECUTION_ERROR"


# -- R7: an old run's result must never feed the new run's snapshot ---------

def test_r14_active_feedback_identity_is_run_scoped(monkeypatch) -> None:
    skill, chat = _build_active(monkeypatch, dict(V2_CFG))
    _install_pd(monkeypatch, "move")
    state = {"i": 0}

    def chat_two_turns(client, conversations):
        state["i"] += 1
        return "move forward 25cm" if state["i"] == 1 else "stop"

    skill._chat = chat_two_turns
    # Run 1: one COMPLETED action at turn 1 / action 0, then POLICY_STOP.
    text_a, snap_a = _run(skill)
    assert snap_a.state == COMPLETED, (snap_a.state, snap_a.termination_reason)
    fb_a = snap_a.last_feedback
    assert fb_a is not None and fb_a.get("run_id") == snap_a.run_id, fb_a
    assert skill._last_execution_result is not None

    # Run 2 on the SAME instance: same turn/action indices, but the current
    # run produces NO adapter result of its own (odometry lost inside the
    # action) and the user cancels at the same moment.
    original = ActiveVlnSkill._run_action
    fired = {"done": False}

    def run_action_lost_odom(self, action_id, magnitude, handle=None,
                             turn_id=None, action_index=None):
        if not fired["done"]:
            fired["done"] = True
            self._latest_odom = None
            self._runtime.request_cancel()
        return original(self, action_id, magnitude, handle=handle,
                        turn_id=turn_id, action_index=action_index)

    monkeypatch.setattr(ActiveVlnSkill, "_run_action", run_action_lost_odom)
    state["i"] = 0  # run 2 starts with its own first answer
    _, snap_b = _run(skill)
    assert fired["done"]
    assert snap_b.state == CANCELLED, (snap_b.state, snap_b.termination_reason)
    assert snap_b.last_feedback is None, (
        "run 2 received the previous run's execution feedback: "
        f"{snap_b.last_feedback}")
    assert skill._last_execution_result is None, (
        "the previous run's cached result survived the new run's binding")


def test_r15_stream_feedback_identity_is_run_scoped(monkeypatch) -> None:
    skill, posts = _build_stream(monkeypatch, dict(V2_CFG),
                                 actions=[(_FORWARD, 25.0)])
    _install_pd(monkeypatch, "move")
    calls = {"i": 0}

    def post_two_turns(image, reset, instruction):
        calls["i"] += 1
        return [(_FORWARD, 25.0)] if calls["i"] == 1 else [(0, 0.0)]  # STOP

    skill._post_frame = post_two_turns
    text_a, snap_a = _run(skill)
    assert snap_a.state == COMPLETED, (snap_a.state, snap_a.termination_reason)
    fb_a = snap_a.last_feedback
    assert fb_a is not None and fb_a.get("run_id") == snap_a.run_id, fb_a
    assert skill._last_execution_result is not None

    original = StreamVlnSkill._execute
    fired = {"done": False}

    def execute_lost_odom(self, action_id, magnitude, handle=None,
                          turn_id=None, action_index=None):
        if not fired["done"]:
            fired["done"] = True
            self._latest_odom = None
            self._runtime.request_cancel()
        return original(self, action_id, magnitude, handle=handle,
                        turn_id=turn_id, action_index=action_index)

    monkeypatch.setattr(StreamVlnSkill, "_execute", execute_lost_odom)
    calls["i"] = 0
    _, snap_b = _run(skill)
    assert fired["done"]
    assert snap_b.state == CANCELLED, (snap_b.state, snap_b.termination_reason)
    assert snap_b.last_feedback is None, (
        "run 2 received the previous run's execution feedback: "
        f"{snap_b.last_feedback}")
    assert skill._last_execution_result is None, (
        "the previous run's cached result survived the new run's binding")


# -- R7: the StreamVLN counterpart of R10 (its own feedback publisher) ------

def test_r16_stream_cancelled_action_publishes_feedback(monkeypatch) -> None:
    skill, posts = _build_stream(monkeypatch, dict(V2_CFG))
    _install_pd(monkeypatch, "cancel_during")
    _, snap = _run(skill)
    assert snap.state == CANCELLED
    fb = snap.last_feedback
    assert fb is not None, "the cancelled action produced no feedback"
    assert fb.get("recommended_disposition") == "CANCELLED", fb
    assert fb.get("run_id") == snap.run_id, fb
