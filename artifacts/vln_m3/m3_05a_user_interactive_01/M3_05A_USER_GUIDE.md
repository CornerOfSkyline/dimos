# M3-05A — User Interactive Cockpit

Status: **USER_COCKPIT_READY / WAITING_FOR_USER_INPUT**

No navigation instruction has been sent. The single episode is untouched.

## 1. Access

The cockpit is served directly on the LAN with TLS:

```
https://172.23.53.132:7780/
```

Use **https**, not http. The relay binds `0.0.0.0:7780` (TCP + UDP).

The relay uses a private CA. If the browser warns, accept the certificate
once, or import this CA into the browser/OS trust store:

```
/home/zjf/workspace/dimos_ws/certs/dimos-relay-ca.pem
```

The certificate SAN is `IP:172.23.53.132, DNS:dimos.local, DNS:zjf-4090`.

The relay requires a viewer token. Read it on this machine and paste it into
the browser's **Connect** form:

```bash
python3 -c "import json; print(json.load(open('/home/zjf/workspace/dimos_ws/certs/relay-auth.json'))['viewers']['zjf'])"
```

After Connect, the page is a dimOS Cockpit with:

- **REFERENCE RGB** — first-person reference view.
- **VLN NAVIGATION AGENT** — Agent Chat.

Type a navigation instruction in `message the agent` and press **send**.

## 2. Initial view behavior

The reference runtime publishes `color_image` only after the Agent creates the
navigation episode and captures its initial observation. Therefore, before the
first instruction the Video panel shows **waiting for data**. This is expected.

No episode was created just to generate a preview; doing so would consume the
single allowed episode before you give a task.

Once you send a valid navigation instruction, the Agent creates the episode and
the first-person image appears. The Agent can also use
`observe_reference_navigation` to inspect the real image later.

If the Chat is connected but the Video panel stays at **waiting for data** while
captures exist, check the DimOS log for `encoding color_image failed`. The
known cause is a missing `libturbojpeg` for the relay bridge. This environment
was fixed by installing
`/usr/lib/x86_64-linux-gnu/libturbojpeg.so.0`; the start script also exports
`LD_LIBRARY_PATH=/home/zjf/workspace/dimos_ws/libs`. The final real capture is
shown in `live_run/cockpit_image_fixed.png`.

## 3. Scene and instruction

- Scene: `kujiale_0047`
- Episode: `fine__kujiale_0047_6_1`
- Start pose: `x=2.904351, y=2.077371, yaw=-169.5403°`
- Camera: 256×256, HFOV 90°, height 1.25 m
- Mode: FLASH_REFERENCE; `physical_success=false`

Verified standard instruction (exactly the task30 instruction):

> Walk forward through the doorway. Proceed straight ahead, passing a bathroom
> entrance on your right and a dining table with chairs on your right. Turn
> slightly left into the living room, and stop in front of the L-shaped couch
> with the television on the wall in front of you.

Use one clear instruction. The run allows **one episode**, so do not send a
throw-away instruction first. If you want to cancel before the Agent starts,
send “停止” before giving a navigation request.

## 4. Budget

| Item | Limit |
|---|---:|
| Episodes | 1 |
| Agent LLM requests (including image observation/Q&A) | 24 |
| ActiveVLN requests | 12 |
| Executed primitives | 45 |
| Recoveries (local or semantic) | 2 total |
| Episode wall-clock | 900 s |

The Agent LLM budget is enforced at the HTTP provider boundary by a local
proxy and a persisted ledger. Once exhausted, new model requests are refused.
The ActiveVLN ledger is independent.

Query:

```bash
cd /home/zjf/workspace/dimos_ws-m3-04e2-live
bash artifacts/vln_m3/m3_05a_user_interactive_01/tools/status_user_cockpit.sh
```

This is read-only; it does not send an Agent message or create an episode.

## 5. Stopping

### A. Chat stop (Agent-mediated)

Type exactly:

```
停止
```

This is the Agent's urgent-stop input path.

### B. Direct MCP stop (no Agent LLM)

```bash
cd /home/zjf/workspace/dimos_ws-m3-04e2-live
/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python \
  artifacts/vln_m3/m3_05a_user_interactive_01/tools/stop_agent_task.py
```

This calls `stop_reference_navigation` directly through the MCP server; the
Agent LLM is not involved. Before an episode exists it returns
`no_active_task` (verified). During an episode it revokes execution authority
and stops the reference runtime.

### C. Emergency file (independent of Agent LLM and MCP)

```bash
cd /home/zjf/workspace/dimos_ws-m3-04e2-live
bash artifacts/vln_m3/m3_05a_user_interactive_01/tools/emergency_stop.sh
```

This arms `live_run/EMERGENCY_STOP`; the reference skill watches the file and
cancels prefix-safe execution before the next primitive. It is deliberately
final for this run: the run cannot be resumed, and a new authorized run is
required. Use it if Chat/MCP is unresponsive.

### D. Shut down this test environment

```bash
cd /home/zjf/workspace/dimos_ws-m3-04e2-live
bash artifacts/vln_m3/m3_05a_user_interactive_01/tools/stop_user_cockpit.sh
```

The stop script validates command lines and stops only the PIDs created by
this session. It never calls the global `dimos stop` and never touches the
existing 8003, other cockpits or existing Isaac server. Evidence is preserved.

## 6. Current services / resources

| Service | PID |
|---|---:|
| task30 vLLM (127.0.0.1:8004) | 2418130 |
| Isaac Reference Service | 2422705 |
| DimOS cockpit / MCP (7780 / 9991) | 2426733 |
| Cockpit relay (7780) | 2426598 |
| MCP server worker | 2427123 |
| Agent LLM budget proxy (18080) | 2427120 |

GPU0: `29691 MiB / 49140 MiB` observed after startup. GPU1 is used by other
workloads and was not touched.

Existing protected services: 8003 PID 2474857 and existing Isaac PID 3360794.
The original 7780 cockpit was stopped per operator instruction; the new demo
now owns 7780.

## 7. Session paths

- Session: `artifacts/vln_m3/m3_05a_user_interactive_01/`
- Live logs/traces: `live_run/logs/`, `live_run/agent_llm_trace/`,
  `live_run/vln_trace/`
- Budget ledger: `live_run/agent_llm_budget.json` (created on first request)
- First-person captures: `isaac_service/captures/`
- Map: `isaac_service/map/collision_map_1.npz` (hash matches historical
  `43509710…`)
- Startup checks: `preflight/start_checks.json`, `preflight/start_status.txt`
- Initial cockpit screenshot: `live_run/cockpit_initial_lan_7780.png` (token form) and `cockpit_connected_lan_7780.png` (connected after token).

## 8. Safety

No real robot, Native physics, training, PPO change, RLinf, V2 or PR merge is
authorized. This is a reference-only interactive test. Do not use the tools
from this cockpit to command real hardware.
