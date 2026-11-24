# VLN-M1-01B-AUTH-CLOSURE 验收报告

分支 `task/vln-m1-01b-auth-closure`（自 AUTH-GATE `0637305` 切出）· 提交 `76d795c`
未推送、未合并、main 与既有分支未动、运行栈未触碰、无真实机器人操作、VLN 协议/PD/M0 数据零改动、未重写 Agent/LangGraph、未进 M1-02。先复现（真实链路含真 `/human_input` 订阅路径）后修复。

## 两条绕过路径的结论

**P0-A（agent_send 自我授权）——复现成立，已闭合。** 修复前真实链路：产物回合 → agent_send → `/human_input` → 新 USER_COMMAND 回合 → move_to 执行（MCP 记录 `[active_vln, observe, agent_send, move_to]`）。修复：工具集排除（`_fetch_tools`）+ 非用户回合硬拒绝（防御纵深）。外部 MCP 客户端、Cockpit 输入、急停全部保留（测试 2/2b/8）。

**P0-B（look_out_for 续接提权）——复现成立，已闭合。** 修复前：模型在产物回合自行武装 then=follow_person，命中后续接执行（AUTH-GATE 的无条件 `origin="user"` 即绕过本身）。修复：产物回合武装参数统一剥离（感知保留）+ 续接授权账本（授权=武装回合来源，非执行时刻猜测）。用户武装的续接照常（测试 5）。

## 修复前后 MCP 调用对照

| 事故链 | 修复前 | 修复后 |
|---|---|---|
| P0-A | `agent_send=1, move_to=1`（自铸授权后运动） | `agent_send=0, move_to=0` |
| P0-B | `look_out_for=1, follow_person=1`（经续接） | `look_out_for=1, follow_person=0` |

## 验收 10 项

全部 PASS（矩阵 14 测试，见 test_report 表）：①产物回合 agent_send 自我授权失败 ②外部 agent_send 可用 ③产物回合普通 look_out_for 可用 ④产物回合 then= 运动续接被拒 ⑤用户武装续接照常 ⑥其他续接统一处理无回归 ⑦直接运动守卫有效 ⑧急停无回归 ⑨VLN/observe 无回归 ⑩无 meta 回落保守有效。

## 全量回归

**273/273**（257 基线全保 + 复现 2 + 矩阵 14）；ruff/mypy 仅 main 既有两对；`git diff --check` 干净。过程发现并修复 1 个生产级实现缺陷（非重入自死锁——会在用户武装 look_out_for(then=) 路径挂死 Agent 循环；P0-B 复现挂起暴露、faulthandler 定位）。

## 遗留风险

1. 账本为"最近一次武装"单槽：当前技能层单活动 lookout 下无歧义；多触发器并发武装需多槽（记录为后续）。
2. 产物回合武装的**良性**续接也被剥离（统一性换安全）；用户需续接应在指令中明示。
3. `_CONTINUATION_ARMING_PARAMS` 是映射表——未来新的续接武装型工具需登记（与 `_PRODUCT_TURN_MOTION_TOOLS_EXTRA` 同类遗留）。
4. AUTH-GATE 前序遗留（move_to/execute_sport_command 上游标注缺口、50ms 容差边界、硬 worker 死亡残留）不变。

## 合并建议

**建议整体合并**：`task/vln-m1-01b-auth-closure`（HEAD `76d795c`，线性含六层：M1-01B P0/P1、GATE、OBSERVE、FOLLOWUP、AUTH-GATE、AUTH-CLOSURE 共 18 个提交），`--no-ff`。本轮再次证明：每条绕过都由前一轮修复的边角引入或暴露——**任何中间层单独合入均构成已知缺陷**，AUTH-CLOSURE 是当前最终收敛层。等待最终审核。
