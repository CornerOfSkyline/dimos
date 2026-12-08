# M3-04E2-LIVE-03 — Agent Multi-Skill Local Recovery + ActiveVLN Resume

- Task: `M3-04E2-LIVE-03-LOCAL-RECOVERY`
- Branch: `task/m3-04e2-live-agent-vln`
- Base: `ca208c4a37f2f28490cf49c2d2d13303b38f04c3`
- Live-run code SHA: **`10673a0164fb6579492bd2d251d735ac0a7e716d`**
- Result: **SUCCEEDED** — one real episode, local recovery executed, ActiveVLN
  resumed, policy STOP emitted, independent goal verifier passed.
- Merge: **NOT_AUTHORIZED**

## 1. Result matrix

| Item | Result |
|---|---|
| Agent Skill Selection | **PASS** — Agent selected `LR-05` then `LR-02` |
| Local Recovery Execution | **PASS** — 1 action + 2 actions, both `AGENT_LOCAL_RECOVERY` |
| VLN Resumed After Recovery | **PASS** — chunks 5–8 after both recoveries |
| Goal Region Reached | **PASS** — final NE 1.7905 m < 3.0 m |
| Model STOP | **PASS** — turn 9 emitted STOP |
| Agent STOP | **PASS** — `stop_reference_navigation` after verification |
| Reference Navigation Success | **PASS** — independent geometric verifier true |
| Physical Motion Success | **false** — reference domain only |
| Image Tool Delivery | **PASS** — native first-person image reached the Agent context |

## 2. Offline feasibility at the LIVE-02 block pose

Using the real LIVE-02/LIVE-03 collision map and the final blocked pose
`(x=0.425676, y=2.014565, yaw=-169.5403°)`, all nine motion actions and the
bounded turn+forward combinations were checked with the same footprint,
margin and swept-footprint collision test:

| Result | Actions |
|---|---|
| Safe single actions | forward 25 cm, forward 50 cm, left 15°, right 15° |
| Blocked single actions | forward 75 cm, left 30°/45°, right 30°/45° |
| Safe turn+forward | right 15° + forward 25/50/75 cm |
| Blocked turn+forward | all left-turn combos tested |

`local_feasibility.json` and `local_feasibility_overlay.png` contain the full
table and map overlay. Safe local recovery **did exist**, so the full live
episode was justified.

## 3. New local recovery Skill

Added `ReferenceLocalRecoverySkill` with exactly:

- `get_local_recovery_options`
- `execute_local_recovery_option`

The deterministic planner reads only the reference collision map and current
body pose. It does **not** receive the goal, expert path or stored actions. It
returns option IDs, at most two complete actions per option, predicted end
poses, and `REFERENCE_MAP_ASSISTED` body-frame clearance sectors.

Execution path:

```
Agent selects option_id
  -> Supervisor.authorize_local_recovery
       (state, current observation/map, option revalidation, one-use auth,
        ≤2 actions, local recovery budget)
  -> ReferenceActiveVlnSkill.execute_local_recovery
       (PrefixSafeReferenceExecutor, execution_kind=AGENT_LOCAL_RECOVERY)
  -> real new capture + new observation
  -> Supervisor.report_local_recovery_feedback
  -> Agent calls advance_reference_navigation
  -> ActiveVLN regains control
```

The Agent cannot submit coordinates, speeds, headings or arbitrary action
lists. The low-level primitive remains an RPC, not a public Agent tool.

## 4. Real live episode

Episode `fine__kujiale_0047_6_1`, kujiale_0047, task30 step500 BF16,
FLASH_REFERENCE, original three-action block protocol.

| Turn | Source | Raw action(s) | Execution | Result |
|---|---|---|---|---|
| 1 | ActiveVLN | fwd25, right15, fwd75 | COMPLETED, 3 | x 2.904→1.911 |
| 2 | ActiveVLN | fwd75, left15, fwd75 | COMPLETED, 3 | x→0.426, y 2.015 |
| 3 | ActiveVLN | fwd75, fwd25, right15 | **BLOCKED, 0** | `occupied_footprint` at the known pinch |
| R1 | **Agent local recovery** | `LR-05`: forward 50cm | COMPLETED, 1 | x→−0.066, y 1.924 |
| 4 | ActiveVLN | fwd25, left15, fwd25 | **BLOCKED, 0** | forward clearance 0.10 m |
| R2 | **Agent local recovery** | `LR-02`: right15 + forward50 | COMPLETED, 2 | x→−0.564, y 1.963, yaw 175.46° |
| 5 | ActiveVLN | left15, fwd25, left45 | COMPLETED, 3 | living-room approach |
| 6 | ActiveVLN | fwd25, left15, fwd75 | COMPLETED, 3 | y→1.005 |
| 7 | ActiveVLN | fwd25, left15, fwd75 | COMPLETED, 3 | y→0.022 |
| 8 | ActiveVLN | fwd25, right15, fwd25 | COMPLETED, 3 | x→−1.449, y→−0.463 |
| 9 | ActiveVLN | **STOP** | STOPPED, 1 | model STOP |

