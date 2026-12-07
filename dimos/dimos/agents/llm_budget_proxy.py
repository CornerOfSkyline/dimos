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

"""M3-04E2-LIVE-01: per-run LLM request budget gate.

The budget is enforced at an HTTP boundary: the Agent's OpenAI provider points
at this local proxy, and the proxy atomically reserves a request *before*
forwarding it upstream.  A request beyond the budget returns 429 without an
upstream call; upstream failures, timeouts and client retries each consume a
reservation.  A ledger error fails closed.

The same `RequestBudgetLedger` is used by the Reference ActiveVLN skill for
its independent 12-request budget.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from dimos.core.core import rpc
from dimos.core.module import Module, ModuleConfig


class BudgetExhausted(RuntimeError):
    """The request would exceed the frozen per-run budget."""


class RequestBudgetLedger:
    """A thread-safe, per-run request ledger."""

    def __init__(self, max_requests: int, *, run_id: str = "",
                 label: str = "llm") -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be >= 1")
        self.max_requests = int(max_requests)
        self.run_id = run_id
        self.label = label
        self._lock = threading.Lock()
        self._used = 0
        self._attempts: list[dict[str, Any]] = []
        self._closed = False

    def try_acquire(self, *, metadata: dict[str, Any] | None = None
                    ) -> bool:
        """Atomically reserve one request; False when exhausted."""
        with self._lock:
            if self._closed:
                raise RuntimeError(f"budget ledger {self.label!r} is closed")
            if self._used >= self.max_requests:
                return False
            self._used += 1
            self._attempts.append({
                "index": self._used,
                "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "metadata": metadata or {},
            })
            return True

    def acquire(self, *, metadata: dict[str, Any] | None = None) -> int:
        if not self.try_acquire(metadata=metadata):
            raise BudgetExhausted(
                f"{self.label} request budget exhausted "
                f"({self.max_requests} per run)")
        return self._used

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "label": self.label,
                "run_id": self.run_id,
                "max_requests": self.max_requests,
                "used": self._used,
                "remaining": max(0, self.max_requests - self._used),
                "closed": self._closed,
                "attempts": list(self._attempts),
            }

    def close(self) -> None:
        with self._lock:
            self._closed = True


@dataclass
class BudgetProxyConfig:
    upstream_base_url: str
    upstream_api_key: str = ""
    max_requests: int = 24
    run_id: str = ""
    host: str = "127.0.0.1"
    port: int = 0
    timeout_s: float = 120.0
    log_path: str | None = None


class _ProxyHandler(BaseHTTPRequestHandler):
    server_version = "DimosBudgetProxy/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Keep the standard library from writing unredacted request lines.
        return

    @property
    def _state(self) -> "_ProxyState":
        return self.server.state  # type: ignore[attr-defined]

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _forward(self, *, count: bool) -> None:
        state = self._state
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length) if length else b""
        if count:
            try:
                allowed = state.ledger.try_acquire(metadata={
                    "path": self.path,
                    "method": self.command,
                })
            except Exception as exc:
                state.record(status=503, error=f"{type(exc).__name__}: {exc}")
                self._json(503, {"error": "budget_ledger_failure",
                                 "detail": str(exc)})
                return
            if not allowed:
                state.record(status=429, error="budget_exhausted")
                self._json(429, {"error": "budget_exhausted",
                                 "budget": state.ledger.snapshot()})
                return
        upstream_base = state.upstream_base_url.rstrip("/")
        upstream_path = self.path
        if upstream_base.endswith("/v1") and upstream_path.startswith("/v1"):
            upstream_path = upstream_path[3:]
        upstream = upstream_base + upstream_path
        parts = urlsplit(upstream)
        connection_cls = (HTTPSConnection if parts.scheme == "https"
                          else HTTPConnection)
        connection = connection_cls(parts.hostname or "", parts.port,
                                    timeout=state.timeout_s)
        path = parts.path + (("?" + parts.query) if parts.query else "")
        headers = {"Content-Type": self.headers.get(
            "Content-Type", "application/json")}
        if state.upstream_api_key:
            headers["Authorization"] = f"Bearer {state.upstream_api_key}"
        try:
            connection.request(self.command, path, body=body, headers=headers)
            response = connection.getresponse()
            payload = response.read()
            status = response.status
        except Exception as exc:
            state.record(status=502, error=f"{type(exc).__name__}: {exc}")
            self._json(502, {"error": "upstream_failure",
                             "detail": f"{type(exc).__name__}: {exc}"})
            return
        finally:
            try:
                connection.close()
            except Exception:
                pass
        state.record(status=status, upstream_status=status)
        self.send_response(status)
        self.send_header("Content-Type", response.getheader(
            "Content-Type", "application/json"))
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] in (
                "/v1/chat/completions", "/v1/responses"):
            self._forward(count=True)
        else:
            self._forward(count=False)

    def do_GET(self) -> None:  # noqa: N802
        # Model listing / health probes are not inference requests.
        self._forward(count=False)


@dataclass
class _ProxyState:
    ledger: RequestBudgetLedger
    upstream_base_url: str
    upstream_api_key: str
    timeout_s: float
    log_path: Path | None = None
    records: list[dict[str, Any]] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def record(self, **payload: Any) -> None:
        with self.lock:
            entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     **payload,
                     "used": self.ledger.snapshot()["used"]}
            self.records.append(entry)
            if self.log_path is not None:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a") as handle:
                    handle.write(json.dumps(entry, sort_keys=True) + "\n")


class LlmBudgetProxyServer:
    """Threaded local HTTP proxy with a single per-run ledger."""

    def __init__(self, config: BudgetProxyConfig,
                 ledger: RequestBudgetLedger | None = None) -> None:
        self.config = config
        self.ledger = ledger or RequestBudgetLedger(
            config.max_requests, run_id=config.run_id, label="agent_llm")
        self._state = _ProxyState(
            ledger=self.ledger,
            upstream_base_url=config.upstream_base_url,
            upstream_api_key=config.upstream_api_key,
            timeout_s=float(config.timeout_s),
            log_path=Path(config.log_path) if config.log_path else None)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        if self._httpd is None:
            raise RuntimeError("proxy not started")
        return int(self._httpd.server_address[1])

    @property
    def base_url(self) -> str:
        return f"http://{self.config.host}:{self.port}/v1"

    def start(self) -> "LlmBudgetProxyServer":
        if self._httpd is not None:
            return self
        self._httpd = ThreadingHTTPServer(
            (self.config.host, self.config.port), _ProxyHandler)
        self._httpd.daemon_threads = True
        self._httpd.request_queue_size = 128
        self._httpd.state = self._state  # type: ignore[attr-defined]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, daemon=True,
            name="dimos-llm-budget-proxy")
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        self.ledger.close()

    def status(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url if self._httpd is not None else None,
            "budget": self.ledger.snapshot(),
            "records": list(self._state.records),
        }


class AgentLlmBudgetConfig(ModuleConfig):
    max_requests: int = 24
    listen_port: int = 0
    upstream_base_url: str = ""
    upstream_api_key_env: str = "ANTHROPIC_AUTH_TOKEN"
    run_id: str = "m3-04e2-agent"
    log_path: str = ""


class AgentLlmBudgetModule(Module):
    """Starts the per-run Agent LLM proxy and points OpenAI at it."""

    config: AgentLlmBudgetConfig

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._proxy: LlmBudgetProxyServer | None = None

    @rpc
    def start(self) -> None:
        super().start()
        upstream = self.config.upstream_base_url
        if not upstream:
            base = os.environ.get("ANTHROPIC_BASE_URL", "").rstrip("/")
            upstream = (base + "/v1") if base else ""
        if not upstream:
            raise RuntimeError("Agent LLM upstream base URL is not configured")
        key = os.environ.get(self.config.upstream_api_key_env, "")
        self._proxy = LlmBudgetProxyServer(BudgetProxyConfig(
            upstream_base_url=upstream,
            upstream_api_key=key,
            max_requests=int(self.config.max_requests),
            run_id=self.config.run_id,
            port=int(self.config.listen_port),
            log_path=self.config.log_path or None)).start()
        # The Agent's ChatOpenAI reads these at model-construction time.
        os.environ["OPENAI_BASE_URL"] = self._proxy.base_url
        os.environ.setdefault("OPENAI_API_KEY", "budget-proxy")
        os.environ["DIMOS_AGENT_LLM_BUDGET"] = str(
            self.config.max_requests)

    @rpc
    def stop(self) -> None:
        if self._proxy is not None:
            self._proxy.stop()
            self._proxy = None
        super().stop()

    @rpc
    def get_agent_llm_budget_status(self) -> dict[str, Any]:
        if self._proxy is None:
            return {"error": "budget_proxy_not_started"}
        return self._proxy.status()