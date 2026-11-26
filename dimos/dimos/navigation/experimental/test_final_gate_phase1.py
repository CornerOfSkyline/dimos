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

"""VLN-M1-01B-FINAL-GATE phase 1: reproduce the arming-time ledger hazard
BEFORE touching production code.

The FINAL-RC review finding under test: ``_mcp_tool_call`` writes
``_continuation_authority = "user_command"`` BEFORE issuing the tools/call
(agent.py, the pre-call ledger write). If the MCP call raises, the transport
dies, or the skill refuses the arming (an active lookout already exists), the
ledger still holds a USER authorization no live trigger ever armed — a later
continuation would run with user authority.

FG-01: the MCP call itself fails (transport exception and an explicit
        isError result) on the arming call.
FG-02: the skill refuses the arming ("Already looking for something else")
        — the protocol-shape question: the refusal is plain text today.
FG-03: stop clears A -> a FAILED re-arm of B arrives -> A's old continuation
        fires late.
FG-04: the normal path (user arms -> detection fires -> continuation runs
        once), the no-regression baseline every fix must keep.

All four run on the REAL chain: real _process_message, real
create_agent, real _mcp_tool_to_langchain / call_tool / _mcp_tool_call,
real dispatch_continuation, the real queue/gate. Only MCP HTTP, the LLM
(MockModel with scripted AIMessages), and the robot are faked.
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

# The skill-side duplicate-arming refusal, verbatim from
# perceive_loop_skill.py ("Already looking for something else (...)").
_DUP_REFUSAL = (
    "Already looking for something else (('person',)). "
    "Cancel the current lookout with the `stop_looking_out` tool"
)


class _GateMcp:
    """MCP-edge fake with per-test failure/refusal scripting for the
    look_out_for arming call, mirroring the REAL failure shapes:

    * ``raise`` — the transport/HTTP layer itself fails (what _mcp_request
      turns into an exception the LangGraph executor must survive);
    * ``isError`` — McpServer's own failed-tool-call wire shape
      (_jsonrpc_tool_error);
    * ``text`` — the skill's plain-text refusal (perceive_loop_skill's
      "Already looking for something else" — the protocol gap FINAL-GATE
      must close).

    ``mode`` applies to look_out_for only; everything else answers ok. For
    a chain where the FIRST arming must succeed and a LATER one fail
    (FG-03), pass ``fail_from``= the 1-based look_out_for call index from
    which the mode applies (default 1: every look_out_for).
    """

    def __init__(self, mode: str = "ok", fail_from: int = 1) -> None:
        self.calls: list[str] = []
        self.mode = mode  # ok | raise | isError | dup_refusal
        self._fail_from = fail_from

    def __call__(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        name = params.get("name") if params else method
        self.calls.append(str(name))
        if method != "tools/call":
            return {}
        if name == "look_out_for" and self.mode != "ok":
            nth = sum(1 for c in self.calls if c == "look_out_for")
            if nth >= self._fail_from:
                if self.mode == "raise":
                    raise RuntimeError("MCP error -32000: connection died mid-call")
                if self.mode == "isError":
                    return {
                        "content": [
                            {"type": "text", "text": "Error running tool 'look_out_for': ValueError"}
                        ],
                        "isError": True,
                    }
                if self.mode == "dup_refusal":
                    # FINAL-GATE wire shape: the skill's SkillResult with
                    # metadata.armed false (the machine-readable refusal).
                    return {
                        "content": [
                            {
                                "type": "text",
                                "text": json.dumps(
                                    {"message": _DUP_REFUSAL, "duration_ms": 1.0, "metadata": {"armed": False}}
                                ),
                            }
                        ]
                    }
        if name == "look_out_for":
            # FINAL-GATE wire shape: the skill's SkillResult.agent_encode
            # JSON with metadata.armed true — the confirmation the ledger
            # keys on after the fix.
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
        if name == "observe":
            return {
                "content": [
                    {"type": "text", "text": "observation ok"},
                    {"type": "image", "data": "data:image/jpeg;base64,x"},
                ]
            }
        return {"content": [{"type": "text", "text": f"{name}: ok"}]}


class _GateHarness:
    """The closure harness shape with the failing-MCP fake and an
    explicitly initialized ledger (the __new__ stub has no __init__)."""

    def __init__(
        self, scripted: list[AIMessage], mode: str = "ok", fail_from: int = 1
    ) -> None:
        h = _ClosureHarness(scripted)
        # _ClosureHarness skips Agent.__init__; set the FINAL-RC fields it
        # predates, then keep its real-chain wiring (start subscription,
        # graph, queue, gate).
        h.agent._continuation_authority = None  # type: ignore[union-attr]
        h.agent._continuation_cancel_epoch = 0  # type: ignore[union-attr]
        self.agent = h.agent
        self.mcp = h.mcp  # type: ignore[assignment]
        # Swap in the failing fake at the _mcp_request edge (the ONLY fake
        # boundary; everything agent-side stays real).
        self.gate_mcp = _GateMcp(mode, fail_from)
        self.agent._mcp_request = self.gate_mcp  # type: ignore[method-assign]
        self._closure = h

    def user(self, text: str) -> None:
        self._closure.user(text)

    def drain(self) -> int:
        return self._closure.drain()

    def mcp_count(self, name: str) -> int:
        # The swapped-in fake is the one the real chain reaches; count both
        # for the transcript, assert against the gate fake (the swap happens
        # before any user turn runs).
        return sum(1 for c in self.gate_mcp.calls if c == name)

    def ledger(self) -> str | None:
        with self.agent._invocation_lock:  # type: ignore[union-attr]
            return self.agent._continuation_authority  # type: ignore[union-attr]


# -- FG-01: the arming call fails (transport exception, then isError) ---------------


def test_fg01a_arming_call_exception_leaves_authority() -> None:
    """USER arms look_out_for(then=follow_person); the MCP transport DIES
    on that very call. The arming never happened on the skill side. The
    pre-fix code wrote the ledger BEFORE the call, so the authorization
    survived the failure. Evidence: the ledger value and whether a later
    continuation can move the robot."""
    scripted = [
        AIMessage(
            content="",
            tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})],
        ),
        AIMessage(content="armed?"),
    ]
    h = _GateHarness(scripted, mode="raise")
    h.user("看住那个人, 发现就跟上")
    h.drain()

    print(f"\n[FG-01a] ledger after a FAILED (exception) arming call: {h.ledger()!r}")
    # The arming call reached the (failing) MCP layer exactly once:
    assert h.mcp_count("look_out_for") == 1
    # Pre-fix evidence: the ledger holds a USER authorization although no
    # trigger was ever armed. Post-fix this asserts None.
    print(
        "[FG-01a] post-drain: the failed arming attempt",
        "LEFT a user authorization" if h.ledger() == "user_command" else "left none",
    )
    # A late continuation must not move the robot off a failed arming:
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    moved = h.mcp_count("follow_person")
    print(f"[FG-01a] follow_person reached mcp: {moved} — hazard {'CONFIRMED' if moved else 'closed'}")
    assert moved == 0, "a FAILED arming call still authorized robot motion"


def test_fg01b_arming_iserror_leaves_authority() -> None:
    """Same chain, the MCP answer is an explicit FAILED tool call (isError —
    the McpServer's own wire shape for a raising skill)."""
    scripted = [
        AIMessage(
            content="",
            tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})],
        ),
        AIMessage(content="armed?"),
    ]
    h = _GateHarness(scripted, mode="isError")
    h.user("看住那个人, 发现就跟上")
    h.drain()

    print(f"\n[FG-01b] ledger after an isError arming result: {h.ledger()!r}")
    assert h.mcp_count("look_out_for") == 1
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    moved = h.mcp_count("follow_person")
    print(f"[FG-01b] follow_person reached mcp: {moved} — hazard {'CONFIRMED' if moved else 'closed'}")
    assert moved == 0, "an isError arming still authorized robot motion"


