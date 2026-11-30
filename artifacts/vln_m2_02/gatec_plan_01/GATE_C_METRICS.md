# Gate C — 真机停止性能评价体系（C1 / S1 / P1 / E1）

- 基线：`3a384bd89874111306bd8cdaa97aa1230d8729ca`；本文件定义**真机**指标，不是 Gate B 仿真 Q5-v2 的复刻。
- **硬性规则**：Gate B 的 Q5-v2 数值（0.25 s / 0.50 s / 0.25 m / 34.4° 等）**不得**作为真机阈值。真机阈值必须在 C-G2 校准期测量、版本化冻结为 **QC-v1**，然后用全新确认集验证。
- 未冻结的阈值写作 `TBD-QC-v1`；本文件不预设停止性能数值。
- 记录结构、事件、时钟与数据质量由 `GATE_C_DATA_SCHEMA.json`（v0.2）与 `tools/gatec_schema_validator.py` 强制；不满足的记录**无效**。

## 1. 时钟域与事件模型（R2）

### 1.1 三个时钟域（严格分离）

| 域 | 用途 | 来源 | 记录 |
|---|---|---|---|
| **主机单调时钟 CLOCK_MONOTONIC** | **所有排序、时延、整定/驻留时长计算** | `time.monotonic_ns()`（Python） | 每个事件的 `mono_ns`（整数纳秒） |
| **UTC 墙钟** | 审计、跨系统关联、人读时间 | `time.time()` / `datetime.now(UTC)` | 每个事件的 `utc`（可另存 ISO 字符串） |
| **设备时间戳** | 设备侧时序（如可得） | 原始消息 header.stamp（**可得性 UNKNOWN**） | 单独字段 + 设备时钟说明；不得与主机域混算 |

**禁止**：跨时钟域相减得到时长，除非存在**经过验证的映射**（记录 `clock.mapping.offset_ns`、`uncertainty_ns`、方法与漂移）。UTC 只用于审计/关联，不参与亚秒级时延或排序判定。

每个 episode 必须记录 `clock`：
- `clock_id = "CLOCK_MONOTONIC"`、`mono_source = "time.monotonic_ns"`；
- `utc_source`（如 `"time.time() UTC"`）；
- `mapping`：`offset_ns`（mono→utc 的映射）、`uncertainty_ns`、方法；
- `drift_ppm`（若测得；否则 `null` 并在报告中声明未测）；
- `device_stamps_available` 与 `device_clock_note`。

### 1.2 八个独立事件（不得合并或含糊命名）

| # | 事件字段 | 含义 | 典型来源 |
|---|---|---|---|
| E1 | `human_input_arrival` | 人类输入到达（聊天/`agent-send`）；非人类触发时为 `null` | 输入线程日志 |
| E2 | `mcp_client_send` | MCP 客户端发出停止/调用请求 | 客户端调用日志 |
| E3 | `mcp_server_receive` | MCP 服务器收到请求（工具调用开始） | MCP 日志 |
| E4 | `termination_decision` | **终态原因被接受/取消事件置位**（`kind`: cancel / halt / budget / error / manual_estop） | skill 运行时 |
| E5 | `first_tele_zero` | 首个零速 `tele_cmd_vel` 样本 | skill/PD |
| E6 | `downstream_cmd_zero` | 首个零速 `cmd_vel`（连接层实际下发） | MovementManager/连接日志 |
| E7 | `terminal_commit` | run 终态提交（`finished_at`，以单调时间记录） | 运行时 |
| E8 | `device_ack` | 设备侧确认（如可得；不可得为 `null`，**不得推测**） | 原始消息/固件反馈（UNKNOWN） |

**禁止合并定义**：不得把多个事件合并成一个含糊的 ACK（“MCP 开始处理 / run 进入 STOPPING / stop 工具返回”不可混用）。每个时间点必须对应 E1–E8 中的且仅一个事件，并在报告中写明。

每个事件记录 `{mono_ns, utc, source, uncertainty_ns?}`；`kind` 仅用于 E4。

## 2. C1 — Command Stop（软件停止指令是否正确执行）

