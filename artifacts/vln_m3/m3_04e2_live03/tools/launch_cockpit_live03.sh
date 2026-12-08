#!/usr/bin/env bash
# M3-04E2-LIVE-03 cockpit launch, isolated from 8003 / 7780 / existing Isaac.
set -euo pipefail
ROOT=/home/zjf/workspace/dimos_ws-m3-04e2-live
PY=/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python
OUT="$ROOT/artifacts/vln_m3/m3_04e2_live03/live_run"
MAP="$ROOT/artifacts/vln_m3/m3_04e2_live03/isaac_service/map/collision_map_1.npz"
EP="$ROOT/artifacts/vln_m3/m3_04e_task30_closed_loop/episode_identity.json"
MAN="$ROOT/artifacts/vln_m3/m3_04e_task30_closed_loop/model_manifest/model_identity.json"
export PYTHONPATH="$ROOT/dimos"
export M3_04E2_LIVE02_OUT="$OUT"
export M3_04E2_REFERENCE_SOCKET=/tmp/m3_04e2_live03_reference.sock
export M3_04E2_RUN_ID=m3-04e2-live03
exec "$PY" -m dimos.cli.dimos run isaac-agent-reference-vln-cockpit \
  --transport zenoh --viewer none \
  --zenoh-domain m3-04e2-live03 \
  --serve-coordinator-rpc false \
  --listen-host 127.0.0.1 \
  --mcpserver.port 9991 \
  --agentllmbudgetmodule.listen-port 18080 \
  --agentllmbudgetmodule.run-id m3-04e2-live03 \
  --agentllmbudgetmodule.ledger-path "$OUT/agent_llm_budget.json" \
  --agentllmbudgetmodule.log-path "$OUT/agent_llm_proxy.jsonl" \
  --agent.base-url http://127.0.0.1:18080/v1 \
  --agent.trace-dir "$OUT/agent_llm_trace" \
  --referencevlnruntime.socket-path /tmp/m3_04e2_live03_reference.sock \
  --referencevlnruntime.map-npz "$MAP" \
  --referencevlnruntime.episode-identity-path "$EP" \
  --referenceactivevlnskill.map-npz "$MAP" \
  --referenceactivevlnskill.episode-identity-path "$EP" \
  --referenceactivevlnskill.model-manifest-path "$MAN" \
  --referenceactivevlnskill.base-url http://127.0.0.1:8004/v1 \
  --referenceactivevlnskill.trace-dir "$OUT/vln_trace" \
  --referenceactivevlnskill.emergency-stop-path "$OUT/EMERGENCY_STOP"
