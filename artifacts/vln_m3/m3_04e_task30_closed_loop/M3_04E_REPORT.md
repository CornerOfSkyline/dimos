# M3-04E — task30 step500 DimOS + Isaac Sim closed-loop episode

- Task: `M3-04E-TASK30-DIMOS-CLOSED-LOOP`
- Episode: `fine__kujiale_0047_6_1`, episode index 421, split
  `mixed_val_unseen`, scene `kujiale_0047`
- Branch: `task/m3-04e-task30-closed-loop` from
  `2ab420913e9617b2570ec1f05751b5e999783e20`
- Execution: local machine only; no remote A100/A800 compute was used for
  the episode.
- Final status: **BLOCKED** (`COLLISION_BLOCKED`)
- Model: task30 step500 BF16, local `vllm` on GPU0:8004,
  `task30_step500`

## 1. Phase 0 rights precheck

The pre-existing rights ledger
(`artifacts/vln_m3/m3_02c_activevln_policy_integration/model_rights_position.json`,
SHA256 `c9f44cf6d39ab939e43b0fd757b230f930f70c8b9e86f74d47573586cd26b813`)
contains no task30 step500 entry; its `c03_inference_authorized` is `false`
and `c03_status` is `NOT_RUN_NOT_AUTHORIZED`. The only C-03 authorization
metadata on file is the M3-02C fixture-only record (Arvil base checkpoint,
3 cases, no action execution); it does not cover this checkpoint or action
execution.

The operator then explicitly instructed local testing with the already
downloaded weights:

> 权重已经下到本机了，就跟那个机器没关系了，直接在本机进行测试

This instruction is recorded in `authorization.json` as a task-scoped
operator authorization. It is **not** a rights-holder weight license and does
not change the ledger's residual-risk position: internal non-commercial
research only, no redistribution, no commercial deployment. The episode was
run locally; the checkpoint source and converted hashes were re-verified:

| Item | SHA256 |
|---|---|
| source `full_weights.pt` | `bab2952c18765e2ebdd5514b2ea58dd416b825ae5a9c8273c1d91c65acf87d59` |
| converted `model.safetensors` | `cf169fc081de97720151439fa375adfb66e7fe88930e6386cc8c3856585381f6` |

## 2. Episode identity and initial state

Original instruction (conditions data, used verbatim):

> Walk forward through the doorway. Proceed straight ahead, passing a
> bathroom entrance on your right and a dining table with chairs on your
> right. Turn slightly left into the living room, and stop in front of the
> L-shaped couch with the television on the wall in front of you.

- Start position: `[2.904351234436035, 2.0773706436157227, 0.0]`
- Start orientation (WXYZ):
  `[-0.09115181118249893, 0.0, 0.0, 0.9958370327949524]`
- Base yaw: `-169.5402539635094°`
- Goal: `[-1.71958569571262, 1.3071629294408955, 0.0]`;
  success radius 3.0 m (stored VLNVerse evaluator convention)
- Quaternion convention check: the conditions `start_rotation`
  `[0.09115181208372193, 0, 0, -0.9958370083270925]` is WXYZ and is the same
  rotation as the stored trace `orientation_wxyz` under `q -> -q`; the trace
  value is used.
- Camera: 256×256, focal 18 mm, horizontal aperture 36 mm (HFOV 90°),
  local translation `(0, 0, 1.25)`, local quaternion WXYZ
  `(0.5, 0.5, -0.5, -0.5)`.
- Scene: local `kujiale_0047/start_result_navigation.usd`; the reference path
  and goal are used only for post-hoc metrics, never sent to the model.

Initial render and pose evidence:
`initial_state/initial_rgb.png`, `initial_state/initial_pose.json`,
`initial_state/render_preflight.json`.

## 3. Model / service manifest

- Local BF16 HF model: `/home/zjf/models/task30/step_0500_hf`
- vLLM 0.33.0, GPU0, `127.0.0.1:8004`, `task30_step500`
- `max_model_len=32768`, `max_pixels=65536`, `min_pixels=3136`,
  `dtype=bfloat16`, `--enforce-eager`,
  `VLLM_USE_FLASHINFER_SAMPLER=0`
