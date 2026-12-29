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

from collections.abc import Callable, Iterator
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import threading
from threading import Event, RLock, Thread
import time
from typing import Any
import uuid
import warnings

from langchain_core._api.deprecation import LangChainPendingDeprecationWarning

# Importing langchain_core un-mutes its pending-deprecation warnings, so this ignore
# must be registered after that import to take precedence. It silences the noisy
# `allowed_objects` warning emitted when langchain.agents pulls in langgraph.checkpoint.
warnings.filterwarnings("ignore", category=LangChainPendingDeprecationWarning)

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.messages.base import BaseMessage
from langchain_core.tools import StructuredTool, ToolException
from langgraph.graph.state import CompiledStateGraph
from reactivex.disposable import Disposable
import requests

from dimos.agents.base_agent import BaseAgent
from dimos.agents.llm_trace import tracing_http_client
from dimos.agents.mcp import tool_stream
from dimos.agents.mcp.constants import (
    GENERATED_AT_KEY,
    INVOCATION_STARTED_KEY,
    MESSAGE_KIND_KEY,
    MESSAGE_KIND_TOOL_PROGRESS,
    MESSAGE_KIND_TOOL_RESULT,
    MESSAGE_KIND_USER_COMMAND,
    TOOL_ORIGIN_KEY,
    TOOL_RESULT_STALE_AFTER_S,
    TURN_FAILED_KEY,
)
from dimos.agents.mcp.mcp_adapter import McpError, checked_tool_content, tool_content_text
from dimos.agents.mcp.spec import McpServerSpec
from dimos.agents.system_prompt import SYSTEM_PROMPT
from dimos.agents.utils import pretty_print_langchain_message
from dimos.constants import DEFAULT_THREAD_JOIN_TIMEOUT
from dimos.core.core import rpc
from dimos.core.module import ModuleConfig
from dimos.core.rpc_client import RPCClient
from dimos.utils.logging_config import setup_logger
from dimos.utils.sequential_ids import SequentialIds

logger = setup_logger()

_RESPONSES_REASONING_MODEL_PREFIXES = ("gpt-5", "o1", "o3", "o4")
# How much of a failed turn's error message goes into the agent's history.
_FAILED_TURN_ERROR_CHARS = 300

# Tolerance absorbing within-turn clock jitter between an invocation stamp and
# a turn-open stamp (same thread, microseconds apart in practice).
_INVOCATION_TOLERANCE_S = 0.05

# Motion-authority classification for the product-turn guard (AUTH-GATE):
#
# A TOOL_RESULT-driven turn may not START robot motion; which tools count is
# decided by the McpServer's own declarations, not a hand list:
#
#   * tools/list's _meta["dimos/uses"] containing CAP_MOVEMENT with
#     lifecycle="background" => motion-start, auto (a newly registered
#     movement skill is protected with zero changes here);
#   * tools that move the robot without declaring CAP_MOVEMENT => explicit
#     supplement below, each with a reason;
#   * STOP tools (stop_/end_ prefix) are NEVER refused — the guard checks
#     the stop prefix FIRST, so even stop_active_vln (which does declare
#     CAP_MOVEMENT, as an instant tool, to preempt the holder) stays
#     callable from any turn, product-driven included.
_PRODUCT_TURN_MOTION_TOOLS = ("active_vln", "stream_vln")  # fallback if tools/list lacks meta

_PRODUCT_TURN_MOTION_TOOLS_EXTRA = (
    # Direct robot motion that does not (yet) declare CAP_MOVEMENT in its
    # skill definition; keep reasons current when the skill is touched.
    "move_to",  # relative/absolute position goal -> drives the planner
    "execute_sport_command",  # Unitree sport API passthrough (stand/jump/...)
)

_STOP_TOOL_PREFIXES = ("stop_", "end_")

# Tools whose arguments can ARM an automatic continuation (look_out_for's
# `then`): a TOOL_RESULT-driven turn may run the PERCEPTION but must not
# arm privileged side effects (a product-armed follow_person used to
# inherit user authority through dispatch_continuation). The strip list
# maps tool -> the parameter name carrying the continuation spec.
_CONTINUATION_ARMING_PARAMS: dict[str, str] = {"look_out_for": "then"}

# Stop tool -> the arming tool it cancels (not a uniform prefix relation:
# stop_looking_out stops look_out_for). Cancelling clears the
# continuation-authority ledger entry for that arming.
_STOP_CANCELS_ARMING: dict[str, str] = {"stop_looking_out": "look_out_for"}

# The one tool the AGENT must not see at all (P0-A): the agent messaging
# itself through /human_input mints a fresh USER_COMMAND — a product-driven
# turn could self-authorize any motion tool with it. External MCP clients
# keep calling McpServer.agent_send directly; the cockpit's chat keeps its
# own human_input path; neither goes through the agent's tool list.
_AGENT_EXCLUDED_TOOLS = ("agent_send",)


def _is_stop_tool(name: str) -> bool:
    return name.startswith(_STOP_TOOL_PREFIXES)


def _skill_confirmed_arming(result: dict[str, Any]) -> bool:
    """Whether a tools/call answer positively confirms an ARMING succeeded.

    FINAL-GATE: the ledger must key on the skill's own structured answer,
    never on the call having been issued. A confirming answer is
    SkillResult-shaped — its agent_encode text is the SkillResult JSON with
    ``metadata.armed`` true. Anything else (plain text, no metadata, armed
    false/absent, non-JSON) is NOT a confirmation: a legacy or third-party
    skill without the flag arms nothing (fail-safe conservative).
    """
    content = result.get("content")
    if not isinstance(content, list):
        return False
    for item in content:
        if not isinstance(item, dict) or item.get("type") != "text":
            continue
        text = item.get("text")
        if not isinstance(text, str):
            continue
        try:
            payload = json.loads(text)
        except ValueError:
            continue
        if isinstance(payload, dict):
            metadata = payload.get("metadata")
            if isinstance(metadata, dict) and metadata.get("armed") is True:
                return True
    return False


