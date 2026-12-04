# M3-02C — ActiveVLN policy adapter and preflight (C-03 gated)

- **Task**: M3-02C-ACTIVEVLN-POLICY-INTEGRATION (Issue #29; parent M3-02 #25)
- **Base**: `main` @ `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- **Status**: C-01/C-02 complete; **C-03 NOT_RUN_NOT_AUTHORIZED**;
  report schema `PARTIAL`; merge NOT AUTHORIZED.
- **Branch**: `task/m3-02c-activevln-policy-integration`

## 1. C-01 — model, rights and service preflight

- Frozen checkpoint `Arvil/Qwen2.5-VL-3B_rl_r2r_4000` @
  `160987313e3e869705f42400d1b8f28177044518` re-verified: all four weight
  SHA-256 and every non-weight file hash match the M3-02A manifest; the
  ActiveVLN subset weight-manifest digest is identical (`5d0a42ca…`).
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
- isolated conversation per run; only valid turns enter history; rejected
  observations, invalid answers, timeouts and late responses are not appended;
- strict frozen action parser: 25/50/75 cm, 15/30/45°, max 3 sub-actions;
  rejects negatives, wrong units, unknown actions, empty segments, actions
  after STOP and overflow; STOP and invalid output are distinct;
- structured `PolicyResult` with model/observation identity, raw answer,
  ordered actions, terminal intent, status/reason, latency, request config,
  RGB/JPEG hashes and processed dimensions;
- explicit 120 s request timeout; wrong served model, timeout, endpoint
  error, cancellation/late response and duplicate/invalid observation are
  surfaced as distinct failures. No motion interface.

The accepted observation/connection/protocol/server/native-backend modules
and the existing ActiveVLN/StreamVLN skills are unchanged.

## 3. C-03 — not authorized

Three single-turn cases from the preserved static Isaac evidence are
predeclared in `fixture_manifest.json` (`NOT_RUN_NOT_AUTHORIZED`, empty
requests/responses). No model request, response, Policy Result or mock
substitute was produced. C5 is NOT_RUN and M3-02C is not declared fully
accepted.

## 4. Gates

| Gate | Result |
|---|---|
| policy adapter tests | **30 passed** |
| existing ActiveVLN + StreamVLN | **45 passed** |
| isaac_go2 suite | **185 passed** |
| navigation/authorization regressions | **102 passed** |
| Ruff (active_vln + isaac_go2) | clean |
| real fixture inference | **NOT_RUN** (C-03 unauthorized) |

Evidence: `artifacts/vln_m3/m3_02c_activevln_policy_integration/`.

## 5. Required next actions

- Independent review of the C-01/C-02 PR (#30); merge NOT AUTHORIZED.
- To satisfy C5, separately authorize real fixture inference after explicitly
  accepting the recorded rights position and confirming GPU/service.
- M3-02D remains separately authorized.
