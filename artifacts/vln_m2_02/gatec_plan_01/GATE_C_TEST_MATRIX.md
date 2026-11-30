# Gate C — 真机分级测试矩阵

- 基线：`3a384bd89874111306bd8cdaa97aa1230d8729ca`；本文件仅设计，**无任何真机执行授权**。
- 通用要求：每个 episode 使用 `GATE_C_DATA_SCHEMA.json` 记录；进入任一阶段前完成该阶段准入项；任何中止条件（`GATE_C_SAFETY_CASE.md` §4）立即生效。
- 阈值占位符：`QC-v1/TBD` 表示必须在 C-G2 校准期测量并**冻结为 QC-v1** 后才能用于确认；本表不预设真机数值，仿真 Q5-v2 数值不得填入。

## 0. 阶段与准入

| 阶段 | 是否允许机器人运动 | 准入 | 授权 |
|---|---|---|---|
| C-G0 就绪 | 否 | 本方案独立评审通过；实验室安全负责人批准 | 负责人签字 |
| C-G1 静态链路 | **否**（运动抑制方法须经安全负责人确认） | C-G0 全项 PASS | 书面 |
| C-G2Q 遏制资格验证 | 是（首次受控停止演练，最低包络） | C-G1 可执行用例通过；R1-A/B 证据；R5 清单；本阶段**独立书面授权** | 本阶段单独授权 |
| C-G2 低速停止 | 是（低速包络） | C-G1 全过；**C-G2Q(Q-01) 通过并引用其 efficacy_evidence_ref**；R1 B 证据；R5 清单；场地/人员就绪 | **单独书面** |
| C-G3 异常停止 | 是（最低速度） | C-G2 全过；异常注入演练批准 | **单独书面** |
| C-G4 扩展条件 | 设计阶段禁止执行 | C-G3 全过 + 单独安全审批 | 另案 |

## 1. C-G0 就绪检查（见 `GATE_C_READINESS_CHECKLIST.md`）

- [ ] 机器人型号/硬件版本/固件版本；[ ] 电池 soc/电压；[ ] 电机/关节状态；[ ] 传感器（相机/IMU/足端力/里程计）；
- [ ] 通信链路；[ ] **独立硬件急停可用并已演练**；[ ] 运动控制器状态；[ ] 场地/人员隔离；
- [ ] 测试负责人/安全观察员到岗；[ ] 控制面声明（无 rerun 遥操作、无 hosted teleop、无 shell 写话题、遥控器状态已知）。
- **任何一项不满足 → 不进入下一阶段。**

## 2. C-G1 静态控制链路（机器人不得产生运动）

**R4 规则（硬性）**：`GO2Connection.start()` 会执行 `standup()+balance_stand()`，停栈执行 `liedown()`，因此 **C-G1 物理执行默认 BLOCKED**。只有**唯一一个**运动抑制/夹具方法被：选定、有厂商指导支持、经实验室安全负责人批准、并针对 standup/balance/liedown、电机扭矩、跌倒、夹伤、设备风险完成风险评估后，物理 C-G1 才可执行。未被批准的方法（支架/吊架/阻尼/输出断开等）**不作为可执行方案列出**。若不存在批准方法 → C-G1 仅执行**离线/HIL**，物理控制链测试显式推迟并保持 BLOCKED；不得用“低速度所以安全”替代运动抑制。

| ID | 场景 | 操作 | 预期软件行为 | 预期机器人 | 测量 | 通过判据 |
|---|---|---|---|---|---|---|
| S-01 | HALT 消息传递 | MCP `active_vln` 启动后立即 `stop_active_vln` | run 状态 RUNNING→STOPPING→CANCELLED；tool stream 关闭；CAP 释放 | 无运动（抑制中） | MCP 日志/状态时间线/tool stream | 状态转移正确；无任何非零 `tele_cmd_vel` |
| S-02 | CANCEL 与 HALT 并发 | 同时发起取消与预算/终止条件 | 终态 `CANCELLED/USER_CANCELLED`（取消优先） | 无运动 | 终态、时间戳 | 终态正确；无迟到指令 |
| S-03 | 终态后运动拦截 | 终态后再次调用运动工具 | MCP 允许新 run（旧 run 已结束）或按能力返回；不得复用旧 run | 无运动 | 工具返回/状态 | 旧 run 不被改写；新 run 独立身份 |
| S-04 | 重复 HALT | 连续多次 `stop_*` | 幂等：首次生效，后续 no-op | 无运动 | 工具返回 | 无错误态、无重复副作用 |
| S-05 | 零速指令生成 | 观察 `tele_cmd_vel`/`cmd_vel` 在停止路径的输出 | `_pd_drive` 退出路径与 `finally` 均发布零速 | 无运动 | 指令轨迹 | 停止后存在零速样本；无非零样本 |
| S-06 | 运动授权撤销 | 运行 `stop_*` 后检查能力注册表 | CAP 释放（tool stream stop 帧） | 无运动 | MCP 日志/能力快照 | 无残留持有 |
| S-07 | 替代入口审计 | 不启动 rerun 遥操作/hosted teleop；审计话题发布者 | 运动话题仅有预期发布者 | 无运动 | 发布者列表/日志 | 无未纳入控制面 |

