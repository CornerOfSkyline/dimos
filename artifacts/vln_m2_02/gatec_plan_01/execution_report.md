# VLN-M2-02-GATEC-PLAN-01 执行报告 — Gate C 真机安全验证方案（rework 03，FINAL CLOSURE）

- **Issue**：#10 — https://github.com/CornerOfSkyline/dimos/issues/10
- **PR**：#11 — https://github.com/CornerOfSkyline/dimos/pull/11（堆叠于 PR #9 分支）
- **Base branch**：`task/vln-m2-02-gateb-q5-cal-01` @ `78df3a5bbacc8060d640d258cf8f63ebb241dcfb`
- **Implementation SHA**：`83cc2db51c2ae99150ff34204f9083e1345c3a00`
- **上一轮被审 Head**：`1e8e183d611e8400dc7eacd058efeba44638ae46`（review 7284231784，REWORK_REQUIRED；本报告已整改 C1–C4）
- **最终 PR Head**：本报告是**最终 head 之前的快照**；权威最终 Head（local == ls-remote == PR API）与最终 head CI 记录在 PR #11 的 **EXECUTION HANDOFF**。
- **被测运行时基线**：`3a384bd89874111306bd8cdaa97aa1230d8729ca`（PR #7 head；Gate A ACCEPTED）
- **Branch**：`task/vln-m2-02-gatec-plan-01` · **Execution Status**：REVIEW_READY

## 状态声明

| 项 | 状态 |
|---|---|
| Gate C PLAN | **REVIEW_READY**（等待独立复审） |
| Gate C EXECUTION | **NOT_AUTHORIZED** |
| Real Robot Connection | **NOT_PERFORMED** |
| Real Robot Motion | **NOT_PERFORMED** |
| V2 Default | **OFF** |
| PR #7 / PR #9 / PR #11 | **OPEN, unmerged** |

## 一、C1–C4 整改（review 7284231784）

| 项 | 整改内容 | 位置 |
|---|---|---|
| **C1** 资格验证门控 | C-G2Q/Q-01 改为**硬件遏制演练**：`stop_mode=manual_hardware_estop`、硬件激活被观测（软件零速不得作为代理）、批准包络（数值本身不构成授权）、测量峰值必须在包络内、**独立批准的备用风险控制**、pre-qualification A/B（无先前 C 证据的循环）。仅 PASS Q-01 的适用链接解锁 C-G2/C-G3；物理 C-G1 在无批准抑制方法时保持 BLOCKED（HIL ≠ 物理完成）；C-G0 门控按阶段适用 | schema v0.4（qualification/pre_qualification）、validator、PLAN/MATRIX/CHECKLIST/SAFETY/CONTROL_CHAIN、fixtures、tests |
| **C2** 证据绑定 | 证据引用改为**类型化对象**：本地引用必须在 bundle 内、存在且入 Manifest；外部权威证据必须有批准身份 + 归档核验记录；运动/故障必须链接**已加载并校验的 PASS Q-01 记录**（record_ref/applies/approved_for/包络）；归档 `episode.json` 与记录身份一致；physical static 的批准证据同样校验；合成 fixture 标注 `synthetic`，不作为安全证明 | schema `evidence_ref`/`qualification_link`、validator、bundle 证据文件、fixtures、tests |
| **C3** 结果一致性 | 静态 PASS 要求 record_integrity 有效且无迟到运动指令；**完整低质量记录保留为非验收证据**（不得 PASS；已证实 FAIL 保持可见）；故障遏制结果显式 `true/false/unknown`（unknown 需原因）；PASS 必须绑定冻结 QC 版本与 analyzer/independent-review acceptance 引用；结构/完整性/测试结果/阶段准入分离 | schema v0.4、validator、METRICS §7、fixtures、tests |
| **C4** 可复现性 | Manifest 排除并拒绝生成文件（`__pycache__`/`.pyc`）；新增**全新路径 checkout** 测试（`PYTHONDONTWRITEBYTECODE=1`，schema/checker/manifest 全部通过）；Gate C Schema 与文档检查纳入范围受限的 PR CI（固定 `jsonschema==4.26.0`；协作基础设施冻结的窄例外，已在本报告与 handoff 说明）；文档统一 v0.4/Q 阶段；移除过时 `t_ack` 命名；所有历时比较仅用 CLOCK_MONOTONIC | CI workflow、checker、fresh test、docs |