def _preload_agent_deps() -> None:
    import langchain.agents
    import langchain.chat_models  # noqa: F401
    import langchain_openai  # noqa: F401


def init_model(
    model_name: str,
    trace_dir: Path | None = None,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    max_retries: int | None = None,
) -> Any:
    """Initialize a model while preserving LangChain provider resolution.

    With *trace_dir*, every request/response body goes to disk whole
    (:mod:`dimos.agents.llm_trace`). Only OpenAI-backed models take the
    ``http_client``; other providers keep working, untraced at the wire.

    ``base_url``/``api_key``/``max_retries`` are explicit per-module
    settings, so a provider endpoint does not depend on process-shared
    ``os.environ`` state in a worker pool.
    """
    # ~2s: langchain's chat-model machinery pulls transformers+torch; deferred to
    # keep module import (test collection, CLI startup) light.
    from langchain.chat_models import init_chat_model
    from langchain_openai import ChatOpenAI

    client = None if trace_dir is None else tracing_http_client(trace_dir)
    # A remote Ollama server configured globally (--ollama-base-url) applies to
    # every ollama: model; ChatOllama would otherwise default to localhost.
    if model_name.startswith("ollama:") and base_url is None:
        base_url = os.environ.get("OLLAMA_BASE_URL") or None
    provider_kwargs: dict[str, Any] = {}
    if base_url:
        provider_kwargs["base_url"] = base_url
    if api_key:
        provider_kwargs["api_key"] = api_key
    if max_retries is not None:
        provider_kwargs["max_retries"] = int(max_retries)
    if ":" in model_name or not model_name.startswith(_RESPONSES_REASONING_MODEL_PREFIXES):
        model = init_chat_model(model=model_name, **provider_kwargs)
        if client is not None and isinstance(model, ChatOpenAI):
            return init_chat_model(
                model=model_name, http_client=client, **provider_kwargs
            )
        return model

    return ChatOpenAI(
        model=model_name,
        use_responses_api=True,
        reasoning={"effort": "medium", "summary": "auto"},
        http_client=client,
        **provider_kwargs,
    )


class AgentConfig(ModuleConfig):
    system_prompt: str | None = SYSTEM_PROMPT
    model: str = "gpt-5.6-luna"
    model_fixture: str | None = None
    # Explicit provider endpoint (module configuration, not worker-shared env).
    base_url: str | None = None
    api_key: str | None = None
    # None keeps the SDK default; 0 disables SDK retries.
    max_retries: int | None = None
    # None: the McpServer in this blueprint; without one the agent has no tools.
    mcp_server_url: str | None = None
    trace_dir: Path | None = None


