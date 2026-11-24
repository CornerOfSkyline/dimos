# VLN-M1-01B-AUTH-GATE 设计 — 注册表驱动的运动授权

提交 `11ce81c`。

## 一、统一运动授权分类（任务书 §二五项的落地）

**权威来源 = McpServer 自身的 tools/list 声明**（`_meta["dimos/uses"]` + `_meta["dimos/lifecycle"]`，`mcp_server._handle_tools_list` 对每个 skill 广播）：

```
判定顺序（_is_product_turn_motion_start）：
1. 停止前缀豁免：name ∈ stop_* / end_*  ⇒ 永非运动启动（安全停止任何回合可调）
2. 注册表：_tool_motion_capability[name] == True
   （来自 uses 含 "movement" 且 lifecycle == "background"）⇒ 运动启动
3. 补充清单 _PRODUCT_TURN_MOTION_TOOLS_EXTRA（未声明 CAP 的运动工具）：
   move_to（相对/绝对目标→驱动规划器）、execute_sport_command（宇树运动 API）
4. 回落白名单 _PRODUCT_TURN_MOTION_TOOLS（仅当注册表缺失：无 meta 的服务器）
```

**蓝图全工具覆盖清单**（live 栈 24 工具实测标注）：

| 工具 | uses 声明 | lifecycle | 分类 | 产物回合 |
|---|---|---|---|---|
| active_vln / stream_vln | movement | background | 运动启动（自动） | **拒** |
| navigate_with_text / begin_exploration / start_patrol / follow_person | movement | background | 运动启动（自动） | **拒** |
| move_to / execute_sport_command | （未声明） | — | 运动启动（补充清单） | **拒** |
| stop_navigation / stop_patrol / stop_following / end_exploration / stop_looking_out | 无 | — | 停止（前缀豁免） | 允许 |
| **stop_active_vln** | **movement** | **instant** | **停止（前缀豁免优先于 capability 判定）** | 允许 |
| observe / get_vln_task_status / server_status / current_time / look_out_for / tag_location / agent_send / wait / speak / get_battery_soc | 无 | — | 中性 | 允许 |
| （未来新技能） | 若声明 movement+background | | **自动受保护**（注册表零改动） | 拒 |

停止/启动区分的关键证据：`stop_active_vln` **确实声明** `uses=['movement']`（instant，用于抢占持有者）——若无停止前缀豁免，按 capability 判定会拒绝它=破坏急停。豁免顺序（前缀最先）是安全语义的核心。

## 二、双层语义保持（任务书 §三）

| 保证 | 机制 |
|---|---|
| 用户显式指令可启动新运动 | `_turn_origin=="user_command"` 时守卫不评估；USER_COMMAND 不设门（OBSERVE/FOLLOWUP 原语义不变） |
| 工具结果回合可观察/查询/总结 | 第二层只拒"运动启动"类工具；observe/status/文本总结等中性工具全通过（测试 I：产物回合合法再 observe，其图像再入队=无运动的合法循环） |
| 工具结果回合不能未经授权启动运动 | 分类注册表 + 补充清单，MCP tools/call 恒为 0（A–H 断言） |
| 停止/取消工具始终可执行 | 停止前缀在一切判定之前（K/N：含 stop_active_vln 的 movement 声明场景） |
| 当前合法任务的内部运动执行不受影响 | 守卫只读**回合来源**，不读技能状态；正在执行的任务由技能层自身驱动（M1-01 runtime/PD 全链路零改动） |
| TOOL_RESULT 图像可见性 | OBSERVE 窗口门控零改动（第一层原样） |

## 三、跨线程来源一致性（任务书 §四四问）

| 线程 | 修复前 | 修复后 |
|---|---|---|
| LangGraph executor（工具执行） | 读 `_turn_origin` 无锁 | 读经 `_turn_origin_for_guard()`（锁内） |
| 消息循环线程（回合打开/关闭） | 写 `_turn_origin` 无锁 | 写经 `_invocation_lock`（set 于 `_process_message`，finally 清除） |
| 输入线程（`_interrupt_movement_skills`） | 直调 stop 工具 | 停止前缀豁免**先于** origin 读取——急停与 `_turn_origin` 状态完全无关（N：强制 origin=tool_result 下 7 个停止工具全通过） |
| 外部 RPC 线程（`dispatch_continuation`） | **继承循环线程当时的 origin**（串扰缺陷：产物回合期间触发 look_out_for→follow_person 会被误拒） | **显式 `origin="user"`**：continuation 的授权链=武装触发技能的用户指令；与循环线程当前回合无关（O：循环线程强制 tool_result 时 follow_person continuation 照常到达 MCP） |

四问回答：① `_turn_origin` 修复前可被其他线程错误继承（RPC 线程实测）——已用显式参数消除；② 工具执行不会读到其他回合来源（读/写同锁+显式参数）；③ 急停永不拒绝（前缀豁免，与 origin 无关，N 证明）；④ `dispatch_continuation` 现有独立授权语义（user 链），测试 O 锁定。

**不采用**上下文对象/contextvar 方案：显式参数+单锁已满足隔离需求，改动面最小，无新框架。
