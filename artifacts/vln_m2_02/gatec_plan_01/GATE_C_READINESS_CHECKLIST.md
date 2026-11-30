# Gate C — 真机测试准备检查表（C-G0）

- 本检查表必须在**任何**真机运动阶段（C-G2 及以后）之前逐项完成并签字；C-G1 也需完成与“运动抑制/离线验证”相关的项目。
- 任一 `FAIL` / `UNKNOWN`：**不进入下一阶段**。不得以“暂未确认但应该没问题”放行。
- 每个阶段执行前重新运行一次本表（含独立遏制证据与场地确认）。
- 本表任何“PASS”仅针对列出的检查项，不构成 Gate C 通过，也不替代独立评审。

## A. 机器人与软件身份

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| A1 | 机器人型号 = Unitree Go2 | PASS/FAIL | 序列号： |
| A2 | 硬件版本、固件版本已记录 | PASS/FAIL | 版本： |
| A3 | DimOS 运行时 SHA = `3a384bd89874111306bd8cdaa97aa1230d8729ca`（或经评审的明确基线） | PASS/FAIL | `git rev-parse HEAD`： |
| A4 | 连接方式（WebRTC / velocity_api / motion_mode）已记录 | PASS/FAIL | 配置： |
| A5 | `V2` 默认状态 = OFF（未被测试配置意外启用） | PASS/FAIL | 配置快照： |
| A6 | Episode schema v0.2 + 校验器版本已记录；QC 版本（若已冻结）已记录 | PASS/FAIL | 提交 SHA/QC： |

## B. 电源与机械

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| B1 | 电池 soc ≥ 门槛（首次建议 ≥60%），电压正常 | PASS/FAIL | soc/电压： |
| B2 | 电池无鼓包/损伤，锁扣牢固 | PASS/FAIL | 观察： |
| B3 | 关节/电机无异常（温度、异响、松动） | PASS/FAIL | 温度： |
| B4 | 足端/机身结构完好 | PASS/FAIL | — |
| B5 | 载荷符合本次阶段限制（C-G2 首次为空载） | PASS/FAIL | 载荷： |
| B6 | 机器人初始姿态安全（C-G1：运动抑制/离线方案已批准；C-G2：站立于场地中心） | PASS/FAIL | 方式： |

## C. 传感器、时钟与反馈

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| C1 | 前方相机画面正常 | PASS/FAIL | 分辨率/帧率： |
| C2 | 里程计正常（静止噪声底已采样） | PASS/FAIL | 采样率/噪声： |
| C3 | LowState（IMU rpy、关节、foot_force、BMS）正常 | PASS/FAIL | 采样率： |
| C4 | 主机单调时钟（`time.monotonic_ns`）用于事件记录；UTC 单独记录 | PASS/FAIL | 时钟源： |
| C5 | 设备时间戳可得性已记录（可用/不可用），映射与不确定度已记录 | PASS/FAIL | `clock` 记录： |
| C6 | 数据记录链路就绪（覆盖率/最大间隔可测） | PASS/FAIL | — |

## D. 控制网络隔离（R5，可验证证据，非声明）

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| D1 | WebRTC 连接稳定（连接时长、断链计数） | PASS/FAIL | — |
| D2 | MCP 服务可达（状态查询正常） | PASS/FAIL | URL/端口： |
| D3 | **专用控制网段/VLAN（或经批准的等价隔离）**已配置 | PASS/FAIL | 证据引用： |
| D4 | 交换机/路由器 **ACL/允许列表**已配置并导出 | PASS/FAIL | 证据引用： |
| D5 | **运动话题发布者清单**已建立（进程/主机/启动参数/配置） | PASS/FAIL | 证据引用： |
| D6 | Hosted teleop 未启动（进程与启动脚本证据） | PASS/FAIL | — |
| D7 | Rerun WebSocket 遥操作未启动/未开放 | PASS/FAIL | — |
| D8 | 无 shell 直写运动话题（策略/操作记录） | PASS/FAIL | — |
| D9 | 物理遥控器归属（安全观察员保管）已声明 | PASS/FAIL | 姓名： |
| D10 | Unitree App 未连接/已关闭 | PASS/FAIL | — |
| D11 | 上述证据通过**配置/清单**获得，未进行网络扫描或探测 | PASS/FAIL | — |
| **D-NO-GO** | 若 D3–D5 任一无法建立 → C-G2/C-G3 保持 NO-GO | BLOCK | — |

## E. 独立停止/遏制（R1，一票否决；机制严格分离）

### E-A 设备存在/自检/闩锁（C-G0）

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| EA1 | 安全级硬件急停装置存在、可触及、状态已知 | PASS/FAIL | 型号/位置： |
| EA2 | 自检/指示正常；按下后保持闩锁（设备层面） | PASS/FAIL | 记录引用： |