class Agent(BaseAgent):
    config: AgentConfig

    # Injected when the blueprint has an McpServer.
    _mcp_server: McpServerSpec | None = None

    _lock: RLock
    _state_graph: CompiledStateGraph[Any, Any, Any, Any] | None
    _message_queue: Queue[BaseMessage]
    _agent_tools: list[StructuredTool] | None
    _tool_registry: dict[str, dict[str, Any]]
    _history: list[BaseMessage]
    _thread: Thread
    _stop_event: Event
    _http_client: requests.Session
    _seq_ids: SequentialIds
    _tool_stream_cleanup: Callable[[], None] | None
    # Monotonic map of in-flight tool invocations (tool_name -> started_at),
    # used to judge TOOL_RESULT freshness at consumption time (see
    # _process_message): an observe image that sat in the queue behind a
    # minutes-long VLN run must not present itself to the LLM as a fresh
    # observation (it caused a duplicate active_vln execution — see
    # artifacts/vln_m1/m1_01b/root_cause.md). The live set is swapped per
    # agent turn: a call belongs to the turn that made it, and an artefact
    # whose call's turn closed is a leftover, age notwithstanding.
    _tool_invocations: dict[str, float]
    _turn_tool_calls: set[str] | None
    # Turn-open timestamps (OBSERVE fix): an artefact whose call started
    # within the PREVIOUS turn's window is that turn's continuation (valid);
    # older stamps are cross-turn leftovers (the duplicate-run root cause).
    _turn_opened_at: float | None
    _prev_turn_opened_at: float | None
    # What kind of message drove the current turn ("user" | "tool_result").
    # The product-turn motion guard reads it (see _mcp_tool_call).
    _turn_origin: str | None
    # Motion-authority classification from tools/list metadata (AUTH-GATE):
    # name -> "starts a motion task" (CAP_MOVEMENT + lifecycle=background).
    _tool_motion_capability: dict[str, bool] | None
    # The origin that armed the most recent automatic continuation (P0-B):
    # "user_command" when the user's own turn set look_out_for(then=...).
    # Product-driven armings never reach here (the strip removes them).
    _continuation_authority: str | None
    # Cancellation epoch for in-flight arming requests (STOP-RACE): a user
    # arming captures the epoch when its request is issued; every stop of
    # that arming tool (or a consumed/spent authority) invalidates it, so a
    # late-arriving ``armed: true`` answer from a request the stop already
    # superseded cannot re-mint authority after the stop.
    _continuation_cancel_epoch: int

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._lock = RLock()
        self._state_graph = None
        self._message_queue = Queue()
        self._agent_tools = None
        self._tool_registry = {}
        self._history = []
        self._thread = Thread(
            target=self._thread_loop,
            name=f"{self.__class__.__name__}-thread",
            daemon=True,
        )
        self._stop_event = Event()
        self._http_client = requests.Session()
        # Reduce errors caused by POST requests failing as the server closes
        # a keep-alive connection by never reusing the connection.
        self._http_client.headers["Connection"] = "close"
        self._seq_ids = SequentialIds()
        self._tool_stream_cleanup = None
        self._tool_invocations = {}
        self._turn_tool_calls = None
        self._turn_opened_at = None
        self._prev_turn_opened_at = None
        self._turn_origin = None
        self._tool_motion_capability = None
        self._continuation_authority = None
        self._continuation_cancel_epoch = 0
        # Tools may execute on executor threads while the loop thread holds
        # self._lock inside _process_message — the invocation ledger must
        # never contend with it (a pre-GATE deadlock; call_tool used to
        # touch no shared state before the request).
        self._invocation_lock = threading.Lock()
        self._mcp_url: str | None = None
        Thread(target=_preload_agent_deps, name="Agent-preload", daemon=True).start()

    def _server_url(self) -> str | None:
        """The MCP endpoint: configured, else the blueprint's McpServer, else none."""
        if self._mcp_url is None:
            if self.config.mcp_server_url is not None:
                self._mcp_url = self.config.mcp_server_url
            elif self._mcp_server is not None:
                self._mcp_url = str(self._mcp_server.mcp_url())
        return self._mcp_url

    def _mcp_request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self._seq_ids.next(),
            "method": method,
        }
        if params is not None:
            body["params"] = params

        url = self._server_url()
        if url is None:
            raise RuntimeError("Agent has no MCP server")
        resp = self._http_client.post(url, json=body, timeout=120.0)
        resp.raise_for_status()
        data = resp.json()

        if "error" in data:
            raise RuntimeError(f"MCP error {data['error']['code']}: {data['error']['message']}")

        result: dict[str, Any] = data.get("result")
        return result

    def _interrupt_movement_skills(self) -> list[str]:
        """Stop every movement-holding skill, from the human input thread.

        Runs on the input thread (not the agent loop) on purpose: the loop is
        busy inside a tool call for the length of the running skill, which is
        exactly what the user wants interrupted. Each stop tool is its own MCP
        call; failures are logged and the rest still run — a partial stop is
        better than none. The MCP server's capability layer preempts the
        holder when a stop tool conflicts with it (see mcp_server.py).

        Returns diagnostic strings for stop calls that raised or reported an
        MCP ``isError`` failure. A successful stop call is still only a
        request acknowledgement, not proof that all motion is physically
        stopped.
        """
        failures: list[str] = []
        for stop_tool in (
            "stop_stream_vln",
            "stop_active_vln",
            "stop_navigation",
            "stop_patrol",
            "stop_following",
            "stop_looking_out",
            "end_exploration",
        ):
            try:
                result = self._mcp_tool_call(stop_tool, {})
                checked_tool_content(stop_tool, result)
            except Exception as exc:
                logger.debug("Interrupt stop call failed", tool=stop_tool, error=str(exc))
                failures.append(f"{stop_tool}: {exc}")
        return failures

    def _is_product_turn_motion_start(self, name: str) -> bool:
        """Whether *name* is a motion-START tool under the product-turn guard.

        The authority classification (AUTH-GATE):
        1. STOP tools (stop_/end_ prefix) are NEVER motion starts — checked
           first, so safety stops from any turn are always callable.
        2. The classification registry (built from tools/list metadata in
           _fetch_tools) decides: a tool whose declared capabilities include
           CAP_MOVEMENT with lifecycle="background" starts a motion task.
        3. The explicit supplement (_PRODUCT_TURN_MOTION_TOOLS_EXTRA) covers
           motion tools that do not declare CAP_MOVEMENT yet (move_to,
           execute_sport_command).
        4. The fallback list covers meta-less servers (tests/older stacks).
        """
        if _is_stop_tool(name):
            return False
        registry = getattr(self, "_tool_motion_capability", None)
        if registry is not None and name in registry and registry[name]:
            return True  # server-declared: CAP_MOVEMENT background starter
        # Meta-less motion tools (no capability declaration) fall through
        # to the explicit supplement; the fallback list covers meta-less
        # servers entirely.
        return name in _PRODUCT_TURN_MOTION_TOOLS_EXTRA or name in _PRODUCT_TURN_MOTION_TOOLS

    def _turn_origin_for_guard(self) -> str | None:
        """The current turn's origin, thread-safely read.

        _turn_origin is written only by the loop thread (in
        _process_message, cleared in its finally); readers on other threads
        (the input thread's stop calls, RPC threads' continuations) take
        the invocation lock for a consistent read. Stop-prefixed tools are
        exempt in _is_product_turn_motion_start BEFORE this value is even
        consulted, so safety stops are never at this state's mercy.
        """
        with self._invocation_lock:
            return self._turn_origin

    def _mcp_tool_call(
        self, name: str, arguments: dict[str, Any], *, origin: str | None = None
    ) -> dict[str, Any]:
        # Hard layer of the product-turn guard (OBSERVE-FOLLOWUP +
        # AUTH-GATE): a turn driven by a TOOL_RESULT (not a USER_COMMAND)
        # may not START robot motion off the artefact — the original
        # duplicate-run accident's shape, generalized from the two VLN tools
        # to every motion-capable tool the McpServer declares (plus the
        # explicit supplement). Stop tools are exempt (checked first in
        # _is_product_turn_motion_start). The refusal is a normal tool
        # result the model can relay; the motion never happens. User-driven
        # turns, observation, and status queries are unaffected.
        effective_origin = origin if origin is not None else self._turn_origin_for_guard()
        if effective_origin == "tool_result" and self._is_product_turn_motion_start(name):
            logger.info(
                "Refused product-driven motion tool call",
                tool=name,
                reason="the turn is driven by a tool result, not a user command",
            )
            return {
                "content": [
                    {
                        "type": "text",
                        "text": (
                            f"Refused: '{name}' was requested from a turn driven by "
                            "a tool's own result, not by the user. Do not start or "
                            "repeat motion tasks from tool results; wait for an "
                            "explicit user request. If the task result looks "
                            "wrong, describe what you see and let the user decide."
                        ),
                    }
                ],
                "isError": True,
            }
        # P0-B: a TOOL_RESULT-driven turn may run continuation-arming tools
        # for their perception, but must not ARM privileged automatic
        # continuations off its own product turn (a product-armed
        # follow_person used to inherit user authority at
        # dispatch_continuation). Strip the arming parameter and say so.
        # P0-A hard refusal (defense in depth under the _fetch_tools
        # exclusion): agent_send from a NON-user agent turn mints a fresh
        # USER_COMMAND — never let a product-driven turn self-authorize.
        # External MCP clients bypass this method entirely.
        if effective_origin != "user_command" and name in _AGENT_EXCLUDED_TOOLS:
            logger.info(
                "Refused agent self-message from a non-user turn",
                tool=name,
                origin=effective_origin,
            )
            return {
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Refused: the agent may not send messages to itself "
                            "from a turn that was not driven by the user. "
                            "Describe what you need to the user instead."
                        ),
                    }
                ],
                "isError": True,
            }
        arming_param = _CONTINUATION_ARMING_PARAMS.get(name)
        # STOP-RACE: the epoch under which an arming request is issued (-1
        # when this call is not a user-turn arming; never matches a live
        # epoch, so the guarded write below is skipped).
        arming_epoch = -1
        if (
            effective_origin == "tool_result"
            and arming_param is not None
            and isinstance(arguments, dict)
            and arming_param in arguments
        ):
            arguments = dict(arguments)
            removed = arguments.pop(arming_param)
            logger.info(
                "Stripped product-armed continuation",
                tool=name,
                param=arming_param,
                target=str(removed)[:100],
                reason="the arming turn is driven by a tool result, not the user",
            )
        elif (
            arming_param is not None
            and effective_origin == "user_command"
            and isinstance(arguments, dict)
            and arming_param in arguments
        ):
            # A USER-authorized arming is PENDING, not yet armed (FINAL-GATE):
            # the ledger write happens AFTER the call, keyed on the result —
            # an MCP failure (exception or isError) or a skill refusal
            # (SkillResult.metadata["armed"] false) mints no authority. The
            # pre-call write armed all of those (FG-01/02/03 reproductions).
            # STOP-RACE: capture the cancellation epoch at ISSUE time so a
            # stop landing while this request is in flight (the input
            # thread's stop vs the executor thread's blocked arming call)
            # invalidates the answer before it can mint. Read-before-lock;
            # the lock is not reentrant.
            with self._invocation_lock:
                self._continuation_cancel_epoch += 1
                arming_epoch = self._continuation_cancel_epoch
        # Stopping a tool whose STARTER arms a continuation cancels that
        # authorization (FINAL-RC: a stopped lookout's stale
        # user-authorization must not survive to authorize an unrelated
        # later continuation). stop_looking_out -> look_out_for's arming.
        # STOP-RACE: the epoch bump ALSO invalidates every in-flight arming
        # request — its late "armed: true" cannot re-mint after the stop.
        if _is_stop_tool(name) and name in _STOP_CANCELS_ARMING:
            with self._invocation_lock:
                self._continuation_authority = None
                self._continuation_cancel_epoch += 1
        progress_token = str(uuid.uuid4())
        result = self._mcp_request(
            "tools/call",
            {
                "name": name,
                "arguments": arguments,
                "_meta": {"progressToken": progress_token},
            },
        )
        # FINAL-GATE confirmed-arming ledger: only a skill-ACCEPTED arming
        # records user authority. isError results never do. The arming
        # skill's acceptance rides its SkillResult.metadata["armed"] flag
        # (agent_encode carries it as JSON text; see perceive_loop_skill).
        # A non-structured answer (legacy/third-party skill without a
        # SkillResult) arms NOTHING — fail-safe conservative: an unreported
        # arming is treated as not-armed.
        # STOP-RACE: the answer mints only if the epoch it was issued under
        # is STILL current — a stop that landed while the call was in flight
        # (or the spent authority's own epoch state) already superseded it.
        if (
            arming_param is not None
            and effective_origin == "user_command"
            and isinstance(arguments, dict)
            and arming_param in arguments
            and not result.get("isError")
            and _skill_confirmed_arming(result)
        ):
            # Read-before-write ordering on the non-reentrant lock (the
            # AUTH-CLOSURE self-deadlock lesson): no nested reader inside.
            # The compare-and-write is atomic under the lock, so a stop can
            # only land entirely before or entirely after it.
            with self._invocation_lock:
                if self._continuation_cancel_epoch == arming_epoch:
                    self._continuation_authority = "user_command"
        return result

    def _on_tool_stream_message(self, msg: dict[str, Any]) -> None:
        """Route tool-stream frames.

        Progress/telemetry frames (TOOL_PROGRESS) are cockpit display
        traffic, NOT LLM input: each VLN turn used to cost one queued
        HumanMessage and, once the blocking tool returned, one LLM call per
        frame (12 calls for one 11-turn run) - and the queue backlog
        delayed every artefact behind them. They are published on the
        `agent` stream (the cockpit's chat channel) as structured telemetry
        instead, VLN progress carrying run/policy/turn/stage parsed out
        of the message text. Terminal `dimos/tool_stopped` frames are NOT
        handled here (the McpServer subscribes to them for the capability
        release; the Agent never sees them as input).
        """
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == tool_stream.NOTIFICATIONS_PROGRESS_METHOD:
            text = params.get("message") or ""
            tool_name = (params.get("_meta") or {}).get("tool_name") or "tool"
        elif method == tool_stream.NOTIFICATIONS_MESSAGE_METHOD:
            text = params.get("data") or ""
            tool_name = params.get("logger") or "tool"
        else:
            return
        if not text:
            return
        telemetry = _vln_progress_telemetry(tool_name, text)
        self.agent.publish(
            AIMessage(
                content=f"[tool:{tool_name}] {text}",
                additional_kwargs={
                    MESSAGE_KIND_KEY: MESSAGE_KIND_TOOL_PROGRESS,
                    **({"vln": telemetry} if telemetry else {}),
                },
            )
        )

    def _fetch_tools(self, timeout: float = 60.0, interval: float = 1.0) -> list[StructuredTool]:
        result = self._try_fetch_tools(timeout=timeout, interval=interval)
        if result is None:
            raise RuntimeError(f"Failed to fetch tools from MCP server {self._server_url()}")

        raw_tools = [t for t in result.get("tools", []) if t["name"] not in _AGENT_EXCLUDED_TOOLS]
        self._tool_registry = {t["name"]: t for t in raw_tools}
        # Motion-authority classification from the server's own metadata
        # (AUTH-GATE): every skill declaring CAP_MOVEMENT with
        # lifecycle="background" is a motion-START tool for the product-turn
        # guard; a new movement skill is protected automatically. The
        # server's annotations ride tools/list's _meta (see
        # McpServer._handle_tools_list).
        motion: dict[str, bool] = {}
        for t in raw_tools:
            meta = t.get("_meta") or {}
            uses = meta.get("dimos/uses") or []
            lifecycle = meta.get("dimos/lifecycle", "instant")
            motion[t["name"]] = "movement" in uses and lifecycle == "background"
        self._tool_motion_capability = motion
        tools = [self._mcp_tool_to_langchain(t) for t in raw_tools]

        if not tools:
            logger.warning("No tools found from MCP server.")
        else:
            tool_names = [t.name for t in tools]
            logger.info("Discovered tools from MCP server.", tools=tool_names, n_tools=len(tools))

        return tools

    def _try_fetch_tools(self, timeout: float, interval: float) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout

        while True:
            try:
                self._mcp_request("initialize")
                break
            except requests.ConnectionError:
                if time.monotonic() >= deadline:
                    return None
                time.sleep(interval)

        return self._mcp_request("tools/list")

    def _mcp_tool_to_langchain(self, mcp_tool: dict[str, Any]) -> StructuredTool:
        name = mcp_tool["name"]
        description = mcp_tool.get("description", "")
        input_schema = mcp_tool.get("inputSchema", {"type": "object", "properties": {}})

        def call_tool(**kwargs: Any) -> str:
            # The invocation stamp rides on every artefact this call queues
            # (see _begin_tool_invocation): the freshness gate can then tell
            # "belongs to an open agent turn" from "leftover of a closed one".
            invocation_started = self._begin_tool_invocation(name)
            # Continuation-authority ledger (P0-B): RECORDED BY
            # _mcp_tool_call, AFTER the strip decision and only for an
            # arming that actually goes through — a pre-call write here
            # used to clobber a valid user arming's authority with a
            # product-turn attempt whose then= was stripped (FINAL-RC
            # finding 1: the user's follow_person continuation was
            # refused after the clobber).
            try:
                result = self._mcp_tool_call(name, kwargs)
                content = checked_tool_content(name, result)
            except McpError as exc:
                raise ToolException(str(exc)) from exc
            text = tool_content_text(content)

            # Images need to be added to the history separately because they
            # cannot be included in the tool response for OpenAI models and
            # probably others.
            for item in content:
                if item.get("type") != "text":
                    uuid_ = str(uuid.uuid4())
                    text += f"Tool call started with UUID: {uuid_}. You will be updated with the result soon."
                    _append_image_to_history(self, name, uuid_, item, invocation_started)

            return text

        return StructuredTool(
            name=name,
            description=description,
            func=call_tool,
            args_schema=input_schema,
            handle_tool_error=True,
        )

    @rpc
    def start(self) -> None:
        super().start()

        def _on_human_input(string: str) -> None:
            # An urgent stop interrupts whatever skill holds the movement
            # capability instead of queueing behind the running agent turn
            # (which can be a minutes-long tool loop the user wants ended).
            if _is_urgent_stop(string):
                logger.info("Urgent stop from human input; interrupting skills", text=string[:50])
                failures = self._interrupt_movement_skills()
                if failures:
                    stop_feedback = (
                        "Urgent stop requests were attempted, but some failed: "
                        f"{'; '.join(failures)}. Actual motion state is unknown: do not "
                        "assume the robot has stopped, and do not resume the interrupted "
                        "task on your own. Verify status before any further motion."
                    )
                else:
                    stop_feedback = (
                        "Urgent stop requests were sent, but the actual motion state is "
                        "not confirmed by stop-call responses alone and must be treated as "
                        "unknown until status is verified. Do not resume the interrupted "
                        "task on your own."
                    )
                # Still queue the message so the agent knows it was stopped
                # and does not carry on with the interrupted task afterwards.
                self._message_queue.put(
                    HumanMessage(
                        content=(
                            f"[system] The user sent an urgent stop ('{string}'). "
                            f"{stop_feedback} Ask what to do next."
                        )
                    )
                )
                return
            # USER_COMMAND: genuine human input — always reaches the LLM and
            # may lawfully start (or repeat) any task, unlike TOOL_RESULT.
            self._message_queue.put(
                HumanMessage(
                    content=string,
                    additional_kwargs={MESSAGE_KIND_KEY: MESSAGE_KIND_USER_COMMAND},
                )
            )

        self.register_disposable(Disposable(self.human_input.subscribe(_on_human_input)))

        # Subscribe directly over LCM rather than through the server's GET
        # /mcp SSE channel.  HTTP would add a startup race: the first few
        # updates of a short-lived stream can fire before the SSE connection
        # is established.  External clients like Claude Code still use GET
        # /mcp, which the server fans out to from the same LCM topic.
        self._tool_stream_cleanup = tool_stream.subscribe(self._on_tool_stream_message)

    @rpc
    def on_system_modules(self, _modules: list[RPCClient]) -> None:
        if self._server_url() is None:
            logger.info("No MCP server; the agent runs without tools.")
            self._agent_tools = []
        else:
            self._agent_tools = self._fetch_tools()
        self._rebuild_agent()
        with self._lock:
            if not self._thread.is_alive():
                self._thread.start()

    def _rebuild_agent(self) -> None:
        # ~2s: pulls transformers+torch; deferred to keep module import light.
        from langchain.agents import create_agent

        # Under the lock, or a concurrent set_trace_dir can lose its path to this build.
        with self._lock:
            if self.config.model_fixture is not None:
                from dimos.agents.testing.mock_model import MockModel

                model = MockModel(json_path=self.config.model_fixture)
            else:
                model = init_model(
                    self.config.model,
                    trace_dir=self.config.trace_dir,
                    base_url=self.config.base_url,
                    api_key=self.config.api_key,
                    max_retries=self.config.max_retries,
                )
            logger.info(
                "Agent model ready.",
                model=self.config.model_fixture or self.config.model,
                backend=type(model).__name__,
                trace_dir=str(self.config.trace_dir) if self.config.trace_dir else None,
            )
            self._state_graph = create_agent(
                model=model,
                tools=self._agent_tools or [],
                system_prompt=self.config.system_prompt,
            )

    @rpc
    def stop(self) -> None:
        # Unsubscribe first so no new tool-stream messages can arrive while
        # the worker thread is draining and joining.
        if self._tool_stream_cleanup is not None:
            self._tool_stream_cleanup()
            self._tool_stream_cleanup = None
        self._stop_event.set()
        if self._thread.is_alive():
            self._thread.join(timeout=DEFAULT_THREAD_JOIN_TIMEOUT)
        self._http_client.close()
        super().stop()

    @rpc
    def trace_dir(self) -> Path | None:
        """Where raw LLM request/response bodies go; ``None`` when tracing is off."""
        return self.config.trace_dir

    @rpc
    def set_trace_dir(self, path: str | None) -> None:
        """Point raw LLM capture at *path* and rebuild the model to pick it
        up; ``None`` turns tracing off."""
        with self._lock:
            self.config.trace_dir = Path(path) if path is not None else None
            if self._state_graph is not None:
                self._rebuild_agent()

    @rpc
    def add_message(self, message: BaseMessage) -> None:
        self._message_queue.put(message)

    @rpc
    def dispatch_continuation(
        self, continuation: dict[str, Any], continuation_context: dict[str, Any]
    ) -> None:
        """Execute a tool continuation with detection data, bypassing the LLM.

        Called by trigger tools (e.g. look_out_for) to immediately invoke a
        follow-up tool when a detection fires, without waiting for the LLM to
        reason about the next action.

        Args:
            continuation: ``{"tool": "<name>", "args": {…}}`` — the tool to
                call and its arguments.  Argument values that are strings
                starting with ``$`` are treated as template variables and
                resolved against *continuation_context* (e.g. ``"$bbox"``).
            continuation_context: runtime detection data, e.g.
                ``{"bbox": [x1, y1, x2, y2], "label": "person"}``.
        """
        tool_name = continuation.get("tool")
        if not tool_name:
            self._message_queue.put(
                HumanMessage(f"Continuation failed: missing 'tool' key in {continuation}")
            )
            return

        if tool_name not in self._tool_registry:
            self._message_queue.put(
                HumanMessage(f"Continuation failed: tool '{tool_name}' not found")
            )
            return

        tool_args: dict[str, Any] = dict(continuation.get("args", {}))

        # Substitute $-prefixed template variables from continuation_context
        for key, value in tool_args.items():
            if isinstance(value, str) and value.startswith("$"):
                context_key = value[1:]
                if context_key in continuation_context:
                    tool_args[key] = continuation_context[context_key]

        try:
            # Continuation authority (AUTH-CLOSURE P0-B): the trigger's
            # arming origin, recorded when the arming call ran (see
            # call_tool) — NOT an unconditional "user". A user-armed
            # continuation runs as the user's chain; anything else
            # (product-armed, which the strip already prevents, or an
            # unknown/external arming with no ledger entry) is treated as
            # product-driven: the motion guard applies, so a continuation
            # can never be a privilege escalation.
            with self._invocation_lock:
                armed_by = self._continuation_authority
                # One-shot consumption: the arming's authorization is spent
                # with this continuation (the lookout stops after the match;
                # a later, unrelated continuation must not reuse it).
                # STOP-RACE: the epoch bump also invalidates any in-flight
                # duplicate arming answer that might land after this spend
                # (the spent authorization cannot be resurrected).
                self._continuation_authority = None
                self._continuation_cancel_epoch += 1
            continuation_origin = "user" if armed_by == "user_command" else "tool_result"
            result = self._mcp_tool_call(tool_name, tool_args, origin=continuation_origin)
            content = checked_tool_content(tool_name, result)
            text = tool_content_text(content)
        except Exception as e:
            self._message_queue.put(
                HumanMessage(f"Continuation '{tool_name}' failed with error: {e}")
            )
            return

        label = continuation_context.get("label", "unknown")
        self._message_queue.put(
            HumanMessage(
                f"Automatically executed '{tool_name}' as a continuation of lookout "
                f"detection (detected: {label}). Result: {text or 'started'}"
            )
        )

    def _thread_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                message = self._message_queue.get(timeout=0.5)
            except Empty:
                continue

            with self._lock:
                if not self._state_graph:
                    raise ValueError("No state graph initialized")
                self._process_message(self._state_graph, message)

    def _begin_tool_invocation(self, name: str) -> float:
        """Mark a live tool invocation by this agent turn (returns its clock).

        The invocation-stamp rides on every artefact the call later queues
        (see _append_image_to_history), so _process_message can tell "the
        artefact belongs to a call whose agent turn is still open" (the
        valid case) from one that outlived its turn.
        """
        with self._invocation_lock:
            now = time.time()
            self._tool_invocations[name] = now
            if self._turn_tool_calls is not None:
                self._turn_tool_calls.add(name)
            return now

    def _tool_invocation_is_live(self, name: str, recorded_at: float) -> bool:
        """Whether an artefact's originating call is a valid continuation.

        The semantics (OBSERVE fix; see root_cause in the artefacts):

        VALID — the call started within the LAST OPENED turn's window: a
        tool image queued by that turn is its legitimate continuation into
        the consuming turn (the LangGraph convention this agent has always
        used: artefacts feed the next model call). This covers the exact
        production sequence — call_tool runs inside the stream, queues the
        image, the turn closes, and only then the loop consumes it — and
        background tools whose images arrive later while no newer same-tool
        call happened.

        INVALID — the call's stamp predates the last opened turn's window
        (a cross-turn leftover of an older task: the duplicate-run root
        cause), OR a NEWER invocation of the same tool superseded this
        artefact's call (consecutive same-tool calls must not cross-wire;
        the invocation map's latest stamp wins).

        Note the gate runs BEFORE the consuming turn's _open_agent_turn,
        so `_turn_opened_at` is exactly the producing turn's open time.

        The call key is the tool NAME (per-UUID tracking would need
        McpServer-side plumbing; same-name takeover scoping already matches
        the capability registry's token semantics).
        """
        with self._invocation_lock:
            window_start = self._turn_opened_at
            if window_start is None:
                # No turn has opened yet: nothing valid can predate it.
                return False
            if recorded_at + _INVOCATION_TOLERANCE_S < window_start:
                return False  # older than the producing turn: cross-turn leftover
            started = self._tool_invocations.get(name)
            if started is not None and recorded_at + _INVOCATION_TOLERANCE_S < started:
                return False  # superseded by a newer same-tool call
            return True

    def _open_agent_turn(self) -> None:
        """Open a fresh live-call set for the agent turn about to stream.

        The opening time is kept: an artefact whose originating call started
        within the PREVIOUS turn's open window is that turn's legitimate
        continuation — the LangGraph convention this agent has always used
        (a tool's image is fed to the NEXT model call as a user turn) — and
        must survive the previous turn's close. Artefacts whose call stamp
        predates the previous turn's window are cross-turn leftovers.
        """
        with self._invocation_lock:
            self._turn_tool_calls = set()
            self._prev_turn_opened_at = self._turn_opened_at
            self._turn_opened_at = time.time()

    def _close_agent_turn(self) -> None:
        """Close the turn's live-call set.

        Same-name takeovers stay impossible (a newer call's stamp still
        supersedes an older artefact via the invocation map), but the close
        no longer invalidates the turn's OWN queued products: they are judged
        against the previous-turn window (see _tool_invocation_is_live).
        """
        with self._invocation_lock:
            self._turn_tool_calls = None

    def _process_message(
        self, state_graph: CompiledStateGraph[Any, Any, Any, Any], message: BaseMessage
    ) -> None:
        # TOOL_RESULT gate (P0 + GATE hardening), primary-then-secondary:
        #
        # 1. CALL LIVENESS (primary): the artefact's originating tool call
        #    must belong to a still-open agent turn. A closed or superseded
        #    invocation's product is a leftover — dropped regardless of age,
        #    so a 1 s-old image of a finished task can never pose as fresh
        #    input (the 15 s threshold alone could not guarantee that).
        # 2. AGE (secondary): a live call's artefact that queued behind a
        #    long-running sibling tool (a VLN episode) is stale at
        #    consumption time — dropped for the LLM (reason logged; the
        #    cockpit already saw the image when the tool ran).
        #
        # Dropped products never start reasoning turns, so no re-execution of
        # finished VLN tasks is reachable from a tool result. USER_COMMAND
        # messages are never gated: an explicit user request is always
        # honored, including repeating a finished task.
        if isinstance(message, HumanMessage):
            kwargs = message.additional_kwargs or {}
            if kwargs.get(MESSAGE_KIND_KEY) == MESSAGE_KIND_TOOL_RESULT:
                origin = kwargs.get(TOOL_ORIGIN_KEY, "?")
                generated_at = kwargs.get(GENERATED_AT_KEY)
                invocation_started = kwargs.get(INVOCATION_STARTED_KEY)
                drop_reason: str | None = None
                if not isinstance(invocation_started, (int, float)):
                    # Pre-lifecycle artefact (older M1-01B form): fall back to
                    # the age-only check below.
                    invocation_started = None
                if invocation_started is not None and not self._tool_invocation_is_live(
                    origin, float(invocation_started)
                ):
                    drop_reason = "its originating tool call's agent turn already closed"
                elif isinstance(generated_at, (int, float)):
                    age = time.time() - float(generated_at)
                    if age > TOOL_RESULT_STALE_AFTER_S:
                        drop_reason = (
                            f"it arrived {age:.0f} s late (queued behind a long task turn)"
                        )
                if drop_reason is not None:
                    age_s = (
                        round(time.time() - float(generated_at), 1)
                        if isinstance(generated_at, (int, float))
                        else None
                    )
                    logger.info(
                        "Dropped leftover tool result (never reached the LLM)",
                        tool=origin,
                        age_s=age_s,
                        reason=drop_reason,
                    )
                    self.agent.publish(
                        AIMessage(
                            content=(
                                f"[tool:{origin}] An image result was not shown to "
                                f"the model: {drop_reason}."
                            ),
                            additional_kwargs={MESSAGE_KIND_KEY: MESSAGE_KIND_TOOL_PROGRESS},
                        )
                    )
                    return
        self.agent_idle.publish(False)
        turn_start = len(self._history)
        # What drove this turn: the guard's ground truth (USER_COMMAND turns
        # may start anything; TOOL_RESULT turns may not start motion).
        turn_source: str | None
        if isinstance(message, HumanMessage):
            kw = message.additional_kwargs or {}
            turn_source = (
                MESSAGE_KIND_USER_COMMAND
                if kw.get(MESSAGE_KIND_KEY) == MESSAGE_KIND_USER_COMMAND
                else "tool_result"
            )
        else:
            turn_source = None
        with self._invocation_lock:
            self._turn_origin = turn_source
        self._open_agent_turn()
        self._record(message)

        try:
            for update in state_graph.stream({"messages": self._history}, stream_mode="updates"):
                for node_output in update.values():
                    for msg in node_output.get("messages", []):
                        self._record(msg)
        except Exception as e:
            # Letting this escape would end the thread, and no later message, tool
            # updates included, would be processed. Log it and return; the failed
            # message is not retried.
            logger.exception("Agent turn failed", error=f"{type(e).__name__}: {e}")
            failure = f"{type(e).__name__}: {str(e)[:_FAILED_TURN_ERROR_CHARS]}"
            # Model APIs reject a history with an unanswered tool call, so answer
            # each one with an error.
            for call_id in _unanswered_tool_calls(self._history[turn_start + 1 :]):
                self._record(
                    ToolMessage(
                        content=(
                            f"No result: the agent turn failed with {failure}. "
                            "The call may or may not have run."
                        ),
                        tool_call_id=call_id,
                        status="error",
                    )
                )
            self._record(
                AIMessage(
                    content=f"This turn failed with {failure}",
                    additional_kwargs={TURN_FAILED_KEY: True},
                )
            )
        finally:
            # The turn is over (streamed out or failed): every tool call it
            # made is now closed, so any artefact still referencing one is a
            # leftover the liveness gate drops, age notwithstanding.
            with self._invocation_lock:
                self._turn_origin = None
            self._close_agent_turn()

        if self._message_queue.empty():
            self.agent_idle.publish(True)

    def _record(self, message: BaseMessage) -> None:
        self._history.append(message)
        pretty_print_langchain_message(message)
        self.agent.publish(message)


