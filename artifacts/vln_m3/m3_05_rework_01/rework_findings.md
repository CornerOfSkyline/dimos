# M3-05-REWORK-01 — Blocking Findings R1–R6

Source review: independent Gate Review
`https://github.com/CornerOfSkyline/dimos/pull/34#pullrequestreview-6460894541`
(verdict `REWORK_REQUIRED`, merge `NOT_AUTHORIZED`).

Frozen rework starting head: `d25907cbea5d1d12831f2d5244b04a4b5348e065`.
Original task baseline: `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`.
Implementation commit: `086f685e927c8c42d168f51acc9e171241baf5f7`.
Branch: `task/m3-05-native-vln-integration` (PR #34, no rewrite).

RED logs were captured on the unmodified old code before implementation;
GREEN logs were captured on the committed implementation. All results below
are from real executions in this workspace. This document records the
implementation and its test evidence; it does not declare a Gate verdict —
independent re-review belongs to the reviewer.

| ID | Finding | RED evidence | GREEN evidence | Status |
|---|---|---|---|---|
| R1 | Recovery observation binding | `evidence/red/R1_red.log` (3 failed, 1 passed) | `evidence/green/R1_green.log` (5 passed) | IMPLEMENTED — awaiting independent review |
| R2 | Explicit stop revocation | `evidence/red/R2_red.log` (5 failed, 1 passed) | `evidence/green/R2_green.log` (6 passed) | IMPLEMENTED — awaiting independent review |
| R3 | Backend stop confirmation | `evidence/red/R3_red.log` (4 failed, 1 passed) | `evidence/green/R3_green.log` (5 passed) | IMPLEMENTED — awaiting independent review |
| R4 | Exact capability release proof | `evidence/red/R4_red.log` (4 failed), `evidence/red/R4_mcp_red.log` (1 failed) | `evidence/green/R4_green.log` (5 passed), `evidence/green/R4_mcp_green.log` (1 passed) | IMPLEMENTED — awaiting independent review |
| R5 | MCP stop preemption single execution | `evidence/red/R5_red.log` (2 failed, 1 passed) | `evidence/green/R5_green.log` (4 passed) | IMPLEMENTED — awaiting independent review |
| R6 | Freshness fail-closed and real partial capture | `evidence/red/R6_red.log` (7 failed, 4 passed) | `evidence/green/R6_green.log` (14 passed) | IMPLEMENTED — awaiting independent review |

---

## R1 — Recovery observation binding

**Finding.** `ReferenceWorld` recorded an observation identity in a recovery
plan but neither plan reuse nor execution validated it, allowing stale or
missing observation identity to reach recovery execution.

**Root cause.** `get_recovery_options` returned a plan with an
`observation_id` field that was informational only; existing-plan reuse
compared only map/pose/run, and `execute_recovery_option` did not require a
current observation to match the recorded identity. A new plan did not
invalidate an older plan ID.

**Code changes.**

- `dimos/dimos/navigation/experimental/native_vln/reference_world.py`
  - Added current-observation-id lookup and strict identity checks.
  - `get_recovery_options`: requires a current observation; returns
    `supported=false` with `observation_unavailable` when absent; existing
    plan reuse requires map revision, start pose and exact `observation_id`
    match; a newly issued plan invalidates the previous plan for that run.
  - `execute_recovery_option`: rejects a missing current observation with
    `OBSERVATION_UNAVAILABLE` and a changed/mismatched observation with
    `STALE_OBSERVATION`, preserving map/pose/run/world identity and the
    one-use/60-second constraints.
- `dimos/dimos/navigation/experimental/native_vln/test_rework_01.py`: added
  stale capture, missing observation, new-plan invalidation and fresh-plan
  success tests, including continuous-capture coverage.

**RED.** `evidence/red/R1_red.log`: 3 failed, 1 passed — stale and missing
observation were accepted and an old plan ID remained reusable.

**GREEN.** `evidence/green/R1_green.log`: 5 passed. `test_r1_fresh_plan_success_with_continuous_capture`
demonstrates the controlled fresh-plan success path while the continuous
capture producer remains active; `test_r1_continuous_capture_invalidates_existing_plan`
shows that a capture tick after planning invalidates the old plan.

**Regression.** Original 85-test M3-05.2 suite passes
(`evidence/regression/original_85_tests.log`: 85 passed).

**Design limitation.** Strict observation identity means a continuously
ticking capture stream changes `capture_id` roughly every frame (50 Hz), so
an agent multi-turn plan/execute sequence can be invalidated between the
two RPCs unless the IDs are captured within one stable observation window.
This is reported for explicit approval in `design_decisions.md`; the
production stream was not stopped or weakened to pose-only.

---

## R2 — Explicit stop revocation

**Finding.** After an explicit idle stop, a latest `FAILED`/`BLOCKED` run
could still obtain and execute recovery options; the world did not revoke
existing plans. Normal `BLOCKED`-run backend cleanup had to remain distinct
from operator stop, races between stop and consumption had to revoke, and
subsequent explicitly started valid tasks had to remain possible.

**Root cause.** Recovery eligibility was derived only from the latest run
state plus a live motion capability; there was no revocation boundary in
the skill or world, and normal background cleanup used the same stop path as
operator stop.

**Code changes.**

- `dimos/dimos/navigation/experimental/native_vln/reference_world.py`
  - Added non-blocking revocation marker state and `revoke_recovery(run_id=None)`
    RPC; marks known run IDs (or all known runs when `run_id` is `None`).
  - `get_recovery_options` rejects revoked runs and rechecks under the
    revoke lock before publishing a plan.
  - `execute_recovery_option` checks revocation at entry, rechecks under the
    consume lock before consumption, and rechecks non-blockingly between
    primitives; mid-run revocation returns `RECOVERY_REVOKED`.
  - `stop_reference(cleanup: bool = False)`: an explicit stop
    (`cleanup=False`) calls revocation; normal background cleanup
    (`cleanup=True`) does not revoke.
- `dimos/dimos/navigation/experimental/native_vln/skill.py`
  - Explicit `_stop_impl` revokes recovery for the current/latest run at the
    skill layer and calls the world revocation RPC; observations at the
    skill authorization boundary return `recovery_revoked`.
  - Normal `_run_background` `finally` cleanup uses `cleanup=True` and does
    not revoke a `BLOCKED` recovery.
  - A later explicitly started task remains possible; the revocation is
    scoped to the stopped run, not a global permanent latch.
- `dimos/dimos/navigation/experimental/native_vln/test_rework_01.py`: added
  skill-layer stop rejection, reissue refusal, world `stop_reference`
  revocation, cleanup preservation, later-task acceptance, and deterministic
  stop-versus-consumption race tests.

**RED.** `evidence/red/R2_red.log`: 5 failed, 1 passed — explicit stop still
allowed options/plans, world stop did not revoke, cleanup had no distinction,
and the stop/consumption race allowed consumption.

**GREEN.** `evidence/green/R2_green.log`: 6 passed. The stop/consumption race
uses synchronization events and the world lock to force the stop marker
before consumption; the consuming worker observes revocation instead of
moving.

**Regression.** `evidence/regression/original_85_tests.log`: 85 passed.

---

## R3 — Backend stop confirmation

**Finding.** `stop_vln` returned `STOPPED` if the background loop exited and
a request was sent, without requiring an actual backend acknowledgement, and
its note claimed acknowledgement for every loop exit. Each dimension had to
be reported truthfully, including unknown/error/timeout cases; reference
acknowledgement does not prove physical rest.

**Root cause.** The result model collapsed requested/acknowledged/loop-exited
dimensions into a single success assumption and treated loop exit as proof
of backend acknowledgement and release.

**Code changes.**

- `dimos/dimos/navigation/experimental/native_vln/skill.py`
  - `_stop_motion_backend` accepts a reference stop acknowledgement only when
    a returned mapping explicitly has `stop_requested is True`; exceptions
    and false/missing acknowledgements leave the corresponding dimension
    false.
  - `stop_vln` reports independent
    `backend_stop_requested`, `backend_stop_acknowledged`,
    `background_loop_exited`, `capability_released`,
    `motion_authority_released` and `physical_rest`, plus an explicit
    `motion_authority_release_status` and truthful note.
  - Returns `STOPPED` only when the required dimensions are all confirmed;
    otherwise returns `STOP_REQUESTED_NOT_CONFIRMED`.
  - Idle stop returns `NO_ACTIVE_TASK` with `cancel_requested=false`,
    backend fields false, `motion_authority_released=false`, release status
    `unknown`, and a physical-rest label that does not claim verification.
  - Reference `physical_rest` is explicitly labelled unverified; backend
    acknowledgement is not equated to physical rest.
- `dimos/dimos/navigation/experimental/native_vln/test_rework_01.py`: added
  backend ack-false, stop-exception, background-loop timeout, normal/repeated
  stop, and idle-stop honesty tests.

**RED.** `evidence/red/R3_red.log`: 4 failed, 1 passed — ack-false and stop
exception produced confirmed stop fields, the result lacked the release
status field, and idle stop falsely claimed release.

**GREEN.** `evidence/green/R3_green.log`: 5 passed.

**Regression.** `evidence/regression/original_85_tests.log`: 85 passed.

---

## R4 — Capability release proof for the exact holder token

**Finding.** The skill used `_running` as a proxy for capability release,
while the MCP server releases the capability asynchronously when a
token-scoped stop frame is received. Release must be proven for the exact
original holder token or reported unknown/not released; forced or name-only
release is forbidden. Direct fixture calls must not make unverifiable
release claims.

**Root cause.** No registry query for an exact token existed, and the skill
did not wait for the authoritative capability state after the background
loop exited.

**Code changes.**

- `dimos/dimos/agents/capabilities.py`
  - Added `CapabilityRegistry.holds(capability, token)` and
    `holder_token(capability)` for exact token-scoped inspection under the
    registry condition lock.
- `dimos/dimos/agents/mcp/spec.py`
  - Added `capability_held_by_token(capability, token)` to `McpServerSpec`.
- `dimos/dimos/agents/mcp/mcp_server.py`
  - Added `McpServer.capability_held_by_token` RPC backed by the registry;
    rejects a missing token and reports unavailable registry state instead
    of guessing.
- `dimos/dimos/navigation/experimental/native_vln/skill.py`
  - Captures the active acquire token from the skill context.
  - After the background loop exits, waits up to the stop deadline for the
    MCP server to confirm the exact original holder token is no longer held.
  - Release status is `confirmed` only on an authoritative false result;
    missing token/server, RPC error or deadline yields unknown or not
    released, and `STOPPED` is never claimed in those cases.
  - Direct fixture stop cannot claim verified release without a token and
    confirmation path.
- Tests:
  - `dimos/dimos/navigation/experimental/native_vln/test_rework_01.py`:
    delayed release frames, still-held holder, direct fixture honesty and
    registry token-scoped semantics.
  - `dimos/dimos/agents/mcp/test_stop_preemption.py`: exact-token
    `tool_stopped` frame scoping and delayed/wrong/old/duplicate frame
    rejection through actual MCP handling.

**RED.** `evidence/red/R4_red.log`: 4 failed (direct fixture claimed
unverifiable release, still-held holder was reported released, delayed frame
path lacked the release status field, registry had no token query) and
`evidence/red/R4_mcp_red.log`: 1 failed (no `CapabilityRegistry.holds`).

**GREEN.** `evidence/green/R4_green.log`: 5 passed;
`evidence/green/R4_mcp_green.log`: 1 passed.

**Regression.** `evidence/regression/mcp_capability_integration.log`:
59 passed across capability, MCP server, stop-preemption and rework tests;
`evidence/regression/original_85_tests.log`: 85 passed.

---

## R5 — MCP stop preemption executes the stopper once and preserves its result

**Finding.** MCP stop preemption discarded the first stop tool RPC result
and then invoked the same stop tool a second time. The paired target had to
execute once, keep the first relevant structured result and authoritative
token release state, preserve behavior for other holder/stopper pairs, and
avoid cancelling a newly started run. Verification had to use the actual
MCP `tools/call` path plus the capability registry.

**Root cause.** `_handle_tools_call` used preemption as a side-effect probe
during conflict resolution and then fell through to a normal second RPC
execution of the stop tool; it also had no exact holder-token attribution or
token-scoped wait.

**Code changes.**

- `dimos/dimos/agents/mcp/mcp_server.py`
  - Added `_PreemptOutcome(stopper, result, error, executed, released)`.
  - `_preempt_capability_holders` checks that the exact original holder
    token is still held before invoking a stopper (skipping a already
    replaced holder), passes `target_acquire_token` in the stopper's MCP
    context, calls that stopper RPC once, waits for the exact token to be
    released, and returns the structured outcome.
  - `_handle_tools_call` captures holder tokens at request arrival; when the
    same tool is the stopper and executed, it preserves the first structured
    result, may acquire the stop-tool token if released, and returns the
    first result via `_encode_tool_result` without a second RPC invocation.
    For a different stopper/requested tool pair it retries the acquire and
    runs the requested tool once; caps release to the exact token.
  - Added `_encode_tool_result` so structured `SkillResult`/encoded results
    are preserved end-to-end.
- `dimos/dimos/agents/mcp/test_stop_preemption.py`: actual
  `handle_request`/`CapabilityRegistry`/fake-transport integration tests for
  single execution and preserved structured `STOPPED` result, different
  holder/stop pairs, target-token mismatch not stopping a newer invocation,
  and preemption skipping a replaced holder token.
- `dimos/dimos/navigation/experimental/native_vln/skill.py`: explicit stop
  honors `target_acquire_token`; a mismatch returns `STOP_TARGET_MISMATCH`
  without stopping or revoking the newer task.

**RED.** `evidence/red/R5_red.log`: 2 failed, 1 passed — the stop RPC was
invoked twice / with two call shapes, and a mismatched target token still
stopped a newer invocation.

**GREEN.** `evidence/green/R5_green.log`: 4 passed. Combined new tests:
`evidence/green/rework_all_new_tests.log`: 39 passed.

**Regression.** `evidence/regression/mcp_capability_integration.log`:
59 passed; `evidence/regression/original_85_tests.log`: 85 passed.

---

## R6 — Freshness fail-closed and actual partial-capture evidence

**Finding.** `_require_fresh_observation` returned success for missing or
invalid capture timestamps, and `ReferenceWorld` could return `PARTIAL`
after motion with `capture=None`. Missing, invalid, stale or unpublished
required post-action capture must raise/terminate `SENSOR_UNAVAILABLE`/
observation failure, never reuse a pre-motion frame or issue the next
action. Recovery aggregation using `_last_capture` could misrepresent a
failed final capture as fresh; it must propagate the action's actual capture
and failure while preserving the achieved pose and partial-motion evidence.

**Root cause.** Observation validation used permissive truthiness/float
coercion and accepted missing timestamps; action failure paths did not
always distinguish pre-action timeout from post-action capture failure; the
recovery aggregate read a cached capture rather than the last executed
action's actual result.

**Code changes.**

- `dimos/dimos/navigation/experimental/native_vln/skill.py`
  - `_require_fresh_observation` fails closed: requires a non-empty capture
    mapping and a numeric, non-boolean, finite `captured_at` timestamp;
    waits for an image frame at or after the action start and raises
    `ReferenceObservationUnavailable` on timeout.
  - Action failure terminates as `SENSOR_UNAVAILABLE` without issuing a
    further inference/action after the failed required capture; achieved
    pose is preserved.
  - Recovery skill freshness failure returns the observation error.
- `dimos/dimos/navigation/experimental/native_vln/reference_world.py`
  - Action-level capture failures terminate the run without another
    inference/action and preserve pose/partial evidence.
  - Recovery aggregate uses the last actually executed action's `capture`,
    `capture_id`, `last_action_status` and `error` instead of
    `_last_capture`; a failed final capture is reported as failed/stale, not
    as fresh success.
- `dimos/dimos/navigation/experimental/native_vln/test_rework_01.py`:
  added `capture=None`, missing/invalid/non-finite/bool/negative timestamp,
  pre-action-only timeout, valid new frame, partial capture failure without
  next inference, recovery partial final-capture failure, capture metadata
  present but frame never published, and skill partial recovery failure
  tests.

**RED.** `evidence/red/R6_red.log`: 7 failed, 4 passed — missing and invalid
timestamps were accepted, partial-capture runs continued, and recovery
aggregation reported stale success after a failed final capture.

**GREEN.** `evidence/green/R6_green.log`: 14 passed. Combined new tests:
`evidence/green/rework_all_new_tests.log`: 39 passed.

**Regression.** `evidence/regression/original_85_tests.log`: 85 passed.

---

## Cross-cutting verification

- Original frozen 85-test M3-05.2 regression:
  `evidence/regression/original_85_tests.log` — 85 passed.
- New rework tests plus MCP stop-preemption integration:
  `evidence/green/rework_all_new_tests.log` — 39 passed.
- Capability/MCP integration suite (capabilities, MCP server, stop
  preemption, rework tests): `evidence/regression/mcp_capability_integration.log`
  — 59 passed.
- Real-browser cockpit CDP, three independent runs:
  `evidence/regression/cdp_run_1.log`, `cdp_run_2.log`, `cdp_run_3.log` —
  1 passed each (connected session, decoded 64×64 canvas, `fps` badge, PNG
  frame).
- Ruff on all changed Python files: `evidence/static/ruff.log` — all checks
  passed.
- Mypy on the five changed production files:
  `evidence/static/mypy.log` — success with `--follow-imports=silent` scoped
  to the changed files. Fully following imports also reports two
  pre-existing errors in unmodified
  `dimos/navigation/experimental/active_vln/skill.py:840,1002`; they are not
  introduced by this rework and are left untouched for scope discipline.
