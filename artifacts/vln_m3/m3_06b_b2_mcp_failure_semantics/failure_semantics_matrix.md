# M3-06B-B2 — Failure Semantics Matrix

- **Frozen Base:** `main @ de59e71b433de90f3825bc754fd5dba1cfe5f3aa`
- **Implementation SHA:** `95b3b66e4d70ff63f27ba1587d0a68d812967b81`
- **RED log:** `evidence/red/mcp_failure_red.log` — 24 failed, 17 passed on
  frozen Base production code (real behavioral failures, no artificial
  assertions).
- **GREEN log:** `evidence/green/mcp_failure_green.log` — 41 passed on
  implementation (27 Agent/MCP/server/adapter + 14 CLI tests).

## Error taxonomy preserved

| Condition | Wire/API representation | Handling after B2 | Not treated as |
|---|---|---|---|
| JSON-RPC protocol error (`response["error"]`) | `McpError` in adapter; `RuntimeError` in Agent `_mcp_request` | Preserved; CLI still reports `Error: ...` and exits 1 | MCP tool `isError` |
| MCP tool `result.isError=true` | Complete result dict; text APIs raise `McpError` carrying `.result`; LangChain ToolException/ToolMessage error; CLI exit 1 stderr | Propagated at adapter, Agent/LangChain, continuation and CLI boundaries; raw `call_tool()` retains full result | Normal tool result |
| MCP capability refusal (duplicate start / busy / different tool / instant timeout) | JSON-RPC result with `content` refusal text and `isError=true`; zero skill RPC dispatched | B2-01 converts both refusal branches; holder/token unchanged | JSON-RPC protocol error; started task; motion stopped |
| Local explicit permission refusal (product-turn motion guard; agent self-message guard) | Local result with refusal text and `isError=true`; zero MCP RPC | Propagated as tool failure in LangChain/continuation; refusal conditions/text unchanged | Accepted action; auto continuation armed |
| Structured `SkillResult` without `isError` | Normal result with text JSON and `structuredContent`; domain metadata such as `BLOCKED`/`FAILED`/`STOPPED` | Preserved as success envelope; not converted to protocol error | MCP failure merely because of text keywords |
| Started/accepted perception call with stripped `then` | Normal success result | Remains success; only arming parameter stripped | Whole-call failure |
| Motion outcome uncertain / transport failure | Server returns `isError=true` with uncertainty text; authority disposition untouched | Diagnostic propagated; no retry, no auto restart, no inferred stop | Safe-to-retry or confirmed stopped |
| Urgent stop with failed/uncertain state | Collected stop-call failures; feedback states actual motion state is unknown/unconfirmed | Existing stop order preserved; no new stop path; forbids auto-resume | “All movement confirmed stopped” |

## Acceptance matrix R1–R16

