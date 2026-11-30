# VLN-M2-02-GATEC-PLAN-01 执行报告 — Gate C 真机安全验证方案（rework 02）

- **Issue**：#10 — https://github.com/CornerOfSkyline/dimos/issues/10
- **PR**：#11 — https://github.com/CornerOfSkyline/dimos/pull/11（堆叠于 PR #9 分支）
- **Base branch**：`task/vln-m2-02-gateb-q5-cal-01` @ `78df3a5bbacc8060d640d258cf8f63ebb241dcfb`
- **Implementation SHA**：`25a2a8b9399c074091d9b1e33f65224a34cb917d`
- **上一轮被审 Head**：`8736c3cc1717d392c3547ba711ff851431c1c23e`（review 7283527159，REWORK_REQUIRED；本报告已整改 R1–R5）
- **最终 PR Head**：本报告是**最终 head 之前的快照**，不包含其自身尾随提交的 SHA 与 CI 结果；权威的最终 Head（local == ls-remote == PR API 三方核验）与最终 head CI 记录在 PR #11 **EXECUTION HANDOFF**。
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

## 一、R1–R5 整改（review 7283527159）

| 项 | 整改内容 | 位置 |
|---|---|---|
| **R1** 记录有效性与测试结果分离 | schema v0.3 引入 `record_integrity`（证据完整性）与 `test_outcome`（PASS/FAIL/INCONCLUSIVE）；完整失败样本（静态检查失败、未整定、C1 无零速指令）是**有效证据记录**；指标缺失必须带 `state`+`reason` 且对应断言不得 PASS；数据质量不足 → INCONCLUSIVE；新增 failed static / never-settled / C1-failed fixtures | DATA_SCHEMA v0.3、validator、METRICS §7、fixtures、54 用例 |
| **R2** 故障注入事件语义 | 八类事件改为带 `state` 的对象：observed / not_observed / telemetry_unavailable（非 observed 必须给 reason）；故障注入允许缺失零速事件而记录保持有效，C1 判 FAIL/INCONCLUSIVE；新增 server/worker/主进程死亡、无零速指令、遥测不可用测试 | schema `event_record`、validator `_check_events`、fault_no_zero fixture、54 用例 |
| **R3** 遏制有效性准入循环 | 新增独立授权的 **C-G2Q / Q-01 遏制资格验证**（最低包络、角色、中止条件、证据、验收权威）；仅 Q-01 PASS 的 `efficacy_evidence_ref` 才解锁 C-G2/C-G3；FAIL/INCONCLUSIVE 保持 NO-GO | PLAN 门控、MATRIX §2.5、CHECKLIST E-C、SAFETY §2.4、CONTROL_CHAIN §4.2、schema `containment_qualification` |
| **R4** Manifest/校验器加固 | manifest 与产物路径限制在 bundle root 内（拒绝绝对路径、`..`、符号链接逃逸）；校验**每个** manifest 条目（格式/存在/SHA256，含额外条目）；畸形嵌套字段返回确定性错误而非崩溃 | validator `_safe_path`/`_parse`/try-except、54 用例负向与健壮性用例 |
| **R5** 文档检查可移植性 | `check_gatec_docs.py` 从 `__file__` 推导 repo root 或 `--repo-root`；无机器特定路径；从仓库根、不同 cwd、显式 `--repo-root` 三种方式运行均 PASS 且输出一致 | checker、`test_gatec_docs_portability.py`、`rework_02_portability.log` |

## 二、RED → GREEN（真实执行）

