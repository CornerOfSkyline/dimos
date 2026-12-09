# M3-05-NATIVE-VLN — execution report

- Task: `M3-05-NATIVE-VLN`
- Branch: `task/m3-05-native-vln-integration`
- Base: `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b` (remote `main` ref verified)
- Delivery SHA: `a8c2dc1fb3999da79165cee787bf9caa37d79d81`
- Result: **REVIEW_READY** — native composition, continuous observation,
  two-task lifecycle and user cancellation are demonstrated; the cockpit
  image panel itself is **not visually verified** (see gaps).
- Merge: **NOT_AUTHORIZED**

## 1. What was delivered

| Deliverable | Path / result |
|---|---|
| Native architecture inventory | `docs/engineering/M3_05_NATIVE_VLN_ARCHITECTURE.md` |
| Persistent reference sim module | `dimos/navigation/experimental/native_vln/reference_world.py` |
| Minimal native VLN skill | `dimos/navigation/experimental/native_vln/skill.py` |
| Native composition | `dimos/robot/unitree/go2/blueprints/agentic/native_vln_reference.py` |
| Cockpit composition | `.../native_vln_reference_cockpit.py` (local port 7782) |
| Runbook | `docs/engineering/M3_05_NATIVE_VLN_RUNBOOK.md` |
| Agent image observation | `ObserveSkill(encode_image=True)` returns real MCP image content |
| MCP stop preemption | `_HOLDER_STOP_TOOLS["navigate_with_vln"] = "stop_vln"` |
| Agent explicit provider | `AgentConfig.base_url/api_key/max_retries` (migrated from the
  M3-04E2 branch, backward compatible) |

The new composition has no Supervisor, dedicated scheduler or budget proxy.
`navigate_with_vln` starts one background `CAP_MOVEMENT` task and returns
immediately; the skill runs the complete policy loop internally. The Agent can
continue accepting user input, including `stop_vln`, while it runs.

## 2. Acceptance matrix (real runs)

Evidence root: `artifacts/vln_m3/m3_05_native_vln/live_run_01/`.

| Item | Result | Evidence |
|---|---|---|
| E1 startup + observation | **PASS (image via MCP)** | attempt_05: Agent called `observe`, received an actual image artifact and described the corridor, wardrobe, doorway and far room. No VLN task existed. |
| E1 cockpit image panel | **PASS (M3-05.1 recheck)** | The live screenshot in M3-05 was taken before the first encoded frame. In M3-05.1 a real Chromium CDP run with the CPU ReferenceWorld fixture decoded a 64×64 canvas at 4.5–5.0 fps; `color_image` now also replays its last frame on viewer attach. See `M3_05_1_NATIVE_VLN_REPORT.md`. |
| E2 first VLN task | **PASS (task lifecycle)** | `c644d863…`: 3/3 turns, x 2.904→0.1798, y≈1.969, termination `TURN_BUDGET_EXHAUSTED`; last action `BLOCKED (occupied_footprint)`. No physical motion. |
| E3 observation after task | **PASS** | Same process/world; Agent observed after task and described the doorway/table view; no restart or pose reset. |
| E4 second task + user cancel | **PASS** | `d46bbc2f…`: 2/3 turns, `CANCELLED` / `USER_CANCELLED`. MCP logged “Stop tool preempting capability holder … tool=stop_vln”; capability `movement` released. Last completed action moved 0.50 m; `measured_rest=false`, reference stop only. |
| E5 other native skill | **PASS (Observe)** | `observe` used repeatedly for E1/E3. Spatial/native-nav skills were not wired because this backend has no LiDAR/costmap/contact data. |
| Continuous RGB without task | **PASS** | `attempt_06` capture directory grew continuously before any task; `observe` returned 256×256 RGB frames. |
| Honest unsupported sensors | **PASS** | `ReferenceWorld.get_world_status()` reports `lidar/depth/contacts/costmap=false`; every action result says `physical_success=false`. |

## 3. Live sessions (all attempts preserved)

The live work needed several restarts to fix integration defects. No acceptance
criteria were lowered and no benchmark episode was replayed to fake a success.

