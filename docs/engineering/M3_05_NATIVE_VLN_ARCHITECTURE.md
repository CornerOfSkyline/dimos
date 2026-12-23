# M3-05-NATIVE-VLN — native architecture inventory

Baseline: `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`.
This is a source-level inventory of the pre-existing main stack, not an
assumption based on blueprint names. The new integration is described at the
end.

## 1. Existing native compositions

| Blueprint / module | Role | Sensors / state | Motion |
|---|---|---|---|
| `go2_sim` (`SimGo2World`, `Go2Mid360StaticTf`, `MovementManager`) | MuJoCo legged Go2 + Mid-360 | LiDAR `lidar`, `odometry`, `tf`, `ground_truth`, contacts, scene | `cmd_vel` in; no RGB |
| `go2_sim_nav` | `go2_sim` + `_go2_nav` (raycast voxel map, MLS planner, local planner, trajectory follower, `MovementManager`) | LiDAR-derived map/path, odom/TF | `nav_cmd_vel` / `tele_cmd_vel` -> `MovementManager` -> `cmd_vel` |
| `unitree_go2` / `unitree_go2_spatial` | GO2Connection + `SpatialMemory` + `PerceiveLoopSkill` | connection-provided camera, odom, TF; spatial memory | connection / planner |
| `unitree_go2_agentic` | `unitree_go2_spatial` + `McpServer` + `Agent` + `_common_agentic` | as above | native skills |
| `_common_agentic` | `NavigationSkillContainer`, `ObserveSkill`, `PersonFollowSkillContainer`, `UnitreeSkillContainer`, `WebInput`, `SpeakSkill` | consumes `color_image`, `odom`, `goal_reached` | `navigate_with_text`, `move_to`, sport commands |
| `unitree_go2_agentic_vln` / `...activevln` | existing native `ActiveVlnSkill` added to the agentic stack | `color_image`, `odom`, optional `global_costmap` | `tele_cmd_vel` PD micro-motion; `active_vln` background |
| `unitree_go2_agentic_cockpit` | Cockpit `Video("color_image")`, `Map2D/3D`, `Teleop`, `Chat` | same streams | cockpit teleop panel |
| `active-vln-skill` | standalone `ActiveVlnSkill` module | `color_image`, `odom`, `global_costmap` | `tele_cmd_vel` |

## 2. Stream / RPC / skill facts

### Observation

- `ObserveSkill.color_image: In[Image]`, `observe() -> Image`; it waits for the
  next frame and raises `TimeoutError` after 5 s.
- `NavigationSkillContainer.color_image/odom/goal_reached` are `In` ports;
  `tag_location` and `navigate_with_text` are its skills.
- `ActiveVlnSkill.color_image/odom` are `In` ports; `global_costmap` is an
  optional `In` port (unbound stacks stay `NO_DATA`).
- `Cockpit` `Video("color_image")` advertises the same stream via the relay
  bridge; it does not own a producer.

### Odometry / TF

- `SimWorld` publishes `odometry: Out[Odometry]`, `tf: Out[TFMessage]`,
  `ground_truth: Out[PoseStamped]`.
- `GO2Connection` publishes the robot's `odom` `PoseStamped` and `tf`
  `TFMessage`; `Go2Mid360StaticTf` adds the static sensor tree.
- `ActiveVlnSkill` consumes `odom: In[PoseStamped]` (not `Odometry`).

### LiDAR / map

- `SimGo2World` publishes `lidar: Out[PointCloud2]`, `scene`, `contacts`.
- `_go2_nav` consumes those and publishes `global_map`, `planner_path`,
  `path`; `MovementManager` accepts `clicked_point`, `nav_cmd_vel`,
  `tele_cmd_vel`.
- `go2_sim`/`go2_sim_nav` have **no RGB producer**; no camera sensor is
  registered in `SimGo2World`.

### Motion authority

