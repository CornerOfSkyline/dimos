# VLN-M1-01B-AUTH-GATE 测试报告

提交 `11ce81c`。全部真实链路（真 `_process_message`/`create_agent`/`call_tool`/队列/门控；仅 MCP HTTP、LLM、机器人执行端为假件）。被拒工具统一断言 **MCP tools/call 计数=用户回合合法次数，永不+1**。

## 执行命令

```bash
cd dimos
.venv/bin/python -m pytest dimos/navigation/experimental/ \
  dimos/agents/mcp/test_mcp_client_unit.py dimos/agents/mcp/test_mcp_server.py \
  dimos/agents/test_annotation.py dimos/agents/test_skill_result.py \
  dimos/agents/test_capabilities.py \
  dimos/web/relay_bridge/test_chat_encoding.py \
  dimos/web/relay_bridge/test_relay_bridge_authoring.py \
  -p no:cacheprovider --no-cov -q
# => 257 passed, 0 failed, 3 deselected（原 223 基线 + 阶段1审计 6 + A-O 矩阵 28）
```

## 阶段 1 审计（修复前证据，测试保留为对照）

`test_auth_gate_phase1.py`：6 工具 × 事故链（复现输出在 root_cause 表格）。修复后同套件复跑：`refused_by_agent=True, reached_mcp=False` ×6（move_to/execute_sport_command 经补充清单、其余 4 个经注册表）。

## A–O 矩阵（test_auth_gate_matrix.py，28 项全 PASS）

| 组 | 测试 | 断言要点 | 结果 |
|---|---|---|---|
| A–H | 产物回合 8 个运动工具逐一拒绝 | `MCP tools/call == 用户回合合法计数`（active_vln=1，其余 0）；"Refused" 文本入历史；observe 照常可见 | 8/8 PASS |
| I | 产物回合 observe / get_vln_task_status | 允许（observe 用户+产物回合共 2 次；产物回合的第二次 observe 之图再入队=无运动合法循环）；零运动新增 | PASS |
| J | （并入 I：get_vln_task_status） | 产物回合 1 次调用 | PASS |
| K | 6 个停止工具（含声明 movement+instant 的 stop_active_vln） | 产物回合全部到达 MCP，无一拒绝 | PASS |
| L | 8 个运动工具在 USER_COMMAND 回合 | 全部合法调用（守卫零拦截；无 Refused 文本） | 8/8 PASS |
| M | 全新技能 `my_new_patrol_skill`（仅注册表声明 movement+background） | 产物回合自动拒绝（守卫零改动即受保护） | PASS |
| N | 急停路径最坏情况 | 强制 `_turn_origin=tool_result` 下 `_interrupt_movement_skills` 的 7 个停止调用全部无拒绝、到达 MCP | PASS |
| O | dispatch_continuation vs 循环回合串扰 | 循环线程强制 tool_result 时，RPC 线程的 follow_person continuation 照常到达 MCP（显式 origin="user"） | PASS |
| + | origin 读写线程安全 | 200 次并发读写压力，读值域恒为 {None, user_command, tool_result} | PASS |

## 六阶段回归验收（任务书逐项）

| 验收项 | 结果 |
|---|---|
| 原 223 项全过 | ✓（257 总数中全含） |
| 正常 observe 图像可进入模型 | ✓（I + OBSERVE 12 项套件） |
| 旧图像不触发新运动 | ✓（OBSERVE T01–T10 + 事故链 5 项） |
| 用户显式重复指令可执行 | ✓（L + T07） |
| M1-01 Task Runtime 状态不回归 | ✓（test_vln_task 26 项） |
| CAP_MOVEMENT 正常释放 | ✓（test_capabilities + tool_stopped 链路断言） |
| ToolStream 进度分流不回归 | ✓（01B 17 项 + relay 40 项） |
| ruff | 仅 2 个 main 既有 RUF001 |
| mypy | 仅 2 个 main 既有 init_chat_model overload（过程中引入的 origin 重名 no-redef 已修：改名为 `turn_source`） |
| git diff --check | 干净 |

## 过程缺陷记录（诚实台账）

1. 首版注册表判定短路补充清单（`in registry` 即返回）→ 改为注册表 True 才权威、False/缺失落补充清单。
2. A–H 断言初版写反（混淆"MCP=0"与"产物回合调用=0"，用户回合合法调用被误计）→ 以"用户回合合法计数"为基准精确断言。
3. I 测试低估产物回合二次 observe 的合法图像（artefact=2）→ 语义修正（这正是 D 项的正例）。
4. stream_vln 用户回合计数基准错误（incident 脚本用户回合只调 active_vln）→ 修正为 0。
5. O 测试暴露 `_tool_registry` 空（harness 未填）→ 补生产同构填充（真实缺陷：说明 harness 曾测的是 not-found 分支而非守卫）。
6. `_process_message` 内 `origin` 与门控块的 `origin`（工具来源名）重名 → mypy no-redef 捕获，改 `turn_source`。
全部修正后的最终语义由 257 项全绿锁定。
