# VLN-M2-02-REWORK-01 执行报告

- **Issue**：#6 — https://github.com/CornerOfSkyline/dimos/issues/6
- **PR**：#7 — https://github.com/CornerOfSkyline/dimos/pull/7
- **Base**：`main @ fe0d98733af70f5b200398ec7487ff91a0177aa2`（PR #5 合并后基线，本地==远程==API 核实）
- **Implementation SHA**：`72eff91bb6755a00fa803eff21d6b4943e95eeff`（round-2 修复）
- **Branch**：`task/vln-m2-02-halt-loop-integration`
- **Execution Status**：REVIEW_READY（round-2 修正完成，等待复审；Scheme A 人工门禁）

## 问题与根因

`RecoverySupervisor.observe()` 在每次动作后（成功或失败）运行，但两个执行循环只在**失败分支**检查 `HALT_AND_REPORT`——COMPLETED 动作触发无进展/时间预算时被忽略，任务继续。附带缺陷：`halt_reason()` 对 EXECUTION_ERROR 误报时间预算；V2 门只查 `recovery_enabled`；`begin_run()` 在首个动作之后才调用（首动作耗时未计入预算）。

## 修复（最小范围）

- **统一消费**：`ActiveVlnSkill._consume_action_outcome()` 单一共享实现（StreamVLN 绑定同一实现）；成功/失败均消费；优先级 取消 > HALT > REOBSERVE > CONTINUE；反馈每动作恰一次；COMPLETED+HALT 仍发一次 Cockpit 终止提示。
- **派发前时间检查**：`_pre_dispatch_halt_check()`——预算耗尽即不再派发下一动作（推理耗时计入）。
- **HALT 原因固化**：`_halt_kind/_halt_detail` 在首次返回 HALT 时冻结（blocked/safety/no_progress/time/execution_error）；`halt_reason()` 只读固化原因；`begin_run()` 重置。
- **时间预算语义**：`begin_run()` 移到首个受监督动作派发**之前**（动作前 odom 锚点，单调时钟从首次动作起算）；新增 `time_budget_exceeded()`。
- **V2 门加严**：必须 `execution_mode == "supervised"` **且** `recovery_enabled`（V0+recovery_enabled 不再创建监督器）。

**未改动**：V0/V1 行为、`_pd_drive`、`tele_cmd_vel`、Costmap 预检、MCP/授权、`VlnTaskRuntime` 状态机、既有 finally 零速释放；V2 默认仍关闭。

## 测试（真实执行，退出码如实）

| 阶段 | 命令 | 结果 |
|---|---|---|
| RED（修复前） | `pytest test_halt_loop_integration.py -q` | **6 failed / 2 passed**（R01/R02 继续执行、R03 时间预算忽略、R04 误报、R05 门过松、E1 批次残留）— `red_tests.log` |
| GREEN | 同上 | **9 passed**（R01–R05 + E1–E4）— `green_tests.log` |
| 专项回归 | `test_recovery_supervisor.py` | **15 passed** — `regression_recovery_supervisor.log` |
| 适配器+双技能 | `test_execution_adapter.py` + `test_active_vln.py` + `test_stream_vln.py` | **60 passed** — `regression_adapter_skills.log` |
| 全量 | `pytest dimos/navigation/experimental/ -q` | **382 passed, 3 deselected**（仓库自身 marker 策略：self_hosted 等环境标记）— `full_navigation_experimental.log` |

测试策略：真实 `RecoverySupervisor`/`VlnExecutionAdapter`/`VlnTaskRuntime`/双 Skill `_run`；仅打桩模型推理（`_chat`/`_post_frame`）与物理运动（`_pd_drive`）。

## 安全与授权边界

无新 MCP 工具/运动端口/`CAP_MOVEMENT` 路径；无自动重试；不绕过安全预检；HALT 后不重启运动；零速与资源释放走既有 finally。

## 未完成事项（如实）

- **仿真 Gate B**：NOT_RUN（本阶段未授权）。
- **真机 Gate C**：NOT_RUN（未授权；V2 默认 OFF）。
- **V2 默认启用**：NO。**Merge**：NOT_AUTHORIZED。
- **PR/CI**：PR 在报告提交后创建；CI run id 与结果见完成回复与 PR handoff。

## SHA

- Base：`fe0d98733af70f5b200398ec7487ff91a0177aa2`
- Implementation：`8e23b14b062c8c9e82296d61b6b0b8c538133623`
- Head（本报告描述）：同上；最终 PR Head 见 handoff（报告提交为单尾证据提交）。


## 修订轮 2（独立评审 7270770758，Reviewed SHA `471afd2`）

| 项 | 修复 | RED |
|---|---|---|
| R1 运行间监督器生命周期 | `_ensure_recovery_run` 在派发前检查之前按 run_id 绑定；`begin_run` 重置 `last_disposition=CONTINUE` | R06 |
| R2 派发前 HALT 的终态反馈 | 冻结原因 + 置 disposition=HALT + 发布一次显式终态反馈（不伪造动作结果） | R07 |
| R3 空应答绕过截止时间 | 两个 skill 的每轮边界与推理后均检查 `_turn_halt_check`；起始点不变（首个受监督动作前） | R08a/R08b |
| R4 取消优先与取消动作反馈 | 动作循环先查 `handle.cancelled`；被取消的执行动作发布其唯一反馈（身份校验） | R09/R09b/R10 |
| R5 报告/PR/CI 同步 | PR #7、`final_pr_head` 字段、CI run 46366129042（agent-check，非运行时套件） | — |

**当前测试**：集成电池 **16 passed**；RecoverySupervisor 15；适配器+双技能 60；
全量 `dimos/navigation/experimental` **390 passed / 3 deselected**（仓库 marker 策略）。
CI（agent-check）不运行这 390 项运行时测试——本轮新 head 的 CI 结果见 handoff。
