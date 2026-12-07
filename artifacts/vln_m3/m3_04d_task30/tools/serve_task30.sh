#!/usr/bin/env bash
# Serve the converted task30 step500 weights on GPU0, separate from the
# existing cockpit (GPU0) and ActiveVLN service (GPU1).  New port only.
set -euo pipefail
MODEL="${MODEL:-/home/zjf/models/task30/step_0500_hf}"
PORT="${PORT:-8004}"
export CUDA_VISIBLE_DEVICES=0
export VLLM_USE_FLASHINFER_SAMPLER=0
export CUDA_HOME=/home/zjf/workspace/dimos_ws/activevln-serve/lib/python3.12/site-packages/nvidia/cu13
exec /home/zjf/workspace/dimos_ws/activevln-serve/bin/python \
  -m vllm.entrypoints.openai.api_server \
  --model "$MODEL" \
  --served-model-name task30_step500 \
  --trust-remote-code \
  --limit-mm-per-prompt '{"image": 1, "video": 0}' \
  --mm-processor-kwargs '{"max_pixels": 65536, "min_pixels": 3136}' \
  --max-model-len 32768 \
  --dtype bfloat16 \
  --enforce-eager \
  --gpu-memory-utilization 0.45 \
  --host 127.0.0.1 \
  --port "$PORT"
