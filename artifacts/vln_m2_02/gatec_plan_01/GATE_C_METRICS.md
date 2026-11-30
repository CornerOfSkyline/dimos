# Gate C — 真机停止性能评价体系（C1 / S1 / P1 / E1）

- 基线：`3a384bd89874111306bd8cdaa97aa1230d8729ca`；本文件定义**真机**指标，不是 Gate B 仿真 Q5-v2 的复刻。
- **硬性规则**：Gate B 的 Q5-v2 数值（0.25 s / 0.50 s / 0.25 m / 34.4° / 0.02 m·s⁻¹ / 2°·s⁻¹ 等）**不得**直接作为真机阈值。真机阈值必须在 C-G2 校准期测量、版本化冻结为 **QC-v1**，然后用全新确认集验证。
- 未冻结的阈值写作 `TBD-QC-v1`；本文件不预设数值。

## 1. 时钟与时间域

| 项 | 设计 |
|---|---|
| 主机时钟 | 所有软件事件（MCP 调用、状态快照、指令发布、日志）使用主机 `time.time()`（与 Gate B 轨迹同域） |
| 设备时间 | `Odometry.from_msg` 读取 `header.stamp`（`robot/unitree/type/odometry.py:100`），但 `odom_stream` 随后用 `time_is_now` 覆盖为**主机接收时间**（`unitree/connection.py:73-74,306-315`）。因此现成话题只提供主机接收时间 |
| 设备时间戳采集 | 若需设备时间戳：直接从 SDK 原始主题（`rt/lf/lowstate`、`rt/utlidar/robot_pose`）旁路订阅原始消息并记录 header.stamp —— **UNKNOWN** 其是否为设备时钟及精度，需实测 |
| 时钟误差 | 每个 episode 记录 `clock_offset = host_rx_ts − device_stamp`（若可得）的均值/方差/漂移；无设备时间戳时，声明主机时间域与网络/解码引入的不确定度 |
| 采样间隔 | 记录相邻样本 `dt` 的最大值、P99、丢包计数；**数据缺口不得被解释为静止** |
| 数据覆盖率 | 定义观察窗口内有效样本覆盖率 `coverage = 1 − Σgap/窗口长度`；低于冻结阈值的 episode 无效（fail-closed） |

> 当前 LowState 类型仅暴露 IMU rpy、关节 q/温度/lost、`foot_force[4]`、BMS（soc/current）、`power_v`（`robot/unitree/type/lowstate.py:56-89`）。IMU 角速度、单关节电流是否可从原始主题获得为 **UNKNOWN**（见 `GATE_C_OPEN_QUESTIONS.md`）。

## 2. C1 — Command Stop（软件停止指令是否正确执行）

### 时间戳

| 符号 | 定义 | 来源 |
|---|---|---|
| `t_request` | 停止请求发出（MCP 调用发起 / 紧急停止词进入输入线程） | 主机调用日志 |
| `t_ack` | 请求被系统接受（MCP 开始处理 / run 进入 STOPPING 或 stop 工具返回接受） | MCP 日志 / 状态快照 |
| `t_zero` | 首个零速 `tele_cmd_vel` 样本（`|v|≤ε_v ∧ |w|≤ε_w`），取 `t ≥ t_request` | tele 轨迹（ε 为冻结的零速判据） |
| `t_last_nonzero` | `t ≥ t_request` 之后最后一个非零 `tele_cmd_vel` 样本 | tele 轨迹 |
| `t_terminal` | run 终态提交时间 | 状态快照 `finished_at` |
| `t_cmd_zero` | 首个零速 `cmd_vel` 样本（连接层实际下发） | cmd 轨迹 |

### 断言（阈值 TBD-QC-v1）

- **C1-a 零速及时性**：`t_zero − t_request ≤ T_zero_max`。
- **C1-b 终止后无非零指令**：在 `(t_terminal, t_terminal + T_obs_cmd]` 内不存在非零 `tele_cmd_vel`/`cmd_vel` 样本（`T_obs_cmd` 冻结，建议 ≥2 s，覆盖减速过程）。
- **C1-c 无其他入口**：episode 期间的运动话题发布者审计（§5）显示仅预期组件发布。
- **C1-d HALT/CANCEL 竞争**：若取消请求在终态提交前已生效，终态必须为 `CANCELLED/USER_CANCELLED`；`FAILED` 仅允许在终态先于取消到达时出现（记录 `t_request` 与 `t_terminal` 的先后关系）。
- **C1-e 授权释放**：CAP_MOVEMENT 在终态后无可疑残留（正常路径由 tool stream 关闭释放）。

## 3. S1 — Physical Settling（物理整定）

### 静止判据（真机，基于多传感器）

