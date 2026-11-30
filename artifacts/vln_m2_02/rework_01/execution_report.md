# VLN-M2-02-REWORK-01 执行报告

- **Issue**：#6 — https://github.com/CornerOfSkyline/dimos/issues/6
- **PR**：#7 — https://github.com/CornerOfSkyline/dimos/pull/7
- **Branch**：`task/vln-m2-02-halt-loop-integration`
- **Base SHA**：`fe0d98733af70f5b200398ec7487ff91a0177aa2`（main @ PR #5 合并后；本地==远程==API 核实）
- **Implementation SHA**：`6391090c691065760c5c2d78fd663f2dc04ff0a3`（round-3 修复；最后一个真实代码提交）
- **Reviewed Code SHA**：`ac837dca37b77696ca772cf743b4410208c9be63`（round-3 独立评审 7271575431 绑定的 head）
- **最终 PR Head**：**本报告提交无法包含自身 SHA**（自引用）。推送后经 `git ls-remote` + GitHub PR API 三方核读，记录在 PR #7 的 round-3 EXECUTION HANDOFF。
- **Execution Status**：REVIEW_READY（round-3 修正完成，等待新 head 复审；Scheme A 人工门禁）

## SHA 语义（严格区分）

| 字段 | 值 | 含义 |
|---|---|---|
| `base_sha` | `fe0d98733af70f5b200398ec7487ff91a0177aa2` | 任务基线（main @ PR #5 合并后） |
| `implementation_sha` | `6391090c691065760c5c2d78fd663f2dc04ff0a3` | 最后一个真实代码提交（round-3 修复） |
| `head_sha`（报告字段） | 同上 | 本报告描述的实现/证据头；尾部报告提交按 schema 豁免 |
| `reviewed_code_sha` | `ac837dca37b77696ca772cf743b4410208c9be63` | 本轮评审绑定的 head（round 2 的最终 head） |
| 最终 PR Head | 推送后读取 | 见 round-3 EXECUTION HANDOFF（三方核读） |

## 问题与根因

`RecoverySupervisor.observe()` 在每次动作后（成功或失败）运行，但两个执行循环最初只在**失败分支**检查 `HALT_AND_REPORT`——COMPLETED 动作触发无进展/时间预算时被忽略，任务继续。附带缺陷：`halt_reason()` 对 EXECUTION_ERROR 误报时间预算；V2 门只查 `recovery_enabled`；`begin_run()` 在首个动作之后才调用（首动作耗时未计入预算）。

## 修复（三轮，均为最小范围）

**Round 1（闭环）**
- 统一消费：`ActiveVlnSkill._consume_action_outcome()` 单一共享实现（StreamVLN 绑定同一实现）；成功/失败均消费；优先级 取消 > HALT > REOBSERVE > CONTINUE；反馈每动作恰一次。
- 派发前时间检查 `_pre_dispatch_halt_check()`；HALT 原因固化（`_halt_kind/_halt_detail`）；`time_budget_exceeded()`；V2 门加严（`supervised` **且** `recovery_enabled`）。

**Round 2（生命周期/反馈/截止时间/取消）**
- `_ensure_recovery_run()` 按 run_id 在派发前绑定；`begin_run()` 重置 `last_disposition`。
- 派发前 HALT 发布一次显式终态反馈；`_turn_halt_check()` 覆盖每轮边界与推理后（空应答不能绕过截止时间）。
- 动作循环先判取消（优先于策略 STOP）；被取消的执行动作发布其唯一、经身份校验的反馈。

**Round 3（评审 7271575431）**
- **R6**：`VlnTaskRuntime._finish()` 在与 `request_cancel()` **同一把锁**内仲裁终态——提交时取消事件已置位则以 `CANCELLED / USER_CANCELLED` 落账（截止时间 HALT 不能再覆盖用户取消）；已提交终态不可被后续取消改写（first-writer-wins）。不依赖循环里多加一次 `if`。
- **R7**：`_action_result_is(handle, turn_id, action_index)` 纳入 `run_id`；`_ensure_recovery_run()` 绑定新 run 时清空缓存结果——旧 run 的结果（相同 turn/action 序号）不得写入新 run 的 `last_feedback`。StreamVLN 的取消动作反馈由 R16 覆盖（其独立发布绑定）。
- **R8**：报告字段语义重排（base / implementation / reviewed / CI run+job / 最终 PR Head 推送后读取）；记录本轮真实 RED/GREEN 与 CI 范围。

