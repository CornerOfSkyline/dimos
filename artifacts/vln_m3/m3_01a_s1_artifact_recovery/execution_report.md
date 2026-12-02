# M3-01A execution report — S1 artifact recovery & environment preflight

- **Task ID**: M3-01A-S1-ARTIFACT-RECOVERY (Issue #15)
- **Branch**: `task/m3-01a-s1-artifact-recovery`
- **Base**: `main` @ `3ef7de046cf973b99950942e85254af368943d9f`（local == origin == API 核实）
- **Implementation SHA**: `b25fbc03fd78986c932f46ff09e813e3ca324ade`
- **Head SHA (report convention)**: 同上；尾部证据提交按 schema 豁免
- **Execution Status**: **BLOCKED**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

**A2 BLOCKED** — the exact qualified S1 exported policy
(`sha256 3a6cc065ee09d762bfa683903251965ba5bc37be59c7f6065731a74481206cf5`)
could not be located in any accessible authorized location; no substitute
model was used and no re-export was attempted. Everything else that can run
offline passed.

## Search summary (full detail: `search_log.md`)

| Location | Result |
|---|---|
| Local operator checkout | only stale Run-15 `policy.pt` (`eff2d30c…a5412`); `characterization.local.json` = Run-15-era FAIL; no `train/20261011_213856`; no S1 checkpoint |
| Local bounded filesystem (`/home/zjf`, `/data/zjf`, pruned) | no S1 artifact/checkpoint; no backup archive; empty Trash |
| Training host `180.97.68.228:46602`（可达，只读探测） | mature-locomotion checkout @ `625890bf`；stale `eff2d30c`；manifest `not_validated`；无 20261011 运行目录 |
| Training host `172.23.54.11`（历史 rsync 来源） | 不可达（ping 100% 丢失；SSH 连接超时） |

Stale artifact was **not** overwritten, renamed or deleted; no fabricated
recovery copy.

## Executed checks

| Check | Status | Evidence |
|---|---|---|
| Pinned vln_benchmark source imports; no torch/isaacsim/isaaclab/omni/pxr loaded | PASS | preflight.json `imports` |
| Manifest loads; controller `go2.velocity_policy` v0.1 | PASS | preflight.json `manifest` |
| Fingerprint `c8afa8cf…b94` matches; `require_qualified=True` admission passes | PASS | preflight.json |
| Exact artifact at expected path and hash-matching | **BLOCKED** | observed `eff2d30c…a5412` |
| Fail-closed: missing artifact refused | PASS | `policy artifact not found` |
| Fail-closed: stale artifact refused by SHA-256 | PASS | `SHA-256 mismatch (manifest 3a6cc065…, file eff2d30c…)` |
| Fail-closed: tampered fingerprint refused | PASS | `configuration_fingerprint does not match` |
| Go2 asset bundle v0.2 loads; cross-layer checks; generated-asset hashes recorded | PASS | `go2_base.usd` `0b734dbc…`; `go2_physics.usda` `1f466eb8…` |
| TorchScript 48→12 finite smoke (no Kit) | **NOT_RUN** | artifact absent; no substitute |

## Environment / storage preflight

| Item | Value |
|---|---|
| `vln_isaac51` | Python 3.11.16; isaacsim 5.1.0.0; isaaclab 2.3.2; torch 2.7.0+cu128; torchvision 0.22.0+cu128 |
| GPU | 2× RTX 4090 49,140 MiB, driver 580.178.04（只读查询） |
| Storage | `/` free 528.8 GB / 13.9 M free inodes；`/data` free 11.18 TB / 71,613 free inodes（记录） |
| Writable | `/tmp`、operator `artifacts/`、`vln_isaac51` env 均可写 |

## Acceptance matrix

| ID | Item | Status | Evidence |
|---|---|---|---|
| A1 | baseline local/remote verified; isolated branch | PASS | main `3ef7de0` 三方一致；独立 worktree |
| A2 | exact S1 policy recovered + SHA verified | **BLOCKED** | `search_log.md` |
| A3 | stale preserved; provenance recorded | PASS | stale hash recorded, untouched |
| A4 | manifest/fingerprint match; require_qualified admission | PASS | `preflight.json` |
| A5 | offline TorchScript smoke | **NOT_RUN** | blocked on A2 |
| A6 | asset v0.2 + environment preflight; capacity/inodes | PASS | `preflight.json` |
| A7 | machine-readable preflight + evidence manifest | PASS | preflight.json + logs |
| A8 | scope compliance（no training/sim/hardware/RLinf/fallback） | PASS | 见下 |

## Required operator actions

1. Provide the exact S1 exported artifact (SHA-256 `3a6cc065…cf5`) or access
   to the S1 training host / an authorized transfer.
2. Or authorize a re-export path — the source checkpoint `9ff4699a…c2af5c`
   is also missing locally and must be recovered first. No retrain/re-export
   was performed.

## Scope compliance

No tracked vln_benchmark changes；no environment upgrades/downgrades；no
simulator launch；no dataset/model downloads beyond the read-only checks；no
real-robot access；no RLinf；V2 OFF；PR #11/#12 untouched；no merges/deletions.