| Attempt | Outcome | Defect found / fix |
|---|---|---|
| 01 | Agent observed only metadata | `ObserveSkill` returned a bare `Image`; MCP sent its text repr. Added `encode_image=True` image content. |
| 02 | First task 10 turns; no mid-task stop | `navigate_with_vln` blocked the MCP call until the loop ended. Made it asynchronous. |
| 03 | Agent stuck on old MCP 9991 | explicit `--agent.mcp-server-url` for the native port. |
| 04 | First task + second task ran, cancel refused | stop tool was refused because holder `navigate_with_vln` had no preemption entry. Added `stop_vln`. |
| 05 | **Main demo E1–E4 passed** | evidence in `attempt_05_main_demo/`. |
| 06 | Cockpit panel check | UI connected; image panel still “waiting for data” in headless Chromium. |

## 4. Real model usage

| Resource | Final demo session (attempt 05) | All live attempts |
|---|---:|---:|
| ActiveVLN requests | 5 | **23 / 24** |
| Agent LLM requests | 14 | 41 (one above the suggested 40 because of attempts 01–04) |
| Episodes | 2 tasks, 1 cancelled | no benchmark episode; reference-only |
| Wall clock (live window) | ~5 min | ~22 min (10:06–10:28 UTC) |

The 24-request ActiveVLN cap was respected across all attempts. The Agent cap
was exceeded by one request in total because two integration attempts were
needed; the final demo session itself used 14. This is recorded rather than
hidden. No further model calls were made after the demo.

## 5. Test results

Command:
`pytest dimos/navigation/experimental/native_vln/test_native_vln.py
dimos/navigation/experimental/active_vln/test_active_vln.py
dimos/agents/skills/test_observe_skill.py::test_image_observation_result_encodes_actual_image_content
dimos/agents/mcp/test_mcp_server.py dimos/robot/test_all_blueprints_generation.py`

Result: **45 passed**. The full `test_observe_skill.py` legacy LCM fixture is
the known pre-existing LCM/thread environmental failure; the new image-content
test passes under the same environment.

## 6. Evidence paths

- `live_run_01/attempt_05_main_demo/dimos_native.log` — E1–E4 agent/tool/VLN log.
- `.../attempt_05_main_demo/vln_trace/native_vln_requests.jsonl` — 5 policy
  request/response records; images reduced to sha256/encoded length.
- `.../attempt_05_main_demo/agent_llm_trace/` — 14 Agent request/response pairs.
- `.../isaac_service/captures/` — real 256×256 reference frames, including
  `cap_0070.png` (first task block) and `cap_0120.png` (cancel action).
- `live_run_01/attempt_04_async_preempt_missing/` — cancellation refusal
  evidence before the preemption fix (8 ActiveVLN requests).
- `live_run_01/attempt_02_sync_skill/` — synchronous-skill evidence
  (10 ActiveVLN requests).
- `live_run_01/cockpit_7782.png`, `cockpit_7782_verified.png` — connected
  cockpit UI; both show the image panel waiting.
- `live_run_01/isaac_service/map/collision_map_1.json` — map hash
  `43509710…` matches the historical reference map.

## 7. Known gaps / next steps

1. **Cockpit image panel**: the relay bridge reports a `color_image` viewer
   and starts encoding, but the panel receives no frame in headless Chromium.
   The underlying stream is proven by `observe` and continuous captures. Next
   task should instrument `RelayBridgeModule`/the browser WebTransport path;
   do not treat the screenshot as a successful image display.
2. **VLN task blocker**: the frozen policy still drives into the known
   `(x≈0.18, y≈1.97)` pinch. The native skill reports BLOCKED but has no
   Agent-facing local-recovery option tool. E2 therefore ended on the turn
   budget, not on goal success. This is a real policy/scene limitation, not
   a fabricated success.
3. **Physical backends** (Native Isaac Go2 primitive/trajectory execution) were
   not migrated into this blueprint. The `planner_pd` backend remains available
   for a stack that provides `_navigation` and `cmd_vel`; physical execution
   still requires the future unified motion interface.
4. **Agent image turn**: the first `observe` response carries metadata and the
   actual image arrives as an immediate follow-up artifact; the Agent corrected
   itself and described the image. Future work can fold both into one turn.

## 8. Declarations

No real robot connection or motion; no Native Physics; no training; no PPO
change; no RLinf; no V2; no PR merge. The 8003 service, 7780 cockpit and all
pre-existing Isaac servers were preserved. The new 7782/9992 processes and the
new Isaac instance were stopped; GPU0 returned to its pre-demo usage. The
historical M3-04E2 result (NE 1.363 m, 3.0 m threshold) is frozen and was not
rerun or mixed with the 0.75 m criterion.
