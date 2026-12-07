# M3-04E1 — Collision & Action Chunk Forensics

- Task: `M3-04E1-COLLISION-CHUNK-FORENSICS`
- Baseline commit: `13004920e61f7509ace04ce7cc2c1b51213529de`
- Branch: `task/m3-04e1-collision-chunk-forensics`
- Mode: **offline, CPU-only**; 0 model requests, 0 vLLM launches, 0 Isaac
  Sim GPU renders, 0 motion trials
- Original M3-04E evidence: read-only; its SHA256 manifest is unchanged
- Final status: **OFFLINE_FORENSICS_COMPLETE**
- No production executor, collision threshold, footprint, prompt, model,
  PPO, default path or safety gate was changed
- PR merge authorization: **NOT AUTHORIZED**

## 1. Executive summary

The M3-04E second chunk was blocked at the left turn because the configured
full footprint intersects the **bedding mesh in `bedroom_730`**, not a door
frame:

- Blocked check: `turn left 15°` at `(1.661644, 2.111144)`, yaw
  `177.4597° → 178.4597°`, reason `occupied_footprint`.
- Triggering map cell: row 380, col 389, world `(2.010, 2.310)` m,
  local footprint coordinate `(-0.3429, -0.2081)` m.
- The cell and all 10 cells in the 15° swept footprint are attributed to
  `/Root/Meshes/bedroom_730/bedding_0000/Meshes/bedding_0000/mesh_0001/SM_Clutter_0006_Part_0000_282`
  (bed bbox x `1.858–3.611`, y `2.296–3.981`, z `0.120–0.582` m).
- The offline USD rebuild reproduces the runtime 568×539 @ 0.02 m
  occupancy map **byte-for-byte** (SHA256 `43509710c0c793b48a8c32bc23479cf7e9b93cf3c3e5e032f5b4ea4d4a96bac0`).
- A 0.01° continuous yaw sweep blocks from 0.70° through 15°; the 1°
  planner check is not a sampling artifact.
- The 0.01 m margin makes the first block earlier (0.70° vs 2.36° without
  margin), but the 15° turn still blocks without margin and with a
  hypothetical narrower 0.31 m width (11.51°). The **0.70 m length /
  0.35 m rear half-length is the deciding dimension**. A hypothetical
  0.60 m length clears the 15° turn.
- `MAP_RASTERIZATION_ERROR`, `FRAME_TRANSFORM_ERROR` and
  `SWEEP_SAMPLING_ERROR` are **not supported**. The primary classification
  is **TRUE_GEOMETRIC_COLLISION**, with **FOOTPRINT_INFLATION** confirmed
  as a contributing factor. Actual physical Go2 leg clearance remains
  **UNKNOWN**.

The current chunk executor is **atomic by design**: its pre-plan checks all
reference poses and returns BLOCKED without executing any primitive. In
`chunk_02` the planner already contained a clear forward-25 cm prefix and
an observation node at `(1.661644, 2.111144, 175.4597°)`, but the atomic
executor executed 0 of 3 primitives. This is safe but conservative; a
prefix-safe design is specified and tested offline, but **not implemented**
and not wired into production.

The model decision difference is **not proven to be a visual-domain
failure**. The actual R1 response
`move forward 25cm, turn right 15 degrees, move forward 75cm` matches stored
generation 122; the stored final trace (generation 713) R1 is
`move forward 75cm, move forward 25cm, turn right 15 degrees`. The resulting
R2 states differ by about **0.196 m in y**, so the actual R2 is not the same
state as the stored final-trace R2. History/state divergence (H3) is the
leading explanation. The local render bytes differ from the stored image
bytes and the bed is behind/right, outside the forward camera, so H1
(visual domain) is likely contributing but not isolated. No prompt,
action-space or inference change is justified by this single episode.

## 2. Evidence baseline and reproducibility

- Baseline commit: `13004920e61f7509ace04ce7cc2c1b51213529de`
- Original evidence directory:
  `artifacts/vln_m3/m3_04e_task30_closed_loop/`
- SHA256 manifest: `ORIGINAL_EVIDENCE_SHA256.json`
  - 100 files, 6,621,079 bytes
  - combined SHA256 `fe28f4889e6261c9cf6146bc2434cf9170e412852655ed0698185a247a6b8b65`
  - the actual M3-04E worktree and the committed snapshot matched with
    0 missing / 0 mismatched files at analysis start
  - re-verified unchanged at the end of this task
