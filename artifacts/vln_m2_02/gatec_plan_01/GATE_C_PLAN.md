# Gate C Plan — Unitree Go2 真机安全验证方案（设计）

- **任务**：VLN-M2-02-GATEC-PLAN-01（Issue #10）· **性质**：**设计/方案文档，不执行真机**
- **被测运行时基线**：`3a384bd89874111306bd8cdaa97aa1230d8729ca`（Gate A 接受的 M2-02 代码，PR #7 head）
- **堆叠基线**：PR #9 head `78df3a5bbacc8060d640d258cf8f63ebb241dcfb`（Gate B 接受 @ Q5-v2，review 7275252597）
- **本任务状态声明**：
  - Gate C PLAN：**REVIEW_READY**（等待独立评审）
  - Gate C EXECUTION：**NOT_AUTHORIZED**
  - Real Robot Connection：**NOT_PERFORMED**
  - Real Robot Motion：**NOT_PERFORMED**
  - V2 Default：**OFF**
  - PR #7 / PR #9：**未合并**

> 本文件是实现可执行真机验证的工程方案。它不是 Gate C 验收，也不代表任何真机能力已被验证。凡代码/文档无法确认的硬件行为，一律标记 **UNKNOWN**（见 `GATE_C_OPEN_QUESTIONS.md`）。

## 1. 阶段关系（Gate A → Gate B → Gate C）

```mermaid
flowchart LR
  A["Gate A — 代码/生命周期/HALT 语义<br/>ACCEPTED @ 3a384bd<br/>(PR #7 / Issue #6)"]
  B["Gate B — MuJoCo office_555<br/>Q5-v2 冻结 + 20 新鲜 episode<br/>ACCEPTED @ 78df3a5<br/>(PR #9 / Issue #8)"]
  C["Gate C — 真机安全验证<br/>PLAN ONLY · NOT_AUTHORIZED"]
  A -->|"同一运行时代码"| B
  B -->|"仅证明仿真包络<br/>max_v=0.5 m/s, max_w=1.2 rad/s"| C
  C -->|"执行需逐级单独授权"| C1["C-G0 就绪"]
  C1 --> C2["C-G1 静态链路"]
  C2 --> C2Q["C-G2Q 遏制资格验证<br/>（单独授权的首次受控停止演练）"]
  C2Q --> C3["C-G2 低速停止"]
  C3 --> C4["C-G3 取消/异常"]
  C4 --> C5["C-G4 扩展条件"]
  C5 --> C6["C-G5 独立评审"]
```

**不可跳跃**：Gate B 的 Q5-v2 参数只适用于 MuJoCo 包络；真机阈值必须重新校准并版本化冻结（§5）。Gate A/B 的 PASS 不隐含 Gate C 的任何能力。

## 2. 真机控制链路（摘要）

完整代码级链路、每一层的停止/授权/拦截职责与替代运动入口见 **`GATE_C_CONTROL_CHAIN.md`**。摘要：

```mermaid
flowchart TD
  U["用户 / cockpit 聊天"] --> AG["Agent 回合<br/>turn-origin 守卫"]
  AG -->|"MCP tools/call"| MCP["McpServer<br/>CAP_MOVEMENT 仲裁 + stop_* 抢占"]
  MCP -->|"后台技能调用 (24h RPC)"| SK["VLN Skill worker<br/>VlnTaskRuntime run_id + cancel Event"]
  SK -->|"_pd_drive (10/50 Hz)"| T["/tele_cmd_vel"]
  NAV["A* planner / navigation"] -->|"/nav_cmd_vel"| MM
  T --> MM["MovementManager<br/>teleop 复用 + 取消 nav 目标"]
  MM --> CMD["/cmd_vel"]
  CMD --> GO2["GO2Connection<br/>cmd_vel.subscribe(move)"]
  GO2 --> W["UnitreeWebRTCConnection<br/>0.2 s 进程内 deadman"]
  W -->|"默认: WIRELESS_CONTROLLER 摇杆仿真"| FW["Unitree 运动控制器<br/>mode ai/mcf"]
  W -->|"velocity_api=True: SPORT Move"| FW
  FW --> MOT["电机"]
  HW["物理遥控器急停 / 断电"] -. "独立硬件层 · 代码不可见 UNKNOWN" .-> FW
  HOST["Hosted teleop Go2CommandModule<br/>E-STOP 闩锁 + Damp"] -. "独立 blueprint" .-> GO2
```

