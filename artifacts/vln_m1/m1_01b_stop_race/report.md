# VLN-M1-01B-STOP-RACE 验收报告

分支 `task/vln-m1-01b-stop-race`（自 FINAL-GATE `ee18731` 切出）。
本轮仅解决停止与迟到武装确认之间的并发竞态。未改 Agent/LangGraph/MCP 架构，未改 VLN 模型与 PD 参数，运行栈未触碰。先以确定性并发复现取得修复前证据，再修改生产代码。

## 1. 基线

- 基线分支：`task/vln-m1-01b-final-gate`
- 基线完整 SHA：`ee18731b181d7d2cbd30db457330756244fb88c3`

## 2. 复现（修复前，确定性并发，真实 `_mcp_tool_call`/账本/续接）

`test_stop_race_phase1.py::test_sr01`（仅 MCP HTTP 为假件；两线程以 `threading.Event` 精确控制交错，无随机 sleep）：

- 线程 A（执行器线程形态，用户回合内）：`look_out_for(then=follow_person)` 阻塞在（假）MCP 返回前。
- 线程 B（输入线程停止形态）：`stop_looking_out` — 授权被清除 ✓（FINAL-RC 行为保持）。
- 释放线程 A：阻塞应答返回真实线上形态 `metadata.armed=true`。

修复前结果（`phase1_reproduction.log`）：**迟到确认重新铸出授权** — 账本回到 `'user_command'`，随后旧续接把 `follow_person` 送达 MCP 层。断言 `a late confirmed arming re-minted authority after the stop` 失败即证据。

根因：FINAL-GATE 的"调用后确认写入"没有与停止操作交叉校验——写入条件只看应答本身，不看请求发出后世界里是否已发生停止。

## 3. 修复（取消代次 / cancellation epoch）

`dimos/dimos/agents/agent.py`：

- 新增 `_continuation_cancel_epoch: int`（单调递增；`__init__` 置 0）。
- 武装请求**发起时**（用户回合分支内、调用前）：锁下 `epoch += 1` 并捕获 `arming_epoch`。
- 停止清除（`_STOP_CANCELS_ARMING`）：锁下清账本**并** `epoch += 1`——使所有在飞武装请求失效。
- 调用后确认写入：锁下**比较后写入**——仅 `当前 epoch == 请求时捕获的 epoch` 才写。停止只可能完整落在比较前或比较后（同一非重入锁的原子块），两种次序均安全。
- 一次性消费（`dispatch_continuation`）：消费时同样 `epoch += 1`，防止消费后迟到的重复确认复活已消费授权。

**锁序自检（任务 §2 要求）**：全程无锁内网络请求（`_mcp_request` 在锁块之间）；无嵌套锁读（保持先读后写模式）；epoch 读写全部在 `_invocation_lock` 内，跨线程递增原子；不引入新锁。一次性消费、工具门控、急停、strip、FINAL-GATE 确认条件全部不变。无提示词替代门控。

## 4. 修复前后时序

```
修复前（SR-01 复现）:
  A: 武装请求 ────────(阻塞)───────────┐
  B: 停止 ─> [清账本]                    │ 应答 armed:true
                                      ┌─┘
  A: ──────────────────────────────> [写账本=user]  ← 竞态：停止被推翻
  旧续接 ──> follow_person 执行（MCP=1）

修复后（epoch 守卫）:
  A: 武装请求 [捕获 epoch=N] ───(阻塞)───────┐
  B: 停止 ─> [清账本, epoch=N+1]                │ 应答 armed:true
                                           ┌─┘
  A: ─────────────────────────> 比较: N+1 != N ──> 不写
  账本保持 None；旧续接 ──> follow_person 拒绝（MCP=0）
```

正常链路不受影响（SR-02）：无停止交错时 `epoch` 保持相等，确认照常写入；续接执行一次；一次性消费后第二续接拒绝。

## 5. 测试结果

- **新增并发**：SR-01（竞态闭合）+ SR-02（正常链路）= **2/2 PASS**（修复前 SR-01 失败日志为复现证据）。
- **FINAL-GATE 全部**：phase-1 4 + 矩阵 6 = 10/10 PASS（正常武装/续接/重新武装/急停无回归）。
- **FINAL-RC / AUTH-CLOSURE / OBSERVE/FOLLOWUP 回归**：含于全量——navigation/experimental **204 passed / 0 failed**（3 deselected 为需真实模型/MuJoCo 的 M0 期用例）。
- **perceive_loop_skill**：2/2 PASS。
- **ruff**：仅 main 既有 2 项（RUF001 全角标点紧急停止词表，本轮未触碰该区域）；**mypy**：仅 main 既有 2 项（`init_chat_model` 重载，未触碰）；**`git diff --check`** 干净。
- 测试工具侧同步：各 `__new__` Agent 桩补 `_continuation_cancel_epoch = 0`（7 个测试文件，字段漂移的已知模式；顺带把 `_ClosureHarness`/`_AuditHarness` 欠缺的显式 `_continuation_authority = None` 一并补齐）。

## 6. 剩余风险（记录）

- epoch 为单计数器、账本为单槽：与既有"单活动 lookout"约束一致；多触发器并发武装需多槽+每槽 epoch（沿前序遗留记录）。
- `_STOP_CANCELS_ARMING` 映射表新增工具需登记（既有遗留不变）。
- MCP 套件 6 项环境性 LCM 失败（FINAL-GATE 轮已证为非回归，本轮未重跑全套，不在验收范围）。

## 7. 完整 SHA

- 修复提交：`1dad66f`
- 报告提交：`9f6bd55`
- 本地 HEAD：`9f6bd55c1f1d43adc8d934ec56ca7216ff84ce12`
- 远端 HEAD：推送后经 `git ls-remote` 独立读取核对，要求与本地逐字节一致（见最终输出）
- 未合并 main、未强推、不覆盖既有分支。

## 8. 最终合并建议

**建议整体合并** `task/vln-m1-01b-stop-race`（HEAD 见 §7，`--no-ff`，线性含 M1-01B 全部九层）。本轮再次证明前轮修复的边角会打开新的时序面：任何止于 FINAL-GATE 的合入将保留本轮确定性复现的停止推翻竞态。
