## Final Report — Reference-Domain VLN Run

**Task ID:** `m3-04e2-live02-f2d3f61dc9` · **Run:** `m3-04e2-live03` · **Mode:** FLASH_REFERENCE · **Terminal state:** SUCCEEDED (`GOAL_VERIFIED`)

### Outcome fields (kept strictly distinct)

| Field | Value | Meaning |
|---|---|---|
| **agent_task_success** | **true** | Supervisor success report issued after independent verification |
| **vln_navigation_success** | **true** | Reference-domain navigation task completed |
| **reference_goal_reached** | **true** | Verifier `reference_goal_geometry_v1`, NE = 1.790 m ≤ 3.0 m radius |
| **model_stop_emitted** | **true** | The ActiveVLN policy itself emitted `stop` (turn 11 / chunk-9) |
| **reference_execution_success** | **true** | 7 of 9 ActiveVLN chunks executed to COMPLETED; 2 AGENT_LOCAL_RECOVERY options executed COMPLETED |
| **physical_motion_success** | **false** | Always false — reference domain, not a physical robot |
| **collision_free** | **false** | See below — this reflects *2 blocked-collision prechecks*, **not** a physical collision |
| **recovery_success** | **true** | Both authorized local recoveries (LR-05, LR-02) completed and restored progress |
| **physical_collision** | **NOT_OBSERVED** | No physical collision at any point |
| **measured_rest** | **NOT_APPLICABLE** | Reference measured rest is not defined |

### Trajectory (measured poses)
`(2.904, 2.077)` → `(0.426, 2.015)` → `(−0.066, 1.924)` → `(−0.564, 1.963)` → `(−0.810, 1.918)` → `(−1.203, 1.005)` → `(−1.346, 0.022)` → `(−1.449, −0.463)`, final yaw −109.5°. Path length 5.22 m.

### How it went
- Started exactly one episode with your instruction (no restarts, no budget reset).
- Chunks 1–2: clean forward progress through the doorway (2.90 → 0.43 m in x), passing the bathroom/dining-table zone on the right.
- **Chunk 3 BLOCKED** — `occupied_footprint` on a 75 cm forward at a **map pinch** (clearance ≈0.6 m vs. a 0.70 m half-diagonal footprint); zero motion occurred. Recovered via **LR-05** (50 cm forward, inside verified clearance).
- **Chunk 4 BLOCKED** — forward clearance had narrowed to 0.10 m. Recovered via **LR-02** (15° right + 50 cm forward). Both recoveries used; end poses matched the map-predicted poses exactly.
- Chunks 5–8: clean — the policy executed the *"turn slightly left into the living room"* phase (yaw −124.5° → −94.5° → −109.5°), ending deep in the living room.
- Turn 9: policy emitted **STOP**; I did **not** treat that as success — the independent geometric verifier returned **verified = true**, and the episode was closed through `stop_reference_navigation`.

### Budgets
- Agent LLM requests: well within 24 · ActiveVLN: **9 / 12** · Primitives: **22 / 45** · Recoveries: **2 / 2** · Wall clock ≈ 21 s of 900 s.

### Honest caveats
- `collision_free = false` because two **precheck** blocks were recorded against the static reference collision map. These were geometric footprint checks that **prevented** any motion — no physical contact was detected or implied.
- The recovery sector clearance data I used was **REFERENCE_MAP_ASSISTED** (static map, robot body frame) — explicitly *not* live perception.
- The `NE = 1.79 m` figure comes from the internal evaluator/verifier and is **not** something the ActiveVLN model was given; the policy saw only the instruction and RGB history.

**Bottom line:** the reference navigation episode reached the verified goal region in front of the L-shaped couch/TV wall, in the reference simulation domain only. No physical robot moved, and no physical success is claimed.
11:49:34.760 [inf][dimos/agents/utils.py         ] Agent message content=## Final Report — Reference-Domain VLN Run

**Task ID:** `m3-04e2-live02-f2d3f61dc9` · **Run:** `m3-04e2-live03` · **Mode:** FLASH_REFERENCE · **Terminal state:** SUCCEEDED (`GOAL_VERIFIED`)

### Outcome fields (kept strictly distinct)

| Field | Value | Meaning |
|---|---|---|
| **agent_task_success** | **true** | Supervisor success report issued after independent verification |
| **vln_navigation_success** | **true** | Reference-domain navigation task completed |
| **reference_goal_reached** | msg_type=ai
11:50:00.990 [inf][dimos/agents/mcp/mcp_server.py] MCP tool call args={} progress_token=None tool=get_reference_navigation_status
11:50:00.997 [inf][dimos/agents/annotation.py    ] SKILL get_reference_navigation_status duration_ms=4.7
11:50:00.999 [inf][dimos/agents/mcp/mcp_server.py] MCP tool done duration=0.009s response={"collision_precheck_blocked": true, "collision_precheck_blocks": 2, "collision_prechecks": [{"action_chunk_id": "m3-04e2-live02-f2d3f61dc9-chunk-3", "blocked_action": {"action": {"action_id": 1, "act tool=get_reference_navigation_status
