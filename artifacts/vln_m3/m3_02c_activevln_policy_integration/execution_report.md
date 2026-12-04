# M3-02C execution report — ActiveVLN policy adapter and preflight

- **Task**: M3-02C-ACTIVEVLN-POLICY-INTEGRATION (Issue #29; parent #25)
- **PR**: #30 (https://github.com/CornerOfSkyline/dimos/pull/30)
- **Branch**: `task/m3-02c-activevln-policy-integration`
- **Base**: `main` @ `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b` (M3-02B merge)
- **Implementation SHA**: `943657bc0f65225ec7b8475751a643af1dedcb1a`
- **Head SHA (report convention)**: `a2d4e83d5b066e58d7ad146b1acaf0e14be1a16c`
- **Execution Status (schema)**: **PARTIAL**
- **Task Status**: **FIXTURE_INFERENCE_NOT_AUTHORIZED**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

C-01 and C-02 are complete. C-03 real ActiveVLN fixture inference is **not
authorized** in this execution and was **not run**:

- C-01: the frozen checkpoint was re-verified (weights, index, config,
  tokenizer, processor, chat template) against the M3-02A manifest; the
  weights-use position was recorded; the existing :8003 vLLM service identity
  was verified from launch arguments, the load log, the resolved model root,
  `/v1/models`, GPU UUID/memory and software versions.
- C-02: a minimal `ActiveVlnPolicyAdapter` was added. It consumes a
  binder-accepted M3-02B `ModelObservation`, reuses the existing prompt and
  image preprocessing, keeps isolated per-run conversation history, validates
  the frozen action space strictly, and returns a structured `PolicyResult`.
  It has no motion path and does not modify the accepted observation,
  connection or skill modules.
- C-03: `fixture_manifest.json` records the three planned cases as
  `NOT_RUN_NOT_AUTHORIZED`; no request/response/Policy Result was fabricated.

## Acceptance matrix

| ID | Condition | Status | Evidence |
|---|---|---|---|
| C1 | Frozen model identity matches M3-02A | **PASS** | `model_identity.json`; all four weight SHA-256 and non-weight hashes match; ActiveVLN subset manifest digest `5d0a42ca…` identical |
| C2 | Rights/weights-use position recorded; no use beyond the position | **PASS** | `model_rights_position.md/json`: Apache-2.0 project code, no checkpoint license, qwen-research base, internal non-commercial research only, no redistribution, C-03 not authorized |
| C3 | Model input from an accepted, traceable ModelObservation | **PASS (offline)** | adapter tests use binder-accepted synthetic payloads and the preserved static fixture RGB/envelope with a fake model; no real inference |
| C4 | Preprocessing/prompt/history match the ActiveVLN contract | **PASS** | reuses `SYSTEM_PROMPT`, `PROMPT_TEMPLATE`, `_image_to_data_url` (max_pixels 80000, RGB, JPEG); per-run isolated history tests |
| C5 | Real ActiveVLN fixture inference | **NOT_RUN** | C-03 not authorized; no request/response records; no mock substituted |
| C6 | Strict structured Policy Result; STOP vs invalid distinct | **PASS** | strict parser tests; `status=STOP` vs `INVALID_RESPONSE`; `policy_result_schema.json` |
| C7 | Timeout/cancel/late/invalid/run-isolation tests | **PASS** | adapter timeout, endpoint error, cancel late-response, duplicate observation, invalid response, run isolation tests |
| C8 | Existing ActiveVLN/StreamVLN, navigation auth and observation regressions | **PASS** | 45 existing VLN tests, 185 isaac_go2 tests, 102 navigation/auth regressions, Ruff clean |
| C9 | No motion, no new sim run, no training/RLinf/real robot/V2; frozen resources unchanged | **PASS** | no motion/stream/arm calls; no sim started by this task; model and M3-02B evidence unchanged |

## Tests and gates (real executions)

| # | Check | Result | Log |
|---|---|---|---|
| 1 | policy adapter offline tests | **30 passed** | `logs/c02_adapter_tests.log` |
| 2 | existing ActiveVLN + StreamVLN tests | **45 passed** | `logs/c08_existing_vln_tests.log` |
| 3 | Isaac Go2 full offline suite | **185 passed** | `logs/isaac_go2_suite.log` |
| 4 | navigation/authorization regressions | **102 passed** | `logs/navigation_regressions.log` |
| 5 | Ruff (active_vln + isaac_go2) | all checks passed | `logs/ruff_gate.log` |
| 6 | real ActiveVLN fixture inference | **NOT_RUN** (C-03 unauthorized) | — |
| 7 | report schema validation | PASS (after report commit) | completion reply |

## C-01 evidence

- `model_identity.json` — repo/revision, resolved snapshot, four shard sizes
  and SHA-256, manifest digest, index total size, config/generation/tokenizer/
  processor/chat-template hashes.
- `model_rights_position.md/json` — project code Apache-2.0; RL checkpoint and
  SFT ancestor no declared license; base `qwen-research`; data lineage; the
  operator's internal non-commercial research position; no redistribution.
- `inference_environment.json` — service PID `285680` (started
  2026-12-01T10:34:57+08:00), launch args, load log (4 shards, 38.31 s,
  7.16 GiB, port 8003), resolved model root, `/v1/models` id `activevln`,
  GPU 1 UUID `GPU-90119126…`, worker PID 287240 / 41,492 MiB, software
  versions.
- `logs/service_inspection.log`, `logs/c01_model_metadata.log`,
  `logs/c01_hash_comparison.log`.
- Identity limitation recorded: the weights were not rehashed from GPU memory;
  identity is established by launch args + load log + resolved root + frozen
  file hashes, not by `/v1/models` alone.

## C-02 implementation

- New: `dimos/navigation/experimental/active_vln/policy_adapter.py`,
  `test_policy_adapter.py`.
- Boundary: `begin_run(instruction)`, `step_from_binder(binder, envelope_id,
  …)`, `cancel()`, `identity()`.
- Request: existing system prompt/template/data-URL helper; explicit model id
  `activevln`; temperature 0.2, top_p 0.8, max_completion_tokens 512, finite
  120 s timeout.
- Strict parser: frozen 25/50/75 cm and 15/30/45° only; max 3 sub-actions;
  rejects negatives, wrong units, unknown actions, empty segments, actions
  after STOP and over-budget lists; never clamps/defaults/drops.
- Result: `PolicyResult` with run/turn, model and observation identity, raw
  answer, ordered actions, terminal intent, status/reason, latency, request
  config, RGB/JPEG hashes and processed dimensions, usage when returned.
- Failure/cancel: invalid observation → `INVALID_OBSERVATION` (no model call);
  wrong served model → `MODEL_IDENTITY_ERROR`; timeout → `TIMEOUT`; request
  failure → `ENDPOINT_ERROR`; cancel/late → `CANCELLED` with local response
  discarded and no history append.
- No motion interface: no `tele_cmd_vel`/`cmd_vel`, no arm/renew/stop, no skill
  loop.

## C-03 status

`fixture_manifest.json` predeclares three single-turn cases from the preserved
static evidence (seq 0/1/2, exact envelope IDs and raw-frame SHA-256) with
`c03_status=NOT_RUN_NOT_AUTHORIZED`, empty `requests`/`responses`, and the
acceptance rule that invalid output is a POLICY_ERROR, not a reason to retry
until a desired action appears. No inference was executed and no inference
record exists.

## Scope compliance

No modification to `observation.py`, `connection.py`, `protocol.py`,
`server.py`, `native_backend.py`; no motion/`tele_cmd_vel`/`cmd_vel`; no
arm/renew/stop/cancel; no sim started by this task (a pre-existing read-only
Isaac cockpit smoke stack from the previous operator test was left untouched);
no training/RLinf/V2/real robot; no model download; no PR #11/#12 changes; no
branch deletion; no merge.

## Required user actions

- Independent review of the C-01/C-02 PR; merge remains NOT AUTHORIZED.
- To obtain C5, the operator must separately authorize real fixture inference
  after explicitly accepting the recorded rights position and confirming the
  GPU/service. Until then M3-02C is **not** fully accepted.
- M3-02D remains separately authorized.
