# M3-06B-B2-MCP-FAILURE-SEMANTICS Execution Report

## Identification

- **Task ID:** M3-06B-B2-MCP-FAILURE-SEMANTICS
- **Issue:** #39 — https://github.com/CornerOfSkyline/dimos/issues/39
- **Repository:** `CornerOfSkyline/dimos`
- **Base branch:** `main`
- **Frozen Base SHA:** `de59e71b433de90f3825bc754fd5dba1cfe5f3aa`
- **Upstream reference:** `dimensionalOS/dimos#5418`, merge
  `913ba6b26661bac049030610977553b8e5171927`
- **Branch:** `task/m3-06b-b2-mcp-failure-semantics`
- **Implementation SHA:** `95b3b66e4d70ff63f27ba1587d0a68d812967b81`
- **Evidence SHA (`head_sha` in JSON):**
  `6491083e8bda665fe60db69235de6862668e96e3`
- **Final PR head:** trailing report-binding commit on top of the evidence SHA
  (changes only `execution_report.json`, `execution_report.md` and
  `MANIFEST.sha256` inside this task evidence directory)
- **Execution status:** `REVIEW_READY`
- **Merge authorization:** NOT AUTHORIZED

## Implementation summary

### B2-01 — Server failure semantics

`dimos/dimos/agents/mcp/mcp_server.py`: the two explicit capability-conflict
refusal branches in `_handle_tools_call()` now return
`_jsonrpc_tool_error()` instead of `_jsonrpc_result_text()`:

- duplicate start when `allow_same_tool_takeover=False`;
- general busy / different-tool conflict, including instant-holder timeout.

Refusal text is preserved verbatim. JSON-RPC protocol errors remain distinct.
`CapabilityRegistry`, admission cancellation guard, provisional/committed token
disposition, exact-token release, stop preemption, recovery lifecycle and
`allow_same_tool_takeover` policy were not modified.

### B2-02 — Adapter failure propagation

`dimos/dimos/agents/mcp/mcp_adapter.py`:

- `call_tool()` still returns the complete MCP result dict (content,
  `structuredContent`, `isError`).
- Added shared `tool_content_text()` and `checked_tool_content()` helpers.
- Added `call_tool_texts()` returning all content items; `call_tool_text()`
  delegates to it and keeps first-item/empty compatibility.
- `checked_tool_content()` raises `McpError` on `isError=true`, joining all
  text diagnostics; when text is empty it falls back to tool name and
  `structuredContent` JSON. `McpError.result` preserves the original complete
  MCP result, including structured error details.
- Structured `SkillResult` without `isError` remains a normal success envelope;
  no text-keyword motion inference and no automatic retry.

### B2-03 — Agent / LangChain

`dimos/dimos/agents/agent.py`:

- `_mcp_tool_to_langchain()` checks `checked_tool_content()` at the conversion
  boundary and maps `McpError` to `ToolException`; `StructuredTool` sets
  `handle_tool_error=True`, producing LangChain `ToolMessage.status == "error"`
  with matching `tool_call_id` and visible diagnostics.
- Local explicit permission refusals (product-turn motion guard and
  `agent_send` self-message refusal) now carry `isError=True`; refusal
  conditions, ordering, text and zero remote RPC behavior are unchanged.
- Stripping the continuation-arming parameter from a product-turn perception
  call still leaves that call a normal success (not a whole-call failure).
- Preserved image/non-text handling, `_begin_tool_invocation()`, freshness
  gating, product-turn motion guard, explicit user authority, arming ledger,
  cancellation epoch, one-shot consumption and M3-06A `Connection: close`.

### B2-04 — Continuation and urgent-stop feedback

`dimos/dimos/agents/agent.py`:

- `dispatch_continuation()` validates the result through
  `checked_tool_content()` inside the existing failure handler; `isError=true`
  and explicit local refusals queue
  `"Continuation '<tool>' failed with error: <diagnostic>"` and never the
  `"Automatically executed"` success wording. Authority remains consumed
  one-shot, with no re-grant or retry.
- `_interrupt_movement_skills()` preserves the existing seven-tool stop order
  and control logic, now collects raised/`isError` stop-call failures.
- Urgent-stop feedback reports called-stop failures and states that actual
  motion state is unknown/unconfirmed (not "all movement confirmed stopped"),
  forbids automatic resumption, and adds no new motion/stop path.

### B2-05 — CLI

`dimos/dimos/cli/commands/mcp.py`:

- `mcp call` uses `call_tool_texts()`; `mcp status`, `mcp modules` and
  `agent-send` inherit failure through `call_tool_text()`. All four exit 1 with
  stderr diagnostic on MCP `isError=true`.
- Normal multi-content/empty/JSON output and exit codes remain compatible;
  JSON-RPC error, HTTP error and connection error handling are preserved.

## RED / GREEN acceptance matrix

