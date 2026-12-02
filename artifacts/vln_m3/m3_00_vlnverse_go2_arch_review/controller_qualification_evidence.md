# Go2 controller qualification evidence (M3-00-REWORK-01)

Collected read-only on 2026-12-02 from `CornerOfSkyline/vln_benchmark`
(GitHub API + local checkout). No vln_benchmark file was modified; no
simulator was launched; no training/evaluation process was run.

## Identities (never conflated)

| Identity | Evidence | Status |
|---|---|---|
| Historical in-house PPO lineage (runs 3–21) | `PROJECT_STATUS.md` @ main `ef5b5db` — Run 19 latest failure (SHAPING_TRADEOFF); Run-21 designed but paused | NOT VALIDATED / PAUSED |
| **S1 CONTROL endpoint — `go2.velocity_policy` v0.1** | `docs/research/go2_p1_04b_qualification_results.md` @ `49289bc5849228c55f6dab591a570dfcdc228d97` (branch `task/P1-03-go2-velocity-control`), manifest `configs/controllers/go2_velocity_policy_v0_1.json` @ main `ef5b5db` | **`simulation_validated`**; `physical_robot_validated: false` |
| External mature controller — `go2.mature_rl_policy` v0.1 | `docs/research/p1_mature_controller_qualification.md` @ main `ef5b5db` | **A–F FAIL on the yaw axis**; manifest stays `not_validated`; not proposed for promotion |

## S1 qualification record (P1-04B)

Source: `docs/research/go2_p1_04b_qualification_results.md` @
`49289bc5849228c55f6dab591a570dfcdc228d97` (2026-10-12; the file is not in
the `main` tree).

- Verdict: PASS — `qa_passed: true`; first qualification in the P1-03 lineage.
- Launch HEAD: `eb85f9f228034e6ec43c2e62a989d115630a6d4d` (P1-04A readiness review).
- Frozen A–F criteria (all PASS): no falls (`fell_probes: []`); finite policy
  outputs; finite joint targets; correct direction signs; steady-state
  tracking worst normalized error 0.185 vs the frozen 0.30 threshold; zero
  realized ground-geometry violations (`violating_probes: []`); 5 s zero
  hold clean; cadence self-check PASS.
- JIT export parity: max |diff| = 1.192e-06 ≤ 1e-5.
- Qualified envelope (§42): vx ∈ [−0.5, +0.5] m/s, vy ∈ [−0.5, +0.5] m/s,
  yaw_rate ∈ [−0.5, +0.5] rad/s.
- Explicit non-claims in the source: P1-04C production-bridge integration
  (runtime still wires the TEST-ONLY scripted-pose bridge), any P1
  autonomous-navigation run, physical-robot validation.

Manifest facts (`configs/controllers/go2_velocity_policy_v0_1.json` @ main
`ef5b5db`):

- `schema_version 0.1`; `controller_id go2.velocity_policy`;
  `controller_version 0.1`; `control_protocol_version 0.2`.
- `validation_status simulation_validated`; `physical_robot_validated false`.
- `configuration_fingerprint: c8afa8cf335430bbe395eddcd910ac27c05c160a9d9138fc0f013b3ebf591b94`.
- `command.clipping_policy.target: qualified_envelope`; envelope ±0.5 as above.
- `artifact.repo_relative_path: artifacts/controllers/go2_velocity/v0_1/policy/policy.pt`;
  `artifact.sha256: 3a6cc065ee09d762bfa683903251965ba5bc37be59c7f6065731a74481206cf5`;
  TorchScript, input_dim 48, output_dim 12.
- `training.checkpoint_repo_relative: artifacts/controllers/go2_velocity/v0_1/train/20261011_213856/model_1499.pt`;
  `training.checkpoint_sha256: 9ff4699a6a9b2547519f393e297dfeb9f2f054dfecaabc79d2e806cd66c2af5c`.

## Benchmark-side production integration (current state)

The P1-04B doc's "the runtime still wires the TEST-ONLY scripted-pose
bridge" statement is **historical**. At vln_benchmark main `ef5b5db` the
benchmark-side production path is wired and exercised:

