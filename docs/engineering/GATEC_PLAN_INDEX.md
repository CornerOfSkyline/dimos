# GATEC_PLAN_INDEX — Gate C（真实 Go2）安全验证方案索引

- **任务**：VLN-M2-02-GATEC-PLAN-01（Issue #10）· **性质**：设计文档，无真机执行
- **基线**：被测运行时 `3a384bd89874111306bd8cdaa97aa1230d8729ca`；堆叠基线 PR #9 head `78df3a5bbacc8060d640d258cf8f63ebb241dcfb`（Gate B ACCEPTED @ Q5-v2，review 7275252597）
- **完整文档**：`artifacts/vln_m2_02/gatec_plan_01/`（本文件只是索引与决策摘要）

## 状态

| 项 | 状态 |
|---|---|
| Gate C PLAN | REVIEW_READY（等待独立评审） |
| Gate C EXECUTION | NOT_AUTHORIZED |
| Real Robot Connection / Motion | NOT_PERFORMED / NOT_PERFORMED |
| V2 Default | OFF |
| PR #7 / PR #9 | 未合并 |

## 文档索引

| 文档 | 内容 |
|---|---|
| `GATE_C_PLAN.md` | 总体方案：A→B→C 关系、控制链摘要、分层安全、C-G0..C-G5 门控、数据流、交付物 |
| `GATE_C_CONTROL_CHAIN.md` | 真实控制链路（file:line）、零速/授权/拦截职责、替代运动入口、故障行为、HALT vs 硬件急停、UNKNOWN |
| `GATE_C_SAFETY_CASE.md` | 安全目标、纵深防御、危险日志、中止条件与处置、分层 FMEA、残余风险 |
| `GATE_C_TEST_MATRIX.md` | C-G0..C-G4 测试矩阵（S/L/A/E 系列）、准入/中止/授权 |
| `GATE_C_METRICS.md` | 真机 C1/S1/P1/E1 定义、时间戳/时钟/采样/覆盖率、校准与 QC-v1 冻结流程 |
| `GATE_C_DATA_SCHEMA.json` | Episode 数据 schema v0.1（含数据质量 fail-closed 与 SHA256 清单） |
| `GATE_C_READINESS_CHECKLIST.md` | C-G0 准备检查表（含硬件急停一票否决与签字） |
| `GATE_C_OPEN_QUESTIONS.md` | UNKNOWN/待确认事项登记（硬件/固件、传感器/时间、控制面、指标、实验室） |

## 关键设计决定（本方案内，待独立评审确认）

- **D1 阈值分离**：Gate B 的 Q5-v2（MuJoCo 包络）**不得**用作真机阈值；真机在 C-G2 校准后版本化冻结 `QC-v1`，再用全新确认集验证。
- **D2 HALT ≠ 硬件急停**：软件 HALT 只覆盖“零速发布 + 授权释放 + 不再派发”；必须存在独立硬件急停（现场演练确认），且断电/Damp 不得被假定为等价安全停止。
- **D3 分级授权**：C-G0→C-G5 逐级准入，每一真机运动阶段需单独书面授权；执行者不得宣布 Gate C PASS。
- **D4 数据 fail-closed**：采样缺口/覆盖率不足不得判为静止；无效 episode 必须作废。
- **D5 控制面审计**：Agent/MCP 之外的入口（物理遥控器、App、hosted teleop、rerun 遥操作、CLI 直写话题）必须声明并隔离，否则“无迟到指令”断言不成立。
- **D6 生命周期即运动**：栈启动 `standup()+balance_stand()`、停栈 `liedown()`（`go2/connection.py:403-445,448-462`）均属运动事件，纳入同一安全编排。

## 已知代码级限制（详见控制链文档 §4–§6）

- 0.2 s deadman 仅进程内（`unitree/connection.py:232`）；
- 后台技能 RPC 超时 24 h（`agents/mcp/constants.py:26`），worker 硬死能力残留；
- odom 时间戳被覆盖为主机接收时间（`unitree/connection.py:73-74,306-315`）；
- 硬件急停、固件断链行为、Damp/StopMove 语义等均为 UNKNOWN，需真机受控实验或厂商资料确认。
