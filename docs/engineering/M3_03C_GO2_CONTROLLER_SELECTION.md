# M3-03C — Go2 motion controller independent validation and selection

- Status: **CONFIG AUDIT COMPLETE / OFFICIAL UNITREE GO2 WEIGHTS NOT FOUND /
  THREE-GROUP LIVE MATRIX NOT RUN**.
- VLN M3-03 results remain frozen at
  `708129a291225195f2596483a278020e79ef0580`; no navigation trial is being
  continued and no ActiveVLN call is part of this task.
- No real robot, no PPO training/modification, no replacement of the default
  hardware path, no RLinf, V2, or merge.
- The operator's simulation-run authorization is still required before any
  A/B/C live case. The matrix and resource envelope below are frozen for that
  approval.

## 1. Frozen controller identity

The current controller is **not** a Unitree factory controller. It is an
NVIDIA-published Isaac Lab checkpoint:

| Item | Value |
|---|---|
| Task | `Isaac-Velocity-Flat-Unitree-Go2-v0` |
| Publisher | NVIDIA Isaac Lab (not Unitree official) |
| Training checkpoint | `checkpoint.pt`, rsl_rl, iter 299 |
| Checkpoint SHA-256 | `47ccb2046ec3064257997f879c62d64217b937713c30d827883b2c2f40c50439` |
| Deployable policy | official-exporter TorchScript `policy.pt` |
| Policy SHA-256 | `2a41b2ca75ac0ce93a3a97d79d7f5b0b058194f89bbad14e37b1386fd31a6cda` |
| Actor | 48 → 128 → 128 → 128 → 12, ELU, deterministic mean |
| Actor normalization | none |
| Environment | Isaac Sim 5.1.0.0, Isaac Lab 2.3.2, Torch 2.7.0+cu128, rsl_rl 3.0.1 |

Source: `artifacts/vln_m3/m3_01a2_pretrained_go2/provisioning.json`,
`logs/export_policy.log`, `logs/inspect_state_dict.log`.

## 2. Full actor observation and deployment comparison

The checkpoint was trained with `UnitreeGo2FlatEnvCfg`; the DimOS server uses
`UnitreeGo2FlatEnvCfg_PLAY` only to disable observation corruption and the
random pushing event. The server then overrides resets, terminations and the
command generator. The actor observation itself is the same task definition.

The actual runtime joint order recorded by the server is:

```
FL_hip, FR_hip, RL_hip, RR_hip,
FL_thigh, FR_thigh, RL_thigh, RR_thigh,
FL_calf, FR_calf, RL_calf, RR_calf
```

This matches the Isaac Lab `UNITREE_GO2_CFG` articulation order, not the
Unitree SDK order (which is interleaved per leg).

The full policy input is 48 values, in this exact concatenation order:

| # | Term | Dim | Meaning in the current NVIDIA task | Scale / clip |
|---:|---|---:|---|---|
| 1 | `base_lin_vel` | 3 | base linear velocity, body frame | 1.0 / none |
| 2 | `base_ang_vel` | 3 | base angular velocity, body frame | 1.0 / none |
| 3 | `projected_gravity` | 3 | gravity direction projected into body frame | 1.0 / none |
| 4 | `velocity_commands` | 3 | commanded `(vx, vy, yaw_rate)`, base frame | 1.0 / none |
| 5 | `joint_pos` | 12 | joint position relative to default pose | 1.0 / none |
| 6 | `joint_vel` | 12 | joint velocity relative to zero | 1.0 / none |
| 7 | `actions` | 12 | previous raw action (`last_action`) | 1.0 / none |

`ObservationManager.compute()` is what the Native Backend feeds to the policy;
it does not assemble a hand-picked 3-value command vector. The PLAY config
sets `enable_corruption=False`; training had noise enabled, so deployment is
noise-free, which is the normal deterministic-evaluation choice.

### 2.1 Configuration matrix

