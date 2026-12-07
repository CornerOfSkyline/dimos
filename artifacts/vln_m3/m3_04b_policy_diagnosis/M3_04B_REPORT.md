# M3-04B — ActiveVLN inference consistency and cross-embodiment visual adaptation

- Task: M3-04B (continued on the M3-04A branch/PR #33)
- Branch: `task/m3-04a-vln-motion-adaptation`
- Base: `7b4cdf674aef11279ef57ea15581e4357e3b1007`
- Code head before this round: `de4fd6c03fb5040e6026e7630858dd766c1ebdd7`
- Official source: `arvillion/ActiveVLN` @
  `3a0c63b00e4f42c828cc74c3554afce17641da60`
- Status: **PARTIAL — A/B/C offline diagnosis complete; D not run (no
  revised GPU/model budget approved); E (official reference episodes) not
  run.**
- No model calls, no GPU render, no real robot, no PPO training, no
  controller search, no RLinf/V2, no merge.

## Status labels (required distinction)

| Label | Value |
|---|---|
| `INFERENCE_CONTRACT_PARITY` | **DIFFERENCES_FOUND** (image pipeline, token grid, prompt formatting, evaluation protocol; system prompt/history/sampling otherwise match) |
| `CAMERA_RENDER_VALIDATED` | **PASS_OFFLINE** (RGB matches fiducials within 4.07 px; the recorded TF was stale and is fixed in code; live re-validation **NOT_RUN**) |
| `OFFICIAL_POLICY_BASELINE` | **NOT_RUN** (no R2R_VLNCE v1-3 data, no Matterport3D; no official episodes executed) |
| `CROSS_EMBODIMENT_VISUAL_GAP` | **QUANTIFIED** (camera height −0.759 m, HFOV −29.6°, resolution 0.5×, token grid +11) |
| `ACTION_CHUNK_BIAS` | **OBSERVED / ROOT CAUSE UNKNOWN** (24/24 responses exactly 3 actions; first two chunks +165° in both tasks; 0 STOP) |

## Direct answer to the round's question

The M3-04A-LIVE runs executed every action exactly and collision-free, so
the low-level motion layer is not the cause. This round establishes three
facts:

1. **The camera images are valid.** The rendered RGB matches the known
   room fiducials within 1.6–4.1 px using the current robot pose and the
   rigid mount; colour order, intrinsics, and left/right orientation are
   correct. The saved **TF metadata** was stale (frozen at the reset pose)
   because IsaacLab's `update_latest_camera_pose` defaults to `False`; that
   is a reporting bug, not an image bug, and it is fixed in code.
2. **The inference contract is not at parity.** The model is fed a
   320×240 JPEG90 frame through a server configured with
   `max_pixels=80000`, producing an 18×22 visual grid (99 visual tokens).
   The official client resizes the same class of frame with
   `smart_resize(factor=28, max_pixels=76800)` and sends PNG bytes (inside
   a JPEG-labelled data URL), producing a 16×22 grid (88 tokens). The
   camera is also at 0.491 m with 60.4° HFOV versus the official
   1.25 m / 90°, and the short object-goal instruction is out of the
   official R2R instruction distribution.
3. **The exact cause of the +165° left-turn opening is not yet proven.**
   Both tasks open with large left-turn chunks (orange 105° in chunk 1,
   blue 75°), and all 24 responses contain exactly three actions. The
   candidates are the low/wide-angle visual domain, the changed token
   grid/aspect, the out-of-distribution short instruction, or a learned
   action-chunk prior. The D experiments below are designed to separate
   them; they require a revised operator budget and were **not run**.

Until the official reference baseline is reproduced, this is a
**cross-embodiment visual/contract gap**, not evidence of an intrinsic
weight defect.

## A — Official inference-contract audit

### A1/A2 comparison table

| Item | Official `3a0c63b` | DimOS M3-04A | Result |
|---|---|---|---|
| Weights | `Qwen2.5-VL-3B_rl_r2r_4000` | same checkpoint, manifest `5d0a42ca…` verified in M3-02C | **MATCH** |
| Served model / tokenizer / processor / chat template | vLLM server, model defaults; client takes `models.list()[0].id` | same server `activevln`; client pins and verifies identity; no template override | **MATCH** (same service) |
| System prompt | exact R2R string, ends `"turn. "` | same string plus trailing `"\n"` | MINOR_DIFF |
| First / later observation text | `[Initial Observation]:` / `After that, the observation is:` | same | **MATCH** |
| User prompt | `Instruction: {}Decide your next action. You can take up to 3 actions at a time, separated by ','. ` | `Instruction: {}\nDecide your next action. You can take up to 3 actions at a time, separated by ', '. ` | MINOR_DIFF (separator and newline) |
| History order | system, then per turn user(image+text) + assistant(raw); all retained | same for valid responses; assistant appended after strict parse | **MATCH** for valid output; error path differs |
| RGB colour format | Habitat RGB | raw front-camera RGB | **MATCH** |
| Native image | 640×480 | 320×240 | **DIFF 0.5× linear** |
| Camera height | 1.25 m | 0.49105 m | **DIFF −0.759 m** |
| HFOV / VFOV | 90° / 73.74° | 60.406° / 47.169° | **DIFF −29.6° / −26.6°** |
| Client resize | `smart_resize(factor=28, max_pixels=76800)`, min 3136 → 308×224 | conditional resize at 80000: scale 1.0206 → **no resize** (320×240) | **DIFF** |
| Encoding | **PNG bytes**, data URL MIME `image/jpeg` | **JPEG quality 90**, data URL `image/jpeg` | **DIFF** (official MIME is a known upstream quirk; not copied) |
| Server visual grid | 16×22, 88 visual tokens after 2×2 merge | 18×22, 99 visual tokens | **DIFF +11 tokens** |
| Server max_pixels | 76800 (client pre-resize already 224×308) | server launch override `--mm-processor-kwargs {"max_pixels": 80000}` | **DIFF** |
| temperature / top_p / max tokens | 0.2 / 0.8 / 512 | 0.2 / 0.8 / 512 | **MATCH** |
| Action parsing | permissive substrings; defaults magnitude; random fallback | strict frozen regex; rejects unknown/out-of-space; no random fallback | **DIFF** |
| Execution semantics | expands each action to ≤3 elementary steps, queues up to 9, re-observes when the queue empties | reference teleports each 25/50/75 cm, 15/30/45° action; re-observes each turn | **DIFF** (motion layer; live runs used the reference teleport) |
| Max turns | 120 default; episode 500 steps; early stop 400 steps / 25 rotations | 12 turns | **DIFF** (evaluation protocol) |
| Success | R2R 3.0 m | custom object targets, 0.75 m | **DIFF** (not changed) |
| Task/instruction | R2R val_unseen route instructions | short “Walk to the … and stop.” object instructions | **DIFF / OOD** |

Additional official details confirmed: `addtext` is only used for
visualization when `require_map=True`; the evaluation agent constructs it
with `require_map=False`, so the model input has no text banner. The
official client sends the PNG payload with a `image/jpeg` MIME; this is an
upstream quirk and should not be replicated blindly.

### A3 offline preprocessing comparison

Input: raw RGB from the saved reference captures (`capture_0001.rgb`,
`capture_0003.rgb`), not the JPEG92 evidence frames. The runner saved the
model-input image as JPEG92 for evidence, but the adapter encoded a
separate JPEG90 data URL; the saved JPEG92 was **not** the request bytes.

| Frame | Official client | DimOS client | Server grids | Common-size pixel diff |
|---|---|---|---|---|
| reset | 308×224 PNG, 30,396 B | 320×240 JPEG90, 6,745 B | official 16×22 (88 tokens) / DimOS 18×22 (99) | MAE 0.678, PSNR 45.03 dB |
| after 2nd turn | 308×224 PNG, 31,665 B | 320×240 JPEG90, 6,800 B | 16×22 / 18×22 | MAE 0.584, PSNR 48.73 dB |

The pixel content at a common size is close on this synthetic scene
(PSNR ≈45–49 dB), so colour/encoding alone is not the dominant difference.
The material differences are the **camera viewpoint/FOV**, the **visual
grid/aspect** (18×22 vs 16×22), the JPEG-vs-PNG pipeline, the short
instruction, and the 12-vs-120-turn protocol.

Evidence: `preprocess/preprocess_compare.json`,
`preprocess/request_official.json`, `preprocess/request_dimos.json`,
`preprocess/{official_input.png,dimos_input.jpg}`, and the same layout
under `preprocess_turn3/`.

## B — Camera and RGB correctness

### B1 metadata

`captures.jsonl` from the live runs shows the recorded base→camera
translation changing with motion, e.g. orange reset
`(0.29958, −0.00040, 0.09105)` → after yaw 45°
`(0.21155, −0.21212, 0.09105)`. The relative rotation rotates inversely.
The implied camera world pose is **identical for every capture**
(max deviation 0.0 m), i.e. the sensor pose buffer is frozen. Root cause:
IsaacLab `CameraCfg.update_latest_camera_pose` defaults to **False**
(“the pose of the camera during initialization is returned”), while the
RGB render product keeps updating. The image was **current**; only the
reported TF was stale. This is not a quaternion-convention or colour
error.

Fix committed in `1788134`:
- set `update_latest_camera_pose=True` on the front camera;
- publish the mount measured at the reset pose as a rigid base→camera
  transform, so a stale sensor buffer can never rotate/translate the TF;
- record `render_seq`, `render_wall_time_s`, and
  `sim_time_frozen=True`; the physical `sim_time` stays truthfully at
  0.03 s and is not fabricated.

Live re-validation of the fix is **NOT_RUN** (no GPU approval).

### B2 validated parameters

| Parameter | Value |
|---|---|
| Resolution | 320×240 |
| fx / fy | 274.8747 / 274.8747 px |
| cx / cy | 160 / 120 |
| HFOV / VFOV | 60.406° / 47.169° |
| Camera world height at rest | 0.49105 m |
| Mount translation (base frame) | (0.29958, −0.00040, 0.09105) m |
| Mount rotation (xyzw) | (−0.49904, 0.50108, −0.49884, 0.50103) |
| Mount RPY (optical frame) | (−90.015°, 0.243°, −89.991°) |
| Optical convention | x right, y down, z forward (ROS) |
| Official R2R | 640×480, HFOV 90°, height 1.25 m, VFOV 73.74° |

RGB validation: the known fiducials project onto the observed blobs with
max error **4.07 px** (orange run) and **1.57 px** (blue run) using the
current robot pose and the constant mount; the reset frame overlay is
`camera_overlay_reset.jpg`. The orange box appears on the left, the red
marker on the right, matching world +y left / −y right; no mirroring.
Because the projections use the current robot pose (not the stale TF) and
match after motion (e.g. red marker at yaw −45° within 0.66–4.07 px), the
rendered images are current.

Evidence: `camera_validation_orange.json`, `camera_validation_blue.json`,
`camera_overlay_reset.jpg`.

## C — Official ActiveVLN baseline audit

- No `R2R_VLNCE_v1-3_preprocessed` dataset (`val_unseen.json.gz`) and no
  Matterport3D `scene_datasets` in the workspace.
- `dimos_ws/habitat_vln_test` contains 309 MB of HM3D example data and a
  Python 3.9 env, but `env/bin/python -c "import habitat"` currently fails
  (`ModuleNotFoundError`); the 2026-12-01 logs show earlier habitat
  attempts, not a usable official R2R setup.
- `vlfm_ws/.../data/scene_datasets` contains only an empty HM3D directory
  (8 KB).
- Existing ActiveVLN traces under
  `gateb_evidence_sim_validation_20261130/runs/activevln` are DimOS sim
  runs (instructions such as “walk forward”, max-turns 4), not official
  R2R episodes.
- No official success/SPL results were found.

`OFFICIAL_POLICY_BASELINE = NOT_RUN`. Reproducing 1–2 official R2R
episodes would require the licensed R2R_VLNCE v1-3 data and Matterport3D
scenes; no download was attempted. No expert actions, target coordinates,
or answers were provided to the model.

## D — Single-turn diagnostic plan (NOT RUN; approval required)

Proposed paired diagnostics on the existing model service (no reload) and
an independent reference instance; no complete navigation runs:

| ID | Test | Design | Model calls |
|---|---|---|---|
| D1 | Instruction sensitivity | same frozen reset frame; orange box / blue marker / red marker instructions | 3 |
| D2 | Camera height | 0.50 m (current), 0.85 m, 1.25 m; same XY/yaw, same image settings; diagnostic-only camera transform | 3 |
| D3 | Preprocessing | official 224×308 PNG vs DimOS JPEG90 path, same frame/instruction | 2 |
| D4 | Target bearing | three real frames with a visible target left / centre / right; record first action direction, chunk net rotation, approach, overshoot, action count | 3 |

Total **≤12 model requests** and **≤6 new render frames**; per-call
timeout 120 s; wall deadline 15 min; all services left running; no target
coordinates or map to the model; no full navigation; old FLASH runs not
repeated. The camera-height variants are diagnostic only and are not a
default Go2 deployment change.

**Approval: NOT APPROVED / NOT RUN.** The unused M3-04A E budget is not
used as a substitute.

## E — Official reference episodes

Not run. Requires the R2R data/scenes and a separate episode/model-call
budget; no new Habitat environment was built.

## Why the model opens with +165° of left turn

Observed facts: both tasks start with large left-turn chunks (orange
45+45+15 = 105°; blue 45+15+15 = 75°); over the first two chunks both
accumulate 165° left; all 24 responses contain exactly three actions; no
response contains `stop`; the targets leave the view after the first
chunk. The orange run eventually recovers direction and finishes 1.089 m
from the box; the blue run drifts to 4.117 m.

Evidence-based exclusions: motion execution (exact, zero collisions),
image staleness/colour/mirroring (fiducial projection), missing history
(same structure for valid responses), and sampling parameters (0.2/0.8/512
match). Remaining hypotheses, to be discriminated by D:

- **H1 viewpoint/FOV:** a 0.49 m / 60° camera sees a very different room
  from the 1.25 m / 90° training view; the box fills the left side and the
  markers are high.
- **H2 token grid/aspect:** 18×22 vs 16×22 and the 252×308 vs 224×308
  geometry change spatial grounding by 12.5% more visual tokens.
- **H3 instruction distribution:** short object-goal instructions are not
  the R2R route instructions; the model may fall into a scan/turn prior.
- **H4 action-chunk prior:** the model was tuned to emit up to three
  actions; “always three” and an initial left scan may be a learned
  behavior amplified by the OOD view.
- **H5 protocol:** a 12-turn cap vs 120 may prevent recovery; it does not
  explain the first chunk.

The root cause remains **UNKNOWN** until D1–D4 are run. The current
evidence does not prove a weight defect and does not exonerate the model;
it quantifies the input-domain gap.

## CI and historical fields

The M3-04A-LIVE execution report's `ci` field records run 47610486707
(historical; preserved unchanged to keep the original run identity). The
later head `de4fd6c` passed `agent-check` run 47635254657. The M3-04B
commits are pushed on the same branch; their CI run is reported in the
final handoff.

## M3-04B-LIVE update (executed)

The frozen 12-case single-turn experiment has now run on the current
service.  Results: 12/12 real requests, 0 failures; all 12 responses are
exactly three pure turns, 0 forward, 0 STOP, 12/12 overshoot; the turn
direction follows the target side for all four clearly off-centre
targets, while the centred blue marker still yields a left-turn bias.
Height/FOV, official preprocessing and the exact upstream prompt showed
no clear improvement.  See
`artifacts/vln_m3/m3_04b_policy_diagnosis/live/M3_04B_LIVE_REPORT.md`.

## Files and reproducibility

- Tools (committed before execution):
  `tools/compare_preprocess.py` (activevln-serve venv, CPU only),
  `tools/validate_camera.py` (project venv, CPU only).
- Outputs: `preprocess/`, `preprocess_turn3/`,
  `camera_validation_orange.json`, `camera_validation_blue.json`,
  `camera_overlay_reset.jpg`.
- Status: `M3_04B_STATUS.json`.
- The raw RGB inputs are the saved `capture_*.rgb` files under
  `artifacts/vln_m3/m3_04a_live/flash_server_gpu0{b,c}/`; the saved JPEG92
  frames were not claimed as request bytes.
