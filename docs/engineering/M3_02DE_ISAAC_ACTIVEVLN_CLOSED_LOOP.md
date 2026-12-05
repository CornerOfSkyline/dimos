# M3-02D/E — minimal Isaac Go2 + ActiveVLN closed loop

- **Task**: M3-02D/E minimal live VLN closed loop
- **Branch**: `task/m3-02de-isaac-activevln-closed-loop`
- **Stacked base**: PR #31 / `task/m3-02c-rework-02-c03-runner-gate` @ `cbb1394`
- **Status**: implementation + offline tests REVIEW_READY; actual Isaac model-driven
  motion is a separate authorization and was **NOT RUN**.
- **New module**: `dimos/dimos/navigation/experimental/active_vln/isaac_activevln_loop.py`

## Composition (no new runtime/framework)

```
IsaacGo2Connection.model_observation (accepted live ModelObservation)
    -> ObservationQueue (ObservationBinder gate; Capture ID queue)
    -> ActiveVlnPolicyAdapter.step_from_binder (strict decision)
    -> PolicyActionExecutor -> VlnExecutionAdapter -> _pd_drive
    -> existing tele_cmd_vel / cmd_vel surface (actual odometry feedback)
    -> REQUIRED new ModelObservation (new Capture ID) -> next inference
```

- `ObservationQueue` feeds only gate-passed live `ModelObservation`s into the
  existing `ObservationBinder`. The next turn waits for a different Capture ID;
  a repeated capture is never fed to the model again.
- `PolicyActionExecutor` maps the accepted frozen actions
  (forward 25/50/75 cm, left/right 15/30/45°, stop) to
  `VlnActionRequest` and reuses `VlnExecutionAdapter` / `_pd_drive`:
  actual pose/odometry determines completion, with the existing timeout,
  speed clamp, stuck detection, cancellation and zero-velocity stop behavior.
- `IsaacActiveVlnLoop` provides the turn loop, max-turn/task/observation
  timeouts, STOP, operator cancellation, policy/observation/execution error
  handling, and an optional `VlnTaskRuntime` handle (the existing state
  machine) for status/termination reporting.
- No new Agent, RPC protocol, motion channel, training/RLinf or V2 path was
  added. Existing accepted Adapter, Fixture Loader, Observation Contract and
  Runner Gate are unchanged.

## Wiring contract for a future Isaac blueprint

- Subscribe `IsaacGo2Connection.model_observation` to `ObservationQueue.submit`.
- Provide `CommandVelocitySurface(publish=tele_cmd_vel.publish,
  get_odom=lambda: latest_odom, config=<existing VLN config>)`; the existing
  `tele_cmd_vel`/MovementManager/connection path carries the velocity.
- Create `VlnExecutionAdapter(costmap_cache, config=...)` and
  `PolicyActionExecutor(adapter, surface)`.
- Run `IsaacActiveVlnLoop(policy, queue, executor, runtime=...)` from the
  existing `active_vln` skill lifecycle (CAP_MOVEMENT, cancel event and
  stop paths remain authoritative).
- The connection's existing arm/lease/authority gates stay in force; this
  module never arms or bypasses them.

## Offline tests

- action conversion to `VlnExecutionAdapter` cm/deg requests;
- two-turn loop requiring a new Capture ID;
- STOP without action execution;
- repeated capture rejected (no second inference);
- cancellation, policy failure and execution failure;
- blocked action -> wait for a fresh observation;
- motion surface interface;
- existing ActiveVLN/StreamVLN, Isaac, navigation/auth and Ruff regressions.

Actual model-driven Isaac motion is **NOT RUN** in this task: the plan is to
use a simple indoor scene, the existing Go2 asset/pretrained controller and
first-person camera, and require a separately authorized live run.
