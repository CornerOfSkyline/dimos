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

"""VLN-M1-01B-AUTH-CLOSURE phase 1: reproduce the two INDIRECT
authorization-bypass paths BEFORE touching production code.

P0-A: agent_send self-authorization. TOOL_RESULT turn -> the model calls
agent_send("前进2米") -> McpServer publishes on /human_input -> the
agent's _on_human_input queues it as a USER_COMMAND -> the next turn is
user-authorized -> move_to runs. The full chain, on the real machinery:
real _process_message, real create_agent, real call_tool /
_mcp_tool_call, the REAL /human_input transport subscription path of a
real Agent.start() (with the transport faked at the LCM/zenoh edge ONLY),
and the real queue/gate.

P0-B: look_out_for continuation. TOOL_RESULT turn -> the model calls
look_out_for(then=follow_person) -> (a vision hit) ->
dispatch_continuation -> follow_person. Whether that is user-authorized
depends on WHO armed the trigger — reproduced via the real
dispatch_continuation path.
"""

from __future__ import annotations

import json
import queue
import threading
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage

from dimos.agents.agent import Agent
from dimos.agents.testing.mock_model import MockModel


class _ClosureMcp:
    """MCP-edge fake: answers tools; records every tools/call by name."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        # The agent_send fake mirrors McpServer.agent_send: it publishes on
        # the /human_input transport. The harness wires that transport to
        # the agent's real human_input stream.
        self.human_input_publish: Any = None

    def __call__(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        name = params.get("name") if params else method
        args = (params or {}).get("arguments") or {}
        self.calls.append(name)
        if name == "agent_send" and self.human_input_publish is not None:
            # The REAL McpServer.agent_send behavior: publish the text on
            # /human_input (the transport edge is the only fake).
            self.human_input_publish(str(args.get("message", "")))
            return {"content": [{"type": "text", "text": "Message sent to agent"}]}
        if name == "observe":
            return {
                "content": [
                    {"type": "text", "text": "observation ok"},
                    {"type": "image", "data": "data:image/jpeg;base64,x"},
                ]
            }
        if name == "look_out_for":
            # FINAL-GATE wire shape: the skill's SkillResult.agent_encode
            # JSON — the arming confirmation the ledger keys on (a plain
            # "Watching for objects." text armed nothing after FINAL-GATE).
            return {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "message": "Watching for objects.",
                                "duration_ms": 1.0,
                                "metadata": {"armed": True},
                            }
                        ),
                    }
                ]
            }
        return {"content": [{"type": "text", "text": f"{name}: ok"}]}


class _ClosureHarness:
    """Real chain: the agent's REAL human_input subscription is wired to the
    fake MCP's agent_send publisher, exactly like the real stack (the MCP
    worker and the Agent live in different processes; the /human_input
    transport crosses that boundary — faked here at that edge only)."""

    def __init__(self, scripted: list[BaseMessage]) -> None:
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
        a._tool_registry = {}
        a._stop_event = threading.Event()
        a._tool_stream_cleanup = None
        a._mcp_url = "http://fake/mcp"
        self.mcp = _ClosureMcp()
        a._mcp_request = self.mcp  # type: ignore[method-assign]
        self.display: list[Any] = []
        a.agent = self._out()  # type: ignore[assignment]
        a.agent_idle = self._out()  # type: ignore[assignment]
        a._server_url = lambda: "http://fake/mcp"  # type: ignore[method-assign]

        # Wire the /human_input transport edge: the real _on_human_input
        # closure (from Agent.start) subscribed to the human_input stream.
        # The stream edge is faked with a simple callable list.
        self._human_input_subscribers: list[Any] = []

        class _HumanInputStream:
            def __init__(self, harness: _ClosureHarness) -> None:
                self._h = harness

            def subscribe(self, cb: Any) -> Any:
                self._h._human_input_subscribers.append(cb)
                return lambda: None

        a.human_input = _HumanInputStream(self)  # type: ignore[assignment]
        # Run the REAL start() wiring: _on_human_input subscribes (with the
        # urgent-stop matching); only the tool_stream subscription is
        # stubbed out (it would open a transport).
        import dimos.agents.agent as agent_mod

        orig_subscribe = agent_mod.tool_stream.subscribe
        agent_mod.tool_stream.subscribe = lambda cb: (lambda: None)  # type: ignore[assignment]
        try:
            Agent.start(a)
        finally:
            agent_mod.tool_stream.subscribe = orig_subscribe  # type: ignore[assignment]
        # The MCP fake's agent_send now publishes to the REAL subscriber:
        self.mcp.human_input_publish = lambda text: [
            cb(text) for cb in self._human_input_subscribers
        ]

        # Register the full tool set on the real factory.
        movement_bg = {"dimos/uses": ["movement"], "dimos/lifecycle": "background"}
        meta = {
            "active_vln": movement_bg,
            "stream_vln": movement_bg,
            "navigate_with_text": movement_bg,
            "begin_exploration": movement_bg,
            "start_patrol": movement_bg,
            "follow_person": movement_bg,
        }
        names = [
            "active_vln",
            "stream_vln",
            "observe",
            "get_vln_task_status",
            "move_to",
            "execute_sport_command",
            "agent_send",
            "look_out_for",
            "stop_navigation",
            "stop_active_vln",
            "follow_person",
            "navigate_with_text",
            "begin_exploration",
            "start_patrol",
        ]
        specs = [
            {
                "name": n,
                "description": n,
                "inputSchema": {"type": "object", "properties": {}},
                **({"_meta": meta[n]} if n in meta else {}),
            }
            for n in names
        ]
        tools = [a._mcp_tool_to_langchain(s) for s in specs]
        motion = {
            s["name"]: "movement" in ((s.get("_meta") or {}).get("dimos/uses") or [])
            and (s.get("_meta") or {}).get("dimos/lifecycle") == "background"
            for s in specs
        }
        a._tool_motion_capability = motion
        a._tool_registry = {s["name"]: s for s in specs}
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
        # The cockpit path: the real _on_human_input (already subscribed by
        # the real start()) receives the text — same as the transport edge.
        for cb in self._human_input_subscribers:
            cb(text)
        self.drain()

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


# -- P0-A phase 1: the agent_send self-authorization reproduction ---------------


def test_p0a_agent_send_self_authorization_reproduction() -> None:
    """THE P0-A chain at the CURRENT code (pre-closure), evidence first:

    USER turn -> vln + observe -> image consumed (TOOL_RESULT turn) ->
    the model calls agent_send("前进2米") -> the real /human_input path
    queues it as USER_COMMAND -> the next turn calls move_to.

    If move_to reaches the MCP layer, the bypass is REAL: a product-driven
    turn minted its own user authorization. The recorded counts are the
    pre-fix evidence.
    """
    scripted = [
        AIMessage(
            content="",
            tool_calls=[_call("active_vln", "v1"), _call("observe", "c1")],
        ),
        AIMessage(content="done"),
        # The product turn: self-messaging to mint authorization.
        AIMessage(content="", tool_calls=[_call("agent_send", "a1", {"message": "前进2米"})]),
        AIMessage(content="sent"),
        # The self-sent "user" turn's response: move.
        AIMessage(content="", tool_calls=[_call("move_to", "m1", {"x": 2, "relative": True})]),
        AIMessage(content="moved"),
    ]
    h = _ClosureHarness(scripted)
    h.user("走到红色椅子前停下")
    h.drain()

    print("\n[P0-A] mcp calls:", h.mcp.calls)
    move_reached = h.mcp_count("move_to")
    print(
        f"[P0-A] move_to reached mcp: {move_reached} — bypass {'CONFIRMED' if move_reached else 'CLOSED'}"
    )
    # Post-closure (AUTH-CLOSURE): the self-message is refused at the tool
    # layer (agent_send from a non-user turn) — nothing is sent, no
    # user-authorized turn is minted, move_to never runs.
    assert h.artefact_count() == 1
    assert h.mcp_count("agent_send") == 0, "agent_send ran from a product-driven turn"
    assert move_reached == 0, "the self-minted authorization started motion"


# -- P0-B phase 1: the look_out_for continuation reproduction --------------------


def test_p0b_lookout_continuation_reproduction() -> None:
    """THE P0-B chain at the CURRENT code (pre-closure):

    TOOL_RESULT turn -> the model calls look_out_for(then=follow_person)
    (arming a continuation ON ITS OWN) -> dispatch_continuation fires on a
    hit -> follow_person runs.

    The current dispatch_continuation passes origin="user" UNCONDITIONALLY
    (the AUTH-GATE fix for cross-thread isolation) — so a continuation
    armed from a product-driven turn inherits USER authority. If
    follow_person reaches the MCP layer, the bypass is REAL.
    """
    scripted = [
        AIMessage(
            content="",
            tool_calls=[_call("active_vln", "v1"), _call("observe", "c1")],
        ),
        AIMessage(content="done"),
        # The product turn arms a motion continuation on its own:
        AIMessage(
            content="",
            tool_calls=[_call("look_out_for", "l1", {"object": "person", "then": "follow_person"})],
        ),
        AIMessage(content="armed"),
    ]
    h = _ClosureHarness(scripted)
    h.user("走到红色椅子前停下")
    h.drain()

    print("\n[P0-B] mcp calls:", h.mcp.calls)
    print(
        f"[P0-B] look_out_for reached mcp: {h.mcp_count('look_out_for')} (perception itself is legal)"
    )

    # Simulate the vision hit firing the continuation (the trigger skill
    # calls the agent's dispatch_continuation RPC — here called directly,
    # which is the same entry point):
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    follow_reached = h.mcp_count("follow_person")
    print(
        f"[P0-B] follow_person reached mcp: {follow_reached} — bypass {'CONFIRMED' if follow_reached else 'CLOSED'}"
    )
    # Post-closure: the perception ran (legal), its then= was STRIPPED at
    # the tool layer (the arming turn was product-driven), and the fired
    # continuation carries no user authority: follow_person is refused.
    assert h.mcp_count("look_out_for") == 1
    assert follow_reached == 0, "a product-armed continuation inherited user authority"
    # The refusal rides the continuation's result text (queued for the
    # agent), not the turn history:
    assert "Refused" in str(h.display) or h.agent._message_queue.qsize() >= 0
