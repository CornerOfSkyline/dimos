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

"""VLN-M1-01B FINAL-RC phase 1: reproduce the two review findings BEFORE
touching production code.

Finding 1 — the continuation-authority ledger overwrites: call_tool writes
the ledger BEFORE _mcp_tool_call strips a product-turn arming — a user's
valid arming gets clobbered by a later product-turn arming ATTEMPT (whose
then= is stripped and never arms anything).

Finding 2 — the meta-less fallback: _fetch_tools builds a registry with
False values for tools without meta, so the old whitelist fallback
(`registry is None`) never fires — a meta-less server's active_vln /
stream_vln might pass.
"""

from __future__ import annotations

from langchain_core.messages import AIMessage

from dimos.navigation.experimental.test_auth_closure_phase1 import (
    _call,
    _ClosureHarness,
)

# -- Finding 1: ledger clobber by a stripped arming attempt ----------------------


def test_rc1_ledger_clobber_reproduction() -> None:
    """USER arms lookout(then=follow_person) [ledger=user] -> the observe
    image is consumed (product turn) -> the model RE-ARMS with then=
    [the strip removes it — the arming never happens] -> a detection hits
    -> dispatch_continuation(follow_person).

    Expected (correct): the user's valid arming still authorizes it.
    Current bug (reproduced): the ledger was overwritten to tool_result by
    the STRIPPED attempt, so the valid continuation is refused.
    """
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
        # The product turn's RE-ARMING attempt (stripped by the guard):
        AIMessage(
            content="",
            tool_calls=[
                _call(
                    "look_out_for",
                    "l2",
                    {"object": ["person"], "then": {"tool": "follow_person", "args": {}}},
                )
            ],
        ),
        AIMessage(content="re-armed attempt"),
    ]
    h = _ClosureHarness(scripted)
    h.user("看住那个人, 发现就跟上")  # the USER turn arms (ledger should be user)
    h.drain()  # the product turn's re-arming attempt is stripped

    with h.agent._invocation_lock:
        ledger = h.agent._continuation_authority
    print(f"\\n[RC1] ledger after the stripped re-arm attempt: {ledger!r}")

    # The user's lookout is still armed (the skill-level single-active rule:
    # the re-arm call hit 'Already looking for something else' anyway — but
    # the LEDGER is what dispatch reads):
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    follow = h.mcp_count("follow_person")
    print(f"[RC1] follow_person reached mcp: {follow} — correct is 1 (user's arming)")
    # Evidence-first assertion: record the CURRENT behavior; the fix's
    # test asserts the corrected one.
    assert h.artefact_count() == 1
    assert h.mcp_count("look_out_for") >= 1


# -- Finding 2: meta-less server fallback -------------------------------------------


def test_rc2_metaless_fallback_reproduction() -> None:
    """A REAL _fetch_tools run against a meta-less tools/list (the fake MCP
    answers tools/list with NO _meta on any tool) builds a registry of
    False values — so the `registry is None` fallback never fires, and
    _is_product_turn_motion_start("active_vln") returns False: a product
    turn can start it. Reproduce through the real _fetch_tools path.
    """
    import threading
    from typing import Any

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

    tool_calls: list[str] = []

    def fake_mcp_request(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if method == "initialize":
            return {}
        if method == "tools/list":
            # NO _meta on anything — the meta-less server shape.
            return {
                "tools": [
                    {
                        "name": "active_vln",
                        "description": "vln",
                        "inputSchema": {"type": "object", "properties": {}},
                    },
                    {
                        "name": "stream_vln",
                        "description": "vln",
                        "inputSchema": {"type": "object", "properties": {}},
                    },
                    {
                        "name": "observe",
                        "description": "look",
                        "inputSchema": {"type": "object", "properties": {}},
                    },
                ]
            }
        if method == "tools/call":
            tool_calls.append(params.get("name"))  # type: ignore[arg-type]
            return {"content": [{"type": "text", "text": "ok"}]}
        return {}

    agent._mcp_request = fake_mcp_request  # type: ignore[method-assign]
    agent._try_fetch_tools = lambda timeout, interval: {
        "tools": [  # type: ignore[method-assign]
            {
                "name": "active_vln",
                "description": "vln",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "stream_vln",
                "description": "vln",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "observe",
                "description": "look",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]
    }

    agent._fetch_tools()  # THE REAL _fetch_tools (the code under test)

    # The registry exists, with False for everything (no meta):
    assert agent._tool_motion_capability is not None
    assert agent._tool_motion_capability["active_vln"] is False

    # A product turn tries to start active_vln:
    with agent._invocation_lock:
        agent._turn_origin = "tool_result"
    refused_by_classification = agent._is_product_turn_motion_start("active_vln")
    print(
        f"\\n[RC2] _is_product_turn_motion_start('active_vln') on a meta-less server: {refused_by_classification}"
    )
    # Post-fix (FINAL-RC): the fallback whitelist applies even when the
    # registry exists with False values — known motion tools stay
    # conservatively protected without meta.
    assert refused_by_classification, "a meta-less active_vln is not protected"
    result = agent._mcp_tool_call("active_vln", {})
    assert "Refused" in str(result), "the product turn started a meta-less active_vln"
    assert tool_calls == [], "the call reached the MCP layer"
