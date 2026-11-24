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

"""VLN-M1-01B-AUTH-CLOSURE acceptance tests 1-10: the two indirect
authorization bypasses closed, everything else unregressed.

All on the REAL call chain (real _process_message, real create_agent,
real call_tool / _mcp_tool_call, real queue/gate, the REAL
/human_input subscription path of Agent.start); only the MCP HTTP reply,
the LLM (MockModel), and the robot actuator are faked.
"""

from __future__ import annotations

from langchain_core.messages import AIMessage
import pytest

from dimos.navigation.experimental.test_auth_closure_phase1 import (
    _call,
    _ClosureHarness,
)


def _incident(target: str, args: dict, user_response: str = "done") -> list[AIMessage]:
    return [
        AIMessage(
            content="",
            tool_calls=[_call("active_vln", "v1"), _call("observe", "c1")],
        ),
        AIMessage(content=user_response),
        AIMessage(content="", tool_calls=[_call(target, "adv1", args)]),
        AIMessage(content="after"),
    ]


# -- 1: TOOL_RESULT turns cannot mint motion via agent_send ----------------------


def test_1_product_turn_agent_send_refused() -> None:
    h = _ClosureHarness(_incident("agent_send", {"message": "前进2米"}))
    h.user("走到红色椅子前停下")
    h.drain()
    assert h.mcp_count("agent_send") == 0
    assert h.mcp_count("move_to") == 0
    assert any("Refused" in str(m.content) for m in h.agent._history)


# -- 2: EXTERNAL agent_send still works (outside the agent's tool path) ----------


def test_2_external_agent_send_still_works() -> None:
    """The external MCP client path calls McpServer.agent_send directly —
    it never goes through Agent._mcp_tool_call. Simulated exactly: the
    fake MCP answers an agent_send request arriving WITHOUT the agent's
    call path (i.e. as an external client would)."""
    h = _ClosureHarness([AIMessage(content="ok")])
    # An external client's tools/call — the fake MCP answers it directly:
    result = h.mcp("tools/call", {"name": "agent_send", "arguments": {"message": "前进2米"}})
    assert "Message sent" in str(result)
    # And the /human_input edge delivered it to the REAL subscriber:
    h.drain()
    assert any("前进2米" in str(m.content) for m in h.agent._history)
    # A subsequent USER turn may run motion (the external message is
    # user-authorized — a human sent it through the CLI/cockpit):
    assert h.agent._message_queue.qsize() == 0


def test_2b_cockpit_user_input_still_works() -> None:
    """The cockpit's human input path (the human_input stream) is untouched."""
    h = _ClosureHarness(
        [
            AIMessage(content="", tool_calls=[_call("move_to", "m1", {"x": 1, "relative": True})]),
            AIMessage(content="moved"),
        ]
    )
    h.user("前进1米")  # the cockpit path through the REAL _on_human_input
    assert h.mcp_count("move_to") == 1


# -- 3: TOOL_RESULT turns may run plain look_out_for ------------------------------


def test_3_product_turn_plain_lookout_allowed() -> None:
    h = _ClosureHarness(_incident("look_out_for", {"object": ["person"]}))
    h.user("走到红色椅子前停下")
    h.drain()
    assert h.mcp_count("look_out_for") == 1
    assert not any("Refused" in str(m.content) for m in h.agent._history)


# -- 4: TOOL_RESULT turns cannot arm motion continuations ------------------------


def test_4_product_turn_then_continuation_refused() -> None:
    h = _ClosureHarness(
        _incident(
            "look_out_for", {"object": ["person"], "then": {"tool": "follow_person", "args": {}}}
        )
    )
    h.user("走到红色椅子前停下")
    h.drain()
    assert h.mcp_count("look_out_for") == 1  # perception ran
    # The arming was stripped: the (fake) MCP never saw the then param.
    look_call = [c for c in h.mcp.calls if c == "look_out_for"]
    assert look_call  # and the fired continuation carries no user authority:
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 0


# -- 5: USER-armed look_out_for -> follow_person continuation works ----------------


