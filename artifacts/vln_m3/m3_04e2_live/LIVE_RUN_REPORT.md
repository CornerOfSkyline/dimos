# M3-04E2-LIVE — Precheck Report

- Task: `M3-04E2-LIVE-AGENT-ASSISTED-VLN`
- Mode: Stage A — Reference Prefix-safe Navigation
- Base: `task/m3-04e2-agent-supervised-vln` @
  `100716a9782c2e63e5155c873831bfe8694ac563`
- Live branch: `task/m3-04e2-live-agent-vln`
- **Status: PRECHECK_BLOCKED**
- Live episode started: **NO**
- Task30 model requests: **0**
- Live Agent LLM requests: **0**
- vLLM launches: **0**
- Isaac GPU runs: **0**
- Real robot: **NOT_PERFORMED**
- Merge: **NOT_AUTHORIZED**

## 1. What was checked

| Check | Result |
|---|---|
| Live worktree / base head | created from `100716a…`; remote base verified |
| Episode `fine__kujiale_0047_6_1` / kujiale_0047 scene | present |
| Task30 converted model | present, SHA256 `cf169fc0…` matches manifest |
| Source checkpoint SHA (manifest) | `bab2952c…` |
| GPU0 | 6,234 / 49,140 MiB used; 43 GB free |
| Port 8004 | free; no independent task30 service started |
| Port 8003 | listening, PID 2474857 — **UNCHANGED** |
| Cockpit Isaac server | PID 3360794 — **UNCHANGED** |
| Agent LLM provider endpoint | reachable; one provider preflight chat request (max_tokens=1) made |
| Agent LLM hard budget/cap | **NOT CONFIGURED** |
| Named entry `isaac_agent_supervised_vln` | exists, but **has no Agent** (see B1) |
| Prefix-safe live wiring | **ABSENT** (see B2) |
| CPU baseline tests | 18 + 114 + 93 passed |

No 8004 vLLM service, Isaac reference service, Agent process, or live
episode was started.  The existing 8003 service and cockpit Isaac server
were not stopped, reloaded, or reconfigured.

## 2. Precheck blockers

### B1 — `isaac_agent_supervised_vln` is not an Agent entry

The M3-04E2 blueprint composes:

```
isaac_activevln_cockpit
  IsaacGo2Connection + IsaacActiveVlnSkill + McpServer + cockpit
+ navigation_task_supervisor_skill (advice-only, no CAP_MOVEMENT)
```

`Agent.blueprint()` is not present.  The only Agent-enabled ActiveVLN
blueprint is `unitree_go2_agentic_activevln`, which includes
`Agent.blueprint()` but uses the existing physical `active_vln` skill; it
does not use the Stage A reference surface, the `PrefixSafeReferenceExecutor`
or the supervisor skill.

Required by the task: a real Agent entry that can receive a natural-language
task and call the ActiveVLN/Supervisor tools.  The named entry cannot do
that as committed at `100716a`.

### B2 — Prefix-safe reference executor is not wired to any live Skill

`PrefixSafeReferenceExecutor` is imported only by the M3-04E2 tests.  The
live `IsaacActiveVlnSkill` constructs:

```
IsaacSingleAxisExecutor -> PolicyActionExecutor -> IsaacActiveVlnLoop
```

i.e., the existing Native/physical action path, not the reference
prefix-safe path.  `SupervisedVlnSession` is an offline protocol driver
whose fixtures use fake policy/observer/executor/verifier; it is not a
DimOS Skill/Blueprint and has no reference-socket or task30 HTTP adapter.

Consequently, using the existing code would either (a) run the physical
`active_vln` path (forbidden for Stage A), or (b) require a script to
simulate Agent decisions (forbidden by the task).  No live run was started.

### B3 — No explicit Agent LLM hard budget/cap

