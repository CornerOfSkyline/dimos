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
from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
import concurrent.futures
import json
import os
import threading
import time
from typing import TYPE_CHECKING, Any, NamedTuple
import uuid

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import Field
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
import uvicorn

from dimos.agents.annotation import skill
from dimos.agents.capabilities import CapabilityRegistry
from dimos.agents.mcp import tool_stream
from dimos.agents.mcp.constants import (
    BACKGROUND_SKILL_RPC_TIMEOUT,
    DEFAULT_MCP_PORT,
    mcp_url,
)
from dimos.agents.skill_result import SkillResult
from dimos.core.core import rpc
from dimos.core.module import Module, ModuleConfig
from dimos.core.rpc_client import RpcCall, RPCClient
from dimos.core.transport_factory import make_transport
from dimos.utils.logging_config import setup_logger
from dimos.utils.safe_thread_map import safe_thread_map

if TYPE_CHECKING:
    from dimos.core.module import SkillInfo

logger = setup_logger()


_SSE_KEEPALIVE_INTERVAL = 20.0  # seconds

# How long a `tools/call` waits for a capability held by a short, self-completing
# (instant) skill before refusing. Well under the MCP client's 120s HTTP timeout.
# Background holders run until stopped, so they are never waited on (see
# `_can_wait` in `_handle_tools_call`).
DEFAULT_CAP_ACQUIRE_TIMEOUT = 30.0  # seconds

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["POST", "GET"],
    allow_headers=["*"],
)
app.state.skills = []
app.state.skills_by_name = {}
app.state.rpc_calls = {}
app.state.sse_queues = []
app.state.event_loop = None
app.state.cap_registry = CapabilityRegistry()
app.state.cap_acquire_timeout = DEFAULT_CAP_ACQUIRE_TIMEOUT


def _jsonrpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_result_text(req_id: Any, text: str) -> dict[str, Any]:
    return _jsonrpc_result(req_id, {"content": [{"type": "text", "text": text}]})


def _jsonrpc_tool_error(req_id: Any, text: str) -> dict[str, Any]:
    """Tool-call result flagged as failed (MCP ``isError``), with ``text`` as its content."""
    return _jsonrpc_result(req_id, {"content": [{"type": "text", "text": text}], "isError": True})


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _encode_tool_result(req_id: Any, result: Any) -> dict[str, Any]:
    """Render a skill result in MCP content/structuredContent form."""
    if isinstance(result, SkillResult):
        content = result.agent_encode()
        structured = result.to_json()
        try:
            json.dumps(structured, allow_nan=False)
        except ValueError:
            logger.warning("MCP tool result has no strict JSON form", error=str(structured)[:120])
            return _jsonrpc_result(req_id, {"content": content})
        return _jsonrpc_result(req_id, {"content": content, "structuredContent": structured})
    if hasattr(result, "agent_encode"):
        return _jsonrpc_result(req_id, {"content": result.agent_encode()})
    return _jsonrpc_result_text(req_id, str(result))


def _handle_initialize(req_id: Any) -> dict[str, Any]:
    return _jsonrpc_result(
        req_id,
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {"tools": {}, "logging": {}},
            "serverInfo": {"name": "dimensional", "version": "1.0.0"},
        },
    )


def _handle_tools_list(req_id: Any, skills: list[SkillInfo]) -> dict[str, Any]:
    tools = []

    for s in skills:
        schema = json.loads(s.args_schema)
        description = schema.pop("description", None)
        schema.pop("title", None)
        tool: dict[str, Any] = {"name": s.func_name, "inputSchema": schema}
        if description:
            tool["description"] = description
        if s.uses or s.lifecycle != "instant":
            tool["_meta"] = {
                "dimos/uses": list(s.uses),
                "dimos/lifecycle": s.lifecycle,
            }
        tools.append(tool)

    return _jsonrpc_result(req_id, {"tools": tools})


