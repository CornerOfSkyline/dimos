#!/usr/bin/env bash
# Start the M3-05A user-interactive reference cockpit on LAN port 7780.
# The cockpit is served by a TLS relay on 0.0.0.0:7780; the DimOS bridge
# connects to it as an external relay. Existing 8003 / other cockpits and the
# existing Isaac server are never stopped or reconfigured.
set -euo pipefail

ROOT=/home/zjf/workspace/dimos_ws-m3-04e2-live
PY=/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python
ISAAC_PY=/home/zjf/miniforge3/envs/vln_isaac51/bin/python
SESSION_ID=m3-05a-user-interactive-02
BASE="$ROOT/artifacts/vln_m3/m3_05a_user_interactive_02"
LIVE="$BASE/live_run"
ISAAC_OUT="$BASE/isaac_service"
SOCKET=/tmp/m3_05a_user_interactive_02_reference.sock
DOMAIN=m3-05a-user-interactive-02
LOG="$LIVE/logs"
MANIFEST="$LIVE/session_manifest.json"
TASK30="$ROOT/artifacts/vln_m3/m3_04e_task30_closed_loop"
EP="$TASK30/episode_identity.json"
MAN="$TASK30/model_manifest/model_identity.json"
SCENE=/home/zjf/models/task30/vlnverse_scenes/kujiale_0047/start_result_navigation.usd
CERTS=/home/zjf/workspace/dimos_ws/certs
CERT="$BASE/certs/m3_05a_relay_short_fullchain.pem"
KEY="$BASE/certs/m3_05a_relay.key"
CA="$CERTS/dimos-relay-ca.pem"
AUTH="$CERTS/relay-auth.json"
ROBOT_ID=zjf-4090
LAN_IP=172.23.53.132
RELAY_URL="https://$LAN_IP:7780"
HIST_MAP_HASH=43509710c0c793b48a8c32bc23479cf7e9b93cf3c3e5e032f5b4ea4d4a96bac0
TURBOJPEG_LIB=/home/zjf/workspace/dimos_ws/libs

mkdir -p "$LIVE/logs" "$ISAAC_OUT"
if [ -f "$LIVE/agent_llm_budget.json" ]; then
  echo "Refusing to start: $SESSION_ID already has a budget ledger; use a new Run ID." >&2
  exit 2
fi
for p in 8004 9991 18080; do
  if ss -ltn 2>/dev/null | grep -q ":$p "; then
    echo "Refusing to start: TCP port $p is already in use." >&2
    exit 2
  fi
done
if ss -ltn 2>/dev/null | grep -q ':7780 ' || ss -lun 2>/dev/null | grep -q ':7780 '; then
  echo "Refusing to start: port 7780 (TCP or UDP) is already in use." >&2
  exit 2
fi
for f in "$SCENE" "$EP" "$MAN" "$CERT" "$KEY" "$CA" "$AUTH"; do
  [ -f "$f" ] || { echo "Required file missing: $f" >&2; exit 2; }
done

cleanup_failed_start() {
  for pidfile in "$LOG/dimos_cockpit.pid" "$LOG/relay_7780.pid" \
                 "$LOG/isaac_reference.pid" "$LOG/task30_vllm.pid"; do
    [ -f "$pidfile" ] || continue
    pid=$(cat "$pidfile")
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  done
  rm -f "$SOCKET"
}
trap cleanup_failed_start ERR

# A. task30 vLLM (GPU0, 8004), unchanged verified config.
setsid nohup bash "$TASK30/tools/serve_task30.sh" \
  > "$LOG/task30_vllm.log" 2>&1 < /dev/null &
echo $! > "$LOG/task30_vllm.pid"
for _ in $(seq 1 180); do
  if curl -sf --max-time 2 http://127.0.0.1:8004/v1/models \
      > "$LOG/task30_models.json" 2>/dev/null; then break; fi
  sleep 1
done
curl -sf --max-time 2 http://127.0.0.1:8004/v1/models >/dev/null || {
  echo "task30 vLLM did not become ready; see $LOG/task30_vllm.log" >&2; exit 1; }

# B. Isaac reference service (GPU0, Unix socket, verified camera/map).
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
[ -f "$ISAAC_OUT/ready.json" ] && [ -S "$SOCKET" ] || {
  echo "Isaac reference service did not become ready; see $LOG/isaac_reference.log" >&2; exit 1; }
MAP="$ISAAC_OUT/map/collision_map_1.npz"
MAP_HASH=$("$PY" - "$ISAAC_OUT/map/collision_map_1.json" <<'PY'
import json,sys
print(json.load(open(sys.argv[1]))['hash'])
PY
)
[ "$MAP_HASH" = "$HIST_MAP_HASH" ] || {
  echo "Refusing to start: collision map identity mismatch ($MAP_HASH)." >&2; exit 1; }

# C. TLS relay on 0.0.0.0:7780 (LAN reachable, real certificate + auth).
# It serves the cockpit dist from this worktree; DimOS connects as a robot.
DENO=$("$PY" -c 'from dimos.utils.deno import ensure_deno; print(ensure_deno())')
RELAY_KEY=$("$PY" - "$AUTH" "$ROBOT_ID" <<'PY'
import json,sys
print(json.load(open(sys.argv[1]))['robots'][sys.argv[2]])
PY
)
setsid nohup env NO_COLOR=1 "$DENO" run \
  --v8-flags=--expose-gc --frozen --node-modules-dir=none \
  --allow-read="$ROOT/dimos/web,$CERTS,$BASE/certs" --allow-net \
  --config "$ROOT/dimos/web/deno.json" "$ROOT/dimos/web/relay/main.ts" \
  --cockpit-dir "$ROOT/dimos/web/cockpit/dist" \
  --sdk-dir "$ROOT/dimos/web/sdk/dist" \
  --port 7780 --host 0.0.0.0 \
  --cert "$CERT" --key "$KEY" --auth-file "$AUTH" \
  > "$LOG/relay_7780.log" 2>&1 < /dev/null &