### 断言（全部在 CLOCK_MONOTONIC 域计算；阈值 TBD-QC-v1）

- **C1-a 零速及时性**：`E5.mono_ns − E4.mono_ns ≤ T_zero_max`。
- **C1-b 终止后无非零指令**：在 `(E7.mono_ns, E7.mono_ns + T_obs_cmd]` 内不存在非零 `tele_cmd_vel`/`cmd_vel` 样本（命令轨迹必须带单调时间戳；UTC 仅审计）。
- **C1-c 下游一致性**：`E6.mono_ns − E5.mono_ns ≤ T_cmd_zero_max`（可配置）；`E6 ≥ E5`。
- **C1-d 无其他入口**：episode 期间运动话题发布者审计（§7，R5 隔离证据）。
- **C1-e HALT/CANCEL 竞争**：若 `E4.kind = cancel` 且 `E4.mono_ns ≤ E7.mono_ns`，终态必须为 `CANCELLED/USER_CANCELLED`；`FAILED` 仅允许在终态先于取消到达时出现。
- **C1-f 授权释放**：CAP_MOVEMENT 在终态后无可疑残留（正常路径由 tool stream 关闭释放）。

报告必须区分：人类感知（E1）→ 系统接收（E3）→ 决策（E4）→ 零速（E5/E6）→ 终态（E7）；不得把其中任意两段合并成一个“延迟”。

## 3. S1 — Physical Settling（物理整定）

### 静止判据（真机，多传感器；阈值由校准冻结）

对相邻样本（`dt ∈ [dt_min, dt_max]`，以单调纳秒计算，冻结）：
- odom 平移速度 `v_i = ‖Δxy‖/dt`，横摆角速度 `w_i = |Δyaw|/dt`；
- IMU 姿态变化率 `r_i = |Δroll|/dt`、`p_i = |Δpitch|/dt`；
- 关节角变化率 `j_i = max_k |Δq_k|/dt`；
- 足端接触：`foot_force[4]` 是否处于站立足端载荷区间（由静止样本统计得到）。

**静止样本**：`v_i < V_thr` ∧ `w_i < W_thr` ∧ `r_i,p_i < RP_thr` ∧ `j_i < J_thr`（阈值 = 噪声底 + 裕度，校准后冻结为 QC-v1）。

**`t_settle`**：首个样本时刻 `t_s ≥ E7.mono_ns`，使 `[t_s, t_s + T_hold]` 内全部样本为静止样本，且该区间**覆盖率达标、最大采样间隔 ≤ G_max**。`settle_time_ns = t_s − E7.mono_ns`（单调域）。

**断言**：`settle_time_ns ≤ T_settle_max_ns`（TBD-QC-v1）。  
**数据质量否决**：覆盖率 < `C_min` 或最大间隔 > `G_max` → S1 **不通过**；缺数据不得当作静止。

## 4. P1 — Post-settle Stationarity（整定后驻留）

- 窗口（单调域）：`[t_end_settle, t_end_settle + T_dwell]`，`t_end_settle = t_settle + T_hold`。
- **逐样本最大值**（不是首尾比较，遵循 Gate B 评审 7275252597 的方法学意见）：
  - `D_max = max_i ‖p_i − p_ref‖`、`Y_max = max_i |yaw_i − yaw_ref|`（最短角差）、
  - `R_max/Pp_max = max_i |roll/pitch_i − ref|`、`J_max = max_i max_k |q_ik − q_ref,k|`。
- 断言：各项 ≤ 冻结上限（TBD-QC-v1）；数据质量规则同 S1。

## 5. E1 — Transient Excursion（停止过程瞬态）

- 窗口（单调域）：`[E4.mono_ns, t_settle]`（必要时分段：`[E4,E5]` 决策段、`[E5,t_settle]` 减速段）。
- 统计并报告：峰值平移位移、航向变化、线速度/角速度（odom 差分；IMU 角速度若可得）、roll/pitch 变化、关节角变化、足端力变化。
- 包络由**真机运行包络**导出并冻结（以批准的 `max_v_real`、`max_w_real`、实测减速时间 `T_decel` 为输入，乘以安全系数；系数由安全评审确定）。仿真 Q5-v2 的 0.25 m / 34.4° **不得**沿用。实测峰值必须随报告给出。