# A stop tool's purpose is to end what holds the very capability it declares,
# so the plain acquire path deadlocks against it ("capability busy"). Each
# background skill pairs with a stop tool that unwinds it and releases the
# hold; this maps holder -> that stop tool. Skills without a stop tool of
# their own are covered by stop_navigation, which cancels the planner goal
# every navigation skill ultimately rides.
_HOLDER_STOP_TOOLS: dict[str, str] = {
    "stream_vln": "stop_stream_vln",
    "active_vln": "stop_active_vln",
    "navigate_with_vln": "stop_vln",
    "execute_vln_recovery_option": "stop_vln",
    "navigate_with_text": "stop_navigation",
    "begin_exploration": "end_exploration",
    "start_patrol": "stop_patrol",
    "follow_person": "stop_following",
    "look_out_for": "stop_looking_out",
}


class _PreemptOutcome(NamedTuple):
    stopper: str | None
    result: Any
    error: Exception | None
    executed: bool
    released: bool


class _AdmissionCancellationGuard:
    """Coordinate cancellation while an admission acquire runs in another thread.

    ``run_in_executor`` cannot stop an already-running registry acquire when the
    awaiting handler task is cancelled. The handler sets ``cancelled`` and
    atomically aborts its provisional exact token immediately; if the executor
    completes the acquire later, it checks the same cancellation marker and
    aborts its own late provisional token. Both sides use the registry's exact
    token atomic abort, so no orphan provisional hold survives either order and
    a stale token cannot affect a newer holder.
    """

    def __init__(
        self, registry: CapabilityRegistry, capability: str, token: str
    ) -> None:
        self._registry = registry
        self._capability = capability
        self._token = token
        self._lock = threading.Lock()
        self._cancelled = False

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
        self._registry.abort_if_uncommitted(self._capability, self._token)

    def finish_acquire(self, *, acquired: bool) -> None:
        if not acquired:
            return
        with self._lock:
            cancelled = self._cancelled
        if cancelled:
            self._registry.abort_if_uncommitted(
                self._capability, self._token
            )


async def _preempt_capability_holders(
    stop_tool_name: str,
    holder: str,
    capability: str | None = None,
    holder_token: str | None = None,
) -> _PreemptOutcome:
    """Stop the skill *holder* so a conflicting stop tool can acquire.

    Calls the holder's paired stop skill at most once, with the exact holder
    acquire token as its stop target, then waits for that exact token to leave
    the registry. It never treats timeout as release and never stops a newer
    invocation that has taken over the holder name.
    """
    cap_registry: CapabilityRegistry = app.state.cap_registry
    rpc_calls: dict[str, RpcCall] = app.state.rpc_calls
    stopper = _HOLDER_STOP_TOOLS.get(holder)
    if stopper is None or stopper not in rpc_calls:
        return _PreemptOutcome(stopper, None, None, False, False)
    if holder_token and capability and not cap_registry.holds(capability, holder_token):
        logger.info(
            "Stop tool preemption skipped; original holder token already released",
            tool=stop_tool_name,
            holder=holder,
        )
        return _PreemptOutcome(stopper, None, None, False, True)
    context: dict[str, Any] = {"meta": {}}
    if holder_token:
        context["target_acquire_token"] = holder_token
    logger.info("Stop tool preempting capability holder", tool=stop_tool_name, holder=holder)
    result: Any = None
    error: Exception | None = None
    try:
        result = await asyncio.get_event_loop().run_in_executor(
            None, lambda: rpc_calls[stopper](_mcp_context=context)
        )
    except Exception as exc:
        logger.exception("Preempt stop call failed", stopper=stopper)
        error = exc

    if error is not None:
        if holder_token and capability:
            released = not cap_registry.holds(capability, holder_token)
        else:
            released = holder not in cap_registry.snapshot().values()
        return _PreemptOutcome(stopper, result, error, True, released)

    # Background skills unwind between planner steps; typically a couple of
    # seconds. Bounded so a wedged skill cannot stall the stop tool forever.
    released = False
    for _ in range(24):
        if holder_token and capability:
            if not cap_registry.holds(capability, holder_token):
                released = True
                break
        elif holder not in cap_registry.snapshot().values():
            released = True
            break
        await asyncio.sleep(0.25)
    return _PreemptOutcome(stopper, result, error, True, released)


