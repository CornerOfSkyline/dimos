# M3-06A — Upstream Bug Fix Backport Inventory

Verified from GitHub on 2026-12-22 before branching:

- Fork `main`: `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`
- PR #34: OPEN, unmerged, head unchanged at `d25907cbea5d1d12831f2d5244b04a4b5348e065`
- Task base branch: `task/m3-05-native-vln-integration` @ `d25907cbea5d1d12831f2d5244b04a4b5348e065`
- Upstream `main`: `5774673a2f9c732d4817acfde0ceb274b39dd75d` (API readback)
- Upstream pre-split reference: `3ce01905e9267deae303c0253c09f1e000dbf6b4`
- Common ancestor: `8a5020265b7306b1a191ad31a9aef63b2a655bec` (local ancestor check exit 0)
- Upstream commit metadata/patch readback: `upstream_commits/*.commit.json`; PR state readback: `upstream_prs.json`

Local path mapping used throughout: upstream `dimos/<path>` -> our `dimos/dimos/<path>`.
All six upstream PRs were verified `merged: true` through the GitHub API.

| Item | Upstream PR / commit (full) | Upstream parent | Local classification | Local commit (full) | Local files / adaptation |
|---|---|---|---|---|---|
| A1 | PR #5376 — `6470b77bad4b1b7ad57a236db8b9f23883b39f49` | `a891f8dfccfb7c6325088bb37a377ddf8d97ea3e` | **APPLICABLE** — direct port, path mapped | `b4206dd1cb1260a73d1707bcb5ceaa2abfa0fa3e` | `dimos/dimos/navigation/go2/replanning_a_star/position_tracker.py` (+ new `test_position_tracker.py`). Float32 epoch timestamps have ~128 s granularity; changed both annotation and allocation to float64. Threshold/navigation parameters unchanged. |
| A2 | PR #5589 — `14b7f2cbbc894e2f3be5f3e0529764357a85408d` | `7d74545818268c0971175f91741c2a3d1a364030` | **APPLICABLE** — direct code port, local test context mapped | `383327faef705c947a1a4f9a9f81183eadbc7e55` | `dimos/dimos/agents/skills/navigation.py` (`orientation.to_euler()`); `test_navigation.py` adds 4 yaw round-trip cases (180/90/-90/0 deg). `RobotLocation`/SpatialMemory schema unchanged; no persisted DB migration performed. Old tagged rows storing quaternion components remain semantically wrong and may navigate to incorrect headings; documented as compatibility risk. |
| A3 | PR #5635 — `92e62462ea5282b8049473bc557226a825172562` | `bb17410b125a4a534ecfa61cc26f27b9f4db0ea7` | **APPLICABLE** — direct code port + local deterministic regression test | `7a3291004ce2346479841c348d36cb69b86fbe5c` | `dimos/dimos/agents/agent.py` sets `self._http_client.headers["Connection"] = "close"` after creating `requests.Session`; `dimos/dimos/agents/mcp/test_mcp_client_unit.py` adds a deterministic header + `_mcp_request("tools/list")` path test. No retry added, no authorization/backoff/provider/API-key changes. The real stale-socket race is not reproduced live; test covers the deterministic policy and request path. |
| A4 | PR #5579 — `952431b5f0021a9e26906f5b385a9ddba1779504` | `84b29cc92c5337ca2bc70ad70f11feb9496abfa0` | **APPLICABLE** — test-only direct port | `a49bb3d990bdcbe506e39690cd0b3c2dc484a005` (shared A4/A5 commit) | `dimos/dimos/web/relay_bridge/test_topic_video.py`: pins `topic_video.time.monotonic()` in the shared encoder fan-out test. Runtime untouched. |
| A5 | PR #5687 — `e617da037474276c37d99cd37d812af845187de1` | `93444eed5f9b0a904e0eebd48f9a9845fd6bd082` | **ADAPTATION_REQUIRED** — test-only partial port | `a49bb3d990bdcbe506e39690cd0b3c2dc484a005` (shared A4/A5 commit) | Applied the 2 applicable hunks (`test_pli_from_one_viewer...`, `test_overflowing_peer...`) pinning `monotonic=100.0`. The other 2 hunks modify `test_reconfigure_keeps_the_peer...` and `test_a_reconfigure_the_queued_worker...`, which do not exist locally because this fork's runtime does not contain the upstream reconfigure API; adding that runtime feature is outside the frozen task scope. Runtime frame expiry/video behavior untouched. |
| A6 | PR #5675 — `93444eed5f9b0a904e0eebd48f9a9845fd6bd082` | `8e318dc7ee2ae5d1f6704495ed5b9b5f2895d001` | **APPLICABLE** — test-only direct port | `753053926b5da6c53ff5a88450444c84da7c00f3` | `dimos/dimos/web/relay_bridge/test_topic_relay_e2e.py`: replaces `min(gaps(slow_frames)) >= 0.15` with `min(a + b for a,b in itertools.pairwise(gaps(slow_frames))) >= 0.3`; retains rate bounds, extra-fast-frame check and fast>slow ordering. |

## Commit ordering and attribution

Independent commits in order A1, A2, A3, A4/A5 (shared file, explicitly justified in commit body), A6. Each commit message records upstream PR number, full upstream commit SHA, port type, local reason and tests. Original license headers and comments preserved.

## Phase 1 classifications summary

- APPLICABLE: A1, A2, A3, A4, A6
- ADAPTATION_REQUIRED: A5 (only existing local hunks; missing reconfigure tests are not-applicable local absence)
- ALREADY_PRESENT: none
- NOT_APPLICABLE: A5 reconfigure hunks (local runtime lacks feature; out of scope)
- BLOCKED: none

## Upstream patch evidence

`upstream_commits/A*_*.commit.json` are GitHub API commit readbacks containing full commit SHA, message, parents, changed files and file patches. `upstream_prs.json` records PR state/merged/merge_commit_sha/base/head verification.