`MovementManager` is the only `cmd_vel` publisher in the native sim/nav
stacks. It muxes `nav_cmd_vel` and `tele_cmd_vel`; teleop has precedence for
`tele_cooldown_sec` and cancels a planner goal (`stop_movement` + NaN goal).
`ActiveVlnSkill` intentionally publishes micro-goals through `tele_cmd_vel`
so the planner's 0.2 m/15° arrival tolerance cannot swallow a 25 cm/15° VLN
step.

There is no second `cmd_vel` writer in these compositions. A VLN task and
`navigate_with_text` cannot both start: `VlnTaskRuntime.begin` refuses a
second live run, and the MCP capability registry refuses a second
`CAP_MOVEMENT` holder.

### Background skill lifecycle

`@skill(uses=[CAP_MOVEMENT], lifecycle="background")` uses
`Module.start_tool(name)` / `stop_tool(name)`. The tool stream carries
progress and the final `tool_stopped` frame that releases the capability.
`active_vln` already opens this stream before its loop and closes it in
`finally`; `VlnTaskRuntime` owns one handle per run, per-handle cancel events,
states and terminal reasons.

## 3. Gaps found

1. `go2_sim_nav` is LiDAR-only. Adding RGB would require a new MuJoCo camera
   path and is not justified by this task.
2. The M3-04E2 reference world publishes RGB only through the reference
   runtime's `capture()` call, i.e. after a task starts; it has no continuous
   observation stream.
3. The reference runtime has no native `odom`/`camera_info`/TF ports.
4. The M3-04E2 reference stack has its own Supervisor, task scheduler and
   budget proxy; those are experiment-runner concerns, not DimOS defaults.
5. Main's `ActiveVlnSkill` exposes `active_vln`/`get_vln_task_status`/
   `stop_active_vln`, not the requested `navigate_with_vln`/`get_vln_status`/
   `stop_vln`, and its loop assumes a planner-backed `_navigation` ref and
   `tele_cmd_vel` consumer.

## 4. New native integration

| New module | Streams / RPC | Purpose |
|---|---|---|
| `ReferenceWorld` (`native_vln/reference_world.py`) | `color_image`, `odom`, `camera_info`, `tf` outs; RPC `get_pose`, `capture_now`, `execute_action`, `stop_reference`, `get_world_status` | Normal composable sim module; continuous RGB before any task; map-swept FLASH_REFERENCE primitives; no episode/reset |
| `NativeVlnSkill` (`native_vln/skill.py`) | inherits `color_image`/`odom`; skills `navigate_with_vln`, `get_vln_status`, `stop_vln` (+ legacy aliases) | One background CAP_MOVEMENT task; complete multi-turn loop internally; reference or native PD backend |
| `native_vln_reference` blueprint | ReferenceWorld + ObserveSkill + NativeVlnSkill + McpServer + Agent | Native composition; no Supervisor/budget proxy |
| `native_vln_reference_cockpit` | + cockpit relay on 7782 | Video + Chat |

The reference backend is reference-only: no `cmd_vel`, no Native Backend, no
physical controller, `physical_success=false`. It reports `measured_rest`
as `NOT_APPLICABLE` and explicitly marks LiDAR/depth/contacts/costmap as
unsupported. The native `planner_pd` backend remains available and uses the
existing `tele_cmd_vel` path.

Experiment limits (single episode, fixed request budget, success threshold,
independent geometry verification) remain in the experiment runner/evidence
layer. The native task lifecycle has configurable `max_turns` and timeouts
and accepts another task after the previous one finishes.

## 5. M3-05.1 canonical fusion and recovery

The canonical `unitree_go2_agentic_vln` composition is unchanged: its
`--vln-policy` still selects `activevln` or `streamvln`. The native skill is
an **opt-in sibling composition**, `unitree_go2_agentic_native`, that reuses
the same `unitree_go2_spatial`, `McpServer`, `Agent` and `_common_agentic`
modules exactly once and selects `NativeVlnSkill(motion_backend="planner_pd")`.
No second Agent, MCP server, SpatialMemory or MovementManager is created.

