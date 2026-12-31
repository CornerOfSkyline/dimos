# M3-06B-B2 — Authority and Safety Preservation Audit

- **Frozen Base:** `de59e71b433de90f3825bc754fd5dba1cfe5f3aa`
- **Implementation SHA:** `95b3b66e4d70ff63f27ba1587d0a68d812967b81`
- **Audit date:** 2026-12-30 (UTC execution environment)

## Scope boundary

Only these production files changed:

- `dimos/dimos/agents/mcp/mcp_server.py` — two conflict-refusal return envelopes
  changed from `_jsonrpc_result_text()` to `_jsonrpc_tool_error()`; refusal
  text and surrounding control flow unchanged.
- `dimos/dimos/agents/mcp/mcp_adapter.py` — shared result-checking helpers,
  `McpError.result`, multi-text API and `call_tool_text` delegation; raw
  `call_tool()` still returns the complete MCP result.
- `dimos/dimos/agents/agent.py` — boundary failure checks, local-refusal
  `isError` marking, continuation failure handling, urgent-stop failure
  reporting and `ToolException`/`handle_tool_error=True`.
- `dimos/dimos/cli/commands/mcp.py` — `mcp call` uses shared text API; existing
  `McpError`/connection handling now catches adapter tool failures.

Unchanged production files include `dimos/dimos/agents/capabilities.py`,
`dimos/dimos/navigation/experimental/vln_task.py`, all skill/recovery/stop
implementations, `mcp_server.py` admission guard/commit/abort/preemption
blocks, and every M3-05/M3-01B authority module. No new motion or stop control
path, no new registry operation, no admission/token/stop-preemption change.

## Frozen invariant audit

| Invariant / mechanism | Code change? | Preservation evidence |
|---|---|---|
| `CapabilityRegistry` acquire/commit/abort/release semantics | None | `git diff` touches only result envelope in `mcp_server.py`; `dimos/agents/test_capabilities.py` and frozen M3-05 suites pass (`evidence/regression/mcp_capability_59_tests.log`, `rework_04_11_tests.log`, `rework_05_5_tests.log`) |
| `_AdmissionCancellationGuard` and `_await_acquire` cancellation/late-acquire handling | None | Exact blocks untouched; `test_rework_05_mcp.py` AC1–AC5 pass in `evidence/regression/rework_05_5_tests.log` |
| Provisional/committed token disposition, atomic `abort_if_uncommitted`, exact-token release | None | `test_rework_04_mcp.py` F1–F10 pass in `evidence/regression/rework_04_11_tests.log`; duplicate-start test asserts original committed token unchanged |
| Stop preemption `_preempt_capability_holders` / `_HOLDER_STOP_TOOLS` / first stop result | None | `test_stop_preemption.py` all 5 pass in `evidence/regression/agent_authority_continuation_stop.log`; R12 |
| RPC timeout / transport error does not release committed motion authority | None | `test_rework_03_mcp.py::test_b3_post_commit_rpc_response_loss_preserves_token_until_stop`; `test_rework_04_mcp.py` F3/F5 pass (R11) |
| `allow_same_tool_takeover` policy and duplicate-start conflict semantics | None (only return `isError` envelope) | `test_b2_01_duplicate_start_refusal_is_tool_error_and_preserves_holder`; registry holder/token/committed state unchanged; RPC not dispatched |
| Recovery lifecycle and stale-stop barriers | None | `test_rework_03_mcp.py` C tests and REWORK-02/04 suites pass in frozen regression logs |
| Product-turn motion guard (TOOL_RESULT may not start motion) | Refusal result now marked `isError=True`; conditions/order/text unchanged; zero RPC | `test_b2_03_local_permission_refusal_is_tool_error_without_mcp_call`; existing `test_auth_gate_matrix.py` passes in `agent_authority_continuation_stop.log` |
| `agent_send` self-authorization refusal from non-user turn | Refusal result now marked `isError=True`; conditions/order/text unchanged; zero RPC | Same new test + `test_auth_closure_matrix.py` / `test_auth_closure_phase1.py` pass |
| Continuation arming strip for product turns (perception still runs, `then` removed, call remains success) | No strip change; no misclassification | `test_b2_03_stripped_arming_perception_call_remains_success`; existing AUTH-CLOSURE P0-B tests pass |
| `_begin_tool_invocation()` and observation/tool-result freshness lifecycle | Invocation stamp still taken before call/check; image path only after success | Existing `test_observe_lifecycle.py`, `test_observe_reproduction.py`, `test_agent_message_lifecycle.py` pass in `agent_authority_continuation_stop.log` |
| Explicit user authority / continuation arming ledger / cancellation epoch / STOP-RACE | No change to ledger write conditions; failure checks only gate result validation | Existing `test_final_gate_matrix.py`, `test_final_gate_phase1.py`, `test_final_rc_matrix.py`, `test_final_rc_phase1.py`, `test_stop_race_phase1.py` pass; new continuation failure tests assert authority `None` and epoch consumed (R14) |
| One-shot continuation authority consumption | Still consumed before call; no grant/restore/retry on failure | `test_b2_04_continuation_failure_not_reported_as_success` asserts `_continuation_authority is None` and epoch increment; success path unchanged |
| M3-06A A3 `Connection: close` | Untouched in `Agent.__init__`; `_http_client` still sets header | `test_agent_mcp_http_session_disables_keep_alive` passes in `evidence/regression/mcp_adapter_server_client_unit.log` and `m3_06a_a3_mcp_client_unit.log` |
| Existing stop call order/control logic in urgent stop | Same 7-tool tuple and loop; failures collected, all tools still attempted; no new stop/movement path | New urgent-stop tests assert exact call order and failure diagnostics; `test_auth_gate_matrix.py::test_urgent_stop_path_unblocked` passes |
| No automatic retry or automatic motion restart | None added | Continuation failure tests assert one call/no retry; server refusal tests assert requester RPC not called; urgent-stop feedback forbids auto-resume |
| No dependency/persistence/network change | None | No dependency files, no real MCP service, no simulation/model/robot; all tests use mocks/fakes/CPU fixtures |