- **RED on frozen Base original production code**
  (`evidence/red/mcp_failure_red.log`): **24 failed, 17 passed**.
  Real behavioral failures reproduced R1–R6: conflict refusals lacked
  `isError`, adapter text API did not raise, LangChain `ToolMessage.status`
  was `success`, continuation used `"Automatically executed"`, CLI exited 0,
  and urgent-stop feedback lacked failure/unknown state. No artificial
  assertion failure was injected.
- **GREEN on implementation**
  (`evidence/green/mcp_failure_green.log`): **41 passed** — 27 Agent/MCP/
  server/adapter tests plus 14 CLI tests.

| Case | Result | Evidence |
|---|---|---|
| R1 conflicts (busy, duplicate start, different-tool, instant timeout) | PASS | `test_b2_01_busy_capability_refusal_is_tool_error`; `test_b2_01_duplicate_start_refusal_is_tool_error_and_preserves_holder`; `test_b2_01_different_tool_conflict_refusal_is_tool_error`; `test_b2_01_instant_holder_timeout_refusal_is_tool_error` |
| R2 adapter text API propagates `isError` | PASS | `test_b2_02_call_tool_text_raises_with_all_diagnostics_and_original_result`; `test_b2_02_call_tool_text_empty_error_keeps_structured_details`; `test_b2_02_error_flag_not_inferred_from_text_keywords` |
| R3 LangChain ToolMessage error / id / diagnostics / later success / no unanswered call | PASS | `test_b2_03_langchain_tool_failure_marks_toolmessage_error`; `test_b2_03_real_graph_failure_then_normal_tool_answers_every_call` |
| R4 continuation failure and local refusal reported as failure | PASS | `test_b2_04_continuation_failure_not_reported_as_success`; `test_b2_04_continuation_local_refusal_reports_failure_without_mcp_call` |
| R5 CLI failure exit code and stderr diagnostics | PASS | `test_b2_05_iserror_commands_exit_nonzero_and_keep_diagnostic` (4 commands); `evidence/regression/cli_failure_propagation.log` |
| R6 urgent-stop feedback uncertainty / no confirmed-stop claim | PASS | `test_b2_04_urgent_stop_failure_feedback_reports_unknown_state` (isError/raise); `test_b2_04_urgent_stop_success_feedback_does_not_claim_confirmed_stop` |
| R7 raw structured MCP result preserved | PASS | `test_b2_02_call_tool_returns_complete_result`; `McpError.result` assertions |
| R8 normal text/image/success compatibility | PASS | `test_b2_02_call_tool_texts_preserves_all_and_empty_results`; `test_b2_03_stripped_arming_perception_call_remains_success`; `test_b2_04_continuation_normal_success_compatible`; existing image test in `mcp_adapter_server_client_unit.log` |
| R9 domain statuses `BLOCKED`/`FAILED`/`STOPPED` preserved | PASS | `test_b2_09_structured_skill_domain_status_is_preserved`; `test_b2_02_structured_domain_status_without_iserror_is_success` |
| R10 duplicate-start refusal preserves holder/token | PASS | `test_b2_01_duplicate_start_refusal_is_tool_error_and_preserves_holder` (original token committed/snapshot unchanged) |
| R11 RPC timeout/transport error preserves committed authority | PASS | `evidence/regression/rework_03_9_tests.log` and `rework_04_11_tests.log` (F3/F5) |
| R12 stop preemption first result, single execution, new-task isolation | PASS | `evidence/regression/agent_authority_continuation_stop.log` stop-preemption tests |
| R13 admission cancellation/late acquire/exact-token cleanup | PASS | `evidence/regression/rework_05_5_tests.log` AC1–AC5; `rework_04_11_tests.log` |
| R14 continuation authority one-shot / no re-grant after failure | PASS | new continuation failure tests assert `_continuation_authority is None` and epoch consumed |
| R15 local permission refusal triggers no remote RPC | PASS | `test_b2_03_local_permission_refusal_is_tool_error_without_mcp_call`; `test_b2_04_continuation_local_refusal_reports_failure_without_mcp_call`; existing auth gate/closure tests |
| R16 no automatic retry or restart | PASS | failure tests assert one call (or zero for local refusals); refusal tests assert requester RPC not called; no retry path added |

Detailed taxonomy and authority-preservation audit:
`failure_semantics_matrix.md` and `authority_preservation_audit.md`.

## Regression results