The reference composition remains `native_vln_reference` (with
`ReferenceWorld`). `ReferenceWorld` is now an optional module ref of
`NativeVlnSkill`; the planner_pd path works without it.

### Recovery interface

`ReferenceWorld` exposes two RPCs:

- `get_recovery_options(run_id)` — requires a non-empty run identity and a
  current observation identity and returns one stable `plan_id` for that run.
  The plan records the map SHA256, exact `observation_id` and start pose, and
  contains body-frame options of at most two frozen primitives plus
  `REFERENCE_MAP_ASSISTED` sectors. It never sees the instruction, goal,
  expert path or prior actions. A revoked run (`revoke_recovery`) is rejected
  with `supported=false` and no plan is issued.
- `execute_recovery_option(plan_id, option_id, run_id)` — executes only the
  exact option stored in that plan. It rejects a mismatched run, changed map,
  expired/unknown plan, start-pose change greater than 5 mm / 0.5°, a missing
  or changed current observation (`OBSERVATION_UNAVAILABLE` /
  `STALE_OBSERVATION`), or a revoked run (`RECOVERY_REVOKED`). Every primitive
  is swept again immediately before application and revocation is rechecked
  non-blockingly between primitives. A valid plan is consumed atomically with
  a revocation recheck before motion begins and can be executed only once per
  run. The execution aggregate reports the actual capture and terminal status
  of the last executed primitive, never an older cached frame.
- `revoke_recovery(run_id=None)` — non-blocking revocation marker used by an
  explicit stop. It revokes a known run, or all known runs when `run_id` is
  `None`, and prevents plan issuance, plan reuse and consumption after a stop.
  `stop_reference(cleanup=False, run_id=None)` invokes this revocation for the
  exact targeted run when given (legacy calls without a run ID revoke all
  known runs); the normal background-loop cleanup path calls
  `stop_reference(cleanup=True)` and does not revoke recovery.

`NativeVlnSkill` exposes `get_vln_recovery_options` and
`execute_vln_recovery_option`. Recovery is authorized only when the exact
latest run has terminated as `FAILED` with `termination_reason=BLOCKED`,
the background worker and invocation teardown have fully exited, and
`CAP_MOVEMENT` release is proven for the run's exact capability token via
`McpServer.capability_held_by_token` (not merely because the local `_running`
event was cleared). Completed, cancelled, active and superseded runs are
rejected. A plan expires after 60 seconds; a stale pose or changed observation
invalidates it and requires a fresh plan for the same still-eligible run. A
successful or partial execution consumes the run's one recovery allowance.

