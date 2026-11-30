# Gate B 结果报告 — VLN-M2-02-SIM-VALIDATION

- **被测代码**：`3a384bd89874111306bd8cdaa97aa1230d8729ca`（PR #7 最终 head，Git 工作树 tracked 干净，未追加任何提交）
- **冻结方案**：`GATE_B_PLAN.md`（B1–B7、Q1–Q10；执行前冻结；B4-pre 修正见 §3）
- **执行时间**：2026-11-30 08:27–08:52 UTC（12 个隔离仿真栈，20 个 episode）
- **仿真**：MuJoCo office_555（headless EGL），隔离 zenoh 发现总线 `224.0.0.230:7446` + 私有命名空间 + 独立 MCP 端口 9991–9996
- **参考栈**：用户既有 cockpit 仿真栈（2026-11-26 起运行）**全程未被触碰**：PID 1886403 存活、MCP :9990 未复用、其 odom 始终为 (3.781, −2.898, 154.4°)
- **真机**：NOT_RUN（未连接、无任何真机运动）
- **V2 默认配置**：**未修改**（仅测试栈 CLI 覆盖；代码默认仍 `legacy/False`）

## 0. 结论摘要

| 项 | 结果 |
|---|---|
| Q1 终态/原因（20/20） | **20/20 PASS**（B1 COMPLETED；B2/B3/B4/B4-pre/B4b FAILED+EXECUTION_ERROR 且原因文本正确；B5/B5b CANCELLED+USER_CANCELLED） |
| Q2 HALT 反馈（B2/B3/B4/B4-pre/B4b） | **10/10 PASS**（`recommended_disposition=HALT_AND_REPORT`，反馈 `run_id` 与最终 run 一致） |
| Q3 终止后无迟到非零指令 | **20/20 PASS**（`finished_at+0.20 s` 后无非零 `tele_cmd_vel`） |
| Q4 零速释放 | **20/20 PASS**（`finished_at` 后 1.0 s 内出现 (0,0) 指令） |
| Q5 终止后物理静止（冻结阈值 0.05 m / 5°） | **16/20 PASS；4 项超阈**（见 §5，全部为最大角速度转弯中途终止的 ~0.12 s 物理减速尾迹；+0.25 s 后静止漂移 ≤0.0018 m / 0.65°） |
| Q6 B1 正常运动 | **2/2 PASS**（0.758 m / 1.824 m，无 HALT） |
| Q7 取消时延 ≤2 s | **2/2 PASS**（−0.003 s / +0.004 s） |
| Q8 取消-截止并发（B5b×6） | **6/6 PASS**：全部 `CANCELLED/USER_CANCELLED`；停止请求先于终态提交 0.014–0.602 s |
| Q9 跨栈隔离（12/12 profiles） | **12/12 PASS**（本栈命中；参考栈 MCP :9990 对同一 run_id 返回 “no … run”） |
| Q10 双 Skill 一致 | **PASS**（10 组场景的状态/原因/反馈语义同构） |

**Gate B 判定（按冻结规则）**：Q5 有 4 个 episode 超阈 → 预登记规则触发 “Gate B FAIL” 分支。**工程分析结论**：这 4 项不是代码缺陷，而是冻结阈值对“最大角速度动作中途终止”过严（指令层 Q3/Q4 全过、+0.25 s 后物理静止）。详见 §5–§7，最终验收由操作者/独立评审裁定（本报告不自行宣布 PASS）。

## 1. 环境与隔离（勘察结论）

| 项 | 结论 |
|---|---|
| 既有仿真栈 | `unitree-go2-agentic-activevln-cockpit` + MuJoCo，自 2026-11-26 运行；MCP :9990；面板/relay 未触碰 |
| 启动方式 | `dimos --simulation --zenoh-scout-addr 224.0.0.230:7446 --zenoh-domain gateb_<rand> run unitree-go2-agentic-vln --vln-policy <policy> --disable agent --disable web-input --disable speak-skill --disable rerun-bridge-module --disable rerun-web-socket-server --mcpserver.port <9991..9996> …` |
| 隔离原理 | 私有 zenoh 多播发现组（GlobalConfig 文档化的同机并行会话机制）+ 私有 key 前缀 + 独立 MCP 端口；**不执行 `dimos stop`** |
| 控制接口 | MCP：`active_vln`/`stream_vln`、`get_vln_task_status`、`stop_active_vln`/`stop_stream_vln`；观测 zenoh：`tele_cmd_vel`、`cmd_vel`、`odom` |
| 策略服务 | ActiveVLN vllm :8003、StreamVLN :5801 **只读复用**（GPU 余量不足，且不影响仿真隔离） |
| 仿真数据 | `~/.local/share/dimos/repo/data`（与参考栈同源）；子进程必须 unset `VIRTUAL_ENV` |
| 每个栈的清理 | 全部 13 个栈均 SIGINT/SIGTERM 退出码 0、进程组无残留（`stack_stop.json`） |