| Check | Result | Log |
|---|---|---|
| B2 new tests (Agent/MCP + CLI) | 41 passed | `evidence/green/mcp_failure_green.log` |
| CLI failure propagation (`test_mcp_failure_semantics` + `test_dimos`) | 66 passed | `evidence/regression/cli_failure_propagation.log` |
| CLI `test_dimos.py` | 52 passed | `evidence/regression/cli_test_dimos.log` |
| MCP adapter/server/client unit | 36 passed | `evidence/regression/mcp_adapter_server_client_unit.log` |
| Agent authority/continuation/stop | 125 passed | `evidence/regression/agent_authority_continuation_stop.log` |
| M3-05.2 frozen suite | 85 passed | `evidence/regression/m3_05_2_85_tests.log` |
| REWORK-01 frozen suite | 39 passed | `evidence/regression/rework_01_39_tests.log` |
| MCP/Capability frozen suite | 59 passed | `evidence/regression/mcp_capability_59_tests.log` |
| REWORK-02 frozen suite | 32 passed | `evidence/regression/rework_02_32_tests.log` |
| REWORK-03 frozen suite | 9 passed | `evidence/regression/rework_03_9_tests.log` |
| REWORK-04 frozen suite | 11 passed | `evidence/regression/rework_04_11_tests.log` |
| REWORK-05 frozen suite | 5 passed | `evidence/regression/rework_05_5_tests.log` |
| Lifecycle integration | 110 passed | `evidence/regression/lifecycle_integration_110.log` |
| M3-06A A1 position tracker | 1 passed | `evidence/regression/m3_06a_a1_position_tracker.log` |
| M3-06A A2 heading | 4 passed | `evidence/regression/m3_06a_a2_heading.log` |
| M3-06A A2 full navigation | 18 passed, 3 pre-existing LCM failures | `evidence/regression/m3_06a_a2_full_navigation_lcm_env.log` |
| M3-06A A3 MCP client unit | 20 passed | `evidence/regression/m3_06a_a3_mcp_client_unit.log` |
| M3-06A A4/A5 selected ×3 | 3 passed each run | `evidence/regression/m3_06a_a4_a5_selected_run_1..3.log` |
| M3-06A A4/A5 full topic video | 17 passed | `evidence/regression/m3_06a_a4_a5_full_topic_video.log` |
| M3-06A A6 direct rate ×5 | 1 passed each run | `evidence/regression/m3_06a_a6_direct_rate_run_1..5.log` |
| M3-06A combined frozen regression | 110 passed | `evidence/regression/m3_06a_combined_110.log` |
| Real Chromium CDP ×3 | 1 passed each | `evidence/regression/cdp_run_1..3.log` |
| B1 replay adapter | 8 passed | `evidence/regression/b1_replay_adapter_green.log` |
| Memory/Replay related | 88 passed, 272 deselected | `evidence/regression/memory_replay_related.log` |
| Ruff changed files excluding pre-existing agent.py RUF001 | All checks passed | `evidence/static/ruff_clean_files.log` |
| Scoped Mypy (4 production files) | Success, no issues | `evidence/static/mypy.log` |

### Deduplicated collect-only statistics

`evidence/regression/dedup_collect_only.log` records the exact node-ID union:

- Inherited B1 baseline S1–S16: **340 unique tests** (337 passed,
  3 pre-existing LCM failures) — reproduced exactly.
- New B2 test files S17: **41 collected/passed**, all 41 new vs baseline.
- Agent authority/continuation/stop S18: **125 collected** (120 additional
  unique beyond baseline+B2), all passing.
- MCP adapter/server/client unit S19: **36 collected** (7 additional unique),
  all passing.
- CLI `test_dimos.py` S20: **52 collected** (52 additional unique), all passing.
- All executed suites union S1–S20: **560 unique tests** (557 passed + 3
  pre-existing LCM failures).

The 3 full `test_navigation.py` failure names and RuntimeError messages
(`LCM handler thread failed to start within 5s`) match the frozen B1/M3-06A
baseline: `test_stop_movement`, `test_start_exploration`,
`test_go_to_semantic_location`. No new failure was introduced.

## Static, scope and limitations

- Only the 4 allowed production files changed, plus deterministic tests and
  task evidence. No B3–B6, wholesale #5418/#6112 port, dependency install,
  package migration, user primary-workspace change, PR #34/#36/#38 or closed
  Issue #35/#37 change, V2/RLInf, GPU simulation/model inference, real robot,
  history rewrite, force push, or merge was performed.
- `dimos/dimos/cli/test_dimos.py` test double was extended with
  `call_tool_texts()` because CLI now uses the shared adapter API; its
  original call/arguments/output assertions are unchanged. No existing test
  was deleted, skipped, xfailed or weakened.
- `agent.py` retains 2 pre-existing Ruff `RUF001` fullwidth punctuation
  findings identical to frozen Base (baseline lines 1097, current lines 1126);
  all other changed files pass Ruff and scoped Mypy is clean.
- Urgent-stop feedback deliberately reports actual motion state as
  unknown/unconfirmed and forbids automatic resumption; it adds no new stop or
  motion control path.
- PR merge remains NOT AUTHORIZED pending independent Gate Review and explicit
  user authorization.
- Evidence manifest: `MANIFEST.sha256`.
