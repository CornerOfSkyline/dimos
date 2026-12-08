#!/usr/bin/env bash
# Start the M3-05A user-interactive reference cockpit.
# This script only starts the services created by this session; it never stops
# or reconfigures the existing 8003 / other cockpit / Isaac server.
set -euo pipefail

ROOT=/home/zjf/workspace/dimos_ws-m3-04e2-live
PY=/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python
ISAAC_PY=/home/zjf/miniforge3/envs/vln_isaac51/bin/python
SESSION_ID=m3-05a-user-interactive-01
BASE="$ROOT/artifacts/vln_m3/m3_05a_user_interactive_01"
LIVE="$BASE/live_run"
ISAAC_OUT="$BASE/isaac_service"
SOCKET=/tmp/m3_05a_user_interactive_01_reference.sock
DOMAIN=m3-05a-user-interactive-01
LOG="$LIVE/logs"
MANIFEST="$LIVE/session_manifest.json"
TASK30="$ROOT/artifacts/vln_m3/m3_04e_task30_closed_loop"
EP="$TASK30/episode_identity.json"
MAN="$TASK30/model_manifest/model_identity.json"
SCENE=/home/zjf/models/task30/vlnverse_scenes/kujiale_0047/start_result_navigation.usd
HIST_MAP_HASH=43509710c0c793b48a8c32bc23479cf7e9b93cf3c3e5e032f5b4ea4d4a96bac0

mkdir -p "$LIVE/logs" "$ISAAC_OUT"
if [ -f "$LIVE/agent_llm_budget.json" ]; then
  echo "Refusing to start: $SESSION_ID already has a budget ledger; use a new Run ID." >&2
  exit 2
fi
for p in 8004 9991 18080 7780; do
  if ss -ltn 2>/dev/null | grep -q ":$p "; then
    echo "Refusing to start: port $p is already in use." >&2
    exit 2
  fi
done
if [ ! -f "$SCENE" ] || [ ! -f "$EP" ] || [ ! -f "$MAN" ]; then
  echo "Required scene/episode/manifest file missing." >&2
  exit 2
fi

cleanup_failed_start() {
  for pidfile in "$LOG/dimos_cockpit.pid" "$LOG/isaac_reference.pid" "$LOG/task30_vllm.pid"; do
    [ -f "$pidfile" ] || continue
    pid=$(cat "$pidfile")
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  done
  rm -f "$SOCKET"
}
trap cleanup_failed_start ERR

# A. task30 vLLM, existing verified script/config.
setsid nohup bash "$TASK30/tools/serve_task30.sh" \
  > "$LOG/task30_vllm.log" 2>&1 < /dev/null &
echo $! > "$LOG/task30_vllm.pid"
for _ in $(seq 1 180); do
  if curl -sf --max-time 2 http://127.0.0.1:8004/v1/models \
      > "$LOG/task30_models.json" 2>/dev/null; then break; fi
  sleep 1
done
if ! curl -sf --max-time 2 http://127.0.0.1:8004/v1/models > /dev/null; then
  echo "task30 vLLM did not become ready; see $LOG/task30_vllm.log" >&2
  exit 1
fi

# B. Isaac reference service, verified camera/map parameters.
rm -f "$SOCKET"
setsid nohup env OMNI_KIT_ACCEPT_EULA=YES "$ISAAC_PY" \
  "$TASK30/tools/isaac_reference_service.py" \
  --scene "$SCENE" --out "$ISAAC_OUT" --socket "$SOCKET" \
  --width 256 --height 256 --focal 18 --aperture 36 \
  --camera-height 1.25 --resolution 0.02 \
  --headless --enable_cameras --device cuda:0 \
  > "$LOG/isaac_reference.log" 2>&1 < /dev/null &
echo $! > "$LOG/isaac_reference.pid"
for _ in $(seq 1 300); do
  if [ -f "$ISAAC_OUT/ready.json" ] && [ -S "$SOCKET" ]; then break; fi
  sleep 1
done
if [ ! -f "$ISAAC_OUT/ready.json" ] || [ ! -S "$SOCKET" ]; then
  echo "Isaac reference service did not become ready; see $LOG/isaac_reference.log" >&2
  exit 1
fi
MAP="$ISAAC_OUT/map/collision_map_1.npz"
MAP_HASH=$("$PY" - "$ISAAC_OUT/map/collision_map_1.json" <<'PY'
import json,sys
print(json.load(open(sys.argv[1]))['hash'])
PY
)
if [ "$MAP_HASH" != "$HIST_MAP_HASH" ]; then
  echo "Refusing to start: collision map identity mismatch ($MAP_HASH)." >&2
  exit 1
fi