- All new artifacts are under
  `artifacts/vln_m3/m3_04e1_forensics/`; the original evidence directory was
  never written.
- Reproducible tools:
  - `tools/forensics_common.py`
  - `tools/usd_attribute.py` (pxr only; no AppLauncher/Kit/CUDA)
  - `tools/analyze_collision.py`
  - `tools/analyze_chunk.py`
  - `tools/analyze_observation.py`
  - `tools/prefix_safe_design.py` (design-only)

## 3. Work package A — Collision map root cause

### A1. Geometry, footprint and coordinate verification

| Item | Value / finding |
|---|---|
| Runtime map | 568×539, origin `(-5.78, -5.30)`, resolution 0.02 m |
| Obstacle / support | 60,249 / 177,104 pixels |
| Footprint | `(-0.35, 0.35, -0.20, 0.20)` m (0.70 × 0.40), centered at base origin |
| Margin | 0.01 m |
| Height obstacle band | 0.06–0.55 m |
| Blocked check | action index 1, `turn left 15°`, position `(1.661644, 2.111144)`, yaw `177.4597° → 178.4597°` |
| Blocking cell | row 380, col 389; world `(2.010, 2.310)`; local `(-0.3429, -0.2081)` |
| Actual blocker | bedding mesh in `bedroom_730`; bbox x `1.858–3.611`, y `2.296–3.981`, z `0.120–0.582` |
| Swept cells | 10 cells, **all** attributed to the same bedding mesh |
| Forward corridor at blocked x | free y interval `1.64–2.30` m = 0.66 m; inflated footprint width 0.42 m; nominal clearance 0.24 m; footprint fits |
| Door frame? | **No.** The blocked cell is not a door jamb. The bed edge is the blocker; the forward corridor/doorway is separate and the 25 cm forward prefix was clear. |

The cell is 7.1 mm inside the nominal x half-length and 8.1 mm outside the
nominal y half-width; the 0.01 m margin includes it. The bed bbox contains
the cell in all three axes, and the support grid has no
`unknown_or_no_floor` cell in the blocked footprint.

The M3-04E report's “doorway” wording is corrected here: the blocked
geometry is the bed edge in `bedroom_730`, not a door frame. The premise
“door opening is too narrow” is **not supported** by the evidence. At the
blocked x, the real map's free y interval is 0.66 m, while the inflated
footprint width is 0.42 m; the footprint fits with 0.24 m nominal
clearance. The collision is the rear sweep into the bed, not the opening
width.

The actual leg-level Go2 collision envelope is not present in the M3-04E
evidence. The `go2_sim` asset in the local data cache is an LFS pointer,
not a materialized robot model, and no physical contact test was performed.
The configured reference footprint is therefore the operative safety
geometry; the physical leg clearance is **UNKNOWN**.

### A2. Reconstructed collision

- The first primitive (`forward 25cm`) is clear: the `collision_checks` for
  action index 0 all have `reason: null`.
- The blocked check is a **rotation sweep** at fixed position, not a
  translation collision. The footprint at `177.4597°` is clear; the
  0.01° continuous sweep first blocks at `178.1597°` (0.70° into the turn);
  the 1° planner check at `178.4597°` also blocks.
- The 10 swept occupied cells are all bedding:
  `(380,389)`, `(381,387)`, `(381,388)`, `(381,389)`, `(382,386)`,
  `(382,387)`, `(382,388)`, `(383,386)`, `(383,387)`, `(384,387)`.
- The offline USD rebuild uses the same height-clipping and rasterization
  algorithm: 1,343 meshes, 605,225 triangles, identical obstacle/support
  arrays and the same combined hash as the runtime map. There is no
  rasterization or frame-transform discrepancy.

### A3. Sensitivity

| Variant | First blocked yaw within the 15° turn | Outcome |
|---|---:|---|
| nominal 0.70×0.40, margin 0.01 | 0.70° | BLOCKED |
| nominal, margin 0.005 | 1.53° | BLOCKED |
| nominal, margin 0.00 | 2.36° | BLOCKED |
| hypothetical width 0.31, margin 0.01 | 11.51° | BLOCKED |
| hypothetical width 0.31, margin 0.00 | 13.71° | BLOCKED |
| hypothetical length 0.60, width 0.40, margin 0.01 | — | CLEAR |

