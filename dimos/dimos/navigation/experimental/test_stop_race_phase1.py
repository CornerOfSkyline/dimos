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

"""VLN-M1-01B-STOP-RACE phase 1: the stop-vs-confirmed-arming race,
reproduced deterministically BEFORE touching production code.

The production interleaving (both threads real, only the MCP HTTP faked):

* Thread A (the LangGraph executor inside a USER turn, _turn_origin
  "user_command"): ``look_out_for(then=follow_person)`` — the tools/call
  blocks in the (faked) server before answering ``armed: true``.
* Thread B (the human-input thread's urgent stop, _interrupt_movement_skills
  shape): ``stop_looking_out`` — the FINAL-RC stop-clear wipes the ledger.
* Thread A's blocked answer then returns ``armed: true`` — the FINAL-GATE
  post-call confirmed write mints ``user_command`` AGAIN, after the stop.

Synchronization is deterministic (threading.Event only; no sleeps): the
fake MCP signals that the arming request is in flight, the test stops,
then releases the answer.

SR-01 is the race itself (asserts the CLOSED state; the PRE-fix run's
failing log is the reproduction evidence — see artifacts). SR-02 is the
normal arming + continuation baseline that must stay untouched.
"""

from __future__ import annotations

import json
import queue
import threading
from typing import Any

from dimos.agents.agent import Agent

_THEN = {"tool": "follow_person", "args": {}}

# The REAL wire shapes (perceive_loop_skill's SkillResult.agent_encode,
# carried by McpServer as tools/call content — unchanged by this round).
_ARMED_TRUE = json.dumps(
    {"message": "Started looking for ['person'].", "duration_ms": 1.0, "metadata": {"armed": True}}
)
_STOPPED = json.dumps({"message": "Stopped looking out.", "duration_ms": 1.0, "metadata": {"stopped": True}})


