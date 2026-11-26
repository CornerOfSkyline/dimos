# VLN-M1-01B-AUTH-CLOSURE 根因 — 两条间接授权绕过路径

分支 `task/vln-m1-01b-auth-closure`（自 AUTH-GATE `0637305` 切出）· 修复提交 `76d795c`

## 一、先复现（真实链路证据，修改前置）

真实链路：真 `_process_message` + 真 `create_agent` + 真 `call_tool`/`_mcp_tool_call` + **真 `/human_input` 订阅路径**（真 `Agent.start()` 的 `_on_human_input` 闭包订阅；仅传输边缘、MCP HTTP、LLM、机器人为假件）。

### P0-A：agent_send 自我授权（复现成立）

```
修复前 MCP 调用记录: ['active_vln', 'observe', 'agent_send', 'move_to']
```
链条：USER 回合（vln+observe）→ 图像消费（TOOL_RESULT 回合）→ 模型调 `agent_send("前进2米")` → McpServer 在 `/human_input` 发布 → 真 `_on_human_input` 入队为 **USER_COMMAND** → 下一回合计为用户授权 → `move_to` **真实执行**。产物回合凭一条自我消息铸造了全新用户授权。

### P0-B：look_out_for 续接授权升级（复现成立）

```
修复前 MCP 调用记录: ['active_vln', 'observe', 'look_out_for'] + follow_person=1（经 continuation）
```
链条：产物回合 → 模型自行调 `look_out_for(then=follow_person)`（模型自己武装续接）→ 命中 → `dispatch_continuation` → **AUTH-GATE 的 `origin="user"` 无条件传递** → `follow_person` 真实执行。AUTH-GATE 修跨线程串扰时的"无条件 user"本身就是绕过——续接的授权应取决于**武装者**，不是执行时刻的猜测。

## 二、根因分析

**P0-A**：`agent_send` 出现在 Agent 自己的 LangGraph 工具集里——一个能铸造 USER_COMMAND 的工具暴露给模型 = 任何非用户回合都能自我提权。McpServer 的 agent_send 服务外部客户端没问题；问题是 Agent 把它当工具。

**P0-B**：`dispatch_continuation` 的授权是无条件常量（"user"）——违反"授权必须可追溯到来源"的原则。续接工具的特权副作用（follow_person 运动授权）完全取决于**谁武装的 then 参数**，而该信息在 AUTH-GATE 时被一个跨线程修正顺带固化成了常量。

## 三、过程发现（同轮修复）

非重入自死锁：账本写入块持 `threading.Lock`（不可重入）后在块内调用带锁读取器——P0-B 复现测试挂起暴露，faulthandler 栈定位，改为"先读后写"。
