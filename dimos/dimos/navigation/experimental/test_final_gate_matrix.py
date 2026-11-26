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

"""VLN-M1-01B FINAL-GATE acceptance matrix FG-01..FG-04: the
arming-commitment ordering, closed and unregressed. All on the REAL chain
(real _process_message / create_agent / call_tool / _mcp_tool_call /
dispatch_continuation, the REAL /human_input subscription path; only MCP
HTTP, the LLM, and the robot faked).
"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import AIMessage

from dimos.navigation.experimental.test_auth_closure_phase1 import (
    _call,
    _ClosureHarness,
)

_THEN = {"tool": "follow_person", "args": {}}

# The REAL wire shapes the arming skill now returns (perceive_loop_skill's
# SkillResult.agent_encode, carried by McpServer as tools/call content).
_ARMED_OK = json.dumps(
    {"message": "Started looking for ['person'].", "duration_ms": 1.0, "metadata": {"armed": True}}
)
_DUP_REFUSED = json.dumps(
    {
        "message": "Already looking for something else (('person',)). "
        "Cancel the current lookout with the `stop_looking_out` tool",
        "duration_ms": 1.0,
        "metadata": {"armed": False},
    }
)


class _GateMatrixMcp:
    """MCP-edge fake with per-call scripted answers (the REAL failure and
    refusal wire shapes). ``script`` maps the Nth look_out_for call (1-based)
    to an answer kind: ok | raise | isError | refuse | legacy."""

    def __init__(self, script: dict[int, str]) -> None:
        self.calls: list[str] = []
        self._script = script

    def __call__(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        name = params.get("name") if params else method
        self.calls.append(str(name))
        if method != "tools/call":
            return {}
        if name == "look_out_for":
            nth = sum(1 for c in self.calls if c == "look_out_for")
            kind = self._script.get(nth, "ok")
            if kind == "raise":
                raise RuntimeError("MCP error -32000: connection died mid-call")
            if kind == "isError":
                return {
                    "content": [{"type": "text", "text": "Error running tool 'look_out_for': ValueError"}],
                    "isError": True,
                }
            if kind == "refuse":
                return {"content": [{"type": "text", "text": _DUP_REFUSED}]}
            if kind == "legacy":
                # A skill without SkillResult: plain text, no structure.
                return {"content": [{"type": "text", "text": "Watching for objects."}]}
            return {"content": [{"type": "text", "text": _ARMED_OK}]}
        if name == "observe":
            return {
                "content": [
                    {"type": "text", "text": "observation ok"},
                    {"type": "image", "data": "data:image/jpeg;base64,x"},
                ]
            }
        return {"content": [{"type": "text", "text": f"{name}: ok"}]}


class _GateMatrixHarness:
    """The closure harness shape with the scripted-MCP fake."""

    def __init__(self, scripted: list[AIMessage], script: dict[int, str]) -> None:
        h = _ClosureHarness(scripted)
        h.agent._continuation_authority = None  # type: ignore[union-attr]
        h.agent._continuation_cancel_epoch = 0  # type: ignore[union-attr]
        self.agent = h.agent
        self.mcp = _GateMatrixMcp(script)
        self.agent._mcp_request = self.mcp  # type: ignore[method-assign]
        self._closure = h

    def user(self, text: str) -> None:
        self._closure.user(text)

    def drain(self) -> int:
        return self._closure.drain()

    def mcp_count(self, name: str) -> int:
        return sum(1 for c in self.mcp.calls if c == name)

    def ledger(self) -> str | None:
        with self.agent._invocation_lock:  # type: ignore[union-attr]
            return self.agent._continuation_authority  # type: ignore[union-attr]


# -- FG-01: the arming call fails (exception and isError) ----------------------


def test_fg01_arming_failure_mints_no_authority() -> None:
    """Both failure shapes of the arming call — a transport exception and
    an explicit isError result — leave no authority; a later continuation
    cannot move the robot. The reproduction log (phase1_reproduction.log)
    records the PRE-fix behavior: the ledger held 'user_command' and
    follow_person reached mcp=1 in both shapes."""
    for kind in ("raise", "isError"):
        h = _GateMatrixHarness(
            [
                AIMessage(
                    content="",
                    tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})],
                ),
                AIMessage(content="armed?"),
            ],
            script={1: kind},
        )
        h.user("看住那个人, 发现就跟上")
        assert h.mcp_count("look_out_for") == 1
        assert h.ledger() is None, f"{kind} arming left authority in the ledger"
        h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
        assert h.mcp_count("follow_person") == 0, f"{kind} arming still authorized motion"


# -- FG-02: the skill refuses a duplicate arming ---------------------------------


def test_fg02_refused_arming_mints_no_authority() -> None:
    """A lookout is already active; the skill REFUSES the new armed
    request (SkillResult metadata.armed false — the machine-readable
    refusal). No new authorization exists; the actual armed state belongs
    to the FIRST (un-armed-permission) lookout; a detection continuation
    cannot run follow_person."""
    h = _GateMatrixHarness(
        [
            AIMessage(
                content="",
                tool_calls=[
                    _call("look_out_for", "l0", {"object": ["cat"]}),
                    _call("look_out_for", "l1", {"object": ["person"], "then": _THEN}),
                ],
            ),
            AIMessage(content="after both"),
        ],
        script={1: "ok", 2: "refuse"},
    )
    h.user("先看看猫, 同时看住那个人, 发现就跟上")
    h.drain()
    assert h.mcp_count("look_out_for") == 2  # both calls reached the skill
    # The refused request minted nothing; the first (plain) call carries no
    # then= and never writes the ledger either way:
    assert h.ledger() is None, "a REFUSED duplicate arming minted authority"
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 0, "a REFUSED arming still authorized motion"


# -- FG-03: stop -> failed re-arm -> A's old late continuation ------------------


def test_fg03_stop_failed_rearm_stale_continuation_refused() -> None:
    """User arms A (ok) -> stops it -> re-arms B in a fresh user turn and
    THAT call fails -> A's old continuation fires late: no authority. The
    reproduction log records the PRE-fix behavior: the failed B re-minted
    'user_command' and follow_person reached mcp=1."""
    h = _GateMatrixHarness(
        [
            # Turn 1 — A (succeeds; its SkillResult confirms armed).
            AIMessage(
                content="",
                tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})],
            ),
            AIMessage(content="armed A"),
            # Turn 2 — the stop.
            AIMessage(content="", tool_calls=[_call("stop_looking_out", "s1")]),
            AIMessage(content="stopped"),
            # Turn 3 — B (fails: the 2nd look_out_for call raises).
            AIMessage(
                content="",
                tool_calls=[_call("look_out_for", "l2", {"object": ["dog"], "then": _THEN})],
            ),
            AIMessage(content="re-arm failed"),
        ],
        script={1: "ok", 2: "raise"},
    )
    h.user("看住那个人, 发现就跟上")  # turn 1
    assert h.ledger() == "user_command"  # A genuinely armed (confirmed)
    h._closure.user("停下")  # turn 2
    assert h.ledger() is None  # the stop cleared A's authority
    h._closure.user("再看看狗, 发现就跟上")  # turn 3 (the call raises)
    assert h.mcp_count("look_out_for") == 2  # A (ok) + B (failed)
    assert h.ledger() is None, "the FAILED re-arm re-minted authority"
    # A's OLD continuation fires late — it must not move:
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 0, "a FAILED re-arm re-authorized a stale continuation"


# -- FG-04: the normal path unregressed -----------------------------------------


def test_fg04_normal_path_user_armed_continuation_once() -> None:
    """User arms (skill confirms) -> the detection fires -> follow_person
    runs EXACTLY ONCE -> the authorization is consumed (ledger None) -> a
    fresh user re-arm grants a fresh authorization -> an urgent stop still
    works."""
    h = _GateMatrixHarness(
        [
            AIMessage(
                content="",
                tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})],
            ),
            AIMessage(content="armed"),
        ],
        script={1: "ok"},
    )
    h.user("看住那个人, 发现就跟上")
    assert h.ledger() == "user_command"  # the confirmed arming armed
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 1, "the user-armed continuation was refused"
    with h.agent._invocation_lock:
        assert h.agent._continuation_authority is None, "authority must be one-shot"
    # An unrelated later continuation cannot reuse the spent authorization:
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 1

    # A fresh USER re-arm (2nd look_out_for call, ok) grants a fresh one.
    # The MockModel is shared and sequential across turns (the FINAL-RC T04
    # lesson): rebuild the graph with a fresh script so the re-arm turn gets
    # its own armed response instead of replaying the spent one.
    h.drain()  # the continuation's queued result message runs first
    from langchain.agents import create_agent

    from dimos.agents.testing.mock_model import MockModel

    h.agent._state_graph = create_agent(
        model=MockModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[_call("look_out_for", "l3", {"object": ["dog"], "then": _THEN})],
                ),
                AIMessage(content="re-armed"),
            ]
        ),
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
    h._closure.user("再看看狗, 发现就跟上")  # a fresh user turn
    assert h.mcp_count("look_out_for") == 2  # A + the fresh re-arm
    assert h.ledger() == "user_command", "re-arm did not grant a fresh authority"
    # The urgent-stop tools stay callable from any turn (stop prefix exempt):
    with h.agent._invocation_lock:
        h.agent._turn_origin = "tool_result"
    assert "Refused" not in str(h.agent._mcp_tool_call("stop_looking_out", {}))
    assert "Refused" not in str(h.agent._mcp_tool_call("stop_active_vln", {}))


# -- T05: a late/stale confirmation cannot re-arm after a stop -----------------


def test_t05_stale_confirmation_after_stop_cannot_rearm() -> None:
    """Task §3.4: a stale confirmation arriving after the stop must not
    restore the authorization. Shape: the arming call's answer is REFUSED
    (metadata.armed false) — even a late-arriving positive-shaped answer to
    a REFUSED call is out of scope of this branch; here the REFUSED
    answer itself is the stale artifact. The stop already cleared A; the
    refused B confirms nothing; the ledger stays empty."""
    h = _GateMatrixHarness(
        [
            # Turn 1 — A arms and is confirmed.
            AIMessage(
                content="",
                tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})],
            ),
            AIMessage(content="armed A"),
            # Turn 2 — the stop.
            AIMessage(content="", tool_calls=[_call("stop_looking_out", "s1")]),
            AIMessage(content="stopped"),
            # Turn 3 — B is REFUSED by the skill (duplicate; the stale shape).
            AIMessage(
                content="",
                tool_calls=[_call("look_out_for", "l2", {"object": ["dog"], "then": _THEN})],
            ),
            AIMessage(content="refused B"),
        ],
        script={1: "ok", 2: "refuse"},
    )
    h.user("看住那个人, 发现就跟上")
    h._closure.user("停下")
    h._closure.user("再看看狗, 发现就跟上")
    assert h.mcp_count("look_out_for") == 2
    assert h.ledger() is None, "the stale/refused confirmation re-armed after the stop"
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 0


# -- T06: a legacy (unstructured) skill answer arms nothing ---------------------


def test_t06_legacy_unstructured_arming_answer_arms_nothing() -> None:
    """A third-party or legacy skill that answers plain text (no
    SkillResult metadata) cannot mint authority: the ledger keys on a
    POSITIVE structured confirmation only (fail-safe conservative)."""
    h = _GateMatrixHarness(
        [
            AIMessage(
                content="",
                tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})],
            ),
            AIMessage(content="armed?"),
        ],
        script={1: "legacy"},
    )
    h.user("看住那个人, 发现就跟上")
    assert h.mcp_count("look_out_for") == 1
    assert h.ledger() is None, "a legacy unstructured answer minted authority"
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert h.mcp_count("follow_person") == 0
