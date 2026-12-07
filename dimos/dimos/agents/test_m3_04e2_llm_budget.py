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

"""M3-04E2-LIVE-01 CPU-only Agent LLM budget gate tests.

Uses a local Mock Provider HTTP server only.  No real model/provider request.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import urllib.error
import urllib.request

import pytest

from dimos.agents.llm_budget_proxy import (
    BudgetProxyConfig,
    LlmBudgetProxyServer,
    RequestBudgetLedger,
)


class _MockProvider:
    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.count = 0
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args, **kwargs):
                return

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                with outer.lock:
                    outer.count += 1
                    count = outer.count
                body = json.dumps({
                    "id": f"mock-{count}",
                    "object": "chat.completion",
                    "choices": [{
                        "index": 0,
                        "message": {"role": "assistant",
                                    "content": "ok"},
                        "finish_reason": "stop",
                    }],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                }).encode()
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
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


def _post(proxy: LlmBudgetProxyServer) -> int:
    request = urllib.request.Request(
        proxy.base_url + "/chat/completions",
        data=json.dumps({"model": "mock",
                         "messages": [{"role": "user",
                                       "content": "hi"}]}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            response.read()
            return response.status
    except urllib.error.HTTPError as exc:
        exc.read()
        return exc.code


def _proxy(upstream: str, max_requests: int = 24) -> LlmBudgetProxyServer:
    return LlmBudgetProxyServer(BudgetProxyConfig(
        upstream_base_url=upstream,
        max_requests=max_requests,
        run_id="budget-test")).start()


def test_budget_allows_24_and_rejects_25_without_upstream() -> None:
    provider = _MockProvider()
    proxy = _proxy(provider.base_url)
    try:
        statuses = [_post(proxy) for _ in range(25)]
        assert statuses[:24] == [200] * 24
        assert statuses[24] == 429
        assert provider.count == 24
        snapshot = proxy.ledger.snapshot()
        assert snapshot["used"] == 24
        assert snapshot["remaining"] == 0
    finally:
        proxy.stop()
        provider.stop()


def test_concurrent_requests_cannot_exceed_budget() -> None:
    provider = _MockProvider()
    proxy = _proxy(provider.base_url)
    try:
        with ThreadPoolExecutor(max_workers=16) as pool:
            statuses = list(pool.map(lambda _: _post(proxy), range(40)))
        assert statuses.count(200) == 24
        assert statuses.count(429) == 16
        assert provider.count == 24
    finally:
        proxy.stop()
        provider.stop()


def test_upstream_failure_and_client_retry_are_counted() -> None:
    provider = _MockProvider(status=500)
    proxy = _proxy(provider.base_url)
    try:
        assert _post(proxy) == 500
        assert _post(proxy) == 500
        assert provider.count == 2
        assert proxy.ledger.snapshot()["used"] == 2
    finally:
        proxy.stop()
        provider.stop()


def test_budget_ledger_failure_fails_closed() -> None:
    provider = _MockProvider()
    proxy = _proxy(provider.base_url)
    try:
        def broken(**_kwargs):
            raise RuntimeError("ledger unavailable")

        proxy.ledger.try_acquire = broken  # type: ignore[method-assign]
        assert _post(proxy) == 503
        assert provider.count == 0
    finally:
        proxy.stop()
        provider.stop()


def test_agent_and_activevln_ledgers_are_independent() -> None:
    agent = RequestBudgetLedger(24, run_id="agent")
    active = RequestBudgetLedger(12, run_id="activevln")
    for _ in range(12):
        assert active.try_acquire()
    assert not active.try_acquire()
    for _ in range(24):
        assert agent.try_acquire()
    assert not agent.try_acquire()
    assert active.snapshot()["used"] == 12
    assert agent.snapshot()["used"] == 24
    assert active.snapshot()["remaining"] == 0
    assert agent.snapshot()["remaining"] == 0


def test_no_request_body_is_logged() -> None:
    provider = _MockProvider()
    proxy = _proxy(provider.base_url)
    try:
        _post(proxy)
        status = proxy.status()
        assert status["records"][-1]["status"] == 200
        assert "request" not in status["records"][-1]
    finally:
        proxy.stop()
        provider.stop()


def test_langchain_chat_model_uses_the_budget_proxy() -> None:
    from langchain_openai import ChatOpenAI

    provider = _MockProvider()
    proxy = _proxy(provider.base_url)
    try:
        model = ChatOpenAI(
            model="mock-model",
            base_url=proxy.base_url,
            api_key="budget-proxy",
            max_retries=0,
            timeout=10,
        )
        response = model.invoke("hello")
        assert response.content == "ok"
        assert provider.count == 1
        assert proxy.ledger.snapshot()["used"] == 1
    finally:
        proxy.stop()
        provider.stop()


def test_proxy_restart_does_not_reset_consumed_budget(tmp_path) -> None:
    provider = _MockProvider()
    ledger_path = tmp_path / "ledger.json"
    proxy = LlmBudgetProxyServer(BudgetProxyConfig(
        upstream_base_url=provider.base_url,
        max_requests=2,
        run_id="restart-test",
        ledger_path=str(ledger_path))).start()
    try:
        assert _post(proxy) == 200
        assert _post(proxy) == 200
    finally:
        proxy.stop()
    # A restarted proxy with the same persisted ledger cannot resume.
    restarted = LlmBudgetProxyServer(BudgetProxyConfig(
        upstream_base_url=provider.base_url,
        max_requests=2,
        run_id="restart-test",
        ledger_path=str(ledger_path))).start()
    try:
        assert _post(restarted) == 429
        assert provider.count == 2
        assert restarted.ledger.snapshot()["used"] == 2
    finally:
        restarted.stop()
        provider.stop()


def test_non_inference_post_is_refused_before_upstream() -> None:
    provider = _MockProvider()
    proxy = _proxy(provider.base_url)
    try:
        request = urllib.request.Request(
            proxy.base_url + "/embeddings",
            data=b"{}", headers={"Content-Type": "application/json"},
            method="POST")
        try:
            with urllib.request.urlopen(request, timeout=10):
                status = 200
        except urllib.error.HTTPError as exc:
            status = exc.code
        assert status == 403
        assert provider.count == 0
        assert proxy.ledger.snapshot()["used"] == 0
    finally:
        proxy.stop()
        provider.stop()
