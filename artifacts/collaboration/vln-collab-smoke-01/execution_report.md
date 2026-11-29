# VLN-COLLAB-SMOKE-01 执行报告

- **Issue**：#2（https://github.com/CornerOfSkyline/dimos/issues/2）
- **PR**：#3 — https://github.com/CornerOfSkyline/dimos/pull/3
- **Base**：`main @ 4f2a18af05a8888e5ee7325f6fb274b0ed33606b`（PR #1 合并基线）
- **Implementation SHA**：`c6cd7918ae390f1a3eb4d06e6bc2d37178459bf1`
- **Branch**：`task/vln-collab-smoke-01`
- **本地全量测试**：**126 passed / 0 failed**（`rework05_unit_tests_green.log`）
- **CI**：推送后真实运行，见 PR handoff（不预填）
- **Execution Status**：**REVIEW_READY**（修订轮 1 完成，等待 ChatGPT 复审新 head）
- **Gate Mode**：Scheme A 人工门禁（用户授权整改；自动独立门禁按设计 BLOCKED）

## 修订轮 1（技术评审 7257925644，Reviewed SHA `aa539c0`）

- 门禁：Scheme A 人工门禁；用户明确授权整改；评审通过**精确评论 ID**读取，
  绑定校验 local == PR #3 head == reviewed SHA。
- **R1（P1，已修复）**：报告选择器对 Git 发现操作 fail-closed——校验 base 提交；
  `git diff`/`git log`/`git ls-tree` 返回码全部检查（发现失败 = 硬失败，绝不
  当作 `NO REPORT CHANGED`）；changed-but-missing 规范报告在过滤前检测；
  BOUND 模式的含义已明确限定（schema/对象/祖先/当前树中证据存在——不声称
  历史字节级不可变性）。
- **R2（P1，交接已执行）**：无害 fixture 行 + 摘要重算；合法
  `status:review → status:rework → status:review`（真实读回）；自动读取器对
  PR #3 双配置重跑（BLOCKED 保持）；报告更新 PR #3 链接与修订 SHA。
  验收 G 保持 **PARTIAL** 直至 ChatGPT 复审新 head。

### 证据时序（pre-push vs post-push 分离）

- **pre-push（本地）**：`rework06_unit_tests_green.log`（126 passed）、
  `rework06_r1_red.log`（修复前 5 项失败）、`rework06_live_gate_blocked_pr3.log`、
  状态流转读回。
- **post-push（远程）**：新 head 上的 GitHub Actions run（id/结果见 PR #3 的
  EXECUTION HANDOFF 评论，不预填）、PR head 三方读回。

## 门禁模式（Scheme A，人工门禁）

- **自动独立门禁**：按设计保持 **BLOCKED**——共享账号即 PR 作者，读取器拒绝把
  共享账号评论当作独立批准（证据 `rework05_live_gate_blocked.log`：无 allow-list
  → BLOCKED；allow-list 等于 PR 作者 → BLOCKED）。
- **人工门禁**：ChatGPT 技术评审以 GitHub 评论发布；引用**精确评论 ID/URL + 被
  评审的 Head SHA + 用户明确指令**作为整改交接（advisory）。绝不转化为
  ACCEPTED，绝不触发合并。合并需要单独的、基于精确 SHA 的用户授权。

## 本轮的实现变更（最小必要）

1. **D4 CI 集成修复**（已复现→RED→GREEN）：
   - 复现：旧 CI 逻辑把合并后的历史报告（bound `2fd08cb…`）与新 PR head 比对 →
     失败（`rework05_ci_repro.log`）。
   - 新 `validate_pr_reports.py`：**本 PR 改动的报告**严格按实际 PR head 验证；
     **历史报告（未改动）** 按自身记录的 head 做 BOUND 验证，绝不与无关 PR head
     比对；无报告改动的 PR 显式输出 `NO REPORT CHANGED`；PR 删除报告（含范围内
     先加后删）显式失败；规范报告定义为文件名恰为 `execution_report.json`，
     沙盒证据（`smoke_execution_report.json`）显式排除。
   - `validate_report.py`：`bound_mode` + **任务域豁免**（报告提交只能触碰报告文件
     及其自身任务证据目录；他任务证据与 docs/ 不豁免）。
   - workflow 换用选择器；REPORT_SCHEMA.md 同步。
2. **无害真实变更**：`smoke_fixture.txt` + `smoke_fixture.sha256`（测试校验摘要）。

## 验收矩阵

| 项 | 状态 | 说明 |
|---|---|---|
| A 标签/Milestone 增量初始化 | PASS | 26/26 + milestone；二次 dry-run 0 缺失（`rework05_labels_readback.log`） |
| B 唯一 ready → running | PASS | 过渡读回恰一个 status（`rework05_issue_state.log`）；基线 local==origin==API |
| C 独立分支 + 无害变更 + 报告一致 | PASS | fixture+摘要；validator 严格/绑定双模式 |
| D dry-run → 真实 push/PR + 链接 + review 状态 | PASS（提交后读回见 handoff） | submit_task --push --pr --issue 2 |
| E CI 新报告严格、历史报告不误比、Actions 绿 | 本地选择器 PASS；CI 结果见 handoff | `rework05_local_selector_codeHead.log` + Actions |
| F 共享账号自动门禁保持 BLOCKED | PASS | 两种阻断路径均归档 |
| G ChatGPT 评审 + 用户授权整改 + 复审 | **NOT_RUN** | 需真实评审周期（后续轮次） |
| H 无合并、无运行时/M1-02A 变更 | PASS | 改动仅协作脚本/测试/workflow/docs/证据 |

## 证据清单

`README.md`、`smoke_fixture.txt/.sha256`、`rework05_ci_repro.log`、
`rework05_red.log`、`rework05_unit_tests_green.log`、
`rework05_local_selector_codeHead.log`、`rework05_labels_readback.log`、
`rework05_issue_state.log`、`rework05_live_gate_blocked.log`。
