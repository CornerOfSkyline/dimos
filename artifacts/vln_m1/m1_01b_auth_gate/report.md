# VLN-M1-01B-AUTH-GATE 验收报告

分支 `task/vln-m1-01b-auth-gate`（自 FOLLOWUP `fbcf650` 切出）· 提交 `11ce81c`
未推送、未合并、main 与既有分支未动、运行栈未触碰、无真实机器人操作、VLN 协议/PD/M0 数据零改动、未重写 LangGraph 执行器、未进 M1-02。先复现后设计再修改（阶段 1 证据先于一切代码变更）。

---

## 报告八项必答

### 1. 修复前绕过守卫的工具和调用证据

6 个工具全部绕过并到达 MCP（真实链路复现，逐工具审计行留痕）：`navigate_with_text`、`begin_exploration`、`start_patrol`、`follow_person`（真实 McpServer 下将铸能力令牌+后台任务）、`move_to`、`execute_sport_command`。完整对照表见 root_cause.md §一。

### 2. 修复后的运动工具覆盖矩阵

注册表驱动（tools/list 声明 movement+background 自动拦截：6 工具）+ 补充清单（未声明的 move_to/execute_sport_command）+ 停止前缀豁免（6+1 停止工具，含声明 movement 的 stop_active_vln）+ 回落白名单（无 meta 服务器）。全蓝图 24 工具覆盖清单见 design.md §一；未来带 CAP_MOVEMENT 的新技能零改动自动受保护（测试 M）。

### 3. 用户指令、工具结果、停止指令的授权规则

| 回合来源 | 运动启动工具 | 停止工具 | 观察/查询 |
|---|---|---|---|
| USER_COMMAND | **允许**（新 run_id，技能层照旧） | 允许 | 允许 |
| TOOL_RESULT（产物驱动） | **拒绝**（MCP tools/call=0，结构化拒绝文本） | **允许**（豁免先于一切） | **允许**（含连续观察循环） |
| RPC 线程 continuation | 显式 origin="user"（授权链=武装触发的用户指令） | 允许 | 允许 |
| 输入线程急停 | —（只调停止） | **允许**（与 _turn_origin 状态无关） | — |

### 4. 跨线程来源一致性检查

四线程边界逐一核查（design §三表）：RPC 线程的 continuation 修复前**继承循环线程当时的 origin**（实测串扰：产物回合期间触发 look_out_for→follow_person 会被误拒）——修复后显式 `origin="user"` 隔离；循环线程读写全部入 `_invocation_lock`；急停豁免不依赖 origin 状态（N：强制 tool_result 下 7 停止工具全通）；200 次并发读写压力无撕裂值。

### 5. 自动化测试结果

**257/257**（223 基线 + 阶段 1 审计 6 + A–O 28）；ruff/mypy 仅剩 main 既有两对；`git diff --check` 干净。过程中引入并修正的 6 项测试/实现缺陷全部入档（test_report §过程缺陷记录）。

### 6. 正常 observe 回归情况

零回归：图像可见性（OBSERVE 窗口层）完全未动；产物回合合法观察（含二次 observe 的图像再入队循环）显式测试放行；M0/M1-01/M1-01B/GATE/OBSERVE/FOLLOWUP 全部既有套件原样通过。

### 7. 遗留风险

1. `move_to`/`execute_sport_command` 未声明 CAP_MOVEMENT 是**上游技能标注缺口**——补充清单是本分支的显式补偿；建议上游给这两个技能补 `uses=[CAP_MOVEMENT]` 声明（届时补充清单自动冗余、无害保留）。
2. 补充清单仍是名字清单：若未来出现新的"未声明却运动"技能需手动登记（注册表已消除大头；结构性彻底解=上游标注纪律）。
3. continuation 的 `origin="user"` 语义依赖"触发技能由用户指令武装"这一约定——若未来允许技能自主触发 continuation，需重新评估该授权链（已在 design 注明）。
4. 50ms 容差、15s 年龄常量、硬 worker 死亡残留、24h RPC 兜底等前序遗留不变。

### 8. 是否建议整体合并

**建议整体合并**：`task/vln-m1-01b-auth-gate` 分支（HEAD `11ce81c`，含 M1-01B P0/P1、GATE、OBSERVE、FOLLOWUP、AUTH-GATE 全链 14 个提交）。理由：审计缺口真实且已实证修复；A–O 全矩阵+257 回归零失败；每层修复都以真实链路证据为先导。合并顺序无选择余地——分支为线性叠加，`--no-ff` 合入即含全部四层。**单独合入任何中间层都会引入已知缺陷**（GATE=丢图、OBSERVE=重复运动门、FOLLOWUP=授权覆盖缺口），AUTH-GATE 是当前的最终收敛层。

等待独立审核。
