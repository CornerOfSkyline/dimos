# M3-00 — VLNVerse × Isaac Sim 5.1 × Go2 deployment architecture review

- **Task ID**: M3-00-VLNVERSE-GO2-ARCH-REVIEW-01 (Issue #13)
- **Type**: documentation/research only — no runtime code, no environment changes, no simulator launch, no dataset downloads, no robot contact
- **Base**: `main` @ `bf4d9fcc77a2317e881556b56a795a2ebacd4e7b`
- **Status**: REVIEW_READY (this document is the deliverable; the verdict belongs to the independent reviewer)
- **Related but unmerged record**: PR #12 (LIVE-DEMO-20261201); its content is NOT assumed present on `main`

All claims below cite a source file/line, an upstream commit, or reproducible
environment evidence. Upstream sources were fetched as tarballs (no git clone,
no LFS, no datasets) and inspected offline:

| Source | Pinned identity | Fetch method |
|---|---|---|
| VLNVerse baseline `sihaoevery/vlnverse_emr` | branch `vlnverse` @ `d444c0412ac50583b0162f690edc0ce1b2aa8639` (2026-07-08, "zero-shot baseline") | GitHub archive tarball (51 MB) |
| InternUtopia `InternRobotics/InternUtopia` | tag `v2.2.1` = commit `b0a9520c586317c2743023c153cbf7c4f04f4732` (tag/ref verified via API) | GitHub archive tarball (1.7 MB) |
| Demo `william13077/IAmGoodNavigator` | `main` @ `d87cfc18f5b6ab08c3e85f91aecd5529eb27c335` | GitHub archive tarball (6.5 MB) |
| VLNVerse paper | arXiv 2512.19021 (abstract read) | arXiv abs page |
| Existing Go2-in-Isaac baseline | `CornerOfSkyline/vln_benchmark` main @ `ef5b5db4bba88bc29a819a6302840e379243937b` (controller manifest + adapter source); P1-04B evidence commit `49289bc5849228c55f6dab591a570dfcdc228d97` on branch `task/P1-03-go2-velocity-control` (the S1 qualification record); conda env `vln_isaac51` | read-only inspection (GitHub API + local) |
| Dimos-VLN runtime | this repo @ base `bf4d9fc` | read-only |

## 1. Executive summary

1. **VLNVerse is a data/benchmark asset first and a simulator stack second.**
   Its durable value for Dimos-VLN is the scene corpus (kujiale USD), the
   episode schema (instruction / start pose / reference path / geodesic
   distance), the metric definitions (NE/OSR/SPL/nDTW with
   `success_distance = 3.0 m`), and the discrete-action convention
   (0=stop, 1=forward, 2=left, 3=right; 0.25 m / 15° per elementary step).
   Those are format-level and reusable. Its runtime (InternUtopia on Isaac
   Sim 4.5 + H1) is NOT reusable as-is for Go2 on Isaac Sim 5.1.
2. **The checked-in pipeline is H1-hardwired.** The evaluator hardcodes the
   robot name `'h1'` in every action dict, imports `H1RobotCfg` directly, and
   the only robot config in the VLNVerse extension is `h1.py`. InternUtopia
   ships quadruped precedent (Aliengo) but **has no Go2 embodiment** (zero
   `go2` references in the pinned tree).
3. **Do not port InternUtopia to Isaac Sim 5.1.** Its version handling covers
   4.2/4.5 only (`runner.py` streaming branches), it documents Isaac Sim
   4.5.0, and the port would be a full simulation-stack migration with no
   benchmark-semantics payoff. Run it in an **isolated Isaac Sim 4.5
   environment for reference reproduction only**, if that is ever needed.
4. **Recommended path: build the Go2 simulator adapter natively on the
   existing Isaac Sim 5.1 / Isaac Lab 2.3.2 stack** (the `vln_benchmark`
   project), reusing VLNVerse scene/task/data/metric formats. This keeps the
   working Go2 asset pipeline (`go2_benchmark_asset` v0.2), the validated
   environment (ADR-007), and the existing v0.2 Observation/Action contract.
5. **Go2 velocity control is qualified in simulation (corrected).** The S1
   CONTROL endpoint — `go2.velocity_policy` v0.1 — passed the formal P1-04B
   §41/§42 qualification (all six frozen A–F criteria, zero falls, zero
   realized ground-geometry violations) in a ±0.5 m/s / ±0.5 rad/s
   envelope; status `simulation_validated`, `physical_robot_validated:
   false`. The historical PPO lineage (runs 3–21) remains unqualified and
   paused, and the external `go2.mature_rl_policy` v0.1 FAILED its yaw
   qualification. **Benchmark-side production integration now exists**
   (main `ef5b5db`: `product/registry.py:439-480` builds the hash-verified
   bridge with `require_qualified=True`; `product/run.py:440-467`
   instantiates `P1IsaacRuntimeAdapter(bridge)`; `docs/audit/
   B1_FINAL_ACCEPTANCE.md` rows 3,5–7,10 record real Isaac development runs
   using S1, all `benchmark_official=false`). Dimos-VLN integration,
   official (B2) evaluation and physical validation do not follow from it.
   Preferred path: Dimos-VLN → Isaac Go2 Connection →
   Go2VelocityPolicyBridge → Isaac Lab Go2 Articulation → Isaac Sim physics
   — no kinematic/flash default.
6. **Model artifacts are external.** RLinf appears only as training
   provenance. Dimos-VLN needs an inference-only contract (checkpoint
   metadata, observation preprocessing, action vocabulary incl. stop,
   latency/device, process isolation) and must keep POLICY_STOP distinct
   from VERIFIED_SUCCESS (a live lesson recorded in PROJECT_STATE issue #2;
   PR #12).

## 2. Architecture and boundaries

```mermaid
flowchart LR
  subgraph EXT["External provenance (not runtime deps)"]
    RLINF["RLinf training<br/>(external, out of scope)"]
  end

  subgraph BV["VLNVerse benchmark assets"]
    SCN["kujiale USD scenes<br/>(CC BY-NC-SA 4.0)"]
    EPI["episode JSON<br/>instruction / start pose / reference_path"]
    MET["metric definitions<br/>NE · OSR · SPL · nDTW, success 3.0 m"]
  end

  subgraph SIM["Isaac Sim 5.1 + Isaac Lab 2.3.2 + Go2 (local baseline)"]
    ENV["vln_isaac51 env<br/>isaacsim 5.1.0 · isaaclab 2.3.2 · torch 2.7.0+cu128"]
    ASSET["go2_benchmark_asset v0.2<br/>go2_base.usd + go2_physics.usda"]
    LOCO["go2.velocity_policy v0.1<br/>simulation_validated (P1-04B)<br/>physical_robot_validated=false"]
    ADAPT_S["Simulation adapter<br/>(observations, bounded nav commands)"]
  end

  subgraph DVL["Dimos-VLN runtime"]
    SKILL["VLN skills<br/>active_vln · stream_vln"]
    RT["VlnTaskRuntime<br/>lifecycle / cancel"]
    EXEC["VlnExecutionAdapter +<br/>RecoverySupervisor"]
    AGENT["MCP agent + authorization"]
  end

  subgraph PHY["Physical Go2 (future, separately gated)"]
    ADAPT_H["Hardware adapter<br/>(same contract)"]
  end

  RLINF -. "checkpoint artifact only" .-> POL
  POL["VLN policy inference<br/>(external model server)"]

  SCN --> ADAPT_S
  EPI --> ADAPT_S
  MET --> ADAPT_S
  ENV --> ASSET --> LOCO --> ADAPT_S
  ADAPT_S <-- "versioned adapter contract" --> DVL
  SKILL --> POL
  POL --> RT
  RT --> EXEC
  AGENT --> SKILL
  DVL <-. "same contract, future" .-> ADAPT_H
  ADAPT_H -. "separately reviewed gate" .-> PHY
```

**Boundaries (design decisions):**

- Dimos-VLN owns task lifecycle, authorization, execution adaptation,
  recovery policy, semantic verification and evidence.
- The simulator/hardware adapter owns platform dynamics, sensors and
  low-level locomotion.
- Isaac Sim / Isaac Lab must not be imported into the Dimos core runtime
  (prefer a separate process + explicit transport/schema).
- The physical adapter is out of scope here and must pass its own reviewed
  safety gate before any motion.

## 3. A — VLNVerse capability decomposition

Inspected at `vlnverse_emr@d444c04` (all paths relative to that tree).

| Component | Where | Finding | Class |
|---|---|---|---|
| Simulator abstraction | `vlnverse/env/`, `internutopia/core/vec_env` | Thin wrapper over InternUtopia `Env`; task configs are InternUtopia pydantic models | **Reimplement** (bind to our runner) |
| InternUtopia dependency | `README.md:77` (`pip install internutopia`, unpinned); `requirements/isaac_requirements.txt` has no `internutopia` entry | Pin resolved from PyPI history: latest release **2.2.1** (uploaded 2025-09-04), whose repo tag `v2.2.1` = `b0a9520c...` (verified). The baseline itself never pins it — this is an upstream reproducibility defect to record. | **Wrappable** (isolated reference env only) |
| Scene loading | `vlnverse/evaluator/utils/common.py:258` `load_scene_usd`, `:276` `load_kujiale_scene_usd` | Loads `<scene_data_dir>/<scan>/start_result_navigation.usd` (fallback `<scan>.usda`); kujiale USD pipeline, no conversion | **Convertible** (USD is portable; loading code is trivial) |
| Scene graph / room meta | HF `Eyz/SceneSummary`, `Eyz/SceneMeta` (37 MB / 2 MB) | Not consumed by the pinned eval code (`grep scene_graph` → no runtime use); data-artifact only today | **Reusable as data** (future consumers) |
| Coordinate conventions | `vlnverse/evaluator/utils/eval.py` passes `start_position` (x,y,z) and `start_rotation` (quaternion) straight into the robot config; metrics use only x/y (`vln_pe_metrics.py:58-59` (`[:, :2]`)) | World-frame z-up (Isaac/PhysX), planar distance metrics. Rotation component order must be confirmed against InternUtopia's `RobotCfg` before trusting cross-stack pose transfer (open question Q6). | **Convertible** (validate, don't assume) |
| Occupancy / free space | `vlnverse/evaluator/utils/common.py:55-64` builds a raster occupancy map from a free map; `utils/path_plan.py` uses it | Used for evaluation-side planning/stuck checks, not exposed to the agent | **Reusable (eval side)** |
| Episode schema | `vlnverse/evaluator/utils/eval.py:34-35`; dataset utils | Keys: instruction (`instruction_text`, `instruction_tokens`), `start_position`, `start_rotation`, `reference_path`, `info.geodesic_distance`; splits `{coarse,fine}/{train,val_seen,val_unseen,test,challenge}`; `instruction_type='formal'` | **Reusable** (format-level) |
| Instruction representation | same + `vlnverse/agent/cma_agent.py:92-96` | Text + pre-tokenized ids (padded to 200) | **Reusable text**; tokenizer is model-specific |
| Action representation | `vlnverse/projects/internutopia_vln_extension/configs/controllers/discrete_controller.py:6-9`; `controllers/discrete_controller.py:38-62` | Discrete 0=stop, 1=forward, 2=left, 3=right; `steps_per_action=50`, `forward_distance=0.25 m`, `rotation_angle=15°`, `physics_frequency=240`; max 500 steps per episode (`scripts/eval/configs/*.py:32`) | **Reusable convention**; execution is H1-specific |
| Metrics | `vlnverse/projects/internutopia_vln_extension/metrics/vln_pe_metrics.py:116-117`; `vlnverse/configs/evaluator/default_config.py:68` | `success = NE < success_distance` (3.0 m), OSR, SPL, nDTW; fall/stuck checks (`default_config.py:57-58`, ankle height 0.0758 m, fall height 0.5 m at :173) | **Reusable** (reimplement on our evaluator; formulas standard) |
| Policy preprocessing / inference | `vlnverse/agent/base.py`, `vlnverse/agent/utils/server.py:48-57` | HTTP FastAPI agent server: `POST /agent/init`, `/{name}/step`, `/{name}/reset`; observation is **base64(pickle)** — a code-execution-by-design interface, acceptable only inside a trusted isolated benchmark process | **Wrappable** (isolated), **not** a public contract to copy |
| Output observation dict | `vlnverse/projects/internutopia_vln_extension/tasks/vln_eval_task.py:138-260` | Keys: `finish_action`, `globalgps`, `globalrotation`, `rgb` (H,W,3), `depth` (H,W,1 normalized), optional `topdown_rgb/depth`, `instruction`, `instruction_tokens`, `metrics`, `fail_reason` | **Convertible** to our Observation schema |
| Checkpoints | README: DDPPO ResNet50 depth encoder, LongCLIP-B; baseline-trained CMA/Seq2Seq/RDP checkpoints | Formats are research code (`checkpoints/<run>/ckpts/checkpoint-*`); no stable packaging contract | **Reimplement** (artifact contract needed) |

**H1 coupling found in the "generic" benchmark code (explicit):**

- `vlnverse/evaluator/vln_pe_evaluator.py:34-39`: every action dict is keyed
  by the literal `'h1'`; `:144`, `:160` compare against `{'h1': ...}`.
- `vlnverse/evaluator/utils/eval.py:5`: `from internutopia_extension.configs.robots.h1 import H1RobotCfg`; `:26`: `robot = H1RobotCfg(...)`.
- `vlnverse/projects/internutopia_vln_extension/configs/robots/` contains
  exactly one robot: `h1.py`. There is no second embodiment to switch to.
- Demo `IAmGoodNavigator` (README) is likewise Isaac Sim 4.5 + H1; it has no
  `go2` reference.

## 4. B — Go2 embodiment and locomotion gap

H1 assumptions in the baseline vs the Go2 target:

| Area | VLNVerse/H1 baseline | Go2 target | Gap / required work |
|---|---|---|---|
| Articulation | 19-joint H1 humanoid, `h1_loco_jit_policy.pt` velocity controller (`configs/robots/h1.py:8-29`) | 12-joint Go2 quadruped | New embodiment config + policy; **do not** reuse H1 joints/policy |
| Physics asset | `h1_vln_pointcloud.usd` (`scripts/eval/configs/h1_cma_clip_cfg_vlnverse_coarse.py:41`) | `go2_benchmark_asset` v0.2: `generated/isaac/go2_base.usd` + `go2_physics.usda` (vln_benchmark `assets/robots/unitree_go2/config/asset_manifest.json`) | Reuse existing Go2 asset pipeline; no H1 asset reuse |
| Low-level locomotion | H1 move-by-speed controller (InternUtopia extension) | `go2.velocity_policy` v0.1 — **simulation_validated** (P1-04B §41/§42), envelope vx/vy ±0.5 m/s, yaw ±0.5 rad/s, `physical_robot_validated: false`; historical PPO lineage unqualified/paused; external `go2.mature_rl_policy` v0.1 failed its yaw qualification (§4.1) | Use the qualified controller through `Go2VelocityPolicyBridge` (simulation-only; hash + manifest gated); P1-04C production-bridge integration and autonomous navigation pending |
| Camera | 256×256 RGBA+depth, prim `torso_link/h1_pano_camera_0` (`eval config:42-45`) | Go2 fisheye: 1280×720, equidistant model, fx≈797.5/fy≈796.5 (`dimos/robot/unitree/go2/front_camera_720.yaml`) | Mount + FOV + resolution redefinition; VLN models trained on pinhole-like imagery; fisheye→pinhole policy input needs a declared preprocessing step |
| Footprint / clearance | H1 ankle/foot checks, fall height 0.5 m (`default_config.py:173`) | Quadruped footprint, four contact points, different fall criterion | New geometry thresholds; `vln_benchmark` evaluation geometry v0.2 exists for this |
| Action interface | Discrete int actions executed by an H1 controller | Bounded high-level navigation command (velocity/waypoint) executed by Go2 locomotion | Adapter must translate VLN grammar → bounded commands; low-level control stays in the locomotion stack |
| Success radius validity | `success_distance = 3.0 m` tuned for H1 trajectories | Quadruped with different footprint/camera viewpoint | Re-validate that H1 reference paths/viewpoints/success radii remain fair for Go2; treat unvalidated until measured |
| Coordinate frames | Isaac world frame directly | Dimos uses ROS-style x/y/yaw + TF (`world→base_link`) | Explicit frame conversion layer + timestamps (the Habitat bench already hit a z-origin mismatch class of bug) |

### 4.1 Controller qualification and the integration path (M3-00-REWORK-01 correction)

The first revision of this document reported the controller as blocked from
the stale P1-03 summary text. That status is **corrected here** from the
current authoritative evidence. Three distinct controller identities must
never be conflated:

| Identity | What it is | Status |
|---|---|---|
| Historical in-house PPO lineage (runs 3–21) | The project's own training runs before the S1 endpoint; remains unqualified and PAUSED (Run 19 latest failure, SHAPING_TRADEOFF) | NOT VALIDATED (historical) |
| **S1 CONTROL endpoint — `go2.velocity_policy` v0.1** | The no-learning endpoint (Run-21 recipe continued); exported actor + committed manifest | **`simulation_validated`** (P1-04B, 2026-10-12); `physical_robot_validated: false` |
| Alternative external controller — `go2.mature_rl_policy` v0.1 | Pinned external artifact `go2_cts_150k.pt` (wty-yy/go2_rl_gym) | **FAILED its yaw qualification** (A–F fails on yaw; manifest stays `not_validated`; not proposed for promotion) |

**S1 qualification record** — `docs/research/go2_p1_04b_qualification_results.md`
at the P1-04B evidence commit `49289bc5849228c55f6dab591a570dfcdc228d97`
(branch `task/P1-03-go2-velocity-control`; the research file is not in the
`main` tree, the manifest is):

- Verdict: **PASS — `qa_passed: true`**, the first qualification in the lineage.
- Frozen A–F criteria: all six PASS — zero falls (`fell_probes: []`), finite
  policy outputs, finite joint targets, correct command-direction signs,
  steady-state tracking worst normalized error **0.185** against the frozen
  **0.30** threshold, **zero realized ground-geometry violations**
  (`violating_probes: []`), 5 s zero hold clean, cadence self-check PASS.
- Qualified envelope (§42): **vx ∈ [−0.5, +0.5] m/s, vy ∈ [−0.5, +0.5] m/s,
  yaw_rate ∈ [−0.5, +0.5] rad/s** — the runtime clips to it.
- JIT export parity: max |diff| 1.192e-06 ≤ 1e-5.
- **Historical P1-04B non-claims (superseded):** that round recorded the P1
  runtime still wiring the TEST-ONLY scripted-pose bridge and no
  autonomous-navigation run. Treat those as historical statements.
- **Current benchmark-side production integration (main `ef5b5db`):**
  `src/vln_benchmark/product/registry.py:439-480` constructs the
  hash-verified `Go2VelocityPolicyBridge` with `require_qualified=True`
  (manifest + artifact SHA gates); `product/run.py:440-467` instantiates
  `P1IsaacRuntimeAdapter(bridge)`; `docs/audit/B1_FINAL_ACCEPTANCE.md`
  rows 3,5–7,10 record real Isaac development runs using S1 (classical RGB
  agent 4/4 GS/CS/TS; Uni-NaVid A0 4/4 VALID, TS 0/4; every run
  `benchmark_official=false`). **Reuse this runtime; do not rebuild it.**
- **Still not claimed:** Dimos-VLN integration on this side; official (B2)
  evaluation (no pre-registered set / release process; nothing is
  OFFICIAL_ELIGIBLE); physical-robot validation; operation outside the
  qualified envelope. Preserve the recorded single-axis limitation: the
  §41 qualification is single-axis scope, not a proven combined-command or
  terrain envelope, and the S1 gait-quality limits (weak support share
  ~0.126–0.142; stance contact-point slip p95 ~0.80 m/s) stand.

**Controller artifact provisioning** — the binary policy is NOT tracked in
the Git tree (`artifacts/` is Git-ignored); it must be provisioned locally
and hash-verified at runtime:

| Item | Value |
|---|---|
| Committed manifest | `configs/controllers/go2_velocity_policy_v0_1.json` (main @ `ef5b5db`): `controller_id go2.velocity_policy`, `controller_version 0.1`, `validation_status simulation_validated`, `physical_robot_validated false`, configuration fingerprint `c8afa8cf335430bbe395eddcd910ac27c05c160a9d9138fc0f013b3ebf591b94` |
| Artifact repo-relative path | `artifacts/controllers/go2_velocity/v0_1/policy/policy.pt` |
| Artifact SHA-256 | `3a6cc065ee09d762bfa683903251965ba5bc37be59c7f6065731a74481206cf5` |
| Source checkpoint | `artifacts/controllers/go2_velocity/v0_1/train/20261011_213856/model_1499.pt` |
| Source checkpoint SHA-256 | `9ff4699a6a9b2547519f393e297dfeb9f2f054dfecaabc79d2e806cd66c2af5c` |
| Runtime verification | `Go2VelocityPolicyBridge` (`src/vln_benchmark/adapters/simulators/isaac/go2_velocity_policy.py`) recomputes the manifest `configuration_fingerprint`, validates `require_qualified=True` (§41: only `simulation_validated` is admissible), and SHA-256-verifies the artifact file before loading (§45); mismatch = loud refusal |
| Local provisioning requirement | Provision the exact qualified **exported artifact** (SHA-256 above) at the repo-relative path. Local check 2026-12-02: the copy on this workstation is the **stale Run-15 artifact** (sha256 `eff2d30c4854e664c4f4a8b0616fa49a476fc54a8f3e50e92aab6bdb207a5412`) and the S1 artifact is missing — **this is the current actual deployment blocker** (the bridge refuses a mismatched artifact). The original checkpoint (`9ff4699a…`) is required only if re-exporting; do not demand it for inference when the exact exported artifact is available |

**Preferred simulation integration path** (no kinematic/flash default):

```
Dimos-VLN
  -> Isaac Go2 Connection            (Dimos-side adapter; to be built)
  -> Go2VelocityPolicyBridge         (vln_benchmark; exists)
  -> Isaac Lab Go2 Articulation      (vln_benchmark asset v0.2)
  -> Isaac Sim Physics               (Isaac Sim 5.1 / Isaac Lab 2.3.2)
```

The controller remains **simulation-qualified only**; real-robot motion
requires its own safety gate. If a later integration needs changes inside
vln_benchmark, that is a separate proposed task — vln_benchmark is
read-only in this task.

**Source-documentation inconsistency (recorded, not fixed here):**
`vln_benchmark` `PROJECT_STATUS.md` at main `ef5b5db` still contains a
"Current blocker" paragraph claiming the manifest "stays `not_validated`",
stale relative to the manifest and the P1-04B record. The machine-readable
manifest and the P1-04B qualification record control; the stale status text
is flagged to the source project.


## 5. C — Isaac Sim version and simulator strategy

Facts:

- VLNVerse documents Isaac Sim 4.5.0 / Python 3.10 / PyTorch 2.5.1+cu118
  (`vlnverse README.md:48,60,62`); InternUtopia documents Isaac Sim 4.5.0 /
  Python 3.10.16 and says it uses Isaac Lab utilities ("Orbit") for
  articulated joints (`InternUtopia README.md:69`).
- InternUtopia's version handling covers **4.2 and 4.5 only**:
  `internutopia/core/runner.py:490-501` branches on `setup_streaming_420` vs
  `setup_streaming_450`; no 5.x path is present.
- The baseline mixes Isaac namespaces: `omni.isaac.core.utils.rotations`
  (`vlnverse/evaluator/utils/common.py:291` inside
  `get_new_position_and_rotation`) alongside
  `isaacsim.core.utils.stage` (`vln_eval_task.py:81`) and
  `isaacsim.core.simulation_manager` (InternUtopia `runner.py:350`).
- The local validated baseline is Isaac Sim **5.1.0** pip + Isaac Lab
  **2.3.2** + Python 3.11.16 + torch 2.7.0+cu128 (conda env `vln_isaac51`,
  read-only `pip show` evidence; selected and validated in the existing
  project's ADR-007 / `configs/environments/isaac_v1.json`, status
  `validated_for_m3_asset_pipeline`).

Options assessed:

1. **Isolated Isaac Sim 4.5 reference reproduction** — install a separate
   environment only to run upstream VLNVerse/InternUtopia as published
   (e.g., to validate metric formulas and scene semantics on published
   episodes). Pros: faithful reference, no porting risk. Cons: a second
   heavyweight Isaac stack; 4.5 wheels/Python 3.10; zero production value.
   Verdict: **allowed as an optional, isolated reference tool; not on the
   critical path.**
2. **Native Go2 adapter on Isaac Sim 5.1 / Isaac Lab 2.3.2, reusing VLNVerse
   formats** — use the existing `vln_benchmark` Go2 asset pipeline and
   runtime; implement the VLNVerse scene/episode/metric semantics on top;
   keep the VLN policy inference external. Pros: preserves the validated
   5.1 environment; reuses working Go2 assets and the v0.2
   Observation/Action contract; no Isaac-version migration. Cons: must
   implement scene loading and metric parity ourselves; must bridge
   VLNVerse discrete actions to bounded Go2 commands. Verdict:
   **RECOMMENDED.**
3. **Port InternUtopia to Isaac Sim 5.1** — concrete blockers observed:
   4.2/4.5-only streaming branches; `omni.isaac.*` namespace imports
   scattered through core modules (23 files reference `omni.isaac`); a
   World/SimulationApp initialization path written against 4.x streaming
   modes; no maintainers' 5.x statement in the pinned tree. The port is a
   full-stack migration with unbounded validation cost and no benchmark
   gain. Verdict: **rejected**, listed only to close the option.

Recommendation: **Option 2**, with Option 1 usable as an isolated reference
if a metric/scene disagreement ever needs adjudication. Never cross-install
the two Isaac/PyTorch stacks into one environment.

## 6. D — Dimos-VLN runtime boundary and adapter contract v0.1

Current Dimos-VLN runtime facts (this repo @ `bf4d9fc`):

- VLN skills are `Module`s with stream ports: `color_image: In[Image]`,
  `odom: In[PoseStamped]`, `tele_cmd_vel: Out[Twist]`
  (`dimos/navigation/experimental/active_vln/skill.py:346-358`;
  `stream_vln/skill.py:193-200`), a turn budget and a policy endpoint
  (`active_vln/skill.py:111-136`; `stream_vln/skill.py:93-94`).
- The action grammar is VLN-CE-like: forward 25/50/75 cm, turn 15/30/45°,
  stop, ≤3 actions per turn (`active_vln/skill.py:82-108`), executed by a
  PD homing controller through `tele_cmd_vel`.
- Lifecycle/termination is owned by `VlnTaskRuntime`
  (`dimos/navigation/experimental/vln_task.py:27-69`): states
  CREATED/RUNNING/STOPPING/COMPLETED/FAILED/CANCELLED and reasons
  POLICY_STOP/TURN_BUDGET_EXHAUSTED/USER_CANCELLED/POLICY_ERROR/
  SENSOR_UNAVAILABLE/EXECUTION_ERROR. COMPLETED ≠ goal reached.
- The supervised execution path (`VlnExecutionAdapter`,
  `vln_execution_adapter.py:154`) and the recovery supervisor
  (HALT_AND_REPORT semantics at `:462`) are opt-in; defaults are
  `execution_mode="legacy"`, `recovery_enabled=False`
  (`active_vln/skill.py:115,136`).
- Agent-side authorization exists: motion tools started from a tool-result
  turn are refused (`dimos/agents/agent.py:90-118,350-368`), and background
  skill RPCs use a 24 h timeout (`dimos/agents/mcp/constants.py:25`).
- The existing Go2 connection protocol is the physical adapter precedent:
  `Go2ConnectionProtocol` (`dimos/robot/unitree/go2/connection.py:90-105`,
  streams/move/stop/standup/lie down) with a simulator dispatch
  (`:144-170`, `mujoco|dimsim|replay|webrtc`). The Habitat connection
  shows the sim-side stream shape (cmd_vel In; color/depth/camera_info/
  scan/odometry/tf Out: `dimos/simulation/habitat/connection.py:94-101`).
- Go2 sensor facts: 1280×720 fisheye camera (equidistant;
  `front_camera_720.yaml`), odom as `PoseStamped` (`connection.py:359`),
  lowstate IMU (`dimos/robot/unitree/type/lowstate.py:90`).

**Adapter contract v0.1 (proposed; both adapters implement it):**

| Contract element | Required semantics |
|---|---|
| Identity | `platform_id`, `adapter_version`, `capabilities[]` (declared, versioned; e.g. `rgb`, `depth`, `imu`, `odometry`, `velocity_cmd`, `waypoint_cmd`, `stop`, `estop`) |
| Observations | Timestamped RGB (encoding + frame + intrinsics); optional depth (unit/scale); pose/odometry with explicit `frame_id`; IMU with frame; **per-modality sample stamps** and freshness (reuse the existing `SampleStamp`/`is_fresh` pattern from the local baseline's v0.2 Observation contract) |
| Freshness/health | Sensor staleness windows, connectivity state, motion-state/health feedback; stale data must be detectable by the consumer, not silently interpolated |
| Commands | Bounded high-level navigation commands only (velocity or waypoint/goal); explicit `frame_id`; command id; validity/TTL; acknowledgement; **no direct joint/actuator control** |
| Stop/cancel | Stop intent is a first-class command (never a velocity flag); cancel semantics; backend deadman/watchdog (e.g. zero within a bounded window; the Habitat sim uses 0.2 s); stop must also cancel autonomous goals |
| Capability differences | Explicitly enumerated per adapter (e.g. sim has no actuator faults; hardware has E-stop) — never silently assumed equal |
| Evidence | Every episode records adapter id/version, commands, observed states, stop latencies and stale-sample events |

This contract is deliberately compatible with the existing local
`vln_benchmark` v0.2 Observation/Action schema (typed `StopAction` /
`VelocityAction` / `SkillAction` / `BodyFootholdAction`; STOP intent,
backend termination and task success are three distinct concepts —
`docs/specs/observation_action_spec.md:131-200` of that project). Aligning
the two contracts (or declaring one a profile of the other) should be an
explicit M3-0x decision, not an accident.

## 7. E — Model artifact and inference boundary (not RLinf integration)

RLinf is treated strictly as external training provenance. Dimos-VLN
consumes an already-trained artifact through an inference contract:

- **Artifact identity**: checkpoint/package id, version, hash, training
  provenance (free-text), license.
- **Observation preprocessing**: exact image encoding (the M0 findings are
  binding here: BGR JPEG wire order, `max_pixels` budget), normalization,
  tokenizer/vocab version, instruction formatting per model.
- **I/O schema**: input observation fields; output action vocabulary
  (VLN-CE grammar or discrete ids) including **stop**; per-step latency
  budget; determinism expectations.
- **Runtime**: serving stack (e.g. vllm/HTTP), device placement, process
  isolation (the model must not run inside the Dimos core process), health
  checks.
- **Compatibility tests**: recorded observations replayed through the
  artifact must reproduce the recorded actions within a declared tolerance.

**Outcome taxonomy (required; policy stop ≠ success):**

```
POLICY_STOP        — the model proposed stopping (an intent, not a verdict)
VERIFIED_SUCCESS   — an independent check (VLM/GT) confirms the goal was met
VERIFIED_FAILURE   — an independent check confirms the goal was not met
UNKNOWN            — no verification result available
BUDGET_EXHAUSTED   — turn/time budget consumed without a policy stop
```

Evidence that this separation is not theoretical: the live cockpit runs of
2026-12-01 (PR #12 record) show POLICY_STOP issued at semantically wrong
locations in MuJoCo (GT-confirmed against the scene object coordinates); in
HM3D the endpoint was visually assessed as not at the named chair, but that
scene carries no semantic annotations, so the outcome is **unverified**,
not a GT-confirmed failure. Semantic closure must be an independent step in
both simulation and deployment.

Ground truth and evaluation isolation: GT is for **offline scoring only** —
it is never an input to the online agent or to an online semantic verifier.
Simulation episode identity is deterministic (seeded generator + episode
fingerprints); physical replay is non-deterministic and its metrics require
**predeclared tolerances** (declared before measurement, never tuned after).
Official evaluation additionally needs a separately pre-registered, frozen
set (B2); nothing in B1 is OFFICIAL_ELIGIBLE.

## 8. F — Simulation-first validation roadmap (staged, gated)

| Stage | Goal | Entry criteria | Acceptance gate |
|---|---|---|---|
| G0 | Interface/schema tests, no simulator | Adapter contract v0.1 frozen; episode schema fixtures | Contract round-trip + negative-path tests pass offline |
| G1 | Go2-in-Isaac sensor/locomotion smoke | vln_isaac51 environment untouched; Go2 asset bundle v0.2 loaded | RGB/depth/IMU/pose streams stamped and fresh; bounded command acknowledged; stop within the declared window |
| G2 | Model inference on recorded observations | Artifact contract satisfied; recorded observation set | Replayed actions match recorded actions within declared tolerance; latency budget met |
| G3 | Closed-loop VLN in Isaac, reproducible episodes | G1+G2; scene license approval; deterministic seeds | N reproducible episodes with identical episode hashes and metric outputs across two runs |
| G4 | Regression / failure injection / cancel / stale-observation / watchdog | G3 | Hazard matrix results recorded; stale data and cancel semantics verified; watchdog stops motion |
| G5 | Hardware-adapter implementation + offline/mock validation | G4 | Contract conformance tests pass against a mock Go2; no real motion |
| G6 | Real-Go2 deployment gate | Separate safety plan + explicit authorization | Independent review; no inference of authorization from this roadmap |

Dependency order: G0/G2 proceed independently; **G1–G4 reuse the existing
benchmark-side production runtime** — the registry-built hash-verified
`Go2VelocityPolicyBridge` (`require_qualified=True`) plus
`P1IsaacRuntimeAdapter`, as wired in main `ef5b5db` and exercised by the B1
development runs — inside the ±0.5 envelope. **Dimos-VLN integration on
this side, official (B2) evaluation and physical validation are not
claimed.** The historical P1-04B non-claims are history, not the current
state. No kinematic/flash mode is the default Go2 motion backend; if one is
used for pure interface tests it must be explicitly labelled and never
counted as a navigation result. Dataset download (any subset) requires the
license sign-off in §9 first.

## 9. G — License and data governance matrix

Verified 2026-12-02 via repository files and the Hugging Face API; **nothing
was downloaded**.

| Asset | License / terms | Evidence | Status |
|---|---|---|---|
| VLNVerse code (`vlnverse_emr`) | MIT | `LICENSE` (MIT, "Copyright (c) V3ALab"); README:320 | OK for code reuse with attribution |
| VLNVerse scenes + dataset | **CC BY-NC-SA 4.0** (research use, attribution, no commercial) | README:320 | **Restricted**: research-only; share-alike applies to derivatives; do not redistribute modified scenes |
| VLNVerse HF datasets (`Eyz/VLNVerse_scene`, `Eyz/VLNVerse_data`, `Eyz/SceneSummary`, `Eyz/SceneMeta`) | HF API returns **no license metadata** (`cardData.license` absent) | HF API query 2026-12-02 | **UNKNOWN**: treat as restricted until the authors confirm; no download before sign-off |
| InternUtopia code | MIT | `InternUtopia/LICENSE` (MIT, Intern Robotics, Shanghai AI Laboratory) | OK for code reuse with attribution |
| InternRobotics/Embodiments (H1 USD + policy) | Apache-2.0 | HF API 2026-12-02 | OK with attribution; note: H1 asset only, not used for Go2 |
| InternRobotics/GRScenes | CC BY-NC-SA 4.0 | HF API 2026-07-24 record | Research-only; not needed for the recommended path |
| Demo `IAmGoodNavigator` | No LICENSE file in the pinned tree; `download.sh` pulls `demo_scene.zip` from a Dropbox link (terms unknown) | pinned tree inspection | **UNKNOWN**: do not use its downloaded scenes as assets |
| R2R preprocessed vocab/data (external dependency) | R2R/MP3D lineage terms (separate agreement) | VLNVerse `docs/data_preparation.md` lists it as external | **UNKNOWN**: verify before use; not required for Go2 adaptation |
| GloVe 6B 50d | Stanford NLP research terms | `docs/data_preparation.md` | **UNKNOWN**: verify; only needed for GloVe-vocab baselines |
| Go2 URDF/asset source (`unitree_ros`) | Per `vln_benchmark` `assets/robots/unitree_go2/source/LICENSE` (recorded provenance `ccfc6fd8...`) | local baseline repo | Verify before redistribution |

**Proposed minimum smoke-test subset, pending rights-holder approval:**
one kujiale scene USD directory (the baseline's own example download names
`kujiale_0157.tar` in `download.sh`) plus one episode JSON from
`Eyz/VLNVerse_data`; store outside the repo under a scratch root; record
SHA-256 of every downloaded file in a manifest; no commercial use; no
redistribution. **No download is performed in this task.**

## 10. Compatibility matrix (versions and APIs)

| Layer | VLNVerse baseline | Existing Go2 baseline | Compatibility verdict |
|---|---|---|---|
| Isaac Sim | 4.5.0 (documented, README:60) | 5.1.0 pip (`vln_isaac51`) | **Migrate cautiously**: do not share processes/envs |
| Isaac Lab | "Orbit utilities" (README:156) | 2.3.2 | Unknown equivalence; the Go2 side is the maintained one |
| Python | 3.10 (README:70-75) | 3.11.16 | Separate envs required |
| PyTorch | 2.5.1+cu118 (README:60) | 2.7.0+cu128 | Separate envs required |
| Robot | H1 (19 joints, `h1_loco_jit_policy.pt`) | Go2 (12 joints, asset v0.2) | **Incompatible embodiment** |
| Camera | 256×256 RGBA+depth | 1280×720 fisheye (equidistant) | **Needs declared preprocessing/mount definition** |
| Action space | Discrete 0-3 (0.25 m / 15°, 50 steps) | Bounded velocity (Go2 locomotion) | Adapter translation required |
| Go2 velocity controller | — (H1 locomotion only) | `go2.velocity_policy` v0.1 `simulation_validated` (±0.5 m/s / ±0.5 rad/s); `go2.mature_rl_policy` v0.1 yaw-FAIL | Qualified only in simulation and inside the envelope; bridge manifest/hash gates enforced |
| Episode schema | instruction/start/reference_path/geodesic | vln_benchmark Episode v0.2 (different schema) | **Convertible**; align in G0 |
| Observation schema | flat dict (rgb/depth/instruction_tokens/…) | v0.2 typed contract (DenseBuffer/SampleStamp) | Adapter maps; v0.2 is the stronger contract |
| Metrics | NE/OSR/SPL/nDTW, success 3.0 m | not yet formalized in the Go2 runtime | Reimplement VLNVerse formulas; validate parity |
| Transport | HTTP agent server (base64/pickle) | Dimos zenoh/LCM streams + MCP | Keep processes separate; no pickle over public interfaces |

## 11. Open questions (explicit, unresolved)

1. **InternUtopia pin**: the baseline's `pip install internutopia` is
   unpinned (README:77). We conservatively pin **2.2.1** by PyPI history; the
   authors must confirm the intended version (Q1).
2. **Scene licensing**: HF dataset cards expose no license; the README says
   CC BY-NC-SA 4.0. Written confirmation from the authors is needed before
   any scene download (Q2).
3. **Dimos-VLN integration**: benchmark-side production integration and
   development runs exist (B1); what is the acceptance gate and sign-off
   for wiring the Dimos-VLN runtime to the Isaac Go2 connection/adapter on
   this side, reusing the existing benchmark runtime rather than rebuilding
   it? (Q3)
4. **Camera bridge**: what exact preprocessing maps the Go2 fisheye stream
   to the VLN model's expected pinhole-like input, and does the reference
   path/viewpoint distribution remain valid? (Q4)
5. **Success radius**: is `success_distance = 3.0 m` meaningful for a
   quadruped with a different footprint/camera? Needs an empirical
   calibration decision (Q5).
6. **Pose conventions**: confirm `start_rotation` component order and the
   Go2 base-frame convention before cross-stack pose transfer (Q6).
7. **Metric parity**: floating-point parity of NE/OSR/SPL/nDTW between an
   isolated 4.5 reference run and our 5.1 implementation — tolerance and
   adjudication procedure (Q7).
8. **Model artifact provenance**: which externally trained artifacts may be
   used, under which licenses, and with which preprocessing contracts? (Q8)

## 12. Evidence index

| Claim | Evidence |
|---|---|
| VLNVerse pins | `vlnverse_emr@d444c0412ac50583b0162f690edc0ce1b2aa8639`; branch/commit via GitHub API |
| Isaac Sim 4.5 / torch 2.5.1 | `vlnverse_emr@d444c04` README.md:48,60,62; `InternUtopia@b0a9520` README.md:69 |
| Unpinned internutopia | `vlnverse_emr@d444c04` README.md:77; requirements files contain no pin; PyPI JSON: 2.2.1 (2025-09-04); tag `v2.2.1` = `b0a9520...` |
| H1 coupling | `vlnverse/evaluator/vln_pe_evaluator.py:34-39,144,160`; `vlnverse/evaluator/utils/eval.py:5,26`; `configs/robots/h1.py` (only robot) |
| InternUtopia version branches | `InternUtopia@b0a9520 internutopia/core/runner.py:490-501` |
| 4.x/5.x namespace mix | `vlnverse/evaluator/utils/common.py:291` (`omni.isaac.core.utils.rotations`); `vln_eval_task.py:81` (`isaacsim.core.utils.stage`) |
| Discrete action convention | `configs/controllers/discrete_controller.py:6-9`; `controllers/discrete_controller.py:38-62` |
| Metrics / success | `metrics/vln_pe_metrics.py:116-117`; `configs/evaluator/default_config.py:68` |
| Episode schema | `vlnverse/evaluator/utils/eval.py:34-35`; `vln_eval_task.py` observation assembly |
| Data sizes / external deps | `vlnverse_emr@d444c04 docs/data_preparation.md` |
| Licenses | vlnverse `LICENSE`; README:320; InternUtopia `LICENSE`; HF API queries 2026-12-02 |
| Existing Go2 baseline | `vln_benchmark` main @ `ef5b5db`; `configs/environments/isaac_v1.json`; `docs/project/SIMULATION_ENVIRONMENT_CANDIDATES.md`; `assets/robots/unitree_go2/config/asset_manifest.json` (asset v0.2); `docs/specs/observation_action_spec.md` (v0.2) |
| S1 controller qualification | `docs/research/go2_p1_04b_qualification_results.md` @ `49289bc…` (branch `task/P1-03-go2-velocity-control`); manifest `configs/controllers/go2_velocity_policy_v0_1.json` @ main `ef5b5db`; bridge `src/vln_benchmark/adapters/simulators/isaac/go2_velocity_policy.py`; local artifact check 2026-12-02 (stale Run-15 hash recorded in §4.1) |
| Benchmark-side production integration | `src/vln_benchmark/product/registry.py:439-480`; `product/run.py:440-467`; `docs/audit/B1_FINAL_ACCEPTANCE.md` rows 3,5–7,10 @ main `ef5b5db` (real Isaac development runs, `benchmark_official=false`) |
| Mature controller failure | `docs/research/p1_mature_controller_qualification.md` @ main `ef5b5db` (A–F yaw FAIL; manifest stays `not_validated`) |
| Environment | conda env `vln_isaac51`: Python 3.11.16, isaacsim 5.1.0.0, isaaclab 2.3.2, torch 2.7.0+cu128 |
| Dimos-VLN runtime | `dimos/navigation/experimental/active_vln/skill.py`, `stream_vln/skill.py`, `vln_task.py`, `vln_execution_adapter.py`; `dimos/agents/agent.py`; `dimos/agents/mcp/constants.py`; `dimos/robot/unitree/go2/connection.py`; `dimos/simulation/habitat/connection.py` |
| Policy stop ≠ success | PROJECT_STATE known-issue #2; PR #12 record (LIVE-DEMO-20261201) |
