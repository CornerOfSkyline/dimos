# Copyright 2026 Dimensional Inc.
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

"""M3-06B-B2 deterministic MCP failure-semantics tests.

All tests use fake MCP transports, fake capability holders and CPU-only
fixtures. No real MCP service, motion backend, simulation or robot is touched.
"""

from __future__ import annotations

import asyncio
import json
import queue
import threading
from typing import Any
from unittest.mock import MagicMock

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
import pytest

from dimos.agents.agent import Agent, _unanswered_tool_calls
from dimos.agents.capabilities import CapabilityRegistry
from dimos.agents.mcp.constants import MESSAGE_KIND_KEY, MESSAGE_KIND_USER_COMMAND
from dimos.agents.mcp.mcp_adapter import McpAdapter, McpError
from dimos.agents.mcp.mcp_server import app, handle_request
from dimos.agents.skill_result import SkillResult
from dimos.agents.testing.mock_model import MockModel
from dimos.core.module import SkillInfo

# ---------------------------------------------------------------------------
# Server-side B2-01 / R9 tests
# ---------------------------------------------------------------------------


class _ServerStateSnapshot:
    def __init__(self) -> None:
        self.attrs = {
            name: getattr(app.state, name, None)
            for name in (
                "cap_registry",
                "skills_by_name",
                "rpc_calls",
                "cap_acquire_timeout",
                "event_loop",
                "sse_queues",
            )
        }

    def restore(self) -> None:
        for name, value in self.attrs.items():
            setattr(app.state, name, value)


@pytest.fixture
def server_state() -> Any:
    snapshot = _ServerStateSnapshot()
    app.state.cap_registry = CapabilityRegistry()
    app.state.skills_by_name = {}
    app.state.rpc_calls = {}
    app.state.cap_acquire_timeout = 0.05
    app.state.event_loop = None
    if not hasattr(app.state, "sse_queues"):
        app.state.sse_queues = []
    try:
        yield app.state.cap_registry
    finally:
        snapshot.restore()


def _skill(
    name: str,
    *,
    lifecycle: str = "background",
    allow_same_tool_takeover: bool = True,
    uses: tuple[str, ...] = ("movement",),
) -> SkillInfo:
    return SkillInfo(
        class_name="TestSkills",
        func_name=name,
        args_schema=json.dumps({"type": "object", "properties": {}}),
        uses=uses,
        lifecycle=lifecycle,
        allow_same_tool_takeover=allow_same_tool_takeover,
    )


def _tools_call(
    name: str,
    skills: dict[str, SkillInfo],
    rpc_calls: dict[str, Any],
) -> dict[str, Any]:
    response = asyncio.run(
        handle_request(
            {
                "method": "tools/call",
                "id": 1,
                "params": {"name": name, "arguments": {}},
            },
            list(skills.values()),
            rpc_calls,
        )
    )
    assert response is not None
    return response


def _assert_refusal_error(
    response: dict[str, Any], requester: MagicMock, text_parts: tuple[str, ...]
) -> str:
    result = response["result"]
    assert result.get("isError") is True, result
    text = "\n".join(item.get("text", "") for item in result.get("content", []))
    for part in text_parts:
        assert part in text, text
    requester.assert_not_called()
    return text


def test_b2_01_busy_capability_refusal_is_tool_error(
    server_state: CapabilityRegistry,
) -> None:
    holder = _skill("start_patrol", lifecycle="background")
    requester = _skill("follow_person", lifecycle="background")
    app.state.skills_by_name = {holder.func_name: holder, requester.func_name: requester}
    server_state.acquire(["movement"], tool_name="start_patrol", token="held-token")
    requester_rpc = MagicMock(return_value="should-not-run")

    response = _tools_call("follow_person", app.state.skills_by_name, {"follow_person": requester_rpc})

    _assert_refusal_error(
        response,
        requester_rpc,
        ("capability 'movement' is held by 'start_patrol'", "stop tool"),
    )
    assert server_state.holder_token("movement") == "held-token"
    assert server_state.snapshot() == {"movement": "start_patrol"}


def test_b2_01_duplicate_start_refusal_is_tool_error_and_preserves_holder(
    server_state: CapabilityRegistry,
) -> None:
    skill = _skill("start_patrol", lifecycle="background", allow_same_tool_takeover=False)
    app.state.skills_by_name = {skill.func_name: skill}
    server_state.acquire(["movement"], tool_name="start_patrol", token="original-token")
    requester_rpc = MagicMock(return_value="should-not-run")

    response = _tools_call("start_patrol", app.state.skills_by_name, {"start_patrol": requester_rpc})

    _assert_refusal_error(
        response,
        requester_rpc,
        ("a start_patrol invocation is already in progress", "held by 'start_patrol'"),
    )
    assert server_state.holder_token("movement") == "original-token"
    assert server_state.is_committed("movement", "original-token") is True
    assert server_state.snapshot() == {"movement": "start_patrol"}


