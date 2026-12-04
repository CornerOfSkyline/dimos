# M3-02C — ActiveVLN policy adapter and preflight (C-03 gated)

- **Task**: M3-02C-ACTIVEVLN-POLICY-INTEGRATION (Issue #29; parent M3-02 #25)
- **Base**: `main` @ `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- **Status**: C-01 **PASS**; C-02 **PASS** (REWORK-01 accepted);
  **C-03 NOT_RUN_NOT_AUTHORIZED**; REWORK-02 authorization gate and
  read-only preflight **IMPLEMENTED**; real inference **NOT RUN**; merge NOT
  AUTHORIZED.
- **Branch**: `task/m3-02c-activevln-policy-integration`

## 1. C-01 — model, rights and service preflight

- Frozen checkpoint `Arvil/Qwen2.5-VL-3B_rl_r2r_4000` @
  `160987313e3e869705f42400d1b8f28177044518` re-verified: all four weight
  SHA-256 and all 12 non-weight file hashes (including `.gitattributes`,
  `34448b82…`, previously omitted from the 11-file recount) match the M3-02A
  manifest; the ActiveVLN subset weight-manifest digest is identical
  (`5d0a42ca…`). The full model hash job was not rerun.
- Rights position recorded: ActiveVLN project code is Apache-2.0; the RL
  checkpoint and its SFT ancestor declare no license; the base model is
  `qwen-research` licensed; internal non-commercial research only, no weight
  redistribution, residual risk recorded. C-03 remains a separate decision.
- Existing `:8003` vLLM service identity verified from PID 285680 launch
  arguments, the load log (4 shards, 38.31 s, 7.16 GiB), the resolved model
  root, `/v1/models` id `activevln`, GPU 1 UUID `GPU-90119126…`, worker PID
  287240 / 41,492 MiB and software versions. `/v1/models` alone was not
  accepted as weight proof; loaded weights were not rehashed from GPU memory.

## 2. C-02 — minimal policy adapter

New `dimos/navigation/experimental/active_vln/policy_adapter.py`:

- `begin_run(instruction)` / `step_from_binder(...)` / `cancel()` /
  `identity()`;
- consumes an accepted `ModelObservation` through `ObservationBinder`; no
  latest-image fallback and no hash-only binding;
- reuses `SYSTEM_PROMPT`, `PROMPT_TEMPLATE` and `_image_to_data_url`
  (RGB, JPEG, max_pixels 80000);
- per-run generation and immutable request context; one in-flight request;
  reservation, cancel, valid-response commit, history append and release are
  atomic under one lock (never held across the network); a new run is refused
  until an old request retires, so late successes/exceptions cannot touch a
  newer run; ordered unique turn ids; a second concurrent step is refused;
  isolated conversation per run; only valid turns enter history;
- strict frozen action parser: 25/50/75 cm, 15/30/45°, max 3 total actions
  with STOP counted (2 moves + STOP and 3 moves pass; 3 moves + STOP fails);
  rejects negatives, wrong units, unknown actions, empty segments, actions
  after STOP and overflow; invalid output returns no partial actions;
- structured `PolicyResult` with model/observation identity, raw answer,
  ordered actions, terminal intent, status/reason, latency, request config,
  RGB/JPEG hashes and processed dimensions, response id, finish reason and
  attempted observation id;
- real SDK boundary: explicit 15 s model-listing and 120 s inference
  timeouts, `max_retries=0`, actual `openai.APITimeoutError` classified as
  `TIMEOUT`; `response.model` must match `activevln`, `finish_reason` must be
  `stop`, tool calls/truncation are rejected; response id/finish reason/
  usage/latency recorded. No motion interface.
- historical fixture loader (`fixture_loader.py`) preserves original
  schema/1 envelope id, server id, epoch, seq, capture/receipt clocks, RGB
  hash and evidence Git SHA/paths; derives schema/2 identity with an explicit
  source→derived mapping and replay clock; no invented server id or current
  time. The gated `c03_fixture_inference.py` entry reuses the same loader and
  adapter; its offline plan was run, `--execute` was not.

The accepted observation/connection/protocol/server/native-backend modules
and the existing ActiveVLN/StreamVLN skills are unchanged.

## 3. REWORK-02 — C-03 authorization and preflight gate

REWORK-02 (stacked on PR #30 head `84163c6`) does not run C-03. It adds:

- `c03_authorization.schema.json` / `c03_authorization.template.json` — strict
  versioned binding to code SHA + clean worktree, manifest SHA, exact frozen
  cases, request-config digest, model repo/revision/weights digest, model
  identity/rights document SHA, served model/endpoint, authorized GPU UUIDs,
  and explicit 3-case / 1-request-per-case / 3-request / 0-retry / no-action
  limits. The template is intentionally unauthorized.
- read-only preflight in `c03_fixture_inference.py`: listening PID, process
  executable/cmdline and vLLM entrypoint, resolved model path, GPU
  inventory/UUIDs and service-worker membership, then `/v1/models`.
  `/v1/models` is never used as the sole identity proof.
- an instrumented delegating client and state machine distinguishing
  `NOT_AUTHORIZED`, `PREFLIGHT_FAILED`, `NOT_RUN`, `REQUEST_ATTEMPTED`,
  `INFERENCE_COMPLETED`, `POLICY_ERROR`, `TIMEOUT`, `ENDPOINT_ERROR`,
  `PARTIAL` and `COMPLETED`. `COMPLETED` requires one real Chat Completions
  request and response per case; `begin_run`/model-list/MockTransport success
  alone is never completion.
- zero side effects before authorization: no client, no model-list or chat
  request, no output directory and no request/response evidence.

## 4. C-03 — not authorized

Three single-turn cases from the preserved static Isaac evidence are
predeclared in `fixture_manifest.json` (`NOT_RUN_NOT_AUTHORIZED`, empty
requests/responses) with original and derived envelope/capture identity and
the replay clock. The three cases pass offline through
Loader→Binder→Adapter→Fake SDK with the real retained RGB. The runner
`--plan` was verified offline; `--execute` requires an authorization file and
was not invoked. No model request, response, Policy Result or mock substitute
for a real request was produced. C5 is NOT_RUN; M3-02C is not accepted.

## 5. Gates

| Gate | Result |
|---|---|
| adapter + fixture tests (REWORK-01 preserved) | **58 passed** (49 adapter + 9 fixture) |
| REWORK-02 authorization/preflight/state tests | **49 passed** |
| existing ActiveVLN + StreamVLN | **45 passed** |
| isaac_go2 suite | **185 passed** |
| navigation/authorization regressions | **102 passed** |
| Ruff (active_vln + isaac_go2) | clean |
| C-03 runner `--plan` (offline) | exit 0, `PLAN_READY`, no client |
| C-03 `--execute` without authorization | exit 2, `NOT_AUTHORIZED`, no output dir/client |
| real fixture inference | **NOT_RUN** (C-03 unauthorized) |

Evidence: `artifacts/vln_m3/m3_02c_activevln_policy_integration/`.

## 6. Required next actions

- Independent review of the stacked REWORK-02 PR #31 at its final head;
  merge of PR #30/#31 is NOT AUTHORIZED.
- To satisfy C5, separately authorize real fixture inference after explicitly
  accepting the recorded rights position and confirming GPU/service. The
  authorization template is not usable as-is.
- M3-02D remains separately authorized.
