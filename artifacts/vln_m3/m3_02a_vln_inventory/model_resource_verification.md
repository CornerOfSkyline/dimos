# M3-02A — Model resource verification (checkpoint / provenance / license / environment)

- **Task**: M3-02A (Issue #25)
- **Baseline**: `main` @ `461540377dbf28d8351a91a35f5b9413c49cb3ea`
- **Date**: 2026-12-03
- **Scope**: verify the two existing pretrained VLN checkpoints, their serving
  environments and wire contracts. **No model was loaded or queried for
  inference in this task.** The ActiveVLN service was already running; only
  its `/v1/models` metadata endpoint and listening socket were read.

All hash values below are SHA-256 computed in this workspace (logs/commands
are reproducible; manifests are in `model_hashes/`).

## 1. ActiveVLN (candidate #1, recommended for first integration)

### 1.1 Identity and location

| Item | Value |
|---|---|
| HF repository | `Arvil/Qwen2.5-VL-3B_rl_r2r_4000` |
| HF revision (pinned) | `160987313e3e869705f42400d1b8f28177044518` |
| Last modified (HF) | 2025-10-09T08:09:23Z |
| Local path (symlink) | `/home/zjf/workspace/dimos_ws/activevln-model` |
| Resolved snapshot | `~/.cache/huggingface/hub/models--Arvil--Qwen2.5-VL-3B_rl_r2r_4000/snapshots/1609873...` |
| Format / architecture | safetensors, `Qwen2_5_VLForConditionalGeneration`, model_type `qwen2_5_vl` |
| Total weights size | 16,279,196,668 bytes (~16.3 GB, 4 shards) |
| Serving name | `activevln` (vLLM `--served-model-name`) |
| Published lineage | RL step 350 on R2R-4000, built on `Arvil/Qwen2.5-VL-3B_sft_r2r_envdrop_multiturn`, whose SFT base is `Qwen/Qwen2.5-VL-3B-Instruct` (upstream README, `## Checkpoints`) |

### 1.2 Weight hashes

| File | SHA-256 |
|---|---|
| `model-00001-of-00004.safetensors` | `5ab533033c989449952de1166dbf6704dace27c5984f4382a7ca6d9eb45f916d` |
| `model-00002-of-00004.safetensors` | `2e41a61e0afd7736d8f8048a3e6c7952253208179d1cacc465423b776ab251d5` |
| `model-00003-of-00004.safetensors` | `66b39a9e4ffc349449f23d1cf61511cd256798e9938fa13d245ace5cd4d80193` |
| `model-00004-of-00004.safetensors` | `ba8d5863729d41b8081aa1b134fccb8375cdcf9ffc10fcfacdac3417ca598e41` |

Manifest: `model_hashes/model_weights.sha256` (first 4 lines).
Non-weight file hashes: `model_hashes/model_nonweight_files.sha256`.

### 1.3 Config / tokenizer / processor

Snapshot files (all present locally; no LICENSE file): `config.json`,
`generation_config.json`, `preprocessor_config.json`, `special_tokens_map.json`,
`tokenizer_config.json`, `tokenizer.json`, `vocab.json`, `merges.txt`,
`added_tokens.json`, `chat_template.json`, `model.safetensors.index.json`.
The processor is the standard Qwen2.5-VL image processor; the served
`--mm-processor-kwargs '{"max_pixels": 80000}'` and the skill's
`max_pixels=80000` agree.

### 1.4 Serving environment (pre-existing; not created or modified in M3-02A)

| Item | Value |
|---|---|
| Endpoint | `http://0.0.0.0:8003` (OpenAI-compatible), model id `activevln` |
| Service state | **LISTENING** and healthy (`/v1/models`), `max_model_len=32768`, root `.../activevln-model` |
| Venv | `/home/zjf/workspace/dimos_ws/activevln-serve` (Python 3.12.10) |
| torch | 2.14.0 |
| transformers | 5.20.2 |
| vLLM | 0.33.0 |
| tokenizers | 0.23.3 |
| numpy | 2.3.5 |
| GPU | GPU 1, 41,502 MiB used of 49,140 MiB (0 % util at check) |
| Launch command | `run_go2_activevln.sh`: `python -m vllm.entrypoints.openai.api_server --model <snapshot> --served-model-name activevln --trust-remote-code --limit-mm-per-prompt '{"image":200,"video":0}' --mm-processor-kwargs '{"max_pixels":80000}' --max-model-len 32768 --enable-prefix-caching --enforce-eager --gpu-memory-utilization 0.85 --port 8003` |
| Isolation | the vLLM process uses GPU 1; Isaac in M3-01C used GPU 0. Host training datasets are not imported by the service. |

Evidence: `logs/service_state.log`, `logs/serve_env_versions.log`.

### 1.5 Inference contract (from the existing skill, not re-measured)

- OpenAI Chat Completions; client-side conversation; one image per turn as
  `data:image/jpeg;base64,...` (RGB, smart-resized to ≤80k pixels, multiples
  of 28).
- System prompt = ActiveVLN action grammar; user message = observation +
  instruction; answer = comma-separated action text;
  `max_completion_tokens=512`, `temperature=0.2`, `top_p=0.8`.
- Action space: 0 stop / 1 forward 25 cm / 2 left 15° / 3 right 15°;
  up to 3 sub-actions per answer; the official executor caps each
  sub-action at 75 cm / 45°.
- Run state is client-side; the server holds no per-task memory, so a new
  instruction is a new conversation.
- Historical cadence (M0, MuJoCo): 33 turns / 320.1 s, 50 turns / 391.6 s,
  6 turns / 24.5 s (includes action execution). Inference-only latency was
  not re-measured in M3-02A.

### 1.6 License / provenance assessment

| Layer | License | Evidence |
|---|---|---|
| ActiveVLN project code | **Apache-2.0** (`LICENSE` present) | GitHub API `arvillion/ActiveVLN`, main commit `3a0c63b00e4f42c828cc74c3554afce17641da60` |
| RL checkpoint repo `Arvil/Qwen2.5-VL-3B_rl_r2r_4000` | **no license declared** (HF API `cardData.license` absent; no LICENSE file in snapshot) | `model_hashes/hf_activevln_api.json`, local listing |
| SFT ancestor `Arvil/Qwen2.5-VL-3B_sft_r2r_envdrop_multiturn` | no license declared (HF API `cardData.license` absent; revision `75b45c5f0cc22fd39ec77e697b119c638781ac4a`) | HF API query |
| Base model `Qwen/Qwen2.5-VL-3B-Instruct` | **`qwen-research` license** (research terms) | HF card YAML `license_name: qwen-research`, `license_link` to Qwen LICENSE |

Conclusion: provenance and identity are verifiable and pinned; the weights
are **not** covered by an explicit permissive license — the base model is
research-licensed and the checkpoint publisher declares no license. This is
acceptable for this research engineering program only after the independent
reviewer/operator explicitly records that position; redistribution or
commercial use would require a separate legal decision.

## 2. StreamVLN (candidate #2)

### 2.1 Identity and location

| Item | Value |
|---|---|
| HF repository | `mengwei0427/StreamVLN_Video_qwen_1_5_r2r_rxr_envdrop_scalevln_v1_3` |
| HF revision (pinned) | `f1f76c66083c362ddfcd2610167f9c4e4a46c027` |
| Last modified (HF) | 2025-09-28T14:04:15Z |
| Local path (symlink) | `/home/zjf/workspace/dimos_ws/streamvln-model` |
| Resolved snapshot | `~/.cache/huggingface/hub/models--mengwei0427--StreamVLN_.../snapshots/f1f76c6...` |
| Format / architecture | safetensors, `StreamVLNForCausalLM`, model_type `llava` |
| Total weights size | 16,072,370,105 bytes (~16.1 GB, 4 shards) |
| Published card | auto-generated README, **License: [More Information Needed]** |
| Code project | `InternRobotics/StreamVLN` (README) → GitHub API resolves to `Sage-PhysicalAI/StreamVLN` |

### 2.2 Weight hashes

| File | SHA-256 |
|---|---|
| `model-00001-of-00004.safetensors` | `6a1a4fc8ba9ab5e8832d2d23dc6d21d18bf1f84daf03b904409721f93927a87a` |
| `model-00002-of-00004.safetensors` | `d7b781ef3772d39537f81fb87a31b5db04118fbf9edcd78dbe60ad2d67d77f49` |
| `model-00003-of-00004.safetensors` | `9a79a47a31c62fc2beab869cebf2e7bf956dbf630c14ef6017148fa7e41fe628` |
| `model-00004-of-00004.safetensors` | `5e9eb8f127c0ec37b175c266b0cbae3106a591ec3d93698aee500f7735f041fe` |

### 2.3 Tokenizer provenance (verified byte-identical)

The checkpoint repo ships **no tokenizer files**. The deployment copied them
from the base `Qwen/Qwen1.5-1.8B` snapshot `7846de7ed421727b318d6605a0bfab659da2c067`;
all four files are byte-identical:

| File | SHA-256 (checkpoint dir == Qwen1.5-1.8B) |
|---|---|
| `tokenizer.json` | `f7c9b2dba4a296b1aa76c16a34b8225c0c118978400d4bb66bff0902d702f5b8` |
| `vocab.json` | `ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910` |
| `merges.txt` | `599bab54075088774b1733fde865d5bd747cbcc7a547c5bc12610e874e26f5e3` |
| `tokenizer_config.json` | `80d64fccf954f022eb43b7425eb45a133cbb92c76a5f24d4cea6dbe3d45548d9` |

Consequence: the local "checkpoint" is the HF checkpoint plus externally
provenanced tokenizer files. Any deployment record must state both sources.

### 2.4 Serving environment (pre-existing; not started in M3-02A)

| Item | Value |
|---|---|
| Endpoint | `http://0.0.0.0:5801/eval_vln` (official server hardcodes the port) |
| Service state | **NOT LISTENING** (`:5801` closed); model not loaded |
| Venv | `/home/zjf/workspace/dimos_ws/streamvln-serve` (Python 3.12.10) |
| torch | 2.7.1 |
| transformers | 4.40.0 |
| flask | 3.1.3 |
| flash_attn | 2.8.3.post2 |
| deepspeed / timm / accelerate | 0.14.4 / 1.0.15 / 0.28.0 |
| einops / einops-exts | 0.6.1 / 0.0.4 |
| tokenizers / numpy | 0.19.1 / 2.5.5 |
| Code root | **`/tmp/StreamVLN` is MISSING** — the server imports `streamvln/` and `model/` from it; no pinned upstream commit exists locally |
| Deployment copy | `streamvln-deploy/http_realworld_server.py` + `.patch` + README are in the repo (patched: instruction passthrough, `STREAMVLN_CODE_ROOT`, instruction logging; BGR flip intentionally unchanged) |
| GPU | not loaded; GPU 0 showed 1,760 MiB used (other work), GPU 1 holds ActiveVLN |

### 2.5 Inference contract (from the existing skill / deployment copy)

- `POST /eval_vln`, multipart: `image` = JPEG bytes in **BGR channel order**
  (server flips back to RGB), `json={"reset": bool, "instruction": str}`.
- Response `{"action": [ids]}`; 0 stop / 1 forward 25 cm / 2 left 15° /
  3 right 15°; up to 4 actions per answer (one SlowFast inference per 4
  internal steps). All returned actions must be consumed; `reset=true`
  starts a new episode and resets SlowFast memory/KV.
- Historical cadence (M0, MuJoCo): 8 turns / 21.5 s, 8 / 19.7 s, 4 / 12.6 s,
  5 / 18.8 s (includes execution), notably faster than ActiveVLN.

### 2.6 License / provenance assessment

| Layer | License | Evidence |
|---|---|---|
| StreamVLN project (code/weights README) | **CC BY-NC-SA 4.0** (non-commercial, share-alike) | upstream README `## License` |
| StreamVLN GitHub repo LICENSE file | absent (API 404) | GitHub API |
| Checkpoint repo `mengwei0427/StreamVLN_...` | **no license declared** (HF card `library_name: transformers`, tags only) | `model_hashes/hf_streamvln_api.json`, README |
| Tokenizer/base model `Qwen/Qwen1.5-1.8B` | **Tongyi Qianwen research license** (`license: other`, `tongyi-qianwen-research`) | HF card YAML |

Conclusion: StreamVLN is **non-commercial** by its project license and the
checkpoint itself declares no license. It is usable for this research
program only if the reviewer/operator accepts the non-commercial constraint;
it is not suitable for a distributable/commercial Dimos product without a
separate decision.

## 3. G0 / G1 assessment for the selected checkpoint

M3-02A selects **ActiveVLN** as the first integration candidate
(see `integration_plan.md` §2 for the rationale).

| Gate | Requirement | Status | Evidence |
|---|---|---|---|
| G0 | selected pretrained VLN checkpoint exists with verified provenance and file hashes before real model loading | **PASS** | HF revision pinned; 4 weight SHA-256; config/tokenizer present; lineage published |
| G1 | model source, license, checkpoint hash, config and inference environment are pinned and reproducible | **PARTIAL** | source/hash/config/env pinned; base Qwen2.5-VL-3B is `qwen-research` licensed and the RL checkpoint publisher declares no license. Environment is a pre-existing venv with exact versions recorded. Operator/reviewer must accept the license position before real inference. |
| M3-02A "one real inference against a fixture" | demonstration only after checkpoint verification and authorization | **NOT_RUN (authorization required)** | operator instruction: real model inference is separately authorized; no inference was performed |

No model weights, no new downloads, and no training data were added or
modified in M3-02A. The existing snapshots were only read and hashed.
