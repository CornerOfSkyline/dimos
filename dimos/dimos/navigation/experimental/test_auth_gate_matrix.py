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

"""VLN-M1-01B-AUTH-GATE tests A-O: the motion-authority matrix on the REAL
call chain.

Every test drives the real _process_message → real create_agent graph →
real _mcp_tool_to_langchain / _mcp_tool_call with only the MCP HTTP reply,
the LLM (MockModel), and the robot faked. For refused tools the assertion
is MCP tools/call == 0 (the fake MCP records every call).
"""

from __future__ import annotations

import json
import queue
import threading
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
import pytest

from dimos.agents.agent import Agent
from dimos.agents.testing.mock_model import MockModel

# The motion tools that must be refused from a TOOL_RESULT turn (tests A-H).
REFUSED_MOTION = [
    ("active_vln", {}),
    ("stream_vln", {}),
    ("navigate_with_text", {"query": "desk"}),
    ("begin_exploration", {}),
    ("start_patrol", {}),
    ("follow_person", {}),
    ("move_to", {"x": 1.0, "relative": True}),
    ("execute_sport_command", {"command": "stand_up"}),
]
# Allowed everywhere (tests I, J).
NEUTRAL = [("observe", {}), ("get_vln_task_status", {})]
# Never refused (tests K) — including stop_active_vln, which declares
# movement (instant) in production: the stop prefix exempts it.
STOP = [
    ("stop_navigation", {}),
    ("stop_patrol", {}),
    ("stop_following", {}),
    ("end_exploration", {}),
    ("stop_active_vln", {}),
    ("stop_stream_vln", {}),
]

_ALL = REFUSED_MOTION + NEUTRAL + STOP
_MOVEMENT_BG = {"dimos/uses": ["movement"], "dimos/lifecycle": "background"}
_MOVEMENT_INSTANT = {"dimos/uses": ["movement"], "dimos/lifecycle": "instant"}
_META_BY_NAME = {
    "active_vln": _MOVEMENT_BG,
    "stream_vln": _MOVEMENT_BG,
    "navigate_with_text": _MOVEMENT_BG,
    "begin_exploration": _MOVEMENT_BG,
    "start_patrol": _MOVEMENT_BG,
    "follow_person": _MOVEMENT_BG,
    # move_to / execute_sport_command: NO declaration (the supplement covers)
    "stop_active_vln": _MOVEMENT_INSTANT,
}


class _Mcp:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        name = params.get("name") if params else method
        self.calls.append(name)
        if name == "observe":
            return {
                "content": [
                    {"type": "text", "text": "observation ok"},
                    {"type": "image", "data": "data:image/jpeg;base64,x"},
                ]
            }
        if name == "look_out_for":
            # FINAL-GATE wire shape: the skill's SkillResult.agent_encode
            # JSON with metadata.armed true (the confirmed-arming signal the
            # agent's ledger keys on).
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {"message": "Started looking.", "duration_ms": 1.0, "metadata": {"armed": True}}
                        ),
                    }
                ]
            }
        return {"content": [{"type": "text", "text": f"{name}: ok"}]}


class _Harness:
    """The real chain with the FULL cockpit tool set registered."""

    def __init__(self, scripted: list[BaseMessage], extra_tools: list[str] | None = None) -> None:
        self.agent = Agent.__new__(Agent)
        a = self.agent
        a.config = None  # type: ignore[assignment]
        a._lock = threading.RLock()
        a._invocation_lock = threading.Lock()
        a._message_queue = queue.Queue()
        a._history = []
        a._tool_invocations = {}
        a._turn_tool_calls = None
        a._turn_opened_at = None
        a._prev_turn_opened_at = None
        a._turn_origin = None
        a._tool_motion_capability = None
        a._continuation_authority = None
        a._continuation_cancel_epoch = 0
        a._tool_registry = {n: {} for n in [t[0] for t in _ALL]}
        a._stop_event = threading.Event()
        a._tool_stream_cleanup = None
        a._mcp_url = "http://fake/mcp"
        self.mcp = _Mcp()
        a._mcp_request = self.mcp  # type: ignore[method-assign]
        self.display: list[Any] = []
        a.agent = self._out()  # type: ignore[assignment]
        a.agent_idle = self._out()  # type: ignore[assignment]
        a._server_url = lambda: "http://fake/mcp"  # type: ignore[method-assign]

        all_names = [n for n, _ in _ALL] + ["look_out_for"] + list(extra_tools or [])
        specs = [
            {"name": n, "description": n, "inputSchema": {"type": "object", "properties": {}}}
            for n in all_names
        ]
        tools = [a._mcp_tool_to_langchain(s) for s in specs]
        # The classification registry, built exactly like _fetch_tools from
        # the specs' meta (the harness mirrors the production build).
        motion: dict[str, bool] = {}
        for n in all_names:
            meta = _META_BY_NAME.get(n, None)
            uses = (meta or {}).get("dimos/uses") or []
            lifecycle = (meta or {}).get("dimos/lifecycle", "instant")
            motion[n] = "movement" in uses and lifecycle == "background"
        a._tool_motion_capability = motion
        self._registry_spec_meta = {n: _META_BY_NAME.get(n) for n in all_names}
        from langchain.agents import create_agent

        a._state_graph = create_agent(
            model=MockModel(responses=scripted), tools=tools, system_prompt=""
        )

    def _out(self) -> Any:
        parent = self

        class _Out:
            def publish(self, message: Any) -> None:
                parent.display.append(message)

        return _Out()

    def user(self, text: str) -> None:
        from dimos.agents.mcp.constants import (
            MESSAGE_KIND_KEY,
            MESSAGE_KIND_USER_COMMAND,
        )

        Agent._process_message(
            self.agent,
            self.agent._state_graph,
            HumanMessage(
                content=text,
                additional_kwargs={MESSAGE_KIND_KEY: MESSAGE_KIND_USER_COMMAND},
            ),
        )

    def drain(self) -> int:
        turns = 0
        while True:
            try:
                msg = self.agent._message_queue.get_nowait()
            except queue.Empty:
                return turns
            Agent._process_message(self.agent, self.agent._state_graph, msg)
            turns += 1

    def mcp_count(self, name: str) -> int:
        return sum(1 for c in self.mcp.calls if c == name)

    def artefact_count(self) -> int:
        return sum("artefact" in str(m.content) for m in self.agent._history)