| Item | NVIDIA training (`UnitreeGo2FlatEnvCfg`) | DimOS Isaac server / Native Backend | Match? |
|---|---|---|---|
| Robot asset | `…/Robots/Unitree/Go2/go2.usd` | verified local copy of the same pinned USD layers, byte-identical hashes | yes |
| Joint order | Isaac Lab articulation order | same 12 names/order recorded in `server_record.json` | yes |
| Default pose | L hip +0.1, R hip −0.1, front thigh 0.8, rear thigh 1.0, calf −1.5 | same | yes |
| Actor obs | 48, order above | 48, same order; full vector now recorded as `policy_observation` | yes |
| Obs scales / normalization | all terms 1.0; no normalizer module | `observation_manager.compute()` output, no normalizer | yes |
| Action | `JointPositionAction`, all joints, scale 0.25, default offset | same env action manager | yes |
| Previous action | `last_action` term | same | yes |
| PD | stiffness 25, damping 0.5 | same `UNITREE_GO2_CFG` actuator | yes |
| Effort / velocity limits | 23.5 N·m / 30 rad/s | same | yes |
| Physics dt | 0.005 s | same | yes |
| Control decimation | 4 | same | yes |
| Policy rate | 50 Hz (200 Hz physics) | server loop `sim_rate_hz=50`, `tick_s=0.02`; actual rate recorded, not assumed | nominally yes; measure B |
| Command resampling | 10 s | disabled `(1e9, 1e9)` for external control | intentional override |
| Standing envs | `rel_standing_envs=0.02` | 0.0 | intentional override |
| Heading command | `heading_command=True`, `rel_heading_envs=1.0`, stiffness 0.5 | disabled; direct yaw command written to `vel_command_b` | intentional override; policy still sees a legal yaw command |
| Episode length | 20 s | `1e6` s | deployment override |
| Base-contact termination | enabled | disabled | deployment override; not an observation change |
| Reset pose | random x/y/yaw | fixed zero | deployment override |
| Push event | 5–10 s intervals | disabled by PLAY | deterministic evaluation |
| Friction randomization | robot startup static 0.8 / dynamic 0.6; terrain 1.0 | same PLAY startup event and terrain material | yes |
| Contact sensor | history 3, `sim.dt` update | same | yes |
| Camera | none in training | added child camera on `base/front_camera` | no expected physics effect; must be measured |
| Scene | flat plane | flat plane plus walls/boxes for the VLN room | not training-identical; collision tests must stay in open space |

The four "intentional override" rows are deployment choices, not evidence of a
missing observation term. In particular, the training command generator used
heading-derived yaw rates, while DimOS writes a direct yaw rate. Both produce a
legal `velocity_commands` value in the training range, but this is a
distribution difference and is explicitly part of the B-group test.

### 2.2 What is still only statically verified

- The full 48-value vector was not previously recorded; the backend now records
  `policy_observation` and `policy_observation_dim` per step (additive
  telemetry, no control change).
- No A/B run has yet compared the actual 48-value vector between native Isaac
  Lab and the Native Backend. That is a required B-group deliverable.
- The server's actual wall/sim policy rate must be measured, not inferred from
  `sim_rate_hz`. The existing step records contain sim/wall/monotonic clocks.

## 3. Unitree official controller survey

Read-only GitHub API tree/commit inspection on 2026-12-06 (no repository was
modified, no weight was executed):

| Repository | Tree inspected | Go2 training/config | Ready Go2 weights? |
|---|---|---|---|
| `unitreerobotics/unitree_rl_lab` | `4960b84732b0c2ec593dccbfe963fda1bcd7b1e3` | `source/.../go2/velocity_env_cfg.py`; deploy `go2/config/config.yaml` points to `../../../logs/rsl_rl/unitree_go2_velocity` | **No.** No `policy.onnx`/TorchScript in tree; no release asset |
| `unitreerobotics/unitree_rl_gym` | `276801e46c5d433564f24658bac64f254b7d2d4b` | Go2 URDF + legged_gym config | **No.** `deploy/pre_train/` has only `g1`, `h1`, `h1_2` `motion.pt` |
| `unitreerobotics/unitree_rl_mjlab` | `f954f6e28d214153a340e43e475853cbcc16df88` | Go2 MuJoCo config; deploy `go2/config/policy/velocity/v0/params/deploy.yaml` | **No.** `policy_dir` contains only `deploy.yaml`; README requires a user-supplied `policy.onnx` |
| `unitreerobotics/unitree_sim_isaaclab` | `bd3c1c4ec20128c6f8de85f74e8fbe05307aea12` | simulator examples | **No Go2 policy found** |

GitHub Releases for the three RL repositories are empty. Hugging Face could
not be reached from this workstation (connection timeout/refused), so no
official HF artifact is claimed.

**Do not conflate a repository that supports Go2 training with a repository
that ships Go2 weights.** The official repositories provide training/deploy
code, not a ready Go2 policy.

### 3.1 Official interfaces are not interchangeable

| Item | NVIDIA current | Unitree `unitree_rl_lab` | Unitree `unitree_rl_mjlab` deploy |
|---|---|---|---|
| Actor dim | 48 | 45 (no `base_lin_vel`; ang_vel ×0.2, joint_vel ×0.05) | 47 (includes 2 gait-phase values; no `base_lin_vel`) |
| Default pose | 0.1/−0.1, 0.8/1.0, −1.5 | same as NVIDIA | −0.1/0.1, 0.9, −1.8, permuted joint map |
| PD | 25 / 0.5 | 25 / 0.5, friction 0.01 | 20/1 (hip, thigh), 40/2 (calf) |
| Action scale | 0.25 | 0.25 | 0.25 |
| Joint order | Isaac Lab groups | SDK interleaved order | explicit `joint_ids_map` |

