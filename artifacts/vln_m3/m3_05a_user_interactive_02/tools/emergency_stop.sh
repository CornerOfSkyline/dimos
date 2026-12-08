#!/usr/bin/env bash
# Independent of the Agent LLM and MCP.  The reference skill watches this file
# and cancels the active prefix-safe execution before the next primitive.
# This is final for the run; use a new authorized run to navigate again.
set -euo pipefail
BASE=/home/zjf/workspace/dimos_ws-m3-04e2-live/artifacts/vln_m3/m3_05a_user_interactive_02
touch "$BASE/live_run/EMERGENCY_STOP"
echo "EMERGENCY_STOP armed: $BASE/live_run/EMERGENCY_STOP"
echo "The current run is cancelled; do not reuse it. Use a new authorized Run ID."
