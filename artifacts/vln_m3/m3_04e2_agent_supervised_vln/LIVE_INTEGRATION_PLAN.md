# M3-04E2 — LIVE_INTEGRATION_PLAN

Status: **PLAN ONLY — NOT EXECUTED**
Current model requests: **0**; current Isaac GPU runs: **0**; current
real-robot operations: **0**.  This document is the gate for the later live
stage; it does not authorize itself.

## 1. Goal

Run one Agent-supervised, task30-step500, kujiale_0047 navigation episode in
which:

1. a natural-language instruction enters through the Agent;
2. the Agent calls the existing `active_vln` skill (not a CLI shortcut);
3. the opt-in prefix-safe executor is used for the action chunks;
4. when a primitive is blocked, the Agent receives structured feedback,
   obtains a new observation, and coordinates a VLN re-decision;
5. an independent goal verifier decides navigation success;
6. the Agent reports four separate outcomes and a safe-stop/rest status.

## 2. Entry point and tool surface

- Blueprint: `isaac_agent_supervised_vln` (composes the existing
  `isaac_activevln_cockpit` with `NavigationTaskSupervisorSkill`).
- Agent: the existing DimOS Agent/MCP entry; user input is natural language.
- Existing motion/status tools:
  - `active_vln(instruction)` — background, CAP_MOVEMENT, existing skill.
  - `stop_active_vln()` — stop request/ACK/measured-rest evidence.
  - `get_vln_task_status(run_id)` — existing runtime snapshot.
- New advice-only supervisor tools:
  - `start_navigation_task(instruction)`
  - `report_navigation_event(task_id, event_type, payload_json)`
  - `get_navigation_task_status(task_id)`
  - `stop_navigation_task(task_id)`
  - `record_navigation_goal_verification(task_id, verification_json)`

The supervisor never publishes `cmd_vel`, calls `set_pose`, or takes
CAP_MOVEMENT.  The existing `active_vln` skill/motion executor remains the
only motion authority.

## 3. Live executor wiring

Two sequential stages; do not combine them:

### Stage A — reference prefix-safe (recommended first)

- Use the existing M3-04E local Isaac reference service (256×256, HFOV 90,
  camera 1.25 m) and the real kujiale_0047 occupancy map.
- Replace only the reference action adapter with
  `PrefixSafeReferenceExecutor`; keep the real map, camera, scene and
  reference camera contract.
- `physical_success=false`; the Agent's motion-success flag must remain
  false even if the reference task succeeds.

### Stage B — Native Backend / physical prefix-safe (separate authorization)

- Only after Stage A validates the supervisor/recovery loop and a separate
  authorization covers physical motion.
- The prefix-safe adapter must call the existing Native Backend / motion
  executor for each complete primitive; it must not publish low-level
  commands from the Agent or supervisor.
- Measured rest must come from the existing backend telemetry, not from a
  stop request or an ACK.

## 4. Model / GPU resources

### Task30 policy service (Stage A)

- vLLM 0.33.0, GPU0, `127.0.0.1:8004`, model `task30_step500`, BF16.
- `--max-model-len 32768`, `--max_pixels 65536`, `--min_pixels 3136`,
  `--enforce-eager`, `VLLM_USE_FLASHINFER_SAMPLER=0`.
- `--limit-mm-per-prompt '{"image": 16, "video": 0}'`; full history; no
  history truncation.
- Model identity: converted SHA256
  `cf169fc081de97720151439fa375adfb66e7fe88930e6386cc8c3856585381f6`;
  source `bab2952c18765e2ebdd5514b2ea58dd416b825ae5a9c8273c1d91c65acf87d59`.
- Expected GPU0 allocation: ~17–23 GiB for vLLM; the existing cockpit and
  8003 service must remain untouched.

### Isaac

- GPU0 independent reference instance (Stage A), headless, 256×256 camera,
  HFOV 90°, local camera `(0,0,1.25)` and quat WXYZ
  `(0.5,0.5,-0.5,-0.5)`.
- Scene: `/home/zjf/models/task30/vlnverse_scenes/kujiale_0047/start_result_navigation.usd`.
- Episode: `fine__kujiale_0047_6_1`, start
  `(2.904351234436035, 2.0773706436157227, 0.0)`, WXYZ
  `(-0.09115181118249893,0,0,0.9958370327949524)`.
