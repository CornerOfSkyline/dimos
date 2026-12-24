# M3-06A-MAIN-INTEGRATION — Integration Diff and Scope

## Frozen identity and Phase 0 preflight

- Repository: `CornerOfSkyline/dimos`
- Issue: #35 (`status:review`, open, labels unchanged)
- PR: #36 (`task/m3-06a-upstream-bugfix-backport`, open, unmerged)
- Original Base: `d25907cbea5d1d12831f2d5244b04a4b5348e065`
- Original PR #36 Starting Head: `ce9d47f81367a69256dcfd887de7f2589bbba764`
- New Frozen Base (`main`): `20ef7e177e1242ff036e9f958f35487ba41b4cdc`
- M3-05 Merge Readback: PASS (`20ef7e17` merge of PR #34; parents
  `634fb48...` and `7520899...`)

Read-only preflight verified before the local merge:

| Check | Observed |
|---|---|
| `git fetch origin main` / `origin/main` / `git ls-remote origin refs/heads/main` | `20ef7e177e1242ff036e9f958f35487ba41b4cdc` |
| GitHub API `refs/heads/main` | `20ef7e177e1242ff036e9f958f35487ba41b4cdc` |
| PR #34 | `merged=true`, `merge_commit_sha=20ef7e177e1242ff036e9f958f35487ba41b4cdc`, base `634fb48...`, head `7520899...` |
| PR #36 | open/unmerged; head `ce9d47f81367a69256dcfd887de7f2589bbba764`; base `d25907cbea5d1d12831f2d5244b04a4b5348e065` |
| Issue #35 | open, `status:review` present, `updated_at=2026-12-22T11:43:00Z`, labels unchanged |
| PR #36 local history | 7 commits from `d25907c` to `ce9d47f` intact: A1 `b4206dd`, A2 `383327f`, A3 `7a32910`, A4/A5 `a49bb3d`, A6 `7530539`, evidence `31c7fcd`, report `ce9d47f` |
| Original M3-06A `MANIFEST.sha256` | `sha256sum -c` all 27 entries OK (log `evidence/original_m3_06a_manifest_phase0.log`) |
| Original M3-06A report binding | `validate_pr_reports.py --pr-head ce9d47f --base d25907c`: STRICT OK; report `head_sha=31c7fcd` is parent of `ce9d47f` |

No exact-baseline mismatch was found.

## Phase 1 local candidate integration

Performed only in an independent temporary worktree
`/tmp/m3_06a_main_candidate` on local candidate branch
`task/m3-06a-main-integration-candidate`; the existing PR #36 worktree/branch
was not checked out or modified. No remote push was performed.

- Merge command (ordinary merge commit, no rebase/squash/cherry-pick):
  `git merge --no-ff 20ef7e177e1242ff036e9f958f35487ba41b4cdc`
- Merge strategy: `ort`; **no conflicts**.
- Integration Commit: `e30770043113aa71b769aa1b34543669f9cc92fc`
- Parents (exact order):
  - Parent 1 (original PR #36 head): `ce9d47f81367a69256dcfd887de7f2589bbba764`
  - Parent 2 (new frozen main): `20ef7e177e1242ff036e9f958f35487ba41b4cdc`
- Merge tree: `10ce8e0e2613b80c0e5c912d89a06933b9a12382`
- Ancestry verified (exit 0):
  - `git merge-base --is-ancestor 20ef7e... HEAD`
  - `git merge-base --is-ancestor ce9d47f... HEAD`
  - `git merge-base --is-ancestor d25907c... HEAD`
- All original seven PR #36 local commits remain ancestors of the merge; no
  history was rewritten and no existing patch was cherry-picked again.

## Diff vs New Frozen Base

`git diff --name-status 20ef7e... e307700...` is **byte-for-byte identical**
(line content, path set, and status) to the original PR #36 delta
`git diff --name-status d25907c... ce9d47f...`:
**36 paths total**, exit 0 in `evidence/scope_diff_check.log`.

| Category | Paths |
|---|---|
| A1 production/test | `dimos/dimos/navigation/go2/replanning_a_star/position_tracker.py`, `.../test_position_tracker.py` |
| A2 production/test | `dimos/dimos/agents/skills/navigation.py`, `.../test_navigation.py` |
| A3 production/test | `dimos/dimos/agents/agent.py`, `dimos/dimos/agents/mcp/test_mcp_client_unit.py` |
| A4/A5 test-only | `dimos/dimos/web/relay_bridge/test_topic_video.py` |
| A6 test-only | `dimos/dimos/web/relay_bridge/test_topic_relay_e2e.py` |
| M3-06A documentation | `docs/engineering/M3_06A_UPSTREAM_BUGFIX_BACKPORT.md` |
| Historical M3-06A evidence/inventory | 27 files under `artifacts/vln_m3/m3_06a_upstream_bugfix_backport/` (report JSON rename recorded separately) |

No other file differs from merged main. In particular, these M3-05 safety paths
are unchanged relative to `20ef7e17` (`evidence/scope_diff_check.log`):
`annotation.py`, `capabilities.py`, `mcp_server.py`, `spec.py`, all
`test_rework_02..05` and `test_stop_preemption.py`, `core/module.py`,
`native_vln/{reference_world,skill,agent_prompt,motion,recovery}.py`,
`experimental/vln_task.py`. No new `pytest.mark.skip`, `skipif`, or `xfail`
marker was introduced. No M3-05 REWORK-01–05 fix was reverted or
redesigned.

## Historical report rename and manifest mapping

The original M3-06A canonical report was renamed content-identically so the new
revalidation report is the single canonical `execution_report.json`:

| Item | Value |
|---|---|
| Historical canonical path | `artifacts/vln_m3/m3_06a_upstream_bugfix_backport/execution_report.json` |
| Original SHA256 (also the entry hash in historical `MANIFEST.sha256`) | `1aa2b3b9398a6917f0fab702cfffeb027a9bd8d533eb66995c366e9f5b7c5149` |
| Content-identical auxiliary path | `artifacts/vln_m3/m3_06a_upstream_bugfix_backport/m3_06a_execution_report.json` |
| Auxiliary SHA256 | `1aa2b3b9398a6917f0fab702cfffeb027a9bd8d533eb66995c366e9f5b7c5149` |
| Historical `MANIFEST.sha256` SHA256 before/after | `cc6b5634dbd6a576a72f08f7b6a68c7d4a26f0fa1e29c75e4c308e7dbac25b90` (unchanged bytes) |
| Original report `head_sha` binding | `31c7fcd0f71392c2d2a1cea6edbd5a6eb28a7751` (unchanged) |

The original manifest's path entry for `execution_report.json` now maps to the
auxiliary path; all 26 other entries continue to pass at their original paths
(`evidence/historical_manifest_after_rename.log`: only the renamed entry is
missing at the old path, content identity YES, historical manifest bytes
unchanged YES). No historical evidence bytes, validator code, or original report
content were modified.

## Phase 5 status

Remote update is **NOT executed**: no push to PR #36 branch, no PR #36 base
change, no Issue #35 label/status mutation, no CI trigger. Those actions await
explicit user authorization per task Phase 5.