async def _handle_tools_call(
    req_id: Any, params: dict[str, Any], rpc_calls: dict[str, RpcCall]
) -> dict[str, Any]:
    name = params.get("name", "")
    args = params.get("arguments") or {}
    meta = params.get("_meta") or {}

    progress_token = meta.get("progressToken")

    rpc_call = rpc_calls.get(name)
    if rpc_call is None:
        logger.warning("MCP tool not found", tool=name)
        return _jsonrpc_tool_error(req_id, f"Tool not found: {name}")

    skill_info = app.state.skills_by_name.get(name)
    uses: list[str] = list(skill_info.uses) if skill_info is not None else []
    lifecycle = skill_info.lifecycle if skill_info is not None else "instant"
    background_commit_required = bool(
        getattr(skill_info, "background_commit_required", False)
    )
    authority_commit_required = bool(
        getattr(skill_info, "authority_commit_required", False)
        or background_commit_required
    )
    allow_same_tool_takeover = bool(
        getattr(skill_info, "allow_same_tool_takeover", True)
    )
    cap_registry: CapabilityRegistry = app.state.cap_registry

    # A per-invocation token scopes the capability hold, so a stale invocation's
    # teardown can't release a hold that a newer same-tool invocation took over.
    acquire_token = uuid.uuid4().hex
    admission_guard = (
        _AdmissionCancellationGuard(cap_registry, uses[0], acquire_token)
        if authority_commit_required and uses
        else None
    )
    preempt_outcome: _PreemptOutcome | None = None
    preempt_acquired = False
    if uses:
        # Capture the holder token(s) as observed at request arrival. A newer
        # same-tool invocation that takes over after this point must not be
        # accidentally stopped by this preemption.
        holder_tokens_before = {
            capability: cap_registry.holder_token(capability)
            for capability in uses
        }

        def _can_wait(holder: str) -> bool:
            # Holders with a paired stop tool (background tasks and the
            # long-running instant recovery invocation) must be explicitly
            # stopped/waited by the caller; refusing immediately avoids a
            # 30 s conflict timeout and lets stop tools enter preemption.
            if holder in _HOLDER_STOP_TOOLS:
                return False
            # Wait only on short self-completing instant holders.
            info = app.state.skills_by_name.get(holder)
            return (info.lifecycle if info is not None else "instant") != "background"

        def _acquire() -> Any:
            return cap_registry.acquire(
                uses,
                tool_name=name,
                token=acquire_token,
                timeout=app.state.cap_acquire_timeout,
                can_wait=_can_wait,
                allow_same_tool_takeover=allow_same_tool_takeover,
                committed=not authority_commit_required,
            )

        def _acquire_guarded() -> Any:
            conflict = _acquire()
            if admission_guard is not None:
                admission_guard.finish_acquire(acquired=conflict is None)
            return conflict

        async def _await_acquire() -> Any:
            try:
                return await asyncio.get_event_loop().run_in_executor(
                    None, _acquire_guarded
                )
            except asyncio.CancelledError:
                if admission_guard is not None:
                    try:
                        admission_guard.cancel()
                    except Exception:
                        logger.exception(
                            "MCP admission cancellation cleanup failed",
                            tool=name,
                            token=acquire_token[:8],
                        )
                raise

        # Run the (possibly blocking) acquire off the event loop so waiting for a
        # busy capability doesn't stall the server. The cancellation guard closes
        # both races: the handler aborts an already-acquired provisional token,
        # and the executor thread aborts a late acquisition it still completes.
        conflict = await _await_acquire()
        if conflict is not None and name.startswith(("stop_", "end_")):
            # A stop tool exists to end what holds the capability; refusing it
            # for that conflict is the exact deadlock it should break. Stop the
            # holder first, then retry the acquire below.
            cap, holder = conflict
            holder_token = holder_tokens_before.get(cap)
            if holder_token is None:
                holder_token = cap_registry.holder_token(cap)
            outcome = await _preempt_capability_holders(
                name, holder, cap, holder_token
            )
            if outcome.stopper == name and outcome.executed:
                # The paired stopper is the requested stop tool itself: its
                # first result is authoritative and must not be replaced by a
                # second invocation returning NO_ACTIVE_TASK.
                preempt_outcome = outcome
                if outcome.error is None and outcome.released:
                    conflict = await _await_acquire()
                    if conflict is None:
                        preempt_acquired = True
                    else:
                        # A newer holder appeared; do not stop it and still
                        # return the first stop result truthfully.
                        conflict = None
                else:
                    conflict = None
            else:
                conflict = await _await_acquire()
        if conflict is not None:
            cap, holder = conflict
            logger.info(
                "MCP tool refused (capability busy)",
                tool=name,
                cap=cap,
                holder=holder,
                snapshot=cap_registry.snapshot(),
            )
            # A background holder has a stop tool to call; an instant holder is
            # waited on above, so reaching here means it outlasted the timeout.
            holder_info = app.state.skills_by_name.get(holder)
            holder_lifecycle = holder_info.lifecycle if holder_info is not None else "instant"
            if not allow_same_tool_takeover and holder == name:
                return _jsonrpc_result_text(
                    req_id,
                    f"Cannot start '{name}': a {name} invocation is already in "
                    f"progress and capability '{cap}' is held by '{holder}'. "
                    "Call the appropriate stop tool first, then retry.",
                )
            if holder_lifecycle == "background":
                advice = "Call the appropriate stop tool first, then retry."
            else:
                advice = "It is taking longer than expected; wait a moment and then retry."
            return _jsonrpc_result_text(
                req_id,
                f"Cannot start '{name}': capability '{cap}' is held by '{holder}'. {advice}",
            )

    logger.info("MCP tool call", tool=name, args=args, progress_token=progress_token)
    t0 = time.monotonic()

    if preempt_outcome is not None and preempt_outcome.error is not None:
        return _jsonrpc_tool_error(
            req_id,
            f"Error running tool '{name}': "
            f"{type(preempt_outcome.error).__name__}: {preempt_outcome.error}",
        )

    # _mcp_context is a reserved kwarg consumed by the `@skill` wrapper; it never
    # reaches the user-visible skill signature. The caller's whole _meta rides
    # along as `meta`, so a skill can read who called it. The acquire token rides
    # along so a background skill's ToolStream can stamp it on its stop frame.
    call_kwargs = dict(args)
    mcp_context: dict[str, Any] = {"meta": meta}
    if progress_token is not None:
        mcp_context["progress_token"] = progress_token
    if uses:
        mcp_context["acquire_token"] = acquire_token
    if background_commit_required:
        mcp_context["require_background_commit"] = True
    if authority_commit_required:
        mcp_context["require_authority_commit"] = True
    call_kwargs["_mcp_context"] = mcp_context

    # Capability holds acquired by this handler start provisional for skills
    # with an authority-commit protocol. Only the worker's positive commit (or
    # an ordinary legacy/stream lifecycle) transfers ownership; every handler
    # exit path finalizes a still-provisional hold through one atomic registry
    # operation so a late worker commit and this cleanup are mutually exclusive.
    caps_provisional = False
    try:
        if preempt_outcome is not None:
            result = preempt_outcome.result
            caps_provisional = preempt_acquired
        else:
            caps_provisional = bool(uses)
            try:
                result = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: rpc_call(**call_kwargs)
                )
            except Exception as e:
                logger.exception(
                    "MCP tool error",
                    tool=name,
                    duration=f"{time.monotonic() - t0:.3f}s",
                )
                if authority_commit_required:
                    # An RPC failure (timeout/transport error) is not evidence
                    # that actual motion ended. Leave the atomic disposition to
                    # the finally block and report honest uncertainty.
                    return _jsonrpc_tool_error(
                        req_id,
                        f"Error running tool '{name}': {type(e).__name__}: {e}; "
                        "the invocation outcome is uncertain: authority was not "
                        "released by this RPC failure and the task may still be "
                        "running. Query status or call the stop tool instead of "
                        "restarting.",
                    )
                return _jsonrpc_tool_error(
                    req_id, f"Error running tool '{name}': {type(e).__name__}: {e}"
                )
            if lifecycle == "background" and not authority_commit_required:
                # Legacy background skills hand ownership to their stream.
                caps_provisional = False

        duration = f"{time.monotonic() - t0:.3f}s"
        logger.info(
            "MCP tool done",
            tool=name,
            duration=duration,
            response=str(result)[:200],
        )
        return _encode_tool_result(req_id, result)
    finally:
        if caps_provisional and uses:
            if authority_commit_required:
                # Mutually exclusive with a concurrent worker commit: preserves
                # a committed exact token, removes a provisional exact token,
                # and never touches a newer holder token.
                cap_registry.abort_if_uncommitted(uses[0], acquire_token)
            else:
                cap_registry.release_by_token(acquire_token)