**未改动**：V0/V1 行为与默认值、`_pd_drive`、`tele_cmd_vel`、Costmap 预检、MCP/授权、`RecoverySupervisor` 算法、既有 finally 零速释放；V2 默认仍关闭。

## 测试（真实执行，退出码如实）

| 阶段 | 命令 | 结果 |
|---|---|---|
| RED round 1 | `pytest test_halt_loop_integration.py -q` | **6 failed / 2 passed** — `red_tests.log` |
| RED round 2 | 同上 | **7 failed** — `rework_01_red_round2.log` |
| RED round 3 | 同上 | **5 failed**（R11/R12/R13/R14/R15；R13b/R16 为守卫，修复前即通过）— `rework_01_red_round3.log` |
| GREEN（round 3 后） | 同上 | **23 passed** — `rework_01_green_round3.log` |
| 专项回归 | `test_recovery_supervisor.py` | **15 passed** — `regression_recovery_supervisor_round3.log` |
| 适配器+双技能 | `test_execution_adapter.py` + `active_vln/test_active_vln.py` + `stream_vln/test_stream_vln.py` | **60 passed** — `regression_adapter_skills_round3.log` |
| 全量 | `pytest dimos/navigation/experimental/ -q` | **397 passed, 3 deselected** — `full_navigation_experimental_round3.log` |

测试策略：真实 `RecoverySupervisor`/`VlnExecutionAdapter`/`VlnTaskRuntime`/双 Skill `_run`；仅打桩模型推理（`_chat`/`_post_frame`）与物理运动（`_pd_drive`）；R6 的取消注入通过确定性同步（在真实监督器的预算判定点调用 `request_cancel()`），不使用随机 sleep。

## CI（范围严格区分）

| Head | Run / Job | 结果 | 范围 |
|---|---|---|---|
| `ac837dc`（round-2 head） | [46369441846](https://github.com/CornerOfSkyline/dimos/actions/runs/46369441846) / 141682616272 | SUCCESS | 126 个协作测试 + 模板 + PR 严格报告校验 + 历史 bound 校验 + 文档存在性；**不运行** 397 项 VLN 运行时测试 |
| `471afd2`（round-1 head，历史） | 46366129042 / 141672146843 | SUCCESS | 同上范围 |
| **本轮最终 head** | 推送后触发 | **报告时 NOT_RUN** | 结果与范围在 round-3 EXECUTION HANDOFF 中经 Actions API 核读记录 |

本地 397 项运行时测试是**本地证据**，不是 CI 结果；CI 不运行它们。

## 安全与授权边界

无新 MCP 工具/运动端口/`CAP_MOVEMENT` 路径；无自动重试；不绕过安全预检；HALT/取消后不重启运动；零速与资源释放走既有 finally。

## 未完成事项（如实）

- **仿真 Gate B**：NOT_RUN（本阶段未授权）。
- **真机 Gate C**：NOT_RUN（未授权；V2 默认 OFF）。
- **V2 默认启用**：NO。**Merge**：NOT_AUTHORIZED。未宣布 GATE_ACCEPTED（结论属于独立复审方）。

## 修订历史

| 轮次 | 评审 | Reviewed head | 修复提交 | 项目 |
|---|---|---|---|---|
| 2 | 7270770758 | `471afd2` | `72eff91` | R1 监督器生命周期、R2 终态反馈、R3 截止时间覆盖、R4 取消优先、R5 报告同步 |
| 3 | 7271575431 | `ac837dc` | `6391090` | R6 终态提交取消仲裁、R7 反馈身份 run 归属、R8 报告/证据同步 |