The 0.31 m width is a **what-if sensitivity**, not a claim about the actual
Go2. The 0.01 m margin and the 0.40 m width advance the onset but do not
change the 15° outcome. The rear half-length is the deciding dimension.
No threshold, margin or footprint was changed in this task.

### A4. Classification

| Code | Status | Evidence |
|---|---|---|
| `TRUE_GEOMETRIC_COLLISION` | **CONFIRMED** | Real bedding mesh inside the inflated footprint; continuous 0.70–15° block; bed bbox contains the cell |
| `FOOTPRINT_INFLATION` | **CONFIRMED_CONTRIBUTING** | 0.01 m margin advances 0.70° vs 2.36°; width sensitivity; length is deciding |
| `MAP_RASTERIZATION_ERROR` | **CONFIRMED_ABSENT** | Offline rebuild hash exact |
| `FRAME_TRANSFORM_ERROR` | **CONFIRMED_ABSENT** | Cell world/local coordinates consistent; no support gap |
| `SWEEP_SAMPLING_ERROR` | **CONFIRMED_ABSENT** | 0.01° continuous sweep blocks through 15° |
| `UNKNOWN_INSUFFICIENT_EVIDENCE` | **UNKNOWN** | Actual physical Go2 leg-level clearance / contact not available |

Figures:

- `figures/collision_scene.png` — real occupancy map, bed bbox, footprints,
  blocked cells, executed path.
- `figures/blocked_cells_zoom.png` — 10 swept cells and the three footprint
  orientations.
- `figures/collision_sensitivity.png` — margin/width/length sensitivity.
- `figures/pose_divergence.png` — gen-713 vs gen-122/actual R2 states.

Machine-readable result: `COLLISION_ROOT_CAUSE.json`; supporting USD
attribution: `usd_attribution.json`.

## 4. Work package B — Action chunk execution

### B1. Current mechanism

Code references:

- `ActionChunkCompiler` / `compile`: `flash_motion.py:210/213`
- `TrajectoryPlanner` / `plan`: `flash_motion.py:399/405`
- `FlashReferenceExecutor` / `execute`: `flash_motion.py:553/568`
- `FlashReferenceChunkExecutor` / `execute`: `flash_motion.py:763/771`
- atomic plan rejection: `flash_motion.py:784-789`
- per-action loop: `flash_motion.py:790-820`
- `PhysicalTrajectoryExecutor`: `flash_motion.py:823`
- `TrajectoryTracker`: `flash_motion.py:489`

The current pre-plan is all-or-nothing. `TrajectoryPlanner.plan` sweeps every
reference pose; on the first failure it sets `blocked_reason` and stops.
`FlashReferenceChunkExecutor.execute` returns BLOCKED without calling the
per-primitive executor. In `chunk_02`:

- raw actions: forward 25 cm, turn left 15°, forward 25 cm (3 preserved)
- status: BLOCKED, reason `occupied_footprint`
- `actual_poses`: `[]`
- `action_results`: `[]`
- `plan.observation_nodes`: `[(1.661644, 2.111144, 175.4597°)]`
- `plan.final_pose`: `(1.661644, 2.111144, 177.4597°)` — includes 2° of the
  blocked turn, which a prefix-safe executor must **not** execute; only
  complete primitives are legal.

If the pre-plan is clear, `FlashReferenceExecutor.execute` re-checks each
primitive at its current pose, sets the reference pose, and requires a new
non-empty capture. A later per-action failure returns PARTIAL/BLOCKED; later
actions are not executed. STOP is an explicit action; actions after STOP are
SKIPPED. Reference execution never claims physical rest.

### B2. Current atomic vs prefix-safe

| Dimension | Current atomic | Prefix-safe (design) |
|---|---|---|
| Collision safety | Safe: no motion if any primitive blocks | Must keep per-primitive checks and stop; no action after BLOCKED |
| Executable prefix utilization | 0/3 in `chunk_02` | Would execute 1/3: forward 25 cm clear; turn BLOCKED; following forward NOT_EXECUTED |
| Failure recovery | Episode terminates at BLOCKED | Stop, re-observe, return actual prefix + blocked action for a new model decision |
| Action history integrity | Raw actions preserved; `actual_poses=[]`; no per-action results | Executed prefix, blocked action, not-executed suffix, reason all preserved |
| Failure state ownership | `result.final_pose=start`; `plan.final_pose` includes a partial-turn prefix | `final_pose=last executed`; stop state; `rest_observed=false` unless measured |
| Model contract | No post-block observation | New observation and blocked event must be represented; the task30 prompt has no blocked token |