## 3. 安全控制层次（HALT ≠ 硬件急停）

| 层 | 机制 | 触发 | 作用 | 失效模式 |
|---|---|---|---|---|
| L1a 安全级硬件急停 | 若存在：独立停止/遏制路径（需 A/B/C 证据） | 人工 | 应独立于 DimOS 主机/WebRTC/同一未验证无线链路 | **UNKNOWN**；B 未证明 → C-G2/C-G3 NO-GO |
| L1b 断电 | 动力移除 | 人工/保护 | 全部电子 | 不是急停替代；**可能跌倒** |
| L2 Agent | 紧急停止词 → 依次调用各 `stop_*`（`agent.py:317-339,652-664`） | 用户输入 | 中断运动技能 | Agent/进程存活才有效 |
| L3 MCP | CAP_MOVEMENT 仲裁 + stop 工具抢占（`mcp_server.py:133-165,216-232`） | 任意客户端 | 互斥、终止持有者 | MCP 进程存活才有效；硬死残留（24h RPC 超时） |
| L4 Skill/运行时 | `request_cancel()` 事件 + PD 循环检查 + `finally` 零速（`vln_task.py:247`；`active_vln/skill.py:519-525`；`_pd_drive` 末尾零速 `:1183`） | 取消/预算/异常 | 任务级终止、零速发布 | worker 被杀则 `finally` 不执行 |
| L5 Navigation | `stop_movement` Bool + NaN 目标；planner `stop_planning()` 发布零速（`local_planner.py:126-128,160`） | stop_navigation / teleop | 取消规划并发布零速 | 只影响 nav 通道 |
| L6 连接层 | `move()` 每次重新武装 0.2 s Timer → `stop_movement()`（`connection.py:232,501-515`；`CMD_VEL_TIMEOUT=0.2`） | 指令静默 | 发布零速帧 | **仅进程内**；进程死亡后 Timer 不触发 |
| L7 机器人固件 | 零速/摇杆中位 → 减速/站立（厂商行为） | L6 输出 | 物理停止 | **UNKNOWN**（断链、急停、Damp 的确切物理响应） |

**明确结论**：
- 软件 HALT 只保证“不再发布非零运动指令 + 发布零速指令 + 释放运动授权”；它**不**等同于安全级硬件急停，不能替代现场独立急停装置。
- **R1 独立遏制**：安全级硬件急停必须按三项验证目标确认——A 设备存在/自检/闩锁；B 停止路径独立性（厂商文档或批准的安全架构；物理外观/按键触发不算证据）；C 对运动机器人的实际制动有效性。**B 未证明 → C-G2/C-G3 保持 NO-GO/NOT_AUTHORIZED**；替代遏制安排须单独设计并经实验室安全负责人接受。
- **R5 控制网络隔离**：以配置证据（专用 VLAN/ACL/发布者清单/hosted teleop 与 rerun 关闭/无 shell 直写/遥控器与 App 归属）验证，禁止用声明代替；清单无法建立 → C-G2/C-G3 NO-GO。
- 进程被 SIGKILL / 掉电 / 断网时，L4–L6 的软件停止路径**不会执行**；机器人侧是否会停止取决于固件/控制器行为（**UNKNOWN**，必须通过受控实验表征，且不能假设）。
- 启动栈本身会执行姿态动作：`GO2Connection.start()` 调 `standup()` + `balance_stand()`（`go2/connection.py:403-445`）；正常停栈会 `liedown()`（`:448-470`）。**进程启动/停止即是一次运动事件**，必须纳入同一安全控制。

## 4. 分级测试矩阵（摘要）

完整场景、步骤、预期与中止条件见 **`GATE_C_TEST_MATRIX.md`**。

```mermaid
flowchart LR
  G0["C-G0 就绪检查<br/>硬件/固件/电池/传感器/链路/急停/场地/人员"] --> G1["C-G1 静态控制链路<br/>禁止运动条件下验证 HALT/生命周期/MCP/零速/授权"]
  G1 --> G2["C-G2 低速正常停止<br/>行走/转向/组合/取消/超时/连续停止"]
  G2 --> G3["C-G3 取消、并发与异常停止<br/>MCP 断链、进程崩溃、控制链路异常、竞争"]
  G3 --> G4["C-G4 扩展运行条件（仅设计）<br/>速度/载荷/摩擦/坡度/电量/运动状态"]
  G4 --> G5["C-G5 独立评审"]
```

