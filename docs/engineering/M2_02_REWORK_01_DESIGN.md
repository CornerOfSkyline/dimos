# M2-02-REWORK-01 设计：执行闭环修复（RecoverySupervisor 处置消费）

- **Task ID**: VLN-M2-02-REWORK-01 · **Baseline**: `main @ fe0d98733af70f5b200398ec7487ff91a0177aa2` (PR #5 merged)
- **性质**: 运行时集成缺陷修复（不重新设计适配器/恢复策略；只保证既有处置建议被真实执行链路消费）
- **当前阶段**: **DESIGN（本文件）** — 仅授权技术方案制定。代码修改、仿真运行、真机运动均**未执行**（设计证据为只读代码核查，见 `artifacts/m2_02_rework_01/design_evidence.log`）。
- **P0 核心验收**: 不允许出现 `RecoverySupervisor` 已返回 `HALT_AND_REPORT`、而任务仍继续执行下一动作的情况。

## 1. 设计前提核查（基线 fe0d987 逐条验证）

| # | 设计断言 | 基线证据（文件:行） | 结论 |
|---|---|---|---|
| 1 | 成功动作分支遗漏 HALT 检查 | `HALT_AND_REPORT` 仅在两处失败分支被检查：`active_vln/skill.py:624`、`stream_vln/skill.py:407`（均位于 `if not self._run_action(...)` / `if not self._execute(...)` 内）；成功分支只发布反馈 | **证实** |
| 2 | `observe()` 在成功与失败动作后都会运行 | `_execute_via_adapter` 在 `adapter.execute` 后无条件 `sup.last_disposition = sup.observe(result, result.end_pose)`（`active_vln/skill.py:799-805`） | **证实** |
| 3 | 时间预算可对 COMPLETED 动作为 HALT | `observe` 在状态分支之后统一做预算判定（blocked/safety/no_progress/**time**，`vln_execution_adapter.py:616-640`），与动作状态无关 | **证实** |
| 4 | 成功分支不消费处置 → 闭环断裂 | 设计 2.2 的时序在代码上成立；COMPLETED+HALT 后循环继续下一动作 | **证实（P0）** |
| 5 | `halt_reason()` 缺省误报时间预算 | 无预算命中时固定返回 `"recovery time budget …s exhausted"`（`vln_execution_adapter.py:644-650`）；`EXECUTION_ERROR` 直接 HALT（`:571-573`）且无计数器 → 误报 | **证实（问题 A）** |
| 6 | `_recovery_supervisor()` 启用条件不严 | 实现**只检查** `recovery_enabled`（`active_vln/skill.py:682`），而 docstring 声称需 `supervised AND recovery_enabled` → `legacy + recovery_enabled=True` 也会创建监督器并把 V0 反馈桥置为可用 | **证实（问题 B）** |
| 7 | `begin_run` 在首个动作完成后才调用 | `sup.begin_run(result.start_pose)` 位于 `adapter.execute` **之后**（`active_vln/skill.py:801`），`RecoverySupervisor.begin_run` 置 `_run_started_monotonic = time.monotonic()`（`:527-531`）→ 首个动作耗时未计入预算（锚点 `start_pose` 本身是动作前位姿，正确） | **证实** |
| 8 | 停止优先级：取消最高 | `observe` 首判 `result.cancelled → Disposition.CANCELLED`（`:555-557`）；`_execute_via_adapter` 将 CANCELLED 反射回 `result.cancelled`（`active_vln/skill.py:806-807`） | 现有基础，保留并纳入统一消费 |
| 9 | 共享实现模式可承载统一逻辑 | `stream_vln/skill.py:494-500` 已把 `_execute_via_adapter/_adapter_costmap/_recovery_supervisor` 绑定到 ActiveVlnSkill 方法（"one adapter, both policies"） | 复用该模式绑定新的统一消费方法，防止双 Skill 漂移 |

## 2. 设计决策（相对用户设计的落地细化）

D1. **统一动作结果消费（共享方法）**：在 `ActiveVlnSkill` 实现一个方法
`_consume_action_outcome(handle, action_completed, turn_id, action_index) -> str`
（返回 `"continue" | "reobserve" | "halt" | "cancelled"`），并在 `StreamVlnSkill`
按既有绑定模式引用同一实现。两个 `_run` 循环只在返回处做映射：

| 返回 | 循环动作 |
|---|---|
| `cancelled` | `handle.finish(CANCELLED, USER_CANCELLED)`；return（优先级最高） |
| `halt` | `handle.finish(FAILED, EXECUTION_ERROR, reason)`；return（**不再派发剩余动作，不再调用策略**） |
| `reobserve` | `set_stage(WAITING_OBSERVATION)`；break（丢弃本批剩余动作，现有语义） |
| `continue` | 继续本批下一动作 |

- 反馈发布**每动作恰一次**，在该方法内完成（`sup is not None` 时，即 V2）。
- HALT 时：最后一条反馈必须含 `recommended_disposition=HALT_AND_REPORT`；
  **COMPLETED 动作触发 HALT 时额外发一次 Cockpit 终止提示**（普通 COMPLETED 不逐条遥测）。

D2. **终止原因在 HALT 发生时固化（替换事后推断）**：`RecoverySupervisor` 在返回
`HALT_AND_REPORT` 时记录 `_halt_kind` 与 `_halt_detail`：
`blocked_budget | safety_budget | no_progress_budget | time_budget | execution_error | other`；
`execution_error` 的 detail 取 `result.failure_reason or result.outcome_reason`（字段已存在，
`vln_execution_adapter.py:90-122`）。`halt_reason()` 返回已记录的解释，**禁止默认解释为时间预算**；
既有预算文案格式保持不变（回归兼容）。若在无记录状态下被调用，返回明确的通用监督终止原因。

D3. **时间预算语义（软截止，动作边界）**：
- 初始化：**首次受监督动作派发前**调用 `sup.begin_run(pre_action_pose)`（使用 `_run_action`
  既有 `self._latest_odom` 动作前位姿；不再沿用 "执行后 begin_run + result.start_pose"）。
- 新增纯查询 `time_budget_exceeded(now=None) -> bool`（单调时钟比较，无副作用）。
- 检查点：①每批动作派发前；②每个动作返回后（由 `observe` 的 time 分支覆盖，消费方法即时生效）。
- 超预算时：**该动作返回后立即终止**，禁止派发下一动作；不引入异步线程、不改变 PD 控制、
  不承诺中断正在执行的 PD 动作。

D4. **V0/V1/V2 启用边界（V2 门槛加严）**：`_recovery_supervisor()` 同时要求
`execution_mode == "supervised"` **且** `recovery_enabled`；否则返回 None
（修复问题 B：`legacy + recovery_enabled=True` 不再创建监督器、不再发布 V2 反馈）。
默认配置不变（V0：`legacy/False`；V1：`supervised/False`；V2：`supervised/True`）。
不自动切换任何配置；本轮不启用任何真机 V2。

D5. **授权边界不变**：`RecoverySupervisor` 保持纯建议；不新增 MCP 工具/运动端口/
`CAP_MOVEMENT` 路径；不自动重试；不绕过安全预检；HALT 后不得重新启动运动；
最终零速度与资源释放仍走既有 `finally` 路径。禁止修改 `_pd_drive` 算法、`tele_cmd_vel`
接口、Costmap 预检算法、阶段提示词/动作编码、MCP 与授权机制、`VlnTaskRuntime` 状态机、
M1-02A、RL 训练接口。

## 3. 代码修改范围（实现阶段；本轮未执行）

| 文件 | 改动 |
|---|---|
| `vln_execution_adapter.py` | `_halt_kind/_halt_detail` 记录；`halt_reason()` 改造；`time_budget_exceeded()`；`begin_run` 时序配合（不改变其内部计数语义） |
| `active_vln/skill.py` | 统一消费方法 `_consume_action_outcome`；循环双路径（成功/失败）统一接消费；派发前预算检查；V2 启用条件（D4） |
| `stream_vln/skill.py` | 绑定共享消费方法；循环同步；反馈字段/状态语义与 ActiveVLN 一致 |
| `test_recovery_supervisor.py` + 新测试文件（如 `test_halt_loop_integration.py`） | T01–T13、V0/V1/V2 兼容、反馈正确性、RED 复现 |

## 4. RED-first 测试计划（实现阶段先写后修）

**边界 mock 策略**（按任务要求）：只对外部边界打桩——ActiveVLN 模型推理
（`_chat`/推理入口）、StreamVLN HTTP（`_post_frame`）、`_pd_drive` 物理结果（返回
确定性 bool + 可控 odometry）；**真实运行** `RecoverySupervisor`、`VlnExecutionAdapter`、
`VlnTaskRuntime`、两个 Skill 的 `_run`。不得以假 Supervisor 替代真实监督器。

第一阶段 RED（修复前必须真实失败并归档）：
1. ActiveVLN：COMPLETED + no-progress 预算耗尽 → 现状继续执行（期望 FAILED 立即终止）；
2. StreamVLN：同场景；
3. COMPLETED + time budget 耗尽 → 现状继续（期望立即终止）；
4. EXECUTION_ERROR 被 `halt_reason()` 误报为 "time budget exhausted"；
5. `legacy + recovery_enabled=True` 现状创建了监督器（期望 None）。

第二阶段 GREEN：按 §3 修复后，T01–T13 与 P1 回归全绿。

**测试映射**

- P0 核心闭环：T01（COMPLETED+no-progress→FAILED）、T02（COMPLETED+time→FAILED）、
  T03（单次 BLOCKED→REOBSERVE）、T04（受阻预算→FAILED）、T05（安全拒绝预算→FAILED）、
  T06（EXECUTION_ERROR→FAILED 且原因=原始 failure_reason）、T07（HALT 于批次首个动作→
  后续动作零执行）、T08（ActiveVLN 成功分支 HALT→不再推理）、T09（StreamVLN 成功分支
  HALT→不再提交下一帧）。
- P0 停止优先级：T10（取消+HALT→CANCELLED）、T11（执行中取消→不得恢复）、
  T12（HALT 后剩余动作→无新增非零速度指令）、T13（终止后查询→正确终态与原因）。
- P1 运动进展回归（复用 M2-02-GATE 既有测试，不改算法）：有效前进/原地转向计进展、
  缓慢净前进锚点累计、左右振荡净旋转回零不得无限逃避预算、无位移无转向最终 HALT、
  新 run 重置全部预算与锚点。**`recovery_no_progress_turn_budget` 既有语义
  （按有有效 end_pose 的 COMPLETED 观察次数累计）不得改变。**
- P1 兼容性：V0 默认原 PD 路径；V0+recovery_enabled 不启用监督；V1 无提前终止；
  V2 双 Skill 均消费 HALT；共享接口结果/终止语义一致。
- P1 反馈：每 V2 动作恰一次反馈更新；HALT 末条 `recommended_disposition=HALT_AND_REPORT`；
  COMPLETED+HALT 有 Cockpit 终止提示；COMPLETED 动作不得误报任务 COMPLETED；终止原因与真实触发一致。
- P0 授权边界：无新 MCP 工具/端口/CAP_MOVEMENT 路径；无自动重试；不绕过预检；HALT 后不重启运动；
  finally 零速释放路径不变。

**回归命令**（实现阶段执行，记录真实退出码）：
`dimos/.venv/bin/python -m pytest dimos/navigation/experimental/test_recovery_supervisor.py -q`，
随后 `dimos/.venv/bin/python -m pytest dimos/navigation/experimental/ -q`，再跑仓库 CI（lint/类型/报告验证）。

## 5. 仿真验收（Gate B；本轮 NOT_RUN）

场景 A 正常运动（有效前进/转向、无进展计数重置、无误 HALT）；B 原地无进展
（COMPLETED+odom 无有效变化→预算→FAILED，后续动作与策略调用停止）；C 连续受阻
（既有 costmap+PD 构造，不关闭预检，单次 REOBSERVE、预算后终止）；D 用户主动取消
（运动停止→CANCELLED，HALT 不得重新触发运动）。必须记录：run_id、turn_id、action_index、
execution_status、recommended_disposition、termination_reason、最后一次非零速度指令时间、
零速度指令时间、任务线程结束时间。仿真未执行必须标 NOT_RUN，不得用单测替代。

## 6. 验收门禁

- **Gate A（代码）**：P0 全过、P1 回归过、双 Skill 对称、V0/V1 不回归、CI 全绿、
  RED/GREEN 证据完整、审查通过。
- **Gate B（仿真）**：四场景完成、HALT 真终止、正常运动不误终止、取消后无恢复运动、证据完整。
- **Gate C（真机启用）**：**单独授权**，不随本次代码合并；V2 配置核验、真实 Go2 停止行为、
  预检/取消路径、停止与返回延迟记录。V2 默认仍关闭；A/B 通过不自动授权真机。

## 7. 协同执行计划（冻结的 V1.0，人工门禁）

分支 `task/vln-m2-02-halt-loop-integration`（自 `fe0d987`）；建立独立 Issue → 固化基线 →
提交 RED 与复现日志 → 最小修复 → GREEN/回归 → PR → EXECUTION HANDOFF → ChatGPT 独立复审 →
用户另行授权合并。禁止 force-push、直改 main、自行宣布 GATE_ACCEPTED。

## 8. 本轮产出与未执行项

- 本设计文档 + 基线核查证据 `artifacts/m2_02_rework_01/design_evidence.log`；
- **未执行**（未授权）：任何运行时代码修改、测试编写与执行、RED 日志、仿真、真机、
  Issue/PR 创建、推送。设计不构成任何执行授权。