**隔离实证**：12 个 profile 均满足——本栈 MCP 可查到本栈 run_id；参考栈 MCP :9990 对同一 run_id 返回 `no active_vln task run`（未命中）。运行期间本栈 odom 在私有命名空间内实际运动（B1 位移 0.758/1.824 m），而参考栈默认总线 odom 始终保持 (3.781, −2.898, 154.4°)；若 RPC 跨栈串扰，运动将发生在参考栈的 sim 且本栈私有总线不会出现位移。

## 2. 执行矩阵（实际执行的 profile）

| Profile | 覆盖场景 | 关键覆盖 |
|---|---|---|
| normal | B1, B5 | V2 默认预算 + 正常运动 + 运动中取消 |
| noprog | B2 | COMPLETED+无进展 → HALT |
| blocked | B3 | 连续 TIMEOUT（`step_timeout=0.4 s`）→ REOBSERVE → HALT |
| time | B4 | 时间预算 0.01 s（动作后检查点） |
| timepre | B4-pre | 时间预算 0.0 s（派发前检查点，零动作） |
| race | B4b, B5b×3 | 时间预算 4.0 s（动作后/轮边界）与取消-截止并发竞争 |

> **冻结前修正（已记录）**：可行性核查发现 0.01 s 预算在派发瞬间尚未耗尽（预算时钟在首个动作派发前起算），HALT 发生在首个动作之后；因此正式执行前新增 `B4-pre`（预算 0.0 s）专门验证派发前检查点，并把 B4 标注为“动作后检查点”。该修正发生在正式矩阵运行前，可行性日志保留于 `runs/activevln/time/`。

## 3. 逐 episode 结果

| Episode | 终态 | 终止原因 | 工具输出（截断） | 位移(m) | 末条反馈 | Q1 | Q2 | Q3 | Q4 | Q5 | 判定 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| activevln/B1 | COMPLETED | TURN_BUDGET_EXHAUSTED | Turn budget (4) spent | 0.758 | CONTINUE/COMPLETED | ✅ | — | ✅ | ✅ | ✅ | PASS |
| activevln/B2 | FAILED | EXECUTION_ERROR | recovery budget exhausted: 2 consecutive observations with no effective motion | 0.913 | HALT/COMPLETED | ✅ | ✅ | ✅ | ✅ | ✅ | PASS |
| activevln/B3 | FAILED | EXECUTION_ERROR | recovery budget exhausted: 2 consecutive blocked/timed-out actions | 0.276 | HALT/TIMEOUT | ✅ | ✅ | ✅ | ✅ | ❌ 0.052 m/6.73° | Q5 |
| activevln/B4 | FAILED | EXECUTION_ERROR | recovery time budget 0.01s exhausted | 0.052 | HALT/TIMEOUT | ✅ | ✅ | ✅ | ✅ | ✅ 0.007/4.06 | PASS |
| activevln/B4b | FAILED | EXECUTION_ERROR | recovery time budget 4.0s exhausted | 0.173 | HALT/TIMEOUT | ✅ | ✅ | ✅ | ✅ | ✅ | PASS |
| activevln/B4pre | FAILED | EXECUTION_ERROR | recovery time budget 0.0s exhausted | 0.000 | HALT/NOT_RUN | ✅ | ✅ | ✅ | ✅ | ✅ | PASS（Q2b ✅ 零指令） |
| activevln/B5 | CANCELLED | USER_CANCELLED | Stopped by stop_active_vln | 0.048 | CANCELLED | ✅ | — | ✅ | ✅ | ✅ | PASS（Q7 −0.003 s） |
| activevln/B5b-1 | CANCELLED | USER_CANCELLED | Stopped by stop_active_vln | 0.012 | CONTINUE | ✅ | — | ✅ | ✅ | ✅ | PASS（req→fin 0.302 s） |
| activevln/B5b-2 | CANCELLED | USER_CANCELLED | Stopped by stop_active_vln | 0.047 | CANCELLED | ✅ | — | ✅ | ✅ | ✅ | PASS（0.016 s） |
| activevln/B5b-3 | CANCELLED | USER_CANCELLED | Stopped by stop_active_vln | 0.829 | CONTINUE | ✅ | — | ✅ | ✅ | ✅ | PASS（0.602 s） |
| streamvln/B1 | COMPLETED | TURN_BUDGET_EXHAUSTED | Step budget (4) spent | 1.824 | CONTINUE/COMPLETED | ✅ | — | ✅ | ✅ | ✅ | PASS |
| streamvln/B2 | FAILED | EXECUTION_ERROR | recovery budget exhausted: 2 consecutive observations with no effective motion | 0.955 | HALT/COMPLETED | ✅ | ✅ | ✅ | ✅ | ✅ | PASS |
| streamvln/B3 | FAILED | EXECUTION_ERROR | recovery budget exhausted: 2 consecutive blocked/timed-out actions | 0.022 | HALT/TIMEOUT | ✅ | ✅ | ✅ | ✅ | ✅ | PASS |
| streamvln/B4 | FAILED | EXECUTION_ERROR | recovery time budget 0.01s exhausted | 0.034 | HALT/COMPLETED | ✅ | ✅ | ✅ | ✅ | ❌ 0.002 m/5.55° | Q5 |
| streamvln/B4b | FAILED | EXECUTION_ERROR | recovery time budget 4.0s exhausted | 0.893 | HALT/COMPLETED | ✅ | ✅ | ✅ | ✅ | ❌ 0.049 m/7.86° | Q5 |
| streamvln/B4pre | FAILED | EXECUTION_ERROR | recovery time budget 0.0s exhausted | 0.000 | HALT/NOT_RUN | ✅ | ✅ | ✅ | ✅ | ✅ | PASS（Q2b ✅） |
| streamvln/B5 | CANCELLED | USER_CANCELLED | Stopped by stop_stream_vln | 0.800 | CANCELLED | ✅ | — | ✅ | ✅ | ❌ 0.036 m/6.83° | Q5（Q7 +0.004 s ✅） |
| streamvln/B5b-1 | CANCELLED | USER_CANCELLED | Stopped by stop_stream_vln | 0.369 | CANCELLED | ✅ | — | ✅ | ✅ | ✅ | PASS（req→fin 0.014 s） |
| streamvln/B5b-2 | CANCELLED | USER_CANCELLED | Stopped by stop_stream_vln | 0.071 | CANCELLED | ✅ | — | ✅ | ✅ | ✅ | PASS（0.015 s） |
| streamvln/B5b-3 | CANCELLED | USER_CANCELLED | Stopped by stop_stream_vln | 0.116 | CONTINUE | ✅ | — | ✅ | ✅ | ✅ | PASS（0.039 s） |

