# VLN-M2-02-GATEC-PLAN-01 执行报告 — Gate C 真机安全验证方案（rework 01）

- **Issue**：#10 — https://github.com/CornerOfSkyline/dimos/issues/10
- **PR**：#11 — https://github.com/CornerOfSkyline/dimos/pull/11（堆叠于 PR #9 分支）
- **Base branch**：`task/vln-m2-02-gateb-q5-cal-01` @ `78df3a5bbacc8060d640d258cf8f63ebb241dcfb`
- **Implementation SHA**：`7fe186f4abec1438701363e8d00d3ff13bfa8e83`
- **上一轮被审 Head**：`4fcaa5fb44189c6d401085ddfe3b989e93b0663c`（review 7279790665，REWORK_REQUIRED；本报告已整改 R1–R5 + P2）
- **最终 PR Head**：本报告是**最终 head 之前的快照**，不包含其自身尾随提交的 SHA 与 CI 结果；权威的最终 Head（local == ls-remote == PR API 三方核验）与最终 head CI 记录在本轮 PR #11 **EXECUTION HANDOFF**。
- **被测运行时基线**：`3a384bd89874111306bd8cdaa97aa1230d8729ca`（PR #7 head；Gate A ACCEPTED）
- **Branch**：`task/vln-m2-02-gatec-plan-01` · **Execution Status**：REVIEW_READY

## 状态声明

| 项 | 状态 |
|---|---|
| Gate C PLAN | **REVIEW_READY**（pending independent review） |
| Gate C EXECUTION | **NOT_AUTHORIZED** |
| Real Robot Connection | **NOT_PERFORMED** |
| Real Robot Motion | **NOT_PERFORMED** |
| V2 Default | **OFF** |
| PR #7 / PR #9 / PR #11 | **OPEN, unmerged** |

## 一、R1–R5 整改（review 7279790665）

| 项 | 整改内容 | 位置 |
|---|---|---|
| **R1** 独立急停/遏制 | 拆为 A 设备存在/自检/闩锁、B 停止路径独立性证据（厂商文档或经批准的安全架构；物理外观/按键触发**不算**证据）、C 运动机器人的实际制动演练；**B 未证明 → C-G2/C-G3 NO-GO/NOT_AUTHORIZED**；安全级硬件急停/软件 HALT/SPORT Damp(1001)/StopMove(1003)/断电五种机制严格分离；替代遏制安排须单独设计并经实验室安全负责人接受 | CONTROL_CHAIN §4、SAFETY_CASE §2.1/§5、PLAN §3/§7/§8、CHECKLIST E、OPEN_QUESTIONS H-01/H-06/H-07 |
| **R2** 单调时钟与事件语义 | 主机排序/时长一律 `time.monotonic_ns()`（CLOCK_MONOTONIC）；UTC 仅审计/关联；设备时间戳单独；记录 clock_id/mapping/uncertainty/drift；八个独立事件（人类输入到达、MCP 客户端发送、服务器接收、取消/终态决策、首个 tele 零速、下游 cmd 零速、终态提交、设备确认）取代含糊 `t_ack`；跨时钟域相减必须带已验证映射 | METRICS §1–§7、DATA_SCHEMA v0.2 `clock`/`events`、validator 顺序/时长一致性检查 |
| **R3** fail-closed Episode Schema | v0.2 按 static/motion/fault_injection 分级；motion/fault 强制 operators、stage authorization、显式 stop_mode、readiness/containment/isolation 证据引用、odom/IMU/joint/contact/command/cmd_vel 轨迹、非空 raw_logs 与非空 SHA256 清单、coverage/max-gap、C1/S1/P1/E1 pass；缺失/空值/低覆盖 → 记录无效；静态记录不得伪造运动指标；确定性校验器 + fixtures + 26 用例 RED/GREEN | DATA_SCHEMA、tools/gatec_schema_validator.py、tools/test_gatec_schema.py、rework_01_{red,green}_schema.log |
| **R4** C-G1 运动抑制 | 物理 C-G1 默认 **BLOCKED**；仅当唯一一个方法被选定、有厂商指导、实验室批准、并针对 standup/balance/liedown/电机扭矩/跌倒/夹伤/设备风险完成风险评估后才可执行；否则只允许离线/HIL，物理链测试显式推迟并保持 BLOCKED；未批准替代方案不作为可执行方法列出 | PLAN §8、TEST_MATRIX §0/§2、CHECKLIST E-F、SAFETY_CASE §2.3 |
| **R5** 控制网络隔离 | 以配置证据替代声明：专用 VLAN/网段、交换机/路由器 ACL/允许列表、发布者/进程清单、hosted teleop 与 rerun 遥操作关闭、无 shell 直写运动话题、遥控器/App 归属；禁止网络扫描；清单无法建立 → C-G2/C-G3 NO-GO；证据引用写入 readiness 与每个 motion/fault episode（schema `environment.control_network`） | CONTROL_CHAIN §3.1、CHECKLIST D、DATA_SCHEMA、PLAN §3/§7/§8、TEST_MATRIX |

