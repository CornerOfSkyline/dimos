# M3-02A — Existing Dimos-VLN capability inventory

- **Task**: M3-02A (Issue #25, work package "checkpoint and inference preflight")
- **Baseline**: `main` @ `461540377dbf28d8351a91a35f5b9413c49cb3ea` (PR #24 merge commit)
- **Branch**: `task/m3-02a-vln-capability-inventory`
- **Date**: 2026-12-03
- **Method**: source and resource inspection only. No model inference, no
  Isaac Sim start, no MuJoCo start, no service restart. Every fact below is
  from the checked-out tree at the baseline, the local model snapshots, or
  read-only service/metadata queries (logs in `logs/`).

This inventory answers: what Dimos-VLN assets already exist, which of them can
be reused for the Isaac closed loop without re-development, and where the
actual interface seams are.

## 1. Verified assets in the repository (main)

| # | Asset | Path | Role | Status |
|---|---|---|---|---|
| 1 | ActiveVLN skill | `dimos/dimos/navigation/experimental/active_vln/skill.py` | multi-turn policy client + VLN-CE action execution | MERGED (M0/M1/M2) |
| 2 | StreamVLN skill | `dimos/dimos/navigation/experimental/stream_vln/skill.py` | HTTP policy client + shared action execution | MERGED (M0/M1/M2) |
| 3 | Task runtime | `dimos/dimos/navigation/experimental/vln_task.py` | run lifecycle, states, reasons, snapshots | MERGED (M1-01) |
| 4 | Execution adapter | `dimos/dimos/navigation/experimental/vln_execution_adapter.py` | supervised per-action execution, costmap pre-check, structured result | MERGED (M2-01) |
| 5 | Recovery supervisor | same file (`RecoverySupervisor`) | budgets → REOBSERVE / HALT_AND_REPORT (advice only) | MERGED (M2-02) |
| 6 | Movement manager | `dimos/dimos/navigation/movement_manager/movement_manager.py` | teleop/nav mux → `cmd_vel`, `stop_movement` | MERGED |
| 7 | Navigation spec | `dimos/dimos/navigation/go2/replanning_a_star/spec.py` | `NavigationInterfaceSpec` (set_goal/get_state/is_goal_reached/cancel_goal) | MERGED |
| 8 | Agentic VLN blueprint | `dimos/dimos/robot/unitree/go2/blueprints/agentic/unitree_go2_agentic_activevln.py` | `unitree-go2-agentic-vln` (policy selected by `--vln-policy`) | MERGED |
| 9 | Cockpit VLN blueprint | `.../agentic/unitree_go2_agentic_activevln_cockpit.py` | `unitree-go2-agentic-activevln-cockpit` | MERGED |
| 10 | Real-Go2 spatial stack | `.../smart/unitree_go2.py`, `.../smart/unitree_go2_spatial.py` | GO2Connection, PGOVoxelMapper, CostMapper, ReplanningAStarPlanner, MovementManager, SpatialMemory | MERGED |
| 11 | Isaac Go2 connection | `dimos/dimos/simulation/isaac_go2/connection.py` | sim-only client: color_image/odom/tf/camera_info out, cmd_vel in, arm/renew/cancel RPC | MERGED (M3-01B) |
| 12 | Isaac native runtime | `dimos/dimos/simulation/isaac_go2/{server,native_backend,protocol,transport}.py` | `dimos.isaac_go2/0.3.1` server, deferred commit, sole physics owner | MERGED (M3-01C-02) |
| 13 | C02 integration tooling | `artifacts/vln_m3/m3_01c_02_dimos_isaac/tools/` | Isaac scene, client, campaign, summarizer | MERGED (M3-01C-02) |
| 14 | StreamVLN deployment copy | `streamvln-deploy/` | patched official server + exact patch + reproduction README | MERGED (M0) |
| 15 | Launchers | `run_go2_activevln.sh`, `run_go2_streamvln.sh` | MuJoCo-based cockpit demo launchers with serving setup | MERGED |

Historical branches: 30 local task branches; all merged into main except five
(see `branch_inventory.txt`): `evidence/vln-m2-02-gateb-3a384bd` (evidence
only), `task/m3-01a-s1-artifact-recovery` (superseded, BLOCKED history),
`task/vln-live-demo-20261201-record` (evidence), `task/vln-m1-02a-episode-recording`
(verified unmerged, needs separate review), `task/vln-m2-02-gatec-plan-01`.
None is required as a prerequisite for M3-02; none was modified.

## 2. ActiveVLN skill — existing capability

`dimos/dimos/navigation/experimental/active_vln/skill.py`

- **Streams**: `color_image: In[Image]`, `odom: In[PoseStamped]`,
  `global_costmap: In[OccupancyGrid]`, `tele_cmd_vel: Out[Twist]` (lines
  346–352).
- **Lifecycle**: `@skill(uses=[CAP_MOVEMENT], lifecycle="background")`
  (line 474). The run opens the MCP tool-stream with `start_tool("active_vln")`
  and closes it in `finally` with `stop_tool(...)`; the stream close is what
  releases the movement capability. `stop_active_vln` (line 406) publishes
  zero, clears the run event, and calls `self._navigation.cancel_goal()`.
- **Model contract**: OpenAI Chat Completions via the `openai` client;
  config defaults `base_url=http://localhost:8003/v1`, `model=None` (first
  model listed), `max_turns=50`, `max_pixels=80000`, `temperature=0.2`,
  `top_p=0.8`, `max_tokens=512`, `step_timeout=30 s` (lines 112–163).
  - System prompt is the ActiveVLN action grammar (25/50/75 cm forward,
    15/30/45° turns, stop; up to 3 actions per answer).
  - Each turn appends a user message carrying the latest camera frame as an
    RGB JPEG data URL (`_image_to_data_url`, lines 193–211) and the
    instruction; assistant answers are appended as text. Conversation
    history is client-side and grows per turn.
  - `_parse_actions` (line 234) parses comma-separated actions, clamps each
    sub-action to 75 cm / 45°, and `_coalesce` merges adjacent same-direction
    actions without dropping magnitude.
- **Execution**: each action becomes a world-frame micro-goal 25 cm / 15°
  ahead, driven by `_pd_drive` at `drive_hz` (default 10 Hz; MuJoCo launch
  scripts set 50 Hz) publishing **combined** `Twist(linear.x=v, angular.z=w)`
  on `tele_cmd_vel` (line 1181). `drive_hz` and PD gains are config
  (`kp_trans=3.0, kd_trans=0.5, kp_yaw=3.0, kd_yaw=0.5`).
- **Execution modes**: `execution_mode="legacy"` (default, direct PD path) or
  `"supervised"` (adapter pre-check; default `stale_policy=proceed_unverified`,
  so it never silently claims avoidance). Recovery budgets are opt-in
  (`recovery_enabled=false`).
- **Stop semantics**: cancel event checked before each action and inside
  every PD cycle; every exit path publishes `Twist.zero()`, calls
  `_navigation.cancel_goal()`, releases `CAP_MOVEMENT`, and settles the run
  state (`COMPLETED` = run loop ended, not goal reached).

## 3. StreamVLN skill — existing capability

`dimos/dimos/navigation/experimental/stream_vln/skill.py`

- Same streams and lifecycle as ActiveVLN (lines 191–206, 286); same
  `tele_cmd_vel` PD execution, shared `_execute_via_adapter`, shared
  outcome consumer (bound at import time).
- **Wire contract**: `POST <server_url>` (default
  `http://localhost:5801/eval_vln`) multipart with `image` = BGR JPEG and
  `json={"reset": bool, "instruction": str}`; response
  `{"action": [ids]}` with 0 stop / 1 forward 25 cm / 2 left 15° / 3 right
  15°, up to 4 actions per answer (lines 454–484). `request_timeout=150 s`,
  `max_turns=60`, `step_timeout=30 s` (lines 94–139).
- Server-side SlowFast memory is reset per task by `reset=true`; the
  instruction is injected on the first inference after reset (patched
  deployment copy).
- Image helper `_image_to_bgr_jpeg` (line 214) sends BGR-ordered JPEG
  because the upstream server flips channels back to RGB; dimos `Image`
  carries its format and the helper converts correctly from either RGB or
  BGR.

## 4. Run lifecycle and safety layers (reusable as-is)

- `VlnTaskRuntime` (`vln_task.py`): one run per skill instance; states
  `CREATED → RUNNING → {STOPPING} → COMPLETED|FAILED|CANCELLED`; reasons
  `POLICY_STOP`, `TURN_BUDGET_EXHAUSTED`, `USER_CANCELLED`, `POLICY_ERROR`,
  `SENSOR_UNAVAILABLE`, `EXECUTION_ERROR`; stages `INFERENCE`,
  `ACTION_EXECUTION`, `WAITING_OBSERVATION`, `STOPPING`; JSON snapshot with
  stale detection. This API is model-agnostic and should be reused unchanged.
- `VlnExecutionAdapter`: per-action `ExecutionStatus` ∈ {COMPLETED, BLOCKED,
  TIMEOUT, CANCELLED, SAFETY_REJECTED, EXECUTION_ERROR}; `SafetyStatus` ∈
  {NO_DATA, STALE, UNVERIFIABLE, VERIFIED_CLEAR, REJECTED}; costmap cache
  with `costmap_max_age_s=3.0`. It is a pre-check/reporting layer, not a
  motion authority.
- `RecoverySupervisor`: blocked/safety-reject/no-progress/time budgets →
  `Disposition` ∈ {CONTINUE, REOBSERVE, HALT_AND_REPORT, CANCELLED};
  advice-only, never grants motion.
- `MovementManager`: `tele_cmd_vel` (teleop precedence), `nav_cmd_vel`,
  `clicked_point` → scaled `cmd_vel`; click/stop publishes
  `stop_movement: Out[Bool]`. It is the shared velocity mux both VLN skills
  already target.

## 5. Navigation interface (the one spec the skills require)

`NavigationInterfaceSpec` (spec.py): `set_goal(PoseStamped) -> bool`,
`get_state() -> NavigationState`, `is_goal_reached() -> bool`,
`cancel_goal() -> bool`.

Both VLN skills declare `_navigation: NavigationInterfaceSpec` but use **only**
`cancel_goal()` (active_vln lines 417, 523; stream_vln lines 252, 334). The
actual micro-goal execution does not go through the planner; it publishes
`tele_cmd_vel` directly. This means a small, honest spec provider (cancel
supported, set_goal unsupported) is sufficient to wire the skills into the
Isaac stack; `navigate_with_text` / map-click goals are a different feature
and are not part of the first VLN integration.

## 6. Blueprint composition (what is Go2/MuJoCo-specific)

- `unitree_go2_agentic_vln` = `unitree_go2_spatial` + `McpServer` + `Agent` +
  `_common_agentic` + selected VLN skill.
- `unitree_go2_spatial` = `unitree_go2` + `SpatialMemory` + `PerceiveLoopSkill`.
- `unitree_go2` = `unitree_go2_basic` (GO2Connection, real/MuJoCo) +
  `PGOVoxelMapper` + `CostMapper` + `ReplanningAStarPlanner` +
  `WavefrontFrontierExplorer` + `PatrollingModule` + `MovementManager`.
- `_common_agentic` includes `NavigationSkillContainer` (planner-dependent),
  `ObserveSkill`, `PersonFollowSkillContainer`, `UnitreeSkillContainer`
  (real-robot connection), `WebInput`, `SpeakSkill`.

Consequences: the agentic/blueprint **composition pattern** and the
MCP/Agent/cockpit **mechanism** are reusable, but the concrete Go2/MuJoCo
module set is not. The Isaac stack must compose only the modules it can
honestly provide (connection, movement mux, VLN skill, observation/telemetry,
chat/cockpit subset). `UnitreeSkillContainer`, `NavigationSkillContainer`,
planner, mapper, and costmap must not be pulled in implicitly.

Cockpit panel dependencies (`unitree_go2_agentic_activevln_cockpit.py`):
`Video("color_image")` needs the camera stream (available from Isaac);
`Map3D(path="path")` needs a voxel/path producer (not available);
`Map2D(path="path", click="clicked_point", stop="stop_movement")` needs a
costmap producer (not available); `Teleop` uses MovementManager streams
(available); `Chat` uses the Agent (available). The first Isaac cockpit must
be a minimal subset (Video/Chat/Stats/Teleop) unless a truthful map/costmap
source is added — which is outside M3-02.

## 7. Historical end-to-end evidence (M0, MuJoCo; reusable as expectation)

From `artifacts/vln_m0/report.md` (merged; 45/45 unit tests, 6/6 basic
actions):

| Policy | Episodes | Turns | Wall time | End |
|---|---|---|---|---|
| StreamVLN | 4 | 8 / 8 / 4 / 5 | 21.5 / 19.7 / 12.6 / 18.8 s | 2 policy stop, 2 user stop |
| ActiveVLN | 3 | 33 / 50 / 6 | 320.1 / 391.6 / 24.5 s | policy stop / turn budget / user stop |

Additional M0 facts that directly carry to M3-02: PD damping uses measured
odom velocity; `drive_hz=50` was needed on MuJoCo because the plant tracked
2–5× the command; MCP background skills need a long RPC timeout; stop
delivery → last nonzero command ≈ 0.02 s, end-to-end stop ≈ 1.26–1.41 s;
StreamVLN BGR wire order is intentional; all returned StreamVLN actions must
be consumed (no `actions[:3]` truncation).

## 8. Reuse plan by work package

| Work package | Reuse as-is | Adapt | New |
|---|---|---|---|
| M3-02B observation contract | `Image`/`PoseStamped`/`TFMessage`/`CameraInfo`; Isaac connection freshness/seq (`IsaacGo2ClientCore`) | bind seq + capture wall + sim time + receipt monotonic to each model input; expose them to the skill/adapter (today only `Image.ts` exists on the stream) | observation record/fixture writer; stale/duplicate rejection at the VLN boundary |
| M3-02C model adapter | `ActiveVlnSkill._chat`/`_parse_actions` and the StreamVLN client code as reference | isolate model verbs behind one `VlnPolicyClient`-style interface (`begin_run/step/stop`), keep `VlnTaskRuntime` unchanged | ActiveVLN adapter wrapper; StreamVLN adapter wrapper; timeout/invalid-output mapping; checkpoint identity on every run |
| M3-02D skill/navigation integration | `ActiveVlnSkill`/`StreamVlnSkill`, `MovementManager`, `McpServer`, `Agent`, minimal cockpit, `VlnTaskRuntime` | new Isaac blueprint; `NavigationInterfaceSpec` cancel-only provider; stop mapping to Isaac `cancel()`; arm/lease keeper; single-axis motion bridge | `IsaacVlnMotionBridge` (split combined twist into single-axis commands), run authorizer tied to `CAP_MOVEMENT` |
| M3-02E evaluation | C02 server `step` records + ACK/observation telemetry; VLN run snapshot; summarizer pattern | add per-cycle model I/O, frame identity, action/ACK binding | evaluation harness, predeclared routes, metrics/report |

## 9. Explicitly not reusable for the Isaac first stage

- `unitree_go2_spatial` / `unitree_go2` module set: `PGOVoxelMapper`,
  `CostMapper`, `ReplanningAStarPlanner`, `WavefrontFrontierExplorer`,
  `PatrollingModule` require lidar/voxel/costmap data the C02 Isaac runtime
  does not produce.
- `NavigationSkillContainer` / `navigate_with_text` / `move_to`: planner and
  semantic-map dependent; `move_to` live-arrival success is an open M2 debt.
- `UnitreeSkillContainer`, `GO2Connection` and MuJoCo/Habitat connections:
  real-robot or non-Isaac locomotion.
- Full cockpit Map2D/Map3D panels (no costmap/voxel producer in Isaac).
- The M1-02A episode recorder branch (unmerged, separate review).

## 10. Inventory conclusion

The Dimos-side VLN stack (skills, runtime, adapter, recovery, movement mux,
agent/MCP) is substantially reusable and must **not** be re-developed. The
integration work is concentrated in five seams: (1) observation identity and
freshness binding, (2) model-client boundary, (3) navigation-spec provider,
(4) combined-axis motion bridging into the Isaac contract, and (5) arm/lease
plus stop lifecycle bridging. These are analyzed in
`interface_gap_analysis.md` and scheduled in `integration_plan.md`.