class _BlockingMcp:
    """MCP-edge fake with a CONTROLLABLE in-flight arming answer:

    * ``look_out_for`` signals ``armed_entered`` (the request is in flight),
      blocks on ``armed_release`` (the server answer is pending), then
      answers the REAL confirmed-arming wire shape (armed true).
    * ``stop_looking_out`` answers immediately (the FINAL-GATE stop path).
    * Everything else answers ok. Every tools/call name is recorded.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.armed_entered = threading.Event()
        self.armed_release = threading.Event()

    def __call__(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        name = params.get("name") if params else method
        self.calls.append(str(name))
        if method != "tools/call":
            return {}
        if name == "look_out_for":
            self.armed_entered.set()
            self.armed_release.wait(timeout=30.0)
            return {"content": [{"type": "text", "text": _ARMED_TRUE}]}
        if name == "stop_looking_out":
            return {"content": [{"type": "text", "text": _STOPPED}]}
        return {"content": [{"type": "text", "text": f"{name}: ok"}]}


def _race_agent(mcp: _BlockingMcp) -> Agent:
    """A real-method Agent stub: the REAL _mcp_tool_call, ledger, motion
    guard, and dispatch_continuation run; only the MCP HTTP edge (and the
    LLM/robot, not in this chain) are faked. __new__ skips __init__, so
    every field _mcp_tool_call/dispatch_continuation touch is set here."""
    agent = Agent.__new__(Agent)
    agent.config = None  # type: ignore[assignment]
    agent._lock = threading.RLock()
    agent._invocation_lock = threading.Lock()
    agent._message_queue = queue.Queue()
    agent._history = []
    agent._tool_invocations = {}
    agent._turn_tool_calls = None
    agent._turn_opened_at = None
    agent._prev_turn_opened_at = None
    agent._turn_origin = None
    agent._tool_motion_capability = {
        # the cockpit registry shape: the VLN motion starters declare
        # CAP_MOVEMENT+background; the perception tools do not.
        "active_vln": True,
        "stream_vln": True,
        "follow_person": True,
        "start_patrol": True,
        "look_out_for": False,
        "observe": False,
        "stop_looking_out": False,
    }
    agent._continuation_authority = None
    agent._continuation_cancel_epoch = 0
    agent._tool_registry = {
        n: {"name": n, "description": n, "inputSchema": {"type": "object", "properties": {}}}
        for n in ("look_out_for", "follow_person", "stop_looking_out", "active_vln", "observe")
    }
    agent._agent_tools = None
    agent._http_client = None  # type: ignore[assignment]
    agent._seq_ids = None  # type: ignore[assignment]
    agent._mcp_url = "http://fake/mcp"
    agent._server_url = lambda: "http://fake/mcp"  # type: ignore[method-assign]
    agent._mcp_request = mcp  # type: ignore[method-assign]
    return agent


# -- SR-01: the stop-vs-confirmed-arming race -----------------------------------


def test_sr01_stop_races_confirmed_arming() -> None:
    """Deterministic interleaving (Events only, no sleeps):

    A(user executor thread): look_out_for(then=) — request in flight.
    B(input-thread stop):    stop_looking_out — the ledger is cleared.
    release A:               the blocked answer returns armed:true.

    The stop must WIN: the late confirmed arming cannot re-mint authority,
    the old continuation cannot run follow_person, and the MCP motion call
    count is zero. (PRE-fix reproduction log: the write-after-call minted
    'user_command' again and follow_person reached the MCP layer.)"""
    mcp = _BlockingMcp()
    agent = _race_agent(mcp)

    # The production state while the executor thread runs the tool inside a
    # USER turn (set by _process_message on the loop thread):
    with agent._invocation_lock:
        agent._turn_origin = "user_command"

    # Thread A — the in-flight armed request (the real _mcp_tool_call).
    a_result: dict[str, Any] = {}

    def _arm() -> None:
        a_result["r"] = agent._mcp_tool_call(
            "look_out_for", {"object": ["person"], "then": _THEN}
        )

    thread_a = threading.Thread(target=_arm, name="sr-arming-executor")
    thread_a.start()
    # Deterministic: wait until the arming request IS in flight.
    assert mcp.armed_entered.wait(timeout=30.0), "the arming request never became in-flight"

    # Thread B — the user's stop (the input-thread _interrupt_movement_skills
    # shape: a direct stop call from outside the agent turn).
    thread_b = threading.Thread(
        target=lambda: agent._mcp_tool_call("stop_looking_out", {}), name="sr-stop-input"
    )
    thread_b.start()
    thread_b.join(timeout=30.0)
    assert not thread_b.is_alive(), "the stop call hung"

    # The stop cleared the authorization (FINAL-RC behavior, must hold):
    with agent._invocation_lock:
        assert agent._continuation_authority is None, "the stop did not clear the authority"

    # Release thread A: the blocked server answer returns armed:true NOW.
    mcp.armed_release.set()
    thread_a.join(timeout=30.0)
    assert not thread_a.is_alive(), "the arming call hung"
    assert _skill_confirmed_arming_text(a_result["r"]), "the fake answer was not the armed wire shape"

    # THE RACE: a late confirmed arming after the stop must NOT re-mint.
    with agent._invocation_lock:
        ledger = agent._continuation_authority
    print(f"\n[SR-01] ledger after the late confirmed arming: {ledger!r}")
    # Post-fix (STOP-RACE): the epoch captured at request time was
    # superseded by the stop's cancellation — the write is dropped.
    assert ledger is None, "a late confirmed arming re-minted authority after the stop"

    # The old continuation must not run follow_person (MCP motion = 0):
    agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    moved = sum(1 for c in mcp.calls if c == "follow_person")
    print(f"[SR-01] follow_person reached mcp: {moved} — hazard {'CONFIRMED' if moved else 'closed'}")
    assert moved == 0, "the late-armed continuation moved the robot after the stop"


def _skill_confirmed_arming_text(result: dict[str, Any]) -> bool:
    """The armed wire shape check (mirrors agent._skill_confirmed_arming)."""
    content = result.get("content")
    if not isinstance(content, list):
        return False
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            try:
                payload = json.loads(str(item.get("text", "")))
            except ValueError:
                continue
            if isinstance(payload, dict):
                md = payload.get("metadata")
                if isinstance(md, dict) and md.get("armed") is True:
                    return True
    return False


# -- SR-02: the normal arming + continuation baseline ----------------------------


def test_sr02_normal_arming_and_continuation_unaffected() -> None:
    """A normal (un-raced) user arming: the request answers armed:true with
    NO stop in between — the confirmed write stands, the continuation runs
    exactly once, and the authority is consumed (one-shot). The epoch must
    not over-block the normal path."""
    mcp = _BlockingMcp()
    agent = _race_agent(mcp)
    with agent._invocation_lock:
        agent._turn_origin = "user_command"

    mcp.armed_release.set()  # no blocking: the answer is immediate
    agent._mcp_tool_call("look_out_for", {"object": ["person"], "then": _THEN})
    with agent._invocation_lock:
        assert agent._continuation_authority == "user_command", (
            "the normal confirmed arming did not mint authority"
        )

    agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert sum(1 for c in mcp.calls if c == "follow_person") == 1, (
        "the user-armed continuation was refused"
    )
    with agent._invocation_lock:
        assert agent._continuation_authority is None, "authority must be one-shot"
    # A second, unrelated continuation cannot reuse the spent authority:
    agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})
    assert sum(1 for c in mcp.calls if c == "follow_person") == 1
