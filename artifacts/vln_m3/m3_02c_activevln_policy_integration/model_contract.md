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
- rejects: empty/unparseable text, unknown verbs, missing units, negative or
  non-integer magnitudes, magnitudes outside the frozen set, more than 3
  sub-actions, empty segments, any action after STOP;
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
- Endpoint/model identity: `begin_run` lists `/v1/models` and requires the
  explicit `activevln` id; wrong/missing identity → `MODEL_IDENTITY_ERROR`.
- Timeout → `TIMEOUT`; other request failures → `ENDPOINT_ERROR`.
- `cancel()` marks the local run cancelled. A late response is discarded with
  `CANCELLED/late_response_discarded`; it never appends history or produces
  actions. The adapter does not claim the remote GPU computation was stopped.
- Non-OK/STOP results end the run; a new `begin_run` is required.
- No `tele_cmd_vel`, `cmd_vel`, arm/renew/stop/cancel robot call, or motion
  stream exists in the adapter.

## 6. Structured result

`PolicyResult.to_dict()` contains run/turn, model identity, observation
identity (envelope/capture/server/epoch/seq/times/image hash/pose/TF/
calibration/run context), raw answer, ordered actions, terminal intent,
status/reason, inference latency, request config, image hashes/sizes, token
usage when actually returned, and error detail. The JSON schema is
`policy_result_schema.json`.
