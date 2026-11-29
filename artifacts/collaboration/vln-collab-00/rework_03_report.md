# VLN-COLLAB-00-REWORK-03 整改报告

- **整改依据**：PR #1 comment 7256050140（ChatGPT 独立复审，Reviewed Head SHA
  `3af1baa9dfb3b816a9fc2ee060efce76119764bd`，Verdict REWORK_REQUIRED）
- **Implementation commit**：`79ec3a32beec0e640c79d4be7c692371d44e698d`
- **最终 PR Head**：推送后三方验证，见完成回复（不预填）
- **本地全量测试**：**101 passed / 0 failed**（`rework03_unit_tests_green.log`）
- **CI**：推送后真实运行，run id 见完成回复

## 修复前状态检查

- `git fetch origin`；HEAD == 远程 == PR head == `3af1baa`（无他人推进分支）
- 工作区干净（仅用户备份目录未跟踪）
- 评审正文已读取（附录 A 为完整 must-fix 清单），五项缺陷全部定位到具体函数

## 逐项整改（RED → GREEN）

RED 电池 `test_rework03.py` 共 29 项，其中修复前 **21 项真实失败**
（`rework03_red.log` 保留完整失败信息），全部缺陷签名与评审描述一致：

### R4-1 (P0) 评审通道部分失败必须整体阻断

- 修复前缺陷：`collect_trusted_records` 把成功通道的记录与失败通道的错误
  一并返回，`main_with_args` 仅在 trusted 为空时才看 errors——A 通道成功 +
  B 通道失败时仍采用 A 的旧评审（fail-open）。
- 修复：`AUTHORITATIVE_CHANNELS` 显式定义权威通道集（issue 会话评论、PR
  会话评论、PR review 提交）；**任一必需通道失败 → 整体 BLOCKED rc=2**，
  错误分类（network/auth/not-found/unknown/payload）并保留原文；空数据
  （"all channels EMPTY"）与"有记录但无可信评审"分开报告；行内代码评论
  （`pulls/{pr}/comments`）仅作参考读取（标注 non-authoritative），**永不**
  进入可信评审集合。
- 测试：`test_partial_channel_failure_blocks_even_with_trusted_record`
  （A 成功+B 失败+ A 已有可信评审 → BLOCKED，错误原文保留）、
  `test_all_channels_ok_single_trusted_review_reads`、
  `test_newest_review_by_timestamp_selected`、`test_stale_review_blocks`、
  `test_all_channels_empty_is_distinct_from_failure`。

### R3 (P1) 多状态标签的非法回退

- 修复前缺陷：`[status:running, status:review]` + target `status:running`
  走收敛分支删除 review 标签，绕过 review→running 的非法转换。
- 修复：多 status 标签 → 直接拒绝（"ambiguous state; manual reconciliation
  is required"），零变更；幂等 no-op 仅当**唯一**状态 == 目标；单一状态才
  做边表校验。
- 测试：`test_multi_status_labels_block_not_converge`（断言 labels 未变、
  零 mutation）、`test_multi_status_blocks_even_for_legal_edge`、
  `test_review_to_running_cannot_be_achieved_via_cleanup`、
  `test_single_status_exact_noop`（零 mutation）、
  `test_single_status_legal_edge_applies`（恰 1 DELETE + 1 POST）。
- 旧 REWORK-02 测试 `test_transition_fast_path_enforces_single_label`（评审
  指出它把回退行为固化了）已按新语义改写为
  `test_transition_multi_status_blocked_not_converged`。

### R5 (P0) SHA 语义与 CI 严格验证

- 修复前缺陷：报告把 `f3ea8e7`（纯报告提交）当作 implementation_sha；
  validator 只查格式不查对象/祖先；豁免覆盖整个 `docs/`、`artifacts/`；
  artifacts 字段非必填、报告文件本身不校验。
- 修复（`validate_report.py` 重写 + `submit_task.py` 共享谓词）：
  - 三个 SHA 必须解析为真实 commit 对象；`base ≤ implementation ≤ head_sha`
    祖先链验证；对象不存在 → `not a commit in this repository`。
  - **implementation_sha 不得是纯报告提交**：其 diff 必须含至少一个非证据
    路径（`test_validator_rejects_report_only_implementation`）。
  - 豁免收窄为 `artifacts/collaboration/vln-collab-00/`（或提交的报告文件
    本身）：`test_validator_exemption_rejects_docs_change`（trailing 提交改
    `docs/engineering/ACCEPTANCE.md` → 拒绝）；
    `test_submit_rejects_docs_trailing_commit_under_exemption`（submit 侧同
    拒绝）。
  - `artifacts` 必填、非空、逐项在树中、glob 必须命中 ≥1；
    报告文件本身必须在树中（`test_validator_requires_artifacts_field` /
    `_nonempty` / `_requires_report_file_committed`）。
  - CI 以真实 PR head（`--pr-head`）校验 head 一致性（`_pr_head_mismatch`）。
