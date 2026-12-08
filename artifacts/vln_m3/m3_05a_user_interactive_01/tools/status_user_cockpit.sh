#!/usr/bin/env bash
set -euo pipefail
ROOT=/home/zjf/workspace/dimos_ws-m3-04e2-live
PY=/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python
BASE="$ROOT/artifacts/vln_m3/m3_05a_user_interactive_01"
LIVE="$BASE/live_run"
echo "=== M3-05A user cockpit status ==="
if [ ! -f "$LIVE/session_manifest.json" ]; then
  echo "No session manifest. Start with start_user_cockpit.sh." >&2
  exit 1
fi
"$PY" - "$LIVE/session_manifest.json" <<'PY'
import json, os, sys
m=json.load(open(sys.argv[1]))
print('session:',m['session_id'])
print('declared:',m.get('status'),m.get('user_state'))
for name,pid in m.get('pids',{}).items():
    alive=False
    if pid:
        try:
            os.kill(int(pid),0); alive=True
        except Exception: pass
    print(f'pid {name}: {pid} alive={alive}')
print('cockpit:',m.get('cockpit_url'))
print('mcp:',m.get('mcp_url'))
print('map hash:',m.get('map_hash'))
PY
echo '--- relay info ---'
curl -sk --max-time 3 https://127.0.0.1:7780/api/info || true
echo
echo '--- listening ports ---'
ss -ltnp 2>/dev/null | grep -E ':8003|:8004|:7780|:9991|:18080' || true
echo '--- GPU ---'
nvidia-smi --query-gpu=index,memory.used,memory.total,utilization.gpu --format=csv,noheader
echo '--- viewer access ---'
echo 'URL: https://172.23.53.132:7780/ (viewer token required)'
echo "Token: python3 -c \"import json; print(json.load(open('/home/zjf/workspace/dimos_ws/certs/relay-auth.json'))['viewers']['zjf'])\""
echo '--- Agent LLM budget (HTTP proxy ledger) ---'
"$PY" - "$LIVE/agent_llm_budget.json" <<'PY'
import json, os, sys
p=sys.argv[1]
if not os.path.exists(p):
    print('used=0 remaining=24 (no request yet)')
else:
    d=json.load(open(p)); print(f"used={d.get('used')} remaining={d.get('remaining')} max={d.get('max_requests')}")
PY
echo '--- ActiveVLN budget (episode ledger) ---'
shopt -s nullglob
files=("$LIVE"/vln_trace/*_activevln_budget.json)
if [ ${#files[@]} -eq 0 ]; then echo 'used=0 remaining=12 (no episode yet)'; else
  for f in "${files[@]}"; do "$PY" - "$f" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); print(f"used={d.get('used')} remaining={d.get('remaining')} max={d.get('max_requests')} run={d.get('run_id')}")
PY
  done
fi
echo '--- MCP tools / status (read-only; no navigation) ---'
if "$PY" "$BASE/tools/mcp_check.py" >/dev/null 2>&1; then echo 'MCP tools: READY'; else echo 'MCP tools: NOT READY'; fi
"$PY" "$BASE/tools/mcp_status.py" 2>/dev/null || true
echo '--- Emergency stop file ---'
if [ -e "$LIVE/EMERGENCY_STOP" ]; then echo 'ARMED (run is cancelled)'; else echo 'not armed'; fi
