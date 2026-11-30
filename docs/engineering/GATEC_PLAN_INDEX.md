# GATEC_PLAN_INDEX — Gate C（真实 Go2）安全验证方案索引

- **任务**：VLN-M2-02-GATEC-PLAN-01（Issue #10）· **PR** #11 · **性质**：设计文档，无真机执行
- **被测运行时基线**：`3a384bd89874111306bd8cdaa97aa1230d8729ca`（PR #7 head）
- **堆叠基线**：PR #9 head `78df3a5bbacc8060d640d258cf8f63ebb241dcfb`（Gate B ACCEPTED @ Q5-v2，review 7275252597）
- **上一轮被审 head**：`4fcaa5fb44189c6d401085ddfe3b989e93b0663c`（review 7279790665，REWORK_REQUIRED；R1–R5 已整改）
- **完整文档**：`artifacts/vln_m2_02/gatec_plan_01/`（本文件只是索引与决策摘要）

## 状态

| 项 | 状态 |
|---|---|
| Gate C PLAN | REVIEW_READY（等待独立评审） |
| Gate C EXECUTION | NOT_AUTHORIZED |
| Real Robot Connection / Motion | NOT_PERFORMED / NOT_PERFORMED |
| V2 Default | OFF |
| PR #7 / PR #9 / PR #11 | 未合并 |

## 文档索引

| 文档 | 内容 |
|---|---|
| `GATE_C_PLAN.md` | 总体方案：A→B→C 关系、控制链摘要、L1a/L1b 分层、C-G0..C-G5 门控、数据流 |
| `GATE_C_CONTROL_CHAIN.md` | 真实控制链路（file:line）、五种停止/遏制机制、R1 A/B/C 独立遏制、R5 隔离证据、替代运动入口、UNKNOWN |
| `GATE_C_SAFETY_CASE.md` | 安全目标、纵深防御、R1/R4/R5 前置、危险日志 H-01..H-16、中止条件、机制分离处置、FMEA |
| `GATE_C_TEST_MATRIX.md` | C-G0..C-G4 测试矩阵（S/L/A/E）、准入/中止/授权、每 episode 的 R1/R5 证据 |
| `GATE_C_METRICS.md` | 真机 C1/S1/P1/E1（单调时钟 + 八事件）、时钟映射、数据质量 fail-closed、QC-v1 冻结 |
| `GATE_C_DATA_SCHEMA.json` | Episode schema **v0.2**（static/motion/fault-injection 分级、fail-closed） |
| `GATE_C_READINESS_CHECKLIST.md` | C-G0 检查表（R1 A/B/C、R5 证据、R4 抑制方法、一票否决） |
| `GATE_C_OPEN_QUESTIONS.md` | **32** 项 UNKNOWN（H10/S6/C7/M5/L4） |
| `tools/gatec_schema_validator.py` / `tools/test_gatec_schema.py` | 确定性校验器 + 26 用例测试（RED/GREEN 日志已归档） |
| `tools/check_gatec_docs.py` | 文档/状态/清单检查器（含 SHA256 清单完整性） |

## 关键设计决定（本方案内，待独立评审确认）

- **D1 阈值分离**：Gate B 的 Q5-v2 不得用作真机阈值；真机在 C-G2 校准后版本化冻结 `QC-v1`。
- **D2 HALT ≠ 硬件急停**：五种机制严格分离（安全级硬件急停 / 软件 HALT / SPORT Damp 1001 / StopMove 1003 / 断电）；断电不是急停替代。
- **D3 独立遏制 A/B/C**：设备存在/自检/闩锁（A）、路径独立性证据（B，厂商文档或批准的安全架构；物理外观/按键触发不算证据）、运动机器人上的有效性演练（C）。**B 未证明 → C-G2/G3 NO-GO**。
- **D4 分级授权**：C-G0→C-G5 逐级准入，每一真机运动阶段需单独书面授权；执行者不得宣布 Gate C PASS。
- **D5 数据 fail-closed**：单调时钟排序/计时；UTC 仅审计；采样缺口/覆盖率不足/跨时钟域混算均判无效；schema v0.2 + 确定性校验器强制。
- **D6 控制面审计与隔离**：R5 配置证据（VLAN/ACL/发布者清单/hosted teleop 与 rerun 关闭/无 shell 直写/遥控器与 App 归属），禁止用声明代替；清单无法建立 → NO-GO。
- **D7 生命周期即运动**：栈启动 `standup()+balance_stand()`、停栈 `liedown()`；C-G1 物理执行需唯一经厂商指导+实验室批准+风险评估的运动抑制方法（R4），否则仅离线/HIL 并保持 BLOCKED。

## 已知代码级限制（详见控制链文档）

- 0.2 s deadman 仅进程内；后台技能 RPC 超时 24 h，worker 硬死能力残留；
- odom 时间戳被覆盖为主机接收时间；设备时间戳可得性 UNKNOWN；
- 安全级硬件急停的存在性/独立性/有效性、固件断链行为、Damp/StopMove 语义均为 UNKNOWN。