## 二、P2 整改

| 项 | 整改 |
|---|---|
| **P2-1** UNKNOWN 计数 | 登记表实际 32 项（H:10 / S:6 / C:7 / M:5 / L:4）；README、索引、执行报告与 PR 描述统一为 **32**；检查器自动校验计数 |
| **P2-2** 清单校验 | `tools/check_gatec_docs.py` 现校验 MANIFEST 路径覆盖、文件存在、SHA-256 相等、重复项与路径穿越（不再只检查文件存在） |
| **P2-3** 报告同步 | 报告记录 PR #11/URL、base/implementation/previously-reviewed/final head 的区分；明确为 pre-final-head 快照，最终 head 与 CI 指向 EXECUTION HANDOFF；CI 范围如实区分 |

## 三、RED/GREEN 与检查（真实执行）

| 检查 | 结果 | 日志 |
|---|---|---|
| Schema RED（v0.1 接受不完整 motion 记录） | **RED 复现**：缺失 operators/授权/stop_mode/遏制与隔离证据/轨迹/清单/覆盖率/C1-S1-P1-E1 仍被 v0.1 接受 | `rework_01_red_schema.log` |
| Schema v0.2 测试 | **GREEN 26/26**：有效 static（无伪造运动指标）、physical static（含批准抑制引用）、valid motion、valid fault 通过；缺授权/操作员/轨迹/空指标/低覆盖/大间隔/缺遏制/缺隔离/空 raw_logs/空清单/valid=true 但 coverage 为空/C1 矛盾均拒绝；单调顺序与 zero_latency 不一致拒绝；清单哈希不符/重复/穿越/缺文件拒绝 | `rework_01_green_schema.log` |
| 文档/状态/清单检查器 | **PASS**：交付物齐全、schema v0.2 与条件规则、交叉引用、Mermaid 围栏、基线 SHA、状态声明、评审专属 Gate C PASS、32 项 UNKNOWN、MANIFEST 完整性 | `gatec_docs_check.log` |
| 运行时测试 | **NOT_RUN**（无运行时代码变更；基线 `3a384bd` 证据见 M2-02/Gate B 归档） | — |
| 真机测试 | **NOT_RUN**（Gate C EXECUTION NOT_AUTHORIZED） | — |
| CI（最终 head） | **报告时 NOT_RUN**（pre-final 快照）；最终结果与范围见 PR #11 HANDOFF | — |

## 四、验收矩阵

| ID | 验收项 | 状态 |
|---|---|---|
| A1 | 真实控制链路 + HALT/硬件急停边界 | PASS |
| A2 | 真机 C1/S1/P1/E1（单调时钟）+ 不复用仿真阈值 | PASS |
| A3 | 测试矩阵覆盖正常/取消/并发/超时/通信中断/进程异常/扩展 | PASS |
| A4 | 分层安全与失效传播（五机制分离） | PASS |
| A5 | fail-closed schema v0.2 + 校验器 + 清单 + 确定性测试 | PASS |
| A6 | 32 项 UNKNOWN 并跨文档一致 | PASS |
| A7 | 仅文档变更（无运行时/无 V2 默认变更） | PASS |
| A8 | 堆叠 PR #11 已创建/更新；最终 head CI 见 HANDOFF；状态声明齐全 | PASS（CI 结果见 handoff） |

## 五、已知问题（如实）

1. 真机停止阈值仍全部 UNKNOWN，需 C-G2 校准后冻结 QC-v1。
2. **R1 B（停止路径独立性）未证明前，C-G2/C-G3 保持 NO-GO**——这是硬前置，不是文档项。
3. **物理 C-G1 BLOCKED**：无经厂商指导+实验室批准+风险评估的抑制方法前，仅允许离线/HIL。
4. 32 项 UNKNOWN（H10/S6/C7/M5/L4）均未关闭。
5. `PROJECT_STATE.md`/`ROADMAP.md`/`DECISIONS.md` 相对 M2-02/Gate B 已过期；本任务未修改（范围仅设计文档）。
6. 0.2 s deadman 仅进程内；24 h 后台 RPC 超时导致硬死能力残留（既有设计限制）。
7. 校验器 coverage/max-gap 默认值（0.95 / 0.10 s）是工具默认，确认运行时必须由冻结的 QC-v1 覆盖。

## 六、边界

未连接/探测/扫描真实 Go2；未启动真实控制进程；未调用任何真实运动/停止/急停/电机接口；未改固件/控制参数；未改 V2 默认；未合并 PR #7/#9/#11；未宣布 Gate C PASS。Gate C 的最终 PASS 属于独立评审方。