A Unitree policy cannot be dropped into the current 48-dim backend, and the
current NVIDIA checkpoint cannot be used with the Unitree 45/47-dim deployment
config. Any replacement must use its own observation, joint order, default
pose and PD configuration.

### 3.2 Existing DimOS MuJoCo Go2 path

`dimos/dimos/simulation/mujoco/mujoco_process.py` maps
`unitree_go2` to `unitree_go1` and loads
`data/mujoco_sim/unitree_go1_policy.onnx`
(SHA-256 `386cde6a1eac679e2f2a313ade2b395d9f26905b151ee3b019c2c4163d49b6f2`)
through `Go1OnnxController`. Its observation order is
`linvel, gyro, gravity, joint_angles, joint_velocities, last_action, command`,
which is not the Isaac Lab Go2 order. This path is a Go1-based MuJoCo demo,
not a verified Go2 controller, and it is **not** a C-group candidate.

### 3.3 Other ready-made candidate (operator approval required)

`Helpforce-AI/policy-crosscheck` publishes Apache-2.0 Go2 ONNX policies trained
with the Isaac Lab 2.3.2 flat-velocity task:

| Candidate | Value |
|---|---|
| Policy | `policies/helpforce_go2_v2.onnx` |
| SHA-256 | `c895c8f1f37ff568bfe7a14c010ef4980dccf02f75d08a8ce3ade95e3dd92dfb` |
| Input / output | `obs` 48 → `actions` 12 |
| Interface | same NVIDIA Isaac Lab 48-value order, action scale 0.25, PD 25/0.5, 50 Hz |
| Author-reported validation | MuJoCo/Genesis crosscheck; core and stress protocol; **not** DimOS, not Isaac Lab live here, not physical |
| License | Apache-2.0 |
| Status in this task | **candidate only; not executed; not selected** |

This is not Unitree official. It is the only candidate found whose actor
interface matches the current 48-dim deployment without mixing weights and
observations. It may be used as group C only if the operator explicitly
approves a third-party policy and its provenance.

## 4. Frozen three-group matrix (requires operator authorization)

The harness is
`artifacts/vln_m3/m3_03c_go2_controller/tools/controller_compare.py`.
It does not call ActiveVLN and does not use the navigation PD controller.

Groups:

- **A**: current TorchScript checkpoint in a native Isaac Lab
  `UnitreeGo2FlatEnvCfg_PLAY` environment (no DimOS backend).
- **B**: current TorchScript checkpoint through the existing
  `IsaacGo2ServerCore`/`IsaacGo2Server` + `IsaacGo2Connection` path (which
  uses `NativeIsaacBackend`), with fixed command writes and the existing
  TTL/watchdog/lease/generation authority.
- **C**: the operator-approved ONNX policy (currently the Helpforce v2
  candidate) in the same native environment.

Ten frozen fixed-command cases per A/B group, plus two A2 native-heading
cases:

| # | Case | Command |
|---:|---|---|
| 1 | `forward_0.25` | `vx=+0.25` for 5 s |
| 2–3 | `yaw_left/right_0.15` | `wz=±0.15` for 5 s |
| 4–5 | `yaw_left/right_0.25` | `wz=±0.25` for 5 s |
| 6–7 | `yaw_left/right_0.50` | `wz=±0.50` for 5 s |
| 8 | `combined_fwd_yaw` | `vx=+0.25`, `wz=+0.25` for 5 s |
| 9 | `stop_restart_turn` | forward 1.0 s → zero 1.0 s → yaw +0.25 for 1.5 s → zero 1.5 s |
| 10 | `stop_restart_forward` | forward 1.5 s → zero 1.0 s → forward 2.5 s |
| A2-1 | `heading_left_90` | native heading target +90°, `vx=vy=0`, max 10 s |
| A2-2 | `heading_right_90` | native heading target −90°, `vx=vy=0`, max 10 s |

A1/B cases run sequentially in one environment with a 1.0 s zero-command
settle before each case; no per-case reset is used.  A2 builds a heading-mode
environment and tests the native `UniformVelocityCommand` heading controller;
it does not use the DimOS micro-action executor.

Frozen resource envelope:

