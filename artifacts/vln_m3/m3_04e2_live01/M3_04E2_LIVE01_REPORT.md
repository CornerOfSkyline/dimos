# M3-04E2-LIVE-01 — Native Agent Blueprint Integration Report

- Task: `M3-04E2-LIVE-01-NATIVE-AGENT-BLUEPRINT`
- Base: `task/m3-04e2-agent-supervised-vln` @
  `b9bbaf9757605395f4868e7f18f202f675a6a829`
- Branch: `task/m3-04e2-live-agent-vln`
- Status: **OFFLINE_INTEGRATION_COMPLETE**
- Live Agent / ActiveVLN / Isaac GPU / real robot: **NOT RUN**
- Merge: **NOT_AUTHORIZED**

## 1. Result matrix

| Item | Status |
|---|---|
| AGENT_BLUEPRINT | **CREATED** (native `Agent.blueprint()`) |
| CHAT_STREAMS | **CONNECTED** (`human_input` / `agent` / `agent_idle`) |
| MCP_TOOL_DISCOVERY | **PASS** (real McpServer; Agent fetched tools) |
| AGENT_TOOL_CALLING | **PASS** (real DimOS Agent/MCP loop, MockModel LLM) |
| REFERENCE_SKILL | **INTEGRATED** — offline fixture; live socket not run |
| SUPERVISOR_INTEGRATION | **PASS** — blocked → reobserve → replan → verify offline |
| AGENT_LLM_BUDGET | **PASS** — 24-request HTTP-boundary gate |
| ACTIVEVLN_BUDGET | **PASS** — independent 12-request ledger |
| LIVE_AGENT | **NOT_RUN** |
| LIVE_ACTIVEVLN | **NOT_RUN** |
| ISAAC_GPU | **NOT_RUN** |
| REAL_ROBOT | **NOT_PERFORMED** |
| MERGE | **NOT_AUTHORIZED** |

## 2. What was built

### Native Agent blueprint

`dimos/dimos/robot/unitree/go2/blueprints/agentic/isaac_agent_reference_vln.py`

```
autoconnect(
    ReferenceVlnRuntime.blueprint(...),
    ReferenceActiveVlnSkill.blueprint(...),
    reference_navigation_task_supervisor_skill,
    AgentLlmBudgetModule.blueprint(...),
    McpServer.blueprint(),
    Agent.blueprint(
        model="openai:<configured gateway model>",
        system_prompt=REFERENCE_VLN_AGENT_SYSTEM_PROMPT,
    ),
)
```

Modules: `referencevlnruntime`, `referenceactivevlnskill`,
`referencenavigationtasksupervisorskill`, `agentllmbudgetmodule`,
`mcpserver`, `agent`.

No `IsaacGo2Connection`, `IsaacActiveVlnSkill`, `tele_cmd_vel`, Native
Backend or physical motion stream is in the reference blueprint.

### Cockpit

`dimos/dimos/robot/unitree/go2/blueprints/agentic/isaac_agent_reference_vln_cockpit.py`

```
autoconnect(
    isaac_agent_reference_vln,
    cockpit(layout=Row(
        Video("color_image", title="Reference RGB"),
        Chat(title="VLN Navigation Agent"),
    )),
)
```

Chat binds the native Agent streams; Video binds the reference runtime's
actual `color_image` stream.  No Teleop, VoiceInput, WebInput or Native
Backend.  The base Agent blueprint imports without the web extra.

### Reference runtime / skill

`reference_runtime.py` provides the kujiale reference pose/capture surface and
publishes RGB on `color_image`; live mode uses the M3-04E reference Unix
socket, offline-fixture mode is CPU-only.

`reference_active_vln_skill.py` provides the native `@skill` surface:

- `create_reference_navigation_task(instruction)`
- `reference_vln_infer(task_id="")` — one task30 request at most
- `reference_vln_execute(task_id="", action_chunk_json="")` — one prefix-safe
  chunk at most, `physical_success=false`
- `get_reference_navigation_status(task_id="")`
- `reference_vln_verify_goal(task_id="")` — independent geometric verifier
- `stop_reference_vln(task_id="")` — reference stop; measured rest
  `NOT_APPLICABLE`

The skill never loops an episode, never executes a partial primitive, never
replays a blocked decision/old observation, and preserves executed prefix /
blocked action / skipped actions.

`reference_navigation_task_supervisor_skill.py` subclasses M3-04E2's
unchanged supervisor skill and adds only a read-only bridge to the reference
skill's authoritative structured decision/feedback/observation/verification
state.  The existing supervisor state machine and safety gates are unchanged.

### Agent LLM hard budget

`dimos/dimos/agents/llm_budget_proxy.py`:

- atomic per-run `RequestBudgetLedger`;
- local HTTP proxy at the provider boundary;
- 24 Agent LLM requests/run; 429 before upstream when exhausted;
- retries/timeouts/failures count;
- concurrent requests cannot exceed the cap;
- ledger failure returns 503 without an upstream call;
- `AgentLlmBudgetModule` sets `OPENAI_BASE_URL` before the native Agent
  constructs its ChatOpenAI model.