def test_b2_01_different_tool_conflict_refusal_is_tool_error(
    server_state: CapabilityRegistry,
) -> None:
    holder = _skill("start_patrol", lifecycle="background")
    requester = _skill("follow_person", lifecycle="background")
    app.state.skills_by_name = {holder.func_name: holder, requester.func_name: requester}
    server_state.acquire(["movement"], tool_name="start_patrol", token="other-tool-token")
    requester_rpc = MagicMock(return_value="should-not-run")

    response = _tools_call("follow_person", app.state.skills_by_name, {"follow_person": requester_rpc})

    _assert_refusal_error(
        response,
        requester_rpc,
        ("capability 'movement' is held by 'start_patrol'", "Call the appropriate stop tool"),
    )
    assert server_state.holder_token("movement") == "other-tool-token"


def test_b2_01_instant_holder_timeout_refusal_is_tool_error(
    server_state: CapabilityRegistry,
) -> None:
    holder = _skill("turn_in_place", lifecycle="instant")
    requester = _skill("follow_person", lifecycle="background")
    app.state.skills_by_name = {holder.func_name: holder, requester.func_name: requester}
    app.state.cap_acquire_timeout = 0.05
    server_state.acquire(["movement"], tool_name="turn_in_place", token="instant-token")
    requester_rpc = MagicMock(return_value="should-not-run")

    response = _tools_call("follow_person", app.state.skills_by_name, {"follow_person": requester_rpc})

    _assert_refusal_error(
        response,
        requester_rpc,
        ("capability 'movement' is held by 'turn_in_place'", "taking longer than expected"),
    )
    assert server_state.holder_token("movement") == "instant-token"


@pytest.mark.parametrize("status", ["BLOCKED", "FAILED", "STOPPED"])
def test_b2_09_structured_skill_domain_status_is_preserved(
    server_state: CapabilityRegistry, status: str
) -> None:
    skill = _skill("vln_status", lifecycle="instant", uses=())
    app.state.skills_by_name = {skill.func_name: skill}

    def rpc(**kwargs: Any) -> SkillResult:
        return SkillResult(message=f"domain {status}", metadata={"status": status})

    response = _tools_call("vln_status", app.state.skills_by_name, {"vln_status": rpc})
    result = response["result"]
    assert "isError" not in result
    assert result["structuredContent"]["metadata"]["status"] == status
    payload = json.loads(result["content"][0]["text"])
    assert payload["metadata"]["status"] == status


# ---------------------------------------------------------------------------
# Adapter-side B2-02 tests
# ---------------------------------------------------------------------------


def _adapter_with_result(result: dict[str, Any]) -> tuple[McpAdapter, list[tuple[str, dict[str, Any]]]]:
    calls: list[tuple[str, dict[str, Any]]] = []
    adapter = McpAdapter(url="http://fake/mcp")

    def fake_call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        calls.append((name, arguments or {}))
        return result

    adapter.call_tool = fake_call_tool  # type: ignore[method-assign]
    return adapter, calls


def test_b2_02_call_tool_returns_complete_result() -> None:
    result = {
        "content": [
            {"type": "text", "text": "failed"},
            {"type": "text", "text": "busy"},
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}},
        ],
        "structuredContent": {"error": "CAPABILITY_CONFLICT", "holder": "start_patrol"},
        "isError": True,
    }
    adapter = McpAdapter(url="http://fake/mcp")
    adapter.call = lambda method, params=None: {"result": result}  # type: ignore[method-assign]

    returned = adapter.call_tool("move", {"x": 1})

    assert returned == result
    assert returned["structuredContent"] == result["structuredContent"]
    assert returned["isError"] is True


def test_b2_02_call_tool_text_raises_with_all_diagnostics_and_original_result() -> None:
    result = {
        "content": [
            {"type": "text", "text": "refused"},
            {"type": "text", "text": "busy"},
        ],
        "structuredContent": {"error": "CAPABILITY_CONFLICT", "capability": "movement"},
        "isError": True,
    }
    adapter, calls = _adapter_with_result(result)

    with pytest.raises(McpError) as exc:
        adapter.call_tool_text("move")

    assert "refused\nbusy" in str(exc.value)
    assert exc.value.result == result
    assert exc.value.result["structuredContent"]["error"] == "CAPABILITY_CONFLICT"
    assert calls == [("move", {})]