`execute_vln_recovery_option` registers an explicit recovery invocation with
its exact acquire token before executing, and pairs the instant recovery
holder with `stop_vln` in MCP preemption. An explicit `stop_vln` targeting
that invocation (or the world's `stop_reference(cleanup=False)`) revokes the
recovery run at both skill and world layers immediately, before waiting for
an in-flight uninterruptible primitive to finish. The already-started
primitive is reported truthfully, no later primitive runs after revocation,
the recovery invocation eventually returns `RECOVERY_REVOKED`/partial
evidence, and its exact capability token is released only when the
invocation actually exits. Subsequent options are refused and previously
issued plans cannot be executed or reissued, even if the stopped run was
`BLOCKED`. An idle stop revokes only the latest run captured at stop entry
and does not block or revoke a later task's recovery. On planner_pd the
options report `recovery_requires_reference_collision_map`; no unverified
recovery motion is invented.

### Startup admission and capability ownership

Native background navigation uses an explicit capability commit boundary.
`navigate_with_vln` and the `active_vln` alias acquire their per-invocation
`CAP_MOVEMENT` token provisionally with same-tool takeover disabled; the
skill opens its tool stream and positively commits that exact token through
`McpServer.commit_background_capability` only after accepting the run.
Rejected duplicates, missing sensors, initialization errors and thread-start
failures either never replace the original holder or release only their own
provisional token; they leave no zombie hold and never create a fictional
active invocation.

Same-tool exclusivity is an independent skill property
(`allow_same_tool_takeover=False`) rather than a side effect of
`background_commit_required`. The instant `execute_vln_recovery_option`
skill also opts out: a duplicate recovery invocation is refused at the MCP
admission boundary without replacing the active recovery token, and any
other movement skill is refused while that token is held. Legacy skills
retain their existing legitimate same-tool takeover by default.

If a background RPC returns an error or times out after the worker has
positively committed its exact token, MCP does not release that live token
or claim the task did not execute. It preserves the committed hold until
explicit worker rollback or normal lifecycle teardown/stop; only a
provisional uncommitted token is released on a definitely failed admission.
The error reports that the invocation outcome is uncertain and may still be
running. Hostile/uncertain responses still use exact-token release paths, so
a stale old handler cannot clear a newer holder.

### Atomic authority finalization

Authority commit is an explicit protocol independent of admission lifecycle.
`@skill(authority_commit_required=True)` (and the legacy
`background_commit_required=True`, which implies it) makes MCP acquire the
`CAP_MOVEMENT` token in the provisional state. `navigate_with_vln` /
`active_vln` require the worker to positively commit the exact token before
starting background motion; the instant `execute_vln_recovery_option` (still
instant, not an async Agent-facing tool) likewise commits the exact token
before `world.execute_recovery_option` and releases only its own exact token
in its terminal `finally` after the actual recovery execution/validation ends.

`CapabilityRegistry.abort_if_uncommitted(capability, token)` is the single
atomic cleanup operation under the registry condition lock. If the exact
token has already committed, abort returns false and preserves it; if still
provisional, it removes all holds of that exact token in the same critical
section so a concurrent late `commit` observes no holder and fails. Both
operations are idempotent and token-exact, so a stale token can never remove
a newer holder.

Every MCP tool-call exit path—normal return, RPC `TimeoutError`, transport
exception, `asyncio.CancelledError`, and `finally` cleanup—uses this atomic
finalization instead of a split `is_committed -> release_by_token` check.
`CancelledError` is never swallowed. A committed token survives caller
timeout/cancellation/transport failure and is released only by the actual
worker/task terminal state, normal tool-stream closure, or explicit confirmed
stop reaching that terminal state. An uncommitted provisional token is
removed atomically. RPC failures return honest uncertainty text and never
claim motion stopped or retry/restart; legacy non-authority skills keep their
default capability and same-tool takeover behavior.

### Admission cancellation closure

Authority-required admission performs `CapabilityRegistry.acquire` in an
executor thread. Cancelling the awaiting MCP handler cannot stop that thread,
so an already-running or not-yet-started acquire could otherwise complete
after the handler exits and leave an orphan provisional token. Each admission
therefore has a thread-safe cancellation guard created before the executor
call. If the handler receives `asyncio.CancelledError` while awaiting
admission, it sets the guard's cancelled marker and atomically calls
`abort_if_uncommitted` for its exact provisional token, then re-raises
`CancelledError` without waiting for or joining the acquiring thread and
without dispatching the skill RPC. If the executor later successfully
acquires after cancellation, it observes the same marker and atomically
aborts its own late provisional exact token before returning. This covers
both orders (handler cleanup before executor return, and late acquire after
handler cancellation) as well as cancellation while waiting for another short
holder to release. The guard only aborts provisional state via the exact
token atomic operation: committed tokens are preserved, stale old-token
cleanup cannot affect a newer holder, normal acquisition/conflict/stop
behavior is unchanged, and legacy non-authority skills keep their default
takeover and lifecycle semantics. No force release, name-based release,
automatic retry or TTL cleanup is used.

### Observation safety

Observation-dependent decisions fail closed and are action-associated. A
capture is accepted only when it is a non-empty dictionary with a numeric,
non-boolean, finite `captured_at` timestamp; missing, malformed or
non-finite captures are rejected rather than treated as fresh. Action results
and their capture metadata must carry the exact `run_id`, `turn_id` and
`action_index`; the capture ID must be new (not previously accepted) and the
capture timestamp must be strictly newer than the pre-action image and at or
after the action-start lower bound. The skill snapshots the pre-action image,
its publish sequence and wall-clock start before dispatch, and waits for a
newly published frame (new publish sequence, not the same image object) whose
timestamp reaches the capture timestamp. This accepts either the exact
action capture or a strictly later verified post-action frame; it never
reuses a pre-action frame or a re-stamped existing image object. Recovery
execution additionally verifies that the aggregate capture/status equals the
last executed action's actual capture, preserving partial status, executed
action count, final pose, actual error and `SENSOR_UNAVAILABLE` termination
evidence.

### Stop lifecycle

`stop_vln` binds its target to the exact invocation record captured at stop
entry (active navigator or active recovery invocation), requests cancellation
of that exact handle, publishes zero velocity/stop immediately, and waits
(bounded by `stop_timeout_s`) for that invocation's teardown barrier, not a
mutable global `_running` flag. Its result reports independent dimensions:
`backend_stop_requested`, `backend_stop_handled`, `backend_stop_ack`,
`backend_stop_error`, `background_loop_exited`, `motion_authority_released`,
`motion_authority_release_status`, `physical_rest`, `target_kind` and
`run_id`. Reference stop acknowledgement requires `stop_requested is True`
and a well-formed `stop_ack` with status `reference_stop_recorded`; missing,
malformed or negative acknowledgements are not success. planner_pd treats
only a literal `True` from `cancel_goal()` as acknowledgement; `False` or a
malformed result is reported separately from request delivery. Release is
proven for the exact acquire token by polling
`McpServer.capability_held_by_token`; absence of a token, MCP server, query
error or timeout is reported as unknown/not released. It returns `STOPPED`
only when every required dimension is confirmed true; otherwise it returns
`STOP_REQUESTED_NOT_CONFIRMED` and never claims release. An idle stop returns
`NO_ACTIVE_TASK` with no capability or motion release claimed and revokes
only the exact run captured at entry. A mismatched `target_acquire_token`
returns `STOP_TARGET_MISMATCH` without stopping or revoking any newer task.

Invocation lifecycle is serialized: a runner's terminal state commit does
not make the skill admissible for a new task until backend cleanup and
tool-stream close complete; old teardown cannot clear or stop a newer
invocation. A stop targeting an active or recovery invocation registers a
pending-stop admission barrier before any potentially blocking revocation RPC
and holds it until the backend-stop decision completes. New native
navigation/recovery admission and recovery planning are refused while that
barrier is present. After revocation the backend stop side effect runs only
if the exact captured record is still active, and is serialized under a
short lifecycle boundary so worker teardown cannot release authority/new
admission during the side effect; the stop never waits for worker teardown
while holding that lock. If the old record retired during revocation, no
zero-velocity/cancel_goal/revoke side effect is issued against a newer task.
An exact-target explicit stop whose backend does not accept a `run_id` fails
closed instead of falling back to an unscoped `stop_reference` that could
revoke all recovery runs.

MCP stop preemption invokes the stop tool at most once, preserves the first
stop tool's structured RPC result, verifies the original holder token was
actually held before stopping (skipping a replaced holder), waits for that
exact token to be released, and never performs a second stop invocation on
the same-tool preemption path. Delayed or duplicate old `tool_stopped`
frames are token-scoped and cannot release a newer hold.

### Cockpit image

The browser path is
`ReferenceWorld.color_image -> RelayBridge -> WebTransport -> Video`. The
`color_image` built-in channel now sets `resend_on_subscribe=True`, so a
viewer attaching between two frames gets the cached last frame instead of an
empty panel until the next publish. The real-browser acceptance test
`dimos/e2e_tests/test_native_vln_cockpit_cdp.py` requires a decoded canvas
and an `fps` badge; an immediate headless screenshot is not evidence of a
broken stream.