async def handle_request(
    request: dict[str, Any],
    skills: list[SkillInfo],
    rpc_calls: dict[str, Any],
) -> dict[str, Any] | None:
    """Handle a single MCP JSON-RPC request.

    Returns None for JSON-RPC notifications (no ``id``), which must not
    receive a response.
    """
    method = request.get("method", "")
    params = request.get("params", {}) or {}
    req_id = request.get("id")

    # JSON-RPC notifications have no "id" -- the server must not reply.
    if "id" not in request:
        return None

    if method == "initialize":
        return _handle_initialize(req_id)
    if method == "tools/list":
        return _handle_tools_list(req_id, skills)
    if method == "tools/call":
        return await _handle_tools_call(req_id, params, rpc_calls)
    return _jsonrpc_error(req_id, -32601, f"Unknown: {method}")


@app.post("/mcp")
async def mcp_endpoint(request: Request) -> Response:
    raw = await request.body()
    try:
        body = json.loads(raw)
    except Exception:
        logger.exception("POST /mcp JSON parse failed")
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
            status_code=400,
        )

    result = await handle_request(body, request.app.state.skills, request.app.state.rpc_calls)

    if result is None:
        return Response(status_code=204)
    return JSONResponse(result)


def _sse_frame(data: dict[str, Any]) -> str:
    """Format a JSON-RPC message as an SSE ``event: message`` frame."""
    return f"event: message\ndata: {json.dumps(data)}\n\n"


