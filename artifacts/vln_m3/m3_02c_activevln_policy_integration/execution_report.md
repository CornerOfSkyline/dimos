# M3-02C execution report — ActiveVLN policy adapter and preflight

- **Task**: M3-02C-ACTIVEVLN-POLICY-INTEGRATION (Issue #29; parent #25)
- **Rewrite**: M3-02C-REWORK-01 (review comment 7411591248)
- **PR**: #30 (https://github.com/CornerOfSkyline/dimos/pull/30)
- **Branch**: `task/m3-02c-activevln-policy-integration`
- **Base**: `main` @ `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b` (M3-02B merge)
- **Reviewed Head**: `c7d7feae015475a2d30c26bc296fbd808cb360ed`
- **Previous Implementation**: `943657bc0f65225ec7b8475751a643af1dedcb1a`
- **Implementation SHA (REWORK-01)**: `597e916e5d3a2dc5ab76664e25d2609aa03f52ed`
- **Head SHA (report convention)**: `597e916e5d3a2dc5ab76664e25d2609aa03f52ed`
- **C-01**: **PASS**
- **C-02**: **REVIEW_READY**
- **C-03**: **NOT_RUN_NOT_AUTHORIZED**
- **Task Status**: **FIXTURE_INFERENCE_NOT_AUTHORIZED**
- **Execution Status (schema)**: **PARTIAL**
- **Merge Authorization**: NOT AUTHORIZED

## Outcome

REWORK-01 is limited to the four reviewed defects. No real model request was
made, no model was loaded or reloaded, the vLLM service was not restarted or
reconfigured, and no simulation, motion, `cmd_vel`/`tele_cmd_vel`, arm, renew
or stop operation was performed.

- **R1 — Run lifecycle and in-flight isolation** (`policy_adapter.py`):
  each run has a monotonic generation; each request has an immutable context
  (run id, generation, instruction, conversation snapshot, ordered turn id,
  cancel event). At most one request is in flight. A new run is refused with
  `RUN_STATE_ERROR/request_in_flight` until the old request retires (the
  review's permitted simpler option), so a late success or exception cannot
  change a newer run's state, history, turn or actions. Reservation, cancel,
  valid-response commit, history append and in-flight release are atomic
  under one lock; the lock is never held across the network. Turn ids are
  unique and ordered; a second concurrent step is refused with
  `RUN_STATE_ERROR/concurrent_step`.
- **R2 — Actual SDK boundary**: model listing and inference use explicit
  finite timeouts (15 s / 120 s) and `with_options(max_retries=0)`. The real
  `openai.APITimeoutError` is classified as `TIMEOUT` (verified offline over
  the actual OpenAI SDK + `httpx.MockTransport`, one transport call).
  `response.model` must equal `activevln`; `finish_reason` must be `stop`;
  tool calls, truncation and incomplete answers are `INVALID_RESPONSE` with
  no partial actions. Response id, finish reason, raw output, actual elapsed
  latency and usage are recorded. The C-03 entry requires the verified
  checkpoint manifest digest and the matching endpoint/model; `/v1/models`
  is a serving-name check, not byte-level weight proof.
- **R3 — Strict action total**: STOP counts in the same 3-action budget.
  2 moves + STOP pass; 3 moves pass; 3 moves + STOP fail; an action after
  STOP fails; invalid output returns no partial actions. The legacy skill
  parser was not modified.
- **R4 — Historical fixture identity and real inference entry**: the new
  `fixture_loader.py` reads the original `m3_02b.observation/1` records,
  verifies the retained raw RGB, and preserves original envelope id, server
  id, session epoch, seq, capture wall/sim, receipt wall/monotonic, client
  publish clock and evidence Git SHA/paths. It derives schema `/2`
  `ModelObservation` identity and records the explicit source→derived
  envelope/capture mapping plus a replay clock. No invented `static-c03`
  server id and no current-time receipt is used. All three cases pass
  offline through Loader→Binder→Adapter→actual-SDK MockTransport with the
  real retained RGB and separate original RGB / JPEG SHA-256.
  `c03_fixture_inference.py` reuses the same loader and adapter; its offline
  `--plan` was run, and `--execute` is gated on an authorization file that
  was not supplied. Rejection `PolicyResult`s retain the attempted
  observation id and reason. `run/static/` is unchanged.
- **C-01 wording correction**: the ActiveVLN non-weight list is 12 files, not
  11; `.gitattributes` (`34448b82c17d60fec9b65b1f093c115ddbaadc04beb1b0140b6bfed2e012a930`,
  1570 bytes) was previously omitted. Its hash now matches the M3-02A
  manifest. The full model hash job was not rerun.

## Acceptance matrix

| ID | Condition | Status | Evidence |
|---|---|---|---|
| C1 | Frozen model identity matches M3-02A | **PASS** | `model_identity.json`: four weight SHA-256, 12 non-weight files incl. `.gitattributes`; digest `5d0a42ca…` identical; full hash job not rerun |
| C2 | Rights/weights-use position recorded; no use beyond the position | **PASS** | `model_rights_position.md/json`: Apache-2.0 project code, no checkpoint license, qwen-research base, internal non-commercial research only, no redistribution; C-03 remains separately authorized |
| C3 | Model input from an accepted, traceable ModelObservation | **PASS (offline)** | `fixture_loader.py` + three frozen cases; original schema/1 identity preserved; derived schema/2 mapping recorded; no real inference |
| C4 | Preprocessing/prompt/history match the ActiveVLN contract | **PASS** | existing `SYSTEM_PROMPT`/`PROMPT_TEMPLATE`/`_image_to_data_url`; per-run isolated history; 320×240 retained RGB processed without upscaling |
| C5 | Real ActiveVLN fixture inference | **NOT_RUN** | C-03 not authorized; no request/response record; runner `--execute` gated and not invoked |
| C6 | Strict structured Policy Result; STOP vs invalid distinct | **PASS** | strict parser tests incl. STOP budget; `policy_result_schema.json` with response id/finish reason/attempted observation id |
| C7 | Timeout/cancel/late/invalid/run-isolation tests | **PASS** | deterministic paused-A/cancel/attempt-B/late-A success and exception tests; concurrent step; cancel-vs-commit; actual SDK timeout/no-retry; binder exception release |
| C8 | Existing ActiveVLN/StreamVLN, navigation auth and observation regressions | **PASS** | 45 existing VLN tests, 185 isaac_go2 tests, 102 navigation/auth regressions, Ruff clean |
| C9 | No motion, no new sim run, no training/RLinf/real robot/V2; frozen resources unchanged | **PASS** | no motion/stream/arm calls; no sim started; model and M3-02B evidence unchanged; `run/static` unchanged |

## Tests and gates (real executions)

| # | Check | Result | Log |
|---|---|---|---|
| 1 | policy adapter + fixture tests (REWORK-01) | **58 passed** (49 adapter + 9 fixture) | `logs/rework01_adapter_fixture_tests.log` |
| 2 | existing ActiveVLN + StreamVLN tests | **45 passed** | `logs/c08_existing_vln_tests.log` |
| 3 | Isaac Go2 full offline suite | **185 passed** | `logs/isaac_go2_suite.log` |
| 4 | navigation/authorization regressions | **102 passed** | `logs/navigation_regressions.log` |
| 5 | Ruff (active_vln + isaac_go2) | all checks passed | `logs/ruff_gate.log` |
| 6 | C-03 runner offline plan | exit 0, `PLAN_READY`, no client/request | `logs/rework01_c03_runner_plan.log` |
| 7 | real ActiveVLN fixture inference | **NOT_RUN** (C-03 unauthorized) | — |
| 8 | report schema validation | PASS (after the report-only commit) | completion reply |

Commands (run from `dimos/`; venv is
`/home/zjf/workspace/dimos_ws/dimos/.venv` because the task worktree has no
own `.venv`):

```bash
.venv/bin/python -m pytest \
  dimos/navigation/experimental/active_vln/test_policy_adapter.py \
  dimos/navigation/experimental/active_vln/test_fixture_inference.py -q
.venv/bin/python -m pytest \
  dimos/navigation/experimental/active_vln/test_active_vln.py \
  dimos/navigation/experimental/stream_vln/test_stream_vln.py -q
.venv/bin/python -m pytest dimos/simulation/isaac_go2/ -q
.venv/bin/python -m pytest \
  dimos/navigation/experimental/test_auth_gate_matrix.py \
  dimos/navigation/experimental/test_execution_adapter.py \
  dimos/navigation/experimental/test_recovery_supervisor.py \
  dimos/navigation/experimental/test_vln_task.py \
  dimos/robot/unitree/go2/test_connection.py -q
.venv/bin/ruff check dimos/navigation/experimental/active_vln/ \
  dimos/simulation/isaac_go2/
.venv/bin/python -m \
  dimos.navigation.experimental.active_vln.c03_fixture_inference --plan
```

The reproducible real C-03 command (not executed) is:

```bash
cd dimos
.venv/bin/python -m \
  dimos.navigation.experimental.active_vln.c03_fixture_inference --execute \
  --authorization <operator-authorization.json> \
  --output-dir artifacts/vln_m3/m3_02c_activevln_policy_integration/c03_run
```

The authorization file must contain `c03_authorized=true`,
`rights_position_acknowledged=true`, a non-empty `operator`, the verified
`weights_manifest_sha256` `5d0a42ca…`, `model=activevln` and
`endpoint=http://localhost:8003/v1`. Without it the runner exits
`NOT_AUTHORIZED` before constructing a client or writing evidence.

## R1 deterministic tests

`test_new_run_refused_while_in_flight_late_success_discarded` and
`..._late_exception_discarded` pause request A, cancel it, attempt run B
(refused with `request_in_flight`), then release A: the late success/exception
is `CANCELLED`, produces no actions and does not append history; B only
starts after A retires. `test_concurrent_step_on_one_run_is_refused` verifies
a second step makes no model call. `test_cancel_after_commit_does_not_rewrite_history`
and `test_adapter_cancel_discards_late_response` cover the two cancel/commit
orders. `test_turn_id_must_be_the_next_ordered_turn` and
`test_binder_exception_releases_in_flight_request` cover ordering and
in-flight release on a binding exception.

## R2 boundary tests

`test_real_sdk_boundary_offline_success` and
`test_real_sdk_boundary_offline_timeout_no_retry` use the actual `openai`
client with `httpx.MockTransport`; the timeout case proves one transport
attempt (`max_retries=0`) and `TIMEOUT`. `test_adapter_uses_explicit_timeouts_and_no_retries`
asserts both `with_options` calls. `test_adapter_rejects_response_model_mismatch`,
`test_adapter_rejects_non_stop_finish_and_tool_calls` and
`test_adapter_records_response_identity_and_usage` cover response validation
and metadata. Fake-client unit tests remain.

## C-01 evidence

- `model_identity.json` — repo/revision, resolved snapshot, four shard sizes
  and SHA-256, manifest digest, 12 non-weight hashes including
  `.gitattributes`, config/generation/tokenizer/processor/chat-template and
  index hashes.
- `model/nonweight.sha256` — 12 files including `.gitattributes`.
- `logs/c01_hash_comparison.log` — original values plus the REWORK-01
  `.gitattributes` verification (no full rerun).
- `model_rights_position.md/json` — project code Apache-2.0; RL checkpoint and
  SFT ancestor no declared license; base `qwen-research`; data lineage; the
  operator's internal non-commercial research position; no redistribution.
- `inference_environment.json` — service PID `285680`, launch args, load log,
  resolved model root, `/v1/models` id `activevln`, GPU 1 UUID
  `GPU-90119126…`, worker PID 287240 / 41,492 MiB, software versions.
- Identity limitation recorded: weights were not rehashed from GPU memory;
  identity is established by launch args + load log + resolved root + frozen
  file hashes, not by `/v1/models` alone.

## R4 evidence

- `dimos/dimos/navigation/experimental/active_vln/fixture_loader.py` — loader
  with source schema/1 → derived schema/2 mapping, original identity and
  evidence Git SHA (`735518e…`)/paths, replay clock derived only from the
  original capture/receipt clocks.
- `dimos/dimos/navigation/experimental/active_vln/c03_fixture_inference.py` —
  gated real inference entry reusing the same loader and adapter.
- `fixture_manifest.json` — three cases with original and derived envelope
  ids, capture ids, server/epoch/seq, receipt clocks and replay clock;
  `c03_status=NOT_RUN_NOT_AUTHORIZED`, empty requests/responses.
- `logs/rework01_c03_runner_plan.log` — offline plan for all three cases;
  contains no request/response record.
- `logs/rework01_fixture_offline_results.json` — explicitly labelled offline
  MockTransport (not C-03) per-case results with original RGB and encoded
  JPEG SHA-256 for all three retained cases.
- `test_fixture_inference.py` — identity preservation, three-case
  Loader→Binder→Adapter→SDK path with retained RGB, rejection attempted-id,
  and unauthorized runner gate tests (9 passed).

## C-03 status

`fixture_manifest.json` records the three planned cases as
`NOT_RUN_NOT_AUTHORIZED` with empty `requests`/`responses`. No request,
response, Policy Result or mock substitute for a real request was produced.
C5 is **NOT_RUN** and M3-02C is not declared fully accepted. The runner plan
is offline evidence only.

## Scope compliance

No real `/v1/chat/completions` call; no model load/reload; no vLLM
restart/config change; no GPU service modification; no Isaac Sim/MuJoCo
start; no use or modification of the running cockpit smoke stack; no motion,
`cmd_vel`/`tele_cmd_vel`, arm/renew/stop; no modification of accepted M3-02B
modules, existing ActiveVLN/StreamVLN skills or the legacy parser; no model
download/training/RLinf/Ray/V2/real robot; no PR #11/#12 changes; no branch
deletion/force push/self-merge/reviewer-gate change. `run/static/` is
unchanged.

## Required user actions

- Independent re-review of PR #30 at the new REWORK-01 head; merge remains
  **NOT AUTHORIZED**.
- C-03 requires a separate explicit operator authorization after accepting
  the recorded rights position and confirming the GPU/service.
- M3-02D remains separately authorized.
