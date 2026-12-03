# M3-02A — Existing VLN capability inventory and Isaac integration preflight

- **Task**: M3-02A (Issue #25, `[M3-02] VLN-to-Isaac closed-loop integration`)
- **Baseline**: `main` @ `461540377dbf28d8351a91a35f5b9413c49cb3ea` (PR #24 merge)
- **Branch**: `task/m3-02a-vln-capability-inventory`
- **Status**: REVIEW_READY (inventory only; merge NOT AUTHORIZED)
- **Scope**: source inventory, existing-resource verification and offline
  interface checks. **No model inference, no Isaac Sim run, no MuJoCo run,
  no service restart, no download, no training.**

Full evidence: `artifacts/vln_m3/m3_02a_vln_inventory/`.

## 1. What already exists (verified in main)

Dimos-VLN already contains a complete model-agnostic VLN execution stack:

- **Skills**: `active_vln` and `stream_vln` (`dimos/dimos/navigation/experimental/`),
  both `@skill(uses=[CAP_MOVEMENT], lifecycle="background")`, with
  `color_image`/`odom`/`global_costmap` inputs and a combined `tele_cmd_vel`
  output.
- **Lifecycle**: `VlnTaskRuntime` states/reasons (`CREATED/RUNNING/STOPPING/
  COMPLETED/FAILED/CANCELLED`; `POLICY_STOP`, `TURN_BUDGET_EXHAUSTED`,
  `USER_CANCELLED`, `POLICY_ERROR`, `SENSOR_UNAVAILABLE`, `EXECUTION_ERROR`).
- **Execution**: `VlnExecutionAdapter` (opt-in supervised mode, costmap
  pre-check, structured result) and `RecoverySupervisor` (advice-only
  budgets). Default is the legacy direct PD path.
- **Motion mux**: `MovementManager` (`tele_cmd_vel`, `nav_cmd_vel`,
  `clicked_point` → `cmd_vel`, `stop_movement`).
- **Agent/MCP/cockpit**: skills are exposed as tools; `unitree-go2-agentic-vln`
  and the cockpit blueprint exist but are composed on the real/MuJoCo Go2
  stack and on planner/mapper modules Isaac does not provide.
- **Isaac runtime** (accepted M3-01C-02): `IsaacGo2Connection` publishes
  body RGB / odom / TF / camera_info and accepts `cmd_vel` under arm/lease/
  freshness/terminal rules (`dimos.isaac_go2/0.3.1`).
- **Historical closed-loop evidence** (M0, MuJoCo): StreamVLN 4 episodes
  (8/8/4/5 turns, 17–21 s); ActiveVLN 3 episodes (33/50/6 turns,
  320/392/24.5 s); 45/45 unit tests; 6/6 basic actions; stop latency
  ~1.26–1.41 s end-to-end.

All other VLN task branches are merged into main. Five non-ancestor branches
are evidence/superseded/unmerged historical work (see `branch_inventory.txt`)
and are not prerequisites for M3-02.

## 2. Checkpoint verification (G0/G1)

| Model | HF revision | Weights | Environment | Service |
|---|---|---|---|---|
| ActiveVLN `Arvil/Qwen2.5-VL-3B_rl_r2r_4000` | `1609873…` | 4 shards, 16.28 GB; SHA-256 recorded | `activevln-serve`: torch 2.14.0, transformers 5.20.2, vLLM 0.33.0 | **running** :8003, model `activevln`, GPU1 41.5 GB |
| StreamVLN `mengwei0427/StreamVLN_Video_…_v1_3` | `f1f76c6…` | 4 shards, 16.07 GB; SHA-256 recorded | `streamvln-serve`: torch 2.7.1, transformers 4.40.0, flask, flash-attn | **not running**; code root `/tmp/StreamVLN` missing |

- **G0**: PASS — both checkpoints exist with pinned HF revisions and
  per-file SHA-256; ActiveVLN lineage is published (RL on R2R-4000 ← SFT
  R2R-EnvDrop ← Qwen2.5-VL-3B-Instruct).
- **G1**: PARTIAL — model/config/environment are pinned; the license item is
  not clean: ActiveVLN's base is `qwen-research` and its checkpoint repo
  declares no license; StreamVLN is CC BY-NC-SA 4.0 with a
  `tongyi-qianwen-research` base/tokenizer. Research use only; operator and
  reviewer must record this position before real inference.

## 3. Model selection recommendation

**First integration: ActiveVLN. Second candidate: StreamVLN.**

ActiveVLN is available now, has a stateless OpenAI-compatible contract, an
Apache-2.0 project code base, and a working vLLM service. StreamVLN is
faster historically but its code root must be restored at a pinned commit
(separate authorization) and it is non-commercial. Neither should be
redeveloped; both already have Dimos clients.

## 4. Interface seams (the actual integration work)

See `interface_gap_analysis.md` for evidence and line references. The five
seams are:

1. **Combined-axis PD command vs Isaac single-axis rule** (blocking). The
   shared `_pd_drive` publishes `vx` and `wz` in one `Twist`
   (`active_vln/skill.py:1181`); `IsaacGo2Connection.send_velocity` rejects
   combined axes (`connection.py:357`). A time-multiplexing motion bridge
   between MovementManager and the connection is recommended; changing the
   accepted Isaac contract or the shared PD driver is not.
2. **Arm/lease authority** (blocking). Nothing arms the connection or renews
   the 2 s lease; a run authorizer must do so, tied to the `CAP_MOVEMENT`
   hold with a fixed order and fail-closed tests.
3. **Navigation spec provider**. Both skills declare
   `NavigationInterfaceSpec` but use only `cancel_goal()`; a minimal honest
   provider (cancel supported, `set_goal` unsupported) is sufficient.
4. **Observation identity**. Sequence, sim time, capture and receipt times
   exist in the client core but are not published with the image; M3-02B
   must publish/bind them and reject stale/duplicate/mismatched frames.
5. **Stop lifecycle**. Skill zero + `cancel_goal` must map to the Isaac
   `cancel()` and `observed_rest`; `stop_movement` is currently not consumed
   by the connection. One stop path, no duplicates.

Feature-level gaps (not blockers for the first loop): no costmap (supervised
mode stays NO_DATA; legacy is default), no voxel/path producer (minimal
cockpit only), full agentic blueprint uses real-Go2/planner modules (new
minimal Isaac blueprint needed), and StreamVLN code root missing.

## 5. Minimal integration plan (M3-02B…E)

- **M3-02B** observation contract: publish observation metadata atomically
  with the image; bind model input ↔ pose ↔ action; stale/duplicate
  rejection; color assertion.
- **M3-02C** model adapter: one `VlnPolicyClient` boundary with ActiveVLN
  first (reuse `_parse_actions`, `_image_to_data_url`); StreamVLN later;
  checkpoint identity on every run; timeouts/invalid output → POLICY_ERROR.
- **M3-02D** skill/navigation integration: new minimal Isaac VLN blueprint,
  motion bridge (single-axis split), navigation-spec provider, run
  authority (CAP_MOVEMENT + arm/lease), one stop path. Offline tests first.
- **M3-02E** closed-loop evaluation: predeclared routes, one run per fresh
  Isaac session (terminal latch), per-cycle JSONL, success/latency/trajectory
  metrics, honest failure taxonomy.

Gate mapping (Issue #25): G0 PASS; G1 PARTIAL (license); G2–G7 NOT_STARTED;
G8 PASS for M3-02A. Real inference and the VLN motion closed loop remain
separately authorized.

## 6. Decisions requested from the reviewer/operator

1. Accept the license position for research use (or restrict the model).
2. Approve the time-multiplexing motion bridge as the resolution of the
   combined-axis gap.
3. Accept one VLN run per Isaac server session until a reset/rearm path is
   separately reviewed.
4. Approve the run-authorizer ownership of both motion gates (and, if
   needed, a bounded opt-in skill hook).
5. Authorize StreamVLN code-root restoration only if StreamVLN is pursued.

## 7. Scope compliance

No model inference, no Isaac/MuJoCo run, no service restart, no download,
no training/fine-tuning, no RLinf, no real robot, no V2, no merge, no branch
deletion, no PR #11/#12 changes, no collaboration-script or acceptance
changes.