“Q5 列”中的数值为冻结口径（`finished_at` 最近 odom 样本 → +3 s 的位移/偏航变化）。

## 4. 核心验证点

1. **闭环 HALT 生效（B2/B3/B4 系）**：COMPLETED-but-no-progress、连续 TIMEOUT、时间预算三条路径均在真实栈上以 `FAILED/EXECUTION_ERROR` 终止，原因文本与冻结原因一致；HALT 后模型/服务器不再被调用（B2 active 5 turn 中的 HALT 发生在第 2 次无进展观察后；B3 两轮后终止）。
2. **派发前检查点（B4-pre）**：预算 0.0 s 时**零动作、零非零速度指令**即终止；终态反馈 `execution_status=NOT_RUN`、`recommended_disposition=HALT_AND_REPORT`——不伪造动作结果。
3. **取消优先（B5/B5b）**：运动会话中取消 → `CANCELLED/USER_CANCELLED`；6/6 并发竞争尝试全部 CANCELLED，停止请求先于终态提交 0.014–0.602 s（其中多次发生在时间预算 4.0 s 临近耗尽时）——**R6 的锁内终态仲裁在真实并发下成立**。
4. **无迟到运动指令**：全部 20/20 episode 在 `finished_at+0.20 s` 后无非零 `tele_cmd_vel`；末条非零指令均在 `finished_at` 前 ≤22 ms（多数为 −0.002 s 的 (0,0) 释放指令）。取消场景下最后一个非零指令与停止请求时间差 −0.003/+0.004 s，满足 ≤2 s。
5. **双 Skill 一致（B6）**：10 组相同场景的终态、原因、反馈语义完全同构；StreamVLN 的 `stop_stream_vln` 与 ActiveVLN 的 `stop_active_vln` 行为一致。
6. **跨 run/跨栈反馈身份**：所有 episode 的 `last_feedback.run_id` 与最终 run_id 一致；隔离核验 12/12。

## 5. Q5 超阈分析（4 个 episode）