| 阶段 | 结果 | 日志 |
|---|---|---|
| RED（修复前） | 六个缺陷复现：R1 完整失败 static 记录被判无效；R2 无零速事件的 fault 记录被判无效；R4a manifest 路径穿越被接受；R4b 符号链接逃逸被接受；R4c 畸形嵌套字段导致 TypeError 崩溃；R5 模拟其他 checkout 时检查器因硬编码路径失败 | `rework_02_red.log` |
| GREEN（修复后） | **54/54** 用例符合预期（保留原 26 项意图 + 失败样本/事件缺失/资格/清单安全/健壮性） | `rework_02_green_schema.log` |
| 可移植性 | 三种工作目录下 **3/3 PASS** 且输出一致 | `rework_02_portability.log` |
| 文档/状态/清单检查 | **PASS**（schema v0.3、交付物、引用、围栏、基线、状态声明、评审专属 Gate C PASS、32 项 UNKNOWN、清单完整性） | `gatec_docs_check.log` |
| 运行时测试 | **NOT_RUN**（无运行时代码变更） | — |
| 真机测试 | **NOT_RUN**（Gate C EXECUTION NOT_AUTHORIZED） | — |
| CI（最终 head） | **报告时 NOT_RUN**（pre-final 快照）；最终结果与范围见 PR #11 HANDOFF | — |

## 三、验收矩阵

| ID | 验收项 | 状态 |
|---|---|---|
| A1 | 真实控制链路 + HALT/硬件急停边界 | PASS |
| A2 | 真机 C1/S1/P1/E1（单调时钟）+ 记录/数据/结果分离 + 不复用仿真阈值 | PASS |
| A3 | 测试矩阵含 C-G2Q 资格与正常/取消/并发/超时/通信中断/进程异常/扩展 | PASS |
| A4 | 分层安全与失效传播（五机制分离） | PASS |
| A5 | outcome-aware、stage-aware、fail-closed schema v0.3 + 加固校验器 + 确定性测试 | PASS |
| A6 | 32 项 UNKNOWN 并跨文档一致 | PASS |
| A7 | 仅文档/schema/工具变更（无运行时/无 V2 默认变更） | PASS |
| A8 | 堆叠 PR #11 更新；最终 head CI 见 HANDOFF；状态声明齐全 | PASS（CI 见 handoff） |

## 四、关键设计结论（本轮新增）

1. **完整的失败也是证据**：失败 static、未整定、C1 无零速指令的完整记录均为 `record_integrity.valid=true`、`test_outcome=FAIL`；不得删改或判无效。
2. **缺失数据永不等于 PASS**：null 指标必须带 `state` 与 `reason`，对应断言 FAIL/INCONCLUSIVE；数据质量不足 → INCONCLUSIVE。
3. **故障注入可表达“停止事件没有发生”**：`not_observed` 与 `telemetry_unavailable` 区分“未发生”与“遥测丢失”，原因必须记录。
4. **准入循环已消除**：C-G2Q/Q-01 是独立授权的最低包络资格演练，其 PASS 结果产生 R1-C 证据；A/B 前置与中止条件不变。
5. **清单/路径安全**：绝对路径、`..`、符号链接逃逸均被拒绝；每个 manifest 条目都校验；畸形输入不崩溃。

## 五、已知问题（如实）

1. 真机停止阈值仍全部 UNKNOWN，需 C-G2 校准后冻结 QC-v1。
2. R1 B（停止路径独立性）未证明前，C-G2/C-G3 保持 NO-GO。
3. 物理 C-G1 BLOCKED：无经厂商指导+实验室批准+风险评估的抑制方法前，仅允许离线/HIL。
4. C-G2Q/Q-01 需**单独书面授权**；其 FAIL/INCONCLUSIVE 结果使后续阶段保持 NO-GO。
5. 32 项 UNKNOWN（H10/S6/C7/M5/L4）均未关闭。
6. `PROJECT_STATE.md`/`ROADMAP.md`/`DECISIONS.md` 相对 M2-02/Gate B 已过期；本任务未修改（范围仅设计文档）。
7. 0.2 s deadman 仅进程内；24 h 后台 RPC 超时导致硬死能力残留（既有设计限制）。
8. 校验器 coverage/max-gap 默认值（0.95 / 0.10 s）是工具默认，确认运行时必须由冻结的 QC-v1 覆盖。

## 六、边界

未连接/探测/扫描真实 Go2；未启动真实控制进程；未调用任何真实运动/停止/急停/电机接口；未改固件/控制参数；未改 V2 默认；未合并 PR #7/#9/#11；未宣布 Gate C PASS。Gate C 的最终 PASS 属于独立评审方。