## 二、RED → GREEN（真实执行）

| 阶段 | 结果 | 日志 |
|---|---|---|
| RED（修复前） | C1 软件停止/超包络资格被接受、资格因缺少先前 efficacy 被拒（循环）；C2 缺失本地证据与归档不绑定被接受；C3 静态 integrity/迟到指令被忽略、低质量完整记录被拒、故障遏制可省略；C4 manifest 含字节码、CI 不跑 Gate C、文档仍含 t_ack | `rework_03_red.log` |
| GREEN | Schema v0.4 测试 **69/69** 符合预期 | `rework_03_green_schema.log` |
| 全新路径 checkout | **4/4**（schema/checker/manifest；无生成字节码） | `rework_03_fresh_checkout.log` |
| 可移植性 | **3/3** 输出一致 | `rework_02_portability.log` |
| 文档/状态/清单检查 | **PASS** | `gatec_docs_check.log` |
| 运行时测试 | **NOT_RUN**（无运行时代码变更；`git diff 78df3a5..HEAD -- dimos/` 为空） | — |
| 真机测试 | **NOT_RUN**（NOT_AUTHORIZED） | — |
| CI（最终 head） | **报告时 NOT_RUN**；最终 head CI（现包含 Gate C schema/checker 测试）见 PR #11 HANDOFF | — |

## 三、CI 范围说明

- 既有 `agent-check` 仍只运行协作测试、模板、报告校验与文档检查（**不运行 397 项 VLN 运行时测试**）。
- 本轮新增窄步骤：`jsonschema==4.26.0` + Gate C schema 测试 + 可移植性测试 + 全新路径测试；仅作用于 `artifacts/vln_m2_02/gatec_plan_01/`，无运行时代码或真机操作。
- 该 CI 变更属于冻结协作基础设施的**窄例外**（已证明的阻塞：Gate C 测试此前不在 CI 中；用户任务明确要求纳入），除此之外未改动 CI 行为。

## 四、验收矩阵

| ID | 验收项 | 状态 |
|---|---|---|
| A1 | 真实控制链路 + HALT/硬件急停边界 | PASS |
| A2 | 真机 C1/S1/P1/E1（单调时钟）+ 记录/数据/结果/准入分离 | PASS |
| A3 | 测试矩阵含硬件 C-G2Q 资格与异常/扩展 | PASS |
| A4 | 分层安全与失效传播（五机制分离） | PASS |
| A5 | evidence-bound、stage/outcome-aware、fail-closed schema v0.4 + 加固校验器 + 确定性测试 | PASS |
| A6 | 32 项 UNKNOWN 并跨文档一致 | PASS |
| A7 | 仅文档/schema/工具/CI 测试变更（无运行时/无 V2 默认变更） | PASS |
| A8 | 堆叠 PR #11 更新；最终 head CI（含 Gate C 测试）见 HANDOFF；状态声明齐全 | PASS（CI 见 handoff） |

## 五、已知问题（如实）

1. 真机停止阈值仍全部 UNKNOWN，需 C-G2 校准后冻结 QC-v1。
2. R1 B（停止路径独立性）未证明前，C-G2/C-G3 保持 NO-GO。
3. C-G2Q/Q-01 需**单独书面授权**；FAIL/INCONCLUSIVE 使后续阶段保持 NO-GO。
4. 物理 C-G1 BLOCKED：无经厂商指导+实验室批准+风险评估的抑制方法前仅允许离线/HIL；HIL 不算物理完成。
5. 32 项 UNKNOWN（H10/S6/C7/M5/L4）均为真实执行的前置阻断项。
6. 校验器的 coverage/max-gap 默认值是工具默认；QC/acceptance 引用只做一致性校验，不构成授权或硬件事实。
7. `PROJECT_STATE.md`/`ROADMAP.md`/`DECISIONS.md` 相对 M2-02/Gate B 已过期；本任务未修改（范围）。

## 六、边界

未连接/探测/扫描真实 Go2；未启动真实控制进程；未调用任何真实运动/停止/急停/电机接口；未改固件/控制参数；未改 V2 默认；未合并 PR #7/#9/#11；未宣布 Gate C PASS。Gate C 的最终 PASS 属于独立评审方。
