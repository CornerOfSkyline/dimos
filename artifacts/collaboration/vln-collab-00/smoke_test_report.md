# VLN-COLLAB-SMOKE-01 — 最小端到端协同验证（沙盒仓库，未触碰真实仓库/机器人）

**执行环境**：/tmp 临时 git 仓库（不修改导航/机器人/任务状态机/感知——任务 §十三）

## 验证步骤与结果（12 项要求逐条）

| # | 要求 | 实际执行 | 结果 |
|---|---|---|---|
| 1 | 创建/读取任务定义 | 沙盒 `SMOKE_TASK.md`（Task ID/Base SHA/验收矩阵）+ `start_task.py --task-id --base-sha --allow-no-issues` | PASS（Issues-disabled 降级路径实测） |
| 2 | 正确读取任务要求 | start_task 校验 base SHA 存在、分支规则 `task/vln-collab-smoke-01` | PASS |
| 3 | 基线校验 | base commit `a41e7fd` 解析验证 | PASS |
| 4 | 创建独立任务分支 | resume 模式（分支已存在正确切换） | PASS |
| 5 | 完成最小文件修改 | `smoke_check.txt`（夹具文件，无 Dimos 代码改动） | PASS |
| 6 | 运行测试 | `python3 -m pytest test_smoke.py -q` → `1 passed`（真实执行，日志 `smoke_pytest.log`） | PASS |
| 7 | 生成执行报告 | `execution_report.json`（schema v1：task_id/base/head/tests/merge_authorized=false） | PASS |
| 8 | 创建 PR | **沙盒跳过**（无远程；真实 PR 属于正式仓库操作，需用户授权） | SKIPPED（如实标注） |
| 9 | 更新任务状态 | 沙盒以报告 commit 落档；正式流靠 Issue 标签（Issues 未启用） | SKIPPED（同上） |
| 10 | 读取评审意见 | `revise_task.py` 解析 fixture（verdict/Head SHA/must-fix×2/suggestion×1）已单测锁定 | PASS（单测路径） |
| 11 | 验证整改流程 | /vln-revise 技能 + revise_task 解析逻辑就绪；真实整改待首次 Gate Review | NOT_RUN（无真实评审输入） |
| 12 | 验证未经授权不能合并 | **关键测试**：伪造 `merge_authorized=true` 后 `--push` → `[BLOCKED] this script never merges`（rc=2） | PASS |

## 结论

- 12 项中 8 项 PASS（含最关键的"未授权不能合并"），2 项 SKIPPED（真实 PR/状态——Issues 禁用所限，非实现缺失），1 项 NOT_RUN（无真实评审输入），1 项 PASS-by-unit（评审解析）。
- 全流程零 force-push、零 merge、零真实仓库元数据修改、零 Dimos 运行功能触碰。
- 证据：`execution_report.json`、`smoke_pytest.log`（本目录内副本；沙盒仓库已清理）。