ActiveVLN has a separate 12-request ledger in the reference skill; the two
budgets are independent.

### Agent system prompt

`reference_vln_agent_prompt.py` describes the task-level loop, one
inference/one chunk per call, BLOCKED → new observation → redecision,
same-block TASK_LEVEL_RECOVERY, independent goal verification, STOP/ACK/rest
separation, 12/24 budgets, no target truth to the VLN model, no low-level
motion, and separate success flags.

## 3. Native Agent/MCP proof

The test
`dimos/agents/test_m3_04e2_reference_agent_integration.py` builds the real
DimOS Agent + McpServer + Reference Runtime + Reference ActiveVLN Skill +
Reference Supervisor Skill and sends one user instruction through
`AgentTestRunner`.  The Agent LLM is the existing `MockModel` fixture (no
provider request); the Agent/MCP/tool/skill chain is real.

Verified tool sequence:

```
start_navigation_task
create_reference_navigation_task
report_navigation_event(VLN_STARTED)
reference_vln_infer
report_navigation_event(POLICY_DECISION)
reference_vln_execute                 -> BLOCKED prefix
report_navigation_event(EXECUTION_FEEDBACK)
report_navigation_event(OBSERVATION_READY)
reference_vln_infer                   -> new observation
report_navigation_event(POLICY_DECISION)
reference_vln_execute                 -> STOPPED
report_navigation_event(EXECUTION_FEEDBACK)
reference_vln_verify_goal             -> independent verified=true
report_navigation_event(GOAL_VERIFICATION)
```

ToolMessages in the Agent history contain the structured feedback, including
`BLOCKED`, `STOPPED`, `physical_success=false`, and the independent
verification.  No physical tool was exposed/called.

## 4. Tests

| Suite | Result |
|---|---|
| New LIVE-01 suite | **16 passed** |
| M3-04E2 supervisor/prefix/feedback regression | **18 passed** |
| Combined new + M3-04E2 | **34 passed** |
| Existing ActiveVLN regression | **114 passed** |
| Runtime / Isaac observation regression | **93 passed** |

New coverage:

- Blueprint import/atom graph/module refs/streams/cockpit wiring.
- Reference skill one-request/one-chunk, blocked prefix, no partial turn,
  no replay, new observation, independent goal verification, stop semantics.
- Agent LLM budget 24/25, concurrency, retries, fail-closed, ChatOpenAI
  boundary, independent ActiveVLN ledger.
- Native Agent/MCP tool loop with blocked→recover→verify (MockModel LLM).

CPU-only; local Mock HTTP provider only; no real provider/ActiveVLN/vLLM/
Isaac/robot.

## 5. Files

Code:

- `dimos/dimos/agents/llm_budget_proxy.py`
- `dimos/dimos/navigation/experimental/active_vln/reference_runtime.py`
- `dimos/dimos/navigation/experimental/active_vln/reference_active_vln_skill.py`
- `dimos/dimos/navigation/experimental/active_vln/reference_navigation_task_supervisor_skill.py`
- `dimos/dimos/navigation/experimental/active_vln/reference_vln_agent_prompt.py`
- `dimos/dimos/robot/unitree/go2/blueprints/agentic/isaac_agent_reference_vln.py`
- `dimos/dimos/robot/unitree/go2/blueprints/agentic/isaac_agent_reference_vln_cockpit.py`

Tests/fixtures:

- `dimos/dimos/agents/fixtures/m3_04e2_reference_agent.json`
- `dimos/dimos/agents/test_m3_04e2_llm_budget.py`
- `dimos/dimos/agents/test_m3_04e2_reference_agent_integration.py`
- `dimos/dimos/navigation/experimental/active_vln/test_m3_04e2_live01_blueprint.py`
- `dimos/dimos/navigation/experimental/active_vln/test_m3_04e2_live01_reference_skill.py`

Docs/status:

- `docs/engineering/M3_04E2_AGENT_BLUEPRINT_INTEGRATION.md`
- `M3_04E2_AGENT_BLUEPRINT_STATUS.json`
- `RESOURCE_USAGE.json`
- `tests/` and `evidence/native_agent_tool_loop.json`

## 6. Limits

- No live Agent gateway, task30 service, vLLM, Isaac GPU or real robot run.
- Offline fixture replaces the live reference socket and task30 HTTP path.
- The Agent LLM budget proxy is proven with Mock Provider/ChatOpenAI, not a
  real provider.
- No remote CI or PR; no merge.

## 7. Final declarations

| Declaration | Value |
|---|---|
| Real Robot Connection | **NOT_PERFORMED** |
| Real Robot Motion | **NOT_PERFORMED** |
| Model Training | **NOT_PERFORMED** |
| PPO Modification | **NOT_PERFORMED** |
| Existing 8003 Service | **UNCHANGED** |
| Existing 7780 Cockpit | **UNCHANGED** |
| Existing Isaac Server | **UNCHANGED** |
| Default Policy Path | **UNCHANGED** |
| V2 | **OFF** |
| PR Merge | **NOT_AUTHORIZED** |