# A chat message that means "stop now" — the user interrupt. Matched on the
# message alone (no model round trip): the whole point is to interrupt a
# running tool loop without waiting for the current (possibly minutes-long)
# agent turn to finish.
_URGENT_STOP_WORDS = ("停止", "停下", "别动", "停", "stop", "halt")


def _is_urgent_stop(text: str) -> bool:
    """True when the chat message is (essentially) just an urgent stop.

    Long instructions that merely contain a stop word ("stop by the sofa",
    "走到沙发旁边停下") must not trigger it — only short messages that are the
    stop command itself, optionally padded with polite words ("please", 请).
    """
    stripped = text.strip().lower()
    if len(stripped) > 24:
        return False
    for polite in ("please", "请", "麻烦", "帮我", "now", "一下", "！!", "。", "!", "?", "？"):
        stripped = stripped.replace(polite, " ")
    stripped = stripped.strip()
    if not stripped:
        return False
    # Whole-word match for the latin stop words; "stop by the sofa" has words
    # after "stop" and must not trigger.
    if stripped in _URGENT_STOP_WORDS:
        return True
    return any(
        stripped == w or (w.isascii() is False and stripped.startswith(w))
        for w in _URGENT_STOP_WORDS
    )


def _unanswered_tool_calls(messages: list[BaseMessage]) -> Iterator[str]:
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        for call in message.tool_calls:
            call_id = call["id"]
            if call_id is not None and call_id not in answered:
                yield call_id