- `--limit-mm-per-prompt '{"image": 16, "video": 0}'` (full history; the
  last request carried 2 images and the budget allows 12 requests)
- Greedy task30 contract: `temperature=0`, `top_p=1`,
  `max_completion_tokens=64`, `do_sample=false`, history mode full,
  prompt format `no_think_no_tag`, `apply_chat_template=false`,
  max actions per step 3.
- The new 8004 service was stopped after the run. Existing 8003
  (`activevln`, PID 2474857) and cockpit (PID 3360794) were not stopped or
  reloaded. GPU0 returned to its prior 6,234 MiB.

Model identity and served-model listing:
`model_manifest/model_identity.json`; service contract:
`model_manifest/service_config.json`.

## 4. Prompt and full-history validation

The original fork prompt (`SYSTEM_PROMPT_NO_THINK["r2r"]`,
`init_observation_template`, `action_template`,
`no_think_no_tag` format prompt with max 3 actions) was recovered and used
verbatim. The assembly was validated against the stored step-500 trace:

| Check | Value |
|---|---|
| turn 1 engine tokens | **245** (stored 245) |
| turn 2 engine tokens | **366** (stored 366) |
| request 1 prompt tokens | **325** (stored expanded 325) |
| request 2 prompt tokens | **526** (stored expanded 526) |
| request 1 images | 1 |
| request 2 images | 2 |

The prompt token counts are enforced by an offline test that loads the local
tokenizer; the service usage confirms the same counts. Request/response
evidence is in `requests/` and `responses/`.

## 5. Closed-loop timeline

The episode used the DimOS `ActionChunkCompiler` and the M3-04A
`FlashReferenceChunkExecutor`/`TrajectoryPlanner` through a local Isaac
reference surface (set pose → render → re-observe). Only one model request
was made per chunk; no chunk was split; no action was shortened.

### Request 1 — executed

- Response: `move forward 25cm, turn right 15 degrees, move forward 75cm`
- Finish reason: `stop`; completion tokens 21
- Chunk: **COMPLETED**, 3 primitive actions
- End pose: `(1.9108590863137134, 2.091354079448702)`, yaw `175.4597°`
- This end pose matches the stored task30 generation-122 first-chunk end pose
  `(1.9108589887619019, 2.0913543701171875, 175.4597°)`; the stored final
  trace (generation 713) has a different first-response order
  (`75cm, 25cm, turn right`) and ends at `(1.920969, 1.895826)`. The local
  renderer lighting differs slightly from the original evaluator; the action
  mapping and pose composition are consistent.
- Post-chunk observation: `observations/obs_001.png` (full-history request 2
  contains both images).

### Request 2 — blocked, no motion

- Response: `move forward 25cm, turn left 15 degrees, move forward 25cm`
- Finish reason: `stop`; completion tokens 21
- Chunk: **BLOCKED**, `occupied_footprint`
- Blocked check: action index 1 (`turn left 15 degrees`) at
  `(1.661644, 2.111144)`, yaw `177.4597° → 178.4597°`.
- The first forward 25 cm was clear, but the M3-04A planner rejects the
  **whole chunk atomically** when any swept-footprint check fails. No action
  was executed, shortened, or silently deleted. The raw three actions and
  the exact blocked check are preserved in `actions/chunk_02.json`;
  `blocked_actions=3`.
- Blocked-pose evidence: `observations/blocked_02.png`.

The model chose a left turn while still in the doorway; the stored route's
second chunk continued straight for 1.5 m before turning left. The safety
block is therefore a real consequence of the model's earlier turn, not a
model-request or executor error. No retry, no map relaxation and no
mid-chunk decision were performed; the episode terminated on the safety
block as specified.

## 6. Metrics (local implementation, not an official benchmark claim)