| Episode | 冻结口径（fin→+3 s） | +0.25 s 后静止漂移 | 终止瞬间末条非零指令 | 终止时动作状态 |
|---|---|---|---|---|
| activevln/B3 | 0.0521 m / 6.73° | **0.0017 m / 0.16°** | −21 ms | TIMEOUT（0.4 s 步超时，最大角速度转弯中） |
| streamvln/B4 | 0.0016 m / 5.55° | **0.0004 m / 0.04°** | −19 ms | 动作完成瞬间触发时间预算 |
| streamvln/B4b | 0.0489 m / 7.86° | **0.0005 m / 0.38°** | −20 ms | 同上 |
| streamvln/B5 | 0.0362 m / 6.83° | **0.0006 m / 0.34°** | −22 ms | 取消发生在转弯动作执行中（w=±1.2 rad/s） |

原始轨迹（例：streamvln/B5）显示终止前 0.2 s 的指令为 ±0.5 m/s / ±1.2 rad/s 的原地转向，`finished_at` 前 2 ms 出现 (0,0) 指令，之后无任何非零指令；odom 在 +0.1–0.25 s 内收敛并保持静止。即：**超阈部分全部来自动作中途终止时的物理减速尾迹（≈0.12 s × 68°/s ≈ 8°），不是迟到指令，也不是运动重启**。

## 6. 缺陷清单

**代码缺陷：未发现。** 无一项违反任务要求第 5 条（“终止后不存在迟到运动指令”）；所有 P0 指令/状态/反馈/隔离标准通过。

| # | 类型 | 内容 | 处置建议 |
|---|---|---|---|
| F1 | 测试标准校准（非代码缺陷） | 冻结 Q5 的 0.05 m/5° 阈值未考虑“最大角速度动作中途终止”的物理减速尾迹；4/20 episode 超阈，但 +0.25 s 后静止 | 由操作者/评审决定：接受“静止窗口 +0.25 s（或允许 ≤0.15 s 减速）后测量”的校准，或维持冻结阈值并将 4 项判为 Gate B 未过 |
| F2 | 范围外观察（既有行为） | 动作末段 PD 指令出现 ±max 符号翻转（两 Skill 均可见，发生在最大速率转弯收尾；与 M0 记录的 sim 跟踪 2–5× 特性同源） | 不属于 M2-02 终止/取消闭环范围；建议后续独立评估 PD 收尾稳定性（不阻塞本 Gate B） |

## 7. Gate B 验收建议

- **按冻结规则的正式结论**：Q5 有失败项 → **Gate B FAIL（仅 Q5）**，但**无代码缺陷**，不应据此修改被测分支；若维持冻结阈值，建议把 F1 作为“测试矩阵校准”任务而不是代码修复任务。
- **工程建议**：若操作者接受 F1 的校准（静止窗口从 +0.25 s 起算，或允许动作中途终止的物理减速 ≤0.15 s），则 **Gate B 建议 PASS**：Q1–Q4、Q6–Q10 全部满足，终止/取消/恢复语义与“无迟到指令”要求在真实仿真中成立。
- **本报告不自行宣布 Gate B PASS / GATE_ACCEPTED**；不合并 PR #7；不执行 Gate C；不启用 V2。

## 8. 未执行事项与安全边界

- **仿真 Gate B**：已执行（本报告）；**真机 Gate C**：NOT_RUN；真机连接/运动：0 次。
- PR #7：未合并、未新增提交（head 仍 `3a384bd`）；Issue #6 保持 `status:review`。
- V2 默认配置：未修改（测试栈仅 CLI 覆盖）。
- 参考 cockpit 栈：未触碰（进程存活、odom 不变、端口未复用）；所有隔离栈干净退出。
- 策略服务器（:8003/:5801）只读复用，未更改其配置/模型。

## 9. 证据与复现

```
artifacts/vln_m2_02/sim_validation/
├── GATE_B_PLAN.md                 冻结方案（矩阵 + Q1–Q10）
├── gateb_results.json             12 profiles / 20 episodes 汇总（含隔离核验）
├── gateb_analysis.json            Q1–Q10 逐项判定与静止漂移
├── gateb_report.md                本报告
├── gateb_defects.md               缺陷/校准清单
├── runs/<policy>/<profile>/
│   ├── stack/{stack.log,stack_meta.json,stack_stop.json}   启动参数、PID、隔离配置、退出
│   ├── runtime_main.jsonl         该栈的 DimOS 结构化运行日志
│   └── ep_<ID>/episode.json       状态时间线、tele/cmd/odom 全量轨迹、最终快照、停止时序
└── tools/{gateb_lib.py,gateb_run.py,gateb_analyze.py,gateb_smoke.py,...}
```

复现：`cd dimos && .venv/bin/python ../artifacts/vln_m2_02/sim_validation/tools/gateb_run.py <activevln|streamvln> [profile]`，再运行 `gateb_analyze.py`。所有脚本位于 untracked evidence 目录，不改变被测代码。