每一级都是前置门：上一级未通过或安全负责人未签字，不得进入下一级。

## 5. 真机停止评价体系（C1/S1/P1/E1）

以 Gate B 的四段式结构为骨架，但**重新定义真机指标**（公式、采样、时钟、丢包、阈值全部另立）。详见 **`GATE_C_METRICS.md`**。

- **C1 Command Stop**：E1–E7 事件的单调时间戳（人类输入到达 / MCP 客户端发送 / 服务器接收 / 终止决策 / 首个 tele 零速 / 下游 cmd 零速 / 终态提交）；验证零速是否及时、终止后是否仍有非零指令、是否存在其他入口、HALT/CANCEL 竞争。所有时延只在 CLOCK_MONOTONIC 域计算；UTC 仅审计。
- **S1 Physical Settling**：以 odom 速度、IMU 姿态、关节、足端接触为静止判据；`t_settle` 需连续驻留且**满足最大采样间隔与覆盖率**（数据缺口不得当作静止）。`T_settle_max` 待真机校准后冻结。
- **P1 Post-settle Stationarity**：固定窗口内**逐样本最大值**（不是首尾比较）的平移/航向/姿态变化。
- **E1 Transient Excursion**：停止过程峰值位移/航向/角速度/线速度/姿态变化；包络由真机实测速度上限与减速特性导出，实测峰值必须报告。
- **阈值规则**：仿真 Q5-v2（0.25 s / 0.50 s / 0.25 m / 34.4° 等）**不得直接复用**；真机阈值必须在 C-G2 校准期测量、单独冻结为 `QC-v1`，之后再运行全新确认集。

## 6. 数据与证据体系

统一 Episode 结构见 **`GATE_C_DATA_SCHEMA.json`**；采集/分析流程如下：

```mermaid
flowchart LR
  S["传感器: odom / lowstate(IMU rpy, 关节, foot_force, BMS)"] --> R
  T["指令: tele_cmd_vel / cmd_vel"] --> R
  M["MCP / 运行时事件 / 停止请求"] --> R
  R["Recorder<br/>统一主机时钟 + 原始设备时间戳(若可得)<br/>全量轨迹 + 采样间隔"] --> E["Episode JSON + 原始日志"]
  E --> A["分析器: C1/S1/P1/E1 + 数据质量"]
  E --> H["SHA256 清单"]
  A --> P["报告 + 失败样本保留"]
```

- 所有原始日志、失败样本、SHA256 清单一并归档；阈值先冻结再跑正式确认集。
- 数据质量是判据的一部分：覆盖率低、采样间隙超限、时钟域混算 → 该 episode **无效**（fail-closed），不得判为静止。
- **R2 时钟**：主机侧排序与所有时长只用 `time.monotonic_ns()`（CLOCK_MONOTONIC）；UTC 仅审计/关联；设备时间戳单独记录；跨域换算必须带已验证映射。
- **R3 强制**：`GATE_C_DATA_SCHEMA.json` v0.4 按 static/motion/fault-injection/containment_qualification 分级要求；记录完整性（record_integrity）与测试结果（test_outcome = PASS/FAIL/INCONCLUSIVE）分离——完整的失败 episode 与完整的低质量记录仍是有效证据（后者仅作为非验收证据）；事件显式区分 observed / not_observed / telemetry_unavailable；指标缺失必须带 state+reason 且不得判 PASS；证据引用为类型化对象（本地路径必须存在并入 Manifest；外部权威证据必须带批准身份与归档核验记录）；PASS 必须绑定冻结 QC 版本与 acceptance 引用；`tools/gatec_schema_validator.py` 做确定性校验（事件顺序/时长一致性、覆盖率/最大间隔、轨迹与 SHA256 清单完整性、路径包含/符号链接逃逸、Q-01 链接与包络、R1/R5 证据引用），并对畸形输入返回确定性错误而非崩溃。

## 7. 安全论证与中止

风险分析、失效模式、分层失效隔离、急停/断电/Damp 的物理差异、中止条件与处置流程见 **`GATE_C_SAFETY_CASE.md`**。核心不可协商项：

