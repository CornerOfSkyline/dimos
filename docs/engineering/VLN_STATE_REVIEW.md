# VLN_STATE_REVIEW — M0–M2 engineering baseline and capability inventory

- **Task**: Issue #4 (VLN-STATE-REVIEW) · **Baseline**: `main @ f662ece6c344fc91a9ca0ae1d65947180af07d15` (collaboration V1.0 freeze merge)
- **Nature**: read-only investigation; documentation-only change. No runtime, simulator, robot or history edits.
- **Evidence logs**: `artifacts/research/vln-state-review/` (`git_inventory*.log`, `runtime_symbols.log`, `wiring.log`, `m1_02a_compat.log`, `vln_unit_tests.log`, `offline_tests.log`, `env_tests_meta.log`).

Classification vocabulary used below: **VERIFIED_MERGED** (code in main, object-verified), **IMPLEMENTED_NOT_WIRED** (code exists but not on a live runtime path), **DESIGN_ONLY**, **VERIFIED_UNMERGED**, **UNVERIFIED** (claim lacks execution evidence), **NOT_RUN** (not executed in this review).

## 1. Baseline and branch inventory

- Remote `main` = local `main` = `f662ece6c344fc91a9ca0ae1d65947180af07d15` (byte-exact; `git ls-remote` + API readback).
- GitHub Issues: **enabled**; CI (`agent-check`) active and green on merged heads (V1.0).
- All **18 task branches** exist on the remote with full SHAs (`git_inventory.log`). Every VLN milestone branch is **0 commits ahead of main** (all merged); the only exception is M1-02A (below).

