# M3-02A — Model selection and minimal integration plan

- **Task**: M3-02A (Issue #25)
- **Baseline**: `main` @ `461540377dbf28d8351a91a35f5b9413c49cb3ea`
- **Date**: 2026-12-03
- **Status**: plan for review; no implementation, no model inference and no
  live simulation was performed in M3-02A.

## 1. Principles

1. **Reuse before rebuild.** The existing VLN skills, `VlnTaskRuntime`,
   `VlnExecutionAdapter`, `RecoverySupervisor`, `MovementManager`, MCP/Agent
   and the cockpit mechanism are kept. No parallel VLN module is created.
2. **The model never bypasses Dimos.** A model output becomes a Dimos skill
   action; only the skill publishes `tele_cmd_vel`, only MovementManager /
   the bridge publish `cmd_vel`, and only the Isaac connection writes to the
   socket. `CAP_MOVEMENT` and the Isaac arm/lease remain independent gates.
3. **No fabrication.** Only the Isaac body camera enters the policy. No
   third-person camera, no recorded video as a stand-in for live
   observations, no fabricated costmap, no fake fresh frame.
4. **One new capability at a time.** The first closed loop is the simplest
   honest one: ActiveVLN (or StreamVLN) + Isaac connection + motion bridge +
   existing skill, in the C02 room, one instruction per server session.

## 2. Model selection recommendation

**Select ActiveVLN (`Arvil/Qwen2.5-VL-3B_rl_r2r_4000`) for the first
integration. Keep StreamVLN as the second candidate.**

| Criterion | ActiveVLN | StreamVLN |
|---|---|---|
| Checkpoint available and pinned | yes (16.3 GB, hashes recorded) | yes (16.1 GB, hashes recorded) |
| Service available now | **yes** — vLLM :8003, model `activevln`, GPU1 41.5 GB | **no** — :5801 closed |
| Code needed for serving | none beyond vLLM (already running) | upstream `/tmp/StreamVLN` **missing**, no pinned commit |
| Contract | OpenAI chat; client-side conversation; text grammar already parsed | multipart BGR JPEG + JSON; action list already parsed |
| Historical cadence (M0) | slow: 33–50 turns, 320–392 s | fast: 4–8 turns, 12–21 s |
| License | project Apache-2.0; base model `qwen-research`; checkpoint repo declares no license | project CC BY-NC-SA 4.0 (non-commercial); base/tokenizer `tongyi-qianwen-research`; checkpoint declares no license |
| Integration risk | low (service ready; stateless) | medium (restore code root; stateful resets; non-commercial) |

Rationale: the M3-02 goal is to prove the *integration pipeline* end to end
with a real trained VLN policy. ActiveVLN is available now, has the simpler
stateless contract, and its license situation is at least anchored by an
Apache-2.0 project and a research base model. StreamVLN's cadence advantage
is real but requires a code-root restoration (separate authorization) and a
non-commercial acceptance. Neither checkpoint is redistributable or
commercial-ready as verified; this must be recorded on every artifact.

**G0 is met for ActiveVLN** (checkpoint, revision, hashes, lineage). **G1 is
partial** solely on the license item (see `model_resource_verification.md`
§3). Real inference remains gated on explicit operator authorization.

## 3. Target wiring (minimal, one run per Isaac server session)

```
 instruction
     │
     ▼
 Agent / MCP ── active_vln (existing skill, CAP_MOVEMENT)
                    │  color_image / odom (existing streams)
                    │
                    ├── VlnPolicyClient (M3-02C) ──► vLLM :8003 (ActiveVLN)
                    │        actions 0/1/2/3 + raw answer
                    │
                    └── _pd_drive (existing) ──► tele_cmd_vel (combined vx, wz)
                                                       │
                                              MovementManager (existing)
                                                       │ cmd_vel
                                                       ▼
                                   IsaacVlnMotionBridge (M3-02D)
                                   · split combined Twist into single-axis
                                     vx/turn frames at ≥2× the PD rate
                                   · TTL staleness → zero
                                   · stop → zero, then Isaac cancel
                                                       │ cmd_vel (single axis)
                                                       ▼
                                   IsaacGo2Connection (existing, M3-01B/C02)
                                   · arm / renew / cancel RPC
                                   · freshness, lease, terminal checks
                                                       │ unix socket
                                                       ▼
                                   Isaac Lab Go2 (NVIDIA flat PPO, M3-01A2)
                                                       │ RGB, odom, TF, camera_info
                                                       ▼
                                   VlnObservationBinder (M3-02B)
                                   · seq, capture wall, sim time, receipt,
                                     image hash, pose → per-cycle record
                                   · stale/duplicate/out-of-order rejection
                                                       │
                                                       └─► skill inputs + telemetry
```

Additional modules required by the composition (M3-02D):

- `IsaacVlnNavigationSpec` — implements `NavigationInterfaceSpec`;
  `cancel_goal()` stops via the bridge + `IsaacGo2Connection.cancel()`;
  `set_goal()` returns `False` (no planner); state methods are honest.
- `IsaacVlnRunAuthority` — owns the two motion gates in a fixed order:
  open the `CAP_MOVEMENT` tool stream → set per-run authority → `arm(run_id)`
  → renew every ≤1 s; stop/failure → zero + cancel → release the tool
  stream. If renewal or a nonzero ACK is missing, the run fails closed.
- Optional hook in the existing skills (`begin_run/end_run` on an injected
  authorizer) **only if** the event-based arm-on-tool-stream approach cannot
  be made deterministic; it must be opt-in, default no-op, and covered by
  tests. This is a decision for the M3-02D review, not an M3-02A change.

Not wired: `ReplanningAStarPlanner`, `CostMapper`, `PGOVoxelMapper`,
`NavigationSkillContainer`, `UnitreeSkillContainer`, Map2D/Map3D panels.

## 4. Work packages

### M3-02B — embodied observation contract

- Extend the Isaac connection to publish an observation-metadata record
  atomically with the image (observation seq, capture wall time, sim time,
  receipt monotonic, `observed_rest`, camera frame, calibration/TF identity).
  The values already exist in `IsaacGo2ClientCore`; only the publication is
  added.
- Bind each model input to the exact observation identity, the robot pose,
  and the action history.
- Reject missing/stale/duplicate/out-of-order/mismatched observations; no
  fallback to a demo/third-person frame.
- Deliverable: observation record schema + recorder + tests (including a
  color-order assertion).
- Authorization note: a live Isaac observation fixture is required; if the
  operator has not authorized a live Isaac session at that boundary, use the
  accepted C02 raw records only as historical fixtures and mark live binding
  as NOT_RUN.

### M3-02C — VLN inference adapter

- One `VlnPolicyClient` boundary (`begin_run(instruction)`,
  `step(observation) -> actions`, `stop()`, `identity`) with two adapters:
  ActiveVLN (OpenAI chat; reuse `_parse_actions`, `_image_to_data_url`) and
  StreamVLN (HTTP multipart; reuse `_parse_server_actions`,
  `_image_to_bgr_jpeg`) — only after its code root is restored.
- Record checkpoint identity (HF repo/revision + weight manifest hash +
  served model id) on every run.
- Timeout, inference failure, invalid output, stale input, cancellation →
  `POLICY_ERROR`/`SENSOR_UNAVAILABLE`; never motion.
- First real inference is a separate authorization item (a recorded fixture
  may be used offline only when authorized).

### M3-02D — Dimos skill/navigation integration

- New blueprint `isaac_go2_vln` (working name): `IsaacGo2Connection` +
  `IsaacVlnMotionBridge` + `IsaacVlnNavigationSpec` + selected VLN skill +
  `MovementManager` + `McpServer` (+ `Agent` for chat; optional minimal
  cockpit). No planner/mapper/real-robot modules.
- Motion bridge: split the combined PD Twist into single-axis commands at a
  rate ≥2× the PD rate; preserve the command TTL; immediate zero on
  staleness/stop. Offline tests must prove: no combined-axis command ever
  reaches the connection; a stop produces zero and exactly one terminal
  path; no nonzero after a stop/cancel.
- Run authority: fixed order of the two gates; lease renewal; fail-closed
  on divergence; tests for every partial-failure ordering.
- Stop: cockpit/agent stop, skill stop and lease loss all converge on one
  path: zero → `IsaacGo2Connection.cancel()` → observed rest recorded.

### M3-02E — closed-loop evaluation

- Predeclared instructions and start poses in the C02 room (a small
  deterministic set; e.g. forward-and-stop, turn-and-stop, marker-relative
  routes). One instruction per fresh Isaac server session until a reset path
  is approved.
- Per-cycle JSONL: instruction, checkpoint identity, model input identity
  (seq/timestamps/image hash), raw model output, parsed actions, skill
  action, command id/ACK, pose, velocity, camera frame identity.
- Metrics: success rate, navigation error / success distance where ground
  truth is valid, path length/SPL where valid, collisions/contact events,
  stop/cancel correctness, inference latency median/p95, control and
  observation latency, intervention/failure reasons, reproducibility.
- Failure taxonomy must distinguish model, navigation, simulator, adapter
  and integration failures. No benchmark comparability claim without a
  matching protocol. Zero-shot VLN policies may perform poorly in a room
  they were not trained in; that is a measured result, not a reason to hide
  the run or to tune the model on the evaluation routes.

## 5. Gate mapping (Issue #25)

| Gate | M3-02A status | Plan |
|---|---|---|
| G0 checkpoint provenance + hashes before real loading | **PASS** (ActiveVLN selected; StreamVLN also inventoried) | — |
| G1 source/license/hash/config/env pinned | **PARTIAL** (license item) | operator/reviewer acceptance; no inference until then |
| G2 real body-camera observations enter the model with frame/sequence/timestamp association | NOT_STARTED | M3-02B |
| G3 real inference translated to a valid Dimos request | NOT_STARTED | M3-02C (authorized inference) → M3-02D |
| G4 motion executes through the existing locomotion policy; subsequent observations reflect it | NOT_STARTED | M3-02D/E |
| G5 stop/stale/timeout/invalid-output terminate safely | NOT_STARTED | M3-02B/C/D + tests |
| G6 one predeclared route completes end-to-end with trace | NOT_STARTED | M3-02E |
| G7 evaluation report with latency/trajectory, no fabricated metrics | NOT_STARTED | M3-02E |
| G8 scope guardrails (no real robot, V2, training, RLinf, unrelated PRs) | **PASS for M3-02A** | maintained in every package |

## 6. Risks and decisions requested

1. **License position (required before real inference).** ActiveVLN weights
   inherit the `qwen-research` base license and the checkpoint repo declares
   no license; StreamVLN is CC BY-NC-SA 4.0. This program may use them for
   research engineering only after the operator/reviewer records that
   position. No redistribution or commercial use is implied.
2. **Split-axis motion bridge.** Recommended over changing the accepted
   Isaac contract or the shared PD driver. The reviewer should confirm the
   time-multiplexing semantics are acceptable (same command decomposed in
   time, no new controller).
3. **One run per Isaac session.** The client terminal latch and the
   socket-less server `reset()` mean a second instruction requires a fresh
   server process, unless a reset/rearm path is separately designed and
   reviewed. The first evaluation should accept one run per session.
4. **Two-gate safety.** `CAP_MOVEMENT` and Isaac arm/lease must be owned by
   one authorizer with a fixed order and fail-closed tests. An optional
   skill hook may be needed; scope it explicitly in M3-02D.
5. **StreamVLN restoration.** Restoring `/tmp/StreamVLN` at a pinned commit
   is a separate authorized setup step. Until then StreamVLN remains
   available-on-disk but not deployable.
6. **Live authorization boundaries.** M3-02A performed no inference and no
   Isaac run. M3-02B/C live fixtures and the M3-02D/E closed loop each need
   explicit operator authorization when reached.

## 7. Definition of done for the first closed loop (M3-02D/E slice)

- One instruction, one fresh Isaac session, real ActiveVLN inference, real
  body-camera frames, real Go2 motion, and a policy-requested stop, with a
  per-cycle trace joining observation identity → model output → skill action
  → command/ACK → pose/velocity.
- A user stop and a lease-loss stop terminate safely through the Dimos
  lifecycle, with no nonzero command after the terminal event.
- Reproducible launch command and configuration, exact checkpoint/service
  identities, clean shutdown, and an evaluation report that states what was
  and was not demonstrated.