echo $! > "$LOG/relay_7780.pid"
for _ in $(seq 1 60); do
  if curl -skf --max-time 2 https://127.0.0.1:7780/api/info \
      > "$LIVE/relay_info.json" 2>/dev/null; then break; fi
  sleep 1
done
curl -skf --max-time 2 https://127.0.0.1:7780/api/info >/dev/null || {
  echo "TLS relay did not become ready; see $LOG/relay_7780.log" >&2; exit 1; }
curl -skf --max-time 2 "https://$LAN_IP:7780/api/info" >/dev/null || {
  echo "TLS relay is not reachable on $LAN_IP:7780" >&2; exit 1; }

# D. DimOS cockpit; external relay, 8 workers.  LD_LIBRARY_PATH lets the
# relay bridge's JPEG encoder find the local libturbojpeg (otherwise the
# cockpit silently shows no images even though captures exist).
PYTHONPATH="$ROOT/dimos" LD_LIBRARY_PATH="$TURBOJPEG_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
  "$PY" -c 'from dimos.utils.turbojpeg import get_turbojpeg; get_turbojpeg()' || {
  echo "TurboJPEG is unavailable; the cockpit image encoder would fail." >&2
  exit 1
}
setsid nohup env PYTHONPATH="$ROOT/dimos" \
  LD_LIBRARY_PATH="$TURBOJPEG_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
  M3_04E2_LIVE02_OUT="$LIVE" \
  M3_04E2_REFERENCE_SOCKET="$SOCKET" \
  M3_04E2_RUN_ID="$SESSION_ID" \
  "$PY" -m dimos.cli.dimos run isaac-agent-reference-vln-cockpit \
  --transport zenoh --viewer none \
  --zenoh-domain "$DOMAIN" \
  --serve-coordinator-rpc false \
  --listen-host 127.0.0.1 \
  --n-workers 8 \
  --dynamicrelaybridge-3c2d05d1e8.relay-url "$RELAY_URL" \
  --dynamicrelaybridge-3c2d05d1e8.relay-ca "$CA" \
  --dynamicrelaybridge-3c2d05d1e8.relay-key "$RELAY_KEY" \
  --dynamicrelaybridge-3c2d05d1e8.robot-id "$ROBOT_ID" \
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
  kill -0 "$(cat "$LOG/dimos_cockpit.pid")" 2>/dev/null || {
    echo "DimOS exited during startup; see $LOG/dimos_cockpit.log" >&2; exit 1; }
  sleep 1
done
grep -q 'Blueprint started' "$LOG/dimos_cockpit.log" || {
  echo "DimOS did not start; see $LOG/dimos_cockpit.log" >&2; exit 1; }
for _ in $(seq 1 60); do
  if "$PY" "$BASE/tools/mcp_check.py" >/dev/null 2>&1; then break; fi
  sleep 1
done
"$PY" "$BASE/tools/mcp_check.py" > "$LIVE/mcp_tools.json"
"$PY" "$BASE/tools/mcp_status.py" > "$LIVE/initial_status.json" 2>/dev/null || true
# The bridge must have connected to the external relay, not spawned one.
if grep -q 'starting relay:' "$LOG/dimos_cockpit.log"; then
  echo "DimOS unexpectedly spawned a local relay; refusing external-relay claim." >&2
  exit 1
fi
grep -q 'relay bridge up' "$LOG/dimos_cockpit.log" || {
  echo "DimOS relay bridge did not connect; see $LOG/dimos_cockpit.log" >&2; exit 1; }

"$PY" - "$MANIFEST" "$SESSION_ID" "$DOMAIN" "$MAP_HASH" "$LOG" "$RELAY_URL" <<'PY'
import json, sys, time
from pathlib import Path
manifest, session_id, domain, map_hash, log, relay_url = sys.argv[1:]
def pid(name):
    try: return int(Path(log, name + '.pid').read_text())
    except Exception: return None
json.dump({
  'session_id': session_id,
  'status': 'USER_COCKPIT_READY',
  'user_state': 'WAITING_FOR_USER_INPUT',
  'started_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
  'zenoh_domain': domain,
  'cockpit_url': relay_url + '/',
  'mcp_url': 'http://127.0.0.1:9991/mcp',
  'budget_proxy': 'http://127.0.0.1:18080/v1',
  'reference_socket': '/tmp/m3_05a_user_interactive_02_reference.sock',
  'map_hash': map_hash,
  'pids': {'task30_vllm': pid('task30_vllm'),
           'isaac_reference': pid('isaac_reference'),
           'relay_7780': pid('relay_7780'),
           'dimos_cockpit': pid('dimos_cockpit')},
  'paths': {'live': 'artifacts/vln_m3/m3_05a_user_interactive_02/live_run',
            'isaac': 'artifacts/vln_m3/m3_05a_user_interactive_02/isaac_service'},
  'budget': {'episodes': 1, 'agent_llm': 24, 'activevln': 12,
             'primitives': 45, 'recoveries': 2, 'episode_timeout_s': 900},
  'declarations': {'real_robot': 'NOT_PERFORMED', 'native_physics': 'NOT_USED',
                   'merge': 'NOT_AUTHORIZED'},
}, open(manifest, 'w'), indent=1)
PY
trap - ERR
echo "USER_COCKPIT_READY"
echo "WAITING_FOR_USER_INPUT"
echo "Cockpit: $RELAY_URL/"
echo "MCP:     http://127.0.0.1:9991/mcp"
echo "Session: $BASE"