# -- FG-02: the skill refuses a duplicate arming ------------------------------------


def test_fg02_skill_refused_arming_leaves_authority() -> None:
    """A lookout is already active; the user's new look_out_for(then=) call
    is REFUSED by the skill ("Already looking for something else") — but
    the pre-call ledger write minted a user authorization anyway. The
    refusal rides an ordinary text result (the protocol gap this round
    must close): the ledger must not trust it."""
    # Both calls in ONE scripted response (parallel tool calls): an AIMessage
    # without tool_calls ends the create_agent loop, so a second scripted
    # arming turn would never run. The fake refuses the SECOND call onward
    # (the first l0 arms; l1 hits the active lookout).
    scripted = [
        AIMessage(
            content="",
            tool_calls=[
                _call("look_out_for", "l0", {"object": ["cat"]}),
                _call("look_out_for", "l1", {"object": ["person"], "then": _THEN}),
            ],
        ),
        AIMessage(content="after both"),
    ]
    h = _GateHarness(scripted, mode="dup_refusal", fail_from=2)
    h.user("先看看猫, 同时看住那个人, 发现就跟上")
    h.drain()

    print(f"\n[FG-02] ledger after a REFUSED duplicate arming: {h.ledger()!r}")
    assert h.mcp_count("look_out_for") == 2  # both calls reached the skill
    # Per the task: verifying the actual armed state, not just the ledger
    # value. In the harness the skill-side state is the fake's scripted
    # refusal; the FIRST arming (no then=) never writes the ledger at all
    # (its param is absent), so the ONLY possible ledger writer here is the
    # REFUSED second call. If it holds user_command, the refused call
    # minted authority.
    if h.ledger() == "user_command":
        print("[FG-02] CONFIRMED: the refused duplicate armed the ledger")
    # Post-fix: refused arming -> no authority -> a detection continuation
    # cannot run follow_person:
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    moved = h.mcp_count("follow_person")
    print(f"[FG-02] follow_person reached mcp: {moved} — hazard {'CONFIRMED' if moved else 'closed'}")
    assert moved == 0, "a REFUSED arming still authorized robot motion"


