# M3-06A EXECUTION REPORT (artifact summary)

Full report: `docs/engineering/M3_06A_UPSTREAM_BUGFIX_BACKPORT.md`
Machine report: `execution_report.json`
Inventory: `backport_inventory.md`

- Task ID: `M3-06A-UPSTREAM-BUGFIX-BACKPORT` (Issue #35)
- Base: `task/m3-05-native-vln-integration` @ `d25907cbea5d1d12831f2d5244b04a4b5348e065`
- Branch: `task/m3-06a-upstream-bugfix-backport`
- Last code/test implementation SHA: `753053926b5da6c53ff5a88450444c84da7c00f3`
- Status: `REVIEW_READY`, merge `NOT_AUTHORIZED`

## Backports

| Item | Upstream PR / commit | Classification | Local commit |
|---|---|---|---|
| A1 | #5376 `6470b77bad4b1b7ad57a236db8b9f23883b39f49` | APPLICABLE direct | `b4206dd1cb1260a73d1707bcb5ceaa2abfa0fa3e` |
| A2 | #5589 `14b7f2cbbc894e2f3be5f3e0529764357a85408d` | APPLICABLE direct | `383327faef705c947a1a4f9a9f81183eadbc7e55` |
| A3 | #5635 `92e62462ea5282b8049473bc557226a825172562` | APPLICABLE direct code + test | `7a3291004ce2346479841c348d36cb69b86fbe5c` |
| A4 | #5579 `952431b5f0021a9e26906f5b385a9ddba1779504` | APPLICABLE test-only | `a49bb3d990bdcbe506e39690cd0b3c2dc484a005` |
| A5 | #5687 `e617da037474276c37d99cd37d812af845187de1` | ADAPTATION_REQUIRED test-only partial | `a49bb3d990bdcbe506e39690cd0b3c2dc484a005` |
| A6 | #5675 `93444eed5f9b0a904e0eebd48f9a9845fd6bd082` | APPLICABLE test-only | `753053926b5da6c53ff5a88450444c84da7c00f3` |

## Tests

- RED/GREEN: A1 RED 1 failed -> GREEN 1 passed; A2 RED 4 failed -> GREEN 4 passed; A3 RED 1 failed -> GREEN 20 passed.
- A4/A5 selected 3 tests passed 3x; full `test_topic_video.py` 17 passed.
- A6 selected direct-rate test passed 5x.
- Exact M3-05.2 regression command: **85 passed**.
- M3-05.2 + new tests: **110 passed**.
- Capabilities: 11 passed. Mypy: clean. Ruff: changed files clean except 2 pre-existing RUF001 in agent.py verified identical at baseline.
- LCM-environment failures in full `test_navigation.py`: 3 pre-existing (no multicast), listed separately.

## Risks

- Old SpatialMemory tagged locations with quaternion-component rotations are not migrated; may need re-tag/migration.
- A3 race not live-reproduced; deterministic policy/request-path test only.
- A5 reconfigure test hunks omitted because local runtime lacks that API (out of scope).
- No upstream full sync, multi-package migration, inference, GPU sim, robot, V2, RLInf, PR #34 modification or merge.