| ID | Requirement | Result | Deterministic test / evidence |
|---|---|---|---|
| **R1** | Capability conflict mislabeled as normal result — RED reproduced on frozen Base; GREEN returns tool error with preserved diagnostics (busy capability, duplicate start, different-tool conflict, instant-holder timeout) | **PASS** | RED failed all 4 server tests (`isError` absent). GREEN: `test_b2_01_busy_capability_refusal_is_tool_error`, `test_b2_01_duplicate_start_refusal_is_tool_error_and_preserves_holder`, `test_b2_01_different_tool_conflict_refusal_is_tool_error`, `test_b2_01_instant_holder_timeout_refusal_is_tool_error` in `evidence/green/mcp_failure_green.log` |
| **R2** | Adapter text API fails to propagate `isError` — RED `call_tool_text` returned text without raising; GREEN raises `McpError` with joined multi-text diagnostics and original result | **PASS** | RED: `test_b2_02_call_tool_text_raises_with_all_diagnostics_and_original_result` and empty-error test failed `DID NOT RAISE`. GREEN same tests + `test_b2_02_call_tool_texts_preserves_all_and_empty_results`, `test_b2_02_error_flag_not_inferred_from_text_keywords` |
| **R3** | LangChain `ToolMessage` status incorrect — RED status was `success`; GREEN real LangChain tool call produces `status=="error"`, matching `tool_call_id`, visible diagnostic, following normal call succeeds, no unanswered tool call | **PASS** | RED: `test_b2_03_langchain_tool_failure_marks_toolmessage_error` and `test_b2_03_real_graph_failure_then_normal_tool_answers_every_call` failed `assert 'success' == 'error'`. GREEN both pass; real graph test asserts `_unanswered_tool_calls(...) == []` and calls `["fail_tool", "ok_tool"]` |
| **R4** | Continuation reports failure as success — RED emitted `"Automatically executed ..."`; GREEN reports `"failed with error"` diagnostic with no success wording for `isError` and local refusal | **PASS** | RED: `test_b2_04_continuation_failure_not_reported_as_success`, `test_b2_04_continuation_local_refusal_reports_failure_without_mcp_call` failed on success wording. GREEN both pass; normal success test passes |
| **R5** | CLI failure exit code incorrect — RED all four commands exited 0; GREEN `mcp call`, `mcp status`, `mcp modules`, `agent-send` exit 1 with stderr diagnostic | **PASS** | RED: `test_b2_05_iserror_commands_exit_nonzero_and_keep_diagnostic` all 4 parameter cases failed `assert 0 == 1`. GREEN all pass; normal output and JSON-RPC/HTTP/connection error tests pass |
| **R6** | Urgent stop feedback lacked actual state uncertainty — RED claimed movement skills interrupted without failure/unknown; GREEN reports failed stop diagnostics and unknown/unconfirmed state, never confirmed stopped, forbids auto-resume | **PASS** | RED: `test_b2_04_urgent_stop_failure_feedback_reports_unknown_state` (isError/raise) and `test_b2_04_urgent_stop_success_feedback_does_not_claim_confirmed_stop` failed. GREEN all pass; call order equals exact 7-stop-tool order |
| **R7** | Original MCP structured result fully preserved (`content`, `structuredContent`, `isError`) | **PASS** | `test_b2_02_call_tool_returns_complete_result`, `test_b2_02_call_tool_text_raises_with_all_diagnostics_and_original_result` (asserts `McpError.result`), `test_b2_02_call_tool_text_empty_error_keeps_structured_details` |
| **R8** | Normal text, image and successful calls remain compatible | **PASS** | `test_b2_02_call_tool_texts_preserves_all_and_empty_results`, `test_b2_03_stripped_arming_perception_call_remains_success`, `test_b2_04_continuation_normal_success_compatible`, CLI normal output tests; existing `test_mcp_client_unit.py::test_image_result_follows_as_a_tool_tagged_user_turn` passed in `evidence/regression/mcp_adapter_server_client_unit.log` |
| **R9** | `BLOCKED`/`FAILED`/`STOPPED` domain states preserved, not treated as protocol failures | **PASS** | `test_b2_09_structured_skill_domain_status_is_preserved` (server `structuredContent` and text JSON) and `test_b2_02_structured_domain_status_without_iserror_is_success` (adapter) for all three statuses |
| **R10** | Duplicate-start refusal leaves original holder/token unchanged | **PASS** | `test_b2_01_duplicate_start_refusal_is_tool_error_and_preserves_holder`: original token remains holder, still committed, snapshot unchanged; busy/different/instant tests also assert holder unchanged |
| **R11** | RPC timeout/transport error does not release committed motion authority | **PASS** | Frozen M3-05 tests preserved in `evidence/regression/rework_03_9_tests.log` (`test_b3_post_commit_rpc_response_loss_preserves_token_until_stop`) and `evidence/regression/rework_04_11_tests.log` (`test_f3_committed_background_rpc_cancellation_preserves_token`, `test_f5_instant_recovery_rpc_timeout_preserves_token_until_actual_completion`) |
| **R12** | Stop preemption preserves first stop result, does not re-execute, does not harm new task | **PASS** | Frozen `test_stop_preemption.py` tests in `evidence/regression/agent_authority_continuation_stop.log` and `evidence/regression/rework_01_39_tests.log`: `test_r5_mcp_stop_preemption_executes_stop_once_and_preserves_result`, `test_r5_different_holder_and_requested_stop_tool_each_run_once`, `test_r5_stop_target_token_mismatch_does_not_stop_new_task`, `test_r5_preempt_skips_when_original_holder_token_was_replaced` |
| **R13** | Admission cancellation, late acquire and exact-token cleanup preserved | **PASS** | Frozen `evidence/regression/rework_05_5_tests.log` (`test_ac1..ac5`) and `evidence/regression/rework_04_11_tests.log` (atomic commit/abort/cancellation tests) |
| **R14** | Continuation authority is not re-granted after failure | **PASS** | `test_b2_04_continuation_failure_not_reported_as_success` and local-refusal test assert `_continuation_authority is None` and cancel epoch incremented; existing `evidence/regression/agent_authority_continuation_stop.log` FINAL-GATE/FINAL-RC/STOP-RACE tests pass |
| **R15** | Local permission refusal triggers no remote motion RPC | **PASS** | `test_b2_03_local_permission_refusal_is_tool_error_without_mcp_call` (active_vln + agent_send) and `test_b2_04_continuation_local_refusal_reports_failure_without_mcp_call` assert zero MCP calls; existing `test_auth_gate_matrix.py` / `test_auth_closure_matrix.py` pass in `evidence/regression/agent_authority_continuation_stop.log` |
| **R16** | No automatic retry or automatic motion restart | **PASS** | Failure tests assert exactly one call (`calls == ["follow_person"]` / `["move"]`) or zero calls for local refusals; refusal server tests assert requester RPC not called; continuation failure path does not queue a retry or restart |

## Regression and baseline inheritance

- Inherited B1 baseline **340 unique tests** (337 passed, 3 pre-existing LCM
  environment failures) reproduced by the S1–S16 union in
  `evidence/regression/dedup_collect_only.log`.
- New B2 tests are counted separately: **41 collected/passed** (S17), 41 new
  vs baseline.
- Additional required suites in this task: Agent authority/continuation/stop
  **125 passed** (S18, adds 120 unique), MCP adapter/server/client unit
  **36 passed** (S19, adds 7 unique), CLI `test_dimos.py` **52 passed** (S20,
  adds 52 unique).
- All executed suites union S1–S20: **560 unique tests** (557 passed + 3
  pre-existing LCM failures) per `dedup_collect_only.log`; individual suite
  counts/exit codes are recorded in `execution_report.json` and the logs under
  `evidence/regression/`.
- The 3 full `test_navigation.py` failures are the same frozen-baseline
  `RuntimeError: LCM handler thread failed to start within 5s` failures:
  `test_stop_movement`, `test_start_exploration`,
  `test_go_to_semantic_location` (compared with B1 log; no new rejection or
  code-path regression).
