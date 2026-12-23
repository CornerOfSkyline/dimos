# M3-05-NATIVE-VLN — demo runbook

This runbook is for the operator-approved GPU window. It starts a **new**
Isaac reference instance and a new DimOS process; it does not stop or
reconfigure the existing 8003 service, the M3-05A cockpit on 7780, or the
existing Isaac servers. The already-running task30 vLLM on `127.0.0.1:8004`
may be reused; no second vLLM is started.

## 1. Paths

```bash
WT=/home/zjf/workspace/dimos_ws/.claude/worktrees/m3-05-native-vln-integration
DIMOS=$WT/dimos
PY=/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python
ISAAC_PY=/home/zjf/miniforge3/envs/vln_isaac51/bin/python
SESSION=m3-05-native-vln-$(date +%Y%m%d-%H%M%S)
BASE=$WT/artifacts/vln_m3/m3_05_native_vln/$SESSION
LIVE=$BASE/live_run
ISAAC_OUT=$BASE/isaac_service
SOCKET=/tmp/${SESSION}_reference.sock
DOMAIN=$SESSION
SCENE=/home/zjf/models/task30/vlnverse_scenes/kujiale_0047/start_result_navigation.usd
TASK30=/home/zjf/workspace/dimos_ws-m3-04e2-live/artifacts/vln_m3/m3_04e_task30_closed_loop
```

## 2. Preconditions

- `https://127.0.0.1:8004/v1/models` returns `task30_step500`.
- GPU0 has at least ~5 GB free for the new Isaac instance.
- Ports `7782`, `9992` are free.
- `$M3_05_AGENT_BASE_URL` points at the OpenAI-compatible Agent gateway
  (the model name comes from `ANTHROPIC_MODEL`, default
  `deepseek-V4.1-flash-1017`).
- The Agent credential is injected through a protected file, never on the
  command line or in a log:
  `export M3_05_AGENT_API_KEY_FILE=$HOME/.config/dimos/agent_api_key`
  with mode `0600`. The blueprint reads the file (falling back to the
  process environment only when the file variable is absent).
- The operator has approved the one-session budget:
  - ActiveVLN ≤ 24 real requests total,
  - Agent ≤ 40 real requests total,
  - wall clock ≤ 30 min,
  - at least two navigation tasks, one of them cancelled.

## 3. Start the new Isaac reference world

```bash
mkdir -p "$LIVE/logs" "$ISAAC_OUT"
setsid nohup env OMNI_KIT_ACCEPT_EULA=YES "$ISAAC_PY" \
  "$TASK30/tools/isaac_reference_service.py" \
  --scene "$SCENE" --out "$ISAAC_OUT" --socket "$SOCKET" \
  --width 256 --height 256 --focal 18 --aperture 36 \
  --camera-height 1.25 --resolution 0.02 \
  --headless --enable_cameras --device cuda:0 \
  > "$LIVE/logs/isaac_reference.log" 2>&1 < /dev/null &
echo $! > "$LIVE/logs/isaac_reference.pid"
for _ in $(seq 1 300); do
  [ -f "$ISAAC_OUT/ready.json" ] && [ -S "$SOCKET" ] && break
  sleep 1
done
[ -S "$SOCKET" ] || { echo "Isaac did not become ready"; exit 1; }
MAP="$ISAAC_OUT/map/collision_map_1.npz"
```

## 4. Start the native DimOS cockpit

```bash
INITIAL_POSE='{"x":2.904351234436035,"y":2.0773706436157227,"yaw_rad":-2.959035646330605}' \
PYTHONPATH="$DIMOS" \
LD_LIBRARY_PATH=/home/zjf/workspace/dimos_ws/libs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH} \
M3_05_NATIVE_OUT="$LIVE" \
M3_05_REFERENCE_SOCKET="$SOCKET" \
M3_05_MAP_NPZ="$MAP" \
M3_05_INITIAL_POSE_JSON="$INITIAL_POSE" \
M3_05_RUN_ID="$DOMAIN" \
M3_05_MCP_PORT=9992 \
M3_05_VLN_BASE_URL=http://127.0.0.1:8004/v1 \
M3_05_VLN_MODEL=task30_step500 \
M3_05_AGENT_BASE_URL="$M3_05_AGENT_BASE_URL" \
M3_05_AGENT_API_KEY_FILE="$M3_05_AGENT_API_KEY_FILE" \
setsid nohup "$PY" -m dimos.cli.dimos run native-vln-reference-cockpit \
  --transport zenoh --viewer none --zenoh-domain "$DOMAIN" \
  --n-workers 6 \
  --mcpserver.port 9992 \
  --nativevlnskill.base-url http://127.0.0.1:8004/v1 \
  --nativevlnskill.model task30_step500 \
  --nativevlnskill.motion-backend reference \
  --nativevlnskill.trace-dir "$LIVE/vln_trace" \
  --referenceworld.socket-path "$SOCKET" \
  --referenceworld.map-npz "$MAP" \
  --referenceworld.initial-pose-json "$INITIAL_POSE" \
  --agent.base-url "$M3_05_AGENT_BASE_URL" \
  --agent.trace-dir "$LIVE/agent_llm_trace" \
  > "$LIVE/logs/dimos_native.log" 2>&1 < /dev/null &
echo $! > "$LIVE/logs/dimos_native.pid"
```

