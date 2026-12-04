# M3-02C — ActiveVLN model contract

- **Checkpoint**: `Arvil/Qwen2.5-VL-3B_rl_r2r_4000` @
  `160987313e3e869705f42400d1b8f28177044518`
- **Served model**: `activevln` at `http://localhost:8003/v1` (OpenAI-compatible
  vLLM, `max_model_len=32768`, `max_pixels=80000`)
- **Adapter**: `dimos/navigation/experimental/active_vln/policy_adapter.py`
  (new, minimal; existing skill/runtime untouched)

## 1. Prompt and conversation

The adapter reuses the existing ActiveVLN skill constants:

- `SYSTEM_PROMPT` — the frozen action grammar (forward 25/50/75 cm; left/right
  15/30/45 degrees; up to 3 actions per answer).
- `PROMPT_TEMPLATE` — `Instruction: {instruction}\nDecide your next action.
  You can take up to 3 actions at a time, separated by ', '.`

One `begin_run(instruction)` owns one conversation. Content order:

1. system text (`SYSTEM_PROMPT`);
2. per valid turn: user message `[Initial Observation]:` or `After that, the
   observation is:` + image data URL + instruction prompt, then the assistant
   raw answer.

Only a valid parsed answer is appended to the conversation. Rejected
observations, failed/invalid responses, timeouts and cancelled/late responses
are never appended. A new run starts from a fresh conversation; no history
crosses runs.

## 2. Image preprocessing

`ModelObservation` → `Image(format=RGB, ts=image_ts, frame_id=...)` →
existing `_image_to_data_url(image, max_pixels=80000)`:

- RGB channel order preserved (the helper only flips when the message format
  is BGR);
- JPEG quality 90;
- smart resize to the 80,000-pixel budget, dimensions multiples of 28 where
  downscaling applies;
- no latest-image fallback: the bytes are the exact accepted event bytes.

The adapter records the original RGB SHA-256, the JPEG SHA-256, JPEG byte
count, input dimensions, processed dimensions and the max-pixels setting.

## 3. Request parameters

| Parameter | Value |
|---|---|
| model | `activevln` (explicit; no first-model fallback) |
| temperature | 0.2 |
| top_p | 0.8 |
| max_completion_tokens | 512 |
| request timeout | 120 s (configurable; explicit finite) |
| metadata (`/v1/models`) timeout | 15 s (explicit finite) |
| SDK retries | 0 (`with_options(max_retries=0)`) |
| image budget | 80,000 pixels |

The checkpoint's own `generation_config.json` has `temperature=1e-06`; that is
the checkpoint publication default, not the adapter's sampling request. The
adapter records its actual request parameters in every Policy Result.

## 4. Action grammar and strict Isaac-path validation

Frozen action space: STOP; forward 25/50/75 cm; turn left 15/30/45 degrees;
turn right 15/30/45 degrees; at most 3 sub-actions per answer.

`parse_actions_strict`:

- accepts comma/semicolon-separated, case-insensitive actions with the frozen
  magnitudes and units (`cm`/`centimeters`; `degrees`/`deg`/`°`);
- allows `stop` as the final element (actions before it are ordered actions);
- counts the terminal STOP inside the same 3-action budget: 2 moves + STOP
  and 3 moves are legal, 3 moves + STOP is rejected;
- rejects: empty/unparseable text, unknown verbs, missing units, negative or
  non-integer magnitudes, magnitudes outside the frozen set, more than 3
  total actions (STOP counted), empty segments, any action after STOP;
- returns no partial action list on error and never clamps, defaults or
  silently drops/truncates;
- distinguishes a legal STOP (`status=STOP`, `terminal=true`) from an invalid
  output (`status=INVALID_RESPONSE`, no actions).

No action is executed in M3-02C.

## 5. Failure, cancellation and observation binding

- The public request path is `step_from_binder`; it consumes the exact
  `ModelObservation` through `ObservationBinder` before building a request.
  A rejection (duplicate, stale, cross-session, etc.) yields
  `INVALID_OBSERVATION` with the binder reason and makes no model call.
- Endpoint/model identity: `begin_run` lists `/v1/models` with an explicit
  finite 15 s timeout and requires the explicit `activevln` id; wrong/missing
  identity → `MODEL_IDENTITY_ERROR`. This listing is a serving-name check,
  not byte-level weight proof; the checkpoint identity is the verified
  manifest digest in `model_identity.json`.
