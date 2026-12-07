# M3-04E2-LIVE-02 — Native Agent + task30 + Isaac Reference Live Run

- Task: `M3-04E2-LIVE-02-NATIVE-AGENT-VLN-LIVE`
- Branch: `task/m3-04e2-live-agent-vln`
- Live-run code SHA: **`f842df00b223872c8cd4d9ce52d92855ed42d286`**
- Base: `80707ac59ebb481eec9452a5860499c0b3d4a1d0`
- Final status: **FAILED — BLOCKED_BUDGET** (real live run, one episode, no rerun)
- Merge: **NOT_AUTHORIZED**

## 1. Outcome first

The native Agent → MCP → Supervisor → ActiveVLN → PrefixSafe → Isaac reference
loop ran for real. The Agent created the single episode, issued real tool
calls, executed two safe chunks, observed two real blocked prechecks, used
both semantic recoveries, and stopped through the Supervisor after the
third same-pose block. The reference goal was **not** reached; the policy
never emitted STOP, and the independent verifier was therefore never run.

This is a real failure, not a MockModel or offline-fixture result.

## 2. Acceptance flags

| Flag | Result |
|---|---|
| NATIVE_AGENT_LIVE_PASS | **true** |
| AGENT_TOOL_CALLING_PASS | **true** |
| AGENT_VLN_CLOSED_LOOP_PASS | **true** (≥2 real VLN decisions, actual execution, new observations) |
| PREFIX_SAFE_LIVE_PASS | **true** (complete primitives only; blocked prefix preserved; zero-motion chunks explicit) |
| AGENT_RECOVERY_EXERCISED | **true** (2/2 semantic recoveries) |
| AGENT_RECOVERY_PASS | **false** (no safe progress after either recovery) |
| REFERENCE_GOAL_REACHED | **false** |
| MODEL_STOP_EMITTED | **false** |
| REFERENCE_NAVIGATION_SUCCESS | **false** |
| PHYSICAL_MOTION_SUCCESS | **false** (always false; no physical robot) |

Budgets:

| Item | Used | Limit |
|---|---:|---:|
| Episodes | 1 | 1 |
| Agent LLM requests (including controlled tool check) | 15 | 24 |
| ActiveVLN requests | 5 | 12 |
| Executed primitives | 6 (11 base-action equivalents) | 45 |
| Recoveries | 2 (one extra rejected for length, not counted) | 2 |
| Episode wall-clock | ~37 s | 900 s |
| Full navigation reruns | 0 | 0 |

## 3. Live execution

| Turn | Raw policy output | Execution | Pose result |
|---|---|---|---|
| 1 | `move forward 25cm, turn right 15 degrees, move forward 75cm` | COMPLETED, 3 primitives | x 2.904→1.911, yaw −169.54° |
| 2 | `move forward 75cm, turn left 15 degrees, move forward 75cm` | COMPLETED, 3 primitives | x→0.426, y 2.015, yaw −169.54° |
| 3 | `move forward 75cm, move forward 25cm, turn right 15 degrees` | **BLOCKED**, 0 primitives | unchanged |
| 4 | `move forward 75cm, move forward 25cm, turn left 15 degrees` | **BLOCKED**, 0 primitives | unchanged |
| 5 | `move forward 75cm, move forward 25cm, turn left 15 degrees` | **BLOCKED**, 0 primitives | unchanged |

Exact block pose: `(x=0.425676, y=2.014565, yaw=-169.5403°)`, reason
`occupied_footprint`, first action `forward 75cm`. The Supervisor classified
all three as **safety precheck rejections**, not physical collisions:
`collision_precheck_blocks=3`, `physical_collision=NOT_OBSERVED`.

Recovery 1 asked for an open alignment through the doorway/dining area.
Recovery 2 explicitly told the policy not to repeat the blocked straight line
and to find open floor off to the left. Neither changed the policy action: it
re-emitted straight-ahead forward commands. The two recoveries produced zero
executed primitives; the third block exhausted `blocked_budget` and the
Supervisor returned `FAILED` / `BLOCKED_BUDGET` / STOP.

The Agent's own final narrative claimed yaw −169.54° was “reverse” of the
instruction. That diagnosis is incorrect: −169.54° is the episode's intended
initial heading toward the goal, and the first two chunks moved ~2.48 m toward
the goal. The real failure is that the policy repeatedly commanded a 75 cm
straight line at `(0.426, 2.015)` into an occupied footprint outside the
reference path, and the semantic recovery context did not induce a turn.

## 4. What was fixed before the live run

- **Cross-worker Agent LLM budget**: `AgentConfig` now has explicit
  `base_url`/`api_key`/`max_retries`; the Agent is configured with the proxy
  URL directly, not through worker-shared `os.environ`. The proxy persists
  its atomic ledger, allows only `/v1/chat/completions` and `/v1/responses`,
  disables upstream fallback paths, and fails closed. A real Agent in one
  worker and the proxy in another worker was tested with 25 user turns:
  exactly 24 upstream requests reached the Mock Provider and the 25th
  returned 429 before upstream.