Both local recovery end poses matched the planner-predicted poses. After each
recovery, the Agent explicitly returned control to ActiveVLN; chunks 5–8 and
the final STOP are real ActiveVLN decisions.

## 5. Final navigation evaluation

| Metric | Value |
|---|---|
| Final pose | `(-1.449284, -0.462816, yaw -109.5403°)` |
| NE | **1.790499 m** |
| Success radius | 3.0 m |
| Goal region reached | **true** |
| Online goal verifier ran | **true** |
| Independent verifier verified | **true** |
| Model STOP emitted | **true** |
| Agent STOP emitted | **true** |
| Reference navigation success | **true** |
| Physical motion success | **false** |
| Trajectory length | 5.22007 m |
| Collision precheck blocks | 2 (both prevented motion) |
| Physical collision | **NOT_OBSERVED** |

The evaluator keeps the goal truth internal; the ActiveVLN model received only
the instruction and RGB history. The Agent received only the verifier
conclusion/evidence ID, not goal coordinates.

LIVE-02 post-hoc evaluation is preserved separately:
`analysis/live02_posthoc_evaluation.json` — NE `2.2588855 m`, goal region
reached `true`, online verifier `false`, model STOP `false`, full navigation
success `false`. Original LIVE-02 records were not modified.

## 6. Agent environment understanding / first-person image

The gateway was probed before the run with a real image request. The model
returned a correct image-based description ("solid, bright red square"), so
vision support is **true**. `observe_reference_navigation` now returns the real
reference RGB as a native tool image (JPEG `image_url` content) plus structured
metadata, using the existing DimOS Agent/MCP image-artifact mechanism.

The navigation episode itself chose not to call `observe`; after the terminal
state, a controlled read-only observation check was performed in the same run
(no motion, no new episode). The Agent received `cap_0025.png` and described
the living room from the actual pixels: wall-mounted TV, media console,
recessed ceiling/chandelier, window/curtains, and the L-shaped couch. This is
preserved in `live_run/agent_image_observation.md`; the request trace contains
the `image_url` content.

## 7. Budgets

| Item | Used | Limit |
|---|---:|---:|
| Episodes | 1 | 1 |
| Agent LLM requests | 20 (17 navigation + 3 controlled image check) | 24 |
| Direct gateway vision probes (pre-run) | 2 | recorded separately |
| ActiveVLN requests | 9 | 12 |
| Executed primitives | 22 (32 base-action equivalents) | 45 |
| Local recoveries | 2 (1 + 2 actions) | 2 |
| Semantic recoveries | 0 | 2 |
| Episode wall-clock | 63 s | 900 s |
| Full navigation reruns | 0 | 0 |

## 8. Evidence

- `live_run/run_record.json` — status, metrics, flags, budgets.
- `live_run/navigation_events.json` — all VLN and local-recovery events.
- `live_run/vln_trace/*_requests.jsonl` — 9 real ActiveVLN requests/responses.
- `live_run/agent_llm_trace/` — 20 real Agent request/response pairs, including
  the image-bearing request.
- `live_run/agent_tool_calls.json` — all MCP tool calls.
- `live_run/final_supervisor_status.json` — SUCCEEDED / GOAL_VERIFIED.
- `live_run/agent_final_report.md` — Agent's final report.
- `live_run/agent_image_observation.md` — actual image description.
- `live_run/first_person_sequence.png` — initial, post-chunk, blocked,
  recovery and final first-person captures.
- `live_run/first_person_final.png` — final living-room view.
- `live_run/cockpit_live03_final.png` — cockpit at 7781 (late viewer; the Chat
  panel does not replay history, so transcripts are in the log).
- `preflight/preflight.json`, `preflight/agent_vision_probe*.json`.
- `analysis/local_feasibility.json`, `local_feasibility_overlay.png`,
  `live02_posthoc_evaluation.json`.
- `tests/new_live03.log` — **55 passed**.
- `tests/activevln_isaac_regression.log` — **477 passed**.
- `tests/blueprint_registry.log` — **5 passed**.
- `tests/production_smoke.log` — production blueprint smoke with the new
  local-recovery tools registered.

Launch command: `tools/launch_cockpit_live03.sh`.
Agent input: `tools/agent_send.py "<instruction>"`, or the cockpit Chat at
`http://127.0.0.1:7781/` while the run is active.

## 9. Declarations

- No real robot connection or motion; no Native physics; no training; no PPO
  change; no RLinf; no V2; no PR merge.
- Two local recoveries were `AGENT_LOCAL_RECOVERY`; their execution success is
  not equated with full navigation success. Full success additionally required
  the resumed ActiveVLN path, model STOP, independent verifier, and Agent STOP.
- Existing 8003, 7780 cockpit and existing Isaac server were preserved.
- Only this run's 8004, Isaac reference, 7781 cockpit/relay were stopped.
  GPU0 returned to 6234 MiB used; GPU1 was not used by this task.