### B3. Prefix-safe design and boundaries

The design-only state machine is `tools/prefix_safe_design.py`; it is not
imported by any production executor. Proposed sequence:

1. For each primitive: freshness check (map generation + observation
   generation), then independent collision check at the current pose.
2. If clear: execute the complete primitive, capture a new observation,
   record the measured/updated pose, continue.
3. If blocked: stop; do not execute the blocked primitive or any later
   primitive; preserve the raw chunk, executed prefix, blocked action and
   not-executed suffix; capture the stopped observation.
4. Re-observe and return the actual prefix + blocked action for the next
   model decision. This is a new decision, not a split of the old chunk.
5. STOP: explicit; `rest_observed` only from a measured-rest signal.
6. Stale map/observation, unchanged capture after motion, over-budget, or
   an ACK-only execution: abort/stop; never treat ACK or a stop request as
   completion/rest.

For the M3-04E chunk, the design would execute the forward 25 cm to
`(1.661644, 2.111144, 175.4597°)`, capture the observation node, then block
the turn left 15° and not execute the following forward 25 cm. The blocked
turn remains blocked at that pose; the model would need to choose forward or
another action from the new image. This is **possible but not proven** to
advance the task; the bed remains behind/right and outside the forward
camera.

Safety invariants, risks and the test plan are in
`CHUNK_EXECUTION_ANALYSIS.json`. No production executor, default mode,
threshold or footprint was changed. Production changes: **NONE**.

## 5. Work package C — Observation / policy parity

### C1. Actual images and stored comparison

Actual images (local Isaac 5.1, 256×256, PNG):

| Image | SHA256 | Size | Mean RGB |
|---|---|---|---|
| Round 1 `obs_000.png` | `49f81ffb830609ed0a49b662f5f1d508e7fa354088755ac7ac02cbdee088517a` | 256×256 | 151.4, 144.6, 136.7 |
| Round 2 `obs_001.png` | `2ee26c5627adda5143ae4de2ebcf82915878dc817d709195fa0eaaff8dd69d06` | 256×256 | 132.0, 125.9, 118.5 |
| Blocked view `blocked_02.png` | `dc4b9ed0d57f15ae23f122961cba306d7b3778fb9d3dfed2fc914729457ab97b` | 256×256 | 132.3, 126.2, 118.8 |

The request images are exactly the saved observation PNGs:

- request 1 image = `obs_000`;
- request 2 image 0 = `obs_000`;
- request 2 image 1 = `obs_001`.

Stored reference image bytes are **not available locally** (only SHA256 and
metadata). The stored SHA256 values
`425a7d90…` (turn 1 / turn 2 first image) and `5c83080d…` (turn 2 second
image) differ from the actual local images. Therefore:

- image count/order/size/grid: **consistent**;
- image bytes: **different**;
- pixel-level visual-domain parity: **UNAVAILABLE**, not proven different
  in geometry.

`figures/rgb_rounds.png` shows the two actual rounds and the blocked view.
The bed is behind/right and is **not visible** in the forward camera; the
left turn is an instruction-following choice whose rear clearance the
camera cannot validate.

Camera / scene context:

| Item | Actual | Stored |
|---|---|---|
| Image size | 256×256 PNG | 256×256; raw bytes not stored |
| Vision grid | [1,18,18] per image | [1,18,18] per image |
| Focal / aperture | 18 mm / 36 mm (HFOV 90°) | UNAVAILABLE |
| Camera height | 1.25 m | UNAVAILABLE |
| Local camera quat WXYZ | (0.5, 0.5, -0.5, -0.5) | UNAVAILABLE |
| Base start pose | `(2.904351, 2.077371, 0.0)`, WXYZ `(-0.091152,0,0,0.995837)` | episode start pose (same) |
| Blocker relative position | bed bbox x `1.858–3.611`, y `2.296–3.981`, z `0.120–0.582`; blocked cell world `(2.010,2.310)` | no raw scene image |

The forward observations show the doorway/corridor ahead. The bed contacted
by the left turn is behind/right of the robot and outside the forward
camera; the blocked cell is not a door frame. Exact stored
camera intrinsics/extrinsics/encoding cannot be recovered from the trace and
are marked UNAVAILABLE.

### C2. Inference contract