The independent Agent LLM provider endpoint is reachable via the local
gateway (`deepseek-V4.1-flash-1017`), but:
- no explicit Agent LLM request budget is configured;
- no counting/limit proxy or other hard cap is in place;
- tool-calling support has not been validated;
- the one provider preflight chat request (`max_tokens=1`, HTTP 200) is
  recorded and counted; it was **not** an Agent tool decision.

The task requires a reported budget and a hard cap before Live.  Neither
exists in the current entry, so Live was not started.

## 3. Required to unblock

1. **Authorize/implement the live reference Agent wiring** (a new opt-in
   live integration, in a separate code commit):
   - a real `Agent.blueprint()` in the live blueprint and a Chat/human-input
     path;
   - a reference ActiveVLN Skill that connects to the M3-04E Isaac reference
     service, uses the task30 prompt/history/model manifest and
     `PrefixSafeReferenceExecutor`, and returns structured
     `ExecutionFeedback`;
   - supervisor event/tool wiring so the Agent receives BLOCKED feedback,
     obtains a new observation, requests a VLN redecision and performs
     independent goal verification;
   - existing 8003/cockpit remain untouched; no Native physics in Stage A.
2. **Set and enforce an Agent LLM budget** (e.g. ≤24 Agent LLM requests) via
   a counting proxy or equivalent hard cap, and verify tool-calling with a
   preflight request that counts against the budget.
3. Re-run this precheck after the above; then the frozen episode/task30
   budgets can be applied: 1 episode, ≤12 task30 requests, ≤45 primitives,
   ≤2 recoveries, ≤15 minutes.

## 4. Proposed live budget (not yet authorized/active)

| Item | Proposed cap |
|---|---:|
| Episodes | 1 (`fine__kujiale_0047_6_1`) |
| Task30 model requests | 12 |
| Agent LLM requests | 24 (hard proxy cap) |
| Primitive actions | 45 |
| Recoveries | 2 |
| Wall clock | 15 min after services ready |
| Extra diagnostic task30 requests | 0 |

## 5. Final acceptance fields (no result claimed)

Because no live run occurred, all of these are **NOT_RUN / NOT_CLAIMED**:

- `agent_task_success`
- `vln_navigation_success`
- `reference_goal_reached`
- `reference_execution_success`
- `physical_motion_success` (Stage A would remain `false`; NOT_APPLICABLE)
- `collision_free`
- `recovery_success`

No model STOP, Agent report or policy string is being treated as success.

## 6. Tests (CPU baseline only)

| Suite | Result |
|---|---|
| M3-04E2 new suite | 18 passed |
| Existing ActiveVLN regression | 114 passed |
| Runtime / Isaac observation regression | 93 passed |

These tests validate the offline implementation, not a live Agent run.

## 7. Git / evidence

- Base: `100716a9782c2e63e5155c873831bfe8694ac563`
- Live branch: `task/m3-04e2-live-agent-vln`
- Evidence: `artifacts/vln_m3/m3_04e2_live/`
  - `LIVE_RUN_REPORT.md/json`
  - `AGENT_TRACE.json` — NOT_RUN
  - `MODEL_REQUEST_TRACE.json` — 0 task30; one provider preflight request
  - `EXECUTION_FEEDBACK_TRACE.json` — NOT_RUN
  - `RECOVERY_TRACE.json` — NOT_RUN
  - `run_record.json`
  - `RESOURCE_USAGE.json`
  - `observations/`, `actions/`, `trajectory/`, `logs/` — NOT_RUN markers
- The M3-04E2 worktree, M3-04E1 evidence, M3-04E original records, PR #33,
  PR #32 and main were not modified.
- No PR was created or merged.

## 8. Final declarations

| Declaration | Value |
|---|---|
| Real Robot Connection | **NOT_PERFORMED** |
| Real Robot Motion | **NOT_PERFORMED** |
| Model Training | **NOT_PERFORMED** |
| PPO Modification | **NOT_PERFORMED** |
| Existing 8003 Service | **UNCHANGED** |
| Default Policy Path | **UNCHANGED** |
| V2 | **OFF** |
| PR Merge | **NOT_AUTHORIZED** |