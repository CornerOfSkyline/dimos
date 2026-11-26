# VLN-M1-01B-AUTH-CLOSURE 设计

提交 `76d795c`。

## 一、P0-A：agent_send 双层修复

**第一层（排除）**：`_fetch_tools` 从 Agent 自己的 LangGraph 工具集中**排除** `agent_send`（`_AGENT_EXCLUDED_TOOLS`）。生产中 Agent 工具集只来自 `_fetch_tools`——模型从此看不到该工具。
- McpServer.agent_send **保留**（外部 MCP 客户端用）
- Cockpit 用户输入走 `/human_input` 流（不经 Agent 工具集），**保留**
- 急停走输入线程（不经工具），**保留**

**第二层（防御纵深）**：`_mcp_tool_call` 对**非用户回合**的 `agent_send` 调用**硬拒绝**——防任何绕过 `_fetch_tools` 自建工具集的 harness/蓝图重新打开该洞（本轮复现 harness 恰好就是这么构造的，实证了这层的必要性）。

用户回合的 agent_send？排除层已使 Agent 工具集无此工具；防御层只在非用户回合拒绝——**用户经外部路径**（CLI/cockpit）的消息永远是用户授权（它们本来就不经 Agent 工具调用）。

## 二、P0-B：续接授权账本 + 武装剥离

**武装剥离（第一层）**：产物回合调用携带续接武装参数（`_CONTINUATION_ARMING_PARAMS = {"look_out_for": "then"}`）的工具时，**剥离武装参数**、保留感知本身——普通 look_out_for 在产物回合照常运行。剥离是**统一的**（不按目标工具做特权分析）：产物回合武装的一切续接（含良性 observe 目标）都不生效——统一性即安全属性（无判断=无绕过面）。

**授权账本（第二层）**：`call_tool` 在武装参数**真实存在**时记录武装时刻的回合来源（`_continuation_authority`，锁保护）；`dispatch_continuation` 改为查账本：
- 账本="user_command"（用户回合武装）→ 续接以用户授权执行（测试 5：用户说"看住那个人，发现就跟上" → follow_person 照常）
- 其他（产物武装——剥离已防/未知来源/外部无记录）→ 按产物回合处理，运动守卫生效（保守拒绝运动目标）
- **不再有任何无条件 user 授权**（AUTH-GATE 的常量授权即本轮修掉的绕过）

跨线程语义保留 AUTH-GATE 的隔离（RPC 线程不读循环线程的当前回合），只是授权依据从"常量"变为"武装来源"。

## 三、修复前后授权矩阵

| 路径 | 修复前 | 修复后 |
|---|---|---|
| USER 回合 → 运动工具 | 允许 | 允许（不变） |
| TOOL_RESULT 回合 → 直接运动工具 | 拒绝（AUTH-GATE） | 拒绝（不变） |
| TOOL_RESULT → agent_send → 新 USER 回合 → 运动 | **允许（绕过）** | agent_send 被拒（排除+硬拒） |
| TOOL_RESULT → look_out_for(then=运动) | **允许（绕过，经无条件 user 续接）** | 感知允许，武装剥离，续接被拒 |
| USER → look_out_for(then=运动) → 命中 | 允许 | 允许（账本=user） |
| 外部 MCP 客户端 → agent_send | 允许 | 允许（不经 Agent 层） |
| 急停（输入线程） | 允许 | 允许（停止豁免+不经工具集） |

## 四、刻意的边界

1. 产物回合武装的**良性**续接（如 then=observe）同样被剥离——统一性换安全（无特权分析面）；用户需要续接就在指令里说（经用户回合武装）。
2. 账本是"最近一次武装"单槽——若两个 look_out_for 并发武装（现状：技能层同一时刻仅一个活动 lookout，`Already looking for something else`），无歧义；未来多触发器需改多槽（记录为遗留）。
3. `agent_send` 排除仅作用于 Agent 工具集——MCP `tools/list` 对外客户端仍列出（外部调用不走 `call_tool`）。
