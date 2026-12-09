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

"""Explicit provider configuration stays provider-agnostic and per-module."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dimos.agents.agent import AgentConfig, init_model


def test_openai_compatible_explicit_endpoint_is_passed_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_init(**kwargs: Any) -> object:
        captured.update(kwargs)
        return object()

    import langchain.chat_models

    monkeypatch.setattr(langchain.chat_models, "init_chat_model", fake_init)
    init_model(
        "openai:test-model",
        base_url="http://127.0.0.1:18080/v1",
        api_key="test-key",
        max_retries=0,
    )
    assert captured["model"] == "openai:test-model"
    assert captured["base_url"] == "http://127.0.0.1:18080/v1"
    assert captured["api_key"] == "test-key"
    assert captured["max_retries"] == 0


def test_ollama_uses_global_url_only_when_explicit_url_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def fake_init(**kwargs: Any) -> object:
        captured.append(kwargs)
        return object()

    import langchain.chat_models

    monkeypatch.setattr(langchain.chat_models, "init_chat_model", fake_init)
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama.internal:11434")
    init_model("ollama:qwen3-vl:32b")
    init_model("ollama:qwen3-vl:32b", base_url="http://explicit:11434")
    assert captured[0]["base_url"] == "http://ollama.internal:11434"
    assert captured[1]["base_url"] == "http://explicit:11434"


def test_agent_config_exposes_only_optional_explicit_provider_fields() -> None:
    config = AgentConfig()
    assert config.base_url is None
    assert config.api_key is None
    assert config.max_retries is None


def test_runbook_injects_credentials_by_file_not_command_line() -> None:
    root = Path(__file__).resolve().parents[3]
    text = (root / "docs/engineering/M3_05_NATIVE_VLN_RUNBOOK.md").read_text()
    assert "--agent.api-key" not in text
    assert "M3_05_AGENT_API_KEY_FILE" in text
