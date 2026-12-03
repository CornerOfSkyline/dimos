# M3-02A — Interface gap analysis: existing VLN skills ↔ accepted Isaac runtime

- **Task**: M3-02A (Issue #25)
- **Baseline**: `main` @ `461540377dbf28d8351a91a35f5b9413c49cb3ea`
- **Date**: 2026-12-03
- **Method**: static source inspection only (no Isaac start, no model
  inference, no motion).

The accepted M3-01C-02 runtime exposes a deliberately strict contract.
The existing VLN skills were built against the MuJoCo Go2 stack. This
document enumerates every seam where they do not fit, with evidence, impact
and the stage at which each gap is closed. Nothing here is implemented in
M3-02A.

## 0. Summary

| ID | Gap | Severity | Closed in |
|---|---|---|---|
| G-01 | Combined-axis `Twist` from the PD driver vs Isaac's single-axis rule | **blocking** | M3-02D |
| G-02 | Isaac arm/lease authority not driven by any Dimos module | **blocking** | M3-02D |
| G-03 | Terminal latch: one run per connection, no reset path | **blocking for multi-run** | M3-02D (design) |
| G-04 | No `NavigationInterfaceSpec` provider in the Isaac stack | **blocking** | M3-02D |
| G-05 | No costmap producer → supervised adapter always NO_DATA | feature-level | M3-02D/E |
| G-06 | Observation seq/sim-time/receipt not carried on the streams | **blocking for G2** | M3-02B |
| G-07 | Stop mapping: `stop_movement`/skill stop vs Isaac `cancel()` | **blocking for G5** | M3-02D |
| G-08 | Image channel order (RGB vs BGR) | none found; needs assertion | M3-02B |
| G-09 | Model service contracts differ (stateless chat vs stateful HTTP) | expected | M3-02C |
| G-10 | Inference cadence vs headless Isaac RTF | risk | M3-02E |
| G-11 | Cockpit/agent module set is real-GO2/costmap dependent | feature-level | M3-02D |
| G-12 | StreamVLN code root missing; no pinned upstream commit | **blocking for StreamVLN** | separate authorization |
| G-13 | Per-cycle model I/O and frame identity not recorded | evidence-level | M3-02B/C/E |
| G-14 | Two independent motion gates (CAP_MOVEMENT, Isaac arm) can diverge | **safety** | M3-02D |

## G-01 — Combined-axis PD command vs single-axis Isaac contract

**Evidence**

- `dimos/dimos/navigation/experimental/active_vln/skill.py:1181`:
  `skill.tele_cmd_vel.publish(Twist(linear=Vector3(v, 0.0, 0.0), angular=Vector3(0.0, 0.0, w)))`
  — the PD homing loop publishes forward and yaw **in one Twist**.
  `StreamVlnSkill` shares this driver.
- `dimos/dimos/navigation/movement_manager/movement_manager.py:112-142`:
  MovementManager republishes the Twist on `cmd_vel` (teleop scaled); it does
  not split axes.
- `dimos/dimos/simulation/isaac_go2/connection.py:357-358`:
  `if sum(1 for v in values.values() if v != 0.0) > 1: raise
  IsaacGo2ConnectionError("combined-axis command is not allowed")`. The
  module catches this and drops the command (`connection.py:560-573`), so
  the robot simply does not move.

**Impact**: wiring `MovementManager.cmd_vel` → `IsaacGo2Connection.cmd_vel`
as-is silently discards every PD cycle in which both v and w are nonzero —
i.e. most of a forward-and-correct run and all curved approaches. This is
the single most important integration blocker.

**Options**

1. **Dimos-side motion bridge (recommended).** Insert a module between
   MovementManager and the Isaac connection that consumes a combined Twist
   and emits a time-multiplexed sequence of single-axis commands (e.g.
   alternating `vx`-only and `wz`-only at a rate ≥2× the PD rate), with TTL
   preserved and an immediate zero on stop. No protocol change; testable
   offline with the existing native backend/tests. Design must state that
   the effective motion is the same command decomposed in time, not a new
   controller.
2. Modify the Isaac client to accept combined axes. Rejected: it changes the
   accepted M3-01B/C02 contract and its safety tests; not authorized.
3. Modify the shared VLN `_pd_drive` to alternate axes itself. Rejected for
   the first stage: it changes MuJoCo behavior shared by both skills.

## G-02 — Arm/lease authority

**Evidence**

- `connection.py:440-451`: `authority: SimulationAuthority`, default
  `DenyAllAuthority` (every arm denied).
- `connection.py:584-599`: the module `arm(run_id)` calls
  `authority.authorize(run_id)` then the core arm (line 123); `renew()` is an
  explicit RPC (`connection.py:601-612`, core line 135).
- `connection.py:340-358` (`send_velocity`): nonzero requires `armed`,
  a fresh observation and a live lease.
- `connection.py:432-438`: `lease_ttl_s=2.0`, `freshness_s=0.5`,
  `ttl_s=0.25`.

**Impact**: no existing skill or blueprint arms the Isaac connection or
renews its lease. Without a driver, every VLN action is rejected
(`not armed`) and the run ends in `EXECUTION_ERROR`.

**Resolution (M3-02D)**: a run authorizer/lease keeper module:
1. verifies the run is allowed (operator/policy) and opens the
   `CAP_MOVEMENT` tool stream;
2. sets a per-run authority and calls `arm(run_id)`;
3. renews at ≤1 s while the run is active (lease TTL 2 s);
4. on stop/failure/lease loss, releases the tool stream and latches stop.

This is an **additional** gate on top of `CAP_MOVEMENT`, never a replacement.

## G-03 — Terminal latch and one run per connection

**Evidence**

- `connection.py:380-386` (`send_stop`): sets `terminal=True`, `armed=False`
  before sending.
- `connection.py:340-346` (`send_velocity`): refuses when `terminal` or
  `faulted`; `connection.py:123-133` (`arm`): raises on `terminal`/`faulted`.
- Server core `reset()` exists (`dimos/simulation/isaac_go2/server.py:280`)
  and clears `terminal_latched`, but is **not reachable over the socket**
  (no reset frame in `protocol.py`; the C02 campaign used one fresh server
  process per session).
- `_welcome` re-reads `terminal` from the server; client-side `terminal` is
  only cleared by a new epoch welcome.

**Impact**: after a user stop or a policy stop that sends `cancel()`, the
same connection cannot start a second instruction. Multi-instruction
sessions need either a new Isaac server process per run (the C02 pattern)
or a deliberate reset/rearm path.

**Resolution (M3-02D)**: specify one VLN run per Isaac server session for
the first closed loop (matches C02 evidence). A multi-run reset path is a
protocol/acceptance change; if wanted later, it needs its own review and
tests (server core support exists but the wire contract does not).

## G-04 — Missing `NavigationInterfaceSpec` provider

**Evidence**

- `dimos/dimos/navigation/go2/replanning_a_star/spec.py`: the four-method
  protocol.
- `active_vln/skill.py:344` and `stream_vln/skill.py:191`: both declare
  `_navigation: NavigationInterfaceSpec`.
- Blueprint `autoconnect` resolves spec-annotated attributes to a module in
  the composition (`dimos/core/coordination/blueprints.py:162-168`).
- Skill uses: `cancel_goal()` only — `active_vln/skill.py:417,523`;
  `stream_vln/skill.py:252,334`. `set_goal` is never called by either skill.

**Impact**: a blueprint containing either skill fails to connect unless a
provider module exists. The real provider (`ReplanningAStarPlanner`)
requires a map/lidar stack that Isaac does not have.

**Resolution (M3-02D)**: a small `IsaacVlnNavigationSpec` module:
- `cancel_goal()` → stop the motion bridge and send the Isaac stop/cancel;
- `set_goal()` → return `False` (unsupported) rather than pretending;
- `get_state()`/`is_goal_reached()` → honest "no planner" state.
Document that `navigate_with_text`/`move_to` are not available in this stack.

## G-05 — No costmap for the supervised adapter

**Evidence**

- Skills declare `global_costmap: In[OccupancyGrid]` (active_vln 352,
  stream_vln 197).
- `vln_execution_adapter.py:184`: without a costmap the safety status is
  `NO_DATA`; with `stale_policy="refuse"` (`active_vln/skill.py:125-131`)
  every action would be `SAFETY_REJECTED`.
- The C02 Isaac runtime publishes RGB/odom/TF/camera_info only.

**Impact**: supervised mode is honest but blind; legacy mode (default)
unaffected. No avoidance claim can be made in Isaac until a truthful
costmap/obstacle source exists.

**Resolution**: run first closed loop in legacy mode; keep supervised as an
opt-in for a later Isaac build with a genuine costmap. Do not fabricate a
costmap from simulator ground truth.

## G-06 — Observation identity / freshness on the streams

**Evidence**

- `connection.py:548-556`: publishes `Image` (ts=wall), `CameraInfo`, odom
  and TF; the client core tracks `seq`, `sim_time_s`, capture wall time,
  receipt monotonic and `observed_rest`, but those fields are **not** on the
  published messages (only `Image.ts` and pose ts).
- Skills keep only `_latest_image` / `_latest_odom`; no age check at
  inference time.
- C02 evidence proved server-side sequence/identity, not model-input
  identity.

**Impact**: M3-02B (G2) requires a precise observation identity: sequence,
capture timestamp, sim time, receipt time, and pose/action binding. Today a
model input can only be traced to "latest image", not to a specific Isaac
observation.

**Resolution (M3-02B)**: an observation binder/recorder that records, per
model input: Isaac observation seq, capture wall time, sim time, receipt
monotonic, image content hash, pose, and the action that followed. Stale,
duplicate, out-of-order or mismatched frames must be rejected — never
silently replaced by a newer or demo frame.

## G-07 — Stop mapping

**Evidence**

- Skill stop paths: zero on `tele_cmd_vel` + `_navigation.cancel_goal()`
  (`active_vln/skill.py:417,522-523`; `stream_vln/skill.py:252,334`).
- `MovementManager` publishes `stop_movement: Out[Bool]`
  (`movement_manager.py:63`) on click/stop; the Isaac connection subscribes
  only to `cmd_vel` (`connection.py:449,483`).
- Isaac stop is the `cancel()` RPC (`connection.py:614-627`) which latches
  `terminal` locally and sends the stop command; the server confirms with
  `observed_rest`.

**Impact**: a cockpit/agent stop that only publishes zero Twist stops motion
but does not exercise the Isaac stop lifecycle (lease/terminal/observed
rest). A stop that needs the terminal guarantee could be missed.

**Resolution (M3-02D)**: one stop path in the spec adapter/bridge:
- publish zero,
- call `IsaacGo2Connection.cancel()`,
- subscribe `stop_movement` to the same path,
and record the actual `observed_rest`/settle evidence. No duplicate stop
semantics with the VlnTaskRuntime cancel event.

## G-08 — Image channel order

**Evidence**

- Isaac publishes `Image.from_numpy(array, format=ImageFormat.RGB, ...)`
  (`connection.py:548-551`).
- `_image_to_data_url` flips only when the message format is BGR
  (`active_vln/skill.py:203-206`), so RGB passes through unchanged.
- `_image_to_bgr_jpeg` flips when the message format is RGB
  (`active_vln/skill.py:227`), so the StreamVLN wire gets BGR.

**Impact**: no gap found by inspection. Residual risk: the Isaac `rgb.raw`
byte order must be confirmed as RGB in the M3-02B fixture with a color
assertion (C02 fiducial detection is consistent with correct order but was
not a per-channel assertion).

## G-09 — Model service contract differences

| Aspect | ActiveVLN | StreamVLN |
|---|---|---|
| Transport | OpenAI chat completions | HTTP multipart `/eval_vln` |
| State | client-side conversation | server-side SlowFast memory |
| Reset | new conversation | `reset=true` per task |
| Image | RGB JPEG data URL, ≤80k px | BGR JPEG bytes, no downscale |
| Output | text action grammar (parsed) | JSON action-id list |
| Validation | `_parse_actions` | `_parse_server_actions` (rejects ids ∉ {0,1,2,3}) |

**Resolution (M3-02C)**: one model-client boundary (`begin_run/step/stop` +
checkpoint identity) with per-model adapters; keep the existing parsing
semantics; map timeouts/invalid output to `POLICY_ERROR`, never to motion.

## G-10 — Cadence under headless Isaac

**Evidence**: M0 MuJoCo wall times; C02 headless RTF ≈ 0.21. ActiveVLN
historical ~8–10 s per turn including action execution; StreamVLN ~2.5 s.
Isaac wall time further includes sim stepping.

**Impact**: an ActiveVLN episode of 33–50 turns can take many minutes in
Isaac; an evaluation campaign must budget for it and record inference vs
execution vs sim separately. StreamVLN would be the better cadence if its
code root is restored and its license is accepted.

## G-11 — Cockpit / agent composition

**Evidence**

- `unitree_go2_agentic_activevln_cockpit.py`: Map3D needs `path` (voxel/path
  producer), Map2D needs a costmap, Teleop needs MovementManager.
- `_common_agentic.py`: includes `NavigationSkillContainer`,
  `PersonFollowSkillContainer(camera_info=GO2Connection.camera_info_static)`,
  `UnitreeSkillContainer` (real-robot connection), `WebInput`, `SpeakSkill`.

**Impact**: the full cockpit/agentic blueprint cannot be instantiated on the
Isaac runtime without pulling in unavailable producers or real-robot
modules.

**Resolution (M3-02D)**: a new minimal Isaac VLN blueprint: Isaac connection
+ motion bridge + spec provider + VLN skill + MovementManager + McpServer
(+ Agent for chat, optional minimal cockpit with Video/Chat/Stats/Teleop).
No Map2D/Map3D until a truthful map source exists.

## G-12 — StreamVLN code root missing

**Evidence**: `/tmp/StreamVLN` absent; `streamvln-deploy/http_realworld_server.py`
imports `streamvln/` and `model/` via `STREAMVLN_CODE_ROOT`; no local
upstream commit is pinned (the patch has no upstream index line).

**Impact**: the StreamVLN service cannot be started today, regardless of the
checkpoint being present. Restoring the code tree is a download/setup action
not authorized in M3-02A.

**Resolution**: if StreamVLN is chosen after the first closed loop, restore
upstream at a pinned commit (recorded SHA + license), then re-run the
protocol tests. ActiveVLN is unaffected.

## G-13 — Per-cycle evidence binding

**Evidence**: `VlnTaskRuntime` records task/turn/stage; C02 server records
command/ACK/pose/camera step telemetry; neither records model input image
identity ↔ action ↔ command id in one record.

**Impact**: G6/G7 ("full event/telemetry trace", "no fabricated metrics")
cannot be met without a joined record.

**Resolution (M3-02B/C/E)**: one JSONL record per model cycle and per
action, joined by run id/turn/action and observation seq; include checkpoint
identity and inference latency.

## G-14 — Two motion gates can diverge

**Evidence**: `CAP_MOVEMENT` is acquired/released by the MCP tool stream
(`start_tool`/`stop_tool`), while Isaac motion additionally requires
arm/lease. Nothing currently ties them.

**Impact**: safety-critical divergence is possible: tool stream open but
not armed (motion silently rejected), or armed while the tool stream is
closed (would require a bug to command, but the state is inconsistent).
The run must fail closed and report the gate state, not retry blindly.

**Resolution (M3-02D)**: the run authorizer owns both gates in a fixed
order: open tool stream → arm → run; stop → cancel/zero → release tool
stream. Tests must cover every partial-failure ordering.
