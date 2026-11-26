# VLN-M1-01B-FINAL-GATE 验收报告

分支 `task/vln-m1-01b-final-gate`（自 FINAL-RC `960418e` 切出）。
本轮仅处理最终审查发现的一项授权边界问题；未改 Agent/LangGraph/MCP 架构，未改 VLN 模型协议与 PD 参数，运行栈未触碰，无真实机器人操作，未进 M1-02。先复现（真实链路，含真 `/human_input` 订阅路径）后修复。

## 1. 基线

- 基线分支：`task/vln-m1-01b-final-rc`
- 基线完整 SHA：`960418e1026a775b61c69ffbf59e0ed9df8a97ca`（远端核对：本轮开始时 GitHub TLS 经代理间歇失败，基线 HEAD 以 FINAL-RC 轮已完成的远端逐字节核对记录为准；本分支自该本地 SHA 创建，本轮结束时对本分支重新做了远端独立核对）

## 2. 审查发现（修复前真实链路复现，全部成立）

发现本体：`agent.py` 的 `_mcp_tool_call()` 在发出 `tools/call` **之前**就将 `_continuation_authority` 写为 `user_command`（旧 425-426 行）。若该调用失败或技能拒绝武装，授权仍然留存。

复现（`test_final_gate_phase1.py`，真实 `_process_message`/`create_agent`/`call_tool`/`_mcp_tool_call`/`dispatch_continuation`，仅 MCP HTTP/LLM/机器人为假件；日志见 `phase1_reproduction.log`）：

| 场景 | 修复前账本 | 修复前 follow_person MCP 调用 | 结论 |
|---|---|---|---|
| FG-01a 武装调用传输异常（RuntimeError） | `'user_command'` | **1** | 复现成立 |
| FG-01b 武装调用显式 isError | `'user_command'` | **1** | 复现成立 |
| FG-02 技能拒绝重复武装（纯文本拒绝——协议缺口） | `'user_command'` | **1** | 复现成立 |
| FG-03 停止→失败重武装→A 旧续接迟到 | `'user_command'`（失败 B 重铸授权） | **1** | 复现成立 |

四条链路的共同形态：一次**从未生效**的武装请求铸出了可执行运动的用户授权。

## 3. 根因与代码行号

- **根因 1（时序）**：授权账本写入点在 RPC 之前（旧 `agent.py:425-426`）——"发出调用"被当成了"武装成功"。
- **根因 2（协议）**：`perceive_loop_skill.look_out_for` 的拒绝/成功都是纯文本返回（`perceive_loop_skill.py:114-140` 旧行号），MCP 结果里没有机器可读的成败状态，Agent 侧无从判定武装是否被技能接受。

## 4. 修复方案

**结论：现有协议已提供最小结构化确认机制，无需新协议。** `SkillResult`（`dimos/agents/skill_result.py`）经由 `@skill` 装饰器与 McpServer 自动以 `agent_encode()` JSON 文本随 `tools/call` 结果携带 `metadata`，`isError` 亦已是线上形态——零协议改动、零 McpServer 改动。

- `dimos/dimos/perception/experimental/perceive_loop_skill.py`：`look_out_for`/`stop_looking_out` 改返 `SkillResult`；武装成功 `metadata={"armed": True}`，技能拒绝 `metadata={"armed": False}`（机器可读拒绝）。
- `dimos/dimos/agents/agent.py`：
  - 新增 `_skill_confirmed_arming(result)`（125 行）：仅当结果是 SkillResult JSON 且 `metadata.armed is True` 才算确认；纯文本/无 metadata/armed 假/非 JSON 一律不算（对无结构化返回的第三方技能保守失败——"未报告的武装视为未武装"）。
  - `_mcp_tool_call`：账本写入移至 `tools/call` **之后**（474-489 行），条件为用户回合武装参数在、`isError` 为假、且 `_skill_confirmed_arming` 为真。异常路径天然不写（写在后）。保持"先读后写"锁序（AUTH-CLOSURE 自死锁教训）、stop 清除、一次性消费、strip 逻辑全部不变。

**兼容性分析**：
- MCP 线协议零改动（`SkillResult.agent_encode` 本就是现行编码路径）；McpServer 零改动。
- 唯一行为变化点：不支持结构化武装确认的第三方 `look_out_for` 类技能不再产生授权——方向为保守收紧，且仓库内唯一续接武装技能（perceive_loop_skill）在本轮同步更新，仓库内自洽。
- 无提示词替代程序级判定：确认信号是结构化数据，非自然语言解析。

## 5. 修复前后时序比较