The local metric implementation reproduces the stored task30 sample exactly
(NE `1.009775640173991`, SPL `0.9090909745309819`, nDTW
`0.9088223405178714`, TL `5.499999604087586`) in the offline test.

| Metric | Value |
|---|---:|
| NE | 3.7141735386345096 m |
| SR | 0.0 |
| STOP-SR | 0.0 |
| OSR | 0.0 |
| SPL | 0.0 |
| nDTW | 0.5309288112964872 |
| TL | 1.0 m |
| shortest path length | 4.999999999999998 m |
| primitive actions | 3 |
| model calls | 2 |
| collisions | 1 |
| blocked actions | 3 |
| end reason | `COLLISION_BLOCKED` |
| natural STOP | false |
| success | false |

Predicted path, reference path and goal: `trajectory/trajectory.json`;
metrics: `trajectory/metrics.json`.

## 7. Acceptance

| Criterion | Result |
|---|---|
| One full `fine__kujiale_0047_6_1` episode attempted | YES (terminated by safety block) |
| Model STOP emitted | NO |
| Navigation success | NO |
| Multi-turn visual feedback | YES (2 requests, 2 observations) |
| Blocked action recorded with reason | YES (`turn left 15°`, `occupied_footprint`) |
| Blocked actions silently deleted | NO (3 raw actions preserved) |
| Full history without truncation | YES (1 then 2 images; token counts match) |
| Final label | **BLOCKED** |

**BLOCKED** — the episode terminated at a collision/safety block on the
second chunk. This is the task's category for an action/safety blocker.
PASS was not achieved (PASS requires model STOP plus navigation success).
Multi-turn visual feedback was present (2 requests, 2 observations), but the
safety-block termination takes precedence over `PARTIAL_PASS`. No acceptance
criterion was lowered.

## 8. Tests

Command:

```
cd dimos
PYTHONPATH=<worktree>/dimos <dimos-venv>/bin/python -m pytest \
  dimos/navigation/experimental/active_vln/test_task30_closed_loop.py -q
```

Result: **13 passed** (`tests/pytest_m3_04e.log`). Coverage: exact task30
prompt/user assembly; stored-trace token counts 245/366; full history;
strict action space and no truncation of >3 actions; episode budget; STOP
success rule; blocked-action preservation; stale-observation rejection; and
exact reproduction of the stored task30 NE/SR/STOP-SR/OSR/SPL/nDTW/TL.

## 9. Declarations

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

## 10. Evidence index

- `M3_04E_STATUS.json` — machine-readable final status
- `authorization.json` — task-scoped operator authorization record
- `episode_identity.json` — original instruction/pose/goal/reference path
- `model_manifest/` — model identity, hashes, service contract
- `initial_state/` — initial RGB, pose, render preflight
- `requests/`, `responses/` — full request bodies, raw responses, parsed actions
- `observations/` — initial, post-chunk, and blocked observations
- `actions/` — chunk result, plan, collision checks, raw actions
- `trajectory/` — predicted path, reference path, metrics
- `logs/` — vLLM, Isaac service, closed-loop and preflight logs
- `tests/` — pytest log and coverage note
- `preflight/` — local scene/map/render preflight and Isaac RPC check; the
  `dry_run_no_model/` subdirectory is explicitly not the episode

## 11. Limitations

- The local Isaac 5.1 render uses the provided scene and HDR; lighting is not
  pixel-identical to the original evaluator. The first-chunk pose still
  matches the stored generation-122 trajectory exactly.
- The occupancy map is built locally from the USD geometry with the DimOS
  height-clipped full-footprint algorithm; it is reference-only and may be
  more conservative than the original VLNVerse collision map. The blocked
  `turn left 15°` at the doorway is recorded with its exact sweep check and
  was not overridden.
- The local metrics are a reimplementation validated against the stored
  sample, not the official evaluator; no official benchmark result is
  claimed.
- The run used 2 of 12 model requests and 3 of 45 primitive actions because
  the collision/safety block is a terminal condition. No retry was made.