## R10–R16 focused audit notes

- **R10:** In duplicate-start test, holder token `"original-token"` remains in
  `CapabilityRegistry`, `is_committed("movement", "original-token") is True`,
  and snapshot remains `{"movement": "start_patrol"}`; requester RPC is not
  called. Busy, different-tool and instant-timeout refusals similarly leave
  the existing holder token untouched.
- **R11:** No new error path calls `release_by_token` or `abort_if_uncommitted`
  outside the pre-existing handler `finally`; RPC failure/uncertainty path is
  unchanged and covered by frozen M3-05 tests.
- **R12:** Stop preemption code was not modified; frozen stop-preemption tests
  verify first result preservation, single execution and exact-token isolation.
- **R13:** Admission cancellation guard and commit/abort atomicity are
  unchanged by the implementation diff; frozen AC/F tests pass.
- **R14/R16:** `dispatch_continuation()` consumes authority before the call
  and never re-grants or retries on `McpError`; it queues only the failure
  diagnostic.
- **R15:** Local refusal branches explicitly mark `isError=True` after the
  existing conditions; they return before `_mcp_request`, and tests assert
  the fake MCP handler records zero calls. No refusal condition or permission
  scope was broadened.

## Test-suite evidence

- `evidence/regression/agent_authority_continuation_stop.log` — 125 passed
  (Agent lifecycle, auth closure/gate, final gate/RC, stop race, observe
  lifecycle/reproduction, incident rebuild, stop preemption).
- `evidence/regression/rework_01_39_tests.log`, `rework_02_32_tests.log`,
  `rework_03_9_tests.log`, `rework_04_11_tests.log`, `rework_05_5_tests.log`,
  `lifecycle_integration_110.log`, `mcp_capability_59_tests.log` — frozen
  M3-05 regression, all passing.
- `evidence/regression/m3_06a_*.log`, `cdp_run_*.log` — M3-06A frozen
  regression and real Chromium CDP tests passing.
- `evidence/regression/memory_replay_related.log` and
  `b1_replay_adapter_green.log` — B1 replay/Memory regression passing.
