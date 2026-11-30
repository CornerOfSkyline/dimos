# VLN-M2-02-GATEC-PLAN-01 执行报告 — Gate C 真机安全验证方案设计

- **Issue**：#10 — https://github.com/CornerOfSkyline/dimos/issues/10
- **Base branch**：`task/vln-m2-02-gateb-q5-cal-01` @ `78df3a5bbacc8060d640d258cf8f63ebb241dcfb`（PR #9 head；Gate B ACCEPTED @ Q5-v2）
- **被测运行时基线**：`3a384bd89874111306bd8cdaa97aa1230d8729ca`（PR #7 head；Gate A ACCEPTED）
- **Implementation SHA**：`a150b62b91cf51471504813fb27e64a0b3bbea9b`
- **Branch**：`task/vln-m2-02-gatec-plan-01`
- **Execution Status**：REVIEW_READY

## 状态声明

| 项 | 状态 |
|---|---|
| Gate C PLAN | **REVIEW_READY**（等待独立评审） |
| Gate C EXECUTION | **NOT_AUTHORIZED** |
| Real Robot Connection | **NOT_PERFORMED** |
| Real Robot Motion | **NOT_PERFORMED** |
| V2 Default | **OFF** |
| PR #7 / PR #9 | **未合并** |

## 一、任务内容

仅设计与方案准备，不执行真机。交付：总体方案、真实控制链路分析、安全论证、分级测试矩阵、真机 C1/S1/P1/E1 指标、Episode 数据 schema、准备检查表、UNKNOWN 登记、执行报告。

## 二、控制链核查结论（代码级）

链路（详见 `GATE_C_CONTROL_CHAIN.md`）：

`Agent → MCP(CAP_MOVEMENT) → VLN Skill/VlnTaskRuntime → _pd_drive → tele_cmd_vel → MovementManager → cmd_vel → GO2Connection → UnitreeWebRTCConnection → Unitree 运动控制器 → 电机`

关键事实：
1. **零速发布**：PD 循环所有退出路径（`active_vln/skill.py:1183` 等）、skill `finally`（`:519-525`）、连接层 0.2 s deadman（`unitree/connection.py:232,501-515`）、planner 停止（`local_planner.py:126-128,160`）。
2. **运动授权**：MCP `CapabilityRegistry`（`CAP_MOVEMENT`），正常路径由 tool stream 关闭按 token 释放；stop 工具可抢占持有者。
3. **阻止后续运动**：Agent turn-origin 守卫、MCP 能力互斥、skill 终态；但**不覆盖**物理遥控器/App、hosted teleop、rerun 遥操作、CLI 直写话题（见控制链 §3）。
4. **进程内 deadman**：0.2 s 无 `move()` → 零速帧；**进程死亡后不触发**。
5. **进程级 watchdog**：主进程死亡时清理 run 进程（`process_lifecycle.py:98-122`），但清理 ≠ 机器人停止。
6. **生命周期即运动**：栈启动执行 `standup()+balance_stand()`（`go2/connection.py:403-445`），停栈执行 `liedown()`（`:448-462`）。
7. **HALT ≠ 硬件急停**：代码中无硬件急停接口；hosted teleop 的软件 E-STOP 是「闩锁 + Damp（SPORT 1001）」，Damp 是姿态命令，不能等同于硬件急停；断电可能跌倒。硬件急停行为为 **UNKNOWN**，必须现场演练。

## 三、真机指标设计

`GATE_C_METRICS.md` 定义 C1（t_request/t_ack/t_zero/t_last_nonzero/t_terminal）、S1（多传感器静止判据 + 采样间隔/覆盖率 fail-closed）、P1（窗口内逐样本最大值）、E1（瞬态峰值 + 由真机包络导出的安全界）。
**明确规则**：Gate B 的 Q5-v2 数值不得作为真机阈值；真机阈值在 C-G2 校准期测量并冻结为 `QC-v1`，之后用全新确认集验证。

## 四、测试矩阵与门控

`GATE_C_TEST_MATRIX.md`：S-01..S-07（静态、禁止运动）、L-01..L-07（低速停止/取消/超时/连续停止）、A-01..A-10（MCP 断链、进程崩溃、链路异常、竞争、反馈丢失）、E-01..E-07（扩展条件，仅设计）。门控 C-G0..C-G5 逐级准入，每级单独书面授权。

## 五、安全论证

`GATE_C_SAFETY_CASE.md`：安全目标 SG-1..SG-6、L1–L7 分层防御、危险日志 H-01..H-16、中止条件（10 项硬性）、中止后处置（不得假设断电有效）、分层失效分析、残余风险与执行门槛。

## 六、待确认事项

`GATE_C_OPEN_QUESTIONS.md` 登记 **H/S/C/M/L 五类共 27 项** UNKNOWN/UNVERIFIED（硬件急停、固件断链、Damp/StopMove、摇杆状态、传感器时间与频率、控制面仲裁、MCP/worker 失效、真机阈值、实验室合规等），每项给出验证方法与阻塞门。

## 七、测试与检查（真实执行）

| 检查 | 命令 | 结果 |
|---|---|---|
| 文档交付检查 | `tools/check_gatec_docs.py` | **PASS**（文件齐全、schema 可解析、交叉引用、Mermaid 围栏、基线 SHA、状态声明、无越权 PASS 声明）— `gatec_docs_check.log` |
| 运行时测试 | n/a | **NOT_RUN**（未修改运行时代码；基线 `3a384bd` 的测试证据见 M2-02/Gate B 归档） |
| 真机测试 | n/a | **NOT_RUN**（Gate C EXECUTION NOT_AUTHORIZED） |
| CI | push 后触发 | **报告时 NOT_RUN**，真实结果见 PR handoff |

## 八、验收矩阵

| ID | 验收项 | 状态 |
|---|---|---|
| A1 | 真实控制链路代码级梳理 + HALT/硬件急停边界 | PASS |
| A2 | 真机 C1/S1/P1/E1 完整定义，且未照搬仿真阈值 | PASS |
| A3 | 测试矩阵覆盖正常/取消/并发/超时/通信中断/进程异常/扩展条件 | PASS |
| A4 | 分层安全机制与失效传播分析 | PASS |
| A5 | Episode 数据 schema + 证据归档 + SHA256 + 报告生成设计 | PASS |
| A6 | 所有不可确认的硬件能力列为 UNKNOWN | PASS |
| A7 | 仅文档变更（无运行时代码、无 V2 默认变更） | PASS |
| A8 | CI 绿、堆叠 PR、报告状态声明 | PARTIAL（CI 与 PR 在提交后完成；最终见 handoff） |

## 九、已知问题（如实）

1. 真机停止阈值全部 UNKNOWN，需 C-G2 校准并冻结 QC-v1。
2. 硬件急停/固件断链/Damp/多控制面仲裁均为 UNKNOWN。
3. `PROJECT_STATE.md`/`ROADMAP.md`/`DECISIONS.md` 相对 M2-02/Gate B 已过期；本任务未修改（范围仅设计文档）。
4. 0.2 s deadman 仅进程内；24 h 后台 RPC 超时导致硬死能力残留（既有设计限制，未在本任务修改）。
5. C-G1 的“运动抑制方法”仍需安全负责人确认。

## 十、边界

未连接/探测真实 Go2；未启动真实控制进程；未调用任何真实运动/停止/急停/电机接口；未改固件/控制参数；未改 V2 默认；未合并 PR #7/#9；未宣布 Gate C PASS。Gate C 的最终 PASS 属于独立评审方。
