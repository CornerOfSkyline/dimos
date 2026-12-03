# M3-01A2 — Pretrained Go2 policy provisioning (NVIDIA Isaac Lab Flat)

- **Task**: M3-01A2-PRETRAINED-GO2-PROVISIONING (Issue #19)
- **Base**: `main` @ `3ef7de046cf973b99950942e85254af368943d9f`
- **Selected model**: NVIDIA Isaac Lab 2.3.2 RSL-RL PPO
  `Isaac-Velocity-Flat-Unitree-Go2-v0` checkpoint
- **Publisher**: NVIDIA Isaac Lab — **not Unitree official**
- **Status**: provisioned and offline-verified; **no Kit/Isaac launch, no
  training, no live simulation** (M3-01C remains separately authorized)

## 1. Source verification

| Item | Value |
|---|---|
| URL | `https://omniverse-content-production.s3-us-west-2.amazonaws.com/Assets/Isaac/5.1/Isaac/IsaacLab/PretrainedCheckpoints/rsl_rl/Isaac-Velocity-Flat-Unitree-Go2-v0/checkpoint.pt` |
| HTTP | 200 OK, AmazonS3 |
| Last-Modified | Tue, 14 Oct 2025 19:50:00 GMT |
| Content-Length | 983,322 bytes |
| S3 ETag (MD5) | `50f9fe1f7ae965ab3e7dc975156f3adb` |
| Local MD5 | `50f9fe1f7ae965ab3e7dc975156f3adb` (matches the ETag) |
| SHA-256 | `47ccb2046ec3064257997f879c62d64217b937713c30d827883b2c2f40c50439` |
| Local path | `/home/zjf/.local/share/dimos/models/isaac_go2/isaac_velocity_flat_unitree_go2_rsl_rl/checkpoint.pt` |

The SHA-256 is recorded locally (no upstream SHA-256 is published); the
MD5/ETag match provides an independent integrity/provenance check for the
single-part S3 object. Headers are archived in
`artifacts/vln_m3/m3_01a2_pretrained_go2/logs/checkpoint.headers.txt`.

## 2. License and provenance

- **Framework**: Isaac Lab v2.3.2 is **BSD-3-Clause** (pinned README license
  section archived as `config/isaaclab_v2.3.2_README.md`; `isaaclab_mimic` is
  Apache-2.0 but is not used here). The source-file license text is archived
  as `config/isaaclab_LICENSE.txt`.
- **Checkpoint/asset rights**: the checkpoint is hosted on NVIDIA's public
  Isaac asset storage and is governed by the **NVIDIA Isaac Sim Additional
  Software and Materials License** (proprietary; limited, non-exclusive,
  revocable, non-transferable, non-sublicensable; use with NVIDIA GPUs).
  The page is archived as
  `config/isaacsim_5.1_additional_materials_license.txt`. The framework BSD
  license does **not** grant redistribution rights for the checkpoint.
- **No redistribution**: this project uses the checkpoint internally for
  simulation on NVIDIA GPUs; it does not redistribute or sublicense it. If a
  future use requires redistribution outside the NVIDIA grant, that is a
  blocker requiring separate rights-holder approval.
- The artifact is **NVIDIA-published, not Unitree official**; it is not
  labelled Unitree official anywhere in this task. Operator approval for
  downloading and using it was given on 2026-12-03.

## 3. Format and official export

The published file is an **rsl_rl training checkpoint dict**
(`model_state_dict`, `optimizer_state_dict`, `iter`, `infos`; `iter=299`),
not a TorchScript policy. A deployable policy was produced with Isaac Lab's
official exporter (`isaaclab_rl.rsl_rl.exporter.export_policy_as_jit`, loaded
by file path so no Kit/Isaac app import occurs), rebuilding the actor from
the state dict only (no optimizer use, no training):

| Item | Value |
|---|---|
| Exported policy | `…/exported/policy.pt` |
| Size | 174,356 bytes |
| SHA-256 | `2a41b2ca75ac0ce93a3a97d79d7f5b0b058194f89bbad14e37b1386fd31a6cda` |
| Architecture | actor MLP 48 → 128 → 128 → 128 → 12, ELU, no observation normalization |
| Inference output | deterministic actor mean (TorchScript) |

Pre-load verification (`logs/verify_policy.log`): the exact checkpoint and
exported-policy SHA-256 values are checked **before** `torch.load(...,
weights_only=True)` / `torch.jit.load`, and the exporter SHA-256 is checked
against the archived official exporter. Fixed-seed multi-input batches
(zeros/ones/randn-1/randn-64/uniform-256, all 48-dim) produce finite
1×12/64×12/256×12 outputs with max difference 0.0 versus the reconstructed
actor. The existing artifact is retained; no re-export was performed.
The earlier smoke (`logs/smoke_policy.log`) remains as finite/determinism
evidence only (not cross-actor equivalence). No Kit, GPU rendering or
simulation rollout was started.

## 4. Matching deployment configuration (Isaac Lab 2.3.2)

Archived from the installed environment in
`artifacts/vln_m3/m3_01a2_pretrained_go2/config/` (hashes in
`SHA256SUMS.txt`):

- Task: `Isaac-Velocity-Flat-Unitree-Go2-v0` (+ Play variant);
  env cfg `UnitreeGo2FlatEnvCfg`; agent cfg `UnitreeGo2FlatPPORunnerCfg`.
- Control: `sim.dt = 0.005 s`, `decimation = 4` → **0.02 s / 50 Hz** policy
  period.
- Observation (order preserved, 48 dims on flat): `base_lin_vel` (3),
  `base_ang_vel` (3), `projected_gravity` (3), `velocity_commands` (3),
  `joint_pos` (12), `joint_vel` (12), `actions` (12). `height_scan` is
  removed on the flat task.
- Actions: `JointPositionAction`, `joint_names=[".*"]`, `scale=0.25`,
  `use_default_offset=True`. Default pose (Go2 cfg): hip ±0.1,
  FL/FR thigh 0.8, RL/RR thigh 1.0, calf −1.5. Actuators: stiffness 25.0,
  damping 0.5, effort limit 23.5, velocity limit 30.0.
- Commands (training ranges): `lin_vel_x/y` ±1.0, `ang_vel_z` ±1.0. The Dimos
  single-axis ±0.5 cap remains an initial software cap, not a policy
  qualification.
- The `joint_names` regex is **not** a resolved joint order. The effective
  config identity is archived as `config/effective_config.json`; the actual
  ordered joint names/articulation order, the command-term override for
  external velocity control, the base/odometry frame, reset/termination/
  randomization settings and the camera mapping are explicitly deferred to
  the C01 live smoke. Reset/play uses the native Play config (observation
  corruption and pushing disabled).

## 5. Provisioning path and re-fetch

The checkpoint and exported policy live outside git (model bytes are not
committed):

```
MODEL=/home/zjf/.local/share/dimos/models/isaac_go2/isaac_velocity_flat_unitree_go2_rsl_rl
curl -sSL --fail -o "$MODEL/checkpoint.pt" "<source URL above>"
/home/zjf/miniforge3/envs/vln_isaac51/bin/python \
  artifacts/vln_m3/m3_01a2_pretrained_go2/tools/export_policy.py \
  --checkpoint "$MODEL/checkpoint.pt" --out-dir "$MODEL/exported"
```

Re-provisioning must re-check the SHA-256 above and the ETag/MD5 match before
use. The machine-readable record is `provisioning.json`.

## 6. M3-01C handoff (live gate; NOT executed)

- `IsaacRuntimeBackend` (model-independent) loads the exported
  `policy.pt` inside the Isaac process; it builds the 48-dim observation in
  the documented order, applies joint targets
  `default_joint_pos + 0.25 * policy_output` at 50 Hz, and uses the native
  Isaac Lab Go2 Flat Play environment for reset/play behaviour.
- No vln_benchmark controller/runtime is involved; no training or
  fine-tuning; the policy's own deployment configuration is authoritative.
- Live Kit launch, policy rollout, stop/settling measurement and any physical
  claim remain **NOT_RUN** and require separate M3-01C authorization.

## 7. Scope compliance

No Kit/Isaac app launch, no simulation step, no training/fine-tuning, no
dataset download, no real-robot access, no V2, no RLinf, no vln_benchmark
changes, no default-path changes, PR #11/#12 untouched, no branch deletion,
no merge.

## 8. Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| C1 | baseline verified; isolated branch/worktree | PASS | main `3ef7de0`; worktree `dimos_ws-m3-01a2` |
| C2 | exact artifact downloaded; size and SHA-256 recorded | PASS | §1; `provisioning.json`; headers log |
| C3 | license/provenance recorded; framework vs asset terms distinguished; not Unitree official; no redistribution assumed | PASS | §2; `config/isaaclab_v2.3.2_README.md`, `config/isaacsim_5.1_additional_materials_license.txt`, `config/isaaclab_LICENSE.txt` |
| C4 | format identified; pinned hash checked before load; fixed-seed equivalence; official export retained | PASS | §3; `logs/verify_policy.log`, `logs/export_policy.log`, `logs/smoke_policy.log` |
| C5 | deployment config identity archived; resolved joint order deferred to C01 | PASS | §4; `config/effective_config.json` + `SHA256SUMS.txt` |
| C6 | provisioning path/re-fetch recorded; no training; no benchmark dependency | PASS | §5; `provisioning.json` flags |
| C7 | evidence complete; scope restrictions respected | PASS | report + logs/hashes |
| C8 | M3-01C handoff updated; live gate separately authorized | PASS (handoff) / NOT_RUN (live) | §6 |