def test_b2_02_call_tool_text_empty_error_keeps_structured_details() -> None:
    result = {
        "content": [],
        "structuredContent": {"error": "STOP_REFUSED", "detail": "holder active"},
        "isError": True,
    }
    adapter, _ = _adapter_with_result(result)

    with pytest.raises(McpError) as exc:
        adapter.call_tool_text("stop_vln")

    message = str(exc.value)
    assert "stop_vln" in message
    assert "STOP_REFUSED" in message
    assert exc.value.result == result


def test_b2_02_call_tool_texts_preserves_all_and_empty_results() -> None:
    multi = {
        "content": [
            {"type": "text", "text": "first"},
            {"type": "text", "text": "second"},
        ],
        "structuredContent": {"status": "BLOCKED"},
    }
    adapter, _ = _adapter_with_result(multi)
    assert adapter.call_tool_texts("status") == ["first", "second"]
    assert adapter.call_tool_text("status") == "first"

    empty_adapter, _ = _adapter_with_result({"content": []})
    assert empty_adapter.call_tool_texts("empty") == []
    assert empty_adapter.call_tool_text("empty") == ""


@pytest.mark.parametrize("status", ["BLOCKED", "FAILED", "STOPPED"])
def test_b2_02_structured_domain_status_without_iserror_is_success(status: str) -> None:
    payload = {"message": f"domain {status}", "metadata": {"status": status}}
    result = {
        "content": [{"type": "text", "text": json.dumps(payload)}],
        "structuredContent": payload,
    }
    adapter, _ = _adapter_with_result(result)

    texts = adapter.call_tool_texts("vln_status")

    assert texts == [json.dumps(payload)]
    assert status in adapter.call_tool_text("vln_status")
    assert adapter.call_tool("vln_status")["structuredContent"]["metadata"]["status"] == status


@pytest.mark.parametrize(
    ("is_error", "text", "should_raise"),
    [
        (False, "Error: motion failed; STOPPED", False),
        (True, "Stopped successfully", True),
    ],
)
def test_b2_02_error_flag_not_inferred_from_text_keywords(
    is_error: bool, text: str, should_raise: bool
) -> None:
    adapter, _ = _adapter_with_result(
        {"content": [{"type": "text", "text": text}], "isError": is_error}
    )
    if should_raise:
        with pytest.raises(McpError):
            adapter.call_tool_text("status")
    else:
        assert adapter.call_tool_text("status") == text


# ---------------------------------------------------------------------------
# Agent / LangChain B2-03 tests
# ---------------------------------------------------------------------------


class _Out:
    def __init__(self) -> None:
        self.messages: list[Any] = []

    def publish(self, message: Any) -> None:
        self.messages.append(message)


def _agent_with_mcp(
    handler: Any,
    *,
    turn_origin: str | None = None,
    motion: dict[str, bool] | None = None,
    registry_names: tuple[str, ...] = (),
    authority: str | None = None,
) -> Agent:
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
    agent._turn_origin = turn_origin
    agent._tool_motion_capability = motion or {}
    agent._continuation_authority = authority
    agent._continuation_cancel_epoch = 0
    agent._tool_registry = {
        name: {"name": name, "description": name, "inputSchema": {"type": "object", "properties": {}}}
        for name in registry_names
    }
    agent._stop_event = threading.Event()
    agent._tool_stream_cleanup = None
    agent._mcp_url = "http://fake/mcp"
    agent._mcp_request = handler  # type: ignore[method-assign]
    agent._server_url = lambda: "http://fake/mcp"  # type: ignore[method-assign]
    agent.agent = _Out()  # type: ignore[assignment]
    agent.agent_idle = _Out()  # type: ignore[assignment]
    return agent


def _tool_dict(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "description": name,
        "inputSchema": {"type": "object", "properties": {}},
    }


def _tool_call(name: str, call_id: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"name": name, "args": args or {}, "id": call_id, "type": "tool_call"}


