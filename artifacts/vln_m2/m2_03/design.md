# VLN-M2-03 设计（design.md）

分支 `task/vln-m2-03-mission-planning`（自 main `4864aeb`）。前置：`../m2_02_final_gate/`（执行
反馈与有界恢复）。本轮零 M1 文件修改、零 VLN 技能修改——全部新代码是**纯库 + 驱动器**。

## 1. 定位：大脑的"做什么"，不是新的执行层

```
┌────────────────── 大脑侧（本轮新增，纯逻辑库）──────────────────┐
│ MissionPlanner   任务 → MissionPlan（子目标/判据/预算/策略）      │
│ SkillSelector    子任务 → 技能推荐 + 结果裁决（吃 M2 反馈）       │
│ SkillCapabilityTable  源码导出的技能契约（唯一事实源）            │
└──────────────┬───────────────────────────────────────────────┘
               │ 建议（recommendation）——绝无执行通道
┌──────────────▼─── 既有执行栈（零改动）─────────────────────────┐
│ Agent(LangGraph+LLM) → _mcp_tool_call（M1 全部门控）→ McpServer  │
│ → CAP_MOVEMENT 仲裁 → @skill（VLN/Navigation/Observe…）          │
│ VlnTaskRuntime/M2 适配器/监督器 → last_feedback（只读快照）      │
└──────────────────────────────────────────────────────────────────┘
```

**核心立场（任务 §1）**：大脑负责"做什么/选什么/何时调整"；小脑（M2 栈）负责"如何安全运动"。
本轮把前者从"LLM 上下文里的隐式推理"变成**结构化、可校验、可审计的数据与规则**——但执行权
仍在既有用户回合 + MCP 门控的管子里。

## 2. 为什么是"纯库 + 建议"而不是新智能体框架

- LangGraph 循环已是大脑：加第二个智能体=双决策源竞争（M1-01B 教训的推广）；
- M1 边界（产物回合拒绝等）管的是**调用**，不管数据——把规划/选择做成数据与纯函数，
  边界零压力；
- 可测性：无端点、无线程、无状态机——27 项单测全覆盖场景 A–D。

## 3. MissionPlan（计划 = 数据，非授权）

字段（interface_spec.md 详列）：mission_id / user_task / goal / success_conditions /
subtasks[]（goal、candidates、args、**success_criterion**、state、failure_policy、
attempts、evidence）/ time_budget_s / max_subtask_attempts / version / plan_reason。

设计要点：
- **判据是外部证据**：每个子任务的 success_criterion 必须指向 odom 位姿/观测帧等**外部**
  可验证事实；对不可自证的运动工具（VLN），无判据的计划直接 UNRESOLVED（校验规则 3）；
- **目标不虚构**：未经 ground（坐标/锚点/视野物体）的 travel 子任务保持 UNRESOLVED，
  场景 A 先路由到 observe；planner 永不发明坐标；
- **LLM 只做分解**：llm_decompose 可选注入；产物过三重校验（技能存在/参数在真实签名内/
  不可自证运动必须带判据）——未知技能剔除、伪参数拒绝、缺判据 UNRESOLVED；LLM 失败回退
  确定性模板（plan 离线可生成，与执行分离）；
- **不替代 M1 生命周期**：MissionPlan 是任务级记账（subtask 状态聚合），不动 VlnTaskRuntime
  的 run 状态机；两者的关系是"一个 subtask 对应（至多）一个 run"。

## 4. SkillSelector（四场景 + 裁决）

**选择**（`select(subtask, grounded)`）：
- 场景 A（语义目标未 ground）→ `observe`——绝不让运动落在虚构目标上；
- 场景 B（明确 ground 的空间目标）→ 优先**可自证**的坐标导航（move_to）；
- 候选按序校验（表内存在 + 参数过签名 + VLN 需 instruction）——第一个合法者胜出，理由记录。

**裁决**（`adjudicate(subtask, skill, observation, criterion_check)`）：
- 输入 observation = 大脑侧读到的执行观测（VLN 时即 `get_vln_task_status` 快照——**审计
  路径就是那次工具调用**；动作级 M2 字段以 last_feedback 形式随快照进入，selector 只读
  已折叠的任务级信息 + 动作级 status/disposition）；
- **场景 D 铁律**：`POLICY_STOP`/`TURN_BUDGET_EXHAUSTED`/裸 `COMPLETED` 都不是成功——
  成功当且仅当 criterion_check（外部判据）通过；不可自证工具还要求 state==COMPLETED；
- **场景 C**：BLOCKED/TIMEOUT→BLOCKED（按策略换路/重试）；M2 `HALT_AND_REPORT`→FAILED
  （恢复预算耗尽，不再试）；SAFETY_REJECTED→BLOCKED（换路）；CANCELLED 优先于一切；
  其余无证据结局→UNCERTAIN（一次重试机会后 ask_user）；
- 三层结果区分：动作级（feedback 里的 execution_status）→ 子任务级（SubtaskState）→
  任务级（MissionPlan.overall_state 聚合）。

**后续动作**（`next_action`）：blocked→按 failure_policy（alternate/same/ask_user）；
uncertain→预算内一次重试；failed→abort 或 ask_user。全部是**建议**——大脑以用户回合
工具调用或用户提问落地。

## 5. 反馈进入决策的审计路径（任务 §2 要求）

现状（P0 审查）：`get_vln_task_status` 是无能力、只读的 @skill——**LLM 调它即审计**
（tool call 进历史/日志）。本轮不新增通道，而是把"何时读/读什么/怎么判"固化进
Selector 规则与驱动器阶段表；P4 实测里每条 navigate 阶段都记录了完整快照 JSON
（含 last_feedback）作为裁决输入——证据链：M2 动作级反馈 → 只读快照 → selector 裁决
→ subtask 状态 → mission 状态。**tool_update 遥测从头到尾未冒充 LLM 输入**（M1-01B
设计如此，保持）。

## 6. P4 驱动器的授权形态（诚实标注）

`demo_m2_03_mission.py` 是**辅助分阶段任务**：每个运动阶段由操作者阶段脚本授权
（对应生产里"每阶段一条用户消息"——M1 形态二）。驱动器**不经 MCP**（外部进程直连
topic），因此既不触碰也不绕过产物回合守卫；MissionPlanner/Selector 只推荐，阶段表
（操作者）确认。输出 JSON 顶部固化 `authorization_label` 字段——**不是自主多运动闭环**，
任何报告不得如此宣称。

## 7. 与 M2-02 的分工

| 关注层 | M2-02 | M2-03 |
|---|---|---|
| 失败处理 | 动作级：预算内恢复或 HALT（run 内部） | 子任务级：HALT 之后怎么办（换技能/换路/问用户） |
| 反馈消费 | 产生（12 字段快照） | 裁决（场景 C/D 规则吃快照） |
| 状态 | run 状态机 | mission 记账（subtask 聚合，无状态机） |
| 授权 | 严格不动 M1 | 同样不动 M1；任务级授权只做设计 |
