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

"""VLN-M1-01B FINAL-RC acceptance tests T01-T10: the ledger lifecycle and
the meta-less fallback, closed and unregressed. All on the real chain
(real _process_message / create_agent / call_tool / _mcp_tool_call /
queue / gate, the REAL /human_input subscription; only MCP HTTP, the LLM,
and the robot faked).
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage

from dimos.navigation.experimental.test_auth_closure_phase1 import (
    _call,
    _ClosureHarness,
)

_THEN = {"tool": "follow_person", "args": {}}


def _user_armed_harness(scripted: list[AIMessage]) -> _ClosureHarness:
    return _ClosureHarness(scripted)


# -- T01: a user's valid arming survives a product-turn stripped attempt --------


def test_t01_user_arming_survives_stripped_attempt() -> None:
    scripted = [
        AIMessage(
            content="",
            tool_calls=[
                _call("active_vln", "v1"),
                _call("observe", "c1"),
                _call("look_out_for", "l1", {"object": ["person"], "then": _THEN}),
            ],
        ),
        AIMessage(content="done"),
        AIMessage(
            content="",
            tool_calls=[_call("look_out_for", "l2", {"object": ["person"], "then": _THEN})],
        ),
        AIMessage(content="attempt"),
    ]
    h = _user_armed_harness(scripted)
    h.user("看住那个人, 发现就跟上")
    h.drain()
    with h.agent._invocation_lock:
        assert h.agent._continuation_authority == "user_command"
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 1, (
        "the user's arming was clobbered by the stripped attempt"
    )


# -- T02: a FAILED re-arm does not clobber the existing authority ------------------


def test_t02_failed_rearm_no_clobber() -> None:
    scripted = [
        AIMessage(
            content="",
            tool_calls=[
                _call("active_vln", "v1"),
                _call("observe", "c1"),
                _call("look_out_for", "l1", {"object": ["person"], "then": _THEN}),
            ],
        ),
        AIMessage(content="done"),
        # A user-turn duplicate arming that the skill refuses (single
        # active lookout) — must not touch the ledger:
        AIMessage(
            content="",
            tool_calls=[_call("look_out_for", "l2", {"object": ["cat"], "then": _THEN})],
        ),
        AIMessage(content="dup attempt"),
    ]
    h = _user_armed_harness(scripted)
    h.user("看住那个人, 发现就跟上")
    h.drain()
    with h.agent._invocation_lock:
        assert h.agent._continuation_authority == "user_command"


# -- T03: after stop_looking_out, the old authorization is gone --------------------


def test_t03_stop_clears_authority() -> None:
    scripted = [
        AIMessage(
            content="",
            tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})],
        ),
        AIMessage(content="armed"),
    ]
    h = _user_armed_harness(scripted)
    h.user("看住那个人, 发现就跟上")
    with h.agent._invocation_lock:
        assert h.agent._continuation_authority == "user_command"
    # The user stops the lookout:
    stopped = h.agent._mcp_tool_call("stop_looking_out", {})
    assert "Refused" not in str(stopped)
    with h.agent._invocation_lock:
        assert h.agent._continuation_authority is None, "stop did not clear the authorization"
    # A late continuation has no authority -> motion refused:
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 0


# -- T04: re-arming after a completed detection gets a FRESH authority -----------


def test_t04_rearm_after_completion_fresh_authority() -> None:
    scripted = [
        AIMessage(
            content="",
            tool_calls=[
                _call("active_vln", "v1"),
                _call("observe", "c1"),
                _call("look_out_for", "l1", {"object": ["person"], "then": _THEN}),
            ],
        ),
        AIMessage(content="done"),
        AIMessage(content="consumed"),
    ]
    h = _user_armed_harness(scripted)
    h.user("看住那个人, 发现就跟上")
    h.drain()
    # The detection fires; the continuation consumes the authorization:
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 1
    with h.agent._invocation_lock:
        assert h.agent._continuation_authority is None, "the authorization must be one-shot"
    # An unrelated later continuation cannot reuse it:
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 1, "the spent authorization was reused"
    # Drain the queued continuation-result messages first (they are product
    # turns; the fresh USER arming must run on a clean queue).
    h.drain()
    # Re-arming on a fresh USER turn grants a fresh authorization:
    scripted2 = [
        AIMessage(
            content="", tool_calls=[_call("look_out_for", "l3", {"object": ["dog"], "then": _THEN})]
        ),
        AIMessage(content="armed again"),
    ]
    from langchain.agents import create_agent

    from dimos.agents.testing.mock_model import MockModel

    h.agent._state_graph = create_agent(
        model=MockModel(responses=scripted2),
        tools=[
            h.agent._mcp_tool_to_langchain(
                {
                    "name": "look_out_for",
                    "description": "lo",
                    "inputSchema": {"type": "object", "properties": {}},
                }
            )
        ],
        system_prompt="",
    )
    h.user("再看看狗, 发现就跟上")
    with h.agent._invocation_lock:
        assert h.agent._continuation_authority == "user_command", (
            "re-arming did not grant a fresh authority"
        )


# -- T05: an unauthorized continuation cannot start motion ------------------------


def test_t05_unauthorized_continuation_refused() -> None:
    h = _user_armed_harness([AIMessage(content="ok")])
    # No arming ever happened; a continuation arrives (external/spurious):
    h.agent.dispatch_continuation({"tool": "start_patrol", "args": {}}, {"label": "x"})
    assert h.mcp_count("start_patrol") == 0
    # And the direct path is refused too (the AUTH-GATE layer):
    with h.agent._invocation_lock:
        h.agent._turn_origin = "tool_result"
    result = h.agent._mcp_tool_call("start_patrol", {})
    assert "Refused" in str(result)


# -- T06/T07: the REAL _fetch_tools meta-less fallback for both VLN tools ----------


def _metaless_agent(tool: str) -> tuple[Any, list[str]]:
    import threading

    from dimos.agents.agent import Agent

    agent = Agent.__new__(Agent)
    agent.config = None  # type: ignore[assignment]
    agent._lock = threading.RLock()
    agent._invocation_lock = threading.Lock()
    agent._message_queue = __import__("queue").Queue()
    agent._history = []
    agent._tool_invocations = {}
    agent._turn_tool_calls = None
    agent._turn_opened_at = None
    agent._prev_turn_opened_at = None
    agent._turn_origin = None
    agent._tool_motion_capability = None
    agent._continuation_authority = None
    agent._continuation_cancel_epoch = 0
    agent._tool_registry = {}
    agent._agent_tools = None
    agent._http_client = None  # type: ignore[assignment]
    agent._seq_ids = None  # type: ignore[assignment]
    agent._mcp_url = "http://fake/mcp"
    agent._server_url = lambda: "http://fake/mcp"  # type: ignore[method-assign]
    calls: list[str] = []

    def fake_request(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "tools/call":
            calls.append(str(params.get("name")))
            return {"content": [{"type": "text", "text": "ran"}]}
        return {}

    agent._mcp_request = fake_request  # type: ignore[method-assign]
    agent._try_fetch_tools = lambda timeout, interval: {  # type: ignore[method-assign]
        "tools": [
            {"name": n, "description": n, "inputSchema": {"type": "object", "properties": {}}}
            for n in (tool, "observe")
        ]
    }
    agent._fetch_tools()  # the REAL path builds the False-valued registry
    return agent, calls


def test_t06_metaless_active_vln_refused() -> None:
    agent, calls = _metaless_agent("active_vln")
    with agent._invocation_lock:
        agent._turn_origin = "tool_result"
    result = agent._mcp_tool_call("active_vln", {})
    assert "Refused" in str(result)
    assert calls == []


def test_t07_metaless_stream_vln_refused() -> None:
    agent, calls = _metaless_agent("stream_vln")
    with agent._invocation_lock:
        agent._turn_origin = "tool_result"
    result = agent._mcp_tool_call("stream_vln", {})
    assert "Refused" in str(result)
    assert calls == []


# -- T08: a NEW movement background skill with VALID meta stays auto-protected ----


def test_t08_new_movement_skill_with_meta_protected() -> None:
    agent, calls = _metaless_agent("my_new_skill")
    # The new skill DECLARED its capability (a proper server answer):
    agent._tool_motion_capability["my_new_skill"] = True
    with agent._invocation_lock:
        agent._turn_origin = "tool_result"
    result = agent._mcp_tool_call("my_new_skill", {})
    assert "Refused" in str(result)
    assert calls == []


# -- T09: USER motion + urgent stops unregressed ------------------------------------


def test_t09_user_motion_and_stops_unregressed() -> None:
    scripted = [
        AIMessage(content="", tool_calls=[_call("move_to", "m1", {"x": 2, "relative": True})]),
        AIMessage(content="moved"),
    ]
    h = _user_armed_harness(scripted)
    h.user("前进2米")
    assert h.mcp_count("move_to") == 1
    with h.agent._invocation_lock:
        h.agent._turn_origin = "tool_result"
    assert "Refused" not in str(h.agent._mcp_tool_call("stop_navigation", {}))
    assert "Refused" not in str(h.agent._mcp_tool_call("stop_active_vln", {}))


# -- T10: observe images usable, no duplicate motion ---------------------------------


def test_t10_observe_usable_no_duplicate_motion() -> None:
    scripted = [
        AIMessage(
            content="",
            tool_calls=[_call("active_vln", "v1"), _call("observe", "c1")],
        ),
        AIMessage(content="done"),
        # The product turn tries to repeat the run off the image:
        AIMessage(content="", tool_calls=[_call("active_vln", "v2")]),
        AIMessage(content="after"),
    ]
    h = _user_armed_harness(scripted)
    h.user("走到红色椅子前停下")
    h.drain()
    assert h.artefact_count() == 1, "the observe image was lost"
    assert h.mcp_count("active_vln") == 1, "a duplicate run started off the image"
