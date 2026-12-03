# M3-02A execution report — existing VLN capability inventory and Isaac preflight

- **Task**: M3-02-VLN-ISAAC-CLOSED-LOOP / M3-02A (Issue #25)
- **PR**: #26 (https://github.com/CornerOfSkyline/dimos/pull/26)
- **Branch**: `task/m3-02a-vln-capability-inventory`
- **Base**: `main` @ `461540377dbf28d8351a91a35f5b9413c49cb3ea` (PR #24 merge)
- **Implementation SHA**: `faa8f4f194ab73bf60e986e62101540e32defdcd`
- **Head SHA (report convention)**: `faa8f4f194ab73bf60e986e62101540e32defdcd`
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: NOT AUTHORIZED
- **Authorization note**: `start_task.py 25` refuses a non-standard prepared
  program issue (no Task goals/Base SHA fields). The operator explicitly
  authorized M3-02A on Issue #25; the branch was created manually from the
  post-merge main. No collaboration script, skill, trusted-reviewer
  configuration or acceptance criterion was modified.

## Outcome

M3-02A delivered the existing-capability inventory and the checkpoint /
inference preflight, with **no model inference, no Isaac Sim run, no MuJoCo
run, no download and no training**:

1. `capability_inventory.md` — every merged VLN asset (skills, task runtime,
   execution adapter/recovery, movement manager, navigation spec, blueprints,
   launchers, cockpit) and its reuse verdict for the Isaac stack.
2. `model_resource_verification.md` — both checkpoints pinned by HF revision,
   per-file SHA-256, config/tokenizer provenance, serving environments,
   service state, wire contracts and license chains.
3. `interface_gap_analysis.md` — 14 seam findings with file/line evidence
   (combined-axis command, arm/lease, terminal latch, navigation spec,
   costmap, observation identity, stop mapping, image order, model contracts,
   cadence, cockpit composition, StreamVLN code root, telemetry binding,
   dual motion gates).
4. `integration_plan.md` — model selection recommendation (ActiveVLN first,
   StreamVLN second), target wiring, M3-02B–E plan, gate mapping and the
   decisions needed from the reviewer/operator.

**G0: PASS** — the selected ActiveVLN checkpoint exists with pinned
provenance and verified weight hashes. **G1: PARTIAL** — everything is
pinned except the license position (base model `qwen-research`; checkpoint
publisher declares no license). **Real inference: NOT_RUN** — the operator
restricted M3-02A to source inventory, resource verification and offline
interface checks.

## Verified facts (read-only)

| Check | Result | Evidence |
|---|---|---|
| ActiveVLN HF revision | `160987313e3e869705f42400d1b8f28177044518` | `model_hashes/hf_activevln_api.json` |
| ActiveVLN weights | 4 shards, 16,279,196,668 B; SHA-256 each | `model_hashes/model_weights.sha256` |
| ActiveVLN service | running at :8003, model `activevln`, `max_model_len=32768`, GPU1 41,502 MiB | `logs/service_state.log` |
| ActiveVLN environment | torch 2.14.0, transformers 5.20.2, vLLM 0.33.0, Python 3.12.10 | `logs/serve_env_versions.log` |
| StreamVLN HF revision | `f1f76c66083c362ddfcd2610167f9c4e4a46c027` | `model_hashes/hf_streamvln_api.json` |
| StreamVLN weights | 4 shards, 16,072,370,105 B; SHA-256 each | `model_hashes/model_weights.sha256` |
| StreamVLN tokenizer | byte-identical to `Qwen/Qwen1.5-1.8B` snapshot `7846de7…` | `logs/license_provenance_queries.log` |
| StreamVLN service | **not running**; `/tmp/StreamVLN` code root missing | `logs/service_state.log` |
| StreamVLN environment | torch 2.7.1, transformers 4.40.0, flask 3.1.3, flash-attn 2.8.3.post2 | `logs/serve_env_versions.log` |
| Licenses | ActiveVLN code Apache-2.0; weights repo no license; base `qwen-research`. StreamVLN project CC BY-NC-SA 4.0; base/tokenizer `tongyi-qianwen-research`; checkpoint repo no license | `logs/license_provenance_queries.log` |
| Branches | main three-way equal; 30 task branches inventoried, 5 non-ancestors (historical/evidence) | `branch_inventory.txt` |

## Checks actually executed

| # | Check | Command (summary) | Result | Log |
|---|---|---|---|---|
| 1 | Model weight SHA-256 | `sha256sum` over 8 safetensors shards | PASS (8 hashes) | `model_hashes/model_weights.sha256` |
| 2 | Non-weight file SHA-256 | `sha256sum` over config/tokenizer/processor files | PASS | `model_hashes/model_nonweight_files.sha256` |
| 3 | Tokenizer provenance | compare StreamVLN tokenizer files with Qwen1.5-1.8B snapshot | PASS (4/4 identical) | `logs/license_provenance_queries.log` |
| 4 | HF metadata/license queries | HF mirror API for 5 repositories + upstream README license | PASS | `logs/license_provenance_queries.log`, `model_hashes/hf_*.json` |
| 5 | Service state | `ss` + `/v1/models` + `nvidia-smi` | PASS (ActiveVLN up; StreamVLN down) | `logs/service_state.log` |
| 6 | Serving environment versions | importlib.metadata inventory in both venvs | PASS | `logs/serve_env_versions.log` |
| 7 | Source inventory | static greps over skills/runtime/connection/blueprints | PASS | `logs/source_inventory.log` |
| 8 | Branch inventory | `git for-each-ref` + ahead/behind/merged | PASS | `branch_inventory.txt` |
| 9 | Report schema validation | `validate_report.py` over this report | PASS | recorded in the completion reply |
| 10 | Real model inference | — | **NOT_RUN** (requires separate authorization) | — |
| 11 | Isaac Sim / MuJoCo run | — | **NOT_RUN** (out of M3-02A scope) | — |
| 12 | Model download | — | **NOT_RUN** (not authorized) | — |

## M3-02A work-package acceptance (Issue #25)

| ID | Item | Status | Evidence / note |
|---|---|---|---|
| A1 | Inventory existing Dimos VLN modules, inference services and pretrained checkpoints; inspect actual source/config | **PASS** | `capability_inventory.md`, `logs/source_inventory.log` |
| A2 | Select a suitable already-trained model; verify provenance, license, identity, inference contract | **PASS** (with license caveat) | `model_resource_verification.md`; ActiveVLN selected; StreamVLN second |
| A3 | Pin checkpoint files, config, tokenizer, processor, license, dependencies, inference entrypoint | **PARTIAL** | files/config/tokenizer/env/entrypoint pinned; weight license not declared by publisher — documented, not waived |
| A4 | Inference-only runtime isolated from Isaac Sim and host training datasets | **PASS (verified pre-existing)** | both venvs and services pre-date the task; versions recorded; no host training data imported; no environment was created or modified |
| A5 | Deterministic model loading and one real inference against a recorded observation fixture (after checkpoint verification and authorization) | **NOT_RUN** | operator explicitly deferred real inference; no model was loaded or queried for inference |
| A6 | Record GPU memory, inference latency, exact input/output schema and limitations | **PARTIAL** | GPU memory and runtime service state recorded; schema and limits documented from source; **no new latency measured** — historical M0 numbers are quoted as historical only |
| G0 | Selected checkpoint exists with verified provenance and hashes | **PASS** | HF revision + 4 weight hashes + lineage |
| G1 | Source, license, checkpoint hash, config, environment pinned and reproducible | **PARTIAL** | license position open; everything else pinned |
| G2–G7 | Observation/adapter/execution/evaluation gates | **NOT_STARTED** | scheduled in M3-02B–E; separate authorizations |
| G8 | Scope guardrails respected | **PASS for M3-02A** | no real robot, V2, training, RLinf, downloads, PR #11/#12 changes |

## Evidence

- `artifacts/vln_m3/m3_02a_vln_inventory/capability_inventory.md`
- `artifacts/vln_m3/m3_02a_vln_inventory/model_resource_verification.md`
- `artifacts/vln_m3/m3_02a_vln_inventory/interface_gap_analysis.md`
- `artifacts/vln_m3/m3_02a_vln_inventory/integration_plan.md`
- `artifacts/vln_m3/m3_02a_vln_inventory/branch_inventory.txt`
- `artifacts/vln_m3/m3_02a_vln_inventory/model_hashes/` (SHA-256 manifests, HF metadata)
- `artifacts/vln_m3/m3_02a_vln_inventory/logs/` (service, environment, license, source logs)
- `docs/engineering/M3_02A_VLN_CAPABILITY_INVENTORY.md`

## Known issues / notes

- **License position (G1 remainder)**: ActiveVLN weights inherit a
  `qwen-research` base and the checkpoint repo declares no license;
  StreamVLN is CC BY-NC-SA 4.0 with a Tongyi research tokenizer/base. This
  program can use them for research engineering only after the
  operator/reviewer records that position. No redistribution or commercial
  use is implied.
- **StreamVLN is not deployable today**: `/tmp/StreamVLN` is missing and no
  upstream commit is pinned; restoring it is a separate authorized setup
  step. Its checkpoint/tokenizer hashes and venv are otherwise verified.
- **No new inference latency** was measured; M0 numbers (StreamVLN 8 turns /
  17–21 s; ActiveVLN 33–50 turns / 320–392 s) are historical MuJoCo evidence,
  not Isaac measurements.
- **Direct huggingface.co is unreachable from this host** (`curl` rc 7);
  metadata was read through `hf-mirror.com`, which is the same endpoint used
  for the original downloads. Repos and revisions were cross-checked by SHA.
- **One run per Isaac connection**: the client terminal latch and the
  socket-less server `reset()` mean multi-instruction sessions need a fresh
  Isaac process or a separately reviewed reset path.
- **Docs/evidence-only task**: there is no runtime code change. The
  implementation SHA is the docs/evidence commit; the trailing report commit
  is the report-only commit exempted by the report schema.
- `start_task.py` could not process Issue #25 (prepared program issue); the
  operator authorized the manual branch. This is recorded, not hidden.

## Required user actions

- Independent review of the M3-02A PR; merge remains NOT AUTHORIZED.
- Record the license position for research use (ActiveVLN selected;
  StreamVLN only if pursued).
- Explicitly authorize any real model inference / live Isaac work at the
  M3-02B/C/D/E boundaries.

## Scope compliance

No model inference, no model download, no training/fine-tuning, no Isaac or
MuJoCo run, no service restart, no real robot, no V2, no RLinf, no PR
#11/#12 changes, no branch deletion, no merge. No collaboration script,
skill definition, trusted-reviewer configuration or acceptance criterion was
modified.