_VLN_PROGRESS_RE = re.compile(r"^turn (?P<turn>\d+)/(?P<max>\d+): (?P<actions>\d+) actions$")


def _vln_progress_telemetry(tool_name: str, text: str) -> dict[str, Any] | None:
    """Structured VLN task telemetry off a tool-update message.

    The VLN skills' tool_update text is "turn 3/50: 4 actions"; the parsed
    fields ride the cockpit progress frame so the UI can show
    policy/turn/stage without any LLM round trip. The two policy skills'
    tool names map to the policy name.
    """
    match = _VLN_PROGRESS_RE.match(text.strip())
    if match is None:
        return None
    return {
        "tool": tool_name,
        "policy": {"active_vln": "activevln", "stream_vln": "streamvln"}.get(tool_name, tool_name),
        "current_turn": int(match["turn"]),
        "max_turns": int(match["max"]),
        "actions": int(match["actions"]),
        "stage": "ACTION_EXECUTION",
    }


def _append_image_to_history(
    agent: Agent,
    func_name: str,
    uuid_: str,
    result: Any,
    invocation_started: float | None = None,
) -> None:
    # Tagged with its tool, or chat UIs would show this user turn as typed input.
    # Generated-at rides along (TOOL_RESULT class, message_kind=tool_result)
    # AND the originating call's invocation stamp: _process_message gates on
    # call liveness first (a closed turn's artefact is a leftover no matter
    # how young) and age second — an image queued behind a minutes-long VLN
    # run must not reach the LLM as if fresh (it caused a duplicate
    # active_vln execution; root_cause.md).
    agent.add_message(
        HumanMessage(
            content=[
                {
                    "type": "text",
                    "text": f"This is the artefact for the '{func_name}' tool with UUID:={uuid_}.",
                },
                result,
            ],
            additional_kwargs={
                TOOL_ORIGIN_KEY: func_name,
                MESSAGE_KIND_KEY: "tool_result",
                GENERATED_AT_KEY: time.time(),
                INVOCATION_STARTED_KEY: invocation_started,
            },
        )
    )