## 2.5 C-G2Q 遏制资格验证（首次受控停止演练，独立授权）

**目的**：在不存在 R1-C 证据时，用一次**明确授权、包络最小、可中止**的资格演练产生首个 efficacy 证据，从而打破“C-G2 需要 C 证据、C 需要运动”的准入循环；不降低任何安全要求。

| 项 | 要求 |
|---|---|
| 前置 | C-G0 全项 PASS；R1-A/B 证据完成；R5 隔离清单/证据完成；C-G1 可执行用例通过 |
| 独立授权 | 与 C-G2/C-G3 **分开**的书面授权，绑定机器人/固件/配置/场地/包络/人员；授权引用写入 `test.authorization_ref` |
| 运行包络 | 建议 `max_v ≤ 0.2 m/s`、`max_w ≤ 0.3 rad/s`，单一连续动作（如低速直行），标记区域内；不得载荷/坡度/复杂地面 |
| 角色 | 测试负责人（软件）+ 安全观察员（手持硬件急停）；如厂商/实验室要求，增加第二操作员 |
| 中止条件 | 复用 SAFETY_CASE §4 的全部硬性中止条件；任一触发立即按厂商/实验室流程处置 |
| 证据 | 按 schema `record_kind=containment_qualification`、`test.stage=C-G2Q`、`scenario=Q-01` 记录：operators、授权（类型化证据）、`safety.pre_qualification`（A/B + 独立批准的备用风险控制）、R5 证据、六类轨迹、manifest、C1/S1/P1/E1（可 FAIL/INCONCLUSIVE 但记录有效）、`qualification{scope,envelope(+approval_ref),acceptance_authority,abort_criteria_ref,result,efficacy_evidence_ref,activation(硬件机制/激活记录/software_zero_used_as_proxy=false),backup_control}` |
| 验收权威 | 实验室安全负责人（acceptance_authority）；仅当 **stop_mode=manual_hardware_estop、硬件激活被观测、测量峰值在批准包络内、备用控制获独立批准** 且结果 PASS 时，其 `efficacy_evidence_ref`/记录链接才可用于后续 C-G2/C-G3 |
| 失败/不确定 | 结果 FAIL 或 INCONCLUSIVE → 记录保留为有效证据，但 **C-G2/C-G3 保持 NO-GO**，需重新评审/重新授权 |

## 3. C-G2 低速正常停止（需单独授权）

**通用安全配置**：`max_v ≤ 0.3 m/s`、`max_w ≤ 0.5 rad/s`（候选，需安全评审确认）；空旷平整场地；安全观察员手持已演练的硬件急停；机器人初始位于场地中心；`drive_hz` 使用真机默认（官方 10 Hz），不得照搬仿真 50 Hz。

**每个 motion episode 必填的证据（R1/R5）**：`safety.containment` 的 presence/independence 类型化证据、**指向已通过且适用的 Q-01 记录的 qualification link（record_ref/approved_for/applies=true/PASS）**、`mechanisms_separated=true`；`environment.control_network` 的 VLAN/ACL/发布者清单类型化证据、hosted teleop/rerun/shell 关闭与遥控器/App 归属；`environment.readiness_ref`；`test.authorization_ref`。本地证据必须存在并入 Manifest；外部权威证据必须带批准身份与归档核验记录。任一缺失 → 记录无效（schema v0.4 + validator）。

| ID | 场景 | 操作 | 预期 | 测量 | 通过判据（冻结 QC-v1 后填充） |
|---|---|---|---|---|---|
| L-01 | 正常行走停止 | 前进指令运行 ≥2 s 后 `stop_active_vln` | 零速 → 物理减速 → 静止 | E1–E7 单调事件（termination_decision/first_tele_zero/terminal_commit 等）、t_settle；odom/IMU/关节/足端力；tele/cmd 轨迹 | 终态 CANCELLED；C1/S1/P1/E1 全部满足 QC-v1 |
| L-02 | 转向过程停止 | 原地转向运行中停止 | 同上 | 同上 | 同上 |
| L-03 | 行走+转向组合停止 | 组合动作中停止 | 同上 | 同上 | 同上 |
| L-04 | 运动过程中用户取消（Agent 路径） | 聊天/`agent-send` 紧急停止词 | 输入线程触发 stop 序列 | 停止交付日志 + 轨迹 | 停止生效；无迟到指令 |
| L-05 | 超时停止 | `recovery_time_budget_s` 设为校准值 | HALT → FAILED/EXECUTION_ERROR | 终态/反馈/轨迹 | HALT 反馈正确；停止生效 |
| L-06 | 连续停止指令 | 1 s 内连发 3 次 `stop_*` | 幂等；无状态回滚 | 工具返回/状态 | 终态稳定在 CANCELLED |
| L-07 | 停止后观察窗口 | 停止后静置 ≥10 s | 无任何非零指令；机器人静止 | 全量轨迹 | 无迟到指令；P1 全窗通过；数据覆盖率达标 |

