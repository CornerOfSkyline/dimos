# M3-02C-REWORK-03 execution report — one-time authorization, model integrity and loopback gate

- **Task**: M3-02C-REWORK-03 (related Issue #29; stacked on PR #30)
- **PR**: #31 (https://github.com/CornerOfSkyline/dimos/pull/31)
- **Stacked base branch**: `task/m3-02c-activevln-policy-integration`
- **Base SHA**: `84163c6739bb8ae4e9135f7adba94a695d2801bf`
- **Branch**: `task/m3-02c-rework-02-c03-runner-gate`
- **Implementation SHA**: `afeb3a87aad7c0ed208ad330cd1873c93751d0eb`
- **Evidence SHA**: `afeb3a87aad7c0ed208ad330cd1873c93751d0eb`
- **Final PR head**: the report-only commit on top of the evidence head (stated in the completion reply)
- **Execution Status**: **REVIEW_READY**
- **R7**: **PASS**
- **R8**: **PASS**
- **R9**: **PASS**
- **C-03 Authorization Gate**: **IMPLEMENTED**
- **C-03 Real Inference**: **NOT RUN**
- **Model Reload**: **NOT PERFORMED**
- **Simulation**: **NOT PERFORMED**
- **Real Robot**: **NOT CONNECTED**
- **Merge Authorization**: **NOT AUTHORIZED**

## Outcome

REWORK-03 is a bounded hardening of the C-03 runner on the existing PR #31.
It does not run C-03, load or hash real model weights, query the GPU, access
the vLLM service or change any model/GPU configuration.

- **R7 — One-time authorization and write-once evidence**: the authorization
  schema now requires `authorization_id` (UUID). A consumed authorization is
  claimed in an external private ledger using `O_CREAT|O_EXCL` files for both
  the authorization id and a scope digest that ignores id/time/operator
  changes. Claims record authorization id/SHA, code SHA, claim time and run
  instance; they are fsynced and never removed. Reuse, concurrent claims,
  post-claim failures, corrupt/unavailable ledgers and modified
  ids/timestamps/operators are all rejected. The output directory must not
  exist; it is created with an exclusive `mkdir` after the gate passes, and
  record/summary files use `O_EXCL`, never truncate and never auto-rename.
  Default ledger:
  `$XDG_STATE_HOME/dimos/c03_authorization_ledger/` or
  `~/.local/state/dimos/c03_authorization_ledger/`.
- **R8 — Model integrity**: the runner pins SHA256 for
  `model/weights.sha256` (`5d0a42ca…`), `model/nonweight.sha256`
  (`dd7d030f…`) and `model/integrity_manifest.json` (`1b280a1c…`). The
  integrity expectation is the exact 4 safetensors + 12 non-weight set with
  frozen sizes and hashes; the checker verifies the exact file set, regular
  file/symlink type, target size, SHA256 and that symlink targets stay inside
  the approved Hugging Face model cache `blobs/` directory. A stat snapshot
  is recorded and rechecked before inference. Extra/missing files, changed
  files, size/hash mismatches, escaping symlinks and manifest changes fail
  closed before `/v1/models`, with no client/output directory. The integrity
  manifest was built from read-only `stat` metadata plus the already frozen
  C-01 hashes; **no real weight file was hashed or loaded in this task**.
- **R9 — Listener address**: `SystemProbes.listener_records` parses
  `/proc/net/tcp` and `/proc/net/tcp6` into address/family/port/inode/PID
  records. The preflight accepts only loopback IPv4/IPv6 (`127.0.0.1`, `::1`)
  and rejects `0.0.0.0`, `::`, non-loopback addresses, unknown PIDs, multiple
  listener PIDs and explicit `--host` mismatches. IPv4+IPv6 loopback on the
  same PID is allowed; any extra wildcard/non-loopback listener fails closed.
  `/v1/models` is not accessed on any listener failure.
- **Prior CI references corrected**:
  - evidence head `b86bf5c` → CI `47345874996` (success)
  - final report head `6b185bb` → CI `47346681032` (success)
  The current implementation CI run `47368458618` failed only because the
  still-old R02 report head no longer matched the new implementation head;
  the final R03 report-only CI is the authoritative run stated in the
  completion reply.

## R7/R8/R9 acceptance

| Item | Result | Evidence |
|---|---|---|
| R7 one-time authorization | **PASS** | authorization_id + private ledger; 37 authorization/ledger tests; reuse/concurrency/failure/corruption/output tests |
| R8 model integrity | **PASS** | pinned manifests + exact 4/12 file checks; 11 integrity tests; temp fixtures only |
| R9 loopback listener | **PASS** | address-aware `/proc` parser + 28 preflight tests; IPv4/IPv6 loopback pass, wildcard/non-loopback/multi-PID fail |
| R1–R4 preserved | **PASS** | 58 preserved adapter+fixture tests; policy_adapter/fixture_loader untouched |
| C-01 | **PASS** | prior model identity/rights evidence unchanged |
| C-02 | **PASS** | prior adapter/fixture acceptance and tests |

## Tests and gates (real executions)

| # | Check | Result | Log |
|---|---|---|---|
| 1 | Preserved adapter + fixture | **58 passed** (49 adapter + 9 fixture) | `logs/rework03_regression_adapter_fixture.log` |
| 2 | Full C-03 runner gate | **84 passed** (49 R02 + 35 R03) | `logs/rework03_runner_state_tests.log` |
| 3 | Authorization/ledger subset | **37 passed** | `logs/rework03_authorization_ledger_tests.log` |
| 4 | Preflight/listener subset | **28 passed** | `logs/rework03_preflight_tests.log` |
| 5 | Model-integrity subset | **11 passed** | `logs/rework03_model_integrity_tests.log` |
| 6 | Existing ActiveVLN + StreamVLN | **45 passed** | `logs/rework03_existing_vln_tests.log` |
| 7 | Isaac Go2 offline | **185 passed** | `logs/rework03_isaac_go2_suite.log` |
| 8 | Navigation/authorization | **102 passed** | `logs/rework03_navigation_regressions.log` |
| 9 | Ruff (active_vln + isaac_go2) | all checks passed | `logs/rework03_ruff_gate.log` |
| 10 | `--plan` offline | exit 0, `PLAN_READY`, no client/network | `logs/rework03_plan.log` |
| 11 | `--execute` without authorization | exit 2, `NOT_AUTHORIZED`, no output/client | `logs/rework03_unauthorized_execute.log` |
| 12 | Real C-03 inference | **NOT_RUN** | no authorization file |
| 13 | Report schema validator | PASS at the final report-only head | completion reply / CI |

All tests are offline and use injected probes, temp files or fake clients.
No real `nvidia-smi`, `/proc` service inspection, `/v1/models`,
`chat/completions`, model load/reload, simulation or robot operation was
performed. The authorization template stays `c03_authorized=false`; no valid
operator authorization file was created.

## Evidence

- `c03_authorization.schema.json` — schema SHA
  `61c93ddf4f57a35ce62e918d82179e87a583956dcc941a8e0a792638e422bd83`;
  adds required `authorization_id`.
- `c03_authorization.template.json` — explicitly unauthorized template
  (`c03_authorized=false`, zero placeholder id/code/GPU values).
- `model/integrity_manifest.json` — pinned file set/sizes/hashes
  (`1b280a1c…`); 4 weights + 12 non-weight files.
- `model/weights.sha256` (`5d0a42ca…`) and `model/nonweight.sha256`
  (`dd7d030f…`) — frozen manifests, unchanged.
- `logs/rework03_*` — commands, counts and real exit codes.
- `model_contract.md`, `docs/engineering/M3_02C_ACTIVEVLN_POLICY_INTEGRATION.md`
  — updated gate documentation.

## Scope compliance

Only `c03_fixture_inference.py`, the C-03 authorization schema/template, the
C-03 runner tests, the new frozen integrity manifest, the M3-02C report/docs
and evidence logs were changed. `policy_adapter.py`, `fixture_loader.py`,
M3-02B observation/connection/protocol/server/native-backend modules,
MCP/Navigation/Unitree/Isaac Go2 control interfaces, existing ActiveVLN/
StreamVLN skills and all motion/stop/e-stop interfaces are unchanged.

No real Chat Completions, model load/reload, vLLM restart, GPU/CUDA change,
Isaac Sim/MuJoCo, cockpit stack, robot connection, motion/stop call, merge,
force push, history rewrite, branch deletion or main change occurred.

## Known issues / blocked items

- C-03 real inference remains separately unauthorized; no valid authorization
  file exists.
- Model integrity and listener preflights are code/mock-tested only; no live
  model hashing or service inspection was performed.
- The current implementation CI failure (`47368458618`) is a stale-report
  head validation failure, not a code/test failure; the final report-only CI
  is authoritative.
- PR #30/#31 remain open; merge is NOT AUTHORIZED.

## Required next actions

- Independent review of PR #31 at the final report-only head.
- C-03 requires a separate explicit operator authorization after this gate is
  reviewed; the template is not usable as-is.
- Do not merge PR #30/#31 without explicit operator authorization.