### E-B 停止路径独立性（C-G0，进入 C-G2 前必须完成）

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| EB1 | **厂商文档或经批准的安全架构**证明停止/遏制路径不依赖 DimOS 主机 | PASS/FAIL | 文档引用： |
| EB2 | 同上，证明不依赖 WebRTC 指令通道 | PASS/FAIL | 引用： |
| EB3 | 同上，证明不依赖同一未验证的无线/控制链路 | PASS/FAIL | 引用： |
| EB4 | 未以“物理外观/按键能触发”推断独立性 | PASS/FAIL | 说明： |
| **E-B-NO-GO** | 任一未证明 → C-G2/C-G3 NO-GO / NOT_AUTHORIZED | BLOCK | — |

### E-C 遏制资格验证（C-G2Q；C-G2 准入前）

资格演练本身是一次**独立授权**的受控运动（C-G2Q / Q-01），用于产生 R1-C 证据；它不是 C-G2/C-G3 验收 episode。

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| EC1 | C-G2Q 的**独立书面授权**已获得（与 C-G2/C-G3 分开） | PASS/FAIL | 授权引用： |
| EC2 | 包络最小且已批准（建议 ≤0.2 m/s、≤0.3 rad/s，标记区域，单一动作），批准引用为类型化证据 | PASS/FAIL | 包络/批准引用： |
| EC3 | 测试负责人+安全观察员（+要求的第二操作员）到岗；中止条件已确认 | PASS/FAIL | 名单： |
| EC4 | **独立批准的备用风险控制**（backup control）存在且记录 | PASS/FAIL | 引用/批准人： |
| EC5 | 资格演练使用**安全级硬件急停**（stop_mode=manual_hardware_estop），激活被观测并记录；软件零速未作为代理 | PASS/FAIL | 激活记录： |
| EC6 | 测量峰值在批准包络内；Q-01 按 schema 记录（pre_qualification A/B、qualification 块、acceptance_authority） | PASS/FAIL | 记录引用： |
| EC7 | Q-01 结果 PASS，其记录链接/`efficacy_evidence_ref` 已写入后续 C-G2/C-G3 episode 的 containment qualification link | PASS/FAIL | 引用： |
| EC8 | Q-01 FAIL/INCONCLUSIVE 或未完成 → C-G2/C-G3 保持 NO-GO | BLOCK | — |

### E-D 机制分离与恢复

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| ED1 | 安全级硬件急停 / 软件 HALT / SPORT Damp(1001) / StopMove(1003) / 断电 分别记录、分别处置 | PASS/FAIL | 流程引用： |
| ED2 | 断电跌倒风险与厂商/实验室处置流程已确认（断电不作为急停替代） | PASS/FAIL | 引用： |
| ED3 | Damp/StopMove 的物理响应与适用性为 UNKNOWN（未证实前不作为安全停止） | PASS/FAIL | 说明： |

### E-F C-G1 运动抑制方法（R4；仅当进行物理 C-G1 时需要）

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| EF1 | **唯一一个**运动抑制/夹具方法已选定 | PASS/FAIL | 方法引用： |
| EF2 | 有厂商指导支持 | PASS/FAIL | 引用： |
| EF3 | 实验室安全负责人批准 | PASS/FAIL | 批准号： |
| EF4 | 已针对 standup/balance/liedown、电机扭矩、跌倒、夹伤、设备风险完成风险评估 | PASS/FAIL | 评估引用： |
| **E-F-NO-GO** | 无批准方法 → 物理 C-G1 BLOCKED；改用离线/HIL，物理控制链测试推迟 | BLOCK | — |

## F. 场地与人员

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| F1 | 场地平整、干燥、无障碍，边界标记清晰 | PASS/FAIL | 尺寸： |
| F2 | 净空 ≥ 首次阶段要求（建议 ≥3 m） | PASS/FAIL | — |
| F3 | 人员隔离：仅测试负责人+安全观察员在场内 | PASS/FAIL | 名单： |
| F4 | 安全观察员位置可同时看到机器人与全场，且急停可及 | PASS/FAIL | — |
| F5 | 中止口令/手势已约定并演练 | PASS/FAIL | — |
| F6 | 医疗/消防/应急联系与疏散路径已知 | PASS/FAIL | — |

## G. 授权与签字

| # | 检查项 | 判定 | 记录 |
|---|---|---|---|
| G1 | 本方案已通过独立评审（Gate C PLAN accepted） | PASS/FAIL | review comment： |
| G2 | 本阶段书面授权已获得（Issue/PR 评论，绑定到本次测试配置） | PASS/FAIL | 链接： |
| G3 | 实验室安全负责人批准 | PASS/FAIL | 姓名/时间： |
| G4 | 测试负责人/安全观察员确认上述全部项目 | PASS/FAIL | 签名/时间： |

## 结论

- [ ] **GO（分阶段）**：C-G0 就绪（A/B/R5/R4）→ 允许 C-G1/C-G2Q；C-G2/C-G3 还需 C-G2Q/Q-01 通过（E-C）与各自书面授权。C-G0 不要求 E-C 已完成（避免循环）。
- [ ] **NO-GO**（任一 FAIL/UNKNOWN/BLOCK；列出项：__________）

> 本表是安全准入条件，不是 Gate C 验收；Gate C PASS 只能由独立评审给出。
