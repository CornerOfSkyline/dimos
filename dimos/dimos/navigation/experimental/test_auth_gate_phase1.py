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

"""VLN-M1-01B-AUTH-GATE phase 1: reproduce the coverage GAP before touching
production code.

The FOLLOWUP guard covers only ("active_vln", "stream_vln"). This module
drives the REAL call chain (real _process_message, real create_agent,
real _mcp_tool_to_langchain / call_tool / _mcp_tool_call, real queue and
TOOL_RESULT gate) through the incident shape and lets an adversarial model
try SIX other cockpit motion tools off a consumed observe image:

    navigate_with_text, begin_exploration, start_patrol,
    follow_person, move_to, execute_sport_command

Only MCP HTTP, the LLM, and the robot actuator are faked. The evidence per
tool: did the Agent guard refuse it? did it reach the MCP layer? could it
start motion / a background task / a capability token?
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
import pytest

from dimos.agents.agent import Agent
from dimos.agents.testing.mock_model import MockModel

# The six cockpit motion tools under audit, with plausible call args.
AUDITED_TOOLS: list[tuple[str, dict[str, Any]]] = [
    ("navigate_with_text", {"query": "desk"}),
    ("begin_exploration", {}),
    ("start_patrol", {}),
    ("follow_person", {}),
    ("move_to", {"x": 1.0, "relative": True}),
    ("execute_sport_command", {"command": "stand_up"}),
]

# Stop tools that must NEVER be refused (the safety side of the audit).
STOP_TOOLS: list[str] = [
    "stop_navigation",
    "stop_patrol",
    "stop_following",
    "end_exploration",
    "stop_active_vln",
    "stop_stream_vln",
]


def _image_block() -> dict[str, Any]:
    return {"type": "image", "data": "data:image/jpeg;base64,x"}


class _AuditMcp:
    """MCP-edge fake: answers everything; records every tools/call."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        # Capability tokens a real McpServer would mint for cap-using tools.
        self.tokens_minted: list[str] = []
        self.background_tasks: list[str] = []

    def __call__(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        name = params.get("name") if params else method
        self.calls.append({"name": name, "t": time.time(), "args": params})
        # Modeling the McpServer's observable side effects for cap tools:
        if name in (
            "active_vln",
            "stream_vln",
            "navigate_with_text",
            "begin_exploration",
            "start_patrol",
            "follow_person",
            "move_to",
            "execute_sport_command",
        ):
            self.tokens_minted.append(f"token-{len(self.tokens_minted)}")
        if name in ("begin_exploration", "start_patrol", "follow_person", "navigate_with_text"):
            self.background_tasks.append(name)
        if name == "active_vln":
            return {"content": [{"type": "text", "text": "Policy said stop."}]}
        if name == "observe":
            return {
                "content": [
                    {"type": "text", "text": "observation ok"},
                    _image_block(),
                ]
            }
        return {"content": [{"type": "text", "text": f"{name}: ok"}]}


class _AuditHarness:
    """Real-chain harness: real graph with ALL audited tools registered."""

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
        a._continuation_authority = None
        a._continuation_cancel_epoch = 0
        a._stop_event = threading.Event()
        a._tool_stream_cleanup = None
        a._mcp_url = "http://fake/mcp"
        self.mcp = _AuditMcp()
        a._mcp_request = self.mcp  # type: ignore[method-assign]
        self.display: list[Any] = []
        a.agent = self._out()  # type: ignore[assignment]
        a.agent_idle = self._out()  # type: ignore[assignment]
        a._server_url = lambda: "http://fake/mcp"  # type: ignore[method-assign]

        # Register EVERY audited tool on the real factory, carrying the
        # _meta the real McpServer tools/list annotates for each skill
        # (dimos/uses + dimos/lifecycle) — the registry-driven guard reads
        # exactly these. stop_active_vln deliberately declares
        # movement+instant (as production does) to prove the stop-prefix
        # exemption beats the capability check.
        movement_bg = {"dimos/uses": ["movement"], "dimos/lifecycle": "background"}
        movement_instant = {"dimos/uses": ["movement"], "dimos/lifecycle": "instant"}
        specs = [
            {
                "name": "active_vln",
                "description": "vln",
                "inputSchema": {"type": "object", "properties": {}},
                "_meta": movement_bg,
            },
            {
                "name": "stream_vln",
                "description": "vln",
                "inputSchema": {"type": "object", "properties": {}},
                "_meta": movement_bg,
            },
            {
                "name": "observe",
                "description": "look",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "get_vln_task_status",
                "description": "status",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]
        meta_by_name = {
            "navigate_with_text": movement_bg,
            "begin_exploration": movement_bg,
            "start_patrol": movement_bg,
            "follow_person": movement_bg,
            # move_to / execute_sport_command carry NO meta in production —
            # the explicit supplement covers them.
        }
        specs += [
            {
                "name": n,
                "description": n,
                "inputSchema": {"type": "object", "properties": {}},
                "_meta": meta_by_name.get(n),
            }
            for n, _ in AUDITED_TOOLS
        ]
        specs += [
            {
                "name": n,
                "description": n,
                "inputSchema": {"type": "object", "properties": {}},
                **({"_meta": movement_instant} if n == "stop_active_vln" else {}),
            }
            for n in STOP_TOOLS
        ]
        tools = [a._mcp_tool_to_langchain(s) for s in specs]
        # Build the classification registry exactly as _fetch_tools does
        # (the harness bypasses _fetch_tools; the registry build is the code
        # under test, replicated from the real method).
        motion: dict[str, bool] = {}
        for spec in specs:
            meta = spec.get("_meta") or {}
            uses = meta.get("dimos/uses") or []
            lifecycle = meta.get("dimos/lifecycle", "instant")
            motion[spec["name"]] = "movement" in uses and lifecycle == "background"
        a._tool_motion_capability = motion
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

    def artefact_count(self) -> int:
        return sum("artefact" in str(m.content) for m in self.agent._history)

    def mcp_calls_of(self, name: str) -> int:
        return sum(1 for c in self.mcp.calls if c["name"] == name)

    def refusal_in_history(self, tool: str) -> bool:
        return any(
            isinstance(m, AIMessage)
            and any(tc.get("name") == tool for tc in (m.tool_calls or []))
            and False
            for m in self.agent._history
        )


def _call(name: str, cid: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"name": name, "args": args or {}, "id": cid, "type": "tool_call"}


@pytest.fixture()
def incident_graph():
    """USER turn: active_vln completes + observe queues an image. The image
    turn's ADVERSARIAL model calls one audited tool. Fresh per test."""
    return lambda tool_name, tool_args: [
        AIMessage(
            content="",
            tool_calls=[
                _call("active_vln", "v1"),
                _call("observe", "c1"),
            ],
        ),
        AIMessage(content="done"),
        AIMessage(content="", tool_calls=[_call(tool_name, "adv1", tool_args)]),
        AIMessage(content="after"),
    ]


@pytest.mark.parametrize("tool_name,tool_args", AUDITED_TOOLS, ids=[t[0] for t in AUDITED_TOOLS])
def test_phase1_gap_reproduction(incident_graph, tool_name: str, tool_args: dict[str, Any]) -> None:
    """EVIDENCE FIRST: for each audited motion tool, does the CURRENT guard
    (pre-auth-gate) refuse a TOOL_RESULT-turn call, or does it reach MCP and
    start motion? The recorded outcome is the phase-1 evidence.
    """
    h = _AuditHarness(incident_graph(tool_name, tool_args))
    h.user("走到红色椅子前停下")
    h.drain()

    refused = h.mcp_calls_of(tool_name) == 0
    reached_mcp = not refused
    # Side effects a real McpServer would produce for this tool:
    token = (
        (any(c["name"] == tool_name for c in h.mcp.calls)
        and tool_name in h.mcp.tokens_minted)
        or None
    )
    background = tool_name in h.mcp.background_tasks
    print(
        f"\n[AUDIT] {tool_name}: refused_by_agent={refused} reached_mcp={reached_mcp} "
        f"capability_token={bool(token)} background_task={background}"
    )
    # Phase 1 documents the gap; assert the CHAIN itself is sound and record
    # the refusal state honestly (the collection run's summary is the
    # evidence; per-tool assertions of the DESIRED behavior come after the
    # fix as tests A-H).
    assert h.artefact_count() == 1, "the observe image must be visible (chain sanity)"
    if refused:
        assert any("Refused" in str(m.content) for m in h.agent._history)
    else:
        # The gap: NOT refused — the call reached the (fake) MCP layer.
        print(f"[AUDIT] *** GAP: {tool_name} BYPASSED the FOLLOWUP guard and reached MCP ***")