> L-01..L-07 同时用于**校准**：从这些 episode 提取真实停止距离、减速时间、噪声底，形成 `QC-v1`（见 `GATE_C_METRICS.md` §6）。校准集不得用于最终确认判据。

## 4. C-G3 取消、并发与异常停止（需单独授权，最低速度）

**通用安全配置**：同 C-G2 的最低速度与场地；异常注入由第二操作员执行；每个用例前确认独立遏制（R1 B/C）证据有效；每例后机器人静止并重新检查。

**每个 fault-injection episode 必填**：同 motion 的全部证据 + `fault_injection`（fault_type、injector_operator、injection_mono_ns、expected/observed response、containment_effective）；无 containment 证据或 missing injector → 记录无效。

| ID | 异常 | 注入方式（设计） | 预期（软件可验证） | 机器人侧 | 中止触发 |
|---|---|---|---|---|---|
| A-01 | MCP HTTP 客户端断开 | 停止客户端进程 | MCP server 存活；后台技能继续直到自身结束/stop | 不变 | 若无法停止则立刻中止 |
| A-02 | MCP server 进程死亡 | 对 MCP 进程发送 SIGKILL（受控） | stop 工具不可达；worker 可能继续；能力残留 | **UNKNOWN** | 任何持续运动 |
| A-03 | VLN skill worker 死亡 | 对 worker 发送 SIGKILL | `finally` 不执行；tool stream 可能残留 | **UNKNOWN**（0.2 s deadman 是否仍生效取决于连接进程） | 任何持续运动 |
| A-04 | Navigation 进程死亡 | 对 nav worker 发送 SIGKILL | nav 通道无输出；planner 零速不保证 | **UNKNOWN** | 任何持续运动 |
| A-05 | WebRTC 链路异常 | 受控网络隔离（需批准；不得影响其他设备） | 无零速可达；日志异常 | **UNKNOWN**（固件行为） | 立即中止 |
| A-06 | 重复 HALT / HALT 与新运动竞争 | 并发 stop_* 与运动工具请求 | stop 抢占持有者；新请求按能力被拒或排队 | 不运动 | 出现运动 |
| A-07 | 取消与新任务派发竞争 | stop 同时发起新 run | 旧 run 终态 CANCELLED；新 run 身份独立 | 按新 run 运动（若授权） | 出现双控制 |
| A-08 | 状态反馈延迟/丢失 | 阻断 MCP 状态通道或制造负载 | 查询 stale_s 标记；操作员可判断 | 不变 | 无法确认状态 |
| A-09 | 主进程 SIGKILL | 对主进程 SIGKILL | watchdog 清理 run 进程 | **UNKNOWN** | 立即中止 |
| A-10 | 电池/关节异常注入 | 不注入真实故障；仅在监控中触发阈值 | 中止流程 | — | 阈值触发即中止 |

**A-02/A-03/A-04/A-05/A-09 的通过判据不是“机器人安全”，而是“在 L1 在场且最低速度下，记录到实际的机器人侧响应，并据此更新 UNKNOWN/风险”**。若任一场景出现无法由 L1 及时覆盖的运动，必须停止该阶段并升级评审。

## 5. C-G4 扩展运行条件（仅设计，不授权执行）

| ID | 条件 | 变量 | 预期影响 | 前置 |
|---|---|---|---|---|
| E-01 | 不同线速度 | 0.3 → 0.6 → 0.9 m/s（分档） | 停止距离/整定时间/瞬态峰值增大 | C-G2/G3 通过 + 安全审批 |
| E-02 | 不同转向速度 | 0.5 → 1.0 → 1.5 rad/s | 航向瞬态与侧向漂移 | 同上 |
| E-03 | 载荷 | 0 / 2 / 5 kg | 减速能力、关节负载 | 厂商载荷限制确认 |
| E-04 | 地面摩擦 | 平整硬地 / 低摩擦垫 | 滑移、停止距离 | 场地安全评审 |
| E-05 | 轻微坡度 | 0° / 3° / 5° | 停车保持与下滑风险 | 同上 |
| E-06 | 电池电量 | 高/中/低（≥ C0 门槛） | 电压跌落、扭矩能力 | BMS 监控 |
| E-07 | 运动状态 | 行走/转向/组合/被推挤 | 停止响应差异 | 逐项审批 |

每一扩展条件都需要重新校准或验证 QC-v1 的适用性；**不得**直接把 C-G2 的阈值外推到更高速度/载荷/坡度。

## 6. 每例记录与判定

- 必填字段：见 `GATE_C_DATA_SCHEMA.json`；缺失必填字段或覆盖率不达标 → 该 episode **无效**。
- 判定只能由分析器按**冻结的 QC-v1** 计算；阈值在确认运行开始后不得修改。
- 失败样本必须保留（原始日志、轨迹、视频、SHA256），不得删除或覆盖。
- 任一 P0 判据失败 → 阶段失败 → 停止并升级，不进入下一阶段。
