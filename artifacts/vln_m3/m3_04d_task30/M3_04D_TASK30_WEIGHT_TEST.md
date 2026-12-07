# M3-04D — task30 step500 new ActiveVLN weight test

- Source: `zjf@117.74.66.77:46885`
  `/mnt/fxt/Shenxz/RLinf_VLNVerse_ActiveVLN/runs/task30/training/checkpoints/global_step_500/actor/model_state_dict/full_weights.pt`
- Source bytes: **16,263,425,488**
- Source SHA256: `bab2952c18765e2ebdd5514b2ea58dd416b825ae5a9c8273c1d91c65acf87d59`
- Converted BF16 HF model: `/home/zjf/models/task30/step_0500_hf`
- Converted `model.safetensors`: **8,131,668,048 B**,
  SHA256 `cf169fc081de97720151439fa375adfb66e7fe88930e6386cc8c3856585381f6`
- Tensors: 825; source FP32 → target BF16.
- Config/tokenizer/preprocessor: from `runs/task30/models/step_0500`
  (Qwen2.5-VL 3B, `max_pixels=65536`, `min_pixels=3136`).
- Key mapping: `model.language_model.* → model.*`,
  `model.visual.* → visual.*` (all 825 keys validated against the export
  index; no guessing accepted).

## Stored task30 evaluation (read-only; training run's own eval)

- step 500: **SR 0.6924186203, SPL 0.5956187364, nDTW 0.7339073099,
  NE 2.6644533611 m**.
- Sample episode `fine__kujiale_0047_6_1`, 8 turns:
  - first response: `move forward 75cm, move forward 25cm, turn right 15 degrees`
  - last response: `turn left 15 degrees, move forward 25cm, stop`
  - end reason: `successfully reached the goal.`, success True.
- This is the training run's stored evaluation, not re-run by this test;
  raw observation images/trajectories were not saved in the result JSON
  (only image SHA and per-turn records).

## Serving

- Independent vLLM 0.33.0 on **GPU0:8004**, `task30_step500`, BF16,
  `max_pixels=65536`, `max_model_len=32768`, `--enforce-eager`,
  `VLLM_USE_FLASHINFER_SAMPLER=0`, `CUDA_HOME` from the bundled CUDA;
  model loading 7.16 GiB.
- Existing cockpit (PID 3360794) and ActiveVLN 8003 service
  (PID 2474857) were not stopped or reloaded.
- The new 8004 service was stopped after the test; GPU0 returned to its
  prior 6,234 MiB use.

## Local color-target probe (same four saved M3-04B-LIVE RGB frames)

Two sampling profiles, fresh session per case, 4 requests each:

| Case | Base (multi-action) | task30 greedy | task30 0.2/0.8 |
|---|---|---|---|
| centre blue | left45, left15, left15 (75°) | **forward25, left45, left15** | **forward25, left45, left15** |
| left blue | left45, left15, left15 (75°) | **forward25, left15, forward25** (50 cm) | **forward25, left45, left15** |
| right blue | right45, right15, right15 (−75°) | **forward25, left45, left15** (wrong side) | **forward25, left45, left15** (wrong side) |
| left orange | left45, left45, left15 (105°) | **forward25, left45, left15** | **forward25, left45, left15** |

Aggregate: **8/8 responses contain forward motion; 0/8 are pure turns;
0/8 are identical to the base; 8/8 changed net rotation. 0/8 STOP.**
The base produced 0/12 forward in M3-04B-LIVE; the new weights produce
forward in every color case.


## VLNVerse kujiale scene probe (real indoor)

- Image: `runs/task30/sim/eval/slot06/preflight_kujiale_0047.png`,
  256×256, captured 2026-12-06 08:51:43 inside the evaluation window of
  route `fine__kujiale_0047_24_0` (08:50:04–08:53:23).
- Instruction (route 24_0): “Walk forward into the open living and dining
  area, passing the sofa on your left and the dining table with chairs on
  your right. Continue straight, passing a storage cabinet on your right,
  then turn right to enter a bedroom. Walk straight towards the window,
  with the bed on your left, and stop in front of the nightstand.”
- Stored route 24_0 first response: `move forward 25cm, turn left 15
  degrees, move forward 75cm`.
- New weights, greedy (0.0/1.0) and 0.2/0.8, both returned:
  **`move forward 25cm, turn left 15 degrees, move forward 25cm`**.
  The first two actions match the stored trace exactly; the third forward
  magnitude is 25 cm vs 75 cm. This is a real VLNVerse kujiale indoor
  image and the new weights selected forward + left, unlike the
  cross-domain color frames.
- Caveat: the preflight image is treated as a scene-level initial-view
  probe, not a guaranteed exact route-start frame, and this is not a
  closed-loop rerun. Route 24_0 itself ended at NE 6.97 (not success);
  the stored sample route `fine__kujiale_0047_6_1` succeeded (stored
  navigation metrics SR 1.0), and the full stored task30 evaluation is
  **SR 0.6924 / SPL 0.5956 / nDTW 0.7339 / NE 2.664**.

## Interpretation

- The RL task30 weights clearly change the action prior at the action-type
  level: forward actions appear immediately, and the in-domain task30
  evaluation is strong (SR 0.6924, STOP + success in the stored sample).
- The color frames are out of the new model's training domain
  (320×240, 60.4° HFOV, low camera, different scene; task30 uses
  kujiale/640×480/90°/max_pixels 65536). In that probe the right-side blue
  target still receives a left turn, so directional grounding is not
  fixed cross-domain, and no STOP is expected because the target was not
  reached.
- This is a positive result for the new checkpoint as an **in-domain VLN
  model**, not a color-task success claim. The correct next comparison is
  a real task30/kujiale evaluation (or the stored eval plus raw
  observations), not more color-frame prompt tuning.
- No full navigation was run, no model training, no PPO/controller
  change, no real robot, no merge.

## Budget

- 10 single-turn requests (8 color + 2 VLNVerse scene), 0 failures, 0
  retries, 0 timeouts.
- 1 independent vLLM instance on GPU0:8004, stopped after the test.
- No changes to existing services.

## Evidence

- `runs_greedy/`, `runs_02/` — per-case request/response/result files and
  `index.json`.
- `task30_greedy_results.{json,md}`, `task30_02_results.{json,md}`.
- `reference/` — read-only task30 `best.json`, `completion.json`,
  `resolved_config.json`, sample episode, config/preprocessor.
- `model_manifest/` — conversion manifest, convert log, server log.
- `tools/` — conversion, serving, plan builder/summarizer.
- The 16 GB source and 8 GB converted weights are outside the repository.