- A1 10 + B 10 fixed cases × 5.0 s = 100 s command sim time.
- A2 2 heading cases × ≤10.0 s = ≤20 s command sim time.
- Total command sim time = **≤120 s**; 1.0 s zero settle per case.
- One Isaac App per group; one GPU; groups run sequentially.
- Independent wall timeout: 90 s per case; 45 min hard cap per group; A/B
  overall wall budget ≤90 min.
- Startup: one attempt per group plus one infra-only retry before the first
  case; a failed attempt is preserved, never overwritten.
- No concurrent Isaac server, no ActiveVLN service, no existing GPU service
  disturbance; GPU selection is checked immediately before launch.
- The command matrix, case count, sim duration and timeouts are frozen before
  the first case; no case is deleted or retried to obtain a preferred result.

Required recordings per step: target `(vx,vy,wz)`, measured body velocity,
cumulative distance, cumulative yaw, height/roll/pitch, base/foot contact,
joint positions/velocities, raw policy actions, full 48-value actor
observation, sim/wall/monotonic clocks, and case wall timeout.

## 5. Decision rule

1. If A is stable at all commands, the current NVIDIA checkpoint is adequate;
   fix B's deployment differences (command generator, scene, wall rate) and
   re-run B. Do not replace the weights.
2. If A fails the same yaw cases, the current checkpoint is the limiting
   factor; test C with its own complete interface. A replacement is allowed
   only with its matching observation/joint/PD configuration.
3. If A is stable but B fails, inspect the full `policy_observation` equality,
   command-term timing and actual policy rate before changing any weight.
4. If C uses a different observation/joint/PD definition, it must be wired as a
   separate controller; never mix its weights with the current backend's
   48-dim/current default pose/PD.
5. No replacement of the default real-robot path and no PPO training.

Proposed acceptance for the eventual controller (operator to freeze before
run; not yet claimed): stable forward 25/75 cm, left/right in-place 15/45/90°,
continuous turns, stop/restart, and a basic combined action, with no fall, no
base contact, no sustained stall, correct direction, and bounded translation
during in-place turns. Numeric tolerances will be frozen in the approval
record before the first case.

### 3.4 C-group static candidate check (no model loaded)

| Candidate | Evidence | Interface | In-place yaw evidence | Ranking |
|---|---|---|---|---|
| C1 Helpforce Go2 v2 | `policies/helpforce_go2_v2.onnx`, SHA-256 `c895c8f1…92dfb`; HV-2026-0002 | 48→12, standard Isaac Lab flat interface | **No**; certificate covers forward walking, payload, friction, pushes, latency/noise; no turn case | 1 |
| C2 `tatsuya-ogawa/IsaacSim_pretrained_models` `unitree_go2_flat` | commit `0af4c8bf…`; `policy.pt` 175,468 B, SHA-256 `25a3f4b2…26d3b`; different from current `2a41b2ca…`; `env.yaml` is the same 48-dim flat task/config | 48→12; default pose/PD/action scale/heading config match the current task | No validation report; playback video only; independent artifact is a different export, training provenance not proven | 2 |
| C3 `wty-yy/unitree_cpp_deploy` | commit `4f71bf3d…` (branch `go2`); five ONNX policies, e.g. 6,441,082 B, Git blob `df2c21da…`; deploy YAML | history length 5/10, not 48; explicit `joint_ids_map`; default pose 0.1/0.8/−1.5; requires its own adapter | Real-robot forward/backward/stair/slope demos; no in-place yaw validation; yaw range ±2/3 rad/s in config only | 3 |

No candidate was loaded or executed. C2's `policy.pt` was downloaded only to hash it
(not loaded); its ONNX external-data files were not loaded. C3's ONNX files were
not downloaded; existence/size/blob identity come from the GitHub API.

## 6. Current blockers

- Operator has not authorized the A/B/C simulation matrix or GPU/session
  window.
- C requires explicit approval of a third-party policy (or a decision to skip
  C), because no Unitree-official ready Go2 weights were found.
- The frozen harness has been syntax/lint checked and its 250-step case
  expansion tested offline, but it has **not** been run in Isaac.
- A1/A2 main results are now available: native fixed-yaw and native heading
  both stall in place at about 28–30°; see `M3_03C_RUN_REPORT.md`.
- B did not produce a performance case: the existing server/backend/protocol
  reached arm but the sim thread stopped before the first case; the external
  server scene setup also stalled.  B remains an infrastructure result, not a
  controller result.
- No controller selection is made yet; C1/C2/C3 are static candidates only.
- A/B collect 22 cases total (A1 10 + A2 2 + B 10); C remains static only.
- A/B use one environment per group and sequential cases; the same case
  sequence and zero settle are used for both groups.  This avoids a hidden
  per-case reset difference and preserves the same policy state transition.