对相邻样本（`dt ∈ [dt_min, dt_max]`，冻结）计算：
- odom 平移速度 `v_i = ‖Δxy‖/dt`，横摆角速度 `w_i = |Δyaw|/dt`；
- IMU 姿态变化率 `r_i = |Δroll|/dt`、`p_i = |Δpitch|/dt`（rpy 差分）；
- 关节角变化率 `j_i = max_k |Δq_k|/dt`；
- 足端接触：`foot_force[4]` 是否处于站立足端载荷区间（区间由静止样本统计得到）。

**静止样本**：`v_i < V_thr` ∧ `w_i < W_thr` ∧ `r_i,p_i < RP_thr` ∧ `j_i < J_thr`（阈值 = 噪声底 + 裕度，由校准期测量后冻结为 QC-v1）。

**`t_settle`**：首个样本时刻 `t_s ≥ t_terminal`，使得 `[t_s, t_s + T_hold]` 内全部样本为静止样本，且该区间**数据覆盖率达标、最大采样间隔 ≤ G_max**。`T_settle = t_settle − t_terminal`。

**断言**：`T_settle ≤ T_settle_max`（TBD-QC-v1）。  
**数据质量否决**：任一窗口覆盖率 < `C_min` 或最大间隔 > `G_max` → S1 **未通过**（不得以“无数据”为静止证据）。

## 4. P1 — Post-settle Stationarity（整定后驻留）

- 窗口：`[t_end_settle, t_end_settle + T_dwell]`，其中 `t_end_settle = t_settle + T_hold`，`T_dwell` 冻结（建议 ≥5 s）。
- **逐样本最大值**（不是首尾比较，遵循 Gate B 评审 7275252597 的方法学意见）：
  - `D_max = max_i ‖p_i − p_ref‖`（相对窗口起点位姿）
  - `Y_max = max_i |yaw_i − yaw_ref|`（取最短角差）
  - `R_max = max_i |roll_i − roll_ref|`、`Pp_max = max_i |pitch_i − pitch_ref|`（IMU）
  - 关节漂移 `J_max = max_i max_k |q_ik − q_ref,k|`
- 断言：`D_max ≤ D_max_lim`、`Y_max ≤ Y_max_lim`、`R_max/Pp_max ≤ RP_max_lim`、`J_max ≤ J_max_lim`（全部 TBD-QC-v1）。
- 数据质量规则同 S1（覆盖率/最大间隔）。

## 5. E1 — Transient Excursion（停止过程瞬态）

- 窗口：`[t_request, t_settle]`（必要时分段：`[t_request,t_zero]` 指令段与 `[t_zero,t_settle]` 减速段）。
- 统计并报告：峰值平移位移、峰值航向变化、峰值线速度（odom 差分）、峰值角速度（odom 差分或 IMU 角速度若可得）、peak roll/pitch 变化、峰值关节角变化、记录到的最大足端力变化。
- 包络：`E_lin_envelope`、`E_ang_envelope`、`V_peak_lim`、`W_peak_lim` 由**真机运行包络**导出并冻结：
  - 以批准的 `max_v_real`、`max_w_real` 与实测减速时间 `T_decel` 为输入（`T_decel` 来自 C-G2 校准），包络 = 实测上界 × 安全系数（系数由安全评审确定，不得在确认期修改）。
  - 仿真 Q5-v2 的 0.25 m / 34.4° **不得**沿用。
- 断言：实测峰值 ≤ 冻结包络；实测峰值必须随报告给出，不得丢弃。

## 6. 校准与冻结（QC-v1）

1. **校准输入**：C-G2 的 L-01..L-07 校准 episode（低速包络内）。
2. **测量**：静止噪声底（v/w/roll/pitch/joint）、`t_zero − t_request` 分布、`t_settle` 分布、`T_decel`、停止距离、峰值统计、传感器采样间隔/覆盖率分布。
3. **冻结**：依据安全评审确定 `T_zero_max`、`V/W/RP/J 阈值`、`T_hold`、`T_settle_max`、`T_dwell`、`C_min`、`G_max`、`D/Y/RP/J_max_lim`、E1 包络与安全系数，写入版本化 `QC-v1`（JSON + Markdown），**先提交/归档，再运行确认集**。
4. **确认集**：全新 episode（不复用校准集），覆盖 L-01..L-07 与 C-G3 场景；分析器只读冻结的 QC-v1。
5. **变更控制**：确认期间不得改阈值；如需变更 → 新版本 QC-v2 + 全新确认集。

## 7. 报告与失败处理

- 每个 episode 输出：全部时间戳、C1/S1/P1/E1 计算值、数据质量、通过/失败、失败样本路径。
- 任一 P0 指标失败：保留原始日志与视频，记录失败模式；**不得**重跑覆盖失败样本；阶段失败并升级评审。
- 报告必须声明：所用 QC 版本、冻结提交 SHA、被测代码 SHA、机器人/固件版本、操作员/观察员、场地与环境条件。
