# M3-04C — VLN capability baseline and single-action decision adaptation

- Task: M3-04C (continued on the M3-04A branch/PR #33)
- Round start head: `cd3e9176f040fc9772ffc798121cbf272f39d36c`
- Single-action code head: `e91c713a41645ad018c7f981714409177f1ac5d1`
- Comparison code head: `5787ebe7ac5f8911e61b7cd42b2d5bf2d20c1d72`
- Status: **PARTIAL — A complete (summary-only reference); B/C-real
  resource-blocked; C-color complete (single-action prompt has no
  effect); D not run.**
- No physical D/E, no PPO/VLN training, no controller search, no real
  robot, no RLinf/V2, no merge.

## Budget

| Group | Approved | Used |
|---|---|---|
| B real-indoor states | ≤6 | **0 (blocked)** |
| C real-indoor single-action | ≤6 | **0 (blocked)** |
| C color-target single-action | ≤4 | **4** |
| D FLASH closed loop | ≤24 | **0 (condition not met)** |
| Total | ≤40 | **4** |

The four new requests used independent fresh sessions, temperature 0.2,
top_p 0.8, max_completion_tokens 512, no seed, `max_retries=0`; 4.0 s
total; no service restart; no GPU/Isaac instance.

## A — VLNVerse / TASK08 resource audit

Full audit: `VLNVERSE_BASELINE_AUDIT.md`; read-only source extracts in
`reference/`.

- Repository `CornerOfSkyline/RLinf_VLNVerse_ActiveVLN` @ `652eaef…`
  contains the TASK08 configs, the ActiveVLN prompt/parser, a summary CSV
  and the weights-freeze JSON.
- TASK08 camera/base: **8/12 native-distance success, 10/12 STOP,
  0/12 strict valid completion** (6 kujiale routes × 2 seeds). Camera SFT
  adapter (not loaded in the current service): 9/12 native (history table
  says 10/12; CSV has 9), 4/12 strict valid.
- The camera is 640×480, HFOV 90°, height 0.503 m; the run allows 120
  decisions / 500 steps and `max_pixels=76800`; the prompt is the
  VLNVerse fork prompt, not the upstream `eval_vlnce.py` prompt.
- The base checkpoint is the same Arvil checkpoint we serve, but the
  TASK08 contract differs (prompt, camera, parser) and the raw request
  images/histories/trajectories are **not present** in the repo or
  locally. The documented `runs/...` outputs are external.
- Label: **REALISTIC_INDOOR_REFERENCE_SUMMARY_ONLY**, not an official R2R
  benchmark result.

The 10/12 STOPs and 8/12 native successes are evidence that the base
checkpoint **can** navigate and stop in a realistic indoor scene under the
VLNVerse contract. They do **not** establish strict completion (0/12) and
cannot substitute for state-level diagnosis.

## B — Real-indoor observation states

**RESOURCE_BLOCKED.** No kujiale scenes, no `runs/task08_*` or
`runs/task11_*`, no request images, no chronological histories, no
official R2R/Matterport3D data. Six genuine states (2 forward, 2 turn,
2 terminal) could not be selected; no synthetic color target was
substituted for the training-domain baseline. Details:
`REAL_INDOOR_STATE_BLOCKER.md`. The terminal-state STOP question remains
unverified.

## C — Single-action comparison

C1 reused the M3-04B-LIVE multi-action baselines. C2/C3 added a new
single-action **user prompt** while keeping the current DimOS system
prompt, weights, service, action space, saved official-preprocessed RGB,
instruction and sampling:

```
Instruction: {instruction}
Decide your next action. Output exactly one action from the available action space.
```

| Case | Baseline raw | Single-action raw | Count | Compliant | Fwd | STOP | Net rot |
|---|---|---|---|---|---|---|---|
| center blue | left45, left15, left15 | **identical** | 3 | no | 0 | no | +75° |
| left blue | left45, left15, left15 | **identical** | 3 | no | 0 | no | +75° |
| right blue | right45, right15, right15 | **identical** | 3 | no | 0 | no | −75° |
| left orange | left45, left45, left15 | **identical** | 3 | no | 0 | no | +105° |

Aggregate: **0/4 single-action compliant; 4/4 multi-action; 4/4
byte-identical to the baseline; 0/4 forward; 0/4 STOP; 4/4 overshoot;
0/4 changed net rotation.** The single-action instruction was ignored,
not merely truncated. No later actions were deleted at the execution
side, and no constrained decoding was applied.

The unchanged system prompt still says “You can take multiple actions at
each turn”; only the user prompt was changed. The observed non-compliance
may be dominated by that system prompt and/or a strong three-action
prior. This is a prompt-level result, not a test of constrained decoding.

## D — FLASH closed loop

**NOT_RUN.** The condition for D (positive B/C evidence) is not met:
B is resource-blocked and the single-action prompt produced no change.
No GPU/Isaac window was consumed.

## Decision

- The single-action prompt alone does **not** reduce the action count or
  the overshoot; it cannot be recommended as the adaptation.
- The TASK08 base summary suggests the color-target task may be a poor
  primary acceptance task: the same base checkpoint stops and succeeds at
  the native 3 m level in realistic indoor scenes (10/12 STOP, 8/12
  native), though it never meets the strict VLNVerse completion criteria.
  This is summary-only evidence, not a state-level reproduction.
- The next meaningful step is to obtain the original VLNVerse run
  outputs (images + chronological history + trajectories) or a runnable
  kujiale environment, so the 6 genuine states and terminal STOP can be
  tested. This is a resource blocker, not a reason to substitute color
  targets.
- If action granularity work continues, use an explicitly constrained
  decoding/action-space experiment (separate approval); do not silently
  drop later actions or force FORWARD/STOP.
- If the real-indoor baseline is confirmed normal and the color task
  still fails, focus on task/domain adaptation or a separately authorized
  comparison with an existing StreamVLN real-world checkpoint, not
  further prompt sweeps.
- No PPO or VLN training; current controller retained.

## Evidence

- `VLNVERSE_BASELINE_AUDIT.md`, `REAL_INDOOR_STATE_BLOCKER.md`
- `reference/` — read-only TASK08 CSV/weights/config/prompt extracts
- `cases_single_action.json`, `runs_single_action/` — 4 case dirs
  (`request.json`, `request_meta.json`, `image.bin`, `response.json`,
  `result.json`) and `index.json`
- `single_action_results.json` / `.md`
- `tools/` — plan builder, single-action summarizer
- `M3_04C_STATUS.json`

No target coordinates or collision map were included in any request.
Existing cockpit/ActiveVLN services were not stopped or reloaded.
