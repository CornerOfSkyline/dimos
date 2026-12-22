# M3-05.1 — Canonical Agentic VLN Integration

- Task: `M3-05.1` + `M3-05.2` recovery hardening
- Branch: `task/m3-05-native-vln-integration` (continuing PR #34)
- Phase base: `7d5c4101b7895a46ba9d3b2c31cb06b22c0ca1ed`
- M3-05.1 baseline implementation/test SHA: `ca36ca8b88b0e14cd4eb8069a6b57943f3ed2eb8`
- M3-05.2 implementation/test SHA: `a58033d03baaab119c4874abff9026cbc0920af9`
- Result: **M3-05.2 REVIEW_READY — offline integration PASS**
- Merge: **NOT_AUTHORIZED**
- No new ActiveVLN model calls, GPU physics runs, real robot, training, PPO,
  RLinf or V2.

## 1. Work package A — canonical blueprint fusion

Added `unitree-go2-agentic-native` (`unitree_go2_agentic_native.py`):

- same `unitree_go2_spatial`, `McpServer`, `Agent`, `_common_agentic`
  composition as the existing Go2 agentic stack;
- exactly one Agent, one McpServer, one SpatialMemory, one MovementManager;
- `NativeVlnSkill` selected with `motion_backend="planner_pd"`;
- no `ReferenceWorld` required;
- `ReferenceWorld` remains optional on `NativeVlnSkill` and is used only by
  the reference composition.

The default `unitree-go2-agentic-vln` and its `--vln-policy
activevln|streamvln` behavior is unchanged. The native blueprint is opt-in,
registered and covered by structural tests.

## 2. Work package B — Agent local recovery

Migrated the M3-04E2 deterministic planner
(`LocalRecoveryPlanner`) into `native_vln/recovery.py` without changing its
rule: only body-frame frozen primitives, at most two actions, swept against
the same footprint and static reference collision map. It never sees the
instruction, goal, expert path or prior actions.

New `ReferenceWorld` RPCs:

- `get_recovery_options(run_id)` returns option IDs, actions, start/end
  poses, `REFERENCE_MAP_ASSISTED` sectors, `safe_recovery_exists`, and
  explicitly `goal_used=false`, `instruction_used=false`.
- `execute_recovery_option(option_id, run_id)` regenerates and re-sweeps the
  option at the current pose. Unknown/stale IDs are refused; first-action
  blocks return `BLOCKED`, later blocks `PARTIAL`.

New `NativeVlnSkill` skills:

- `get_vln_recovery_options` (read-only);
- `execute_vln_recovery_option` (instant `CAP_MOVEMENT`).

On the reference backend a `BLOCKED` primitive ends the task with
`FAILED`/`BLOCKED`, keeps the structured block feedback (pose, reason,
capture), releases `CAP_MOVEMENT`, and tells the Agent to call the recovery
options. The recovery skill refuses while a VLN task is RUNNING/STOPPING, so
VLN and recovery never share motion authority. After recovery the Agent calls
`navigate_with_vln` again from the new pose. There is no Supervisor and no
direct `cmd_vel` path.

The planner_pd backend has no reference collision map; it reports
`recovery_requires_reference_collision_map` rather than inventing an
unverified motion option.

## 3. Work package C — cockpit image chain

Diagnosis: the earlier “waiting for data” screenshots were taken before the
first frame arrived; the headless `--virtual-time-budget` path does not wait
for a live WebTransport frame. The chain itself is live:

- `ReferenceWorld` continuously publishes `color_image` before any task;
- the relay bridge subscribes and encodes it;
- a real Chromium session connected through CDP decodes a **64×64 canvas at
  4.5–5.0 fps** (`evidence/cockpit_browser.png`);
- the automated test requires the connected phase, a non-placeholder canvas
  and an `fps` badge.

Fix: the built-in `color_image` relay channel now uses
`resend_on_subscribe=True`, so a viewer attaching between frames receives the
cached last frame immediately instead of an empty panel. No episode is
created and the image source is the same `ReferenceWorld` stream used by
`ObserveSkill`.

## 4. Work package D — credentials and stop lifecycle

- Runbook no longer passes `--agent.api-key` on the command line. The
  blueprint reads `M3_05_AGENT_API_KEY_FILE` (or the provider-specific
  `*_FILE` variants) from a protected file; environment fallback remains for
  compatibility. The credential is not logged or placed in `argv`.
- `init_model` passes explicit `base_url`/`api_key`/`max_retries` through
  `init_chat_model` for OpenAI-compatible providers and keeps the existing
  `ollama:`/`OLLAMA_BASE_URL` behavior unless an explicit URL is supplied.
  Tests cover both paths.
- `stop_vln` requests cancellation, stops the backend immediately, then waits
  up to `stop_timeout_s` for the background loop to exit. It returns
  `STOPPED` with `motion_authority_released=true` only after exit and
  `stop_tool` release; a timeout returns `STOP_REQUESTED_NOT_CONFIRMED`.
  The next task can start immediately after a confirmed stop.

## 5. Work package E — offline acceptance

Final command (real execution):

```bash
PYTHONPATH=dimos .venv/bin/python -m pytest \
  dimos/navigation/experimental/native_vln/test_native_vln.py \
  dimos/navigation/experimental/active_vln/test_active_vln.py \
  dimos/navigation/experimental/stream_vln/test_stream_vln.py \
  dimos/agents/test_agent_provider.py \
  dimos/agents/skills/test_observe_skill.py::test_image_observation_result_encodes_actual_image_content \
  dimos/agents/mcp/test_mcp_server.py \
  dimos/web/relay_bridge/test_relay_bridge_module.py::test_color_image_resends_last_frame_on_viewer_attach \
  dimos/e2e_tests/test_native_vln_cockpit_cdp.py \
  dimos/robot/test_all_blueprints_generation.py \
  -m 'web_browser or not web_browser' -q
```

Result: **77 passed** (`artifacts/vln_m3/m3_05_1/evidence/tests/m3_05_1_final.log`).

Covered acceptance:

| Check | Result |
|---|---|
| `unitree-go2-agentic-vln` still generates; activevln/streamvln unchanged | PASS |
| `NativeVlnSkill` independent blueprint registered; planner default | PASS |
| `ReferenceWorld` missing → planner_pd path works | PASS |
| Agent surface includes Observe + navigate/VLN/recovery tools | PASS (tool/blueprint tests; prior live M3-05 Agent run) |
| Task completion then next task from actual pose | PASS |
| BLOCKED structured feedback to Agent | PASS |
| Recovery options bounded, map-checked, stale-id refused | PASS |
| Recovery refused while VLN holds movement | PASS |
| User cancel confirms termination + release | PASS |
| Cockpit real browser receives frames | PASS (CDP test) |
| API key absent from runbook command line and logs | PASS (provider/doc test) |

## 6. M3-05.2 — recovery authorization and plan identity

The follow-up hardening closes the two recovery-state gaps identified in
independent review:

- `get_vln_recovery_options` now requires an explicit `run_id` and authorizes
  planning only for the latest run whose terminal snapshot is
  `FAILED` / `BLOCKED`. It rejects unknown, active, cancelled, completed and
  superseded runs, and waits for the background worker to release its
  movement hold before returning options.
- Every plan has a unique `plan_id` and is bound to `run_id`, map SHA256,
  observation identity and start pose. The reference world returns the same
  plan for repeated reads while the pose remains unchanged.
- Plans expire after 60 seconds. A pose change beyond 5 mm or 0.5° invalidates
  the old plan; an old `option_id` is never reinterpreted against a newly
  generated plan.
- Execution requires the exact `plan_id`, `option_id` and `run_id`. The world
  rechecks the map revision and pose, re-sweeps each primitive immediately
  before execution, and consumes the run's recovery allowance before motion
  starts. A second execution for the same run is refused.
- The Agent prompt now requires status verification, exact identifier reuse,
  a single recovery execution, and a new observation before deciding whether
  to resume navigation.
- Added CPU-only coverage for active/cancelled/completed/superseded run
  rejection, plan reuse, wrong-run rejection, stale-pose rejection,
  one-time consumption, and a MockModel-backed Agent tool dialogue:
  Observe → VLN → status → recovery options → execute → Observe → VLN.

The MockModel dialogue uses the real `NativeVlnSkill` methods and offline
`FakeWorld` fixture through a LangChain Agent tool loop. It does not exercise
live MCP transport or any physical robot path; the existing MCP and
capability tests remain the transport/authority coverage.
### 6.1 Final hardening (M3-05.2)

- Each recovery plan carries `plan_id`, `run_id`, `world_id`, `created_at`,
  map revision, observation id, generation pose and the full frozen option
  action sequences. Option IDs are valid only inside that plan.
- Execution requires the exact plan/option/run tuple, rejects map or pose
  drift, and consumes the plan before the first primitive. Repeat requests
  return `RECOVERY_ALREADY_CONSUMED`; stale pose returns `STALE_POSE`; an
  unknown plan/option is refused.
- The skill now waits for the action's own `capture.captured_at` on the
  shared `color_image` stream before inference. A missing frame ends the run
  with `SENSOR_UNAVAILABLE`; it never reuses the pre-action image.
- ReferenceWorld refuses nonzero motion when no collision map is loaded,
  reads back the actual pose returned by `set_pose` (does not trust the
  requested target), and returns `PARTIAL` with the real final pose when a
  capture fails after motion.
- `stop_vln` reports `cancel_requested`, `backend_stop_requested`,
  `backend_stop_ack`, `background_loop_exited`, `motion_authority_released`
  and `physical_rest` separately. Reference stop is `NOT_APPLICABLE`, not
  measured physical rest; a backend exception prevents a full-stop claim.
- Tests cover plan one-shot consumption, stale pose, no-map refusal, partial
  capture, freshness failure, unknown run IDs and the MockModel dialogue
  Observe -> VLN -> BLOCKED -> status -> options -> recovery -> Observe ->
  resume.

### 6.2 CDP test navigation hardening (pre-review fix)

A fresh rerun of the documented M3-05.2 command at head `a39fb61` reproduced
one failure: `test_cockpit_receives_real_video_frames` raised `KeyError:
'status'` because the headless Chromium target stayed at `about:blank` when
the test relied on startup URL navigation; the RED log is
`artifacts/vln_m3/m3_05_1/evidence/tests/m3_05_2_cdp_navigation_red.log`
(84 passed, 1 failed). The test now enables the Page domain, explicitly calls
`Page.navigate` with the cockpit URL, and polls up to 60 s for the connected
status, a 64×64 canvas, an `fps` badge and a PNG data URL instead of using a
fixed sleep. Only the E2E test changed; no runtime code changed.

Final test run after the fix: **85 passed** across native VLN, ActiveVLN,
StreamVLN, Agent provider, Observe image content, MCP server, relay image
resend, real Chromium cockpit and blueprint registry
(`artifacts/vln_m3/m3_05_1/evidence/tests/m3_05_2_final.log`). The earlier
77-pass run remains archived as `m3_05_1_final.log`; prior docs head
`38b0013` had CI `infra-check` run `48709077931` SUCCESS. CI at the final PR
head is revalidated by the same PR gate and reported in the PR handoff.

## 7. Remaining issues

1. `planner_pd` has no reference collision map, so map-checked recovery
   options are intentionally unavailable there; a future costmap-backed
   planner adapter is needed for native real-robot recovery.
2. Physical primitive/trajectory execution remains outside this blueprint.
3. Final CI on the M3-05.2 head must pass before the PR is considered
   review-ready. No merge is authorized by this report.

## 8. Evidence

- `artifacts/vln_m3/m3_05_1/evidence/tests/m3_05_1_final.log`
- `artifacts/vln_m3/m3_05_1/evidence/tests/m3_05_2_cdp_navigation_red.log`
- `artifacts/vln_m3/m3_05_1/evidence/tests/m3_05_2_final.log`
- `artifacts/vln_m3/m3_05_1/evidence/cockpit_browser.png` (real Chromium
  frame; 4.5–5.0 fps, 64×64 canvas)
- `artifacts/vln_m3/m3_05_1/evidence/cockpit_cpu_stack.log`
- `docs/engineering/M3_05_NATIVE_VLN_ARCHITECTURE.md` (updated M3-05.1
  section)
- `docs/engineering/M3_05_NATIVE_VLN_RUNBOOK.md` (file credentials,
  canonical blueprint, cockpit check)
