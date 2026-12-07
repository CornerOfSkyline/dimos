# M3-04E2 — Agent-Supervised VLN Integration

- Task: `M3-04E2-AGENT-SUPERVISED-VLN`
- Base: `c132171bfea387775caea484eee21ed0e7f5b85f` (M3-04E1)
- Branch: `task/m3-04e2-agent-supervised-vln`
- Status: **OFFLINE_IMPLEMENTATION_COMPLETE**
- Live integration: **NOT RUN** (requires a new explicit live window)
- Model requests: **0**; vLLM launches: **0**; Isaac GPU runs: **0**
- Default executor / default real-robot path / safety gates: **unchanged**

## 1. Delivered

| Area | Delivery |
|---|---|
| Prefix-safe executor | `prefix_safe_execution.py`: explicit opt-in `PrefixSafeReferenceExecutor`; complete primitives only; per-primitive pose/map/footprint check; executed prefix + blocked action + skipped suffix; new capture; `physical_success=false` |
| Execution feedback | `execution_feedback.py` + `EXECUTION_FEEDBACK_SCHEMA.json`: requested/executed/blocked/skipped; stop request vs stop ACK vs measured rest; partial vs chunk completion; ACK vs completion |
| Agent supervisor | `navigation_task_supervisor.py`: 15-state task machine, bounded recovery, same-block escalation, STOP priority, timeout/stale handling, independent goal verification, four separate success flags |
| Agent skill/MCP surface | `navigation_task_supervisor_skill.py`: instant advice-only Module with five `@skill` tools; no CAP_MOVEMENT, no motion |
| Opt-in blueprint | `isaac_agent_supervised_vln.py`: existing `isaac_activevln_cockpit` + supervisor skill; default blueprints unchanged |
| Offline closed loop | `supervised_vln_session.py`: policy/observer/executor/verifier protocols; BLOCKED -> new observation -> VLN replan -> independent verification |
| Live prep | `LIVE_INTEGRATION_PLAN.md`: Stage A reference prefix-safe, Stage B Native Backend (separate authorization), resources/budgets/acceptance/stop conditions |

## 2. Prefix-safe regression fixture

The real M3-04E `chunk_02` was executed through the new opt-in executor with
the real kujiale_0047 0.02 m occupancy map, CPU-only and with an in-memory
reference surface:

| Primitive | Result |
|---|---|
| forward 25 cm | **COMPLETED** |
| turn left 15° | **BLOCKED** (`occupied_footprint`, real bedding mesh) |
| forward 25 cm | **NOT_EXECUTED / skipped** |

- Executed 1/3; no partial turn (final yaw unchanged from the pre-turn
  pose); `stop_request=true`, `stop_ack=null`, `measured_rest=false`.
- `physical_success=false`; reference execution is not a physical Go2 claim.
- Evidence: `evidence/prefix_safe_fixture_result.json`.

## 3. Supervisor behavior

### State machine

`CREATED -> ADMITTED -> RUNNING -> WAITING_FOR_OBSERVATION ->
WAITING_FOR_POLICY -> EXECUTING -> {WAITING_FOR_OBSERVATION,
GOAL_VERIFYING, PARTIAL_COMPLETED, BLOCKED, FAILED, STOPPING}` with
`RECOVERING`, `REPLANNING`, `STOPPING`, `STOPPED`, `SUCCEEDED`, `FAILED`
as implemented in the transition table.  Illegal events are rejected.

### Recovery

- First `BLOCKED`: re-observe, then VLN re-decision with the executed
  prefix/blocked/skipped feedback; no blind retry.
- Same pose + obstacle + action consecutive: `TASK_LEVEL_RECOVERY`;
  no blind retry; only authorized map/task-state/feedback information.
- Repeated block/timeout/stale or recovery budget: `FAILED` +
  `STOP_ACTIVE_VLN` directive; the Agent must execute the existing stop and
  report stop ACK/measured rest separately.
- User STOP: highest priority; late events ignored; `STOPPED` only after a
  stop ACK; measured rest remains separate.

### Independent success verification

A policy STOP or `active_vln completed` is **not** success.  The supervisor
enters `GOAL_VERIFYING` and requires a `verifier_id` + explicit evidence.
The success report keeps these separate:

- `agent_task_success`
- `vln_navigation_success`
- `motion_execution_success`
- `collision_free`
- `settled` (stop ACK + measured rest)

The offline fixture shows the intended non-conflation: after a blocked
prefix and successful recovery, `agent_task_success=true` and
`vln_navigation_success=true`, while `motion_execution_success=false` and
`collision_free=false`.

Evidence: `evidence/supervised_session_fixture.json`.

## 4. Reuse and boundaries

Reused:

- existing `active_vln`, `stop_active_vln`, `get_vln_task_status` skills;
- existing `VlnTaskRuntime` (the supervisor's runtime snapshot);
- existing `ObservationBinder`/`ActiveVlnPolicyAdapter` contracts for the
  live observer/policy adapters (planned);
- existing `@skill`, `McpServer`, `Module.get_skills`, and the
  `isaac_activevln_cockpit` blueprint;
- the existing motion authority; the supervisor never publishes motion.

Not done / not claimed:

- no live Agent/VLN/Isaac run;
- no prefix-safe Native Backend adapter implementation (Stage B is a plan;
  reference Stage A is the proposed first live step);
- no change to the default executor, default skill, real-robot blueprint,
  collision margin/footprint, model, prompt, PPO, V2/RLinf or merged code.

## 5. Tests

| Suite | Result |
|---|---|
| New M3-04E2 CPU-only suite | **18 passed** (`tests/pytest_m3_04e2.log`) |
| Existing ActiveVLN regression (flash, policy, loop, skill, task30) | **114 passed** (`tests/pytest_regression_activevln.log`) |
| Runtime / Isaac observation regression | **93 passed** (`tests/pytest_regression_runtime_isaac.log`) |

New coverage includes: real M3-04E chunk fixture; forward completed/turn
blocked/rest skipped; no partial turn; stale map; stale capture; feedback
partition; ACK vs completion; stop request vs measured rest; partial vs
chunk completion; first-block re-observation; same-block escalation;
repeated-failure stop; user STOP priority; timeout budget; prefix-safe cancel/deadline before motion; independent
goal verification; four separate success flags; duplicate start; runtime
snapshot; skill/MCP schema; opt-in blueprint; offline blocked-then-replan
session.

Commands are in `tests/README.md`.

## 6. Live next step

`LIVE_INTEGRATION_PLAN.md` defines the live gate:

- Stage A: one kujiale_0047 reference episode, task30 step500 on GPU0:8004,
  ≤12 model requests / ≤45 primitives / ≤2 recoveries / ≤15 min, with the
  existing 8003/cockpit untouched.
- Stage B: Native Backend/physical prefix-safe only under a separate
  authorization; measured rest from telemetry, not a stop ACK.
- Live acceptance reports Agent task, VLN navigation, motion execution and
  collision-free separately; `STRICT_PASS` only when all applicable flags
  are true.

No live window is authorized by this report.

## 7. Final declarations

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

No model request, vLLM launch, Isaac GPU render, motion trial, real-robot
operation, default-path change, V2/RLinf enablement or merge was performed
in M3-04E2.