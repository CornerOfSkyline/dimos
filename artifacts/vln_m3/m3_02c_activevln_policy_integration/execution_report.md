# M3-02C-REWORK-02 execution report — C-03 runner authorization and preflight hardening

- **Task**: M3-02C-REWORK-02 (related Issue #29; stacked on PR #30)
- **PR**: #31 (https://github.com/CornerOfSkyline/dimos/pull/31)
- **Stacked base branch**: `task/m3-02c-activevln-policy-integration`
- **Base SHA**: `84163c6739bb8ae4e9135f7adba94a695d2801bf` (PR #30 final head)
- **Branch**: `task/m3-02c-rework-02-c03-runner-gate`
- **Implementation SHA**: `6e6763aced74da1cbb50eca34e602fb4a2c43cd9`
- **Evidence/Head SHA**: `b86bf5c7e7399b71b9021b22f4c1e9b552457a32`
- **CI (evidence head)**: https://github.com/CornerOfSkyline/dimos/actions/runs/47345874996 — success
- **Execution Status**: **REVIEW_READY**
- **C-03 Authorization Gate**: **IMPLEMENTED**
- **C-03 Preflight**: **IMPLEMENTED**
- **C-03 Real Inference**: **NOT RUN**
- **Model Reload**: **NOT PERFORMED**
- **Simulation**: **NOT PERFORMED**
- **Real Robot**: **NOT CONNECTED**
- **Merge Authorization**: **NOT AUTHORIZED**

## Outcome

REWORK-02 implements the C-03 authorization, preflight and state-reporting
hardening identified by the second independent review. It does not authorize
or run C-03.

- **R-01 — Authorization binding**: a strict versioned
  `c03_authorization.schema.json` and an intentionally unauthorized
  `c03_authorization.template.json` were added. An authorization now binds:
  - code commit SHA and a clean worktree, checked against runtime `git
    rev-parse HEAD` / `git status --porcelain`, not merely declared in the
    file;
  - fixture manifest SHA256, canonical request-config SHA256, and the exact
    three case IDs, instructions, original envelope IDs and image SHA256
    values;
  - model repository, revision, weights-manifest SHA256, model identity file
    SHA256, served model and endpoint;
  - rights-position file SHA256 plus explicit internal non-commercial
    research scope, weight-licence risk acknowledgement and the
    operator-is-not-the-rights-holder acknowledgement;
  - authorized GPU UUIDs and hard limits: at most 3 cases, 1 Chat Completions
    request per case, 3 total, 0 retries, no action execution, no extra
    cases and no model/config change.
  The schema file is pinned by SHA inside the runner; a custom/permissive
  schema is rejected. The template has `c03_authorized=false` and placeholder
  code/GPU values and is not an authorization.
- **R-02 — Read-only preflight**: before any client is constructed, the
  runner checks the expected local endpoint and listening PID, process
  executable and cmdline, the `vllm.entrypoints.openai.api_server` entrypoint,
  the `--model` path resolved against the model identity's resolved snapshot
  and local path, `--served-model-name`, `--port`, GPU index/UUID/name/total
  and used memory, and the GPU UUIDs of the service process and its worker
  children against the authorized set. Only after those pass does it call
  `/v1/models`; the model-list response is never used as the sole model
  identity proof. Any probe exception, ambiguity, missing authorized GPU,
  unauthorized service GPU or model-list mismatch fails closed with
  `PREFLIGHT_FAILED`.
- **R-03 — State machine**: a delegating client wrapper records whether
  `/v1/models` and `chat.completions.create()` were actually called. Per case
  it records authorization, preflight, model-list, `begin_run`, request
  attempted/count, response received, response parsed, strict-action parse,
  final status/reason/error. `COMPLETED` requires exactly one real Chat
  Completions request and response for each of the three cases; a successful
  `begin_run`, a model-list success or a mock transport is never completion.
  `PARTIAL`, `PREFLIGHT_FAILED`, `NOT_AUTHORIZED`, `NOT_RUN`, `TIMEOUT`,
  `ENDPOINT_ERROR`, `POLICY_ERROR` and `REQUEST_ATTEMPTED` phases are
  distinguished. The wrapper enforces the 1-per-case / 3-total request
  budgets before calling the underlying client.
- **R-04 — Zero side effects**: when authorization is missing or invalid, the
  runner constructs no OpenAI client, performs no `/v1/models` or
  `/v1/chat/completions` access, creates no output directory and writes no
  request/response records. `--plan` remains strictly offline: it loads the
  fixtures, identity, rights position and schema/template hashes, prints the
  planned cases and never constructs a client or opens a network connection.
  The unauthorized state remains `C03 = NOT_RUN_NOT_AUTHORIZED`.

## Authorization schema constraints

- `schema_version` = `m3_02c.c03_authorization/1`; `task_id` = `M3-02C`;
  `c03_authorized` must be true; operator and RFC3339 authorization time are
  required.
- `code.git_sha` is a 40-hex SHA and `code.worktree_clean` must be true.
- `fixture.manifest_sha256` and `request_config_sha256` are 64-hex digests;
  the case array is exactly three entries with the frozen IDs, instructions,
  envelope IDs and image hashes.
- `model.repo/revision/weights_manifest_sha256/served_model/endpoint` are the
  frozen ActiveVLN values; `model_identity_file_sha256` is the actual file
  digest; `gpu_uuids` is a non-empty unique list of explicit GPU UUIDs.
- `rights` binds the actual `model_rights_position.json` SHA and requires all
  three acknowledgements plus the bounded use scope.
- `limits` is fixed to 3 cases, 1 request/case, 3 total, 0 retries, no action
  execution, no extra cases and no model/config changes.
- Additional properties are rejected at every level. The runner additionally
  checks the runtime code SHA, worktree cleanliness, manifest and case bytes,
  identity/rights digests and the pinned schema SHA. It does not rely on the
  authorization file's self-declared values alone.

## Preflight checks

`run_service_preflight` is implemented with injectable read-only probes. Its
default probes use `/proc` for listening sockets, process executable/cmdline
and ancestry, `nvidia-smi` for GPU inventory/compute apps, and a read-only
HTTP GET of `/v1/models` only after process/GPU checks pass. Tests use only
mock probes; no live service, GPU, nvidia-smi or network call was made in
this task. A failure returns `PREFLIGHT_FAILED`, no output directory and no
client/chat request.

## State machine results (`--execute`)

- `COMPLETED`: exactly 3 cases, each `INFERENCE_COMPLETED` with exactly one
  Chat Completions attempt and one response.
- `PARTIAL`: at least one actual request but not all three completed.
- `NOT_RUN`: no actual Chat Completions request (including all `begin_run`
  failures).
- `PREFLIGHT_FAILED`: process/GPU/API preflight failed before inference.
- `NOT_AUTHORIZED`: authorization absent, invalid or binding mismatch.
- Per-case statuses distinguish `NOT_RUN`, `TIMEOUT`, `ENDPOINT_ERROR`,
  `POLICY_ERROR` and `INFERENCE_COMPLETED`; `request_phase` distinguishes
  `NOT_ATTEMPTED`, `REQUEST_ATTEMPTED` and `RESPONSE_RECEIVED`.

The all-`begin_run`-failure test explicitly asserts global `NOT_RUN`, not
`COMPLETED`; first-success/second-timeout/third-skipped, three-requests-only-
two-responses, policy-parse failure, all-success and request-exception
scenarios are covered.

## Tests and gates (real executions)

| # | Check | Result | Log |
|---|---|---|---|
| 1 | Preserved adapter + fixture tests | **58 passed** (49 adapter + 9 fixture) | `logs/rework02_regression_adapter_fixture.log` |
| 2 | New authorization/preflight/state tests | **49 passed** (28 authorization, 14 preflight, full suite) | `logs/rework02_authorization_tests.log`, `logs/rework02_preflight_tests.log`, `logs/rework02_runner_state_tests.log` |
| 3 | Existing ActiveVLN + StreamVLN | **45 passed** | `logs/rework02_existing_vln_tests.log` |
| 4 | Isaac Go2 full offline suite | **185 passed** | `logs/rework02_isaac_go2_suite.log` |
| 5 | Navigation/authorization regressions | **102 passed** | `logs/rework02_navigation_regressions.log` |
| 6 | Ruff (active_vln + isaac_go2) | all checks passed | `logs/rework02_ruff_gate.log` |
| 7 | C-03 `--plan` offline | exit 0, `PLAN_READY`, no client/network | `logs/rework02_plan.log` |
| 8 | C-03 `--execute` without authorization | exit 2, `NOT_AUTHORIZED`, no output directory/client | `logs/rework02_unauthorized_execute.log` |
| 9 | Real C-03 inference | **NOT_RUN** (no authorization file; no service access) | — |
| 10 | Report schema validation | PASS (report-only commit; verified by CI) | completion reply |

All commands ran from `dimos/` using the existing venv at
`/home/zjf/workspace/dimos_ws/dimos/.venv` (the task worktree has no own
`.venv`). Test logs include the command and real exit code.

## Evidence

- `c03_authorization.schema.json` — versioned strict authorization schema.
- `c03_authorization.template.json` — intentionally unauthorized template
  (`c03_authorized=false`, placeholder code SHA/worktree/GPU values).
- `logs/rework02_authorization_tests.log` — 28 passed.
- `logs/rework02_preflight_tests.log` — 14 passed.
- `logs/rework02_runner_state_tests.log` — 49 passed.
- `logs/rework02_regression_adapter_fixture.log` — 58 passed.
- `logs/rework02_existing_vln_tests.log` — 45 passed.
- `logs/rework02_isaac_go2_suite.log` — 185 passed.
- `logs/rework02_navigation_regressions.log` — 102 passed.
- `logs/rework02_ruff_gate.log` — clean.
- `logs/rework02_plan.log` — offline plan with manifest/identity/rights and
  schema/template digests.
- `logs/rework02_unauthorized_execute.log` — unauthorized execute returns
  `NOT_AUTHORIZED` and creates no output directory.
- `model_contract.md` — C-03 entry/gate description.

No request/response record, mock-as-inference record or performance datum was
created. The only authorization files in this task are the non-authorized
template and temporary pytest fixtures outside the repository.

## Scope compliance

Only `c03_fixture_inference.py`, the new C-03 authorization schema/template,
the new C-03 runner test file, the M3-02C report and engineering/model-contract
documentation were changed. `policy_adapter.py`, `fixture_loader.py`, the
M3-02B observation contract, MCP/Navigation/Unitree/Isaac Go2 control
interfaces, the existing ActiveVLN/StreamVLN skills and all motion/stop
interfaces are unchanged.

No real `localhost:8003/v1/chat/completions` call; no model load/reload; no
vLLM restart; no GPU/CUDA configuration change; no Isaac Sim/MuJoCo start; no
cockpit smoke stack; no Unitree Go2 connection; no motion/stop/e-stop call; no
merge, force push, history rewrite or branch deletion.

## Known issues / blocked items

- C-03 real inference remains separately unauthorized; no valid operator
  authorization file exists.
- Preflight code is implemented and mock-tested only. No live process/GPU/API
  preflight was performed in this task.
- The C-03 authorization template is deliberately not usable as-is; an
  operator must create a separate authorization bound to the actual final
  code SHA, clean worktree, exact manifest/identity/rights digests and
  approved GPU UUIDs.
- This is a stacked PR on PR #30's branch; both PRs remain open and unmerged.

## Required next actions

- Independent review of PR #31 at the new head; merge is NOT AUTHORIZED.
- C-03 requires a separate explicit operator authorization after this gate is
  reviewed; this task does not grant it.
- PR #30 and PR #31 remain open; no merge without explicit operator
  authorization.