- 本报告执行时：implementation_sha = `79ec3a3…`（真实代码提交）、head_sha =
  同上、基线 `4f14879…`；最终报告提交只触碰 `artifacts/collaboration/
  vln-collab-00/` 下的文件（收窄豁免）。
- `docs/engineering/REPORT_SCHEMA.md` 已更新三 SHA 语义与收窄豁免（属实质
  文档修改，因此进入**代码提交**而非报告提交）。

### R2 (P1) 无标签 Issue 被放行

- 修复前缺陷：`if labels and not ready` 在空标签时短路。
- 修复：必须显式存在 `status:ready`（空标签 → BLOCKED）；多个 status 标签
  → BLOCKED；`labels` 非列表/元素非对象 → **FAIL（payload anomaly）**，与
  "Issues disabled" 和 API 失败明确区分。
- 测试：`test_issue_with_no_labels_blocks`、`_without_ready_label_blocks`、
  `_multiple_status_labels_blocks`、`_labels_payload_anomaly_fails`、
  `_with_ready_label_proceeds`。

### R4 (P1) 评审身份 allow-list

- 修复前缺陷：OWNER/COLLABORATOR/MEMBER 关联即可进入可信集合。
- 修复：`--trusted-reviewer LOGIN`（可重复/逗号分隔）构成明确 allow-list；
  **未配置 allow-list → BLOCKED**（附配置说明）；关联身份不再单独构成信任；
  行内代码评论即使含 SHA/Verdict 也不构成 Gate Review。
- 测试：`test_no_allowlist_configured_blocks`、`_reviewer_not_in_allowlist_rejected`、
  `_allowlist_accepts_multiple_logins`、`_inline_code_comment_is_not_a_gate_review`。
- live 证据：`rework03_live_no_allowlist.log`（BLOCKED rc=2）；
  `rework03_live_six_findings.log`（显式 allow-list → 六条 findings 全提取）。
  **allow-list 值 `CornerOfSkyline` 来自 GitHub API 观测的评审作者，需用户
  确认后方为正式配置**——在此之前生产 Gate 保持 BLOCKED。

### R7 (P1) 证据一致性

- `rework02_unit_tests_green.log` 记录 71，而最终 CI 日志为 72——真实原因：
  该绿日志写于最后一个测试加入之前；最终状态（72）以 CI 日志为准。
  `rework_02_report.md` 文末已加更正注记；`execution_report.json/md` 已重写
  为唯一当前状态（101 项），历史结果单独标注。
- REWORK-02 最终 CI（run 46262663488 / job 141345609656，success，72 passed）
  现已如实记录（此前误记为 NOT_RUN）。
- 六条 findings 的 live 输出已重新抓取归档（见上）。

## 测试与证据清单

| 文件 | 内容 |
|---|---|
| `rework03_red.log` | 修复前 21 项真实失败（含缺陷签名） |
| `rework03_unit_tests_green.log` | 全量 101 passed / 0 failed |
| `rework03_live_no_allowlist.log` | 真实 PR 读取，无 allow-list → BLOCKED |
| `rework03_live_six_findings.log` | 真实 PR 读取，六条 findings，rc=0 |
| `execution_report.json` | 当前状态（schema v1，真实 SHA，101 测试） |
| `execution_report.md` | 当前状态 + 明确标注的历史节 |

## 未完成事项（如实）

1. reviewer allow-list 账号需用户确认（未确认前 Gate 保持 BLOCKED 设计）；
2. 远程标签初始化、Smoke Issue、live 生命周期——未授权，未执行（NOT_RUN）；
3. Windows 实测——NOT_RUN（部署目标 Ubuntu）；
4. 本轮 CI run id 与最终 PR Head 见完成回复（推送后真实读取，不预填）。

## 约束遵守

原分支续开发；无 force-push（快进推送）；未合并 main；未改动 DimOS 运行时
模块（改动仅限 `scripts/collaboration/`、`docs/engineering/REPORT_SCHEMA.md`、
`artifacts/collaboration/vln-collab-00/`）；未处理 M1-02A；未宣布
GATE_ACCEPTED；未执行任何未授权的远程业务写操作。