| Dimension | Status | Evidence |
|---|---|---|
| Model weights | CONSISTENT | converted SHA256 `cf169fc0…` matches the expected manifest |
| Tokenizer/processor | CONSISTENT by manifest + token counts | local tokenizer/processor/chat-template hashes recorded; source-file byte parity unavailable |
| System prompt | CONSISTENT | exact fork `SYSTEM_PROMPT_NO_THINK['r2r']` |
| task30 user prompt | CONSISTENT | exact `init_observation_template`/`action_template` + no_think_no_tag format prompt |
| Chat-template effect | CONSISTENT by token counts | stored eval `apply_chat_template=false` at the dataset layer; effective expanded token counts match |
| Image count/order | CONSISTENT | 1 then 2 images; stored turn 2 history `[0,1]`, image_count 2 |
| Image size/grid | CONSISTENT | 256×256; actual and stored grid `[1,18,18]`; 81 vision tokens/image |
| Sampling | CONSISTENT for greedy | temperature 0.0, top_p 1.0, max 64; stored do_sample=false, top_k=-1, repetition_penalty 1.0 |
| Engine backend | DIFFERENT, RECORDED | actual vLLM 0.33.0; stored eval backend `sglang`; greedy argmax expected stable but engine numerics are not byte-identical |
| History/action | CONSISTENT with gen 122; DIFFERENT from gen 713 | actual R1 = gen-122 R1; gen-713 R1 differs; R2 state differs by ~0.196 m y |

Prompt token validation:

- engine tokens: 245 (turn 1), 366 (turn 2), matching the stored trace;
- expanded tokens: 325 (turn 1), 526 (turn 2), matching the stored trace;
- the service usage reports exactly 325/526 prompt tokens.

### C3. Decision-difference hypotheses

| ID | Hypothesis | Judgment | Confidence |
|---|---|---|---|
| H1 | Local Isaac render visual domain differs | LIKELY_CONTRIBUTING_NOT_ISOLATED | MEDIUM |
| H2 | Round-2 view/pose differs from final trace | POSE_DIFFERENCE_CONFIRMED; RENDERER_PARITY_UNKNOWN | HIGH for pose; UNKNOWN for renderer |
| H3 | History/action divergence explains the difference | **PRIMARY_EXPLANATION_LIKELY** | HIGH |
| H4 | vLLM vs SGLang inference/sampling difference | POSSIBLE_LOW_CONFIDENCE; NOT_SUPPORTED_AS_PRIMARY | LOW |
| H5 | Model multimodal stochasticity | UNTESTED (one greedy episode) | UNKNOWN |
| H6 | Action execution semantics mismatch | NOT_SUPPORTED; chunk-1 end matches gen 122 | CONFIRMED_ABSENT |

Key state comparison:

- actual / gen-122 first-chunk end: `(1.910859, 2.091354)`;
- stored final-trace (gen 713) first-chunk end: `(1.920969, 1.895826)`;
- Δy ≈ **0.196 m**; the actual R2 is at a different pose relative to the bed
  and doorway.
- Actual R2 response: `move forward 25cm, turn left 15 degrees, move forward
  25cm`; the left turn hits the bed edge behind/right.

This is **not** evidence of model generalization failure and does not
justify immediate prompt/action-space/inference changes.

## 6. Work package D — Root-cause decision

| Question | Answer |
|---|---|
| D1. Reasonable safety interception? | **YES** under the configured reference footprint; true bed-edge collision; margin contributes; actual physical Go2 UNKNOWN |
| D2. Unnecessary whole-chunk rejection? | The atomic rejection is **safe but conservative**; `chunk_02` had a clear 25 cm prefix and observation node that were discarded. Not a correctness bug. |
| D3. Would prefix-safe advance? | **POSSIBLE BUT NOT PROVEN**; would execute 25 cm, stop at the blocked turn, re-observe; needs a new model decision and a blocked-event contract |
| D4. Is the early left turn caused by visual differences? | **NOT PROVEN**; H3 history/state divergence is leading (actual R1 = gen 122 ≠ gen 713; Δy 0.196 m); H1 likely contributing but not isolated |
| D5. Change prompt/inference/action space now? | **NO immediate change**; current evidence does not support it |
| D6. More full navigation now? | **NOT YET**; first do a controlled same-state replay and prefix-safe design validation |

Priority order:

1. **P1 (done):** keep the collision evidence and safety footprint unchanged.
2. **P2:** implement prefix-safe execution behind a flag in a separate
   authorized task, using the state machine/tests here.