# C. DimOS cockpit; 8 workers for 7 reference modules + relay.
setsid nohup env PYTHONPATH="$ROOT/dimos" \
  M3_04E2_LIVE02_OUT="$LIVE" \
  M3_04E2_REFERENCE_SOCKET="$SOCKET" \
  M3_04E2_RUN_ID="$SESSION_ID" \
  "$PY" -m dimos.cli.dimos run isaac-agent-reference-vln-cockpit \
  --transport zenoh --viewer none \
  --zenoh-domain "$DOMAIN" \
  --serve-coordinator-rpc false \
  --listen-host 127.0.0.1 \
  --n-workers 8 \
  --dynamicrelaybridge-3c2d05d1e8.local-port 7780 \
  --mcpserver.port 9991 \
  --agentllmbudgetmodule.listen-port 18080 \
  --agentllmbudgetmodule.run-id "$SESSION_ID" \
  --agentllmbudgetmodule.ledger-path "$LIVE/agent_llm_budget.json" \
  --agentllmbudgetmodule.log-path "$LIVE/agent_llm_proxy.jsonl" \
  --agent.base-url http://127.0.0.1:18080/v1 \
  --agent.trace-dir "$LIVE/agent_llm_trace" \
  --referencevlnruntime.socket-path "$SOCKET" \
  --referencevlnruntime.map-npz "$MAP" \
  --referencevlnruntime.episode-identity-path "$EP" \
  --referenceactivevlnskill.map-npz "$MAP" \
  --referenceactivevlnskill.episode-identity-path "$EP" \
  --referenceactivevlnskill.model-manifest-path "$MAN" \
  --referenceactivevlnskill.base-url http://127.0.0.1:8004/v1 \
  --referenceactivevlnskill.run-id "$SESSION_ID" \
  --referenceactivevlnskill.trace-dir "$LIVE/vln_trace" \
  --referenceactivevlnskill.emergency-stop-path "$LIVE/EMERGENCY_STOP" \
  > "$LOG/dimos_cockpit.log" 2>&1 < /dev/null &
echo $! > "$LOG/dimos_cockpit.pid"

for _ in $(seq 1 180); do
  if grep -q 'Blueprint started' "$LOG/dimos_cockpit.log" 2>/dev/null; then break; fi
  if ! kill -0 "$(cat "$LOG/dimos_cockpit.pid")" 2>/dev/null; then
    echo "DimOS exited during startup; see $LOG/dimos_cockpit.log" >&2
    exit 1
  fi
  sleep 1
done
if ! grep -q 'Blueprint started' "$LOG/dimos_cockpit.log"; then
  echo "DimOS did not start; see $LOG/dimos_cockpit.log" >&2
  exit 1
fi
for _ in $(seq 1 60); do
  if "$PY" "$BASE/tools/mcp_check.py" >/dev/null 2>&1; then break; fi
  sleep 1
done
"$PY" "$BASE/tools/mcp_check.py" > "$LIVE/mcp_tools.json"
"$PY" "$BASE/tools/mcp_status.py" > "$LIVE/initial_status.json" 2>/dev/null || true

"$PY" - "$MANIFEST" "$SESSION_ID" "$DOMAIN" "$MAP_HASH" "$LOG" <<'PY'
import json, os, sys, time
from pathlib import Path
manifest, session_id, domain, map_hash, log = sys.argv[1:]
def pid(name):
    try: return int(Path(log, name + '.pid').read_text())
    except Exception: return None
json.dump({
  'session_id': session_id,
  'status': 'USER_COCKPIT_READY',
  'user_state': 'WAITING_FOR_USER_INPUT',
  'started_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
  'zenoh_domain': domain,
  'cockpit_url': 'http://127.0.0.1:7780/',
  'mcp_url': 'http://127.0.0.1:9991/mcp',
  'budget_proxy': 'http://127.0.0.1:18080/v1',
  'reference_socket': '/tmp/m3_05a_user_interactive_01_reference.sock',
  'map_hash': map_hash,
  'pids': {'task30_vllm': pid('task30_vllm'),
           'isaac_reference': pid('isaac_reference'),
           'dimos_cockpit': pid('dimos_cockpit')},
  'paths': {'live': 'artifacts/vln_m3/m3_05a_user_interactive_01/live_run',
            'isaac': 'artifacts/vln_m3/m3_05a_user_interactive_01/isaac_service'},
  'budget': {'episodes': 1, 'agent_llm': 24, 'activevln': 12,
             'primitives': 45, 'recoveries': 2, 'episode_timeout_s': 900},
  'declarations': {'real_robot': 'NOT_PERFORMED', 'native_physics': 'NOT_USED',
                   'merge': 'NOT_AUTHORIZED'},
}, open(manifest, 'w'), indent=1)
PY
trap - ERR
echo "USER_COCKPIT_READY"
echo "WAITING_FOR_USER_INPUT"
echo "Cockpit: http://127.0.0.1:7780/"
echo "MCP:     http://127.0.0.1:9991/mcp"
echo "Session: $BASE"
