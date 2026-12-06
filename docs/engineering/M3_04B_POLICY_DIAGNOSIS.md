# M3-04B — ActiveVLN inference consistency and cross-embodiment visual adaptation

- Branch/PR: `task/m3-04a-vln-motion-adaptation`, PR #33 (continued; no
  separate REWORK).
- Round start: `de4fd6c03fb5040e6026e7630858dd766c1ebdd7`.
- Official source: `arvillion/ActiveVLN` @
  `3a0c63b00e4f42c828cc74c3554afce17641da60`.
- Full evidence and tables:
  `artifacts/vln_m3/m3_04b_policy_diagnosis/M3_04B_REPORT.md`.

## Result summary

| Label | Value |
|---|---|
| `INFERENCE_CONTRACT_PARITY` | **DIFFERENCES_FOUND** |
| `CAMERA_RENDER_VALIDATED` | **PASS_OFFLINE_LIVE_REVALIDATION_NOT_RUN** |
| `OFFICIAL_POLICY_BASELINE` | **NOT_RUN** |
| `CROSS_EMBODIMENT_VISUAL_GAP` | **QUANTIFIED** |
| `ACTION_CHUNK_BIAS` | **OBSERVED_ROOT_CAUSE_UNKNOWN** |

**Why did ActiveVLN fail with exact execution?** The motion layer is not
the cause (M3-04A-LIVE: 72/72 actions applied, zero blocked). The camera
images are valid: known fiducials project onto the rendered blobs within
1.6–4.1 px, no mirroring. The saved TF metadata was stale (IsaacLab
`update_latest_camera_pose=False`); that is a reporting bug and is fixed
in `1788134`, not an image bug.

The inference contract is materially different from the official R2R
evaluation: 320×240 JPEG90 vs 640×480 PNG, camera height 0.491 m vs
1.25 m, HFOV 60.4° vs 90°, server `max_pixels=80000` producing an 18×22
visual grid (99 tokens) vs the official 16×22 (88), short object-goal
instructions vs R2R route instructions, and a 12-turn vs 120-turn budget.
D1–D4 have now been executed in M3-04B-LIVE; the result points to an
action-chunk/decision prior (always three pure turns, no forward/STOP),
not to the camera or preprocessing variants (see below).

## M3-04B-LIVE result (executed)

12/12 real single-turn requests (fresh history, no retries) and 6/6
diagnostic frames.  Every response was exactly three pure turns: 0
forward, 0 STOP, 12/12 overshoot.  Direction followed the target side in
all four clearly off-centre cases; the centred blue marker retained a
left-turn bias.  Height/FOV, preprocessing and prompt-format variants
showed no clear improvement.  Camera metadata was live-checked: the raw
sensor TF equals the rigid mount at both heights and yaw ±20°, and the
blue projection matches within 1.05 px; the USD XformCache transform is
stale and is reported as a limitation.  Full evidence:
`artifacts/vln_m3/m3_04b_policy_diagnosis/live/`.

## Work-package status

- **A** — official and DimOS contracts compared item by item; offline
  preprocessing/request comparison generated from raw RGB (the saved
  JPEG92 frames are not claimed as request bytes).
- **B** — camera mount, intrinsics, FOV, height, and RGB orientation
  validated from the saved captures; metadata staleness reproduced and
  fixed in code; live re-render validation completed in M3-04B-LIVE
  (raw sensor TF matched the rigid mount; the USD XformCache transform
  remained stale and is reported as a limitation).
- **C** — no R2R_VLNCE v1-3 data and no Matterport3D scenes in the
  workspace; the local Habitat env has only HM3D example data and does not
  currently import `habitat`. Official baseline NOT_RUN.
- **D** — plan and budget (≤12 single-turn calls, ≤6 diagnostic renders)
  documented; approval required before execution.
- **E** — no official episodes executed.

## Constraints

No model calls or GPU renders this round; no real robot; no PPO training;
no controller search; no RLinf/V2; no merge; success threshold unchanged;
original FLASH results preserved.

## Evidence

`artifacts/vln_m3/m3_04b_policy_diagnosis/`:
`M3_04B_REPORT.md`, `M3_04B_STATUS.json`, `preprocess/`,
`preprocess_turn3/`, `camera_validation_{orange,blue}.json`,
`camera_overlay_reset.jpg`, `tools/`.
