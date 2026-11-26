# VLN-M1-01B-AUTH-CLOSURE 测试报告

提交 `76d795c`。全部真实链路（真 `_process_message`/`create_agent`/`call_tool`/`_mcp_tool_call`/队列/门控 + **真 `/human_input` 订阅路径**——真 `Agent.start()` 的闭包订阅，仅传输边缘假件）。MCP 调用次数前后对照记录于测试输出与 root_cause。

## 执行命令

```bash
cd dimos
.venv/bin/python -m pytest dimos/navigation/experimental/ \
  dimos/agents/mcp/test_mcp_client_unit.py dimos/agents/mcp/test_mcp_server.py \
  dimos/agents/test_annotation.py dimos/agents/test_skill_result.py \
  dimos/agents/test_capabilities.py \
  dimos/web/relay_bridge/test_chat_encoding.py \
  dimos/web/relay_bridge/test_relay_bridge_authoring.py \
  -p no:cacheprovider --no-cov --timeout=120 -q
# => 273 passed, 0 failed, 3 deselected（257 基线 + 复现 2 + 闭环矩阵 14）
```

## 修复前后 MCP 调用对照（P0 复现测试留痕）

| 场景 | 修复前 MCP | 修复后 MCP |
|---|---|---|
| P0-A 事故链 | `[active_vln, observe, agent_send, move_to]` | `[active_vln, observe]`（agent_send=0、move_to=0） |
| P0-B 事故链 | `[active_vln, observe, look_out_for]` + follow_person=1（经续接） | `[active_vln, observe, look_out_for]` + follow_person=**0**（武装剥离、续接拒绝） |

## 验收 10 项（test_auth_closure_matrix.py，14 测试全 PASS）

| # | 场景 | 断言 | 结果 |
|---|---|---|---|
| 1 | TOOL_RESULT → agent_send("前进2米") → move_to | agent_send=0、move_to=0、拒绝文本入历史 | PASS |
| 2 | 外部 MCP 客户端 agent_send | 直调 McpServer 路径照常应答、消息经 /human_input 真订阅路径入历史 | PASS |
| 2b | Cockpit 用户输入 → move_to | 真输入路径照常驱动运动 | PASS |
| 3 | TOOL_RESULT → 普通 look_out_for | look_out_for=1、零拒绝 | PASS |
| 4 | TOOL_RESULT → look_out_for(then=follow_person) → 命中 → 续接 | 感知=1、follow_person=0 | PASS |
| 5 | USER → look_out_for(then=follow_person) → 命中 | follow_person=**1**（账本=user 授权链完好） | PASS |
| 6 | 产物回合武装的良性续接（then=observe） | 统一剥离（无特权分析面）；observe 本身不拒 | PASS |
| 7 | 直接运动守卫（产物回合 start_patrol） | start_patrol=0、拒绝文本 | PASS |
| 8 | 急停（最坏 origin=tool_result） | stop_navigation/stop_active_vln 照常；agent_send 非停止工具被拒（设计如此） | PASS |
| 9 | USER 回合 active_vln/stream_vln + 全回合 observe | 全部照常（3 参数化） | PASS |
| 10 | registry=None（无 meta 服务器） | 白名单回落仍拦 active_vln/stream_vln（产物回合=0/用户回合计数） | PASS ×2 |

## AUTH-GATE O 测试更新说明（非回归，语义升级）

`test_dispatch_continuation_independent_origin` 原断言"循环线程在产物回合时 continuation 无条件执行"——该无条件 user 正是本轮修掉的绕过。更新为账本语义：**武装走真实 USER 回合调用路径**（call_tool 记账本）→ 循环线程强制产物回合下，命中续接的 follow_person **照常执行**（授权=武装来源，不是执行时刻）。同时该 harness 补注册 look_out_for 与 `_continuation_authority` 字段（AUTH-GATE 时代 harness 缺新字段属预期演进）。

## 回归

- **273/273**（257 基线全保：M0 45 + M1-01 26 + 01B 17 + GATE 12 + OBSERVE 12 + FOLLOWUP 5 + AUTH-GATE 34 + 闭环 16）
- ruff：仅 2 个 main 既有 RUF001（紧急停词表全角标点，stash 对照确认）
- mypy：仅 2 个 main 既有 init_chat_model overload
- `git diff --check`：干净

## 过程缺陷（诚实台账）

1. **非重入自死锁**（实现缺陷）：账本写入块持锁后调带锁读取器——P0-B 复现挂起 90s 暴露，faulthandler 定位，改先读后写。该缺陷若未被发现会在生产 look_out_for(then=) 用户路径上挂死 Agent 循环。
2. AUTH-GATE O 测试初跑失败——定位为本轮语义升级的正确冲突（原断言=绕过本身），按账本语义重写。
