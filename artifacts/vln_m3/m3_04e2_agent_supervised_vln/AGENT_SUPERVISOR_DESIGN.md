# M3-04E2 — Agent Supervisor Design

- Task: `M3-04E2-AGENT-SUPERVISED-VLN`
- Baseline: `c132171bfea387775caea484eee21ed0e7f5b85f`
- Branch: `task/m3-04e2-agent-supervised-vln`
- Status: **offline implementation complete; live integration NOT RUN**
- Motion authority: the existing ActiveVLN `/ Motion Executor / Native
  Backend path only; the supervisor never publishes motion.

## 1. Purpose and boundary

The supervisor owns **task state, recovery policy, and success
adjudication** for one natural-language navigation task.  It does not own
the camera, the policy endpoint, the motion surface, or the stop authority.
It emits explicit directives; the Agent follows them by calling the existing
DimOS tools.

```
User instruction
  -> Agent
  -> NavigationTaskSupervisor (this design; advice/state only)
       -> existing active_vln skill (ActiveVLN policy + observation loop)
       -> prefix-safe motion adapter (opt-in)
       -> existing stop_active_vln / get_vln_task_status
  -> structured ExecutionFeedback
  -> supervisor recovery / independent goal verification
  -> separate success flags + final stop/rest evidence
```

The supervisor has no `cmd_vel`, no `set_pose`, no Native Backend call and
no CAP_MOVEMENT.  It is an **instant, advice-only skill** so it cannot
compete with the existing `active_vln` background motion skill for the
movement capability.

## 2. Reuse map

| Existing component | Reuse |
|---|---|
| `IsaacActiveVlnSkill` (`active_vln`, `stop_active_vln`, `get_vln_task_status`) | Agent calls these existing tools; no rewrite of the default skill |
| `VlnTaskRuntime` / `VlnRunHandle` | Supervised VLN sub-run lifecycle and snapshot (`runtime` in the supervisor snapshot) |
| `ObservationBinder` / `ObservationQueue` | Live observer adapter; exactly the accepted live capture, no latest-image fallback |
| `ActiveVlnPolicyAdapter` | Live policy adapter; unchanged task30 prompt/history/model identity |
| `IsaacActiveVlnLoop` / `IsaacSingleAxisExecutor` / Native Backend | Existing motion/skill path; not replaced by the supervisor |
| `@skill`, `McpServer`, `Module.get_skills` | New supervisor skill is discovered the same way as existing skills |
| `isaac_activevln_cockpit` blueprint | New opt-in `isaac_agent_supervised_vln` composes it with the supervisor skill |
| `VlnExecutionFeedback` / `RecoverySupervisor` (M2-02) | Prior action-level feedback/recovery remains available; the new supervisor is the Agent-facing chunk/task layer |

The default executor, default skill behavior, real-robot blueprint and
safety gates are unchanged.

## 3. State machine

`NavigationTaskSupervisor` implements these states:

| State | Meaning |
|---|---|
| `CREATED` | supervisor instantiated; no task admitted |
| `ADMITTED` | task accepted; directive `START_ACTIVE_VLN` issued |
| `RUNNING` | existing ActiveVLN run has started |
| `WAITING_FOR_OBSERVATION` | waiting for a new accepted capture |
| `WAITING_FOR_POLICY` | observation available; waiting for the VLN decision |
| `EXECUTING` | one action chunk is being executed by the opt-in prefix-safe adapter |
| `PARTIAL_COMPLETED` | a prefix completed but the chunk was blocked/truncated |
| `BLOCKED` | the current primitive was blocked |
| `RECOVERING` | first bounded recovery: re-observe + VLN re-decision |
| `REPLANNING` | task-level recovery: same pose/obstacle/action or verification failure |
| `GOAL_VERIFYING` | policy terminal/STOP; independent verifier required |
| `SUCCEEDED` | independent goal verification passed |
| `FAILED` | recovery/verification/execution budget exhausted |
| `STOPPING` | user STOP or safe-stop directive in flight |
| `STOPPED` | stop acknowledged; measured rest is a separate field |

The transition table is implemented in `navigation_task_supervisor.py` and
every event is rejected if it is not legal for the current state.  The
state history is recorded in the snapshot.

## 4. Events and directives

The Agent reports structured events; the supervisor returns one directive.

Events:

- `VLN_STARTED` — existing ActiveVLN run/run_id started.
- `OBSERVATION_READY` — accepted observation_id + map_revision.
- `POLICY_DECISION` — actions, terminal flag, action_chunk_id, observation_id, map_revision.
- `EXECUTION_FEEDBACK` — the full ExecutionFeedback object.
- `GOAL_VERIFICATION` — independent verifier result (`verifier_id`,
  `verified`, evidence, pose, timestamp).
- `TIMEOUT`, `ERROR`, `VLN_ENDED`.
- `USER_STOP` / `STOP_ACK`.

Directives:

| Directive | Agent action |
|---|---|
| `START_ACTIVE_VLN` | call existing `active_vln` with the instruction |
| `WAIT_FOR_OBSERVATION` | obtain a new accepted capture; report it |
| `CALL_ACTIVE_VLN` | call the existing ActiveVLN decision path with the current observation; if `replan=true`, include the supervisor feedback context |
| `EXECUTE_CHUNK` | call the opt-in prefix-safe chunk adapter with the returned actions |
| `TASK_LEVEL_RECOVERY` | re-observe and revise the high-level subgoal; do not blind-retry the same blocked action |
| `VERIFY_GOAL` | call the independent goal verifier; report its evidence |
| `STOP_ACTIVE_VLN` | call existing `stop_active_vln`; then report STOP_ACK/measured rest separately |
| `REPORT_SUCCESS` / `REPORT_FAILURE` / `STOPPED` | report to the user with the separate success flags |

The supervisor's `snapshot()` includes state, run_id, turn, recovery
counters, last feedback, stop evidence, independent verification, runtime
snapshot, and the success report.

## 5. Recovery policy

Defaults are config (`SupervisorConfig`):

| Budget | Default | Action |
|---|---:|---|
| `blocked_budget` | 3 consecutive blocked/timed-out chunks | FAILED + `STOP_ACTIVE_VLN` directive |
| `same_block_budget` | 2 identical pose/obstacle/action blocks | task-level `TASK_LEVEL_RECOVERY` (no blind retry) |
| `timeout_budget` | 2 | FAILED + stop |
| `stale_budget` | 2 stale map/observation/capture | FAILED + stop |
| `recovery_budget` | 2 bounded recoveries | FAILED + stop |
| `verification_fail_budget` | 1 | revision/replan; next failure -> FAILED |
| `task_timeout_s` | 180 s | timed recovery; repeated -> FAILED |

Rules:

1. **First BLOCKED**: `RECOVERING`, directive `WAIT_FOR_OBSERVATION`; after
   the new capture, `CALL_ACTIVE_VLN` with the blocked feedback. The blocked
   action is never retried blindly; the next decision is made from the new
   image and the actual executed prefix/blocked/skipped partition.
2. **Same position + same obstacle + same action consecutive BLOCKED**:
   `REPLANNING`, directive `TASK_LEVEL_RECOVERY`. The recovery context may
   use only authorized map/task-state/feedback information. It must not
   present unobserved environment data as a real observation and must not
   feed the stored trajectory or target truth to the VLN model.
3. **Repeated recovery failure**: `FAILED` and a `STOP_ACTIVE_VLN`
   directive. The Agent must execute the existing stop and report
   stop_ack/measured_rest separately. The supervisor does not claim a
   physical stop from the directive alone.
4. **User STOP**: highest priority in every non-terminal state; state
   `STOPPING`, directive `STOP_ACTIVE_VLN`; late observations/policy
   decisions are ignored. Only `STOP_ACK` (and the separate measured-rest
   observation) can move to `STOPPED`.
5. **Timeout/stale**: a new observation/map is required; repeated stale or
   timeout events terminate with a safe-stop directive.

## 6. Independent goal verification and success flags

A policy `STOP`/`terminal` or the string `active_vln completed` is **not**
navigation success.  The supervisor enters `GOAL_VERIFYING` and requires a
`GOAL_VERIFICATION` event with a non-empty `verifier_id` and explicit
evidence.  The live verifier is external to the VLN policy (geometric goal
check / independent visual check); it does not modify the model input.

The success report keeps four notions separate:

| Flag | Meaning |
|---|---|
| `agent_task_success` | supervisor reached `SUCCEEDED` with independent verification |
| `vln_navigation_success` | independent verifier says the navigation goal was met |
| `motion_execution_success` | all executed chunks completed without blocked/skipped/failed primitives |
| `collision_free` | no blocked/collision event occurred |
| `settled` | stop_ack present and measured_rest true (reference mode: measured_rest false) |

An Agent task can be reported as successful after a recovered block while
`motion_execution_success` or `collision_free` remains false; the four
values must be reported separately, never collapsed into one "success".

## 7. ExecutionFeedback contract

`ExecutionFeedback` is the only execution input to the supervisor, produced
by the opt-in prefix-safe executor (or a live adapter that satisfies the
same schema):

- identity: `task_id`, `run_id`, `action_chunk_id`, `observation_id`,
  `map_revision`;
- poses: `initial_pose`, `final_pose`;
- actions: `requested_actions`, `executed_actions`, `blocked_action`,
  `skipped_actions`;
- result: `execution_status`, `collision_reason`, `action_results`;
- stop: `stop_request`, `stop_ack`, `measured_rest`;
- observation continuity: `next_capture_id`;
- honesty: `physical_success=false` for FLASH_REFERENCE;
- derived: `partial_completion`, `chunk_completed`, `action_completed`.

Non-equivalences enforced by the contract:

- a command ACK is not action completion;
- a stop request is not measured rest;
- a partially executed prefix is not a completed chunk;
- a policy stop is not goal success.

Schema: `EXECUTION_FEEDBACK_SCHEMA.json`.

## 8. Skill/MCP/Blueprint surface

`NavigationTaskSupervisorSkill` is an instant `Module` with:

- `start_navigation_task(instruction)`;
- `report_navigation_event(task_id, event_type, payload_json)`;
- `get_navigation_task_status(task_id=None)`;
- `stop_navigation_task(task_id=None)`;
- `record_navigation_goal_verification(task_id, verification_json)`.

It has no streams and no CAP_MOVEMENT.  The existing `active_vln`,
`stop_active_vln`, and `get_vln_task_status` tools remain the motion/status
authority.  The new opt-in blueprint `isaac_agent_supervised_vln` composes
the existing `isaac_activevln_cockpit` with this skill; the default
blueprints are unchanged.

## 9. Offline closed-loop evidence

`SupervisedVlnSession` drives the supervisor with injected
policy/observer/executor/verifier protocols.  The CPU-only fixture
(`evidence/supervised_session_fixture.json`) shows:

- chunk 1: forward 25 completed, turn left blocked, following forward
  not executed;
- new observation and VLN replan;
- chunk 2 completed with stop ack/measured rest;
- independent verifier true;
- `agent_task_success=true`, `vln_navigation_success=true`,
  `motion_execution_success=false`, `collision_free=false`, `settled=true`.

This is a fixture, not a live navigation claim.

## 10. Limits and next step

- The live wiring of the prefix-safe adapter to the existing Isaac/Native
  Backend path is specified in `LIVE_INTEGRATION_PLAN.md`; it is not run in
  this task.
- No model request, vLLM launch, Isaac GPU run, real-robot operation,
  default-path change, V2/RLinf enablement or merge was performed.
- The Agent's LLM prompt/tool-use policy must be evaluated live; the
  supervisor itself is deterministic and testable offline.