- Every inference response is validated: `response.model` must equal
  `activevln`, `finish_reason` must be `stop`, and `tool_calls` must be empty;
  truncated/incomplete/tool-call answers are `INVALID_RESPONSE` with no
  partial actions. `response.id`, `finish_reason`, raw content, actual
  elapsed latency and usage (when returned) are recorded.
- The actual OpenAI `APITimeoutError` is classified as `TIMEOUT` (built-in
  `TimeoutError` is also accepted); other request failures are
  `ENDPOINT_ERROR`. SDK automatic retries are disabled, so one Policy Result
  corresponds to one transport attempt.
- Run lifecycle: each run has a monotonic generation; every inference has an
  immutable context (run id, generation, instruction, conversation snapshot,
  ordered turn id, cancel event). At most one request is in flight. A new run
  is refused (`RUN_STATE_ERROR/request_in_flight`) until the old request
  retires, so a late success or exception cannot mutate a newer run, its
  history, turn counter or actions. Reservation, cancellation, valid-response
  commit, history append and in-flight release are atomic under one lock; the
  lock is never held across the network call.
- `cancel()` marks the local run cancelled. A late response is discarded with
  `CANCELLED/late_response_discarded`; it never appends history or produces
  actions. The adapter does not claim the remote GPU computation was stopped.
- Non-OK/STOP results end the run; a new `begin_run` is required. A second
  concurrent `step_from_binder` on one run is refused with
  `RUN_STATE_ERROR/concurrent_step`; turn ids are unique and ordered.
- No `tele_cmd_vel`, `cmd_vel`, arm/renew/stop/cancel robot call, or motion
  stream exists in the adapter.

## 6. Structured result

`PolicyResult.to_dict()` contains run/turn, model identity, observation
identity (envelope/capture/server/epoch/seq/times/image hash/pose/TF/
calibration/run context), raw answer, ordered actions, terminal intent,
status/reason, inference latency, request config, image hashes/sizes, token
usage when actually returned, response id, finish reason, attempted
observation id (for rejected bindings) and error detail. The JSON schema is
`policy_result_schema.json`.

## 7. Historical fixture loader and C-03 entry

`fixture_loader.py` loads only the three predeclared cases from the frozen
`m3_02b.observation/1` static run. It verifies the retained raw RGB SHA-256,
the original envelope ID, server ID, session epoch, observation seq, capture
wall/sim, receipt wall/monotonic, client publish clock and the evidence Git
SHA/paths (`735518e…`, M3-02B static run). It derives a schema `/2`
`ObservationEnvelope`/`ModelObservation` and records both the source and
derived envelope/capture IDs plus an explicit replay clock. It never invents
a server id (`static-c03` is not used) and never substitutes current time for
a receipt clock.

`c03_fixture_inference.py` is the real inference entry. `--plan` is offline
and verifies the identity digest, rights document, schema/template and exact
frozen cases; it constructs no client and makes no network request.

REWORK-02/03 add a versioned `c03_authorization.schema.json` and an explicitly
unauthorized template. An authorization binds the exact code SHA and clean
worktree, fixture manifest SHA, frozen case IDs/instructions/envelopes/image
hashes, request-config digest, model repo/revision/weights digest, model
identity file SHA, rights-position file SHA, served model, endpoint and
authorized GPU UUIDs, with limits of 3 cases / 1 request per case / 3 total /
0 retries and no action/config changes. The runner checks the runtime code SHA
and worktree itself, not just the file's declaration.

Before any client is constructed, the runner performs a read-only preflight:
actual `/proc/net/tcp`/`tcp6` listener addresses and PID (only IPv4/IPv6
loopback, never wildcard or non-loopback), process executable/cmdline and
`vllm.entrypoints.openai.api_server`, explicit `--host`/`--port` checks,
resolved model path against the model identity, GPU inventory and the
service/worker GPU UUIDs against the authorization, and only then
`/v1/models`. Model files are checked against the pinned
`model/integrity_manifest.json` plus the pinned `weights.sha256` and
`nonweight.sha256` manifests: exact 4-weight/12-non-weight set, size,
SHA256, regular-file/symlink type and symlink targets restricted to the
approved HF model cache blobs; a post-check stat snapshot detects changes
before inference. Any ambiguity, hash mismatch, extra/missing file or probe
failure is `PREFLIGHT_FAILED` with no client, chat request, output directory
or evidence file.
The actual Chat Completions attempt is counted by a delegating client wrapper,
so `COMPLETED` requires exactly one real request and response for each of the
three cases. `--execute` was not invoked in REWORK-02 and
`fixture_manifest.json` remains `NOT_RUN_NOT_AUTHORIZED`.
