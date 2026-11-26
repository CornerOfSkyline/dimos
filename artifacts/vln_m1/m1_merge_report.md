# VLN-M1-MERGE 合并报告

合并源：`task/vln-m1-01b-stop-race` → 目标：`main`（`--no-ff`）

## 1. 合并前两个分支的完整 SHA

- 合并前 main：`95ebeadb381a8d7d3b0e7a72ca771e568a79801f`（与预期一致；远端独立读取一致）
- 合并源分支：`f8bc1dfc86ea5d896d36d4a12041f8d2b0d392ab`（与预期一致；远端独立读取一致）
- merge-base = main HEAD（main 为祖先，无分叉）
- 增量提交 22 = 预期（构成：M1-01 2 + M1-01B 各层 + FINAL-GATE + STOP-RACE，九层齐全逐层核对）

## 2. 合并范围与提交清单（22 提交，`--no-ff` 独立历史块，未 squash/未 cherry-pick/未重写）

```
f8bc1df docs(vln): M1-01B-STOP-RACE — acceptance report
1dad66f fix(agent): M1-01B-STOP-RACE — cancellation epoch
ee18731 docs(vln): M1-01B-FINAL-GATE — acceptance report
62bf460 fix(agent): M1-01B-FINAL-GATE — confirmed-arming ledger
960418e docs(vln): M1-01B-FINAL-RC — acceptance report
1fd3c70 fix(agent): M1-01B-FINAL-RC — ledger ordering/stop/one-shot/fallback
c1d5aa9 docs(vln): M1-01B-AUTH-CLOSURE
76d795c fix(agent): M1-01B-AUTH-CLOSURE — two indirect bypasses
0637305 docs(vln): M1-01B-AUTH-GATE
11ce81c fix(agent): M1-01B-AUTH-GATE — registry-driven motion authority
fbcf650 docs(vln): OBSERVE-FOLLOWUP
83bf4a5 fix(agent): OBSERVE-FOLLOWUP — product-turn motion guard
edf8f9c test(agent): M1-01B-OBSERVE — turn-window stub fields
962b427 docs(vln): M1-01B-OBSERVE
37ddb68 fix(agent): M1-01B-OBSERVE — turn-window semantics
91b5e30 docs(vln): M1-01B-GATE
9f91a8c fix(agent): M1-01B-GATE — call-liveness primary
527def3 docs(vln): M1-01B — root cause/design/test report
f5f1a21 fix(agent): M1-01B P1 — progress is telemetry
16a61b3 fix(agent): M1-01B P0 — provenance + stale gate
bb28ee0 docs(vln): M1-01
d02041a feat(vln): M1-01 — VLN task runtime/lifecycle/stale-run
```

## 3. 合并提交

- `--no-ff` 合并提交完整 SHA：`46b2b24bb0772478223d5a048b5c5ed2d407ac91`
- 54 文件，+9145/−121；M0 验收证据未改动（M0 artifacts 与提交原样保留）

## 4. 合并后测试结果（合并后 main 上执行）

| 套件 | 结果 |
|---|---|
| navigation/experimental 全量 | **204 passed / 0 failed**（3 deselected 为需真实模型/MuJoCo 的 M0 期用例，与历轮一致） |
| perceive_loop_skill | 2/2 |
| SR-01/SR-02 确定性并发 | 2/2（迟到武装确认不恢复授权、正常链路不受影响） |
| M1 生命周期/消息门控（message_lifecycle + gate_timing + vln_task） | 55/55 |
| ruff | 仅 main 既有 2 项（RUF001 全角标点紧急停止词表——M0 起未触碰） |
| mypy | 仅 main 既有 2 项（`init_chat_model` 重载——未触碰区域） |
| `git diff --check` | 干净 |

重点确认项（各层矩阵闭合断言在 204 内全部通过）：用户指令可启动 VLN ✓；observe 结果可被模型消费 ✓；产物回合不能重复启动运动 ✓；stop 始终可抢占 ✓；迟到武装确认不能恢复授权（SR-01）✓；用户有效武装的续接只执行一次 ✓；无 `_meta` 运动工具仍受保护 ✓。

既有 LCM 环境故障（MCP 套件 6 项 "LCM handler thread failed to start"，经 stash 对照在未修改树上同样失败）：**与合并无关**，环境性问题单独记录（FINAL-GATE 轮已证），本轮未引入任何新失败。

## 5. 既有非阻断技术债

1. 无结构化武装确认的第三方技能不获授权（保守方向，FINAL-GATE）。
2. 授权账本单槽 + 取消代次单计数器（单活动 lookout 约束下无歧义；多触发器需多槽，STOP-RACE 记录）。
3. `_CONTINUATION_ARMING_PARAMS`/`_STOP_CANCELS_ARMING` 映射表需随新工具登记。
4. 上游 `move_to`/`execute_sport_command` 未声明 CAP_MOVEMENT（AUTH-GATE 起记录）。
5. MCP 套件 6 项 LCM 环境故障（非回归）。
6. ruff/mypy main 既有两对（全角标点词表、init_chat_model 重载）。

## 6. 推送命令与结果

- 命令：`git push origin main`（合并后回归全过即执行，无需再确认）
- 结果（实测）：第 3 次尝试直连路由成功——
  ```
  To https://github.com/CornerOfSkyline/dimos.git
     95ebead..46b2b24  main -> main
  ```
  过程如实记录：前两次尝试直连 TLS 挂起（rc=124）、代理端口不通（连接被拒绝）；未凭退出码或"up-to-date"推断成功，最终以独立远端读取确认。无 `--force`。

## 7. 独立远端 SHA 核对证据

推送后独立执行（实测输出，逐字节一致）：
```
git rev-parse HEAD           -> 46b2b24bb0772478223d5a048b5c5ed2d407ac91
git ls-remote origin refs/heads/main
  -> 46b2b24bb0772478223d5a048b5c5ed2d407ac91	refs/heads/main
SHA-MATCH: local == remote
```

## 8. 最终工作区状态

- 分支：`main`；工作区干净（仅既有未跟踪备份目录，保留不动）。

## 9. M1 最终状态

**MERGED**（以 §7 双端 SHA 逐字节一致为准）。

## 报告提交

本报告另行提交（不修改生产代码），提交后再次推送并核对最终远端 SHA。
