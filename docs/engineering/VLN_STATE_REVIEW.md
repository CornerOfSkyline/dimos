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

## 2. Runtime architecture — wired vs library, shared adapter, V0/V1/V2

**One policy per stack.** The blueprint selects a SINGLE VLN policy:
`unitree_go2_agentic_activevln.py:46` — `_vln_skill = stream_vln_skill if
global_config.vln_policy == "streamvln" else active_vln_skill` (default
**ActiveVLN**; StreamVLN is an opt-in blueprint/config choice; both are not
instantiated in one stack by this blueprint).

**Shared adapter and recovery IMPLEMENTATIONS (per-skill cached state).** Both
policy skills use the SAME implementations: `stream_vln/skill.py:494-500` binds
`_execute_via_adapter`, `_adapter_costmap`, `_recovery_supervisor` to
`ActiveVlnSkill`'s methods ("one adapter, both policies" — the double policy
consistency invariant). This is shared *code*, not one process-wide instance:
each skill keeps its own lazily-built **per-skill-instance cached objects**
(`self._vln_adapter`, `self._recovery_sup`, `active_vln/skill.py:677-699,777-782`)
with **per-run state reset** — a new run id resets the adapter's blocked streak
and `RecoverySupervisor.begin_run()` (`vln_execution_adapter.py:527-531`) resets
the run-scoped supervisor counters. New adapter/supervisor *instances* are not
created per run.

**Execution modes** (configuration options of `ActiveVlnConfig` / `StreamVlnConfig`;
defaults are the reviewed code's defaults — this is NOT a claim about any running
process configuration, which remains UNVERIFIED):

| Mode | Config | Default | Behavior |
|---|---|---|---|
| **V0 legacy** | `execution_mode="legacy"` (`active_vln/skill.py:115`, `stream_vln/skill.py:97`) | **DEFAULT (both)** | direct `_pd_drive` PD homing, byte-identical to M1 |
| **V1 supervised** | `execution_mode="supervised"` (opt-in) | off | each action through `VlnExecutionAdapter`: costmap feasibility pre-check (honest data age), structured per-action result |
| **V2 supervised + recovery** | `recovery_enabled=True` (`active_vln/skill.py:136`, `stream_vln/skill.py:118`) | **False (both)** | V1 + `RecoverySupervisor` classification/halt (single BLOCKED re-observes; consecutive blocks / safety rejections / no-progress / time budget halt with explicit reason; advice-only) |

The runtime/cockpit **feedback bridge is V2-ONLY**:
`_publish_execution_feedback` (`active_vln/skill.py:702`) and
`_publish_execution_feedback_stream` (`stream_vln/skill.py:501`) project the
last action into `VlnTaskRuntime.set_feedback(...)` → `TaskSnapshot.last_feedback`,
but both call sites are gated on `self._recovery_supervisor() is not None`
(`active_vln/skill.py:632`, `stream_vln/skill.py:413`) — i.e. `recovery_enabled=True`
(meaningful use also needs `execution_mode="supervised"`). **V1 alone produces an
internal structured adapter result and does NOT publish it through this bridge.**

```mermaid
flowchart LR
  B[Blueprint
unitree_go2_agentic_activevln.py:46
global_config.vln_policy] -->|"activevln (default)"| S2[ActiveVlnSkill
active_vln/skill.py:331]
  B -->|"streamvln (opt-in)"| S1[StreamVlnSkill
stream_vln/skill.py:179]
  S1 -.->|"shared implementations
skill.py:494-500"| S2
  S2 -->|"V0 legacy"| PD0[_pd_drive → tele_cmd_vel]
  S2 -->|"V1 supervised"| AD[VlnExecutionAdapter.execute
safety pre-check, then calls
_pd_drive internally :244-330]
  AD -->|"invokes _pd_drive"| PD[_pd_drive → tele_cmd_vel]
  AD -->|"constructs/returns"| RES[VlnActionResult]
  RES -->|"V2 + recovery_enabled"| OBS[RecoverySupervisor.observe
post-action advice ONLY
:757-805]
  OBS -->|"disposition → next-loop decision
(halt/re-observe/continue)"| S2
  PD0 --> RUNTIME[VlnTaskRuntime
snapshot]
  RES -->|"V2 feedback bridge only"| RUNTIME
```

