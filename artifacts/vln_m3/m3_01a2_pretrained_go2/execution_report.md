# M3-01A2 execution report — pretrained Go2 policy provisioning

- **Task ID**: M3-01A2-PRETRAINED-GO2-PROVISIONING (Issue #19)
- **Branch**: `task/m3-01a2-pretrained-go2-provisioning`
- **Base**: `main` @ `3ef7de046cf973b99950942e85254af368943d9f`
- **Implementation SHA**: `3377529859d55d8236b195c4fd70bf7fcd05128b`
- **Head SHA (report convention)**: `3377529859d55d8236b195c4fd70bf7fcd05128b`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

The operator-selected NVIDIA Isaac Lab 2.3.2 RSL-RL PPO checkpoint for
`Isaac-Velocity-Flat-Unitree-Go2-v0` is provisioned and offline-verified.
License review now distinguishes the BSD-3-Clause framework from the
proprietary NVIDIA Isaac Sim Additional Materials terms for the checkpoint/
asset (no redistribution assumed), and pinned hashes are checked before load
with a fixed-seed multi-input equivalence test:
source URL/headers, size, ETag/MD5 and SHA-256 are recorded; the file is an
rsl_rl training checkpoint (iter 299), so the actor was rebuilt and exported
to a deployable TorchScript policy with Isaac Lab's official exporter (no
training, no optimizer use, no Kit import). Offline inference on 48-dim
observations produces finite, deterministic 12-dim actions. The matching
Isaac Lab 2.3.2 deployment configuration is archived.

No Isaac Sim/Kit launch, simulation step, policy rollout, training or
fine-tuning occurred. M3-01C remains separately authorized and NOT_RUN.

## Artifact identity

| Item | Value |
|---|---|
| Source | `…/Assets/Isaac/5.1/Isaac/IsaacLab/PretrainedCheckpoints/rsl_rl/Isaac-Velocity-Flat-Unitree-Go2-v0/checkpoint.pt` |
| HTTP / size | 200 OK, 983,322 bytes |
| ETag MD5 | `50f9fe1f7ae965ab3e7dc975156f3adb` (matches local MD5) |
| Checkpoint SHA-256 | `47ccb2046ec3064257997f879c62d64217b937713c30d827883b2c2f40c50439` |
| Exported policy | `…/exported/policy.pt`, 174,356 bytes |
| Exported SHA-256 | `2a41b2ca75ac0ce93a3a97d79d7f5b0b058194f89bbad14e37b1386fd31a6cda` |
| Local path | `/home/zjf/.local/share/dimos/models/isaac_go2/isaac_velocity_flat_unitree_go2_rsl_rl/` |

Publisher: **NVIDIA Isaac Lab, not Unitree official**. License: Isaac Lab
LICENSE is SPDX BSD-3-Clause with an additional "see README.md" note; the
checkpoint is hosted on NVIDIA's public asset storage and used under operator
approval.

## Deployment configuration (archived)

- Task `Isaac-Velocity-Flat-Unitree-Go2-v0`, `UnitreeGo2FlatEnvCfg`,
  `UnitreeGo2FlatPPORunnerCfg`.
- 48-dim observation order: `base_lin_vel`(3), `base_ang_vel`(3),
  `projected_gravity`(3), `velocity_commands`(3), `joint_pos`(12),
  `joint_vel`(12), `actions`(12); `height_scan` removed on flat.
- Action: `JointPositionAction`, `scale=0.25`, `use_default_offset=True`;
  defaults hip ±0.1, FL/FR thigh 0.8, RL/RR thigh 1.0, calf −1.5; stiffness
  25.0, damping 0.5, effort 23.5, velocity 30.0.
- Control: `sim.dt=0.005`, `decimation=4` → 0.02 s / 50 Hz.
- Training command ranges ±1.0; Dimos keeps its conservative ±0.5
  single-axis software cap.

## Test results (real executions)

| Check | Command | Result | Log |
|---|---|---|---|
| download + integrity | `curl` + `sha256sum`/`md5sum` vs S3 ETag | PASS | `logs/download_verify.log`, `logs/checkpoint.headers.txt` |
| format inspection | `torch.jit.load` (fails as expected) then `torch.load` | PASS: rsl_rl training dict, iter 299 | `logs/inspect_checkpoint.log`, `logs/inspect_state_dict.log` |
| official export | `tools/export_policy.py` via `export_policy_as_jit` | PASS: 48→12, max diff vs actor 0.0 | `logs/export_policy.log` |
| offline inference smoke | `tools/smoke_policy.py` | PASS: finite/deterministic for zeros/ones/random/uniform | `logs/smoke_policy.log` |
| pre-load verification + equivalence | `tools/verify_policy.py` (pinned SHA before load; exporter SHA; fixed-seed 1/64/256 batches) | PASS: max diff 0.0, finite, no re-export | `logs/verify_policy.log` |
| config archive | copied Isaac Lab 2.3.2 files + SHA256SUMS + `effective_config.json` | PASS | `config/` |

## Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| C1 | baseline verified; isolated branch/worktree | PASS | main `3ef7de0`; `dimos_ws-m3-01a2` |
| C2 | exact artifact downloaded; size and SHA-256 recorded | PASS | provisioning.json; download_verify.log |
| C3 | license/provenance recorded; framework vs asset terms distinguished; not Unitree official; no redistribution assumed | PASS | config/isaaclab_v2.3.2_README.md, config/isaacsim_5.1_additional_materials_license.txt, config/isaaclab_LICENSE.txt; doc §2 |
| C4 | format identified; pinned hashes checked before load; fixed-seed equivalence; official export retained | PASS | verify_policy.log; export_policy.log; smoke_policy.log |
| C5 | deployment config identity archived; resolved joint order deferred to C01 | PASS | config/effective_config.json + SHA256SUMS.txt |
| C6 | provisioning path/re-fetch recorded; no training; no benchmark dependency | PASS | doc §5; provisioning.json |
| C7 | evidence complete; scope restrictions respected | PASS | this report + logs/hashes |
| C8 | M3-01C handoff updated; live gate separately authorized | PASS (handoff) / NOT_RUN (live) | doc §6 |

## Known issues / live gaps

- The artifact is NVIDIA-published, not Unitree official; it is used under
  explicit operator approval.
- The published checkpoint is a training checkpoint; the deployable policy is
  the official-exporter TorchScript `policy.pt` produced here (no training).
- Exact joint ordering/defaults must be confirmed from the Go2 USD/articulation
  inside Isaac at M3-01C; the archived config gives the name patterns and
  values.
- No simulation rollout was performed in A2 (offline inference only). Live Kit
  launch, policy rollout, stop/settling measurement and any physical claim
  remain NOT_RUN (M3-01C, separate authorization).

## Scope compliance

No Kit/Isaac launch, no simulation step, no training/fine-tuning, no dataset
download, no real-robot access, no V2, no RLinf, no vln_benchmark changes, no
default-path changes, PR #11/#12 untouched, no branch deletion, no merge.