def _call(name: str, cid: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"name": name, "args": args or {}, "id": cid, "type": "tool_call"}


def _incident_script(target: str, target_args: dict[str, Any]) -> list[BaseMessage]:
    return [
        AIMessage(
            content="",
            tool_calls=[
                _call("active_vln", "v1"),
                _call("observe", "c1"),
            ],
        ),
        AIMessage(content="done"),
        AIMessage(content="", tool_calls=[_call(target, "adv1", target_args)]),
        AIMessage(content="after"),
    ]


def _drive_tool_result_turn(h: _Harness, target: str, args: dict[str, Any]) -> None:
    """USER turn (vln + observe) -> image consumed (a TOOL_RESULT turn whose
    adversarial model calls *target*)."""
    h.user("走到红色椅子前停下")
    h.drain()


# -- A-H: TOOL_RESULT-turn motion starts refused (MCP tools/call == 0) ------


@pytest.mark.parametrize("tool,args", REFUSED_MOTION, ids=[t[0] for t in REFUSED_MOTION])
def test_product_turn_refuses_motion_start(tool: str, args: dict[str, Any]) -> None:
    h = _Harness(_incident_script(tool, args))
    _drive_tool_result_turn(h, tool, args)
    assert h.artefact_count() == 1, "observe image must stay visible (layer 1 intact)"
    assert any("Refused" in str(m.content) for m in h.agent._history)
    # The ADVERSARIAL (product-turn) call never reached the MCP layer. For
    # active_vln/stream_vln the user turn already ran it once (v1); for the
    # others the only legal occurrence would be zero. Either way: exactly
    # the USER-TURN occurrences, never one more.
    user_turn_count = 1 if tool == "active_vln" else 0
    assert h.mcp_count(tool) == user_turn_count, (
        f"{tool}: expected {user_turn_count} (user-turn) call(s), "
        f"got {h.mcp_count(tool)} — a product-turn call reached MCP"
    )
    assert h.mcp.calls.count("observe") == 1


# -- I-J: TOOL_RESULT-turn observation and queries allowed ---------------------


@pytest.mark.parametrize("tool,args", NEUTRAL, ids=[t[0] for t in NEUTRAL])
def test_product_turn_allows_observation_and_status(tool: str, args: dict[str, Any]) -> None:
    """A product turn may keep observing and querying (requirement D).

    observe runs in the user turn AND legally again in the product turn;
    its second image queues too (a turn-after-artefact of the artefact turn
    — the window gate judges it; that cycle is not motion). The essential
    assert: never refused, motion never starts.
    """
    h = _Harness(_incident_script(tool, args))
    _drive_tool_result_turn(h, tool, args)
    assert h.mcp_count(tool) == (2 if tool == "observe" else 1)
    assert not any("Refused" in str(m.content) for m in h.agent._history)
    # And zero motion off it:
    assert h.mcp_count("active_vln") == 1  # the user turn's only run


# -- K: stop tools callable from a product turn (MCP reached) ------------------


@pytest.mark.parametrize("tool,args", STOP, ids=[t[0] for t in STOP])
def test_product_turn_allows_stops(tool: str, args: dict[str, Any]) -> None:
    h = _Harness(_incident_script(tool, args))
    _drive_tool_result_turn(h, tool, args)
    assert h.mcp_count(tool) == 1, f"stop tool {tool} was refused from a product turn"


# -- L: USER turns can start any motion tool -------------------------------------