- `src/vln_benchmark/product/registry.py:439-480` — loads the committed
  manifest, validates it with `require_qualified=True`, checks the policy
  artifact file existence and SHA-256, and returns a `bridge_factory` that
  constructs `Go2VelocityPolicyBridge(manifest, require_qualified=True)`
  with the full identity block (controller id/version, manifest
  fingerprint, artifact SHA, validation status, qualified envelope).
- `src/vln_benchmark/product/run.py:440-467` — `_build_isaac_runtime(...)`
  calls `controller['bridge_factory']()` and instantiates
  `P1IsaacRuntimeAdapter(bridge)` for the product `run-episode` path.
- `docs/audit/B1_FINAL_ACCEPTANCE.md` rows 3,5–7,10 — row 3 (Isaac P1
  runtime) and row 5 (S1 CONTROL) REAL_ISAAC_VALIDATED; row 6 (classical
  RGB agent dev matrix 4/4 GS/CS/TS, suite `20261021_024749-eda9e0`); row 7
  (Uni-NaVid A0 suite `20261021_030644-3b8061`: 4/4 VALID, TS 0/4); row 10
  (single-episode product entry, seed-2 runs for both agents). All runs are
  development runs (`benchmark_official=false`); nothing is
  OFFICIAL_ELIGIBLE (B2 pre-registration/release process does not exist).

What does **not** follow: Dimos-VLN integration on the Dimos side; official
evaluation; physical-robot validation. Reuse this runtime rather than
rebuilding it.

## Qualification limits to preserve (no promotion)

- The §41 qualification is **single-axis scope** — not a proven
  combined-command or terrain envelope.
- The S1 gait-quality limits stand: weak support share ~0.126–0.142 and
  stance contact-point slip p95 ~0.80 m/s (B1_FINAL_ACCEPTANCE "Known
  limitations" 1).
- No promotion to physical validation; `physical_robot_validated` stays false.

## Runtime verification in the bridge

`src/vln_benchmark/adapters/simulators/isaac/go2_velocity_policy.py`
(`Go2VelocityPolicyBridge`):

- `validate_controller_manifest(..., require_qualified=True)` — only
  `simulation_validated` manifests are admissible; `require_qualified=False`
  is the explicit test-only escape (§41).
- Recomputes the manifest `configuration_fingerprint` and refuses mismatch.
- SHA-256-verifies the policy artifact bytes against `artifact.sha256`
  before loading (§45); the source states the policy is Git-ignored local
  state that must be provisioned.
- Clips commands per-axis to `qualified_envelope` when the manifest's
  `clipping_policy.target` is `qualified_envelope`.

## Local provisioning check (this workstation, 2026-12-02, read-only)

Command: `sha256sum artifacts/controllers/go2_velocity/v0_1/policy/policy.pt`

- Observed: `eff2d30c4854e664c4f4a8b0616fa49a476fc54a8f3e50e92aab6bdb207a5412`
  — this is the **stale Run-15 artifact** (the pre-S1 manifest pinned
  Run-15 `eff2d30c…`), NOT the qualified S1 artifact.
- The qualified checkpoint directory
  `train/20261011_213856/` is **absent** locally.
- Consequence: **S1 weight recovery is the current actual deployment
  blocker** — the local checkout cannot satisfy the bridge's
  `require_qualified` + SHA-256 gates until the exact qualified exported
  artifact (SHA-256 `3a6cc065…`) is provisioned. The original checkpoint
  (`9ff4699a…`) is required only if re-exporting; it is NOT required for
  inference when the exact exported artifact is available.

## Source-documentation inconsistency (flagged, not fixed)

`PROJECT_STATUS.md` @ main `ef5b5db` still contains a "Current blocker"
paragraph claiming the manifest "stays `not_validated`". The
machine-readable manifest and the P1-04B record say `simulation_validated`;
the stale status text is recorded here as a source-project documentation
defect (vln_benchmark is read-only in this task).