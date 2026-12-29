# M3-06B-B2 — Local Gap Analysis

- **Frozen Base:** `main @ de59e71b433de90f3825bc754fd5dba1cfe5f3aa`
- **Upstream reference:** `dimensionalOS/dimos#5418`, merge
  `913ba6b26661bac049030610977553b8e5171927`
- **Implementation SHA:** `95b3b66e4d70ff63f27ba1587d0a68d812967b81`
- **Production scope:** exactly 4 files —
  `dimos/dimos/agents/mcp/mcp_server.py`,
  `dimos/dimos/agents/mcp/mcp_adapter.py`,
  `dimos/dimos/agents/agent.py`,
  `dimos/dimos/cli/commands/mcp.py`.
- **Tests:** new deterministic modules
  `dimos/dimos/agents/mcp/test_mcp_failure_semantics.py`,
  `dimos/dimos/cli/commands/test_mcp_failure_semantics.py`; existing
  `dimos/dimos/cli/test_dimos.py` test double extended (see below).

## Confirmed frozen-Base gaps

The M3-06B-PLAN audit and frozen Base code confirm distinct error layers:

1. **JSON-RPC protocol errors** — `McpAdapter._unwrap()` raises `McpError`
   for a JSON-RPC `error` object; `Agent._mcp_request()` raises
   `RuntimeError("MCP error code: message")`. This protocol layer is
   distinct from MCP tool-level `result.isError`. It is preserved.
2. **MCP server capability refusal** — `_handle_tools_call()` has two
   explicit capability-conflict rejection branches:
   - duplicate start when `allow_same_tool_takeover=False` and `holder == name`;
   - general busy/different-tool conflict, including the instant-holder
     timeout path.

   Both returned `_jsonrpc_result_text()` without `isError`, so callers saw
   a successful tool result. Skill RPCs were correctly not dispatched, and
   the original holder/token remained held.
3. **Adapter text API** — `McpAdapter.call_tool_text()` returned the first
   content item's text even when `result.isError` was true. There was no
   shared content-checking helper or multi-text accessor. Raw `call_tool()`
   already returned the complete MCP result dict.
4. **Agent / LangChain boundary** — `_mcp_tool_to_langchain()` joined text
   blocks and returned a normal `StructuredTool` result
   (`handle_tool_error` unset), so a failed MCP tool became a
   `ToolMessage.status == "success"`. Local product-turn motion and
   `agent_send` self-message permission refusals also returned plain text
   without `isError`, so they were indistinguishable from successful calls
   at the LangChain boundary.
5. **Continuation** — `dispatch_continuation()` consumed the one-shot
   authority, joined result text and emitted `"Automatically executed ..."`
   even when the MCP result had `isError=true` or a local permission refusal
   was returned.
6. **Urgent stop feedback** — `_interrupt_movement_skills()` called the
   existing seven stop tools in order, but ignored both returned
   `isError=true` results and details of raised exceptions. The queued
   `[system]` message always claimed `"Movement skills were interrupted."`
   even when stop requests failed and the actual motion state was unknown.
7. **CLI** — `mcp call` used `call_tool()` and ignored `isError`; `status`,
   `modules` and `agent-send` used `call_tool_text()` which ignored
   `isError`. All could exit 0 while printing failure diagnostics.
8. **Structured domain results** — `SkillResult` encodes message/metadata
   in text and `structuredContent` with no `isError` flag. Domain statuses
   such as `BLOCKED`, `FAILED` and `STOPPED` are data, not protocol
   failures, and must remain normal success envelopes. A `STOPPED` text
   keyword alone must not be used to infer motion state or error state.

## Bounded implementation mapping

