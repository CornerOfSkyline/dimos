# M3-04C — VLNVerse / TASK08 baseline audit

- Source: `CornerOfSkyline/RLinf_VLNVerse_ActiveVLN` @
  `652eaef044700e1dff66b247afae20fa1fc905ed` (read-only; not modified).
- Evidence copied read-only into `reference/`: `task08_results.csv`,
  `task08_final_weights_freeze.json`, the three TASK08 configs, the fork's
  ActiveVLN prompt and parser.
- Label: **REALISTIC_INDOOR_REFERENCE_SUMMARY_ONLY** — not
  `OFFICIAL_R2R_BENCHMARK_PASS`, not a state-level reproduction.

## Evaluation contract

| Item | TASK08 / fork value |
|---|---|
| Scene/task | kujiale indoor scenes (VLNVerse), not Matterport3D/Habitat R2R |
| Camera | 640×480, HFOV 90°, height 0.502819 m, Aliengo-matched viewpoint |
| Actions | 25 cm forward, 15° turn, STOP; up to 3 sub-actions; 120 turns / 500 steps |
| Image budget | `max_pixels=76800` |
| Prompt | fork `third_party/activevln/vlnce_server/prompt.py`: `[Initial Observation]:`, instruction, `Decide your next action.`; parser regex with ≤3 actions |
| Model | base `Arvil/Qwen2.5-VL-3B_rl_r2r_4000@160987313e…`; camera/dog LoRA adapters separate |
| Our service | same base checkpoint through the DimOS/upstream OpenAI contract; no LoRA adapter |

The fork's TASK08 prompt/camera/evaluation is **not** the same inference
contract as the DimOS/upstream `eval_vlnce.py` contract used in M3-04B.
Comparisons are therefore reference-only.

## TASK08 fixed-evaluation summary (CSV, 6 routes × 2 seeds)

| Branch / model | Native-distance success | STOP | Strict valid completion |
|---|---:|---:|---:|
| Camera / base | **8 / 12** | **10 / 12** | **0 / 12** |
| Camera / SFT adapter | 9 / 12 (CSV; history table says 10/12 — 1-row discrepancy) | 10 / 12 | 4 / 12 (training routes only) |
| Dog / base | 1 / 12 | 2 / 12 | 0 / 12 |
| Dog / SFT adapter | 4 / 12 | 4 / 12 | 2 / 12 |

- Camera/base rows include one inference/parse error and one budget
  truncation; failures are kept in the denominator.
- Native success is horizontal Euclidean <3 m, not the strict 0.5 m /
  natural-STOP / landmark / path completion. The two metrics are not
  interchangeable.
- 8/12 native successes and 10/12 STOPs show the base checkpoint **can**
  navigate and stop in a realistic indoor scene under the fork contract;
  0/12 strict completions show it is not reliable at the strict endpoint.
- The camera SFT rows use a LoRA adapter that is **not** loaded in the
  current service; they are context only, not our model's result.
- Raw request images, chronological histories, and trajectories are
  **not present** in the repository tree or locally. The documented runs
  (`runs/task08_20261022_01/...`, `runs/task11_.../navigation01`) are
  external artifacts that were not migrated.

## Consequence for M3-04C

- The VLNVerse TASK08 summary is the best available realistic-indoor
  reference; it supports "the checkpoint is not globally incapable of
  navigation or STOP", but it cannot support state-level action diagnosis.
- Work package B requires six genuine observation states with images and
  chronological history. Those are unavailable locally; B is
  **RESOURCE_BLOCKED**, and no synthetic color-target substitute is used
  as a training-domain baseline.
