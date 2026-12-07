# M3-04E2-LIVE-01 — Native Agent Blueprint Integration

- Base: `task/m3-04e2-agent-supervised-vln` @
  `b9bbaf9757605395f4868e7f18f202f675a6a829`
- Branch: `task/m3-04e2-live-agent-vln`
- Status: **OFFLINE_INTEGRATION_COMPLETE**
- Live Agent / ActiveVLN / Isaac GPU / real robot: **NOT RUN**
- Merge: **NOT_AUTHORIZED**

## 1. Source-audit result

The implementation follows the native pattern in the local checkout:

```python
autoconnect(
    reference_runtime_blueprint,
    reference_active_vln_skill,
    reference_supervisor_skill,
    AgentLlmBudgetModule.blueprint(...),
    McpServer.blueprint(),
    Agent.blueprint(...),
)
```

Key native facts used:

- `Agent.blueprint()` is the same Agent module used by
  `unitree_go2_agentic`; this task does not reimplement Agent/MCP/Chat.
- `ModuleCoordinator.start_all_modules()` starts every module before
  `_send_on_system_modules()`; therefore the budget module's environment
  (`OPENAI_BASE_URL`) is set before `Agent._rebuild_agent()` constructs its
  ChatOpenAI model.
- `McpServer` discovers `@skill` methods from the included Skill modules.
- The Cockpit `Chat` panel is bound to `human_input` / `agent` /
  `agent_idle`; `Video` uses the stream name `color_image`.
- `Agent._fetch_tools` classifies only `CAP_MOVEMENT + background` tools as
  motion starts. The reference execute tool is instant and explicitly
  `CAP_MOVEMENT`; it cannot start a background motion task, and the Agent
  product-turn guard does not misclassify it.

The physical `IsaacGo2Connection`, `IsaacActiveVlnSkill` (Native single-axis
loop), `unitree_go2_agentic_activevln` and the cockpit that contains them are
not part of this blueprint.

## 2. New files

### Reference runtime

- `dimos/dimos/navigation/experimental/active_vln/reference_runtime.py`
  - `ReferenceVlnRuntime` with `ReferenceVlnRuntimeSpec`.
  - Live mode connects to the M3-04E reference Unix socket
    (`set_pose/get_pose/capture`); offline-fixture mode provides
    deterministic poses/captures for CPU tests.
  - Publishes the actual reference RGB on `color_image`.
  - `stop_reference` records a reference stop; no physical rest claim.
  - No `cmd_vel`, no Native Backend.

### Reference ActiveVLN Skill

- `dimos/dimos/navigation/experimental/active_vln/reference_active_vln_skill.py`
  - Native `@skill` methods:
    - `create_reference_navigation_task(instruction)`
    - `reference_vln_infer(task_id="")`
    - `reference_vln_execute(task_id="", action_chunk_json="")`
    - `get_reference_navigation_status(task_id="")`
    - `reference_vln_verify_goal(task_id="")`
    - `stop_reference_vln(task_id="")`
  - One `reference_vln_infer` = at most one task30 request.
  - One `reference_vln_execute` = at most one
    `PrefixSafeReferenceExecutor` chunk.
  - No internal episode loop.
  - Uses the complete task30 prompt/history (`build_task30_messages`), model
    manifest identity, ActionChunkCompiler/PrefixSafeReferenceExecutor,
    `ExecutionFeedback`, and the reference runtime.
  - A stale/old `action_chunk_id` or observation ID is rejected; a blocked
    chunk is never replayed; partial prefix + blocked + skipped actions are
    returned; `physical_success=false`.
  - ActiveVLN has its own `RequestBudgetLedger` (12 per episode); every
    inference attempt, including failures, consumes one reservation.

### Reference Supervisor Skill

- `dimos/dimos/navigation/experimental/active_vln/reference_navigation_task_supervisor_skill.py`
  - Subclass of the unchanged M3-04E2 `NavigationTaskSupervisorSkill`.
  - Adds only a read-only bridge to the reference skill's authoritative
    structured state for `POLICY_DECISION`, `OBSERVATION_READY`,
    `EXECUTION_FEEDBACK` and `GOAL_VERIFICATION` events.
  - The inherited safety state machine, budgets, STOP priority, same-block
    escalation and independent verification are unchanged.
  - Advice-only; no CAP_MOVEMENT.

### Agent LLM hard budget

- `dimos/dimos/agents/llm_budget_proxy.py`
  - `RequestBudgetLedger`: thread-safe per-run ledger; `try_acquire` is
    atomic and fails closed.
  - `LlmBudgetProxyServer`: threaded HTTP proxy at the actual provider HTTP
    boundary. `/v1/chat/completions` and `/v1/responses` reserve before
    forwarding; 429 is returned without an upstream call when exhausted.
    Upstream failures/timeouts and client retries consume reservations.
  - `AgentLlmBudgetModule`: starts the proxy, sets `OPENAI_BASE_URL` /
    `OPENAI_API_KEY` for the native Agent, and exposes the budget status
    RPC. Default 24 Agent LLM requests per run.
  - The ActiveVLN ledger is a separate `RequestBudgetLedger` (12) in the
    reference skill; the two never share counters.

