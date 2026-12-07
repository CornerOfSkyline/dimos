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

"""M3-04E2-LIVE-02 cross-worker Agent LLM budget test.

The REAL DimOS Agent and the REAL HTTP budget proxy are deployed to separate
worker processes.  A local OpenAI-compatible Mock Provider records every
upstream request.  The Agent has an explicit proxy base_url; it does not read
a worker-shared OPENAI_BASE_URL.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import threading
import time

from langchain_core.messages import HumanMessage
import pytest

from dimos.agents.agent import Agent
from dimos.agents.llm_budget_proxy import AgentLlmBudgetModule
from dimos.agents.testing.agent_test_runner import AgentTestRunner
from dimos.core.coordination.blueprints import autoconnect
from dimos.core.coordination.module_coordinator import ModuleCoordinator
from dimos.core.global_config import global_config
from dimos.core.transport import pZenohTransport


class _MockProvider:
    def __init__(self) -> None:
        self.count = 0
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args, **kwargs):
                return

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                with outer.lock:
                    outer.count += 1
                    index = outer.count
                body = json.dumps({
                    "id": f"mock-{index}",
                    "object": "chat.completion",
                    "choices": [{
                        "index": 0,
                        "message": {"role": "assistant",
                                    "content": "ok"},
                        "finish_reason": "stop",
                    }],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _module_pid(coordinator: ModuleCoordinator, name: str) -> int | None:
    proxy = coordinator.get_instance(name)
    module_id = proxy.actor_instance._module_id
    manager = coordinator._managers["python"]
    for worker in manager.workers:
        if module_id in worker._modules:
            return worker.pid
    return None


def test_real_agent_in_another_worker_uses_proxy_and_25th_is_blocked(
        tmp_path: Path) -> None:
    provider = _MockProvider()
    proxy_port = _free_port()
    ledger = tmp_path / "agent_llm_budget.json"
    messages = [HumanMessage(content=f"message {i}") for i in range(25)]
    blueprint = autoconnect(
        AgentLlmBudgetModule.blueprint(
            max_requests=24,
            listen_port=proxy_port,
            upstream_base_url=provider.base_url,
            run_id="cross-worker-test",
            ledger_path=str(ledger),
            log_path=str(tmp_path / "proxy.jsonl"),
        ),
        Agent.blueprint(
            model="openai:mock-model",
            system_prompt="Answer each user message briefly.",
            base_url=f"http://127.0.0.1:{proxy_port}/v1",
            api_key="budget-proxy",
            max_retries=0,
            trace_dir=tmp_path / "agent_trace",
        ),
        AgentTestRunner.blueprint(messages=messages),
    ).global_config(n_workers=4)
    finished_transport = pZenohTransport("dimos/finished")
    finished = threading.Event()
    unsub = finished_transport.subscribe(lambda _: finished.set())
    global_config.update(viewer="none", transport="zenoh")
    coordinator = None
    try:
        coordinator = ModuleCoordinator.build(blueprint)
        assert finished.wait(120), "Agent 25-message turn did not finish"
        assert provider.count == 24
        snapshot = json.loads(ledger.read_text())
        assert snapshot["used"] == 24
        assert snapshot["remaining"] == 0
        agent_pid = _module_pid(coordinator, "agent")
        proxy_pid = _module_pid(coordinator, "agentllmbudgetmodule")
        assert agent_pid is not None and proxy_pid is not None
        assert agent_pid != proxy_pid, (
            "the Agent and its budget proxy must run in different workers")
        # The proxy path allowlist refuses a non-inference POST before it can
        # reach the provider.
        import urllib.error
        import urllib.request

        request = urllib.request.Request(
            f"http://127.0.0.1:{proxy_port}/v1/embeddings",
            data=b"{}", headers={"Content-Type": "application/json"},
            method="POST")
        try:
            with urllib.request.urlopen(request, timeout=10):
                status = 200
        except urllib.error.HTTPError as exc:
            status = exc.code
        assert status == 403
        assert provider.count == 24
    finally:
        if coordinator is not None:
            coordinator.stop()
        unsub()
        finished_transport.stop()
        provider.stop()
