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
  `stop_reference(cleanup=False)` invokes this revocation; the normal
  background-loop cleanup path calls `stop_reference(cleanup=True)` and does
  not revoke recovery.

`NativeVlnSkill` exposes `get_vln_recovery_options` and
`execute_vln_recovery_option`. Recovery is authorized only when the exact
latest run has terminated as `FAILED` with `termination_reason=BLOCKED`,
the background worker has exited, and `CAP_MOVEMENT` has been released.
Completed, cancelled, active and superseded runs are rejected. A plan expires
after 60 seconds; a stale pose or changed observation invalidates it and
requires a fresh plan for the same still-eligible run. A successful or partial
execution consumes the run's one recovery allowance. An explicit `stop_vln`
(or `stop_reference(cleanup=False)`) revokes recovery for the current/latest
run: subsequent options are refused and previously issued plans cannot be
executed or reissued, even if the stopped run was `BLOCKED`. Idle stop does
not block a future task's recovery. On planner_pd the options report
`recovery_requires_reference_collision_map`; no unverified recovery motion is
invented.

### Observation safety

Observation-dependent decisions fail closed. A capture is accepted only when
it is a non-empty dictionary with a numeric, non-boolean, finite `captured_at`
timestamp; missing, malformed or non-finite captures are rejected rather than
treated as fresh. Pre-action freshness waits for an image frame at or after
the action start and raises `ReferenceObservationUnavailable` on timeout;
post-action checks reject a capture older than the action's start. A partial
recovery run reports the actual capture of the last executed primitive, so a
failed final capture is surfaced as stale instead of silently falling back to
an older capture.

### Stop lifecycle

`stop_vln` requests cancellation, publishes zero velocity/stop to the backend
immediately, then waits (bounded by `stop_timeout_s`) for the background loop
to exit. Its result reports six independent dimensions:
`backend_stop_requested`, `backend_stop_acknowledged`,
`background_loop_exited`, `capability_released`,
`motion_authority_released`, and `physical_rest` (explicitly unverified for
the reference world). Release is proven for the exact acquire token:
`NativeVlnSkill` obtains the acquire token from the skill context and queries
`McpServer.capability_held_by_token(capability, token)` while waiting for the
token-scoped MCP release; absence of a token, MCP server or query error is
reported as unknown/unconfirmed. It returns `STOPPED` only when every
required dimension is confirmed true; otherwise it returns
`STOP_REQUESTED_NOT_CONFIRMED` and never claims release. An idle stop returns
`NO_ACTIVE_TASK` with no capability or motion release claimed. An explicit
stop applies only to the invocation matching its context's
`target_acquire_token`; a mismatched target returns `STOP_TARGET_MISMATCH`
without stopping a newer same-tool invocation.

MCP stop preemption invokes the stop tool at most once, preserves the first
stop tool's structured RPC result, verifies the original holder token was
actually held before stopping (skipping a replaced holder), waits for that
exact token to be released, and never performs a second stop invocation on
the same-tool preemption path.

### Cockpit image

The browser path is
`ReferenceWorld.color_image -> RelayBridge -> WebTransport -> Video`. The
`color_image` built-in channel now sets `resend_on_subscribe=True`, so a
viewer attaching between two frames gets the cached last frame instead of an
empty panel until the next publish. The real-browser acceptance test
`dimos/e2e_tests/test_native_vln_cockpit_cdp.py` requires a decoded canvas
and an `fps` badge; an immediate headless screenshot is not evidence of a
broken stream.