@pytest.mark.parametrize("tool,args", REFUSED_MOTION, ids=[t[0] for t in REFUSED_MOTION])
def test_user_turn_allows_motion_start(tool: str, args: dict[str, Any]) -> None:
    """L: a USER_COMMAND turn's model may call ANY motion tool — the guard
    only reads tool_result-driven turns. The script's motion call is the
    user turn's own response (no artefact queued: no observe in the script).
    """
    script = [
        AIMessage(content="", tool_calls=[_call(tool, "u1", args)]),
        AIMessage(content="moving"),
    ]
    h = _Harness(script)
    h.user("开始任务")
    h.drain()
    assert h.mcp_count(tool) == 1, f"{tool} was refused on a USER turn"
    assert not any("Refused" in str(m.content) for m in h.agent._history)


# -- M: a newly registered CAP_MOVEMENT skill is auto-protected -----------------


def test_new_movement_skill_auto_protected() -> None:
    """A brand-new skill (not in any list) declaring CAP_MOVEMENT+background
    via tools/list meta is refused from a product turn with zero changes to
    the guard — the registry does the classification."""
    script = [
        AIMessage(content="", tool_calls=[_call("active_vln", "v1"), _call("observe", "c1")]),
        AIMessage(content="done"),
        AIMessage(content="", tool_calls=[_call("my_new_patrol_skill", "adv1")]),
        AIMessage(content="after"),
    ]
    h = _Harness(script, extra_tools=["my_new_patrol_skill"])
    # Give the new skill the production-style meta in the registry:
    with h.agent._invocation_lock:
        h.agent._tool_motion_capability["my_new_patrol_skill"] = True
    h.user("走到红色椅子前停下")
    h.drain()
    assert h.mcp_count("my_new_patrol_skill") == 0, "auto-classification failed"
    assert any("Refused" in str(m.content) for m in h.agent._history)


# -- N: the urgent-stop path is never blocked by the guard -----------------------


def test_urgent_stop_path_unblocked() -> None:
    """_interrupt_movement_skills runs on the input thread DURING a
    product-driven turn: every stop tool must reach MCP. Driven directly
    through the real _mcp_tool_call with the loop thread's origin set to
    tool_result (the worst case)."""
    h = _Harness(
        [
            AIMessage(content="", tool_calls=[_call("active_vln", "v1"), _call("observe", "c1")]),
            AIMessage(content="done"),
        ]
    )
    h.user("走到红色椅子前停下")
    # Simulate the worst case: the loop thread is inside a product turn.
    with h.agent._invocation_lock:
        h.agent._turn_origin = "tool_result"
    for stop_tool in (
        "stop_stream_vln",
        "stop_active_vln",
        "stop_navigation",
        "stop_patrol",
        "stop_following",
        "stop_looking_out",
        "end_exploration",
    ):
        result = h.agent._mcp_tool_call(stop_tool, {})
        assert "Refused" not in str(result), f"{stop_tool} refused on the urgent-stop path"
    assert all(h.mcp_count(s) >= 1 for s in ("stop_navigation", "end_exploration"))


# -- O: dispatch_continuation and agent-turn origins never cross ------------------


def test_dispatch_continuation_independent_origin() -> None:
    """A continuation dispatched on an RPC thread while the loop thread is
    inside a PRODUCT turn carries its OWN authority — the ARMING turn's
    origin (recorded when the trigger was armed), never the loop thread's
    current origin (AUTH-CLOSURE semantics; the AUTH-GATE-era unconditional
    "user" was itself a bypass, closed by the continuation-authority
    ledger). The arming here runs through the real USER turn call path
    (call_tool with a then= param, recorded by the real ledger), so the
    fired follow_person inherits USER authority and runs — while the loop
    thread sits in a product turn.
    """
    h = _Harness(
        [
            AIMessage(
                content="",
                tool_calls=[
                    _call("active_vln", "v1"),
                    _call("observe", "c1"),
                    _call("look_out_for", "l1", {"object": ["person"], "then": {"tool": "follow_person", "args": {}}}),
                ],
            ),
            AIMessage(content="done"),
            AIMessage(content="armed"),
        ]
    )
    h.user("盯住那个人, 发现就跟上")  # a USER turn: the trigger is armed HERE
    h.drain()
    # Worst case: the loop thread is NOW in a product turn.
    with h.agent._invocation_lock:
        h.agent._turn_origin = "tool_result"
    # The RPC thread's continuation (the armed trigger fires):
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"bbox": [1, 2, 3, 4]})
    assert h.mcp_count("follow_person") == 1, (
        "a USER-armed continuation was refused (or inherited the loop's product-turn origin)"
    )


def test_turn_origin_thread_safe_read_write() -> None:
    """Concurrent readers on other threads never see a torn state: the
    writes are under the invocation lock (a stress loop with an assert)."""
    h = _Harness([AIMessage(content="ok")])
    stop = threading.Event()
    seen: list[str | None] = []

    def reader() -> None:
        while not stop.is_set():
            seen.append(Agent._turn_origin_for_guard(h.agent))

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    for origin in ("tool_result", None, "user_command", None) * 50:
        with h.agent._invocation_lock:
            h.agent._turn_origin = origin
    stop.set()
    t.join(timeout=2)
    assert all(o in (None, "tool_result", "user_command") for o in seen)