| Area | Frozen Base behavior | B2 adaptation |
|---|---|---|
| B2-01 Server | Two conflict branches returned plain result text | Both explicit rejection branches now return `_jsonrpc_tool_error()` with identical refusal diagnostics; registry/admission/token/stop-preemption/recovery code untouched |
| B2-02 Adapter | Text API ignored `isError`; first item only | Added `tool_content_text`, `checked_tool_content`, `call_tool_texts`; `call_tool_text` delegates to `call_tool_texts`; `call_tool` still returns complete result; `McpError` carries `.result` with original content/structuredContent/isError; empty-text error diagnostics include tool name and structured JSON fallback; success content/empty/multi-content behavior preserved |
| B2-03 Agent/LangChain | Failure became normal ToolMessage; local refusals were plain results | `_mcp_tool_to_langchain` checks `checked_tool_content`, raises `ToolException` from `McpError`, sets `handle_tool_error=True`; local product-turn/self-message refusals return `isError=True` with unchanged refusal conditions/text and zero RPC; stripped continuation arming perception call remains success; images, `_begin_tool_invocation`, freshness, motion guard, arming ledger, cancellation epoch, `Connection: close` preserved |
| B2-04 Continuation / stop | Failure reported as "Automatically executed"; stop failures ignored and feedback overclaimed interruption | `dispatch_continuation` validates through `checked_tool_content` inside its existing try/except, queues failure diagnostic, keeps one-shot consumption and no retry; `_interrupt_movement_skills` preserves exact stop-tool order/loop and returns failure diagnostics; urgent-stop feedback now reports failure/unknown/unconfirmed motion state and forbids auto-resume; no new motion/stop path |
| B2-05 CLI | `isError` printed as success/exit 0 | `mcp call` uses `call_tool_texts`; all four commands catch `McpError` and exit 1 with stderr diagnostic; normal output/exit and JSON-RPC/HTTP/connection handling preserved |

## RED/GREEN verification

- **RED on frozen Base original production code**
  (`evidence/red/mcp_failure_red.log`): **24 failed, 17 passed** across
  the two new deterministic test modules. Real behavioral failures
  reproduced R1–R6: conflict refusals lacked `isError`; `call_tool_text`
  did not raise; LangChain `ToolMessage.status` was `success`; continuation
  emitted `"Automatically executed"`; CLI exited 0 on `isError`; urgent-stop
  feedback said movement skills were interrupted without uncertainty.
- **GREEN on implementation** (`evidence/green/mcp_failure_green.log`):
  **41 passed** (27 Agent/MCP/server/adapter tests + 14 CLI tests).
- No artificial assertion failure was injected; all tests use fake
  transports/sessions, mocks, temporary CPU-only fixtures or existing test
  harnesses; no real MCP server, motion service, simulation, model or robot
  was started.

## Existing-test update note

- `dimos/dimos/cli/test_dimos.py::test_mcp_values_reach_adapter` already
  used an inline fake `Adapter` exposing only `call_tool()`. Because `mcp
  call` now uses the shared `McpAdapter.call_tool_texts()` API, the fake was
  extended with a `call_tool_texts()` method that delegates to the same
  fake `call_tool()`. The original assertions (adapter call arguments and
  fixture result output, exit 0) are unchanged; no safety assertion was
  weakened, deleted, skipped or xfailed.
- No other existing test was edited.

## Known limitations

- Local urgent-stop feedback intentionally does not claim physical stop
  confirmation from a successful stop-call response; it reports actual
  motion state as unknown/unconfirmed and forbids automatic resumption.
  Stop preemption ordering and first-result semantics are unchanged.
- Local structured `SkillResult` values without `isError` remain success
  envelopes, including `BLOCKED`/`FAILED`/`STOPPED` metadata.
- Pre-existing `agent.py` Ruff `RUF001` findings on two fullwidth
  punctuation literals are unchanged from frozen Base (lines 1097 → 1126
  due to added lines); all other changed files pass Ruff. Scoped Mypy on
  the 4 production files is clean.
- PR merge remains NOT AUTHORIZED pending independent Gate Review and
  explicit user authorization.