1. 独立停止/遏制路径必须满足 R1 的 A/B/C（B 独立性证据是 C-G2/C-G3 的硬前置）；硬件急停不可用或未证明独立 → NO-GO；
2. 机器人运动区域人员隔离、场地边界与最低速度/载荷限制；
3. 任何“停止指令未生效 / 非预期运动 / 无法确认控制权”立即中止；
4. 中止后的处置必须按厂商与实验室安全流程执行；**安全级急停 / 软件 HALT / SPORT Damp(1001) / StopMove(1003) / 断电五种机制严格分离**，不得自行假设切电或 Damp 总是安全。
5. R5 控制网络隔离清单必须成立；C-G1 物理执行必须使用唯一一个经厂商指导+实验室批准+风险评估的运动抑制方法（R4），否则改用离线/HIL 并保持物理阶段 BLOCKED。

## 8. 门控与授权

| 门控 | 内容 | 准入前提 | 退出条件 |
|---|---|---|---|
| C-G0 | 硬件、软件、场地、人员、急停 | 本方案评审通过；实验室安全负责人批准 | 检查表逐项 PASS + 签字 |
| C-G1 | 静态控制链路（禁止运动） | C-G0 通过；**R4：唯一一个运动抑制方法经厂商指导+实验室批准+风险评估，否则仅允许离线/HIL** | 全部可执行静态用例 PASS；物理控制链在无批准方法时保持 BLOCKED |
| C-G2Q | 遏制资格验证（首次受控停止演练，单独授权） | C-G1 可执行用例通过；R1-A/B 证据；R5 清单；**本阶段自己的书面授权**；硬件急停激活记录；经批准的最小包络；独立批准的备用风险控制 | 产出 R1-C efficacy evidence（Q-01）；测量峰值必须在批准包络内；软件零速不得作为遏制代理；结果 FAIL/INCONCLUSIVE 时不得进入 C-G2 |
| C-G2 | 低速正常停止 | C-G1 通过；**C-G2Q(Q-01) 通过并提供 efficacy_evidence_ref**；R1 B 证据；R5 清单；单独书面授权 | C1/S1/P1/E1 在低速包络内全过 |
| C-G3 | 取消/并发/异常停止 | C-G2 通过；R1 B/C 与 R5 证据持续有效；异常注入演练授权 | 全部异常用例达到预期或明确记录 UNKNOWN |
| C-G4 | 扩展条件（仅设计） | C-G3 通过 + 单独安全审批 | 设计评审通过（执行需另授权） |
| C-G5 | 独立评审与最终验收 | C-G0..G4 证据完整 | 独立评审结论（执行者不得宣布 PASS） |

每一次真机执行都需要**该阶段的单独授权**；本任务只交付方案。

## 9. 交付物

| 文档 | 内容 |
|---|---|
| `GATE_C_PLAN.md` | 本文件：总体方案、阶段关系、门控 |
| `GATE_C_CONTROL_CHAIN.md` | 真实控制链路、停止/授权/拦截层、替代入口、失效分析（代码级 file:line） |
| `GATE_C_SAFETY_CASE.md` | 风险分析、FMEA、急停边界、中止与处置 |
| `GATE_C_TEST_MATRIX.md` | C0–C4 场景、前置、步骤、预期、中止、授权 |
| `GATE_C_METRICS.md` | 真机 C1/S1/P1/E1 定义、时间戳、采样/时钟/丢包、校准与冻结规则 |
| `GATE_C_DATA_SCHEMA.json` | Episode 数据结构 v0.4（evidence-bound、stage-aware、outcome-aware、fail-closed） |
| `GATE_C_READINESS_CHECKLIST.md` | 真机测试准备检查表 |
| `GATE_C_OPEN_QUESTIONS.md` | 所有 UNKNOWN / 待确认事项 |
| `tools/gatec_schema_validator.py` / `tools/test_gatec_schema.py` | 确定性 schema 校验器与 RED/GREEN 测试（69 用例，含资格门控/证据绑定/低质量记录/清单安全/健壮性） |
| `execution_report.{md,json}` | 任务执行报告 |

## 10. 边界（本任务）

- 未连接/未探测任何真实 Go2；未启动真实机器人控制进程；未调用任何真实运动/停止/急停/电机接口；未修改固件或控制参数；未修改 V2 默认；未合并 PR #7/#9；未宣布 Gate C PASS。
- 任何必须依赖真机才能确认的能力均列入 `GATE_C_OPEN_QUESTIONS.md`，不做推测。
