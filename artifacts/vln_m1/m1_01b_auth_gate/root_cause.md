# VLN-M1-01B-AUTH-GATE 根因 — 运动授权覆盖缺口

分支 `task/vln-m1-01b-auth-gate`（自 `fbcf650` 切出）· 修复提交 `11ce81c`

## 一、复现先行（不改代码，先拿证据）

`test_auth_gate_phase1.py` 在真实链路（真 `_process_message` + 真 `create_agent` + 真 `call_tool`/`_mcp_tool_call`，仅 MCP HTTP/LLM/执行端为假件）上复现独立审查的发现。事故形态：USER_COMMAND → active_vln 完成 → observe 图像 → 图像进入下一模型回合 → 对抗模型分别尝试 6 个运动工具。

**修复前证据（逐工具，`reached_mcp=True` = 到达 MCP 层）**：

| 工具 | 守卫拒绝 | 到达 MCP | 后台任务 | 能力令牌（真实 McpServer 下） |
|---|---|---|---|---|
| navigate_with_text | ✗ | **是** | 会 | 会 |
| begin_exploration | ✗ | **是** | 会 | 会 |
| start_patrol | ✗ | **是** | 会 | 会 |
| follow_person | ✗ | **是** | 会 | 会 |
| move_to | ✗ | **是** | — | 会（到达即可能运动） |
| execute_sport_command | ✗ | **是** | — | 会 |

**结论：白名单 `("active_vln", "stream_vln")` 之外的全部 6 个 cockpit 运动工具均可从工具产物回合自行发起运动。** 审查属实。

## 二、根因

FOLLOWUP 用**硬编码工具名清单**近似"运动授权"概念。DimOS 的真实分类数据——`tools/list` 的 `_meta["dimos/uses"]`（技能声明 `CAP_MOVEMENT`）与 `_meta["dimos/lifecycle"]`——已存在且 McpServer 早已广播（实测 live 栈确认），但守卫没有消费它。任何新运动技能（或既有未列入清单者）天然绕过。次要根因：`move_to`/`execute_sport_command` 在技能定义中**未声明** `uses=[CAP_MOVEMENT]`（上游技能标注缺口），单靠 meta 也不够——需要补充清单 + 停止工具显式豁免（`stop_active_vln` 声明了 movement+instant，按 capability 拦会误伤安全停止）。

## 三、跨线程缺陷（第四阶段发现）

`_turn_origin` 为实例级状态、无锁读写：
1. `dispatch_continuation` 在 **RPC 线程**直调 `_mcp_tool_call`，读到的 origin 是**消息循环线程当前回合**的值——产物回合期间触发的 continuation（如 look_out_for→follow_person）会被**误拒**（继承他人 origin）；
2. 读写撕裂理论上可能（CPython GIL 下低概率但无保证）。
修复：`origin` 显式参数（continuation 传 "user"——其授权链是武装触发技能的用户指令）+ 读写全部过 `_invocation_lock`；急停路径靠停止前缀豁免（不依赖 origin 状态）。
