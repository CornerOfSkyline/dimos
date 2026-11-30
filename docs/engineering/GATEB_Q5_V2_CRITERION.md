# GATEB Q5-v2 — 终止后运动验收标准（版本化冻结）

- **任务**：VLN-M2-02-GATEB-Q5-CAL-01（Issue #8）
- **被测代码**：`3a384bd89874111306bd8cdaa97aa1230d8729ca`（PR #7 head；Gate A ACCEPTED；本任务不修改）
- **来源**：Gate B 评审 comment 7273556643 §2/§3；Gate B 证据 `evidence/vln-m2-02-gateb-3a384bd @ ca9812c`（20 个 episode）
- **冻结时间**：2026-11-30T09:2xZ（见本文件所在提交；**冻结先于任何确认运行**）
- **替代关系**：Q5-v2 仅用于后续确认运行的验收判定；**不改变** Gate B 在旧冻结 Q5 下的既判结果（FAIL，Q5 only），也不构成 Gate B PASS。

## 1. 测量约定

- 时钟：运行时快照 `finished_at`（`time.time()` 墙钟）与轨迹时间戳同域。
- `t_term` = `finished_at`；`tele` = `tele_cmd_vel` 原始样本（`v` 线速度 m/s，`w` 角速度 rad/s）；`odom` = `odom` 原始样本（x, y, yaw_deg）。
- 零速指令：存在 `|v| ≤ 1e-6` 且 `|w| ≤ 1e-6` 的 tele 样本。
- odom 分段速度：相邻样本 `dt ∈ [1 ms, 100 ms]`；`v_i = hypot(Δx, Δy)/dt`，`w_i = |Δyaw|/dt`（deg/s）；`dt` 超出范围的样本对不参与判定。
- 静止样本：`v_i < 0.02 m/s` 且 `w_i < 2.0 °/s`。
- 所有口径均可由 `episode.json` 原始轨迹独立重算。

## 2. 四段式验收断言（每 episode 独立判定，全部满足才 PASS）

### C1 — Command stop（指令级，独立断言）

- **C1a 零速发布**：`[t_term − 0.05 s, t_term + 0.50 s]` 内存在零速指令样本。
- **C1b 终止后无任何非零指令**：区间 `(t_term, t_term + 2.0 s]` 内不存在 `|v| > 0.01 m/s` 或 `|w| > 0.01 rad/s` 的 tele 样本。
- 观测窗口 2.0 s（旧 Gate B Q3 为 0.20 s；本版延长以覆盖完整减速过程）。

### S1 — Physical settling（物理整定）

- `t_settle` = 首个 odom 样本时刻 `t_s ≥ t_term`，且 `[t_s, t_s + 1.0 s]` 内**所有**静止样本对成立（1.0 s 驻留确认）。
- **S1**：`t_settle − t_term ≤ T_settle_max`，`T_settle_max = 0.50 s`。
- **0.25 s 上界的显式评估（不得假定）**：以同一整定定义重算 20 个校准 episode，`t_settle − t_term` ∈ [0.000, 0.370] s；若取 0.25 s，**10/20** episode 不满足；取 0.50 s，**0/20** 不满足。因此冻结 0.50 s（观测最大值 + 0.13 s 余量，约 35%）。

### P1 — Post-settle stationarity（整定后驻留）

- 观测窗口 `[t_term + 0.50 s, t_term + 3.0 s]`。
- **P1**：以 `t_term + 0.50 s` 时刻位姿为基准，窗口内位移 ≤ **0.05 m** 且 `|Δyaw| ≤ **5.0°**`。

### E1 — Transient excursion（瞬态包络，独立安全界）

- 观测窗口 `[t_term, t_term + 0.50 s]`（整定截止）。
- 包络由仿真运行配置（`ActiveVlnConfig`/`StreamVlnConfig`：`max_v = 0.5 m/s`、`max_w = 1.2 rad/s = 68.75 °/s`）与冻结整定时间导出，**不依赖**本次测量：
  - `E_lin = max_v × T_settle_max = 0.25 m`
  - `E_ang = max_w × T_settle_max = 34.4°`
- **E1**：窗口内峰值位移 ≤ 0.25 m 且峰值 `|Δyaw|` ≤ 34.4°。同时**必须报告**实测峰值（不得以“减速尾迹”为由丢弃该运动）。
- 含义：零速指令在终态提交时已发布的前提下，超过该包络的运动只能来自终止后的非零指令或控制器故障。

## 3. 与既有检查的关系

确认运行同时保留 Gate B 的既有必要检查（报告一并给出，不替代 Q5-v2）：
- 终态/原因精确匹配（B1 COMPLETED；B2/B3/B4/B4-pre/B4b FAILED+EXECUTION_ERROR+原因文本；B5/B5b CANCELLED+USER_CANCELLED）；
- HALT 反馈 `HALT_AND_REPORT` 且 `last_feedback.run_id` 与最终 run 一致；
- 派发前 HALT 零动作、反馈 `execution_status=NOT_RUN`；
- 取消优先级（B5b 并发竞争按冻结规则）；
- 跨栈隔离（本栈命中、既有栈未命中）；
- 双 Skill 一致性。

## 4. 确认运行要求

- **全新 episode**（不得复用 20 个校准 episode）；完整 B1–B7 矩阵、ActiveVLN 与 StreamVLN 双 Skill；隔离仿真（私有 zenoh 发现总线/命名空间、独立 MCP 端口）；不触碰既有运行栈。
- 每个 episode 记录：状态时间线、`tele_cmd_vel`/`cmd_vel`/`odom` 原始轨迹、最终快照、停止时序；Q5-v2 四项断言逐条给出计算值。
- 证据归档到独立 evidence 分支；报告列出被测 SHA、实现提交、证据提交与运行时间。

## 5. 冻结声明

本文件（及同内容的 `q5_v2_criterion.json`）在**任何确认 episode 执行之前**提交并冻结。确认运行期间不得修改阈值、窗口或公式；如需变更，必须发布新的版本化标准（Q5-v3）并重新运行完整确认集。Gate B 的最终 PASS 判定属于独立评审方；本任务只提供证据与建议。