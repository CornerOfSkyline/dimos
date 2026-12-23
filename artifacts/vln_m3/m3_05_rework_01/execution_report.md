# M3-05-REWORK-01 Execution Report

## Identification

- **Task ID:** M3-05-REWORK-01
- **PR:** https://github.com/CornerOfSkyline/dimos/pull/34
- **Review:** https://github.com/CornerOfSkyline/dimos/pull/34#pullrequestreview-6460894541
  (`REWORK_REQUIRED`, merge `NOT_AUTHORIZED`)
- **Repository branch:** `task/m3-05-native-vln-integration`
- **Original task baseline (`base_sha`):** `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- **Rework starting head (reviewed):** `d25907cbea5d1d12831f2d5244b04a4b5348e065`
- **Implementation SHA:** `086f685e927c8c42d168f51acc9e171241baf5f7`
- **Evidence SHA (`head_sha` in JSON):** `8686c8992356ea4c12076005779661669420253f`
- **Final PR head:** the report-binding commit on top of the evidence SHA
  (stated in the handoff; changes only files inside this task evidence dir).
- **Execution status:** REVIEW_READY (independent Gate re-review required)
- **Merge authorization:** NOT AUTHORIZED

All results below come from real local executions on committed code in this
workspace. RED logs were captured on the old code before implementation;
GREEN logs were captured after implementation. No merge, force-push,
rebase, squash, main push, PR #36 operation, real robot, GPU simulator,
model-weight/V2/RLInf change or upstream sync was performed.

## R1–R6 matrix

| ID | Finding | RED result | GREEN result | Independent status |
|---|---|---|---|---|
| R1 | Recovery observation binding | 3 failed, 1 passed | 5 passed | IMPLEMENTED — awaiting review |
| R2 | Explicit stop revocation | 5 failed, 1 passed | 6 passed | IMPLEMENTED — awaiting review |
| R3 | Backend confirmation and truthful dimensions | 4 failed, 1 passed | 5 passed | IMPLEMENTED — awaiting review |
| R4 | Exact holder-token capability release | 4 failed + 1 MCP failed | 5 passed + 1 MCP passed | IMPLEMENTED — awaiting review |
| R5 | Single MCP stop preemption, preserved result | 2 failed, 1 passed | 4 passed | IMPLEMENTED — awaiting review |
| R6 | Fail-closed freshness and actual partial capture | 7 failed, 4 passed | 14 passed | IMPLEMENTED — awaiting review |

Detailed root causes, code changes and test mappings are in
`rework_findings.md`. Architectural trade-offs are in
`design_decisions.md`.

## Regression and integration

| Check | Result | Log |
|---|---|---|
| New rework + MCP stop-preemption tests | 39 passed | `evidence/green/rework_all_new_tests.log` |
| Original frozen M3-05.2 regression | 85 passed | `evidence/regression/original_85_tests.log` |
| Capability/MCP integration (capabilities, MCP server, stop preemption, rework) | 59 passed | `evidence/regression/mcp_capability_integration.log` |
| Real Chromium CDP cockpit, run 1 | 1 passed | `evidence/regression/cdp_run_1.log` |
| Real Chromium CDP cockpit, run 2 | 1 passed | `evidence/regression/cdp_run_2.log` |
| Real Chromium CDP cockpit, run 3 | 1 passed | `evidence/regression/cdp_run_3.log` |
| Ruff on changed Python files | All checks passed | `evidence/static/ruff.log` |
| Mypy on changed production files (scoped) | No issues in 5 files | `evidence/static/mypy.log` |

CDP runs use the real Chromium binary and assert a connected session, a
decoded 64×64 canvas, an `fps` badge and a PNG data URL. Static checks ran
on the committed implementation. Mypy uses `--follow-imports=silent` to
scope diagnostics to the five changed production files; fully following
imports also reports two pre-existing errors in unmodified
`dimos/navigation/experimental/active_vln/skill.py` lines 840 and 1002,
which are outside this rework's scope.

## Design limitation requiring separate approval

R1 implements strict exact observation identity as required. Because
`ReferenceWorld` publishes continuous RGB at roughly 50 Hz and every capture
gets a new `capture_id`, an agent turn-based plan/execute sequence can lose
its observation window between the two RPCs. The continuous stream was not
stopped and the binding was not weakened to pose-only. A controlled
fresh-plan success test keeps the producer active and serializes plan and
execution against one observation snapshot; a separate test shows a real
background capture tick invalidates an existing plan. Any snapshot/pin
mechanism that relaxes or stabilizes this contract needs separate design
approval.

## Safety and scope

- Touched only the native VLN skill/reference world, capability registry/MCP
  token-scoped stop logic, tests and M3-05 architecture/runbook docs.
- No V2/RLInf, M3-06B, upstream sync, real robot, GPU simulator, model
  inference/weights or live sim stack operation.
- PR #36 was not touched, pushed, rebased or retargeted; its protected head
  remains `ce9d47f81367a69256dcfd887de7f2589bbba764`. Any old acceptance
  remains historical to its original Base and does not authorize PR #36
  merge or retarget.
- Live tests ended with no background task left running; all tests are
  offline/CPU fixture tests and the CDP fixture shuts down its browser.
- Evidence manifest: `MANIFEST.sha256`.
- The historical M3-05 report was renamed to
  `artifacts/vln_m3/m3_05_native_vln/m3_05_execution_report.json` (content
  unchanged) to keep one canonical changed `execution_report.json` for the
  PR report gate, matching the existing M3-05.1 auxiliary-report convention.
  This rework report is the canonical PR report.