3. **P3:** controlled apples-to-apples replay with the stored final-trace R1
   / same R2 state, plus a same-image/history repeat; requires a new model
   budget.
4. **P4:** visual-domain parity using stored raw reference images or an
   evaluator render at the same poses.
5. **P5:** full navigation only after P2–P4.

Do not relax the margin/footprint, change the prompt/action space, or start
multiple unproven modifications.

Decision record: `ROOT_CAUSE_DECISION.json`.

## 7. Tests and resource usage

CPU-only tests:

- Forensics suite: **14 passed** (`tests/pytest_forensics.log`)
- pxr/USD rebuild suite: **1 passed** (`tests/pytest_usd.log`), run in the
  Isaac Python environment with pxr only, no AppLauncher/Kit/CUDA

Commands:

```
# general forensics (DimOS venv)
cd /home/zjf/workspace/dimos_ws-m3-04e1
PYTHONPATH=dimos:artifacts/vln_m3/m3_04e1_forensics/tools \
  dimos/.venv/bin/python -m pytest \
  artifacts/vln_m3/m3_04e1_forensics/tests/test_forensics.py -q

# USD rebuild (Isaac env, CPU only; PXRDIR and LD_LIBRARY_PATH as documented)
PYTHONPATH="$PXRDIR:dimos:tools" \
  /home/zjf/miniforge3/envs/vln_isaac51/bin/python -m pytest \
  artifacts/vln_m3/m3_04e1_forensics/tests/test_usd_rebuild.py -q
```

Coverage includes: real map origin/resolution/hash; blocked cell and prim
attribution; continuous sweep and sensitivity; bed bbox containment; current
atomic executor behavior; safe-prefix feasibility; prefix-safe state machine
(blocked prefix, stale map/observation, unchanged capture, STOP/rest, budget);
request-image alignment; prompt token counts; parity matrix; evidence hash
manifest.

Resource usage:

| Resource | Usage |
|---|---:|
| Model requests | **0** |
| vLLM launches | **0** |
| Isaac Sim GPU renders | **0** |
| GPU motion trials | **0** |
| CPU-only analysis | YES |
| Original evidence modified | **NO** |

## 8. Limitations

- The actual leg-level Go2 collision envelope and physical contact are not in
  the M3-04E evidence; physical clearance is UNKNOWN.
- Stored VLNVerse raw reference images are absent; only SHA256 and metadata
  are available, so same-pose pixel parity is UNAVAILABLE.
- Only one episode and one greedy R1/R2 sequence exist; no repeated-image
  determinism test and no logit comparison between vLLM and SGLang.
- The local Isaac renderer/HDR is not the evaluator renderer; image bytes
  differ, but geometry/pose consistency is supported by the matching
  gen-122 chunk-1 end pose.
- The prefix-safe design is design-only; it is not a production change and
  its task-progress benefit is not proven.

## 9. Deliverables

- `M3_04E1_REPORT.md` — this report
- `COLLISION_ROOT_CAUSE.json` — map/footprint/frame/cell/prim/root-cause
- `CHUNK_EXECUTION_ANALYSIS.json` — current state machine, comparison,
  prefix-safe design, invariants, risks, tests
- `OBSERVATION_PARITY.json` — image/prompt/history/model/inference parity and
  hypothesis matrix
- `ROOT_CAUSE_DECISION.json` — D1–D6 answers, evidence levels, priorities
- `usd_attribution.json` — offline USD rebuild and per-cell prim attribution
- `ORIGINAL_EVIDENCE_SHA256.json` — immutable M3-04E evidence manifest
- `M3_04E1_STATUS.json` — machine-readable final status
- `RESOURCE_USAGE.json` — zero-model/zero-GPU resource record
- `figures/` — collision scene, zoom, sensitivity, pose divergence, RGB rounds
- `tools/` — reproducible offline analysis scripts
- `tests/` — CPU-only tests and logs

## 10. Final declarations

| Declaration | Value |
|---|---|
| Real Robot Connection | **NOT_PERFORMED** |
| Real Robot Motion | **NOT_PERFORMED** |
| Model Training | **NOT_PERFORMED** |
| PPO Modification | **NOT_PERFORMED** |
| Existing 8003 Service | **UNCHANGED** |
| Default Policy Path | **UNCHANGED** |
| V2 | **OFF** |
| PR Merge | **NOT_AUTHORIZED** |

No model request, vLLM/Isaac GPU run, threshold change, footprint change or
production executor change was made in M3-04E1.