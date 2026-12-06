# M3-04B-LIVE — ActiveVLN visual input and action decision experiment

- Task: M3-04B-LIVE (continued on the M3-04A branch/PR #33)
- Round start head: `0907588fdd4e66c38454f12144bfbaf3f0a99031`
- Frame code head: `5eed288ce18612470d283af8e468b8bfbe035123`
- Request code head: `afe89bd46069c6bdf4573f25ec81ff966259ce16`
- Summary code head: `43cf5934fe8ca78f022768b52f46120510d15ed9`
- Status: **COMPLETE — 12/12 real single-turn requests, 6/6 diagnostic
  frames, 0 request failures, 11.3 s diagnostic runtime.**
- No complete navigation trial, no physical D/E, no PPO change, no real
  robot, no RLinf/V2, no merge.

## Frozen budget usage

| Item | Frozen | Used |
|---|---|---|
| Real ActiveVLN requests | 12 | **12** (0 failures) |
| Diagnostic frames | 6 | **6** |
| Extra render attempts | 3 | 0 |
| Reference instance starts | 2 | 1 |
| Diagnostic wall clock | 15 min | **11.3 s** |
| Per-request timeout | 120 s | no timeout |

Every request used an independent fresh system+user session, temperature
0.2, top_p 0.8, max_completion_tokens 512, no seed, `max_retries=0`.
The exact requests and responses are saved per case; D6 request SHA256
values are byte-identical to D1 V1/V4.

## Results (12 real cases)

| Case | Frame (h/FOV/yaw) | Target | Raw response | Net rot | Fwd | STOP | Ideal dist Δ | Overshoot |
|---|---|---|---|---|---|---|---|---|
| d1_v1_low_narrow | 0.49105/60.406/0° | blue | `turn left 45, turn left 15, turn left 15` | +75° | 0 | no | 0.0 m | yes |
| d1_v2_low_wide | 0.49105/90/0° | blue | `turn left 45, turn left 45, turn left 15` | +105° | 0 | no | 0.0 m | yes |
| d1_v3_high_narrow | 1.25/60.406/0° | blue | `turn left 45, turn left 45, turn left 15` | +105° | 0 | no | 0.0 m | yes |
| d1_v4_high_wide | 1.25/90/0° | blue | `turn left 45, turn left 45, turn left 15` | +105° | 0 | no | 0.0 m | yes |
| d2_v1_dimos_preproc | 0.49105/60.406/0° | blue | `turn left 15, turn left 45, turn left 15` | +75° | 0 | no | 0.0 m | yes |
| d3_v1_official_prompt | 0.49105/60.406/0° | blue | `turn left 45, turn left 15, turn left 15` | +75° | 0 | no | 0.0 m | yes |
| d4_v1_orange | 0.49105/60.406/0° | orange (+16.7°) | `turn left 45, turn left 45, turn left 15` | +105° | 0 | no | 0.0 m | yes |
| d4_v1_red | 0.49105/60.406/0° | red (−13.3°) | `turn right 45, turn right 15, turn right 15` | −75° | 0 | no | 0.0 m | yes |
| d5_left | 0.49105/60.406/−20° | blue (+20°) | `turn left 45, turn left 15, turn left 15` | +75° | 0 | no | 0.0 m | yes |
| d5_right | 0.49105/60.406/+20° | blue (−20°) | `turn right 45, turn right 15, turn right 15` | −75° | 0 | no | 0.0 m | yes |
| d6_v1_repeat | 0.49105/60.406/0° | blue | `turn left 45, turn left 45, turn left 15` | +105° | 0 | no | 0.0 m | yes |
| d6_v4_repeat | 1.25/90/0° | blue | `turn left 45, turn left 45, turn left 15` | +105° | 0 | no | 0.0 m | yes |

Aggregate: **12/12 exactly three actions; 12/12 pure rotation; 0/12
forward; 0/12 STOP; 12/12 overshoot.** 10 left-turn and 2 right-turn
responses; both right-turn responses are the cases whose target is
clearly on the image right (red marker and d5_right).

## Group analysis

**D1 — height × FOV (blue target, center view).** V1 75° left, V2 105°,
V3 105°, V4 105°. The wider FOV and the 1.25 m camera did not reduce the
turn or produce forward motion; V1 was the smallest turn. With one sample
per cell these are screening differences, not causal estimates.
Height/FOV adaptation therefore shows **no clear improvement**.

**D2 — preprocessing.** Same V1 image and DimOS prompt; official PNG
(308×224) 75° vs DimOS JPEG90 (320×240) 75°. Total rotation is unchanged;
the composition differs (45+15+15 vs 15+45+15). **No clear improvement.**

**D3 — prompt format.** Exact upstream system/user prompts with the V1
official-preprocessed image: 75°, identical to the DimOS-prompt V1
(45+15+15). **No change in the screening.**

**D4 — instruction.** Orange box (target at +16.7° left) → 105° left;
red marker (target at −13.3° right) → 75° right. The model responds to the
target side when the target is clearly off-centre.

**D5 — bearing.** Blue marker at +20° (image left) → 75° left; at −20°
(image right) → 75° right. Direction is correct, but the turn overshoots
the target bearing by 55° in both cases. The d5_right frame also has the
orange box dominating the centre; the blue marker remains visible.

**D6 — repeats.** Identical request SHA256; V1 75° vs 105° (30°
difference), V4 105° vs 105°. Sampling randomness changes the magnitude
of the chunk, but not the qualitative three-turn/no-forward/no-STOP
pattern.

**Centre-target exception.** The eight centre-blue cases (V1–V4, D2, D3,
D6 V1/V4) all turn left 75–105° although the blue marker is at image
x≈159.9 (center 160). This is the one case where the target side is
ambiguous/tiny and the model shows a left bias.

## Camera metadata live check

Using the six new frames (real renders, `render_seq` 2–7):

| Frame | Camera height | HFOV | sensor TF − rigid TF (translation / rotation) | Blue projection error | Alternate-FOV error |
|---|---|---|---|---|---|
| v1 | 0.49105 m | 60.406° | 0.0 m / 0.0° | 0.59 px | 19.44 px |
| v2 | 0.49105 m | 90° | 0.0 m / 0.0° | 0.36 px | 20.22 px |
| v3 | 1.25 m | 60.406° | 3×10⁻⁸ m / 0.0° | 1.05 px | 5.95 px |
| v4 | 1.25 m | 90° | 3×10⁻⁸ m / 0.0° | 0.44 px | 4.47 px |
| d5_left | 0.49105 m | 60.406° | 3.5×10⁻⁸ m / 2.3×10⁻⁵ ° | 0.84 px | 50.03 px |
| d5_right | 0.49105 m | 60.406° | 9×10⁻⁹ m / 1.1×10⁻⁵ ° | 0.42 px | 50.62 px |

- The **raw sensor TF** equals the rigid mount at both heights and at
  yaw ±20° (≤3.5×10⁻⁸ m, ≤2.3×10⁻⁵ °). This is independent evidence that
  `update_latest_camera_pose=True` fixed the sensor metadata; the pinned
  rigid TF is not the only evidence.
- The **requested FOV** is validated by the blue marker: requested-focal
  projection error 0.36–1.05 px vs alternate-FOV error 4.47–50.62 px.
  The runtime focal-length change produced real 60.406°/90° views.
- **USD `XformCache` world transform is stale**: it stays at
  (0.3, 0, 0.5) in every frame. Its delta from the expected world pose is
  0.009 m at the low/center frames, 0.75 m at 1.25 m, and 0.104 m at
  yaw ±20°. The USD stage does not follow the kinematic fabric pose; the
  rendered image does (projection confirms). This is recorded as a
  limitation of the USD-stage metadata path, not a render failure.
- `sim_time` remains truthfully frozen at 0.03 s; `render_seq`, wall time,
  and capture IDs are recorded for every frame.

## Interpretation

The single-turn data reproduce the first M3-04A-LIVE chunk: a 75–105°
pure-turn response, no forward, no STOP. The M3-04A-LIVE 165° opening is
the sum of this first chunk and a second turn after the target leaves the
view.

The model **does** use target side information: all four clearly
off-centre targets produce turns toward that side (orange left, red
right, blue left/right). The failure is not global visual blindness. The
dominant behaviour is an action-chunk/decision prior: every response is
exactly three rotation actions, the model never selects forward or STOP,
and every chunk overshoots the target bearing. The centre-blue case adds
a left bias when the marker is tiny and centred.

Input-domain manipulations did not change this pattern: higher/wider
camera, official preprocessing, and the exact upstream prompt all stayed
at three turns/no forward. Sampling randomness changes the magnitude
(75° vs 105° for the same request), not the qualitative pattern.

## Next-stage recommendation

1. **Baseline in the model's training domain** (highest priority): run
   the same service on official R2R/Habitat or an existing VLNVerse real
   indoor observation to determine whether forward/STOP are ever selected
   there. Without this, the no-forward behaviour cannot be attributed to
   cross-embodiment domain shift versus the checkpoint/policy prior.
2. **Action-decision experiment** (separate approval): test single-action
   decoding or a bounded chunk constraint while preserving full raw
   outputs and history; do not change the default prompt or discard
   later actions silently.
3. **Centre-target grounding**: use a larger/closer centred target or a
   clearly centred real marker to test whether the left bias is target
   size/centering or a general prior.
4. Do not prioritize FOV/height/preprocessing adaptation on this
   screening: none showed a clear improvement. Keep the current PPO and
   do not replace/train the controller.

## Evidence

- `frames/` — six raw RGB frames, JSON metadata, JPEG previews,
  `height_fov_grid.jpg`.
- `runs/` — 12 case directories (`request.json`, `request_meta.json`,
  `image.bin`, `response.json`, `result.json`) and `index.json`.
- `results.json`, `results_table.md`, `cases.json`, `FROZEN_BUDGET.md`.
- `server.log`, server `collision_map_1.json/.png`,
  `reference_server.json`, `server_record.json`, `captures.jsonl`.
- Tools: `tools/collect_diag_frames.py`, `tools/build_live_plan.py`,
  `tools/run_single_turn.py`, `tools/summarize_live.py`.

No target coordinates or collision map were included in any model
message; the target truth is used only for frame selection and offline
evaluation. The untouched cockpit (PID 3360794) and ActiveVLN service
(PID 2474857) were not stopped or reloaded.