```
修复前: user 武装 ──> [写账本=user] ──> tools/call ──X 失败/拒绝 ──> 账本仍=user ──> 续接执行运动
修复后: user 武装 ──> tools/call ──X 失败/拒绝 ──> (不写账本) ──> 续接拒绝, MCP 零调用
修复后: user 武装 ──> tools/call ──> 技能确认 armed:true ──> [写账本=user] ──> 续接照常执行
```

修复后矩阵（`test_final_gate_matrix.py`，日志 `phase1_postfix.log`）：FG-01 两形态账本 None、follow_person=0；FG-02 拒绝后账本 None、follow=0；FG-03 停止+失败重武装后账本 None、A 旧续接 follow=0；FG-04 正常链路 user 武装→确认→follow=1→一次性清零→新用户轮重新武装授权（fresh authority）→急停工具不受影响。

## 6. 完整测试结果

- **FINAL-GATE 新增**：phase-1 复现 4（修复后转闭合断言）+ 矩阵 FG-01..04 + T05（停止后迟到/拒绝确认不得恢复授权）+ T06（无结构化旧式技能返回不产生授权）= **10/10 PASS**。
- **全量回归（navigation/experimental 全目录）**：**202 passed, 0 failed**（3 deselected 为需真实模型/MuJoCo 的 M0 期用例，设计即不选）。
- **perceive_loop_skill 测试**：2/2 PASS（技能改动自身无回归）。
- **mcp 套件**：62 passed，6 failed —— **该 6 项在未修改基线树上同样失败**（"LCM handler thread failed to start within 5s"，环境性传输故障，经 git stash 对照验证，非本轮回归；与运行栈共存环境有关，记录在案）。
- **ruff**：仅 main 既有 2 项（RUF001 全角标点紧急停止词表，未触碰）；mypy：仅 main 既有 2 项（`init_chat_model` 重载，位于未触碰的 `init_model`）。`git diff --check` 干净。
- 过程修正 2 个测试自身缺陷（FG-02 最初把两次武装写在两个脚本回合导致第二回合未执行；FG-04 的 MockModel 跨回合共享导致重武装回合重放已耗尽的响应——沿用 FINAL-RC T04 的重建图模式），均已如实入档。

## 7. 剩余风险（记录，未处理）

1. 无结构化武装确认的第三方技能将无法授权续接（保守方向；如需放开，需技能侧补 SkillResult）。
2. 账本仍为单槽、`_CONTINUATION_ARMING_PARAMS`/`_STOP_CANCELS_ARMING` 仍为映射表（前序遗留不变）。
3. MCP 套件 6 项环境性 LCM 失败待环境侧排查（与本轮代码无关）。
4. 上游 `move_to`/`execute_sport_command` CAP 标注缺口（AUTH-GATE 起记录，不变）。

## 8. 本地与远端完整 SHA

- 分支：`task/vln-m1-01b-final-gate`
- 修复提交：`62bf460`
- 报告提交：`2ffcffa`
- 本地 HEAD：`2ffcffacb1edf89763daaee0c65d30818d959632`
- 远端 HEAD：推送后经 `git ls-remote` 独立读取核对，要求与本地逐字节一致（见最终输出）
- 未合并、未推送 main、未用 `--force`；main 未动。

## 9. 提交数差异核对（GitHub 显示 18 vs 此前报告 24）

- `git rev-list --count main..HEAD` = **18**：自 M0 合并基线（main HEAD `95ebead`）起的严格分支增量。GitHub 比较即此口径，**正确**。
- 此前报告的 "24 个提交" 口径 = M0 周期 7 个提交（4670fbe、9a405e2、2864649、ca0e04a、823a931、0244d73 及计数口径内 M0 修复）+ M1 周期 17-18 个提交的跨周期累计，非 main..branch 严格增量。两数口径不同，均非虚报。
- **七层修复全部在最终分支内**（18 提交逐层核对）：M1-01（d02041a/bb28ee0）、M1-01B P0/P1（16a61b3/f5f1a21）、GATE（9f91a8c/91b5e30）、OBSERVE（37ddb68/962b427/edf8f9c）、OBSERVE-FOLLOWUP（83bf4a5/fbcf650）、AUTH-GATE（11ce81c/0637305）、AUTH-CLOSURE（76d795c/c1d5aa9）、FINAL-RC（1fd3c70/960418e）。加本轮 FINAL-GATE 两个提交后，本分支为 M1 全周期（M0 后）唯一完整收敛候选。

## 合并建议

**建议整体合并** `task/vln-m1-01b-final-gate`（HEAD 见 §8，`--no-ff`）。FINAL-GATE 是续接授权时序的最终收口层：授权必须由技能**实际接受**的武装产生。任何止于 FINAL-RC 的合入将保留本轮四链复现证实的授权铸出缺陷。