- **Supervisor-gated high-level tools**: the reference skill's inference and
  execution primitives are now RPCs, not public skills. The Agent sees only
  `observe_reference_navigation`, `start_reference_navigation`,
  `advance_reference_navigation`, `recover_reference_navigation`,
  `get_reference_navigation_status`, `verify_reference_goal`, and
  `stop_reference_navigation`. The Supervisor maps task/session IDs 1:1,
  admits one episode per run, binds each decision to task/run/observation/
  map/chunk IDs, consumes a decision once, and rejects stale, duplicate,
  unauthorized or post-stop execution. `advance` is one VLN request and one
  prefix-safe chunk; it never loops the episode.
- **Execution history**: raw policy output, real execution feedback and the
  next policy context are separate. Complete chunks keep the original task30
  response; partial/zero-motion chunks use an explicit
  `EXPERIMENTAL_AGENT_ASSISTED_CONTEXT_*` executed-prefix entry. Blocked and
  skipped actions are never represented as completed.
- **Verification and stop**: the independent geometric verifier reads the
  real runtime pose and returns only the conclusion/evidence ID to the Agent;
  the Agent cannot submit `verified=true`. `stop_reference_navigation` and an
  external `cancel_reference_navigation` RPC/emergency-stop file provide
  non-LLM cancellation paths.
- **Blueprint/CLI**: `isaac-agent-reference-vln` and
  `isaac-agent-reference-vln-cockpit` are registered in the generated
  `all_blueprints.py`; `dimos list` and `dimos run ... --help` resolve them.
  The cockpit pins local relay 7781; the run uses MCP 9991, budget proxy
  18080, Zenoh domain `m3-04e2-live02`, and 8 workers.

## 5. Live setup and isolation

- task30 step500 BF16 vLLM: `127.0.0.1:8004`, served model `task30_step500`;
  model SHA-256 `cf169fc0…` matches the manifest.
- Isaac reference service: `/tmp/m3_04e2_live02_reference.sock`, GPU0,
  256×256, HFOV 90°, camera height 1.25 m, focal 18, aperture 36.
- New collision map: SHA-256 `13ec92d6…`, meta hash `43509710…`, exactly the
  historical map identity; scene USD hash `02cb2c4c…` matches the episode.
- New cockpit: `http://127.0.0.1:7781/`; MCP `http://127.0.0.1:9991/mcp`;
  Agent LLM proxy `http://127.0.0.1:18080/v1`.
- Existing 8003 (PID 2474857), 7780 relay (PID 292374) and existing Isaac
  server (PID 3360794) were preserved. Only this run's 8004, Isaac reference,
  cockpit and relay processes were stopped. GPU0 returned to 6234 MiB used;
  GPU1 was not used by this task.

Launch command is in `tools/launch_cockpit_live02.sh`. Agent input can be sent
with `tools/agent_send.py "<instruction>"` or the cockpit Chat box.

Cockpit screenshot: `live_run/cockpit_781_connected.png` (connected, before
the first capture). The cockpit Chat panel does not replay history to a late
viewer, so the complete Agent/tool transcript is preserved in
`live_run/logs/dimos_cockpit.log` and the cockpit screenshot after termination
is intentionally not presented as a chat-history substitute.

## 6. Evidence

- `live_run/run_record.json` — status, budgets, poses, flags.
- `live_run/navigation_events.json` — per-turn decisions/execution/block.
- `live_run/vln_trace/*_requests.jsonl` — full ActiveVLN request bodies and
  responses (5 requests), raw and adapted history.
- `live_run/agent_llm_trace/` — 15 real Agent request/response pairs.
- `live_run/agent_tool_calls.json` — MCP tool calls and arguments.
- `live_run/agent_llm_budget.json` — persisted 15/24 ledger.
- `live_run/final_supervisor_status.json` — FAILED/BLOCKED_BUDGET snapshot.
- `live_run/logs/` — DimOS cockpit, task30 vLLM, Isaac service logs.
- `isaac_service/` — new map, captures, ready identity.
- `preflight/preflight.json` — model/scene/map/camera/service checks.
- `tests/new_live02.log` — **49 passed**.
- `tests/activevln_isaac_regression.log` — **472 passed**.
- `tests/production_smoke.log` — full production blueprint with MockModel:
  real MCP tool discovery, all high-level tools, blocked→recovery→verify→stop
  path; stopped by the harness after success.

## 7. Limits / declarations

- No real robot connection or motion; no Native physics; no training; no PPO
  change; no RLinf; no V2; no PR merge.
- The live failure is a real policy/action-selection failure at a map
  precheck, not a fabricated success and not a physical collision claim.
- No full-navigation rerun was performed. A future attempt needs a new
  authorized episode and budget.
- The Agent's final narrative is preserved verbatim in
  `live_run/agent_final_report.md`; this report supersedes its incorrect
  reverse-heading diagnosis.