def _fan_out_to_sse_queues(msg: dict[str, Any]) -> None:
    """LCM subscriber callback: forward a tool-stream frame to every active SSE client.

    Also releases capabilities held by a background skill when its tool-stream
    closes (signaled by a ``dimos/tool_stopped`` frame).
    """
    if msg.get("method") == tool_stream.TOOL_STREAM_STOPPED_METHOD:
        params = msg.get("params") or {}
        token = params.get("token")
        if token:
            released = app.state.cap_registry.release_by_token(token)
            if released:
                logger.info(
                    "Capabilities released on tool-stream stop",
                    holder=params.get("tool_name"),
                    token=token,
                    released=released,
                )
    loop = app.state.event_loop
    if loop is None:
        return
    for queue in list(app.state.sse_queues):
        try:
            asyncio.run_coroutine_threadsafe(queue.put(msg), loop)
        except RuntimeError:
            pass


@app.get("/mcp")
async def mcp_sse_endpoint() -> StreamingResponse:
    """Persistent server-to-client SSE channel for MCP notifications.

    This is the Streamable-HTTP transport's out-of-band channel for
    server-initiated messages.  Every tool-stream update is fanned out here,
    so the subscription is live for the full client session and independent
    of any particular ``tools/call`` request.
    """
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    # Remember the loop so the LCM subscriber (running on an LCM thread)
    # can schedule queue.put via run_coroutine_threadsafe.
    app.state.event_loop = asyncio.get_running_loop()
    app.state.sse_queues.append(queue)

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            # Initial comment flushes the response headers and unblocks
            # any synchronous client that's waiting on iter_lines().
            yield ": connected\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=_SSE_KEEPALIVE_INTERVAL)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if msg is None:
                    return
                yield _sse_frame(msg)
        except asyncio.CancelledError:
            pass
        finally:
            try:
                app.state.sse_queues.remove(queue)
            except ValueError:
                pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


class McpServerConfig(ModuleConfig):
    host: str = Field(default_factory=lambda m: m["g"].listen_host)
    port: int = Field(default=DEFAULT_MCP_PORT, ge=1, le=65535)


