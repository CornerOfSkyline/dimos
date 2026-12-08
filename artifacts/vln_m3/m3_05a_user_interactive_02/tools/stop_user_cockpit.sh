#!/usr/bin/env bash
# Stop ONLY the M3-05A services created by start_user_cockpit.sh.
# It never calls `dimos stop`, never touches 8003, other cockpits, or the existing Isaac.
set -euo pipefail
ROOT=/home/zjf/workspace/dimos_ws-m3-04e2-live
BASE="$ROOT/artifacts/vln_m3/m3_05a_user_interactive_02"
LIVE="$BASE/live_run"
LOG="$LIVE/logs"
SOCKET=/tmp/m3_05a_user_interactive_02_reference.sock
STOPLOG="$LIVE/logs/stop_user_cockpit.log"
echo "=== stopping M3-05A user cockpit $(date -u +%FT%TZ) ===" | tee -a "$STOPLOG"

stop_group() {
  local name="$1" pidfile="$2" marker="$3"
  [ -f "$pidfile" ] || { echo "$name: no pid file" | tee -a "$STOPLOG"; return 0; }
  local pid; pid=$(cat "$pidfile")
  if ! kill -0 "$pid" 2>/dev/null; then echo "$name: already stopped ($pid)" | tee -a "$STOPLOG"; return 0; fi
  local args; args=$(ps -p "$pid" -o args= 2>/dev/null || true)
  if [[ "$args" != *"$marker"* ]]; then
    echo "$name: REFUSING to kill PID $pid; command does not match marker '$marker'" | tee -a "$STOPLOG"
    return 1
  fi
  echo "$name: TERM group $pid" | tee -a "$STOPLOG"
  kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
  if kill -0 "$pid" 2>/dev/null; then
    echo "$name: KILL group $pid" | tee -a "$STOPLOG"
    kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
  fi
}

# Validate and stop the DimOS cockpit first (its external relay is separate).
stop_group "dimOS cockpit" "$LOG/dimos_cockpit.pid" "isaac-agent-reference-vln-cockpit" || true
stop_group "TLS relay 7780" "$LOG/relay_7780.pid" "m3_05a_relay" || true
# If the relay outlived the main process, stop only the validated 7780 relay.
relay_pid=$(ss -ltnp 2>/dev/null | awk '/:7780 /{print $NF}' | sed -n 's/.*pid=\([0-9]*\).*/\1/p' | head -1)
if [ -n "${relay_pid:-}" ]; then
  args=$(ps -p "$relay_pid" -o args= 2>/dev/null || true)
  if [[ "$args" == *"dimos_ws-m3-04e2-live/dimos/web/relay/main.ts"* && "$args" == *"--port 7780"* ]]; then
    echo "relay 7780: TERM group $relay_pid" | tee -a "$STOPLOG"
    kill -TERM -- "-$relay_pid" 2>/dev/null || kill -TERM "$relay_pid" 2>/dev/null || true
  else
    echo "relay 7780: REFUSING to kill unvalidated PID $relay_pid" | tee -a "$STOPLOG"
  fi
fi
stop_group "Isaac reference" "$LOG/isaac_reference.pid" "isaac_reference_service.py" || true
stop_group "task30 vLLM" "$LOG/task30_vllm.pid" "task30/step_0500_hf" || true
rm -f "$SOCKET"
echo "--- remaining protected services ---" | tee -a "$STOPLOG"
ps -p 2474857,3360794 -o pid,etime,cmd --no-headers 2>/dev/null | tee -a "$STOPLOG" || true
echo "--- remaining M3-05A ports ---" | tee -a "$STOPLOG"
ss -ltn 2>/dev/null | grep -E ':8004|:7780|:9991|:18080' | tee -a "$STOPLOG" || true
echo "M3-05A stop complete; evidence preserved under $BASE" | tee -a "$STOPLOG"