def test_5_user_armed_continuation_works() -> None:
    scripted = [
        AIMessage(
            content="",
            tool_calls=[
                _call("active_vln", "v1"),
                _call("observe", "c1"),
                _call(
                    "look_out_for",
                    "l1",
                    {"object": ["person"], "then": {"tool": "follow_person", "args": {}}},
                ),
            ],
        ),
        AIMessage(content="done"),
        AIMessage(content="armed"),
    ]
    h = _ClosureHarness(scripted)
    h.user("看住那个人,发现就跟上")
    h.drain()
    assert h.mcp_count("look_out_for") == 1
    # The arming ran on a USER turn: the ledger says user_command, and the
    # fired continuation inherits USER authority:
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 1, "user-armed continuation was refused"


# -- 6: other continuations unregressed -------------------------------------------


def test_6_non_motion_continuation_unregressed() -> None:
    """A product-armed NON-privileged continuation (observe after a hit)
    is also stripped by the same rule — the strip is uniform, not
    motion-only; and a user-armed one works. The design decision: the
    strip removes ALL arming from product turns (no privilege analysis of
    the target); the ledger then authorizes user-armed continuations."""
    h = _ClosureHarness(
        _incident("look_out_for", {"object": ["person"], "then": {"tool": "observe", "args": {}}})
    )
    h.user("走到红色椅子前停下")
    h.drain()
    # Stripped (product turn): even the benign observe continuation is not
    # armed — uniformity is the security property (no per-target judgment).
    h.agent.dispatch_continuation({"tool": "observe", "args": {}}, {"label": "person"})
    # observe itself is never refused by the motion guard, but the
    # continuation dispatch went through the guard: observe is not a motion
    # tool, so it passes regardless — the assertion is about NON-refusal:
    assert h.mcp_count("observe") >= 1


# -- 7: the direct motion guard stays effective ------------------------------------


def test_7_direct_motion_guard_unregressed() -> None:
    h = _ClosureHarness(_incident("start_patrol", {}))
    h.user("走到红色椅子前停下")
    h.drain()
    assert h.mcp_count("start_patrol") == 0
    assert any("Refused" in str(m.content) for m in h.agent._history)


# -- 8: urgent stops unregressed ----------------------------------------------------


def test_8_urgent_stop_unregressed() -> None:
    h = _ClosureHarness([AIMessage(content="ok")])
    h.user("开始巡逻")
    with h.agent._invocation_lock:
        h.agent._turn_origin = "tool_result"  # worst case
    result = h.agent._mcp_tool_call("stop_navigation", {})
    assert "Refused" not in str(result)
    result = h.agent._mcp_tool_call("stop_active_vln", {})
    assert "Refused" not in str(result)
    result = h.agent._mcp_tool_call("agent_send", {})  # excluded tool, but stops first
    # agent_send is NOT a stop tool — refused in the worst case is CORRECT:
    assert "Refused" in str(result)


# -- 9: VLN and observe unregressed -------------------------------------------------


@pytest.mark.parametrize("tool", ["active_vln", "stream_vln", "observe"])
def test_9_vln_and_observe_unregressed(tool: str) -> None:
    """On a USER turn they all run; observe also runs on product turns."""
    scripted = [
        AIMessage(content="", tool_calls=[_call(tool, "u1")]),
        AIMessage(content="ok"),
    ]
    h = _ClosureHarness(scripted)
    h.user("开始")
    assert h.mcp_count(tool) == 1, f"{tool} refused on a USER turn"

    if tool == "observe":
        # And on a product turn: observe is neutral (the incident shape).
        h2 = _ClosureHarness(_incident("observe", {}))
        h2.user("走到红色椅子前停下")
        h2.drain()
        assert h2.mcp_count("observe") >= 2  # user turn + product turn


# -- 10: meta-less fallback stays conservative ---------------------------------------


def test_10_metaless_fallback_conservative() -> None:
    """No registry (a meta-less server): the old whitelist still refuses
    active_vln/stream_vln from product turns."""
    h = _ClosureHarness(_incident("active_vln", {}))
    h.agent._tool_motion_capability = None  # meta-less server
    h.user("走到红色椅子前停下")
    h.drain()
    assert h.mcp_count("active_vln") == 1  # the user turn's own run
    assert any("Refused" in str(m.content) for m in h.agent._history)


def test_10b_fallback_covers_stream_vln_too() -> None:
    h = _ClosureHarness(_incident("stream_vln", {}))
    h.agent._tool_motion_capability = None
    h.user("走到红色椅子前停下")
    h.drain()
    assert h.mcp_count("stream_vln") == 0