The cockpit relay defaults to `https://127.0.0.1:7782/`; use the same viewer
token as the 7780 cockpit. No TLS relay is started by this runbook: the
cockpit's local relay is the native path. For LAN access add the same
external TLS relay/FRP steps as M3-05A, on a new port.

## 4b. Canonical agentic composition (opt-in)

The normal real-robot composition remains `unitree-go2-agentic-vln`
(activevln/streamvln). To use the native skill on the existing planner/PD
path without a ReferenceWorld:

```bash
dimos --simulation run unitree-go2-agentic-native \
  --nativevlnskill.base-url http://127.0.0.1:8003/v1
```

This composes the same `unitree_go2_spatial`, `McpServer`, `Agent` and
`_common_agentic` modules exactly once. It does not create a second Agent
or motion manager. On this backend `get_vln_recovery_options` reports
`recovery_requires_reference_collision_map`; use the reference composition
for map-checked recovery.

After a reference `BLOCKED`, first call `get_vln_status` and verify that
the same latest `run_id` has state `FAILED` and
`termination_reason=BLOCKED`. Wait until the background task has exited and
`CAP_MOVEMENT` is released. Then call `get_vln_recovery_options(run_id)`.
The response contains a short-lived `plan_id` and bounded `option_id` values.
Call `execute_vln_recovery_option(option_id, plan_id, run_id)` using those
exact identifiers. A plan is bound to its run, map SHA256, current exact
`observation_id` and start pose, expires after 60 seconds, is re-swept before
every primitive, rechecks revocation between primitives, and can be consumed
only once per run. Observation freshness fails closed: a missing or malformed
capture, a pre-action frame timeout, or a post-action stale frame rejects the
action rather than being accepted. If the pose or observation changed, the
plan expired, or the execution is refused, do not reuse the old IDs. An
explicit `stop_vln` (or `stop_reference(cleanup=False)`) revokes recovery for
the current/latest run; after a stop, options and old plans are refused and a
reissue is not allowed. The normal background cleanup uses
`stop_reference(cleanup=True)` and does not revoke. After a successful local
recovery, observe the new scene; only then decide whether to continue the
original task with a new VLN run. Local recovery alone is not route success.

`stop_vln` reports independent backend, background-loop, capability and
motion-authority fields and proves capability release for the exact acquire
token via `McpServer.capability_held_by_token`. `STOPPED` is returned only
when all required fields are confirmed; otherwise the result is
`STOP_REQUESTED_NOT_CONFIRMED`. An idle stop reports `NO_ACTIVE_TASK` without
claiming release. `physical_rest` is not proven by the reference world.

## 4c. Cockpit image check

The cockpit `color_image` channel now replays its last frame on viewer
attach. Verify with a real browser, not a screenshot taken immediately after
the viewer subscribes:

```bash
M3_05_CHROME=/path/to/chrome pytest -m web_browser \
  dimos/e2e_tests/test_native_vln_cockpit_cdp.py
```

Success requires a connected session, a decoded 64×64 canvas (non-default
width), and an `fps` badge fed by the relay.

## 5. Demo dialogue

Use one process, one Agent, one world.

1. **Before any navigation**: ask “你现在看到了什么？”. The Agent calls
   `observe`; the Video panel already shows the continuous RGB stream.
2. **First VLN task**: send one instruction from the M3-04E dataset. The
   Agent calls `navigate_with_vln` once. Do not send per-turn commands.
3. **After completion**: ask “你现在看到了什么？” again; no reset/restart.
4. **Second VLN task**: send another instruction. While it runs, ask to stop;
   the Agent calls `stop_vln` and reports a reference stop.
5. **Other native skill**: at minimum `observe`; if a spatial/tag skill is
   available in the composition, use it and label any unsupported data.

## 6. Stop

```bash
kill -TERM -- -"$(cat "$LIVE/logs/dimos_native.pid")" 2>/dev/null || true
kill -TERM -- -"$(cat "$LIVE/logs/isaac_reference.pid")" 2>/dev/null || true
```

Do not stop the shared 8004 vLLM, the 7780 cockpit, 8003, or any existing
Isaac server. Preserve `$BASE` as evidence.