def test_b2_03_langchain_tool_failure_marks_toolmessage_error() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def handler(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert method == "tools/call"
        calls.append((params["name"], params["arguments"]))
        return {
            "content": [
                {"type": "text", "text": "refused"},
                {"type": "text", "text": "busy"},
            ],
            "structuredContent": {"error": "CAPABILITY_CONFLICT"},
            "isError": True,
        }

    agent = _agent_with_mcp(handler)
    tool = agent._mcp_tool_to_langchain(_tool_dict("move"))

    reply = tool.invoke(_tool_call("move", "call-1"))

    assert isinstance(reply, ToolMessage)
    assert reply.status == "error"
    assert reply.tool_call_id == "call-1"
    assert "refused\nbusy" in str(reply.content)
    assert calls == [("move", {})]


def test_b2_03_real_graph_failure_then_normal_tool_answers_every_call() -> None:
    calls: list[str] = []

    def handler(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert method == "tools/call"
        name = params["name"]
        calls.append(name)
        if name == "fail_tool":
            return {
                "content": [{"type": "text", "text": "device unavailable"}],
                "isError": True,
            }
        return {"content": [{"type": "text", "text": "normal result"}]}

    agent = _agent_with_mcp(
        handler,
        turn_origin="user_command",
        registry_names=("fail_tool", "ok_tool"),
    )
    tools = [
        agent._mcp_tool_to_langchain(_tool_dict("fail_tool")),
        agent._mcp_tool_to_langchain(_tool_dict("ok_tool")),
    ]
    model = MockModel(
        responses=[
            AIMessage(content="", tool_calls=[_tool_call("fail_tool", "c1")]),
            AIMessage(content="", tool_calls=[_tool_call("ok_tool", "c2")]),
            AIMessage(content="done"),
        ]
    )
    graph = create_agent(model=model, tools=tools, system_prompt="")

    Agent._process_message(
        agent,
        graph,
        HumanMessage(
            content="run tools",
            additional_kwargs={MESSAGE_KIND_KEY: MESSAGE_KIND_USER_COMMAND},
        ),
    )

    tool_messages = {
        msg.tool_call_id: msg for msg in agent._history if isinstance(msg, ToolMessage)
    }
    assert tool_messages["c1"].status == "error"
    assert "device unavailable" in str(tool_messages["c1"].content)
    assert tool_messages["c2"].status == "success"
    assert "normal result" in str(tool_messages["c2"].content)
    assert calls == ["fail_tool", "ok_tool"]
    assert list(_unanswered_tool_calls(agent._history)) == []
    assert agent._history[-1].content == "done"


@pytest.mark.parametrize(
    ("tool_name", "motion", "args", "expected_diag"),
    [
        ("active_vln", {"active_vln": True}, {}, "Refused"),
        ("agent_send", {"active_vln": True}, {"message": "go"}, "Refused"),
    ],
)
def test_b2_03_local_permission_refusal_is_tool_error_without_mcp_call(
    tool_name: str,
    motion: dict[str, bool],
    args: dict[str, Any],
    expected_diag: str,
) -> None:
    calls: list[str] = []

    def handler(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        calls.append(str(params["name"]))
        return {"content": [{"type": "text", "text": "should-not-run"}]}

    agent = _agent_with_mcp(
        handler,
        turn_origin="tool_result",
        motion=motion,
        registry_names=(tool_name,),
    )
    tool = agent._mcp_tool_to_langchain(_tool_dict(tool_name))

    reply = tool.invoke(_tool_call(tool_name, "refused-1", args))

    assert isinstance(reply, ToolMessage)
    assert reply.status == "error"
    assert reply.tool_call_id == "refused-1"
    assert expected_diag in str(reply.content)
    assert calls == []


def test_b2_03_stripped_arming_perception_call_remains_success() -> None:
    seen_args: list[dict[str, Any]] = []

    def handler(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        seen_args.append(dict(params["arguments"]))
        return {"content": [{"type": "text", "text": "watching"}]}

    agent = _agent_with_mcp(
        handler,
        turn_origin="tool_result",
        registry_names=("look_out_for",),
    )
    tool = agent._mcp_tool_to_langchain(_tool_dict("look_out_for"))

    reply = tool.invoke(
        _tool_call(
            "look_out_for",
            "perceive-1",
            {"object": ["person"], "then": {"tool": "follow_person", "args": {}}},
        )
    )

    assert isinstance(reply, ToolMessage)
    assert reply.status == "success"
    assert reply.tool_call_id == "perceive-1"
    assert "watching" in str(reply.content)
    assert seen_args == [{"object": ["person"]}]
    assert agent._continuation_authority is None


# ---------------------------------------------------------------------------
# Continuation and urgent-stop B2-04 tests
# ---------------------------------------------------------------------------


def _queued_message(agent: Agent) -> HumanMessage:
    message = agent._message_queue.get_nowait()
    assert isinstance(message, HumanMessage)
    return message


def test_b2_04_continuation_failure_not_reported_as_success() -> None:
    calls: list[str] = []

    def handler(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        calls.append(str(params["name"]))
        return {
            "content": [
                {"type": "text", "text": "continuation unavailable"},
                {"type": "text", "text": "holder active"},
            ],
            "isError": True,
        }

    agent = _agent_with_mcp(
        handler,
        turn_origin="user_command",
        registry_names=("follow_person",),
        authority="user_command",
    )

    agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})

    message = _queued_message(agent)
    text = str(message.content)
    assert "failed with error" in text
    assert "continuation unavailable" in text
    assert "holder active" in text
    assert "Automatically executed" not in text
    assert calls == ["follow_person"]
    assert agent._continuation_authority is None
    assert agent._continuation_cancel_epoch == 1


def test_b2_04_continuation_local_refusal_reports_failure_without_mcp_call() -> None:
    calls: list[str] = []

    def handler(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        calls.append(str(params["name"]))
        return {"content": [{"type": "text", "text": "should-not-run"}]}

    agent = _agent_with_mcp(
        handler,
        turn_origin="user_command",
        motion={"follow_person": True},
        registry_names=("follow_person",),
        authority=None,
    )

    agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})

    message = _queued_message(agent)
    text = str(message.content)
    assert "failed with error" in text
    assert "Refused" in text
    assert "Automatically executed" not in text
    assert calls == []
    assert agent._continuation_authority is None
    assert agent._continuation_cancel_epoch == 1


def test_b2_04_continuation_normal_success_compatible() -> None:
    calls: list[str] = []

    def handler(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        calls.append(str(params["name"]))
        return {"content": [{"type": "text", "text": "following"}]}

    agent = _agent_with_mcp(
        handler,
        turn_origin="user_command",
        registry_names=("follow_person",),
        authority="user_command",
    )

    agent.dispatch_continuation({"tool": "follow_person", "args": {}}, {"label": "person"})

    message = _queued_message(agent)
    text = str(message.content)
    assert "Automatically executed 'follow_person'" in text
    assert "following" in text
    assert calls == ["follow_person"]
    assert agent._continuation_authority is None


_STOP_TOOL_ORDER = (
    "stop_stream_vln",
    "stop_active_vln",
    "stop_navigation",
    "stop_patrol",
    "stop_following",
    "stop_looking_out",
    "end_exploration",
)


class _HumanInputStream:
    def __init__(self) -> None:
        self.subscribers: list[Any] = []

    def subscribe(self, callback: Any) -> Any:
        self.subscribers.append(callback)
        return lambda: None


def _urgent_stop_agent(handler: Any) -> tuple[Agent, _HumanInputStream]:
    agent = _agent_with_mcp(handler)
    human_input = _HumanInputStream()
    agent.human_input = human_input  # type: ignore[assignment]
    import dimos.agents.agent as agent_mod

    original_subscribe = agent_mod.tool_stream.subscribe
    agent_mod.tool_stream.subscribe = lambda cb: (lambda: None)  # type: ignore[assignment]
    try:
        Agent.start(agent)
    finally:
        agent_mod.tool_stream.subscribe = original_subscribe  # type: ignore[assignment]
    return agent, human_input


@pytest.mark.parametrize("failure_shape", ["isError", "raise"])
def test_b2_04_urgent_stop_failure_feedback_reports_unknown_state(
    failure_shape: str,
) -> None:
    calls: list[str] = []

    def handler(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        name = str(params["name"])
        calls.append(name)
        if name == "stop_navigation":
            if failure_shape == "raise":
                raise RuntimeError("stop transport down")
            return {
                "content": [{"type": "text", "text": "stop_navigation unavailable"}],
                "isError": True,
            }
        return {"content": [{"type": "text", "text": f"{name}: ok"}]}

    agent, human_input = _urgent_stop_agent(handler)
    assert len(human_input.subscribers) == 1

    human_input.subscribers[0]("停止")

    message = _queued_message(agent)
    text = str(message.content)
    assert tuple(calls) == _STOP_TOOL_ORDER
    assert "unknown" in text.lower()
    assert "stop_navigation" in text
    assert ("unavailable" if failure_shape == "isError" else "stop transport down") in text
    assert "Movement skills were interrupted" not in text
    assert "do not resume" in text


def test_b2_04_urgent_stop_success_feedback_does_not_claim_confirmed_stop() -> None:
    calls: list[str] = []

    def handler(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        name = str(params["name"])
        calls.append(name)
        return {"content": [{"type": "text", "text": f"{name}: ok"}]}

    agent, human_input = _urgent_stop_agent(handler)
    human_input.subscribers[0]("停止")

    message = _queued_message(agent)
    text = str(message.content)
    assert tuple(calls) == _STOP_TOOL_ORDER
    assert "unknown" in text.lower()
    assert "confirmed stopped" not in text.lower()
    assert "Movement skills were interrupted" not in text
    assert "do not resume" in text.lower()