class McpServer(Module):
    config: McpServerConfig
    _uvicorn_server: uvicorn.Server | None = None
    _serve_future: concurrent.futures.Future[None] | None = None
    _tool_stream_cleanup: Callable[[], None] | None = None

    @rpc
    def start(self) -> None:
        super().start()
        self._start_server()
        self._tool_stream_cleanup = tool_stream.subscribe(_fan_out_to_sse_queues)

    @rpc
    def stop(self) -> None:
        if self._tool_stream_cleanup is not None:
            self._tool_stream_cleanup()
            self._tool_stream_cleanup = None

        for queue in list(app.state.sse_queues):
            try:
                queue.put_nowait(None)
            except Exception:
                pass
        app.state.sse_queues.clear()

        if self._uvicorn_server:
            self._uvicorn_server.should_exit = True
            loop = self._loop
            if loop is not None and self._serve_future is not None:
                self._serve_future.result(timeout=5.0)
            self._uvicorn_server = None
            self._serve_future = None
        super().stop()

    @rpc
    def on_system_modules(self, modules: list[RPCClient]) -> None:
        # TODO: this is a bit hacky, also not thread-safe
        assert self.rpc is not None
        # One RPC per module, in parallel: a worker still warming up blocks
        # its call on the langchain import.
        per_module = safe_thread_map(modules, lambda module: module.get_skills() or [])
        app.state.skills = [skill_info for skills in per_module for skill_info in skills]
        app.state.skills_by_name = {s.func_name: s for s in app.state.skills}
        app.state.rpc_calls = {
            skill_info.func_name: RpcCall(
                None,
                self.rpc,
                skill_info.func_name,
                skill_info.class_name,
                [],
                # A background skill's worker call runs as long as the task
                # (VLN episodes: minutes). The default 120 s RPC timeout
                # would fire mid-run, return a spurious error to the caller,
                # and release the capability token while the worker still
                # drives the robot. Instant skills keep the default.
                rpc_timeout=BACKGROUND_SKILL_RPC_TIMEOUT
                if skill_info.lifecycle == "background"
                else None,
            )
            for skill_info in app.state.skills
        }

    @skill
    def server_status(self) -> str:
        """Get MCP server status: main process PID, deployed modules, and skill count."""
        from dimos.core.run_registry import get_most_recent

        skills: list[SkillInfo] = app.state.skills
        modules = list(dict.fromkeys(s.class_name for s in skills))
        entry = get_most_recent()
        pid = entry.pid if entry else os.getpid()
        return json.dumps(
            {
                "pid": pid,
                "modules": modules,
                "skills": [s.func_name for s in skills],
            }
        )

    @skill
    def list_modules(self) -> str:
        """List deployed modules and their skills."""
        skills: list[SkillInfo] = app.state.skills
        modules: dict[str, list[str]] = {}
        for s in skills:
            modules.setdefault(s.class_name, []).append(s.func_name)
        return json.dumps({"modules": modules})

    @skill
    def agent_send(self, message: str) -> str:
        """Send a message to the running DimOS agent over the active transport."""
        if not message:
            raise ValueError("Message cannot be empty")

        transport = make_transport("/human_input")
        try:
            transport.start()
            transport.publish(message)
            return f"Message sent to agent: {message[:100]}"
        finally:
            transport.stop()

    @rpc
    def mcp_url(self) -> str:
        """The HTTP endpoint for clients on this host."""
        return mcp_url(self.config.host, self.config.port)

    @rpc
    def capability_held_by_token(self, capability: str, token: str) -> bool:
        """Report whether the exact invocation token still holds a capability."""
        if not token:
            raise ValueError("capability token is required")
        registry = getattr(app.state, "cap_registry", None)
        if registry is None:
            raise RuntimeError("capability registry unavailable")
        return bool(registry.holds(capability, token))

    @rpc
    def commit_background_capability(self, capability: str, token: str) -> bool:
        """Confirm that a background invocation accepted its provisional hold."""
        if not capability or not token:
            raise ValueError("capability and token are required")
        registry = getattr(app.state, "cap_registry", None)
        if registry is None:
            raise RuntimeError("capability registry unavailable")
        return bool(registry.commit(capability, token))

    @rpc
    def release_capability_token(self, capability: str, token: str) -> bool:
        """Release only this exact invocation's own capability hold."""
        if not capability or not token:
            raise ValueError("capability and token are required")
        registry = getattr(app.state, "cap_registry", None)
        if registry is None:
            raise RuntimeError("capability registry unavailable")
        if not registry.holds(capability, token):
            return False
        return capability in registry.release_by_token(token)

    def _start_server(self) -> None:
        config = uvicorn.Config(
            app, host=self.config.host, port=self.config.port, log_level="warning", access_log=False
        )
        server = uvicorn.Server(config)
        self._uvicorn_server = server
        loop = self._loop
        assert loop is not None
        self._serve_future = asyncio.run_coroutine_threadsafe(server.serve(), loop)
