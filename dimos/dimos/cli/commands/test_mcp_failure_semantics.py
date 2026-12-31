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

"""M3-06B-B2 CLI failure-propagation tests using CliRunner and mocked HTTP."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
import requests
from typer.testing import CliRunner

from dimos.agents.mcp.mcp_adapter import McpAdapter
import dimos.cli.commands.mcp as mcp_command
from dimos.cli.dimos import main


def _mock_adapter_post(
    monkeypatch: pytest.MonkeyPatch,
    *,
    result: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
    http_error: bool = False,
    connection_error: bool = False,
) -> list[dict[str, Any]]:
    posted: list[dict[str, Any]] = []

    def fake_post(url: str, *, json: dict[str, Any], timeout: float | None = None) -> SimpleNamespace:
        posted.append(json)
        if connection_error:
            raise requests.ConnectionError("connection refused")
        status_code = 500 if http_error else 200

        def raise_for_status() -> None:
            if http_error:
                raise requests.HTTPError("server boom")

        def response_json() -> dict[str, Any]:
            if error is not None:
                return {"jsonrpc": "2.0", "id": json["id"], "error": error}
            return {"jsonrpc": "2.0", "id": json["id"], "result": result or {}}

        return SimpleNamespace(
            status_code=status_code,
            raise_for_status=raise_for_status,
            json=response_json,
        )

    monkeypatch.setattr("dimos.agents.mcp.mcp_adapter.requests.post", fake_post)
    monkeypatch.setattr(
        mcp_command,
        "_get_adapter",
        lambda timeout=None: McpAdapter(url="http://fake/mcp", timeout=timeout),
    )
    return posted


_COMMAND_CASES = [
    ("call", ["mcp", "call", "ping"], "ping"),
    ("status", ["mcp", "status"], "server_status"),
    ("modules", ["mcp", "modules"], "list_modules"),
    ("agent_send", ["agent-send", "hello"], "agent_send"),
]


@pytest.mark.parametrize(("label", "args", "tool_name"), _COMMAND_CASES)
def test_b2_05_iserror_commands_exit_nonzero_and_keep_diagnostic(
    label: str,
    args: list[str],
    tool_name: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = {
        "content": [
            {"type": "text", "text": "refused"},
            {"type": "text", "text": "busy"},
        ],
        "structuredContent": {"error": "CAPABILITY_CONFLICT"},
        "isError": True,
    }
    posted = _mock_adapter_post(monkeypatch, result=result)

    cli_result = CliRunner().invoke(main, args)

    assert cli_result.exit_code == 1, f"{label}: {cli_result.output!r}"
    assert "refused" in cli_result.stderr
    assert "busy" in cli_result.stderr
    assert posted and posted[0]["method"] == "tools/call"
    assert posted[0]["params"]["name"] == tool_name


def test_b2_05_normal_mcp_call_multiple_content_blocks_compatible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = {
        "content": [
            {"type": "text", "text": "first"},
            {"type": "text", "text": "second"},
        ],
    }
    posted = _mock_adapter_post(monkeypatch, result=result)

    cli_result = CliRunner().invoke(main, ["mcp", "call", "ping", "--arg", "x=1"])

    assert cli_result.exit_code == 0, cli_result.output
    assert cli_result.stdout == "first\nsecond\n"
    assert cli_result.stderr == ""
    assert posted[0]["params"]["arguments"] == {"x": 1}


@pytest.mark.parametrize(
    ("args", "tool_name", "payload"),
    [
        (["mcp", "status"], "server_status", {"modules": [], "skills": []}),
        (["mcp", "modules"], "list_modules", {"modules": ["demo"]}),
    ],
)
def test_b2_05_status_modules_normal_json_output_compatible(
    args: list[str],
    tool_name: str,
    payload: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = {"content": [{"type": "text", "text": json.dumps(payload)}]}
    posted = _mock_adapter_post(monkeypatch, result=result)

    cli_result = CliRunner().invoke(main, args)

    assert cli_result.exit_code == 0, cli_result.output
    assert json.loads(cli_result.stdout) == payload
    assert cli_result.stderr == ""
    assert posted[0]["params"]["name"] == tool_name


def test_b2_05_agent_send_normal_output_compatible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = {"content": [{"type": "text", "text": "Message sent to agent"}]}
    posted = _mock_adapter_post(monkeypatch, result=result)

    cli_result = CliRunner().invoke(main, ["agent-send", "hello"])

    assert cli_result.exit_code == 0, cli_result.output
    assert cli_result.stdout == "Message sent to agent\n"
    assert cli_result.stderr == ""
    assert posted[0]["params"] == {
        "name": "agent_send",
        "arguments": {"message": "hello"},
    }


def test_b2_05_jsonrpc_error_handling_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_adapter_post(
        monkeypatch,
        error={"code": -32601, "message": "Unknown method"},
    )

    cli_result = CliRunner().invoke(main, ["mcp", "call", "ping"])

    assert cli_result.exit_code == 1
    assert "Error: Unknown method" in cli_result.stderr


def test_b2_05_http_error_handling_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_adapter_post(monkeypatch, http_error=True)

    cli_result = CliRunner().invoke(main, ["mcp", "call", "ping"])

    assert cli_result.exit_code == 1
    assert "HTTP 500" in cli_result.stderr
    assert "server boom" in cli_result.stderr


@pytest.mark.parametrize(("label", "args", "tool_name"), _COMMAND_CASES)
def test_b2_05_connection_error_handling_preserved(
    label: str,
    args: list[str],
    tool_name: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_adapter_post(monkeypatch, connection_error=True)

    cli_result = CliRunner().invoke(main, args)

    assert cli_result.exit_code == 1
    assert "no running MCP server" in cli_result.stderr
