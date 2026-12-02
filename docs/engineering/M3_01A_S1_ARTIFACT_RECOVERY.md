# M3-01A — S1 controller artifact recovery and Isaac environment preflight

- **Task ID**: M3-01A-S1-ARTIFACT-RECOVERY (Issue #15)
- **Base**: `main` @ `3ef7de046cf973b99950942e85254af368943d9f` (local == origin == GitHub API)
- **Branch**: `task/m3-01a-s1-artifact-recovery`
- **Execution status**: **BLOCKED** — the exact qualified S1 exported artifact
  cannot be located in any accessible authorized location; per the task, no
  unqualified substitute was used and no re-export was attempted.
- **Merge authorization**: NOT AUTHORIZED (this is a blocked report for review)

## 1. What this task required

Restore the exact, already-qualified exported TorchScript S1 controller
(`go2.velocity_policy` v0.1, `simulation_validated`) and establish an
auditable offline deployment preflight on the existing Isaac Sim 5.1 /
Isaac Lab 2.3.2 environment. A2 is a hard gate: "recovered and SHA256
independently verified at destination; otherwise BLOCKED".

## 2. Artifact search (bounded, read-only)

Full command/path/hash detail: `artifacts/vln_m3/m3_01a_s1_artifact_recovery/search_log.md`.

- Local checkout: only the **stale Run-15** artifact
  `eff2d30c…a5412`; `characterization.local.json` records `qa_passed: false`
  (Run-15 era); no `train/20261011_213856` directory; no S1 checkpoint.
- Bounded filesystem search (`/home/zjf`, `/data/zjf`, pruned dirs):
  no S1 artifact, no S1 checkpoint, no backup archive.
- Previously used training host `180.97.68.228:46602` (reachable, read-only
  probe): mature-locomotion branch checkout @ `625890bf`, stale Run-15
  policy, `not_validated` manifest, no S1 run dirs.
- Previously used training host `172.23.54.11`: unreachable (ping loss,
  SSH connect timeout) — consistent with the S1 Gate-3 launch host being a
  training node not accessible from this workstation.
- Conclusion: **A2 BLOCKED** — the exact artifact
  `3a6cc065ee09d762bfa683903251965ba5bc37be59c7f6065731a74481206cf5`
  and checkpoint `9ff4699a…c2af5c` are not available locally; recovery needs
  operator-provided access/transfer, or separate authorization to re-export
  (checkpoint also missing).

**Stale preserved**: the local Run-15 `policy.pt` was not overwritten,
renamed or deleted; no recovery copy was fabricated.

## 3. Offline preflight (executed)

Preflight tool: `artifacts/vln_m3/m3_01a_s1_artifact_recovery/tools/m3_01a_preflight.py`
(pinned vln_benchmark source worktree at `ef5b5db`, operator checkout as
asset root; no torch/Isaac imports).

| Check | Status | Evidence |
|---|---|---|
| Pinned source imports; no torch/isaacsim/isaaclab/omni/pxr loaded | PASS | `preflight.json` `imports.forbidden_modules_loaded=[]` |
| Manifest `configs/controllers/go2_velocity_policy_v0_1.json` loads | PASS | controller `go2.velocity_policy` v0.1 |
| Configuration fingerprint matches `c8afa8cf…b94` | PASS | preflight `manifest.configuration_fingerprint` |
| `require_qualified=True` admission passes (no bypass) | PASS | preflight `manifest.qualified_admission.ok=true` |
| Exact artifact present at the repo-relative path and hash-matching | **BLOCKED** | observed stale `eff2d30c…a5412`; expected `3a6cc065…cf5` |
| Fail-closed: missing artifact refused | PASS | `policy artifact not found` error |
| Fail-closed: stale artifact refused by SHA-256 | PASS | `SHA-256 mismatch (manifest records 3a6cc065…, file hashes to eff2d30c…)` |
| Fail-closed: tampered manifest fingerprint refused | PASS | `configuration_fingerprint does not match` |
| Go2 asset bundle `go2_benchmark_asset` v0.2 loads; cross-layer checks | PASS | `go2_base.usd` `0b734dbc…`, `go2_physics.usda` `1f466eb8…`; layer profiles hashed |
| Offline TorchScript 48→12 finite smoke | **NOT_RUN** | artifact absent; no substitute allowed (would only run on the exact bytes) |

Environment identity (read-only `pip show` / `--version`):

| Item | Value |
|---|---|
| Isaac env | `/home/zjf/miniforge3/envs/vln_isaac51` — Python 3.11.16 |
| isaacsim / isaaclab | 5.1.0.0 / 2.3.2 |
| torch / torchvision | 2.7.0+cu128 / 0.22.0+cu128 |
| GPU | 2× NVIDIA GeForce RTX 4090 (49,140 MiB each), driver 580.178.04 |
| Storage | `/` free 528.8 GB (13.9 M free inodes); `/data` free 11.18 TB (71,613 free inodes — noted) |
| Writable paths | `/tmp`, operator `artifacts/`, `vln_isaac51` env — all writable |

Preflight JSON: `artifacts/vln_m3/m3_01a_s1_artifact_recovery/preflight.json`
(decision `BLOCKED`, per-check statuses and evidence).

## 4. Blockers and required operator actions

1. **Provide the exact S1 exported artifact** (SHA-256
   `3a6cc065ee09d762bfa683903251965ba5bc37be59c7f6065731a74481206cf5`) at the
   repo-relative path, or provide access to the S1 training host / an
   authorized transfer. The task will then re-run the SHA gate and the
   TorchScript smoke.
2. Alternatively, authorize a **re-export** path — noting the source
   checkpoint (`9ff4699a…c2af5c`) is also missing locally, so it must be
   recovered first; no retrain/re-export was performed.

No re-export, no retraining, no manifest modification, no unqualified
fallback, no simulator launch, no dataset/model download beyond these
read-only checks, no real-robot access.

## 5. Scope compliance

- No runtime code changes; no tracked vln_benchmark changes; no env
  upgrades/downgrades or driver changes; no simulator launch.
- PR #11/#12 untouched; no merges; no branch deletion; V2 OFF; no RLinf.
- ML artifacts/preflight helpers are task-scoped under the task evidence
  directory; the binary policy was not committed.

## 6. Next

M3-01C live Isaac validation remains blocked on M3-01A's artifact gate.
M3-01B proceeds independently (it does not depend on the S1 artifact).