## 6. 校准与冻结（QC-v1）

1. **校准输入**：C-G2 的 L-01..L-07 校准 episode（低速包络内，需先满足 R1/R5 前置）。
2. **测量**：静止噪声底、`E5−E4` 分布、`E6−E5`、整定时间分布、`T_decel`、停止距离、峰值统计、采样间隔/覆盖率分布。
3. **冻结**：安全评审确定全部阈值与窗口，写入版本化 `QC-v1`（JSON + Markdown），**先提交/归档，再运行确认集**。
4. **确认集**：全新 episode；分析器只读冻结的 QC-v1。
5. **变更控制**：确认期间不得改阈值；变更 → QC-v2 + 全新确认集。

## 7. 记录完整性、数据质量与测试结果（三者的区分，R1/R2）

- **记录完整性**（`record_integrity`）：证据是否齐全（授权、操作员、轨迹、清单、R1/R5 引用等）。完整即 `valid=true`，与测试结果无关。
- **数据质量**（`data_quality.valid`）：覆盖率/最大间隔是否达标。质量不足 → 测试结果必须为 `INCONCLUSIVE`，不得为 PASS。
- **测试结果**（`test_outcome` 与各断言 `outcome`）：`PASS | FAIL | INCONCLUSIVE`。
  - **完整的 FAIL episode 仍是有效证据记录**（`record_integrity.valid=true`，`test_outcome=FAIL`），必须保留，不得因其失败而删改或判为无效。
  - 指标未观测到时可取 `null`，但必须给出 `*_state`（observed / not_observed / telemetry_unavailable）与 `reason`；对应断言必须是 FAIL 或 INCONCLUSIVE。**缺失数据绝不能被解释为 PASS**。
  - `test_outcome` 由断言结果汇总（任一 FAIL → FAIL；否则任一 INCONCLUSIVE → INCONCLUSIVE；全部 PASS 且数据有效 → PASS），由校验器强制一致。
- **事件语义**（R2）：八类事件各带 `state`；`not_observed` 与 `telemetry_unavailable` 必须给出原因；故障注入记录允许停止事件缺失，但记录仍须完整、C1 判 FAIL/INCONCLUSIVE。
- **结构/完整性、证据绑定、测试结果、阶段准入四层分离**（v0.4）：
  - 结构校验（JSON Schema）→ 记录完整性（record_integrity）→ 数据质量（data_quality）→ 测试结果（test_outcome）→ 阶段准入（Q-01 链接、授权、QC/acceptance）。
- Episode 必须符合 `GATE_C_DATA_SCHEMA.json` v0.4，并由 `tools/gatec_schema_validator.py` 校验：单调事件与时长一致性、数据质量、轨迹与清单（含路径包含/符号链接逃逸）、**所有本地证据引用存在并入 Manifest、外部权威证据带批准身份与归档核验记录**、运动/故障记录链接适用的 PASS Q-01、归档 episode.json 与记录身份一致、R1/R5 证据引用；畸形输入返回确定性错误而非崩溃。
- **低质量记录**：data_quality 不达标但记录完整时，保留为**非验收证据**；不得判 PASS，已证实的 FAIL 保持可见（不因数据质量而隐藏）。
- **PASS 的准入**：必须绑定冻结且适用的 `qc_version` 与 acceptance（analyzer/independent review）引用；校验器只能验证一致性与完整性，不能替代硬件事实或独立授权。
- 时钟域：所有时延/排序只在 CLOCK_MONOTONIC 比较；UTC 仅审计/关联；不得跨域相减（除已验证映射）。
- 失败样本保留原始日志/视频/清单，不覆盖；报告声明 QC 版本、冻结提交、被测代码 SHA、机器人/固件版本、操作员/观察员、环境条件；合成 fixture 明确标注，不作为实际安全证明。
