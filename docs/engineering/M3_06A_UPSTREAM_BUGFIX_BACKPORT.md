# M3-06A — Upstream Bug Fix Backport

- **Task ID**: `M3-06A-UPSTREAM-BUGFIX-BACKPORT` (Issue #35)
- **Branch**: `task/m3-06a-upstream-bugfix-backport`
- **Base**: `task/m3-05-native-vln-integration` @ `d25907cbea5d1d12831f2d5244b04a4b5348e065` (PR #34 open/unmerged, head unchanged at task start)
- **Fork main**: `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- **Upstream main verified**: `5774673a2f9c732d4817acfde0ceb274b39dd75d`
- **Upstream pre-split reference**: `3ce01905e9267deae303c0253c09f1e000dbf6b4`
- **Common ancestor (local ancestor check PASS)**: `8a5020265b7306b1a191ad31a9aef63b2a655bec`
- **Last code/test implementation SHA**: `753053926b5da6c53ff5a88450444c84da7c00f3` (A6 test commit)
- **Execution Status**: **REVIEW_READY**
- **Merge Authorization**: **NOT_AUTHORIZED**

This is a selective backport of six merged low-risk upstream fixes; no whole upstream merge/rebase, no Python multi-package refactor, no runtime architecture change.

## 1. Phase 0/1 verification and backport inventory

All six upstream PRs were verified closed/merged through the GitHub API and their
exact commit metadata, parent SHAs, changed files and patches were saved in
`artifacts/vln_m3/m3_06a_upstream_bugfix_backport/upstream_commits/`; PR state
readback is in `upstream_prs.json`. Detailed file-level mapping is in
`artifacts/vln_m3/m3_06a_upstream_bugfix_backport/backport_inventory.md`.

| Item | Upstream PR / commit | Classification | Local commit | Adaptation |
|---|---|---|---|---|
| A1 | #5376 — `6470b77bad4b1b7ad57a236db8b9f23883b39f49` | APPLICABLE (direct) | `b4206dd1cb1260a73d1707bcb5ceaa2abfa0fa3e` | `position_tracker.py` float32->float64 timestamps; added upstream test. Thresholds/params unchanged. |
| A2 | #5589 — `14b7f2cbbc894e2f3be5f3e0529764357a85408d` | APPLICABLE (direct) | `383327faef705c947a1a4f9a9f81183eadbc7e55` | `navigation.py` stores `orientation.to_euler()`; added 4 yaw round-trip tests. SpatialMemory/RobotLocation schema unchanged; no persisted DB migration. |
| A3 | #5635 — `92e62462ea5282b8049473bc557226a825172562` | APPLICABLE (direct code + local regression test) | `7a3291004ce2346479841c348d36cb69b86fbe5c` | `agent.py` sets HTTP `Connection: close`; deterministic test verifies header and `_mcp_request` path. No retry/authorization/provider/API-key changes. |
| A4 | #5579 — `952431b5f0021a9e26906f5b385a9ddba1779504` | APPLICABLE (test-only) | `a49bb3d990bdcbe506e39690cd0b3c2dc484a005` | `test_topic_video.py` pins `topic_video.time.monotonic()` in shared encoder fan-out test. |
| A5 | #5687 — `e617da037474276c37d99cd37d812af845187de1` | ADAPTATION_REQUIRED (test-only partial) | `a49bb3d990bdcbe506e39690cd0b3c2dc484a005` | Applied existing pli/overflowing test hunks; 2 reconfigure-test hunks are not applicable because local runtime lacks upstream reconfigure API (out of frozen scope). Runtime unchanged. |
| A6 | #5675 — `93444eed5f9b0a904e0eebd48f9a9845fd6bd082` | APPLICABLE (test-only) | `753053926b5da6c53ff5a88450444c84da7c00f3` | `test_topic_relay_e2e.py` replaces minimum single slow-gap assertion with consecutive-two-gap `>= 0.3`; keeps rate/extra-frame/order assertions. |

A4 and A5 share one commit because both modify the same test file; the commit
body explicitly records both upstream PRs/commits and the missing reconfigure
hunks. All ports preserve original license headers and include upstream
attribution in commit messages.

## 2. Dedicated RED/GREEN tests

| Item | RED (old implementation) | GREEN (after fix) | Logs |
|---|---|---|---|
| A1 | 1 failed (`is_stuck()` false because float32 rounded epoch timestamps) | 1 passed | `evidence/red_a1_position_tracker.log`, `evidence/green_a1_position_tracker.log` |
| A2 | 4 failed (180/90/-90/0 deg heading round-trip) | 4 passed | `evidence/red_a2_tag_location_heading.log`, `evidence/green_a2_tag_location_heading.log` |
| A3 | 1 failed (session header was `keep-alive`, expected `close`) | 20 passed in `test_mcp_client_unit.py` | `evidence/red_a3_mcp_keepalive.log`, `evidence/green_a3_mcp_keepalive.log` |
| A4/A5 | N/A (test-stability ports; pre-existing tests passed, clock fixed) | selected 3 tests passed 3/3 repeats; full file 17 passed | `evidence/video_a4_a5_topic_video_selected.log`, `evidence/video_topic_video_full.log` |
| A6 | N/A (test-stability port; pre-existing test passed, criterion adapted) | selected test passed 5/5 repeats | `evidence/video_a6_rate_test_repeated.log` |

A3 limits: the real intermittent TCP `ConnectionResetError` was not reproduced
live; the deterministic test verifies the connection-close policy and existing
MCP request path. A2 full `test_navigation.py` has 3 pre-existing
LCM-environment failures (sandbox has no UDP multicast) reported separately in
`evidence/a2_navigation_full_suite_lcm_env.log`; the 4 new yaw cases pass.

## 3. Full regression and quality gates

| Check | Result | Log |
|---|---|---|
| Exact M3-05.2 formal command from PR #34 report (85 baseline) | **85 passed** | `evidence/full_regression_m3_05_2_exact.log` |
| M3-05.2 suite + A1/A2/A3 new tests | **110 passed** | `evidence/full_regression_m3_05_2_plus_m3_06a.log` |
| Capability registry CAP_MOVEMENT tests | **11 passed** | `evidence/capabilities_tests.log` |
| Ruff changed files (all except agent.py) | **PASS** | `evidence/ruff.log` |
| Ruff agent.py current vs baseline | 2 pre-existing RUF001 (fullwidth punctuation at line ~1097); identical on baseline d25907c, not introduced by this task | `evidence/ruff.log` |
| Mypy changed production files (`position_tracker.py`, `navigation.py`, `agent.py`) | **Success: no issues found** | `evidence/mypy.log` |
| Scope/safety invariant script | **PASS** (all paths allowed; VLN/reference/blueprint files unchanged; no skip/xfail added) | `evidence/scope_compliance.log` |
| `validate_pr_reports.py --pr-head <PR head> --base d25907c` | **PASS** (run before final PR handoff) | recorded in PR handoff |
| GitHub CI `agent-check` | reported in PR handoff on exact final head | PR check run |

## 4. Safety and behavior invariance

- `ReferenceWorld` (`native_vln/reference_world.py`), `NativeVlnSkill`
  (`native_vln/skill.py`), recovery plan binding/expiry/one-shot logic,
  `planner_pd` interface, default `activevln`/`streamvln` blueprint selection,
  and MovementManager remain unchanged (diff scope verified).
- No `physical_success=true`, stop/motion-release claim changes, model/provider
  config changes, authorization/message-lifecycle changes, motion-permission
  bypass, new inference, GPU simulation, robot access, V2, or RLInf.
- No runtime video logic changed; A4–A6 are test-only.

## 5. Scope compliance

Changed non-evidence files are exactly the 8 allowed paths listed in the diff;
all other changes are under
`artifacts/vln_m3/m3_06a_upstream_bugfix_backport/` and this report.
No tests deleted, no new skip/xfail, no upstream merge/rebase, no PR #34
modification, no branch deletion or force push, no main direct push.
Forbidden upstream PRs (#5531, #5418, #5985) were not ported.

## 6. Remaining risks / blockers

1. **A2 compatibility risk**: existing persisted SpatialMemory tagged locations
   created before this fix may contain raw quaternion components in the
   `rotation` fields. New code interprets `rotation` as Euler radians; old tags
   are not automatically migrated (per task constraint) and may produce wrong
   headings until re-tagged or separately migrated.
2. **A3 reproduction limit**: the stale keep-alive socket reset is intermittent;
   deterministic session-policy/request tests cover the fix without claiming a
   live connection-reset reproduction.
3. **A5 partial adaptation**: upstream reconfigure test hunks are omitted
   because local runtime lacks the reconfigure API; no runtime feature was
   invented. Existing local pli/overflowing tests received the clock-pinning
   fix.
4. **Pre-existing environmental issues**: three LCM tests in
   `test_navigation.py` fail in this sandbox due missing multicast; two
   pre-existing RUF001 warnings in `agent.py` remain outside this task scope.
5. No full upstream sync or Python multi-package migration was attempted.

## 7. Evidence

- `artifacts/vln_m3/m3_06a_upstream_bugfix_backport/backport_inventory.md`
- `artifacts/vln_m3/m3_06a_upstream_bugfix_backport/upstream_prs.json`
- `artifacts/vln_m3/m3_06a_upstream_bugfix_backport/upstream_commits/`
- `artifacts/vln_m3/m3_06a_upstream_bugfix_backport/evidence/`
- `artifacts/vln_m3/m3_06a_upstream_bugfix_backport/execution_report.json`
- `artifacts/vln_m3/m3_06a_upstream_bugfix_backport/MANIFEST.sha256`

## 8. Declarations

No real robot connection/motion; no new model inference; no model weight
changes; no GPU physics simulation; no Isaac runtime changes; no training/PPO;
no V2; no RLInf; no PR merge. PR #34 was not modified; this task branch is
based on its exact head and the new PR targets
`task/m3-05-native-vln-integration`.