| Group | Branches (remote) | Head SHA | Ahead/behind vs main | Status |
|---|---|---|---|---|
| Milestone work | `task/vln-m0-closed-loop-validation` | `0244d73` | 0 / 72 | VERIFIED_MERGED |
| | `task/vln-m1-01-task-lifecycle` | `bb28ee0` | 0 / 69 | VERIFIED_MERGED |
| | `task/vln-m1-01b-*` (7 branches: auth-gate/auth-closure/observe-result-fix/agent-message-lifecycle/stop-race/final-gate/final-rc) | `0637305`/`c1d5aa9`/`fbcf650`/`91b5e30`/`f8bc1df`/`ee18731`/`960418e` | all 0 ahead | VERIFIED_MERGED |
| | `task/vln-m2-01-brain-cerebellum-adapter` | `561e6d2` | 0 / 45 | VERIFIED_MERGED (via `f704351`) |
| | `task/vln-m2-02-feedback-recovery` / `-final-gate` | `a12b992`/`6781c8d` | 0 ahead | VERIFIED_MERGED |
| | `task/vln-m2-03-mission-planning` / `-gate-rc` / `-final-gate` | `a7662fc`/`86603b1`/`cdf92fa` | 0 ahead | VERIFIED_MERGED (via `c0a556a`) |
| Collaboration | `task/vln-collab-00-bootstrap` | `a9a8e51` | 0 / 8 | VERIFIED_MERGED (via `4f2a18a`, PR #1) |
| | `task/vln-collab-smoke-01` | `faf19cc` | 0 / 1 | VERIFIED_MERGED (via `f662ece`, PR #3) |
| **Unmerged** | `task/vln-m1-02a-episode-recording` | `52ff853b51a7842827be4a54684e9286d9f36cf5` | **1 ahead / 47 behind**, merge-base `6748b3113180c25a4f963e5a929f5a1bee0b9bc5` | **VERIFIED_UNMERGED** |

- **Local-only artifact**: a local ref `remote-main` (old remote/main pointer, 82 commits behind main) exists only in this workspace — it is **not** a repository branch and must not be used as a baseline.

## 2. Runtime architecture — what is wired vs what is a library

```mermaid
flowchart LR
  U[User / cockpit message] --> A[Agent\nagents/agent.py\n_mcp_tool_call + _turn_origin]
  A -->|CAP_MOVEMENT gate\nagents/capabilities.py| M[MCP server\nagents/mcp/mcp_server.py\ntool streams]
  M --> S1[stream_vln skill\nstream_vln/skill.py\nStreamVlnSkill]
  M --> S2[active_vln skill\nactive_vln/skill.py\nActiveVlnSkill]
  S1 --> T[VlnTaskRuntime\nvln_task.py\nrun handle / states / cancel]
  S2 --> T
  S1 --> R[RecoverySupervisor\nvln_execution_adapter.py\nExecutionStatus / SafetyStatus]
  R --> V[tele_cmd_vel → PD drive → MuJoCo]
  S2 --> V
  P[MissionPlanner / SkillSelector\nmission_planner.py] -.->|DEMO ONLY\ndemo_m2_03_mission.py| M
```

Concrete symbols (file:line, current baseline):

| Layer | Symbol | Path | Wired? |
|---|---|---|---|
| Agent authorization | `_mcp_tool_call`, `_turn_origin` | `dimos/dimos/agents/agent.py:378`, `:238` | wired (product-turn motion guard, arming ledger) |
| Capability gate | `CAP_MOVEMENT` | `dimos/dimos/agents/capabilities.py:37` | wired (exclusive arbitration) |
| MCP server | `McpServer`, tool streams | `dimos/dimos/agents/mcp/mcp_server.py` | wired |
| Task lifecycle | `VlnTaskRuntime`, `VlnRunHandle`, `TaskSnapshot` | `navigation/experimental/vln_task.py:174/:143/:93` | wired by both VLN skills |
| StreamVLN skill | `StreamVlnSkill` | `navigation/experimental/stream_vln/skill.py:179` | wired (default opt-in tool) |
| ActiveVLN skill | `ActiveVlnSkill` | `navigation/experimental/active_vln/skill.py:331` | wired (default opt-in tool) |
| Execution adapter | `ExecutionStatus`, `SafetyStatus`, `RecoverySupervisor` | `navigation/experimental/vln_execution_adapter.py:57/:69/:491` | RecoverySupervisor wired inside stream_vln's action loop (`skill.py:119`) |
| Mission planning | `MissionPlanner`, `SkillSelector`, `SkillCapabilityTable`, `Subtask`, `MissionPlan` | `navigation/experimental/mission_planner.py:596/:788/:232/:316/:460` | **IMPLEMENTED_NOT_WIRED** — instantiated only by `demo_m2_03_mission.py:172-174` |
| Blueprints | `unitree_go2_agentic_activevln{,_cockpit}.py` | `dimos/dimos/robot/unitree/go2/blueprints/agentic/` | wiring configs (sim) |

End-to-end flow (traced in code): user message → `Agent._mcp_tool_call` (exclusivity + product-turn motion guard via `_turn_origin`; refused arming can never mint motion) → MCP tool (`stream_vln`/`active_vln`) → `VlnTaskRuntime.begin()` mints a `VlnRunHandle` → per-action `RecoverySupervisor` classification → `tele_cmd_vel` → PD drive → MuJoCo. `observe`/`status`/`stop`/`cancel` paths flow through tool streams and the runtime's `request_cancel`/`snapshot`. **MissionPlanner/SkillSelector are not on this live path** — they exist as a pure library with demo-only integration.

## 3. Capability / evidence matrix by milestone

| Milestone | Capability | Code (current baseline) | Tests at baseline | Evidence | Classification | Default vs opt-in |
|---|---|---|---|---|---|---|
| M0 | Closed-loop VLN in MuJoCo (PD damping, BGR order, drive_hz=50, MCP RPC timeout) | VLN skills + drive | historical | `artifacts/vln_m0/{report.md,call_chain.md,activevln_runs,streamvln_runs}` | VERIFIED_MERGED + historical LIVE_SIM evidence; **re-run NOT_RUN** | tools available; motion requires explicit tool call |
| M1-01 | Run lifecycle (states/reasons, cancel, snapshot) | `vln_task.py` | `test_vln_task.py` **PASS** | `artifacts/vln_m1/m1_01/`, `m1_merge_report.md` | VERIFIED_MERGED | automatic on each run mint |
| M1-01B | Message kinds, stale gating, product-turn guard, arming ledger, stop-race epoch | `agents/agent.py` | `test_agent_message_lifecycle.py` etc. **in tree, NOT_RUN this round** | `artifacts/vln_m1/m1_01b*/` | VERIFIED_MERGED (historical tests); this-round execution NOT_RUN for the agent set | guard always-on; cross-turn autonomous motion remains disabled |
| M2-01 | Supervised execution adapter | `vln_execution_adapter.py` | `test_execution_adapter.py` **PASS** | `artifacts/vln_m2/m2_01/`, `m2_merge_report.md` | VERIFIED_MERGED; adapter default is legacy/opt-in per merge report | opt-in |
| M2-02 | Feedback bridge, `RecoverySupervisor` R1–R6 with anchor+ratchet | `vln_execution_adapter.py:491` | `test_recovery_supervisor.py`, `test_gate_*` **PASS** (subset run) | `artifacts/vln_m2/{m2_02,m2_02_final_gate}/` | VERIFIED_MERGED, wired in stream_vln action loop | R-classification active for stream_vln; ActiveVLN path uses its own loop |
| M2-03 | MissionPlanner / SkillSelector (adjudication, validation, terminal states) | `mission_planner.py` | `test_mission_planner.py`, `test_merge_audits.py`, `test_gate_rc.py` **PASS** | `artifacts/vln_m2/{m2_03*,m2_03_merge_audit}/`, `m2_03_merge_report.md` | **IMPLEMENTED_NOT_WIRED** (pure library; demo-only wiring) | not reachable from the live agent path |
| M1-02A | Episode recording (schema v0.1, recorder, hooks) | absent from main | recorder tests absent from main | `artifacts/vln_m1/m1_02a/` (on its branch) | **VERIFIED_UNMERGED** | n/a |
| — | Real `move_to` positive arrival | navigation stack | n/a | `m2_03_merge_report.md`, `m2_03_gate_rc/l1_displacement_reverification.md`, `m2_03_final_gate/real_move_to/mcp_move_to_calls.json` (six calls, zero "Accepting as arrived") | **UNVERIFIED** | — |
| — | Semantic goal confirmation (VQA-level) | n/a | n/a | served policy is not a VQA model | **DESIGN_ONLY / UNVERIFIED** | — |
| — | Task-level authorization across turns | design notes only | n/a | M1-01B reports | **DESIGN_ONLY** | disabled by product-turn guard |

## 4. Known-issue verification (vs PROJECT_STATE claims)

1. `move_to` arrival: **UNVERIFIED** — the M2-03 merge report and real_move_to call log show six real MCP calls and zero arrivals; the GATE-RC displacement check was corrected to 23.60 m (server-reported end pose). Treated as open, not fixed.
2. Semantic goal confirmation: **UNVERIFIED** — the served policy is a navigation policy, not a VQA model; no code path validates instruction semantics.
3. Task-level authorization: **DESIGN_ONLY** — no cross-turn autonomous motion is enabled; the product-turn guard refuses product-turn motion.
4. LCM environmental failures (`dimos/core/`): **NOT_RUN here** — sandbox lacks UDP multicast; unchanged, environmental.
5. office_555 dead corner ~(−10.6, −15.4): environmental for the A* local planner; documented in M2-03 evidence; unchanged.

## 5. M1-02A inventory (no changes made)

- Branch head `52ff853b51a7842827be4a54684e9286d9f36cf5`; **1 unique commit** (`feat(vln): M1-02A — unified episode recording for active_vln/stream_vln`); merge-base `6748b31…`; 47 commits behind main.
- 16 changed paths: `dimos/navigation/experimental/episode_recorder.py` (new), `test_episode_recorder.py` (new), modifications to `active_vln/skill.py` and `stream_vln/skill.py`, plus 11 artifact paths under `artifacts/vln_m1/m1_02a/` (schema v0.1, samples, design/report).
- **Compatibility risk: HIGH.** Since the merge-base, `active_vln/skill.py` grew +297 lines and `stream_vln/skill.py` +142 lines on main (M1-01B lifecycle + M2 adapter/recovery integration). The recorder hooks were written against the older skill loops; a rebase will conflict in the action-loop regions, and the episode schema must be reconciled with the M2 `VlnTaskRuntime`/`RecoverySupervisor` contracts (run ids, feedback dicts, recovery events). `episode_recorder.py` does not exist on main (`git ls-tree` count 0).
- Recommendation: a **separate M1-02A review task** (schema ↔ current contracts, conflict map, backward-compatible recorder). Do not merge/cherry-pick inside this task.

## 6. Gap / risk register (prioritized)

| # | Gap | Evidence | Impact | Suggested next task |
|---|---|---|---|---|
| 1 | Real arrival success unverified | six calls / zero arrivals; 23.60 m displacement retraction | success claims cannot be made from tool calls alone | task: real-arrival validation harness (arrival predicate + live check) |
| 2 | MissionPlanner not wired | demo-only instantiation | brain-side planning has no live path | task: wire planner→selector into the agent tool path with authorization compatibility |
| 3 | M1-02A unmerged, conflicting hooks | +297/+142 line drift on skill loops | episode data unavailable for eval/training | separate M1-02A review + rebase plan |
| 4 | Semantic goal confirmation missing | policy is not VQA | mis-grounding risk | research task: grounding validation |
| 5 | Task-level authorization design-only | product-turn guard refuses motion | no autonomous multi-turn missions | design + implementation task (authorized scope) |
| 6 | LCM suite environment | no UDP multicast in sandbox | core tests not runnable here | environment task or CI runner with multicast |
| 7 | Dead-corner planner failure | M2-03 evidence | local planner stuck near (−10.6,−15.4) | navigation robustness task |
| 8 | Collaboration V1.0 manual gate | Scheme A; automated identity gate BLOCKED | human-mediated review cadence | keep frozen; revisit only on demonstrated blocker |

## 7. Environment, tests, limits

- Python 3.12.10 (`dimos/.venv`), git 2.34.1, gh 2.4.0.
- **Focused VLN unit tests at f662ece**: `test_vln_task`, `test_mission_planner`, `test_execution_adapter`, `test_recovery_supervisor`, `test_merge_audits`, `test_gate_rc` → **109 passed** (`vln_unit_tests.log`).
- **Collaboration suite**: **126 passed** (`offline_tests.log`).
- The agent-message/auth-gate test files are in tree but were **NOT_RUN this round** (read-only review; no requirement to execute them here).
- **NOT_RUN**: live simulation, robot motion, simulator restart, LCM suite, Windows; no model endpoints touched; no upstream sync (upstream remote is intentionally absent — reference: https://github.com/dimensionalOS/dimos, fork relationship only).

## 8. Contradictions / stale reports found

- `PROJECT_STATE.md` (before this task) still said Issues DISABLED, zero workflows, baseline `4f14879` — corrected in this task's accompanying update.
- The M2-03 report's early 5.7 m displacement figure was retracted to 23.60 m in GATE-RC; treat the retraction as authoritative.
- Historical test counts (15/38/71/72/101/112/120/121/126) belong to their own rounds; only `vln_unit_tests.log` (109) and `offline_tests.log` (126) describe the CURRENT baseline.

## 9. Advisory next steps (not decisions)

1. Real-arrival validation task (gap 1) — highest impact on any success claim.
2. Planner wiring task (gap 2) — unlocks M2-03 value on the live path.
3. Separate M1-02A review + rebase plan (gap 3) — required before any merge decision.
4. Keep collaboration V1.0 frozen under the manual gate (gap 8).
