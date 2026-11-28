# VLN-M2-03 现有架构审查（current_architecture.md）

基线：`main @ 4864aeb913aaac36ba52e19deaee70a3d4ad65c0`（M2-MERGE 后）。
全部结论基于该基线源码实测（文件:行号均已核对）；引用的 M0/M1/M2 证据目录均存在于 main。

---

## A. Agent 与 MCP 调用链（自上而下重建）

```
cockpit 聊天 / dimos agent-send
  → /human_input topic → Agent._on_human_input（agent.py:648）
      紧急停止词命中 → 输入线程直接 _interrupt_movement_skills()（agent.py:317）
      否则 → 消息队列（HumanMessage，带 M1-01B 消息类型标记 USER_COMMAND）
  → Agent._thread_loop → _process_message（agent.py:920）
      TOOL_RESULT 存活门控（turn 关闭即丢弃）+ 15s 年龄门控
      turn_origin 记录（user_command | tool_result）→ state_graph.stream（LangGraph/LangChain）
  → LLM 决策（init_chat_model，agent.py:161；cockpit 栈用 ollama:qwen3.8）
  → LangChain tool call → Agent.call_tool → _begin_tool_invocation → _mcp_tool_call（agent.py:378）
      ★ M1 全部门控在此：产物回合运动拒绝 / agent_send 自授权拒绝 / 武装参数剥离 /
        确认后账本（+STOP-RACE epoch）/ stop 取消武装
  → HTTP JSON-RPC tools/call → McpServer(:9990) handle_request（mcp_server.py:348）
      → 能力仲裁（CapabilityRegistry.acquire，mcp_server.py:208；背景技能忙时拒绝并
        建议"先调 stop 工具"；stop_* 工具对持有者抢占释放后重试）
      → rpc_call 进 forkserver worker → @skill 方法本体
  ← SkillResult / str → JSON-RPC result → Agent 记为 ToolMessage（LLM 在下一轮看到）
```

**工具发现**：`_fetch_tools` 从 `tools/list` 的 `_meta`（`dimos/uses` + `dimos/lifecycle`）构建
运动能力注册表（`_tool_motion_capability`），缺 meta 时回退到硬编码清单
（`_PRODUCT_TURN_MOTION_TOOLS = ("active_vln", "stream_vln")`，agent.py:90）。

## B. 技能能力矩阵（源码实测，非假定）