- No new GPU/motion trial is authorized by this document; the operator must
  approve the live window.

### Agent LLM

- The existing DimOS Agent model may be used for orchestration; its calls
  are separate from the task30 policy budget and must be logged.
- The task30 model must never receive the stored trajectory, reference
  path, goal coordinates or target truth.

## 5. Budget proposal

| Item | Budget |
|---|---:|
| Episodes | 1 (`fine__kujiale_0047_6_1`) |
| Task30 model requests | ≤12 |
| Primitive actions | ≤45 |
| Bounded recoveries | ≤2 |
| Agent LLM turns | ≤20 |
| Wall clock | ≤15 min after service ready |
| GPU wall time | ≤30 min (service + Isaac + run + teardown) |
| Extra diagnostic task30 requests | 0 |
| User STOP | unbounded, highest priority |

No retry of a blocked action without a new observation; no chunk splitting;
no action shortening; no threshold/footprint/margin changes.

## 6. Expected live sequence

1. Operator starts the 8004 task30 service and the independent Isaac
   reference instance; verifies model identity and 8003/cockpit unchanged.
2. User gives a natural-language instruction through the Agent.
3. Agent calls `start_navigation_task`; follows `START_ACTIVE_VLN` by
   calling existing `active_vln`.
4. Agent reports `VLN_STARTED` and `OBSERVATION_READY`; calls the VLN
   decision path; receives `EXECUTE_CHUNK`.
5. Agent sends the chunk to the opt-in prefix-safe adapter.
6. If a primitive blocks: adapter reports executed prefix + blocked +
   skipped; Agent reports `EXECUTION_FEEDBACK`; supervisor returns
   `WAIT_FOR_OBSERVATION`, then `CALL_ACTIVE_VLN` (replan) or
   `TASK_LEVEL_RECOVERY` for the same block.
7. On policy terminal/STOP, supervisor returns `VERIFY_GOAL`; the
   independent verifier (goal-distance/pose check or independent visual
   evidence) returns `verified`.
8. Agent requests the existing stop; reports stop_ack and measured_rest.
9. Supervisor returns `REPORT_SUCCESS`/`REPORT_FAILURE` with four separate
   flags.

## 7. Acceptance matrix (live)

| Flag | PASS condition |
|---|---|
| `agent_task_success` | supervisor `SUCCEEDED` with independent verifier and a recorded stop/rest outcome |
| `vln_navigation_success` | independent verifier confirms the goal (strict pose/region check; not the policy string) |
| `motion_execution_success` | every executed primitive completed; no blocked/skipped/failed primitive remains in the final successful path |
| `collision_free` | zero blocked/collision events in the episode |
| `settled` | stop ACK and measured rest (Stage A: measured_rest must remain false/honestly reported) |

Report `STRICT_PASS` only if all applicable flags are true.  A recovered
navigation can be `AGENT_TASK_SUCCESS` while `motion_execution_success` or
`collision_free` is false; do not collapse them.

## 8. Stop conditions and rollback

- User STOP: highest priority at every point; stop the existing motion
  skill, report stop_ack and measured_rest separately.
- Same-pose/obstacle repeated BLOCKED: task-level recovery; never blind
  retry.
- Recovery/timeout/stale budget exhausted: `FAILED` + safe-stop directive.
- Service/model identity failure, stale observation/map, or missing capture:
  fail closed; no motion.
- Rollback: stop the new 8004 service and the independent Isaac instance;
  leave 8003/cockpit running; preserve logs; default paths unchanged.

## 9. Required authorizations before live

1. Explicit live model budget for the task30 service (≤12 requests).
2. Explicit GPU/Isaac live window on GPU0 (independent instance).
3. If Stage B: separate Native Backend/physical motion authorization and
   operator presence; current task does **not** authorize it.
4. No merge authorization; no PR merge; no default-path change.

## 10. Current status

- Code and CPU-only tests complete.
- No live integration run has been performed.
- No model request, vLLM launch, Isaac GPU run, real-robot operation,
  threshold change or merge was performed in M3-04E2.