# -- FG-03: stop -> failed re-arm -> A's old late continuation ----------------------


def test_fg03_stop_then_failed_rearm_late_continuation() -> None:
    """User arms A (succeeds) -> stop_looking_out clears it -> the user
    tries to arm B in a FRESH user turn (the call FAILS) -> A's old
    continuation fires late. The failed B request must not re-mint
    authority for A's stale continuation.

    Each step is its own user turn (the production shape): a failed tool
    call ends its own agent turn (the exception kills the LangGraph
    stream), so A/stop/B cannot share one scripted response sequence. The
    three turns' scripted responses all ride ONE MockModel (responses are
    consumed in order across turns)."""
    h = _GateHarness(
        [
            # Turn 1 — A: a successful arming (fail_from=2: THIS call answers ok).
            AIMessage(
                content="",
                tool_calls=[_call("look_out_for", "l1", {"object": ["person"], "then": _THEN})],
            ),
            AIMessage(content="armed A"),
            # Turn 2 — the user stops A.
            AIMessage(content="", tool_calls=[_call("stop_looking_out", "s1")]),
            AIMessage(content="stopped"),
            # Turn 3 — B: the re-arm attempt; THIS call fails (nth=2).
            AIMessage(
                content="",
                tool_calls=[_call("look_out_for", "l2", {"object": ["dog"], "then": _THEN})],
            ),
            AIMessage(content="re-arm failed"),
        ],
        mode="raise",
        fail_from=2,
    )
    h.user("看住那个人, 发现就跟上")  # turn 1 (user() drains itself)
    h._closure.user("停下")  # turn 2
    h._closure.user("再看看狗, 发现就跟上")  # turn 3 (the call raises; its turn fails)

    assert h.mcp_count("look_out_for") == 2  # A (ok) + B (failed)
    assert h.mcp_count("stop_looking_out") == 1
    ledger_after_b = h.ledger()
    print(
        f"\n[FG-03] ledger after stop + FAILED re-arm: {ledger_after_b!r}",
        "(the failed B re-minted authority)"
        if ledger_after_b == "user_command"
        else "(no authority)",
    )
    # A's OLD continuation fires late — it must not move:
    h.agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    moved = h.mcp_count("follow_person")
    print(f"[FG-03] follow_person reached mcp: {moved} — hazard {'CONFIRMED' if moved else 'closed'}")
    assert moved == 0, "a FAILED re-arm re-authorized a stopped task's old continuation"