| 技能 | 容器/位置 | 输入 | 输出 | 适用任务 | 能否运动 | 授权要求 | 可观测结果 |
|---|---|---|---|---|---|---|---|
| `active_vln(instruction)` | active_vln/skill.py:474 | 自然语言路线 | str（结束原因） | 无标签地点的语义路线 | ✅ CAP_MOVEMENT，lifecycle=**background** | MCP 调用（用户回合） | `get_vln_task_status` JSON（run_id/state/turn/stage/**last_feedback**）+ tool_update 遥测 |
| `stream_vln(instruction)` | stream_vln/skill.py:287 | 同上 | str | 同上（流式记忆策略） | ✅ 同上 | 同上 | 同上（共享 VlnTaskRuntime 语义，独立实例） |
| `stop_active_vln` / `stop_stream_vln` | 两 skill | — | str | 停止 | —（stop 豁免产物回合拒绝） | 无 | "Stopped active_vln." |
| `navigate_with_text(query)` | agents/skills/navigation.py:126 | 语义查询（标签名/物体/语义地图） | str（出发即返回；到位经 tool_update 报告） | **已知/已标记地点** | ✅ CAP_MOVEMENT，background | 用户回合 | tool_update 报告停止与距目标距离 |
| `stop_navigation` | navigation.py:321 | — | "Stopped" | 停止 | — | 无 | — |
| `move_to(x,y,degrees,relative)` | unitree_skill_container.py:237 | 世界/相对坐标 | str（**阻塞至到达/放弃**，含终点位姿） | **明确坐标目标** | ✅ CAP_MOVEMENT（instant，同步等待） | 用户回合 | 返回串内联终点位姿与目标 |
| `observe()` | agents/skills/observe_skill.py:29 | — | Image | 视觉观察 | ❌ | 无 | 相机帧（LLM 多模态输入） |
| `look_out_for(items, then)` | perceive_loop_skill.py:79 | 描述列表 + 可选续接 | SkillResult（metadata.armed） | 持续监视 | ❌ 自身不运动；`then` 可武装续接运动 | 续接需用户回合武装（FINAL-GATE 账本） | 检测命中通知（带产物门控） |
| `stop_looking_out` | perceive_loop_skill.py:155 | — | SkillResult | 停止监视 | — | 无 | — |
| `follow_person(query,...)` | agents/skills/person_follow.py:124 | 查询+初始框 | str | 视觉跟随 | ✅ CAP_MOVEMENT，background | 用户或已武装续接 | tool_update 进度 |
| `tag_location(name)` | navigation.py:92 | 名字 | str | 记忆锚点 | ❌ | 无 | 成功串 |
| `begin_exploration` / `end_exploration` | frontier_exploration/wavefront_frontier_goal_selector.py:851/862 | — | str | 自主探索 | ✅ CAP_MOVEMENT，background | 用户回合 | tool_update |
| `wait(seconds)` / `current_time()` | unitree_skill_container.py:301/308 | — | str | 辅助 | ❌ | 无 | — |
| `get_vln_task_status(run_id=None)` | 两 VLN skill | 可选 run_id | str(JSON) | **只读状态查询** | ❌（无能力） | 无 | 快照 JSON 含 last_feedback（M2-02） |

**核对结论（源码级）**：
- 坐标导航存在且成熟：`move_to` 同步阻塞、返回终点位姿（**A* 规划链**，M2-01 审查已核实
  goal_tolerance=0.2m/15°）；`navigate_with_text` 走标签→视野物体→语义地图三级匹配。
- VLN 技能全部 `lifecycle="background"`：MCP 调用**立即返回**"已出发"，结束原因经
  tool_update 遥测 + `get_vln_task_status` 查询；返回串不是执行结果（GATE 任务书同款问题）。
- `observe` 是 Image 返回型工具（multimodal LLM 输入），无运动。

## C. M2 执行适配/反馈/监督器现状（上一轮交付，main 已含）

- `VlnExecutionAdapter`：动作级六状态 + 安全五态（含 UNVERIFIABLE）+ 初始朝向系量测
  （forward_progress_m / goal_distance_delta_m 等）+ per-run streak。
- `RecoverySupervisor`：锚点+棘轮运动进展判定、四预算、HALT 经 runtime 终止。
- 反馈只读路径：`get_vln_task_status` JSON 的 `last_feedback`（12 字段）——**已存在且无能力消耗**。
- 默认关闭：`execution_mode="legacy"`、`recovery_enabled=False`（须显式开启）。

## D. M1 授权与停止机制（本轮必须兼容的边界）

1. **产物回合运动拒绝**（agent.py:394+）：turn_origin=tool_result 的回合调用运动启动工具 →
   硬拒绝（含所有 `dimos/uses` 含 CAP_MOVEMENT 的 background 技能）。
2. **agent_send 自授权拒绝**：非用户回合调用 agent_send → 拒绝（不铸 USER_COMMAND）。
3. **武装账本 + STOP-RACE epoch**：`look_out_for(then=...)` 的续接权限只在用户回合、
   技能确认（metadata.armed=true）、epoch 未被 stop 超越时入账；一次性消费。
4. **CAP_MOVEMENT 独占仲裁**（mcp_server.py:208）：同能力不同工具冲突 → 拒绝 +
   "先调 stop 工具"建议；stop 工具抢占持有者后重试。**天然保证同一时刻单运动执行者**。
5. **用户停止**：紧急词（输入线程直打 stop 工具）或 stop_* 工具；停止取消一切武装
   （epoch bump），迟到答案不能再铸权限。
6. **单 run 语义**（VlnTaskRuntime.begin）：RUNNING/STOPPING 时新 run 拒绝——
   VLN 技能自身已防并行。

## E. 七个重点问题（源码回答）

**1. Agent 当前是否具备多步骤任务规划能力？**
**形式上具备，机制上受限。** LangGraph 循环里 LLM 可以在一轮对话中连续发起多个 tool call
（多步推理），且历史保留——所以"分解+顺序调用"今天就能发生（如先 observe 再 navigate）。
受限处：(a) **background 技能立即返回**，LLM 必须靠后续轮次（用户消息或 tool_update 遥测触
发的 TOOL_RESULT 轮）得知结束；(b) TOOL_RESULT 轮**不能启动新运动**（产物回合拒绝）——
即"技能 A 结束后自动开始运动技能 B"被 M1 禁止（这正是防重复执行的机制）；(c) 无结构化
MissionPlan 概念，多步任务的进度/判据只存在于 LLM 上下文里，不可查询、不可审计。

**2. 同一用户任务中能否合法切换多个运动 Skill？**
**能——每个运动启动都在用户授权范围内时。** 三条合法路径：(a) 同一 USER_COMMAND 轮内
LLM 顺序调用多个运动工具（此时 turn_origin=user_command，产物回合拒绝不触发；但前一个
background 运动未停止时，MCP 能力仲裁会拒绝第二个——**先 stop 再 start 是结构强制的**）；
(b) 用户后续消息驱动下一阶段（每条都是新的用户回合）；(c) `look_out_for(then=...)` 的
用户武装续接（一次性、账本管理）。**非法路径**（M1 已封死）：TOOL_RESULT 轮自启运动、
agent_send 自授权、停止后复活。

**3. 后台技能结束后 Agent 如何获得执行结果？**
三个渠道：(a) **tool_update 遥测**——`_on_tool_stream_message`（agent.py:523）把进度帧发到
`agent` 显示流（cockpit 可见），**且 M1-01B 明确设计为不进 LLM 队列**；(b) **主动查询**——
LLM 在任意轮调用 `get_vln_task_status`（无能力、只读）读快照 JSON（含 termination_reason
与 last_feedback）；(c) 用户转述。**关键事实：M2 反馈已可进入 LLM 决策——通过 (b) 的
显式工具调用**，审计路径天然存在（tool call 记录）。不存在"反馈自动进入推理"的通道
（这是特性不是缺陷——防反馈自驱动）。

**4. M2 反馈能否进入任务决策逻辑？**
**能（经 3(b) 的显式读取）。** `get_vln_task_status` 返回的 JSON 含
state/termination_reason/last_feedback（动作状态/安全态/进度/streak/disposition）。
本轮工作是把"何时读、读什么、读了怎么判"变成**确定性规则**（P2 SkillSelector），而不是
靠 LLM 每次自发想起查询。

**5. 现有 Navigation 是否适合明确的坐标目标？**
**适合。** `move_to(x,y,degrees,relative)` 是同步阻塞工具：A* 规划 + 到达/放弃/超时三态 +
返回终点位姿与目标——**自带可验证成功判据**（"Navigation goal reached. Robot is at X;
goal was Y"）。与 VLN（语义路线、无判据返回串）形成清晰分工：**坐标目标 → move_to，
语义/无标签目标 → navigate_with_text 或 VLN**。

**6. CAP_MOVEMENT 的持有/释放是否支持技能间安全交接？**
**支持，且有结构保证。** 能力按 invocation token 持有；background 技能把所有权移交给
tool-stream 生命周期（mcp_server.py:252），stream 关闭帧（tool_stopped）即释放
（mcp_server.py:369 `_fan_out_to_sse_queues`）。交接模式：技能 A 的 stream 关闭（正常
结束或 stop）→ 能力自动释放 → 技能 B 的下一次 MCP 调用可获取。**冲突面**：若 A 未结束
就调用 B，仲裁立即拒绝并提示先 stop——不会出现双执行者。**gap**：能力释放与"任务级授权"
无关——释放只说明物理互斥解除，不说明用户允许下一个运动（那是 turn_origin 的职责）。

**7. 是否需要新增任务级授权机制？**
**需要（设计层面），但本轮不实现为安全语义的修改。** 现状：授权粒度是"回合 origin +
一次性武装账本"，没有"一个用户任务 = 多个子任务 + 有限次数/时间/目标集合"的作用域概念。
合法的多阶段执行今天只能靠：(a) 用户回合内的连续调用（LLM 顺序），或 (b) 每阶段一条用户
消息。若要"一条用户指令自主执行 N 个子任务"（其中运动技能间切换发生在 TOOL_RESULT 轮），
**必须**引入任务级授权——否则每一步要么被产物回合拒绝、要么需要用户逐段确认。
本轮按任务书 P3 的保守分支执行：**计划生成 + 技能选择 + 只读反馈 + 用户确认的单阶段执行**，
任务级授权扩展作为设计文档提交（authorization_review.md），不改 M1 语义。

---

## F. 本轮设计的事实基础（摘要）

1. 大脑（LLM+LangGraph）已有：多步推理、工具调用、历史。缺：结构化计划、判据、可查询进度。
2. M2 反馈的读取通道已存在（get_vln_task_status，只读、可审计）。
3. 坐标目标已有带判据的成熟工具（move_to）；语义目标有 navigate_with_text；无标签路线有 VLN。
4. 能力互斥保证单运动执行者；产物回合拒绝保证运动只能由用户回合（或合法武装）发起。
5. **授权边界是本轮的形约束**：MissionPlanner/Selector 的一切"执行"都必须落到
   "用户回合内的工具调用"或"返回计划等待用户确认"两种形态。