### Layer interfaces (concrete)

| Layer | Symbol / path | Input | Output |
|---|---|---|---|
| Blueprint | `_vln_skill` — `robot/unitree/go2/blueprints/agentic/unitree_go2_agentic_activevln.py:46` | `global_config.vln_policy` ("activevln" default / "streamvln") | one VLN skill module |
| ActiveVLN skill | `ActiveVlnSkill` — `navigation/experimental/active_vln/skill.py:331` | `color_image: In[Image]` (:345), `odom: In[PoseStamped]` (:346), `global_costmap: In[OccupancyGrid]` (:351); instruction string | MCP tools: `active_vln(instruction)` (:474), `get_vln_task_status(run_id)` (:426), `stop_active_vln()` (:406) |
| ActiveVLN model call | `ActiveVlnConfig.base_url = "http://localhost:8003/v1"` (:112) | image frames + instruction | **OpenAI-compatible** completion → parsed micro-actions |
| StreamVLN skill | `StreamVlnSkill` — `navigation/experimental/stream_vln/skill.py:179` | same 3 ports (:193-197); instruction | tools: `stream_vln(instruction)` (:287), `get_vln_task_status` (:262), `stop_stream_vln()` (:241) |
| StreamVLN model call | `StreamVlnConfig.server_url = "http://localhost:5801/eval_vln"` (:94) | frames + instruction | StreamVLN server `/eval_vln` JSON actions |
| Task runtime | `VlnTaskRuntime.begin(instruction, max_turns) -> VlnRunHandle \| None` — `vln_task.py:196` | instruction, max_turns | `TaskSnapshot` (:93-111: run_id, policy_name, state, turn/stage, termination_reason, `last_feedback` — populated by the V2 bridge only) |
| Execution request | `VlnActionRequest` — `vln_execution_adapter.py:78` (built by `ActiveVlnSkill._execute_via_adapter`) | action_id, magnitude, turn_id, action_index, cancel | input to `VlnExecutionAdapter.execute` (:244) |
| Execution result | `VlnActionResult` — `vln_execution_adapter.py:90` | produced BY the adapter (`execute` runs `_pd_drive` internally and constructs the result, :244-330) — PD itself does not produce a result object | returned by `execute`; consumed by `RecoverySupervisor.observe(result, end_pose)` after the action |
| Feedback record (V2) | `VlnExecutionFeedback` — `vln_execution_adapter.py:423-440`; per-skill-instance cached objects with per-run state reset | last action result + supervisor state | `run_id`, `execution_status`, `safety_status`, `progress_delta_m`, `position_error_m`, `heading_error_deg`, `blocked_streak`, `recommended_disposition` → `TaskSnapshot.last_feedback` (V2 bridge only) |
| Planner library (NOT live control) | `MissionPlanner.plan(user_task) -> MissionPlan` (:628), `SkillSelector.select(subtask, grounded) -> (skill, reason)` (:797), `adjudicate(...)` (:868) | task text / subtask / observation snapshot | plan / (skill, reason) / adjudication — consumed by demos only |

### Path separation (do not conflate)