### Prompt and blueprints

- `dimos/dimos/navigation/experimental/active_vln/reference_vln_agent_prompt.py`
  — dedicated VLN Agent system prompt (task-level supervision, no physical
  motion, no target truth, separate success flags).
- `dimos/dimos/robot/unitree/go2/blueprints/agentic/isaac_agent_reference_vln.py`
  — native Agent/MCP/Reference/Supervisor/Budget blueprint.
- `dimos/dimos/robot/unitree/go2/blueprints/agentic/isaac_agent_reference_vln_cockpit.py`
  — native `Chat` + `Video("color_image")` cockpit; no Teleop, no VoiceInput,
  no WebInput; the base blueprint remains importable without the web extra.

M3-04E2's `NavigationTaskSupervisorSkill`, `NavigationTaskSupervisor`,
`PrefixSafeReferenceExecutor` and `ExecutionFeedback` were not modified.

## 3. Blueprint graph

`isaac_agent_reference_vln` modules:

- `referencevlnruntime` — reference pose/capture, `color_image` Out.
- `referenceactivevlnskill` — reference task/infer/execute/verify/stop; module ref `runtime`.
- `referencenavigationtasksupervisorskill` — supervisor + read-only ref bridge.
- `agentllmbudgetmodule` — 24-request Agent LLM proxy.
- `mcpserver` — native tool discovery.
- `agent` — native DimOS Agent with the dedicated VLN prompt.

No `IsaacGo2Connection`, `IsaacActiveVlnSkill`, `tele_cmd_vel` or `cmd_vel`
stream/module is present.

## 4. Offline integration evidence

Tests are CPU-only; the Agent LLM is the existing `MockModel` fixture; the
reference runtime is `offline_fixture`; the provider budget tests use a
local Mock HTTP provider. No real provider, task30, vLLM, Isaac or robot was
started.

| Area | Test result |
|---|---|
| Blueprint import / atom graph / stream wiring / cockpit | PASS (5 tests) |
| Reference Skill one-request/one-chunk, blocked prefix, replay rejection, goal verifier | PASS (3 tests) |
| Agent LLM budget 24/25, concurrency, retries, fail-closed, ChatOpenAI boundary, independent ActiveVLN ledger | PASS (7 tests) |
| Native Agent + MCP + real Reference Skill/Supervisor tool loop (MockModel) | PASS (1 test) |
| M3-04E2 supervisor/prefix/feedback regression | 18 passed |
| Existing ActiveVLN regression | 114 passed |
| Runtime / Isaac observation regression | 93 passed |

The native integration test proves that the DimOS Agent (not a Python
runner) issues the MCP tool calls and receives ToolMessages through the
real Agent/MCP chain; the reference skill executes the blocked prefix,
returns feedback, gets a new observation, replans, and an independent
geometric verifier returns success.

## 5. Status matrix

| Item | Status |
|---|---|
| AGENT_BLUEPRINT | **CREATED** |
| CHAT_STREAMS | **CONNECTED** (`human_input`/`agent`/`agent_idle`) |
| MCP_TOOL_DISCOVERY | **PASS (native MCP)** |
| AGENT_TOOL_CALLING | **PASS (real Agent/MCP; MockModel LLM)** |
| REFERENCE_SKILL | **INTEGRATED (offline fixture; live socket not run)** |
| SUPERVISOR_INTEGRATION | **PASS (offline blocked→reobserve→replan→verify)** |
| AGENT_LLM_BUDGET | **PASS (HTTP boundary, 24, concurrency/fail-closed)** |
| ACTIVEVLN_BUDGET | **PASS (independent 12 ledger)** |
| LIVE_AGENT | **NOT_RUN** |
| LIVE_ACTIVEVLN | **NOT_RUN** |
| ISAAC_GPU | **NOT_RUN** |
| REAL_ROBOT | **NOT_PERFORMED** |
| MERGE | **NOT_AUTHORIZED** |

## 6. Limits / next gate

- Live reference socket, real task30 service, real Agent gateway and Isaac
  GPU were not started.
- The Agent LLM budget proxy is tested at the HTTP boundary with a Mock
  Provider and a ChatOpenAI client; it has not been exercised against the
  real gateway in a live run.
- The reference skill's live HTTP path (task30 8004) is implemented but not
  exercised; offline tests use a policy fixture.
- Remote CI has not been run; no PR was created.
- Next stage: M3-04E2-LIVE-02 / live integration after independent review,
  with the allowed GPU/model/Agent budgets and the protected 8003/7780/Isaac
  services.

## 7. Reproduction commands

```bash
cd dimos
PYTHONPATH=<worktree>/dimos .venv/bin/python -m pytest \
  dimos/navigation/experimental/active_vln/test_m3_04e2_live01_blueprint.py \
  dimos/navigation/experimental/active_vln/test_m3_04e2_live01_reference_skill.py \
  dimos/agents/test_m3_04e2_llm_budget.py \
  dimos/agents/test_m3_04e2_reference_agent_integration.py \
  dimos/navigation/experimental/active_vln/test_m3_04e2_agent_supervised.py -q
```

Expected: 34 passed (16 new + 18 M3-04E2). Regressions: 114 and 93 passed.