1. **VLN micro-action path** (this document's focus): policy skill → PD homing via
   `tele_cmd_vel`; V1/V2 add the shared adapter/recovery.
2. **Conventional navigation path**: `move_to` on the unitree skill container
   (`robot/unitree/unitree_skill_container.py:237`) → A*/local planner — a
   different control path from VLN micro-actions.
3. **MCP service arbitration vs Agent guard**: the MCP server arbitrates
   `CAP_MOVEMENT` exclusivity/arming; the Agent (`agents/agent.py:378`,
   `_turn_origin` guard) refuses product-turn motion. These are separate layers.
   The six historical `move_to` calls were operator CLI / direct MCP calls, NOT
   end-to-end Agent executions — no Agent-level success claim follows from them.

Remaining uncertainty (UNVERIFIED): the exact configuration of any running
process (mode flags, selected policy) is not asserted here.

## 3. Capability / evidence matrix by milestone

| Milestone | Capability | Code (current baseline) | Tests at baseline | Evidence | Classification | Default vs opt-in |
|---|---|---|---|---|---|---|
| M0 | Closed-loop VLN in MuJoCo (PD damping, BGR order, drive_hz=50, MCP RPC timeout) | VLN skills + drive | historical | `artifacts/vln_m0/{report.md,call_chain.md,activevln_runs,streamvln_runs}` | VERIFIED_MERGED + historical LIVE_SIM evidence; **re-run NOT_RUN** | tools available; motion requires explicit tool call |
| M1-01 | Run lifecycle (states/reasons, cancel, snapshot) | `vln_task.py` | `test_vln_task.py` **PASS** | `artifacts/vln_m1/m1_01/`, `m1_merge_report.md` | VERIFIED_MERGED | automatic on each run mint |
| M1-01B | Message kinds, stale gating, product-turn guard, arming ledger, stop-race epoch | `agents/agent.py` | `test_agent_message_lifecycle.py` etc. **in tree, NOT_RUN this round** | `artifacts/vln_m1/m1_01b*/` | VERIFIED_MERGED (historical tests); this-round execution NOT_RUN for the agent set | guard always-on; cross-turn autonomous motion remains disabled |
| M2-01 | Supervised execution adapter (V1) — **shared by ActiveVLN and StreamVLN** | `vln_execution_adapter.py`; bound at `stream_vln/skill.py:494-500` | `test_execution_adapter.py` **PASS** | `artifacts/vln_m2/m2_01/`, `m2_merge_report.md` | VERIFIED_MERGED; **default is V0 legacy** (`execution_mode="legacy"`), V1 is opt-in code | opt-in (default off) |
| M2-02 | Feedback bridge, `RecoverySupervisor` R1–R6 (V2) — **shared by BOTH policies, NOT active by default** | `vln_execution_adapter.py:491`; recovery branch `active_vln/skill.py:677-700,764-805`; stream delegation `:475-497`; bridges `:702` / `stream:501` | `test_recovery_supervisor.py`, `test_gate_*` **PASS** (subset run) | `artifacts/vln_m2/{m2_02,m2_02_final_gate}/` | VERIFIED_MERGED as code; `recovery_enabled=False` **default** in both configs; feedback bridge V2-only | opt-in (V2 requires supervised + recovery_enabled) |
| M2-03 | MissionPlanner / SkillSelector (adjudication, validation, terminal states) | `mission_planner.py` | `test_mission_planner.py`, `test_merge_audits.py`, `test_gate_rc.py` **PASS** | `artifacts/vln_m2/{m2_03*,m2_03_merge_audit}/`, `m2_03_merge_report.md` | **IMPLEMENTED_NOT_WIRED** (pure library; demo-only wiring) | not reachable from the live agent path |
| M1-02A | Episode recording (schema v0.1, recorder, hooks) | absent from main | recorder tests absent from main | `artifacts/vln_m1/m1_02a/` (on its branch); 16 paths = 4 code/test + 12 artifact | **VERIFIED_UNMERGED** | n/a |
| — | Real `move_to` positive arrival | navigation stack | n/a | `m2_03_merge_report.md`, `m2_03_gate_rc/l1_displacement_reverification.md`, `m2_03_final_gate/real_move_to/mcp_move_to_calls.json` (six calls, zero "Accepting as arrived") | **UNVERIFIED** | — |
| — | Semantic goal confirmation (VQA-level) | n/a | n/a | served policy is not a VQA model | **DESIGN_ONLY / UNVERIFIED** | — |
| — | Task-level authorization across turns | design notes only | n/a | M1-01B reports | **DESIGN_ONLY** | disabled by product-turn guard |

## 4. Known-issue verification (vs PROJECT_STATE claims)

1. `move_to` arrival: **UNVERIFIED** — the M2-03 merge report and real_move_to call log show six real MCP calls and zero arrivals; the GATE-RC displacement check was corrected to 23.60 m (server-reported end pose). Treated as open, not fixed.
2. Semantic goal confirmation: **UNVERIFIED** — the served policy is a navigation policy, not a VQA model; no code path validates instruction semantics.
3. Task-level authorization: **DESIGN_ONLY** — no cross-turn autonomous motion is enabled; the product-turn guard refuses product-turn motion.
4. LCM environmental failures (`dimos/core/`): **NOT_RUN here** — sandbox lacks UDP multicast; unchanged, environmental.
5. office_555 dead corner ~(−10.6, −15.4): environmental for the A* local planner; documented in M2-03 evidence; unchanged.
6. **M2-02 integration gap (verified in code, NOT fixed here):** `RecoverySupervisor.observe()` can return `HALT_AND_REPORT` on a **COMPLETED** action when the no-progress or time budget is exceeded (`vln_execution_adapter.py:560-640`), because `observe()` runs after every adapter action (`active_vln/skill.py:797-805`). But both skill loops check `HALT_AND_REPORT` **only in the failed-action branch**; the success branch merely publishes feedback (`active_vln/skill.py:600-638`; `stream_vln/skill.py:380-430`). Consequence: completed-but-insufficient-motion actions can bypass no-progress/time HALT enforcement. This is a **separate M2-02 integration issue** requiring its own authorized reproduction/fix task — documentation only here.

## 5. M1-02A inventory (no changes made)

- Branch head `52ff853b51a7842827be4a54684e9286d9f36cf5`; **1 unique commit** (`feat(vln): M1-02A — unified episode recording for active_vln/stream_vln`); merge-base `6748b31…`; 47 commits behind main.
- **16 changed paths = 4 code/test + 12 artifact paths**: `episode_recorder.py` (new), `test_episode_recorder.py` (new), modifications to `active_vln/skill.py` and `stream_vln/skill.py`; 12 artifact paths under `artifacts/vln_m1/m1_02a/` (schema v0.1, samples, design/report).
- **Compatibility risk: HIGH (predicted, not confirmed).** Since the merge-base, the diffstat shows +297 changed lines in `active_vln/skill.py` and +142 in `stream_vln/skill.py` on main (M1-01B lifecycle + M2 adapter/recovery integration) — these are diffstat changed lines, not net additions, and no rebase/conflict trial has been run. The recorder hooks were written against the older skill loops; a rebase will conflict in the action-loop regions, and the episode schema must be reconciled with the M2 `VlnTaskRuntime`/`RecoverySupervisor` contracts (run ids, feedback dicts, recovery events). `episode_recorder.py` does not exist on main (`git ls-tree` count 0).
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
| 9 | HALT disposition on COMPLETED actions not enforced | `observe()` HALT possible on completed actions (`vln_execution_adapter.py:560-640`); success branches publish-only (`active_vln/skill.py:600-638`, `stream_vln/skill.py:380-430`) | no-progress/time budgets can be bypassed by insufficient-but-completed moves | separate M2-02 integration reproduction/fix task (authorized) |

## 7. Environment, tests, limits

- Python 3.12.10 (`dimos/.venv`), git 2.34.1, gh 2.4.0.
- **Focused VLN unit tests at f662ece**: `test_vln_task`, `test_mission_planner`, `test_execution_adapter`, `test_recovery_supervisor`, `test_merge_audits`, `test_gate_rc` → **109 passed** (`vln_unit_tests.log`).
- **Collaboration suite**: **126 passed** (`offline_tests.log`).
- The agent-message/auth-gate test files are in tree but were **NOT_RUN this round** (read-only review; no requirement to execute them here). The 109-test result is **historical to the exact unchanged runtime base** (this revision changes documentation only; no new runtime tests are claimed).
- **NOT_RUN**: live simulation, robot motion, simulator restart, LCM suite, Windows; no model endpoints touched; no upstream sync (upstream remote is intentionally absent — reference: https://github.com/dimensionalOS/dimos, fork relationship only).

## 8. Contradictions / stale reports found

- `PROJECT_STATE.md` (before this task) still said Issues DISABLED, zero workflows, baseline `4f14879` — corrected in this task's accompanying update.
- The M2-03 report's early 5.7 m displacement figure was retracted to 23.60 m in GATE-RC; treat the retraction as authoritative.
- Historical test counts (15/38/71/72/101/112/120/121/126) belong to their own rounds; only `vln_unit_tests.log` (109, runtime base unchanged) and `offline_tests.log` (126) describe the current documentation baseline. The last observed robot rest state is **historical** — this review made no new observation.

## 9. Advisory next steps (not decisions)

1. Real-arrival validation task (gap 1) — highest impact on any success claim.
2. Planner wiring task (gap 2) — unlocks M2-03 value on the live path.
3. Separate M1-02A review + rebase plan (gap 3) — required before any merge decision.
4. Keep collaboration V1.0 frozen under the manual gate (gap 8).
